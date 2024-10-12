"""Live check against a real eBay auction. It never confirms a bid.

Run it on an auction you're signed in for, with a maximum at or above the
minimum bid:

    EBAY_ITEM=https://www.ebay.com/itm/... EBAY_MAX=25 uv run pytest tests/test_live.py -s

It goes through eBay's real bid flow up to the confirm button, checks the
amount eBay shows, times the review request, and leaves without confirming.
"""

import os

import pytest

from ebay_sniper import cli, page
from ebay_sniper.browser import Browser
from ebay_sniper.clock import Clock

ITEM, MAX = os.environ.get("EBAY_ITEM"), os.environ.get("EBAY_MAX")
pytestmark = pytest.mark.skipif(not (ITEM and MAX), reason="set EBAY_ITEM and EBAY_MAX")


def test_real_flow_up_to_confirm():
    url = page.item_url(*page.parse_item_url(ITEM))
    amount = page.parse_amount(MAX)
    clock = Clock()
    assert clock.sync(), "no time server reachable"
    browser = Browser(None)
    try:
        browser.open(url)
        assert browser.signed_in(), "sign in to eBay in the bot's browser first"
        end = page.find_end_time(browser.html())
        assert end, "end time not found"
        assert browser.can_bid(), "bid button not found"

        problem = browser.prepare(page.format_amount(amount, browser.decimal_mark()))
        assert problem is None, f"{problem}: {browser.alerts()}"
        assert browser.armed()
        assert page.amount_in_text(browser.dialog_text(), amount), browser.dialog_text()

        lead, latency, processing = cli.plan(browser.reviews, clock)
        assert latency is not None, "the review request wasn't timed"
        print(
            f"\n{browser.title()}\nends {end}\n"
            f"eBay: {1000 * latency:.0f} ms to receive, up to {processing:.2f} s to record; "
            f"the bot would bid {lead:.2f} s before the end"
        )
        browser.open(url)  # leave without confirming
        assert not browser.armed()
    finally:
        browser.close()
