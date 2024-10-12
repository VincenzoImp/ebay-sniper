"""Drive a visible Chromium-based browser that holds the user's eBay session.

Everything here relies on markup and data that are the same on every eBay site
(checked on ebay.com, .co.uk, .de, .fr and .it): element ids, page structure and
the bid service's JSON. Never on button text, which is translated.
"""

import platform
import re
import shutil
import time
from contextlib import suppress
from pathlib import Path

from DrissionPage import Chromium, ChromiumOptions
from DrissionPage.errors import BaseError

DEFAULT_PROFILE = Path.home() / ".ebay-sniper" / "profile"
# A fixed debugging port: DrissionPage keeps the profile above only with a fixed
# port, and every run connects to the same browser and eBay session.
PORT = 9531

# eBay's markup and endpoints. When eBay changes its pages, this is the place to update.
BID_BUTTON = "#bidBtn_btn"  # "Place bid" on the item page
CONFIRM_BUTTON = "#confirmBid"  # "Confirm bid" at the end of the review step
HEADER = "#gh"  # the site header
SIGN_IN_LINK = 'a[href*="signin.ebay."]'  # in the header only when signed out
REVIEW_REQUEST = "action=reviewbid"
CONFIRM_REQUEST = "action=confirmbid"
# eBay's log id header ends with the server time in hexadecimal milliseconds.
SERVER_TIME = re.compile(r"-([0-9a-f]{11})-0x[0-9a-f]+$")

_HELPERS = """
// data-snipe marks the element found, so Python can click it with a CSS selector.
const visible = e => {
  if (!e || !e.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) return false;
  const r = e.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && !e.disabled && e.getAttribute('aria-disabled') !== 'true';
};
const mark = (e, name) => {
  document.querySelectorAll('[data-snipe="' + name + '"]')
    .forEach(o => o.removeAttribute('data-snipe'));
  if (e) e.setAttribute('data-snipe', name);
  return e;
};
const fieldIn = d => [...d.querySelectorAll('input')]
  .find(e => visible(e) && ['tel', 'text', 'number'].includes(e.type));
const dialogs = () => [...document.querySelectorAll('[role="dialog"]')].filter(visible);
const bidDialog = () => dialogs().find(fieldIn) || dialogs()[0] || null;
"""

_FIND = _HELPERS + "return visible(mark(document.querySelector(arguments[0]), arguments[1]));"

# The amount field of the bid dialog. Returns its value, or null.
_FIND_FIELD = (
    _HELPERS
    + """
const dialog = bidDialog(), field = dialog && fieldIn(dialog);
mark(field, 'field');
return field ? field.value : null;
"""
)

# The first enabled button after the amount field: it opens the review step.
# It stays disabled until an amount is typed.
_FIND_NEXT = (
    _HELPERS
    + """
const field = document.querySelector('[data-snipe="field"]');
const next = field && [...field.closest('[role="dialog"]').querySelectorAll('button')]
  .find(b => visible(b) && (field.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING));
return !!mark(next, 'next');
"""
)

_SIGNED_IN = (
    _HELPERS
    + f"""
const header = document.querySelector('{HEADER}');
return !!header && ![...header.querySelectorAll('{SIGN_IN_LINK}')].some(visible);
"""
)

# Short messages eBay shows inside the bid dialog, such as the minimum bid.
_ALERTS = (
    _HELPERS
    + """
const root = bidDialog();
if (!root) return [];
const seen = new Set();
for (const e of root.querySelectorAll('[role="alert"], [aria-live="assertive"], [id$="__error"]')) {
  const text = (e.innerText || '').trim().replace(/\\s+/g, ' ');
  if (visible(e) && text.length > 3 && text.length < 300) seen.add(text);
}
return [...seen].filter(t => ![...seen].some(o => o !== t && t.includes(o)));
"""
)

# Center of the confirm button, scrolled into view.
_TARGET = f"""
const e = document.querySelector('{CONFIRM_BUTTON}');
if (!e) return null;
e.scrollIntoView({{block: 'center', behavior: 'instant'}});
const r = e.getBoundingClientRect();
return r.width > 0 ? {{x: r.x + r.width / 2, y: r.y + r.height / 2}} : null;
"""

