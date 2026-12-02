from scanner import main, tracker
from scanner.config import load_config
from scanner.store import Store

MINT = "CSgbRaZ3Gw4TDJvPfCWU3u2kPEQT4JF2v6iB59WwAaMJ"


class FakeTG:
    def __init__(self):
        self.calls = []

    def send(self, text, buttons=None):
        self.calls.append(buttons)
        return True


def test_fast_alert_has_decision_buttons_and_is_tracked(tmp_path, monkeypatch):
    cfg = load_config()
    store = Store(tmp_path / "s.json")
    tg = FakeTG()
    monkeypatch.setattr(main.premigration, "sol_usd", lambda: 100.0)
    li = main.Listener(cfg, store, tg)
    li._early_alert({"mint": MINT, "symbol": "X", "name": "x", "marketCapSol": 30},
                    {"source": "x", "author": "a", "keywords": ["k"]})
    assert tg.calls[0] is not None and len(tg.calls[0]) >= 1
    rec = tracker.book(store)[MINT]
    assert rec["entry_mc"] == 3000.0
    assert abs(rec["entry"] - 3000.0 / tracker.PUMP_SUPPLY) < 1e-15


def test_open_record_is_not_overwritten(tmp_path):
    cfg = load_config()
    store = Store(tmp_path / "s.json")
    m = {"mint": MINT, "symbol": "X", "price": 1e-6, "mc": 1000.0}
    tracker.track(cfg, store, m, "pumpfun", 0.0, "a")
    tracker.track(cfg, store, dict(m, price=5e-6, mc=5000.0), "pumpfun", 0.0, "b")
    assert tracker.book(store)[MINT]["entry"] == 1e-6


def test_news_is_recorded_and_summarised(tmp_path):
    cfg = load_config()
    store = Store(tmp_path / "s.json")
    narr = {"text": "Buffett buys X", "url": "https://x.com/a/1", "source": "x", "author": "KobeissiLetter"}
    tracker.track(cfg, store, {"mint": MINT, "symbol": "X", "price": 1e-6, "mc": 1000.0}, "narrative", 60, "x:K", narr)
    rec = tracker.book(store)[MINT]
    assert rec["news"] == "Buffett buys X" and rec["news_url"] == "https://x.com/a/1"
    rec["status"], rec["closed_pct"] = "win", 20.0
    text = tracker._by_news([rec], pos=10)
    assert "Buffett buys X" in text and "1/1" in text


def test_second_alert_for_same_mint_is_skipped(tmp_path, monkeypatch):
    cfg = load_config()
    store = Store(tmp_path / "s.json")
    tg = FakeTG()
    monkeypatch.setattr(main.premigration, "sol_usd", lambda: 100.0)
    li = main.Listener(cfg, store, tg)
    li._early_alert({"mint": MINT, "symbol": "X", "name": "x", "marketCapSol": 30},
                    {"source": "x", "author": "a", "keywords": ["k"]})
    li._early_alert({"mint": MINT, "symbol": "X", "name": "x", "marketCapSol": 40},
                    {"source": "x", "author": "a", "keywords": ["k"]})
    assert len(tg.calls) == 1
    assert not store.should_alert(MINT, 60)  # the full 🟢 alert will not repeat it
