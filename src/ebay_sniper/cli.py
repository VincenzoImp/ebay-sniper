"""ebay-sniper: one maximum bid, landing at eBay as late as safely possible."""

import argparse
import json
import re
import sys
import time
from datetime import UTC, datetime

from . import page
from .awake import keep_awake
from .browser import DEFAULT_PROFILE, OUTBID, WON, Browser
from .clock import Clock

PREPARE = 60  # seconds before the end: open the form and reach the final click
SESSION_CHECK = 300  # seconds before the end: make sure the eBay session is alive
PINGS = 6  # round trips measured in the last seconds, one per second
# How much earlier than the end the bid must reach eBay. Calibrate it with real
# test bids (see README) before lowering it.
SAFETY = 0.30
CLICK_COST = 0.03  # measured: trusted click to request on the wire
HISTORY = DEFAULT_PROFILE.parent / "history.jsonl"


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    state = {"fired": False}
    try:
        return run(args, state)
    except KeyboardInterrupt:
        print("\nStopped." + ("" if state["fired"] else " No bid was sent."))
        return 130
    except (ValueError, RuntimeError) as error:
        print(f"\nError: {error}", file=sys.stderr)
        return 2


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="ebay-sniper",
        description="Bid your maximum on an eBay auction at the last possible moment.",
    )
    parser.add_argument("url", nargs="?", help="eBay item link (asked if missing)")
    parser.add_argument("--max", help="your maximum bid, e.g. 120 or 120.50 (asked if missing)")
    parser.add_argument(
        "--at",
        metavar="TIME",
        help="treat this local time as the end instead of the auction's own, "
        "e.g. 18:30:00 (for test bids)",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="do everything except the final click"
    )
    parser.add_argument("--browser", help="path to the browser, if none is found automatically")
    return parser.parse_args(argv)


def run(args, state) -> int:
    url = args.url or input("eBay item link: ")
    site, item_id = page.parse_item_url(url)
    amount = page.parse_amount(args.max or input("Your maximum bid: "))
    amount_text = page.format_amount(amount, site)
    url = page.item_url(site, item_id)

    clock = Clock()
    print("Checking your clock…", end=" ", flush=True)
    if clock.sync():
        print(f"off by {clock.offset:+.3f} s, corrected.")
    else:
        print("no time server reachable; using the system clock with a wider margin.")

    browser = Browser(args.browser, DEFAULT_PROFILE)
    browser.open(url)
    if not browser.signed_in():
        print("Sign in to eBay in the browser window. Waiting…")
        browser.wait_for_sign_in(url)
        print("Signed in.")

    end = read_end(args.at, browser.html())
    if end - clock.now() < 15:
        raise ValueError(f"The auction ends at {local(end)}: too late to schedule a bid.")
    if not browser.can_bid():
        print("Warning: no bid button found on the page. If the bot can't prepare the bid")
        print("automatically, it will ask you to do it by hand.")

    print(f"\n  Item     {browser.title()}")
    print(f"  Ends     {local(end)}  (in {duration(end - clock.now())})")
    print(f"  Maximum  {amount_text}")
    print("  Bid      one bid, timed to reach eBay just before the end")
    if args.dry_run:
        print("  Mode     dry run: no bid will be sent")
    print("\nKeep this window and the browser open, and the computer plugged in.")
    if input("Schedule this bid? [y/N] ").strip().lower() not in {"y", "yes", "s", "si", "sì"}:
        print("Not scheduled.")
        return 1
    keep_awake()
    print("Scheduled. Ctrl+C cancels.\n")

    if end - clock.now() > SESSION_CHECK + 30:
        wait_until(clock, end - SESSION_CHECK, "checking your eBay session")
        browser.open(url)
        if not browser.signed_in():
            print("\aYour eBay session expired. Sign in again in the browser window.")
            browser.wait_for_sign_in(url)

    wait_until(clock, end - PREPARE, "preparing the bid")
    clock.sync()
    browser.open(url)
    label = prepare(browser, amount, amount_text, clock, end)
    if not label:
        print("Nothing to click in time. No bid was sent.")
        return 1
    print(f"Ready: '{label}' with {amount_text}.")

    rtts = []
    for i in range(PINGS):
        wait_until(clock, end - PINGS - 3 + i, "measuring the connection", quiet=True)
        origin = browser.aim()
        if origin and (rtt := browser.ping(origin)) is not None:
            rtts.append(rtt)
    rtt = max(rtts) if rtts else 0.5
    lead = SAFETY + CLICK_COST + rtt + clock.uncertainty
    fire_at = end - lead
    print(f"Connection to eBay: {1000 * rtt:.0f} ms. Clicking {lead:.2f} s before the end.")

    if args.dry_run:
        print("Dry run: everything is ready, stopping before the click. No bid was sent.")
        return 0

    wait_until(clock, fire_at - 0.8, "submitting", quiet=True)
    origin = browser.aim()
    if not origin:
        print("The bid button disappeared. No bid was sent.")
        return 1
    browser.ping(origin)  # keep the connection warm
    wait_until(clock, fire_at, "submitting", quiet=True)
    if clock.now() > end - CLICK_COST:
        print("Too late to click before the end. No bid was sent.")
        return 1
    system_click = time.time()
    browser.fire()
    state["fired"] = True
    clicked = system_click + clock.offset

    extra = None if browser.armed_confirm else browser.confirm_if_asked(timeout=lead + 2)
    print(f"Clicked '{label}' {clicked - end:+.3f} s from the end.")
    if extra:
        print(f"eBay asked for confirmation; clicked '{extra}' too.")
    timing = browser.timing(1000 * system_click)
    if timing:
        sent = timing["sent"] / 1000 + clock.offset
        answered = timing["answered"] / 1000 + clock.offset
        print(f"Request sent {sent - end:+.3f} s, eBay answered {answered - end:+.3f} s.")

    wait_until(clock, end + 3, "checking the result", quiet=True)
    browser.open(url)
    result = outcome(browser.text())
    messages = {"won": "You won.", "outbid": "You were outbid."}
    print(messages.get(result, "Auction over. Check the result on eBay."))
    log(
        item=item_id,
        site=site,
        max=str(amount),
        end=end,
        clicked=clicked,
        lead=lead,
        rtts=rtts,
        clock_offset=clock.offset,
        clock_synced=clock.synced,
        confirm_step=bool(extra),
        timing=timing,
        result=result,
    )
    return 0