# Browser-side times of the latest request whose URL contains a string, in Unix ms.
_REQUEST_TIMES = """
const e = performance.getEntriesByType('resource').filter(e => e.name.includes(arguments[0])).pop();
return e ? {sent: performance.timeOrigin + e.requestStart,
            answered: performance.timeOrigin + e.responseStart} : null;
"""


def find_browser() -> str | None:
    """Return the first installed Chrome, Brave, Edge or Chromium."""
    candidates = {
        "Darwin": [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ],
        "Windows": [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            str(Path.home() / r"AppData\Local\Google\Chrome\Application\chrome.exe"),
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ],
    }.get(platform.system(), [])
    for path in candidates:
        if Path(path).exists():
            return path
    for name in [
        "google-chrome",
        "google-chrome-stable",
        "brave-browser",
        "microsoft-edge",
        "chromium",
        "chromium-browser",
    ]:
        if found := shutil.which(name):
            return found
    return None


def server_time(headers: dict) -> float | None:
    """eBay's server time, in Unix seconds, from a bid service response."""
    log_id = next((v for k, v in (headers or {}).items() if k.lower() == "rlogid"), "")
    match = SERVER_TIME.search(log_id)
    return int(match.group(1), 16) / 1000 if match else None


def bid_outcome(body) -> dict:
    """The parts of eBay's confirm-bid response that say what happened."""
    modules = ((body if isinstance(body, dict) else {}).get("model") or {}).get("modules") or {}
    data = modules.get("BID_SEMANTIC_DATA") or {}
    messages = [
        module.get("message") or {}
        for name, module in modules.items()
        if name != "BID_FALLBACK_ERROR" and isinstance(module, dict)  # a template, always there
    ]
    message = next((m for m in messages if m.get("messageType")), {})
    price = data.get("currentPrice") or {}
    return {
        "status": message.get("messageType"),  # SUCCESS, ERROR, …
        "message": "".join(
            s.get("text") or "" for s in (message.get("title") or {}).get("textSpans") or []
        ),
        "relation": data.get("viewerItemRelation"),  # HIGHBIDDER, …
        "price": f"{price.get('currency', '')} {price.get('value', '')}".strip() or None,
        "maximum": (data.get("maximumBid") or {}).get("value"),
    }


