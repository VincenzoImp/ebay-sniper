"""A local stand-in for eBay: item page, bid flows and a log of bid arrivals."""

import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from ebay_sniper.browser import Browser, find_browser

HEADLESS = bool(os.environ.get("CI"))

ITEM = """<!doctype html><meta charset="utf-8"><title>Mock auction</title>
<script>{{"endTime":{{"value":"{end}"}}}}</script>
{signin}<p>{status}</p>
<a id="bidBtn_btn" href="#" onclick="setTimeout(() => layer.hidden = false, 200); return false">
Fai un'offerta</a>
<div id="layer" role="dialog" hidden>
  <form method="{method}" action="{action}">
    <input name="maxbid" aria-label="Offerta massima"><button type="submit">{submit}</button>
  </form>
</div>"""

REVIEW = """<!doctype html><meta charset="utf-8"><title>Review</title>
<p>La tua offerta massima: EUR {amount}</p>
<form method="post" action="/bid"><input type="hidden" name="maxbid" value="{amount}">
<button id="confirmBid">Conferma offerta</button></form>"""


class Mock:
    def __init__(self):
        self.end = time.time() + 3600
        self.flow = "review"
        self.signed_in = True
        self.bids = []  # (arrival unix time, amount)

    def item(self):
        review = self.flow == "review"
        end = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(self.end))
        end += f".{int(self.end % 1 * 1000):03d}Z"
        return ITEM.format(
            end=end,
            signin="" if self.signed_in else '<a href="https://signin.ebay.it/x">Accedi</a>',
            status="Hai vinto" if self.bids else "",
            method="get" if review else "post",
            action="/review" if review else "/bid",
            submit="Rivedi offerta" if review else "Fai offerta",
        )


@pytest.fixture(scope="session")
def mock():
    state = Mock()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parts = urlsplit(self.path)
            if parts.path == "/robots.txt":
                return self.reply("User-agent: *", "text/plain")
            if parts.path == "/review":
                amount = parse_qs(parts.query)["maxbid"][0]
                return self.reply(REVIEW.format(amount=amount))
            return self.reply(state.item())

        def do_POST(self):
            arrival = time.time()
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            state.bids.append((arrival, parse_qs(body)["maxbid"][0]))
            self.reply("<title>Bid placed</title><p>Offerta registrata</p>")

        def reply(self, body, kind="text/html"):
            self.send_response(200)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state.url = f"http://127.0.0.1:{server.server_port}/itm/123456789012"
    yield state
    server.shutdown()


@pytest.fixture
def reset(mock):
    mock.bids.clear()
    mock.signed_in = True
    return mock


needs_browser = pytest.mark.skipif(not find_browser(), reason="no Chromium-based browser")


@pytest.fixture(scope="module")
def browser(tmp_path_factory):
    b = Browser(None, tmp_path_factory.mktemp("profile"), headless=HEADLESS)
    yield b
    b.close()
