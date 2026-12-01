import time

import pytest

from scanner import tracker
from scanner.config import load_config
from scanner.store import Store
from scanner.telegram import Telegram


class FakeTG:
    def __init__(self):
        self.sent = []

    def send(self, text):
        self.sent.append(text)
        return True


def fake_pair(mint, price, liq=20000, mc=60000):
    return {"chainId": "solana", "dexId": "pumpswap", "baseToken": {"address": mint, "symbol": "TST", "name": "Test"},
            "priceUsd": str(price), "marketCap": mc, "liquidity": {"usd": liq}}


@pytest.fixture
def cfg():
    return load_config()


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "state.json")


def feed(monkeypatch, prices):
    """prices: {mint: price or (price, liq)}; a missing mint = no pair on DexScreener."""
    def fake(mints):
        out = []
        for mint in mints:
            if mint in prices:
                v = prices[mint]
                price, liq = v if isinstance(v, tuple) else (v, 20000)
                out.append(fake_pair(mint, price, liq))
        return out
    monkeypatch.setattr(tracker.dex, "pairs_for_tokens", fake)


def start(cfg, store, mint, price=1.0):
    tracker.track(cfg, store, {"mint": mint, "symbol": "TST", "name": "Test", "price": price, "mc": 55000}, "narrative", 70)


def test_first_touch_plus_20_is_win(cfg, store, monkeypatch):
    start(cfg, store, "A")
    feed(monkeypatch, {"A": 1.25})
    tracker.update(cfg, store)
    v = store.data["tracked"]["A"]
    assert v["status"] == "win" and v["closed_pct"] == 20 and not v["rug"]


def test_first_touch_minus_30_is_loss(cfg, store, monkeypatch):
    start(cfg, store, "B")
    feed(monkeypatch, {"B": 0.6})
    tracker.update(cfg, store)
    v = store.data["tracked"]["B"]
    assert v["status"] == "loss" and v["closed_pct"] == -30 and not v["rug"]


def test_rug_by_price_drop_and_by_liquidity(cfg, store, monkeypatch):
    start(cfg, store, "C")
    start(cfg, store, "D")
    feed(monkeypatch, {"C": 0.05, "D": (1.05, 300)})  # C -95%, D liquidity gone
    tracker.update(cfg, store)
    c, d = store.data["tracked"]["C"], store.data["tracked"]["D"]
    assert c["rug"] and c["closed_pct"] == -95
    assert d["rug"] and d["closed_pct"] == -90  # liquidity gone at +5% = rug, booked at -90%
    assert d["status"] == "loss"


def test_pair_missing_three_cycles_is_rug(cfg, store, monkeypatch):
    start(cfg, store, "E")
    start(cfg, store, "Z")
    feed(monkeypatch, {"Z": 1.0})  # DexScreener answers, but E has no pair any more
    for _ in range(2):
        tracker.update(cfg, store)
    assert store.data["tracked"]["E"]["status"] == "open"
    tracker.update(cfg, store)
    assert store.data["tracked"]["E"]["status"] == "loss" and store.data["tracked"]["E"]["rug"]


def test_dexscreener_down_does_not_fake_rugs(cfg, store, monkeypatch):
    start(cfg, store, "F")
    feed(monkeypatch, {})  # empty response = API failure, not a rug
    for _ in range(5):
        tracker.update(cfg, store)
    assert store.data["tracked"]["F"]["status"] == "open"
    assert store.data["tracked"]["F"]["misses"] == 0


def test_expires_after_max_hours_with_last_price(cfg, store, monkeypatch):
    start(cfg, store, "G")
    store.data["tracked"]["G"]["ts"] = time.time() - 25 * 3600
    feed(monkeypatch, {"G": 1.05})
    tracker.update(cfg, store)
    v = store.data["tracked"]["G"]
    assert v["status"] == "expired" and v["closed_pct"] == 5


def test_stays_open_inside_the_band(cfg, store, monkeypatch):
    start(cfg, store, "H")
    feed(monkeypatch, {"H": 1.10})
    tracker.update(cfg, store)
    v = store.data["tracked"]["H"]
    assert v["status"] == "open" and v["peak_pct"] == pytest.approx(10)


def test_one_signal_per_coin(cfg, store):
    start(cfg, store, "I")
    assert tracker.is_tracked(store, "I") and not tracker.is_tracked(store, "J")


def test_check_message_lists_closed_and_open(cfg, store, monkeypatch):
    tg = FakeTG()
    start(cfg, store, "K")
    start(cfg, store, "L")
    feed(monkeypatch, {"K": 1.25, "L": 1.02})
    tracker.update(cfg, store)
    tracker._send_check(cfg, store, tg, since=time.time() - 600, tz=tracker._tz(cfg))
    text = tg.sent[0]
    assert "κερδοφόρο" in text and "$TST" in text and "Ανοιχτά: <b>1</b>" in text


def test_daily_summary_counts(cfg, store, monkeypatch):
    for mint in "MNOP":
        start(cfg, store, mint)
    feed(monkeypatch, {"M": 1.3, "N": 0.6, "O": 0.02, "P": 1.0})
    tracker.update(cfg, store)
    rows = list(store.data["tracked"].values())
    s = tracker._stats(rows, 100)
    assert s["won"] == 1 and s["lost"] == 2 and s["rugs"] == 1 and s["open"] == 1
    assert s["winrate"] == pytest.approx(100 / 3, rel=1e-3)
    assert s["closed_usd"] == pytest.approx(20 - 30 - 98)  # M +20, N -30, O rug -98
