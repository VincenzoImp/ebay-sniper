"""One bid with your maximum on any eBay auction, too late for others to react."""

import argparse
import json
import sys
import time
from datetime import datetime
from importlib.metadata import version

from DrissionPage.errors import BaseError

from . import page
from .awake import keep_awake
from .browser import DEFAULT_PROFILE, Browser
from .clock import Clock

PREPARE = 60  # seconds before the end: prepare the bid again and time eBay's review step
SESSION_CHECK = 300  # seconds before the end: make sure the eBay session is still alive
# eBay records a bid while processing it, 1.3-1.6 s after the request arrives and
# before it answers (measured with real bids). Confirming takes eBay about 0.4 s
# longer than reviewing, so the bot times the review request and adds:
CONFIRM_EXTRA = 0.40  # seconds
SAFETY = 0.15  # seconds of margin
CLICK_COST = 0.01  # seconds from the click to the request leaving the browser
UNMEASURED_LEAD = 2.5  # seconds before the end, if the review request couldn't be timed
HISTORY = DEFAULT_PROFILE.parent / "history.jsonl"


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    state = {"fired": False, "browser": None}
    try:
        return run(args, state)
    except (KeyboardInterrupt, EOFError):
        print("\nStopped." + ("" if state["fired"] else " No bid was sent."))
        return 130
    except (ValueError, RuntimeError, BaseError) as error:
        print(f"\nError: {error}", file=sys.stderr)
        return 2
    finally:
        if state["browser"]:
            state["browser"].close()


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="ebay-sniper", description=__doc__)
    parser.add_argument("url", nargs="?", help="eBay item link (asked if missing)")
    parser.add_argument("--max", help="your maximum bid, such as 120 or 120.50 (asked if missing)")
    parser.add_argument(
        "--at",
        metavar="HH:MM:SS",
        help="for a test: treat this local time as the end of the auction. The bid is real.",
    )
    parser.add_argument("--browser", help="path to the browser, if none is found automatically")
    parser.add_argument("--version", action="version", version=version("ebay-sniper"))
    return parser.parse_args(argv)


def run(args, state) -> int:
    url = args.url or input("eBay item link: ")
    host, item_id = page.parse_item_url(url)
    amount = page.parse_amount(args.max or input("Your maximum bid: "))
    url = page.item_url(host, item_id)

    clock = Clock()
    if clock.sync():
        print(f"Clock checked: off by {clock.offset:+.3f} s, corrected.")
    else:
        print("No time server reachable: using the system clock with a wider margin.")

    browser = state["browser"] = Browser(args.browser)
    browser.open(url)
    if not browser.signed_in():
        print(f"Sign in to eBay ({host}) in the browser window. Waiting…")
        browser.wait_for_sign_in(url)
        print("Signed in.")

    real_end = page.find_end_time(browser.html())
    if args.at:
        end = page.parse_local_time(args.at).timestamp()
    elif real_end:
        end = real_end.timestamp()
    else:
        raise RuntimeError("Couldn't find the end time on the page. Is this an auction?")
    if end - clock.now() < PREPARE / 2:  # no time left to rehearse, then prepare again
        raise ValueError(f"Ends at {local(end)}: too soon to schedule a bid.")
    amount_text = page.format_amount(amount, browser.decimal_mark())

    print("Rehearsing the bid on eBay (nothing is confirmed)…")
    if problem := check(browser, amount, amount_text):
        raise RuntimeError(f"eBay won't take this bid: {problem}.")
    browser.open(url)  # leave the review step without confirming

    print(f"\n  Item     {browser.title()}")
    print(f"  Ends     {local(end)}  (in {duration(end - clock.now())})")
    if args.at and real_end:
        print(f"           the auction itself ends {local(real_end.timestamp())}")
    print(f"  Maximum  {amount_text}, one bid about 2 s before the end")
    if input("\nPlace this bid? [y/N] ").strip().lower() not in {"y", "yes"}:
        print("Not scheduled.")
        return 1
    print("\nScheduled. Keep this window, the browser and the computer on. Ctrl+C cancels.")
    if not keep_awake():
        print("Make sure the computer doesn't go to sleep before the end.")
    print()

    if end - clock.now() > SESSION_CHECK + 30:  # skip it if the bid was just scheduled
        wait_until(clock, end - SESSION_CHECK, "checking your eBay session")
        browser.open(url)
        if not browser.signed_in():
            print("\aYour eBay session expired. Sign in again in the browser window.")
            browser.wait_for_sign_in(url)

    wait_until(clock, end - PREPARE, "preparing the bid")
    clock.sync()
    browser.open(url)
    browser.reviews.clear()  # time eBay as it is now, not at the rehearsal
    if not get_ready(browser, amount, amount_text, clock, end):
        print("No bid was sent.")
        return 1

    lead, latency, processing = plan(browser.reviews, clock)
    fire_at = end - lead
    if latency is None:
        print(f"Ready. Couldn't measure eBay's delay: bidding {lead:.2f} s before the end.")
    else:
        print(
            f"Ready. eBay takes {1000 * latency:.0f} ms to receive the bid and up to "
            f"{processing:.2f} s to record it: bidding {lead:.2f} s before the end."
        )

    wait_until(clock, fire_at - 4)
    browser.warm()
    wait_until(clock, fire_at - 0.8)
    if not browser.aim():
        print("eBay's confirm button disappeared. No bid was sent.")
        return 1
    wait_until(clock, fire_at)
    if clock.now() > fire_at + 0.05:  # the computer slept, or a page was slow
        print("Too late to bid in time. No bid was sent.")
        return 1
    clicked = clock.now()
    browser.fire()
    state["fired"] = True

    outcome = {}
    try:
        outcome = browser.result()
    finally:
        log(
            item=item_id,
            host=host,
            max=str(amount),
            end=end,
            clicked=clicked,
            lead=lead,
            reviews=browser.reviews,
            clock_offset=clock.offset,
            outcome=outcome,
        )
    print(f"Bid sent {from_end(clicked, end)}.")
    if outcome.get("arrived"):
        print(f"eBay received it {from_end(outcome['arrived'], end)}.")
    if outcome.get("answered"):
        print(f"eBay answered {from_end(outcome['answered'] / 1000 + clock.offset, end)}.")
    if outcome.get("message"):
        print(f"eBay says: {outcome['message']}")
    if outcome.get("price"):
        print(f"Current price: {outcome['price']}.")
    if not outcome:
        print("No answer from eBay was seen. Check the auction on eBay.")
    return 0


