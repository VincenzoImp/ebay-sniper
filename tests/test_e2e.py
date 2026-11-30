"""The whole command against the local mock, with real timing."""

import builtins
import functools

import pytest
from conftest import HEADLESS, needs_browser

from ebay_sniper import cli, page
from ebay_sniper.browser import Browser
from ebay_sniper.clock import Clock

pytestmark = needs_browser


@pytest.fixture
def command(reset, monkeypatch, tmp_path):
    monkeypatch.setattr(page, "item_url", lambda site, item: reset.url)
    monkeypatch.setattr(cli, "DEFAULT_PROFILE", tmp_path / "profile")
    monkeypatch.setattr(cli, "HISTORY", tmp_path / "history.jsonl")
    monkeypatch.setattr(cli, "Browser", functools.partial(Browser, headless=HEADLESS))
    monkeypatch.setattr(cli, "PREPARE", 10)
    monkeypatch.setattr(cli, "keep_awake", lambda: True)
    monkeypatch.setattr(Clock, "sync", lambda self: False)  # no network in tests
    monkeypatch.setattr(builtins, "input", lambda prompt="": "y")
    return lambda *args: cli.main(
        ["https://www.ebay.it/itm/123456789012", "--max", "120,50", *args]
    )


@pytest.mark.parametrize("flow", ["review", "direct"])
def test_bid_lands_just_before_the_end(reset, command, flow, capsys):
    reset.flow = flow
    reset.end = __import__("time").time() + 17
    assert command() == 0
    out = capsys.readouterr().out
    assert len(reset.bids) == 1, out
    arrival, amount = reset.bids[0]
    assert amount == "120,50"
    early = reset.end - arrival
    # Clock unsynced in tests: lead = 0.30 + 0.03 + rtt + 0.5.
    assert 0 < early < 1.0, out
    assert "You won." in out
    assert (cli.HISTORY).read_text().count("\n") == 1


def test_dry_run_sends_nothing(reset, command, capsys):
    reset.flow = "review"
    reset.end = __import__("time").time() + 17
    assert command("--dry-run") == 0
    assert reset.bids == []
    assert "No bid was sent" in capsys.readouterr().out
