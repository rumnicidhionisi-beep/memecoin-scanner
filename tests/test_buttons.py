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


def test_click_is_recorded_marked_and_saved(tmp_path, monkeypatch):
    from scanner import telegram as tg_api
    cfg = load_config()
    store = Store(tmp_path / "s.json")
    tracker.track(cfg, store, {"mint": MINT, "symbol": "X", "price": 1e-6, "mc": 1000.0}, "pumpfun", 0.0, "a")
    marks, answers = [], []
    monkeypatch.setattr(tg_api, "get_updates", lambda token, off: [
        {"update_id": 10, "callback_query": {"id": "c1", "data": f"d|A|{MINT}",
                                              "message": {"message_id": 77, "chat": {"id": 42}}}},
        {"update_id": 11, "callback_query": {"id": "c2", "data": f"d|A|{MINT}",
                                              "message": {"message_id": 78, "chat": {"id": 999}}}},  # other chat: ignored
    ])
    monkeypatch.setattr(tg_api, "mark_chosen", lambda token, chat, mid, label: marks.append((mid, label)))
    monkeypatch.setattr(tg_api, "answer_callback", lambda token, cid, text: answers.append(cid))

    class TG:
        token, chat_id, dry_run = "t", "42", False

    tracker.poll_decisions(cfg, store, TG())
    assert store.data["decisions"][MINT]["dec"] == "A"
    assert marks == [(77, "μπαίνω με στρατηγική A")]
    assert answers == ["c1"]
    assert store.cursor("tg_offset") == 12
