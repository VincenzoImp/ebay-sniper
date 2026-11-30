# eBay Sniper

Bid your maximum on an eBay auction at the last possible moment: one bid that reaches eBay a fraction of a second before the end, too late for anyone to react.

```sh
ebay-sniper https://www.ebay.it/itm/123456789012 --max 120
```

## How it works

You set your true maximum once. eBay's [automatic bidding](https://www.ebay.com/help/buying/auctions-bidding/bidding-works?id=4014) charges you one increment over the second-highest maximum, never more than yours. Bidding at the last moment means nobody sees your bid in time to raise theirs.

The bot drives a visible Chrome, Brave, Edge or Chromium window that keeps you signed in to eBay. A minute before the end it opens the bid form, types your maximum and goes through any review step, stopping at the final button. In the last seconds it measures the connection to eBay and warms it up. It then clicks with a real mouse event, timed so the bid arrives about 0.3 s before the end. The clock is corrected against internet time servers, so your computer's clock doesn't need to be exact.

## Install

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and Chrome, Brave, Edge or Chromium.

```sh
uv tool install git+https://github.com/VincenzoImp/ebay-sniper
```

## Use

Run `ebay-sniper` with nothing and it asks for the item link and your maximum: paste the link as it is. If you pass the link on the command line, put it in single quotes, because links copied from eBay contain `&` and `?`.

1. The first time, a browser window opens. Sign in to eBay there. The bot notices when you're done and remembers the session.
2. Check the summary (item, end time, maximum) and answer `y`.
3. Leave the terminal and browser open and the computer plugged in. The bot keeps the computer awake and checks your session five minutes before the end. Ctrl+C cancels.
4. After the end it tells you whether you won, and how close to the end your bid landed.

If eBay changed its pages and the bot can't prepare the bid, it beeps and asks you to enter the amount by hand, up to the last button. It still clicks that button on time.

Options:

- `--dry-run` does everything except the final click. Use it once on a live auction to check the bot finds eBay's buttons.
- `--at 18:30:00` treats that local time as the end. Use it for a test bid on an auction that ends later (see below).
- `--browser PATH` if your browser isn't found automatically.

The bot works on every eBay site. It reads the end time from the page and uses the decimal separator of the site.

## Test bid

To see real timing, pick an auction that ends days from now, on an item you'd be glad to buy at your maximum, and run:

```sh
ebay-sniper <link> --max <amount> --at <a time a few minutes from now>
```

The bid is real and binding. The bot prints when the request was sent and when eBay answered, relative to that time. Each run is also appended to `~/.ebay-sniper/history.jsonl`.

## Notes

- eBay [allows bid sniping](https://www.ebay.com/help/buying/bidding/bid-sniping?id=4224), but its [User Agreement](https://www.ebay.com/help/policies/member-behaviour-policies/user-agreement?id=5414) prohibits automated access without eBay's permission. Use the bot for your own occasional bids and at your own risk.
- `~/.ebay-sniper/profile` holds your signed-in eBay session. Keep it private.
- All page-specific selectors are at the top of [`browser.py`](src/ebay_sniper/browser.py). The safety margin is `SAFETY` in [`cli.py`](src/ebay_sniper/cli.py).

## Develop

```sh
uv sync
uv run ruff check . && uv run ruff format --check .
uv run pytest
```

The tests run a local mock of eBay's bid flows, with and without a review step. They check that exactly one bid arrives before the mock auction's end and less than a second before it. They never contact eBay. The browser tests are skipped if no Chromium-based browser is installed.
