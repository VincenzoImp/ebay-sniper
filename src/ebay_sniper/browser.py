"""Drive a visible Chromium-based browser that holds the user's eBay session."""

import platform
import shutil
import time
from contextlib import suppress
from pathlib import Path

from DrissionPage import Chromium, ChromiumOptions
from DrissionPage.errors import BaseError

DEFAULT_PROFILE = Path.home() / ".ebay-sniper" / "profile"

# Everything that depends on eBay's markup lives here. Labels are matched as the
# whole button text, case-insensitively. When eBay changes its pages, update
# these and check with --dry-run.
PLACE_BID_IDS = "bidBtn_btn"
PLACE_BID = (
    r"fai (un'?)?offerta|offri|place bid|bid|bid now|bieten|gebot abgeben|ench[ée]rir|"
    r"placer une ench[èe]re|pujar|hacer puja|bieden|bod plaatsen|licytuj|z[łl][óo][żz] ofert[ęe]"
)
# Buttons that lead to a review screen. Clicking them never places a bid.
REVIEW = (
    r"rivedi (l'|la )?offerta|review (your )?bid|gebot (über)?pr[üu]fen|"
    r"v[ée]rifier (l'|votre )?ench[èe]re|revisar puja|bod (controleren|bekijken)|"
    r"sprawd[źz] ofert[ęe]"
)
CONFIRM_IDS = "confirmBid,confirm_button"
CONFIRM = (
    r"conferma (l'|la )?offerta|confirm (your )?bid|gebot best[äa]tigen|"
    r"confirmer (l'|votre )?ench[èe]re|confirmar (la )?puja|bod bevestigen|potwierd[źz] ofert[ęe]"
)
SIGN_IN = r"accedi|sign in|einloggen|connexion|identif[íi]cate|inloggen|zaloguj( się)?"
BID_FIELD = r"bid|offert|gebot|ench|puja|bod|ofert|max"
WON = r"hai vinto|you won|gewonnen|vous avez remport|has ganado|wygra"
OUTBID = r"superat|outbid|überboten|surench[ée]ri|superad|overboden|przelicytowan"

# Marks the first usable clickable element that has one of the ids or whose whole
# label matches the pattern; optionally only inside the form or dialog of an
# already-marked element. Returns the label, or null.
_MARK = """
const [ids, pattern, mark, scope] = arguments;
const re = new RegExp('^\\\\s*(' + pattern + ')\\\\s*$', 'i');
const anchor = scope ? document.querySelector('[data-snipe="' + scope + '"]') : null;
const root = anchor?.closest('form, [role="dialog"], [aria-modal="true"]') || document;
const usable = e => {
  const r = e.getBoundingClientRect(), s = getComputedStyle(e);
  return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && !e.disabled
    && e.getAttribute('aria-disabled') !== 'true';
};
const label = e => (e.innerText || e.value || e.getAttribute('aria-label') || '').trim();
let el = ids.split(',').filter(Boolean).map(i => root.querySelector('#' + i))
  .find(e => e && usable(e));
el = el || [...root.querySelectorAll('button, a, input[type="submit"], [role="button"]')]
  .find(e => usable(e) && re.test(label(e)));
document.querySelectorAll('[data-snipe="' + mark + '"]')
  .forEach(e => e.removeAttribute('data-snipe'));
if (!el) return null;
el.setAttribute('data-snipe', mark);
return label(el).slice(0, 80) || el.id;
"""

# Marks the visible bid amount field. Returns its value, or null.
_MARK_FIELD = """
const re = new RegExp(arguments[0], 'i');
const el = [...document.querySelectorAll('input')].find(e => {
  const r = e.getBoundingClientRect();
  const name = [e.name, e.id, e.getAttribute('aria-label'), e.placeholder].join(' ');
  return r.width > 0 && r.height > 0 && !e.disabled
    && ['text', 'number', 'tel', ''].includes(e.type) && re.test(name);
});
document.querySelectorAll('[data-snipe="field"]').forEach(e => e.removeAttribute('data-snipe'));
if (!el) return null;
el.setAttribute('data-snipe', 'field');
return el.value;
"""

_SIGNED_IN = """
const out = /lgout|logout|signout/i;
return ![...document.querySelectorAll('a[href*="signin.ebay"], a[href*="SignIn"]')]
  .some(a => !out.test(a.href) && a.getBoundingClientRect().width > 0);
"""

# Centre of the armed button in viewport coordinates, after scrolling it into view.
_TARGET = """
const el = document.querySelector('[data-snipe="final"]');
if (!el) return null;
el.scrollIntoView({block: 'center', behavior: 'instant'});
const r = el.getBoundingClientRect();
const action = el.form?.action || el.closest('form')?.action || location.href;
return {x: r.x + r.width / 2, y: r.y + r.height / 2, origin: new URL(action).origin};
"""

# Round trip to an origin, on the browser's own connection pool (which it also warms).
_PING = """
const t = performance.now();
return fetch(arguments[0] + '/robots.txt',
             {mode: 'no-cors', cache: 'no-store', credentials: 'include'})
  .then(() => performance.now() - t, () => null);
"""