def plan(reviews: list[dict], clock: Clock) -> tuple[float, float | None, float | None]:
    """How long before the end to click, from the timed review requests.

    Returns (lead, network latency, processing time), all in seconds.
    """
    samples = []
    for review in reviews:
        sent = review["sent"] / 1000 + clock.offset
        answered = review["answered"] / 1000 + clock.offset
        latency = review["arrived"] - sent
        processing = answered - review["arrived"] - latency
        if 0 < latency < 5 and 0 < processing < 10:
            samples.append((latency, processing))
    if not samples:
        return UNMEASURED_LEAD + clock.uncertainty, None, None
    latency = max(s[0] for s in samples)
    processing = max(s[1] for s in samples) + CONFIRM_EXTRA
    return CLICK_COST + latency + processing + clock.uncertainty + SAFETY, latency, processing


def check(browser, amount, amount_text) -> str | None:
    """Go to eBay's confirm button with the amount. Returns what went wrong, if anything."""
    problem = browser.prepare(amount_text)
    if not problem and not page.amount_in_text(browser.dialog_text(), amount):
        problem = "the amount isn't shown in the review step"
    if problem:
        for alert in browser.alerts():
            print(f"eBay says: {alert}")
    return problem


def get_ready(browser, amount, amount_text, clock, end) -> bool:
    """Stop at eBay's confirm button with the amount, or let the user get there."""
    if not (problem := check(browser, amount, amount_text)):
        return True
    print(
        f"\a\nCouldn't prepare the bid ({problem}).\n"
        f"To bid anyway, enter {amount_text} in the browser and go on until eBay's confirm\n"
        "button, without clicking it. The bot will click it on time."
    )
    while clock.now() < end - UNMEASURED_LEAD - 1:
        time.sleep(0.5)
        if browser.armed() and page.amount_in_text(browser.dialog_text(), amount):
            return True
    return False


def wait_until(clock: Clock, moment: float, what: str | None = None) -> None:
    """Sleep until a corrected Unix time, showing a countdown if `what` is given.

    Follows the wall clock, so the target holds even if the computer sleeps;
    the last 2 s use a precise counter.
    """
    while (left := moment - clock.now()) > 2:
        if what:
            print(f"\r{duration(left)} until {what}   ", end="", flush=True)
        time.sleep(min(left - 2, 1))
    if what:
        print("\r" + " " * 60 + "\r", end="", flush=True)
    target = time.perf_counter() + moment - clock.now()
    while (left := target - time.perf_counter()) > 0.02:
        time.sleep(left - 0.02)
    while time.perf_counter() < target:
        pass


def log(**entry) -> None:
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    with HISTORY.open("a", encoding="utf-8") as file:
        file.write(json.dumps(entry, default=str) + "\n")


def from_end(moment: float, end: float) -> str:
    left = end - moment
    return f"{left:.3f} s before the end" if left >= 0 else f"{-left:.3f} s after the end"


def local(moment: float) -> str:
    return datetime.fromtimestamp(moment).strftime("%a %d %b %H:%M:%S")


def duration(seconds: float) -> str:
    seconds = int(seconds)
    days, rest = divmod(seconds, 86400)
    clock = f"{rest // 3600:d}:{rest % 3600 // 60:02d}:{rest % 60:02d}"
    return f"{days}d {clock}" if days else clock
