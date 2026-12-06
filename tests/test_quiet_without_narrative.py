from scanner import agents
from scanner.config import load_config
from scanner.store import Store

MINT = "CSgbRaZ3Gw4TDJvPfCWU3u2kPEQT4JF2v6iB59WwAaMJ"


class FakeTG:
    def __init__(self):
        self.sent = []

    def send(self, text, buttons=None):
        self.sent.append(text)
        return True


def _setup(monkeypatch):
    monkeypatch.setattr(agents.rugcheck, "summary", lambda mint: {})
    monkeypatch.setattr(agents.scoring, "score",
                        lambda *a, **k: {"rejected": None, "score": 90, "parts": {}, "social": {"quality_authors": ["a"]}})
    monkeypatch.setattr(agents.explain, "explain",
                        lambda *a, **k: {"why": "w", "what": "", "potential": "", "potential_why": "",
                                         "early": "", "risk": ""})
    monkeypatch.setattr(agents.alerts, "token_alert", lambda *a, **k: "alert")


def test_no_narrative_coin_is_never_sent_live(tmp_path, monkeypatch):
    _setup(monkeypatch)
    cfg = load_config()
    store = Store(tmp_path / "s.json")
    tg = FakeTG()
    m = {"mint": MINT, "symbol": "X", "mc": 50000.0, "price": 1e-6}
    # even with 5K+ X authors (quality_authors) and any lane, no narrative => summary only
    for lane in ("early", "survivors", "trending"):
        agents.evaluate(m, cfg, store, tg, None, 0.0, None, lane=lane)
    assert tg.sent == []
    assert any("χωρίς αφήγημα" in e.get("why", "") for e in store.data.get("events", []))


def test_coin_with_narrative_is_still_sent(tmp_path, monkeypatch):
    _setup(monkeypatch)
    cfg = load_config()
    store = Store(tmp_path / "s.json")
    tg = FakeTG()
    m = {"mint": MINT, "symbol": "X", "mc": 50000.0, "price": 1e-6}
    narr = {"text": "Real news", "source": "x", "author": "a", "keywords": ["x"]}
    agents.evaluate(m, cfg, store, tg, narr, 1.0, None, lane="narrative")
    assert tg.sent == ["alert"]
