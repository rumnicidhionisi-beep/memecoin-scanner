import time

from scanner import agents, alerts, tracker
from scanner.config import load_config
from conftest import legacy
from scanner.store import Store

MINT = "CSgbRaZ3Gw4TDJvPfCWU3u2kPEQT4JF2v6iB59WwAaMJ"
MINT2 = "Dk7Uq9mR2sLwXvTn4bYhJcPe8fGaZs3QuNmVt1rKpW5E"


class FakeTG:
    def __init__(self):
        self.sent = []

    def send(self, text, buttons=None):
        self.sent.append((text, buttons))
        return True


def _m(mint=MINT, price=1e-6, mc=50000.0):
    return {"mint": mint, "symbol": "GTA", "name": "GTA6 coin", "price": price, "mc": mc,
            "liq": 20000.0, "age_h": 0.5, "buys_1h": 10, "sells_1h": 3, "vol_1h": 30000.0}


def test_board_coin_is_tracked_but_not_closed_at_take_profit(tmp_path, monkeypatch):
    cfg = legacy(load_config())
    store = Store(tmp_path / "s.json")
    assert tracker.track_board(cfg, store, _m(), "πίνακας x:a", {"text": "GTA6", "url": ""})
    rec = tracker.book(store)[MINT]
    assert rec["lane"] == "board"
    rec["ts"] -= 16 * 60  # 16 λεπτά πριν
    p = {"x": 1}
    monkeypatch.setattr(tracker.dex, "pairs_for_tokens", lambda mints: [p])
    monkeypatch.setattr(tracker.dex, "best_pair_per_token", lambda pairs: {MINT: p})
    monkeypatch.setattr(tracker.dex, "metrics", lambda pair: {"price": 3e-6, "mc": 150000.0, "liq": 40000.0})
    tracker.update(cfg, store)  # +200%: πάνω από το TP, αλλά ο πίνακας δεν κλείνει
    assert rec["status"] == "open"
    assert rec["snap"]["15m"]["pct"] == 200.0
    assert rec["peak_pct"] == 200.0


def test_board_summary_is_separate_and_not_in_strategy_stats(tmp_path):
    cfg = legacy(load_config())
    store = Store(tmp_path / "s.json")
    tracker.track_board(cfg, store, _m(), "πίνακας x:a")
    text = tracker._strategy_blocks(cfg, store, 0, 10, "Σύνοψη")
    assert "GTA" not in text
    msgs = tracker._board_messages(store, 0)
    assert msgs and "GTA" in msgs[0] and "Πίνακας αφηγημάτων" in msgs[0]


def test_board_message_has_no_buttons_and_tracks_coins(tmp_path, monkeypatch):
    cfg = legacy(load_config())
    store = Store(tmp_path / "s.json")
    tg = FakeTG()
    monkeypatch.setattr(agents.rugcheck, "summary",
                        lambda mint: {"top10_pct": 12.0, "dev_pct": 2.0, "lp_locked_pct": 99.0, "danger": []})
    n = {"keywords": ["gta6"], "source": "x", "author": "MarioNawfal", "text": "GTA6", "url": ""}
    # δεύτερο νόμισμα με ΔΙΑΦΟΡΕΤΙΚΟ ticker (ίδιο ticker + ίδιος συγγραφέας μέσα σε 24ω = αντίγραφο, δεν μπαίνει)
    agents.board_for(cfg, store, tg, n, [(_m(), 1.0), (dict(_m(MINT2), symbol="GTA2"), 1.0)])
    assert len(tg.sent) == 1
    text, buttons = tg.sent[0]
    assert buttons is None and "GTA" in text and "Top10 12.0%" in text and "LP 99.0%" in text
    assert tracker.is_tracked(store, MINT) and tracker.is_tracked(store, MINT2)
    # ίδια νομίσματα δεν ξαναμπαίνουν στον πίνακα
    agents.board_for(cfg, store, tg, n, [(_m(), 1.0)])
    assert len(tg.sent) == 1


def test_board_coin_can_still_get_a_real_alert_later(tmp_path):
    cfg = legacy(load_config())
    store = Store(tmp_path / "s.json")
    tracker.track_board(cfg, store, _m(), "πίνακας x:a")
    assert not tracker.is_alert_tracked(store, MINT)
    tracker.track(cfg, store, _m(price=2e-6), "narrative", 80, "x:a")
    rec = tracker.book(store)[MINT]
    assert rec["lane"] == "narrative" and rec["entry"] == 2e-6
    assert tracker.is_alert_tracked(store, MINT)
