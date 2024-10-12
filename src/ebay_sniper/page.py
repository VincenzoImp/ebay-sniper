"""Pure helpers: item URLs, auction end times, bid amounts."""

import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

ITEM_PATH = re.compile(r"/itm/(?:[^/]+/)?(\d{9,15})/?")
# www.ebay.com, ebay.co.uk, m.ebay.de, befr.ebay.be, cafr.ebay.ca, …
EBAY_HOST = re.compile(r"(?:[a-z]+\.)?ebay\.[a-z]{2,3}(?:\.[a-z]{2})?")
AMOUNT = re.compile(r"\d+(?:[.,]\d{1,2})?")

# Item pages on every eBay site carry the end time in their inline data, e.g.
# "endTime":{"value":"2026-12-06T19:38:42.000Z"} or "endDate":"2026-12-06T19:38:42.000Z".
END_TIME = re.compile(
    r'"(?:endTime|endDate)"\s*:\s*(?:\{\s*"value"\s*:\s*)?"(\d{4}-\d\d-\d\dT[\d:.]+(?:Z|[+-]\d\d:?\d\d))"'
)


def parse_item_url(url: str) -> tuple[str, str]:
    """Return (host, item id) for an eBay item link, e.g. ("www.ebay.co.uk", "1234567890")."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").removeprefix("m.")
    match = ITEM_PATH.search(parts.path)
    if parts.scheme not in {"http", "https"} or not EBAY_HOST.fullmatch(host) or not match:
        raise ValueError(f"Not an eBay item link: {url}")
    return ("www." + host if host.startswith("ebay.") else host), match.group(1)


def item_url(host: str, item_id: str) -> str:
    return f"https://{host}/itm/{item_id}"


def find_end_time(html: str) -> datetime | None:
    """The auction end time from an item page, or None."""
    for match in END_TIME.finditer(html):
        try:
            return datetime.fromisoformat(match.group(1)).astimezone(UTC)
        except ValueError:
            continue
    return None


def parse_local_time(text: str, now: datetime | None = None) -> datetime:
    """Parse "HH:MM[:SS]", today in the local time zone."""
    now = now or datetime.now().astimezone()
    try:
        clock = datetime.strptime(text.strip(), "%H:%M:%S" if text.count(":") == 2 else "%H:%M")
    except ValueError:
        raise ValueError(f"Unrecognized time: {text!r}. Use HH:MM:SS.") from None
    value = now.replace(hour=clock.hour, minute=clock.minute, second=clock.second, microsecond=0)
    return value.astimezone(UTC)


def parse_amount(text: str) -> Decimal:
    """Parse an amount such as 120, 120.5 or 120,50. Thousands separators are refused."""
    if (
        not AMOUNT.fullmatch(text.strip())
        or (value := Decimal(text.strip().replace(",", "."))) <= 0
    ):
        raise ValueError(f"Invalid amount: {text!r}. Use digits only, such as 1200 or 1200.50.")
    return value.quantize(Decimal("0.01"))


def format_amount(amount: Decimal, decimal_mark: str = ".") -> str:
    """The amount as typed into eBay's bid field: no decimals when whole."""
    if amount == amount.to_integral_value():
        return str(int(amount))
    return f"{amount:.2f}".replace(".", decimal_mark)


def same_amount(shown: str, amount: Decimal) -> bool:
    """True if a number as shown on a page equals the amount, whatever the separators."""
    digits = re.sub(r"[^\d,.]", "", shown or "")
    if not digits:
        return False
    # A final separator followed by one or two digits is the decimal mark.
    match = re.fullmatch(r"(.*?)(?:[.,](\d{1,2}))?", digits)
    whole = re.sub(r"[.,]", "", match.group(1))
    try:
        return Decimal(f"{whole or 0}.{match.group(2) or 0}") == amount
    except InvalidOperation:
        return False


def amount_in_text(text: str, amount: Decimal) -> bool:
    """True if any number in the text equals the amount."""
    return any(same_amount(token, amount) for token in re.findall(r"\d[\d.,]*", text or ""))
