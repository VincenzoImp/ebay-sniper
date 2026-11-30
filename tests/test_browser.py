"""Browser steps against the local mock. Never opens eBay."""

import time

import pytest
from conftest import needs_browser

pytestmark = needs_browser


@pytest.mark.parametrize("flow, label", [("review", "Conferma offerta"), ("direct", "Fai offerta")])
def test_prepare_stops_before_the_bid(browser, reset, flow, label):
    reset.flow = flow
    browser.open(reset.url)
    assert browser.prepare("120,50") is None
    assert browser.arm() == label
    assert browser.armed_confirm == (flow == "review")
    assert reset.bids == []  # nothing sent while preparing


@pytest.mark.parametrize("flow", ["review", "direct"])
def test_fire_sends_one_bid(browser, reset, flow):
    reset.flow = flow
    browser.open(reset.url)
    assert browser.prepare("120,50") is None
    origin = browser.aim()
    assert origin == reset.url.split("/itm")[0]
    assert browser.ping(origin) < 1
    clicked = time.time()
    browser.fire()
    timing = browser.timing(1000 * clicked)
    assert len(reset.bids) == 1
    assert reset.bids[0][1] == "120,50"
    assert reset.bids[0][0] - clicked < 0.2
    assert timing and timing["sent"] / 1000 - clicked < 0.2


def test_signed_in_detection(browser, reset):
    browser.open(reset.url)
    assert browser.signed_in()
    reset.signed_in = False
    browser.open(reset.url)
    assert not browser.signed_in()
