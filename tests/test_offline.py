"""Parsing and timing, with data captured from real eBay pages and responses."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from ebay_sniper import browser, cli, clock, page

END = datetime(2026, 12, 6, 19, 38, 42, tzinfo=UTC)
# The end time as it appears in item pages, on every eBay site.
ITEM_HTML = [
    '"endTime":{"_type":"TimerModel","endTime":{"value":"2026-12-06T19:38:42.000Z"}',
    '"listingLifecycle":{"endDate":"2026-12-06T19:38:42.000Z"}',
]
# From a real confirm-bid response.
RLOGID = "t6lc%60bqsobtfiiw%3F%3Checcuulcp%60jhs.s4*6012e13c7%3D%2B-1a22c776ff7-0x402"
CONFIRM_BODY = {
    "model": {
        "modules": {
            "BID_FALLBACK_ERROR": {"message": {"messageType": "ERROR", "title": {}}},
            "BID_STATUS": {
                "message": {
                    "messageType": "SUCCESS",
                    "title": {"textSpans": [{"text": "You're the highest bidder."}]},
                }
            },
            "BID_SEMANTIC_DATA": {
                "viewerItemRelation": "HIGHBIDDER",
                "currentPrice": {"value": 113.04, "currency": "USD"},
                "maximumBid": {"value": 115, "currency": "USD"},
            },
        }
    }
}


def test_item_url():
    for link, host in [
        ("https://www.ebay.com/itm/123456789012", "www.ebay.com"),
        ("https://m.ebay.co.uk/itm/a-title/123456789012?x=1&y=2", "www.ebay.co.uk"),
        ("https://befr.ebay.be/itm/123456789012", "befr.ebay.be"),
        ("https://ebay.com.au/itm/123456789012", "www.ebay.com.au"),
    ]:
        assert page.parse_item_url(link) == (host, "123456789012")
    for bad in ["https://www.ebay.com/sch/i.html", "https://example.com/itm/123456789012"]:
        with pytest.raises(ValueError):
            page.parse_item_url(bad)


@pytest.mark.parametrize("html", ITEM_HTML)
def test_end_time(html):
    assert page.find_end_time(html) == END


def test_no_end_time():
    assert page.find_end_time("<html></html>") is None


def test_local_time():
    now = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)
    assert page.parse_local_time("19:38:42", now) == END
    with pytest.raises(ValueError):
        page.parse_local_time("tomorrow", now)


def test_amounts():
    assert page.parse_amount("120,5") == Decimal("120.50")
    assert page.parse_amount("1200") == Decimal("1200.00")
    for bad in ["0", "1.234", "1,200", "1.200", "1,200.50", "abc", ""]:
        with pytest.raises(ValueError):
            page.parse_amount(bad)
    assert page.format_amount(Decimal(120)) == "120"
    assert page.format_amount(Decimal("1200.50"), ",") == "1200,50"
    # The amount check before bidding, whatever the site's number format.
    for shown in ["1.200,50", "1,200.50", "US $1,200.50"]:
        assert page.amount_in_text(f"Max bid {shown}", Decimal("1200.50")), shown
    assert not page.amount_in_text("Max bid US $1,201.50", Decimal("1200.50"))


def test_ntp_offset():
    # Server 2 s ahead, 100 ms round trip, 10 ms spent on the server.
    offset, delay = clock.ntp_offset(t1=100.0, t2=102.045, t3=102.055, t4=100.1)
    assert (offset, delay) == pytest.approx((2.0, 0.09))


def test_ebay_response():
    assert browser.server_time({"rlogid": RLOGID}) == 1796042354.679
    assert browser.server_time({}) is None
    assert browser.bid_outcome({"model": {"modules": None}})["message"] == ""
    assert browser.bid_outcome(CONFIRM_BODY) == {
        "status": "SUCCESS",
        "message": "You're the highest bidder.",
        "relation": "HIGHBIDDER",
        "price": "USD 113.04",
        "maximum": 115,
    }


def test_bid_timing():
    synced = clock.Clock(offset=0.0, uncertainty=0.005)
    # Review sent at 100.000, received by eBay at 100.180, answered at 101.990.
    review = {"sent": 100_000.0, "answered": 101_990.0, "arrived": 100.180}
    lead, latency, processing = cli.plan([review], synced)
    assert latency == pytest.approx(0.18)
    assert processing == pytest.approx(1.63 + cli.CONFIRM_EXTRA)
    assert lead == pytest.approx(cli.CLICK_COST + latency + processing + 0.005 + cli.SAFETY)
    assert cli.plan([], synced) == (cli.UNMEASURED_LEAD + 0.005, None, None)
    # A sample that can't be right (answered before it was sent) is ignored.
    assert cli.plan([{**review, "answered": 99_000.0}], synced)[1] is None
