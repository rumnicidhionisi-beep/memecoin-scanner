import time

import pytest

from scanner import tracker
from scanner.config import load_config
from conftest import legacy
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
    return legacy(load_config())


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
    # το stop γεμίζει στην τιμή που είδαμε (−40%), όχι στο ακριβές −30%: έτσι γίνεται στην πράξη
    assert v["status"] == "loss" and v["closed_pct"] == -40 and not v["rug"]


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
    assert "κερδοφόρο" in text and "$TST" in text and "Ανοιχτά: <b>3</b>" in text  # Α και Β ανά νόμισμα


def test_daily_summary_counts(cfg, store, monkeypatch):
    for mint in "MNOP":
        start(cfg, store, mint)
    feed(monkeypatch, {"M": 1.3, "N": 0.6, "O": 0.02, "P": 1.0})
    tracker.update(cfg, store)
    rows = [v for v in store.data["tracked"].values() if v["strategy"] == "A"]
    s = tracker._stats(rows, 100)
    assert s["won"] == 1 and s["lost"] == 2 and s["rugs"] == 1 and s["open"] == 1
    assert s["winrate"] == pytest.approx(100 / 3, rel=1e-3)
    assert s["closed_usd"] == pytest.approx(20 - 40 - 98)  # M +20 (TP), N -40 (stop στην τιμή που είδαμε), O rug -98


def test_each_signal_opens_both_strategies(cfg, store, monkeypatch):
    start(cfg, store, "Q")
    feed(monkeypatch, {"Q": 1.30})  # +30%: A (+20) κερδίζει, B (+50) ακόμα ανοιχτό
    tracker.update(cfg, store)
    a, b = store.data["tracked"]["Q"], store.data["tracked"]["Q|B"]
    assert a["strategy"] == "A" and a["status"] == "win"
    assert b["strategy"] == "B" and b["status"] == "open" and b["tp"] == 50
    feed(monkeypatch, {"Q": 1.55})  # +55%: και το B κερδίζει
    tracker.update(cfg, store)
    assert store.data["tracked"]["Q|B"]["status"] == "win"


def test_decision_buttons_name_both_strategies_and_none():
    cfg = legacy(load_config())
    rows = tracker.decision_buttons(cfg, "MINT")
    flat = [d for row in rows for _, d in row]
    assert "d|A|MINT" in flat and "d|B|MINT" in flat and "d|N|MINT" in flat


def test_only_my_chat_can_choose_a_strategy(cfg, store, monkeypatch):
    start(cfg, store, "R")
    tg = FakeTG()
    tg.token, tg.chat_id, tg.dry_run = "tok", "111", False
    updates = [
        {"update_id": 1, "callback_query": {"id": "c1", "data": "d|B|R", "message": {"chat": {"id": 111}}}},
        {"update_id": 2, "callback_query": {"id": "c2", "data": "d|B|R", "message": {"chat": {"id": 999}}}},
        {"update_id": 3, "callback_query": {"id": "c3", "data": "d|Z|R", "message": {"chat": {"id": 111}}}},
    ]
    monkeypatch.setattr(tracker.tg_api, "get_updates", lambda token, offset: updates)
    monkeypatch.setattr(tracker.tg_api, "answer_callback", lambda *a, **k: None)
    tracker.poll_decisions(cfg, store, tg)
    assert store.data["decisions"] == {"R": {"dec": "B", "ts": store.data["decisions"]["R"]["ts"], "symbol": "TST"}}
    assert store.cursor("tg_offset") == 4


def test_summary_shows_my_choices_and_misses(cfg, store, monkeypatch):
    start(cfg, store, "S")
    start(cfg, store, "T")
    feed(monkeypatch, {"S": 1.30, "T": 1.30})
    tracker.update(cfg, store)
    store.data["decisions"] = {
        "S": {"dec": "B", "ts": time.time(), "symbol": "TST"},
        "T": {"dec": "N", "ts": time.time(), "symbol": "TST"},
    }
    text = tracker._decisions_block(cfg, store, time.time() - 3600, 10)
    assert "Μπήκα: <b>1</b>" in text
    assert "Δεν μπήκα: <b>1</b>" in text and "θα είχε κερδίσει" in text


def test_signal_remembers_its_source_and_summary_groups_by_it(cfg, store, monkeypatch):
    tracker.track(cfg, store, {"mint": "X1", "symbol": "XX", "price": 1.0, "mc": 50000}, "narrative", 60,
                  "x:elonmusk")
    tracker.track(cfg, store, {"mint": "X2", "symbol": "YY", "price": 1.0, "mc": 50000}, "narrative", 60,
                  "x:elonmusk")
    feed(monkeypatch, {"X1": 1.3, "X2": 0.6})
    tracker.update(cfg, store)
    rows = [v for v in store.data["tracked"].values() if v["strategy"] == "A"]
    text = tracker._by_source(rows, 10)
    assert "x:elonmusk" in text and "1/2" in text