# When the bid request went out and its response arrived, in Unix ms (system clock).
_TIMING = """
const since = arguments[0];
const nav = performance.getEntriesByType('navigation')[0];
if (nav && performance.timeOrigin >= since - 50 && nav.requestStart > 0) {
  return {sent: performance.timeOrigin + nav.requestStart,
          answered: performance.timeOrigin + nav.responseStart};
}
const req = performance.getEntriesByType('resource').find(e =>
  ['fetch', 'xmlhttprequest', 'beacon'].includes(e.initiatorType)
  && performance.timeOrigin + e.startTime >= since - 50 && !e.name.endsWith('/robots.txt'));
return req ? {sent: performance.timeOrigin + (req.requestStart || req.startTime),
              answered: performance.timeOrigin + (req.responseStart || req.responseEnd)} : null;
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
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        ],
    }.get(platform.system(), [])
    for path in candidates:
        if Path(path).exists():
            return path
    for name in [
        "google-chrome",
        "brave-browser",
        "microsoft-edge",
        "chromium",
        "chromium-browser",
    ]:
        if found := shutil.which(name):
            return found
    return None


class Browser:
    def __init__(self, browser_path: str | None, profile: Path, headless: bool = False):
        path = browser_path or find_browser()
        if not path:
            raise RuntimeError(
                "No Chrome, Brave, Edge or Chromium found. Install one or pass --browser."
            )
        profile.mkdir(parents=True, exist_ok=True)
        options = ChromiumOptions().set_browser_path(path).set_user_data_path(str(profile))
        options.auto_port()
        options.no_imgs().mute().headless(headless)
        self.tab = Chromium(options).latest_tab
        self.armed_confirm = False
        self.target = None

    # Navigation and state

    def open(self, url: str) -> None:
        self.tab.get(url)

    def html(self) -> str:
        return self.tab.html

    def title(self) -> str:
        return self.tab.title

    def text(self) -> str:
        return self.tab.run_js("return document.body.innerText") or ""

    def signed_in(self) -> bool:
        return bool(self.tab.run_js(_SIGNED_IN))

    def wait_for_sign_in(self, item_url: str, poll: float = 1.0) -> None:
        """Send the user to eBay's sign-in page and wait until they are back."""
        if self._mark("", SIGN_IN, "signin"):
            self._click("signin")
        while "signin" in self.tab.url.lower() or not self.signed_in():
            time.sleep(poll)
        self.open(item_url)

    # Preparing the bid

    def _mark(self, ids, pattern, mark, scope=""):
        return self.tab.run_js(_MARK, ids, pattern, mark, scope)

    def _click(self, mark):
        self.tab.ele(f"css:[data-snipe={mark}]", timeout=2).click()

    def _wait_for(self, find, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with suppress(BaseError):  # the page may be navigating; try again
                if result := find():
                    return result
            time.sleep(0.2)
        return None

    def can_bid(self) -> bool:
        return bool(self._mark(PLACE_BID_IDS, PLACE_BID, "place"))

    def prepare(self, amount_text: str) -> str | None:
        """Go as far as the final click without placing the bid.

        Opens the bid form, types the amount and, if there is a review step,
        goes through it. Returns None when armed, otherwise what went wrong.
        """
        if not self.can_bid():
            return "no bid button on the item page"
        self._click("place")
        if self._wait_for(lambda: self.field_value() is not None, 8) is None:
            return "bid amount field not found"
        box = self.tab.ele("css:[data-snipe=field]")
        box.click()
        box.clear()
        box.input(amount_text)
        if self._mark("", REVIEW, "review", scope="field"):
            self._click("review")
            if not self._wait_for(lambda: self._mark(CONFIRM_IDS, CONFIRM, "final"), 10):
                return "no confirmation button after the review step"
            self.armed_confirm = True
            return None
        return None if self.arm() else "bid button next to the amount not found"

    def field_value(self) -> str | None:
        return self.tab.run_js(_MARK_FIELD, BID_FIELD)

    def arm(self) -> str | None:
        """Mark the button whose click places the bid. Returns its label, or None.

        A confirmation button wins. Otherwise use the bid button in the form of
        a filled-in amount field.
        """
        label = self._mark(CONFIRM_IDS, CONFIRM, "final")
        self.armed_confirm = bool(label)
        if not label and self.field_value():
            label = self._mark("", PLACE_BID, "final", scope="field")
        return label

    def aim(self) -> str | None:
        """Locate the armed button just before firing. Returns the origin it posts to."""
        self.target = self.tab.run_js(_TARGET)
        return self.target and self.target["origin"]

    # The critical moment

    def ping(self, origin: str) -> float | None:
        """Round trip to an origin in seconds, warming the connection."""
        ms = self.tab.run_js(_PING, origin, timeout=5)
        return ms / 1000 if ms is not None else None

    def fire(self) -> None:
        """Click the armed button with real (trusted) mouse events."""
        x, y = self.target["x"], self.target["y"]
        for kind in ("mousePressed", "mouseReleased"):
            self.tab.run_cdp(
                "Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1
            )

    def confirm_if_asked(self, timeout: float) -> str | None:
        """After submitting, click a confirmation step if eBay shows one."""
        label = self._wait_for(lambda: self._mark(CONFIRM_IDS, CONFIRM, "confirm"), timeout)
        if label:
            self._click("confirm")
        return label

    def timing(self, since_ms: float) -> dict | None:
        """Request and response times of the bid, in system-clock Unix ms."""
        return self._wait_for(lambda: self.tab.run_js(_TIMING, since_ms), 5)

    def close(self) -> None:
        self.tab.browser.quit()