class Browser:
    def __init__(self, browser_path: str | None):
        path = browser_path or find_browser()
        if not path:
            raise RuntimeError(
                "No Chrome, Brave, Edge or Chromium found. Install one or pass --browser."
            )
        DEFAULT_PROFILE.mkdir(parents=True, exist_ok=True)
        options = ChromiumOptions().set_browser_path(path).set_user_data_path(str(DEFAULT_PROFILE))
        options.set_local_port(PORT)
        self.browser = Chromium(options)
        # Each run works in its own tab: several runs can share the browser and session.
        self.tab = self.browser.new_tab()
        self.target = None
        self.reviews = []  # review request timings, used to plan the confirm click

    def _js(self, script, *args):
        """Run a script, retrying for up to 5 s while the page is navigating."""
        for _ in range(20):
            with suppress(BaseError):
                return self.tab.run_js(script, *args)
            time.sleep(0.25)
        return self.tab.run_js(script, *args)

    def _wait_for(self, check, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if result := check():
                return result
            time.sleep(0.2)
        return None

    def _has_header(self) -> bool:
        return bool(self._js(f"return !!document.querySelector('{HEADER}')"))

    # Pages and session

    def open(self, url: str) -> None:
        """Load a page. If eBay shows a human check instead, wait for the user."""
        self.tab.get(url)
        if not self._wait_for(self._has_header, 5):
            print("\aeBay wants to check you're human. Complete the check in the browser.")
            while not self._has_header():
                time.sleep(1)
            if not self.tab.url.startswith(url.split("?")[0]):
                self.tab.get(url)

    def html(self) -> str:
        self._js("return 1")  # wait for a loaded page
        return self.tab.html

    def title(self) -> str:
        return self._js("return document.querySelector('h1')?.innerText.trim() || document.title")

    def signed_in(self) -> bool:
        return bool(self._js(_SIGNED_IN))

    def wait_for_sign_in(self, item_url: str) -> None:
        """Open eBay's sign-in page and wait until the user is back, signed in."""
        link = self._js(f"return document.querySelector('{HEADER} {SIGN_IN_LINK}')?.href || null")
        if link:
            self.tab.get(link)
        while "signin." in (self.tab.url or "") or not self.signed_in():
            time.sleep(1)
        self.open(item_url)

    def decimal_mark(self) -> str:
        """The decimal mark of the page's language."""
        lang = "document.documentElement.lang || undefined"
        return self._js(f"return (1.5).toLocaleString({lang}).charAt(1);") or "."

    def alerts(self) -> list[str]:
        return self._js(_ALERTS) or []

    def dialog_text(self) -> str:
        return self._js(_HELPERS + "return (bidDialog() || document.body).innerText") or ""

    # Preparing the bid

    def can_bid(self) -> bool:
        return bool(self._js(_FIND, BID_BUTTON, "bid"))

    def armed(self) -> bool:
        """True if eBay's confirm button is on screen."""
        return bool(self._js(_FIND, CONFIRM_BUTTON, "confirm"))

    def prepare(self, amount_text: str) -> str | None:
        """Open the bid dialog, type the amount and go through the review step.

        Stops at the confirm button without clicking it, and records how long
        eBay took to review the bid. Returns None when ready, otherwise what
        went wrong.
        """
        if not self.can_bid():
            return "no bid button on the item page"
        self.tab.ele("css:[data-snipe=bid]").click()
        if self._wait_for(lambda: self._js(_FIND_FIELD) is not None, 10) is None:
            return "the bid dialog didn't open"
        field = self.tab.ele("css:[data-snipe=field]")
        field.click()
        field.clear()
        field.input(amount_text)
        if not self._wait_for(lambda: self._js(_FIND_NEXT), 5):
            return "eBay didn't accept the amount"
        self.tab.listen.start(REVIEW_REQUEST)
        try:
            self.tab.ele("css:[data-snipe=next]").click()
            packet = self.tab.listen.wait(timeout=15)
        finally:
            self.tab.listen.stop()
        if not self._wait_for(self.armed, 5):
            return "eBay didn't show the confirm button after the review step"
        times = self._js(_REQUEST_TIMES, REVIEW_REQUEST)
        arrived = server_time(packet.response.headers) if packet else None
        if times and arrived:
            self.reviews.append({**times, "arrived": arrived})
        return None

    # The critical moment

    def aim(self) -> bool:
        """Locate the confirm button and start listening for eBay's answer."""
        self.target = self._js(_TARGET)
        if self.target:
            self.tab.listen.start(CONFIRM_REQUEST)
        return bool(self.target)

    def warm(self) -> None:
        """Make a small request to eBay so the connection is open when the bid goes."""
        self._js("fetch('/robots.txt', {cache: 'no-store'}).catch(() => {}); return 1")

    def fire(self) -> None:
        """Click the confirm button with real (trusted) mouse events."""
        x, y = self.target["x"], self.target["y"]
        for kind in ("mousePressed", "mouseReleased"):
            self.tab.run_cdp(
                "Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1
            )

    def result(self, timeout: float = 15) -> dict:
        """What eBay answered to the bid, with its timing."""
        try:
            packet = self.tab.listen.wait(timeout=timeout)
        finally:
            self.tab.listen.stop()
        if not packet:
            return {}
        times = self._js(_REQUEST_TIMES, CONFIRM_REQUEST) or {}
        return {
            **bid_outcome(packet.response.body),
            **times,
            "arrived": server_time(packet.response.headers),
        }

    def close(self) -> None:
        """Close this run's tab, leaving the browser to other runs."""
        with suppress(BaseError):
            self.tab.close()
