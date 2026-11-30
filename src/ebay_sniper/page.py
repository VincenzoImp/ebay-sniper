"""Pure helpers: item URLs, auction end times, bid amounts."""

import json
import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

ITEM_PATH = re.compile(r"/itm/(?:[^/]+/)?(\d{9,15})/?")

# Sites whose bid field expects a decimal comma.
COMMA_SITES = {"it", "de", "fr", "es", "nl", "at", "be", "pl"}

# Ways an item page has exposed its end time: ISO strings and epoch milliseconds
# inside inline JSON. The first plausible match wins; the CLI asks the user to
# confirm it against the page.
END_PATTERNS = [
    re.compile(
        r'"(?:endTime|endDate|auctionEndTime|itemEndDate|endTimeUTC)"\s*:\s*'
        r'(?:\{[^{}]*?"value"\s*:\s*)?"?([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+(?:Z|[+-][0-9:]+)?|[0-9]{13})'
    ),
    re.compile(r'data-(?:end|endtime|end-time)="([0-9]{13})"'),
]


def parse_item_url(url: str) -> tuple[str, str]:
    """Return (site, item id) for an eBay item URL, e.g. ("it", "1234567890")."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").removeprefix("www.").removeprefix("m.")
    match = ITEM_PATH.search(parts.path)
    if parts.scheme not in {"http", "https"} or not host.startswith("ebay.") or not match:
        raise ValueError(f"Not an eBay item URL: {url}")
    return host.removeprefix("ebay."), match.group(1)


def item_url(site: str, item_id: str) -> str:
    return f"https://www.ebay.{site}/itm/{item_id}"


def find_end_time(html: str) -> datetime | None:
    """Find the auction end time in an item page, or None."""
    for line in _json_ld(html):
        if isinstance(line, dict):
            offers = line.get("offers")
            for offer in offers if isinstance(offers, list) else [offers]:
                if isinstance(offer, dict) and offer.get("priceValidUntil"):
                    value = _parse_time(offer["priceValidUntil"])
                    if value:
                        return value
    for pattern in END_PATTERNS:
        for match in pattern.finditer(html):
            value = _parse_time(match.group(1))
            if value:
                return value
    return None


def _json_ld(html):
    for block in re.findall(
        r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', html, re.DOTALL
    ):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        yield from data if isinstance(data, list) else [data]


def _parse_time(raw: str) -> datetime | None:
    try:
        if raw.isdigit():
            return datetime.fromtimestamp(int(raw) / 1000, UTC)
        value = datetime.fromisoformat(raw)
    except (ValueError, OverflowError):
        return None
    # A date without a time of day is not an auction deadline.
    if value.tzinfo is None or (value.hour, value.minute, value.second) == (0, 0, 0):
        return None
    return value.astimezone(UTC)


def parse_local_time(text: str, now: datetime | None = None) -> datetime:
    """Parse "HH:MM:SS" (today) or "YYYY-MM-DD HH:MM:SS" in the local time zone."""
    now = now or datetime.now().astimezone()
    text = text.strip()
    try:
        if len(text) <= 8:
            clock = datetime.strptime(text, "%H:%M:%S" if text.count(":") == 2 else "%H:%M")
            value = now.replace(
                hour=clock.hour, minute=clock.minute, second=clock.second, microsecond=0
            )
        else:
            value = datetime.fromisoformat(text)
            if value.tzinfo is None:
                value = value.replace(tzinfo=now.tzinfo)
    except ValueError:
        raise ValueError(f"Unrecognised time: {text!r}. Use HH:MM:SS or YYYY-MM-DD HH:MM:SS.")
    return value.astimezone(UTC)


def parse_amount(text: str) -> Decimal:
    try:
        value = Decimal(text.replace(",", "."))
    except InvalidOperation:
        raise ValueError(f"Invalid amount: {text!r}")
    if not value.is_finite() or value <= 0 or value != value.quantize(Decimal("0.01")):
        raise ValueError(f"Invalid amount: {text!r}")
    return value.quantize(Decimal("0.01"))


def format_amount(amount: Decimal, site: str) -> str:
    text = f"{amount:.2f}"
    return text.replace(".", ",") if site in COMMA_SITES else text


def same_amount(field_value: str, amount: Decimal) -> bool:
    """True if a bid field shows the amount, whatever the separators."""
    digits = re.sub(r"[^\d,.]", "", field_value or "")
    if not digits:
        return False
    # The last separator followed by one or two digits is the decimal mark.
    match = re.fullmatch(r"(.*?)(?:[.,](\d{1,2}))?", digits)
    whole = re.sub(r"[.,]", "", match.group(1))
    try:
        return Decimal(f"{whole or 0}.{match.group(2) or 0}") == amount
    except InvalidOperation:
        return False


def amount_in_text(text: str, amount: Decimal) -> bool:
    """True if any number in the text equals the amount, whatever the separators."""
    return any(same_amount(token, amount) for token in re.findall(r"\d[\d.,]*", text or ""))
