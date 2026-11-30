from datetime import UTC, datetime
from decimal import Decimal

import pytest

from ebay_sniper import page


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://www.ebay.it/itm/123456789012", ("it", "123456789012")),
        ("https://www.ebay.co.uk/itm/some-title/123456789012?hash=x", ("co.uk", "123456789012")),
        ("https://m.ebay.de/itm/123456789012", ("de", "123456789012")),
        ("https://ebay.com/itm/123456789012/", ("com", "123456789012")),
    ],
)
def test_parse_item_url(url, expected):
    assert page.parse_item_url(url) == expected


@pytest.mark.parametrize(
    "url", ["https://www.ebay.it/sch/i.html", "https://evil.com/itm/123456789012", "ebay.it/itm/1"]
)
def test_parse_item_url_rejects(url):
    with pytest.raises(ValueError):
        page.parse_item_url(url)


END = datetime(2026, 12, 1, 17, 20, 5, tzinfo=UTC)


@pytest.mark.parametrize(
    "html",
    [
        '<script>{"endTime":{"_type":"DateTime","value":"2026-12-01T17:20:05.000Z"}}</script>',
        '<script>{"endDate":"2026-12-01T18:20:05+01:00"}</script>',
        f'<script>{{"auctionEndTime":{int(END.timestamp() * 1000)}}}</script>',
        f'<span class="timer" data-end="{int(END.timestamp() * 1000)}"></span>',
        (
            '<script type="application/ld+json">{"offers":{"priceValidUntil":"2026-12-01T17:20:05Z"}}'
            "</script>"
        ),
    ],
)
def test_find_end_time(html):
    assert page.find_end_time(html) == END


def test_find_end_time_ignores_dates_without_time():
    assert page.find_end_time('{"endDate":"2026-12-01T00:00:00Z"}') is None
    assert page.find_end_time("<html></html>") is None


def test_parse_local_time():
    now = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    assert page.parse_local_time("17:20:05", now) == END
    assert page.parse_local_time("2026-12-01 17:20:05", now) == END
    with pytest.raises(ValueError):
        page.parse_local_time("tomorrow", now)


def test_amounts():
    assert page.parse_amount("120,5") == Decimal("120.50")
    for bad in ["0", "-1", "1.234", "abc", "nan"]:
        with pytest.raises(ValueError):
            page.parse_amount(bad)
    assert page.format_amount(Decimal("1200.50"), "it") == "1200,50"
    assert page.format_amount(Decimal("1200.50"), "com") == "1200.50"
    for shown in ["1200,50", "1.200,50", "1,200.50", "EUR 1200.5", "1200.50"]:
        assert page.same_amount(shown, Decimal("1200.50")), shown
    assert not page.same_amount("1200", Decimal("1200.50"))
    assert not page.same_amount("", Decimal(1))
