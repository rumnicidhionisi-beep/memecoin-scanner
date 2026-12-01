import asyncio
from pathlib import Path

import pytest

from scanner import premigration
from scanner.sources import pumptrade
from scanner.store import Store


class FakeTG:
    def __init__(self):
        self.sent = []

    def send(self, text):
        self.sent.append(text)
        return True


@pytest.fixture
def store(tmp_path):
    return Store(Path(tmp_path) / "state.json")


def cfg(key="", enabled=True):
    return {
        "secrets": {"pumpportal_key": key},
        "pre_migration": {"enabled": enabled, "alert_mc_usd": 25000, "max_mc_usd": 60000,
                          "listen_seconds": 1, "max_mints": 40},
        "pumpfun": {"watch_hours": 6},
    }


def test_no_key_never_opens_a_connection(monkeypatch, store):
    def boom(*a, **k):
        raise AssertionError("must not connect without a key")
    monkeypatch.setattr(pumptrade.websockets, "connect", boom)
    store.watch("MINT1", "p1", "ABC")
    tg = FakeTG()
    assert asyncio.run(premigration.check(cfg(key=""), store, tg)) == 0
    assert asyncio.run(pumptrade.latest_market_caps("", ["MINT1"], 1)) == {}
    assert tg.sent == []


def test_disabled_never_opens_a_connection(monkeypatch, store):
    def boom(*a, **k):
        raise AssertionError("must not connect when disabled")
    monkeypatch.setattr(pumptrade.websockets, "connect", boom)
    store.watch("MINT1", "p1", "ABC")
    assert asyncio.run(premigration.check(cfg(key="k", enabled=False), store, FakeTG())) == 0


def test_hits_only_inside_the_band(store):
    mcs = {"LOW": 100.0, "MID": 300.0, "HIGH": 900.0}  # SOL market caps
    price = 100.0  # $100 per SOL -> $10K, $30K, $90K
    got = [m for m, _ in premigration.hits(mcs, price, cfg("k"), store, now=1_000_000.0)]
    assert got == ["MID"]


def test_same_mint_is_alerted_once_per_day(store):
    store.data["pre_alerted"] = {"MID": 1_000_000.0}
    assert premigration.hits({"MID": 300.0}, 100.0, cfg("k"), store, now=1_000_100.0) == []
    assert [m for m, _ in premigration.hits({"MID": 300.0}, 100.0, cfg("k"), store,
                                            now=1_000_000.0 + 25 * 3600)] == ["MID"]


def test_watch_keeps_the_symbol(store):
    store.watch("MINT9", "p9", "DOGX")
    assert store.data["watch"]["MINT9"]["symbol"] == "DOGX"


def test_alert_names_the_coin_and_says_alert_only(store):
    from scanner import alerts
    text = alerts.pre_migration_alert("MINT9", "DOGX", 30000)
    assert "DOGX" in text and "$30K" in text and "καμία εντολή" in text