def read_end(at, html) -> float:
    if at:
        return page.parse_local_time(at).timestamp()
    end = page.find_end_time(html)
    if end is None:
        print("Couldn't read the end time from the page.")
        end = page.parse_local_time(input("End time shown by eBay (HH:MM:SS): "))
    return end.timestamp()


def prepare(browser, amount, amount_text, clock, end) -> str | None:
    """Arm the final click automatically, or wait for the user to prepare it."""
    problem = browser.prepare(amount_text)
    label = None if problem else checked(browser, amount)
    if label:
        return label
    print(
        f"\a\nCouldn't prepare the bid automatically ({problem or 'amount not confirmed'}).\n"
        f"In the browser, enter {amount_text} and go as far as the last button, "
        "without clicking it.\nThe bot will find that button and click it on time."
    )
    while clock.now() < end - 2:
        time.sleep(0.5)
        if label := checked(browser, amount):
            return label
    return None


def checked(browser, amount) -> str | None:
    """The armed button label, if the page shows the right amount."""
    label = browser.arm()
    if not label:
        return None
    value = browser.field_value()
    shown = value if value is not None else browser.text()
    if not page.amount_in_text(shown, amount):
        print(f"\rThe page doesn't show {amount}; waiting.", end="", flush=True)
        return None
    return label


def outcome(text: str) -> str | None:
    if re.search(WON, text, re.IGNORECASE):
        return "won"
    if re.search(OUTBID, text, re.IGNORECASE):
        return "outbid"
    return None


def wait_until(clock: Clock, moment: float, what: str, quiet: bool = False) -> None:
    """Sleep until a corrected Unix time; the last stretch is a busy wait."""
    target = time.monotonic() + (moment - clock.now())
    while (left := target - time.monotonic()) > 0.02:
        if not quiet and left > 1:
            print(f"\r{duration(left)} until {what}   ", end="", flush=True)
        time.sleep(min(left - 0.02, 1))
    while time.monotonic() < target:
        pass
    if not quiet:
        print("\r" + " " * 70 + "\r", end="", flush=True)


def log(**entry) -> None:
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    with HISTORY.open("a") as file:
        file.write(json.dumps(entry, default=str) + "\n")


def local(moment: float) -> str:
    return datetime.fromtimestamp(moment, UTC).astimezone().strftime("%a %d %b %H:%M:%S")


def duration(seconds: float) -> str:
    seconds = int(seconds)
    days, rest = divmod(seconds, 86400)
    clock = f"{rest // 3600:d}:{rest % 3600 // 60:02d}:{rest % 60:02d}"
    return f"{days}d {clock}" if days else clock
