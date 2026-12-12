"""Δεκ 2026: μόνο ≥$50K + migration + ιστορία, 3 στρατηγικές, πορτοφόλια, αναφορές ημέρας/εβδομάδας/μήνα."""
import time

import pytest

from scanner import agents, legit, tracker, wallets
from scanner.config import load_config
from scanner.store import Store

MINT = "CSgbRaZ3Gw4TDJvPfCWU3u2kPEQT4JF2v6iB59WwAaMJ"
WALLET = "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU"


class FakeTG:
    def __init__(self):
        self.sent, self.buttons = [], []
        self.token, self.chat_id, self.dry_run = "", "", True

    def send(self, text, buttons=None):
        self.sent.append(text)
        self.buttons.append(buttons)
        return True


@pytest.fixture
def cfg():
    c = load_config()
    c["secrets"].update(twitterapi_key="", apify_token="", anthropic_key="")
    return c


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "s.json")


def coin(mc=80000, dex="pumpswap", mint=MINT):
    return {"mint": mint, "symbol": "TST", "name": "Test", "mc": mc, "price": 1e-4, "dex": dex,
            "liq": 30000, "age_h": 2, "vol_1h": 40000, "chg_1h": 10, "buys_1h": 300, "sells_1h": 200}


def _stub(monkeypatch, social=None):
    monkeypatch.setattr(agents.rugcheck, "summary", lambda mint: {})
    monkeypatch.setattr(agents.scoring, "score", lambda *a, **k: {
        "rejected": None, "score": 90, "parts": {}, "social": social or {}, "flags": [], "reasons": []})
    monkeypatch.setattr(agents.explain, "explain", lambda *a, **k: {
        "why": "w", "what": "", "potential": "", "potential_why": "", "early": "", "risk": "",
        "kind": "", "based_on": ""})
    monkeypatch.setattr(agents.alerts, "token_alert", lambda *a, **k: "alert")


# ---------------------------------------------------------------- φίλτρα
def test_under_50k_is_never_sent(cfg, store, monkeypatch):
    _stub(monkeypatch)
    tg = FakeTG()
    narr = {"text": "news", "source": "news", "author": "Reuters", "keywords": ["tst"], "tier": 1}
    agents.evaluate(coin(mc=40000), cfg, store, tg, narr, 1.0, None, lane="narrative")
    assert tg.sent == []
    assert MINT not in store.data["alerted"]  # θα ξαναελεγχθεί όταν περάσει τα $50K


def test_before_migration_is_never_sent(cfg, store, monkeypatch):
    _stub(monkeypatch)
    tg = FakeTG()
    narr = {"text": "news", "source": "news", "author": "Reuters", "keywords": ["tst"], "tier": 1}
    agents.evaluate(coin(dex="pumpfun"), cfg, store, tg, narr, 1.0, None, lane="narrative")
    assert tg.sent == []


def test_migration_detection():
    s = Store.__new__(Store)
    s.data = {"migrated": {}}
    assert legit.post_migration({"mint": "a", "dex": "pumpswap"}, s)
    assert legit.post_migration({"mint": "a", "dex": "raydium"}, s)
    assert not legit.post_migration({"mint": "a", "dex": "pumpfun"}, s)
    assert not legit.post_migration({"mint": "a", "dex": "meteoradbc"}, s)
    s.data["migrated"]["a"] = time.time()
    assert legit.post_migration({"mint": "a", "dex": "pumpfun"}, s)  # event από PumpPortal


def test_wait_minutes_after_migration(cfg, store):
    store.data.setdefault("migrated", {})[MINT] = time.time() - 60
    assert "μόλις" in agents.focus_skip(coin(), store, cfg)
    store.data["migrated"][MINT] = time.time() - 600
    assert agents.focus_skip(coin(), store, cfg) is None


# ---------------------------------------------------------------- ιστορία
def test_no_story_is_not_sent_and_retried_later(cfg, store, monkeypatch):
    _stub(monkeypatch, social={"quality_authors": 1, "authors": 2})
    tg = FakeTG()
    agents.evaluate(coin(), cfg, store, tg, None, 0.0, None, lane="trending")
    assert tg.sent == []
    assert MINT in store.data["no_story"] and MINT not in store.data["alerted"]


def test_kols_alone_do_not_count_by_default(cfg, store, monkeypatch):
    # Δεκ 2026: KOLs χωρίς είδηση δεν είναι ιστορία (ψεύτικα). Μόνο με focus.allow_kol_story = true.
    _stub(monkeypatch, social={"quality_authors": 4, "authors": 9})
    tg = FakeTG()
    agents.evaluate(coin(), cfg, store, tg, None, 0.0, None, lane="trending")
    assert tg.sent == []


def test_kols_count_as_story_when_allowed(cfg, store, monkeypatch):
    cfg["focus"]["allow_kol_story"] = True
    _stub(monkeypatch, social={"quality_authors": 4, "authors": 9})
    tg = FakeTG()
    agents.evaluate(coin(), cfg, store, tg, None, 0.0, None, lane="trending")
    assert tg.sent == ["alert"]
    rec = store.data["tracked"][MINT]
    assert rec["src"].startswith("trending") and "KOLs" in rec["story"]


def test_wallet_buy_counts_as_story(cfg, store, monkeypatch):
    _stub(monkeypatch)
    tg = FakeTG()
    m = coin()
    m["wallets"] = ["Cupsey"]
    agents.evaluate(m, cfg, store, tg, None, 0.0, None, lane="wallet")
    assert tg.sent == ["alert"]
    assert store.data["tracked"][MINT]["src"].startswith("πορτοφόλια")


# ---------------------------------------------------------------- πορτοφόλια
def test_wallet_trades_are_recorded(cfg, store):
    cfg["wallets"]["list"] = [{"address": WALLET, "name": "Cupsey"}]
    assert not wallets.record_trade({"txType": "sell", "traderPublicKey": WALLET, "mint": "M"}, cfg, store)
    assert not wallets.record_trade({"txType": "buy", "traderPublicKey": "other" * 8, "mint": "M"}, cfg, store)
    assert wallets.record_trade({"txType": "buy", "traderPublicKey": WALLET, "mint": "M", "solAmount": 2}, cfg, store)
    assert wallets.recent_buys(store, cfg) == {"M": ["Cupsey"]}


# ---------------------------------------------------------------- 3 στρατηγικές
def _rec(cfg, store, name):
    st = next(s for s in tracker._strategies(cfg) if s["name"] == name)
    key = MINT if name == "A" else f"{MINT}|{name}"
    tracker.book(store)[key] = tracker._record(coin(), st, "narrative", 90, "news:x", None, 1.0, time.time())
    return tracker.book(store)[key]


def _step(cfg, v, pct, minutes=1):
    v["peak_pct"] = max(v["peak_pct"], pct)
    tracker._apply_exits(v, pct, {"liq": 30000}, v["ts"] + minutes * 60, v["tp"], v["sl"], -90, 1000, 86400)


def test_three_strategies_and_buttons(cfg):
    assert [s["name"] for s in tracker._strategies(cfg)] == ["A", "B", "C"]
    rows = tracker.decision_buttons(cfg, MINT)
    labels = [r[0][0] for r in rows]
    assert len(rows) == 4 and "Δεν μπαίνω" in labels[-1] and all(f"Μπαίνω {n}" in labels[i] for i, n in enumerate("ABC"))


def test_strategy_a_take_profit_minus_fees(cfg, store):
    v = _rec(cfg, store, "A")
    _step(cfg, v, 35)
    assert v["status"] == "win" and v["closed_pct"] == pytest.approx(30 - 4)


def test_strategy_a_time_stop(cfg, store):
    v = _rec(cfg, store, "A")
    _step(cfg, v, 5, minutes=31)
    assert v["status"] != "open" and v["exit"] == "χρόνος"


def test_strategy_b_half_at_2x_then_trailing(cfg, store):
    v = _rec(cfg, store, "B")
    _step(cfg, v, 110)                     # μισό πουλήθηκε στο +100%
    assert v["status"] == "open" and v["left"] == pytest.approx(0.5)
    _step(cfg, v, 200)                     # κορυφή 3×
    _step(cfg, v, 100)                     # −33% από την κορυφή → trailing 30%
    assert v["status"] == "win"
    assert v["closed_pct"] == pytest.approx(0.5 * 100 + 0.5 * 100 - 4)


def test_strategy_c_stop_loss_at_observed_price(cfg, store):
    v = _rec(cfg, store, "C")
    _step(cfg, v, -50)
    assert v["status"] == "loss" and v["closed_pct"] == pytest.approx(-54)


# ---------------------------------------------------------------- αναφορές
def test_no_30_minute_reports(cfg, store):
    tg = FakeTG()
    store.set_cursor("digest_last", time.time() - 3600)
    store.add_event({"type": "coin", "symbol": "X", "mint": "m", "mc": 1, "score": 90, "why": "w"})
    agents.maybe_digest(cfg, store, tg)
    store.set_cursor("tracker_report_last", time.time() - 3600)
    store.set_cursor("tracker_summary_day", "keep")  # όχι σύνοψη ημέρας σε αυτό το test
    tracker.maybe_report(cfg, store, tg)
    assert tg.sent == []


def test_daily_coin_report_shows_source_strategy_and_result(cfg, store):
    for name in "ABC":
        v = _rec(cfg, store, name)
        v.update(why="Ο Musk έγραψε για το TST", story="είδηση/διάσημος")
        _step(cfg, v, 35)
    store.data.setdefault("decisions", {})[MINT] = {"dec": "A", "ts": time.time(), "symbol": "TST"}
    text = tracker._coins_block(cfg, store, time.time() - 3600, 10, "🪙 Νομίσματα ημέρας")
    assert "Πηγή: news:x" in text and "Musk" in text and "μπήκες με A" in text and "κέρδος" in text
    assert "A +26%" in text


def test_jupiter_bots_and_suspicious_are_not_sent(cfg, store, monkeypatch):
    _stub(monkeypatch, social={"quality_authors": 4, "authors": 9})
    tg = FakeTG()
    monkeypatch.setattr(agents.jupiter, "info", lambda mint: {"organic": 5, "holders": 300})
    agents.evaluate(coin(), cfg, store, tg, None, 0.0, None, lane="trending")
    assert tg.sent == [] and MINT in store.data["no_story"]
    store.data["no_story"].clear()
    monkeypatch.setattr(agents.jupiter, "info", lambda mint: {"sus": True})
    agents.evaluate(coin(), cfg, store, tg, None, 0.0, None, lane="trending")
    assert tg.sent == [] and store.data["alerted"][MINT]["score"] == 0


def test_metadata_parsing():
    import struct
    from scanner.sources import meta
    raw = bytes([4]) + bytes(64) + struct.pack("<I", 4) + b"Test" + struct.pack("<I", 3) + b"TST" \
        + struct.pack("<I", 12) + b"https://x/y\x00"
    assert meta.parse_metadata(raw) == {"name": "Test", "symbol": "TST", "uri": "https://x/y"}


def test_solanatracker_parse_and_reject(cfg):
    from scanner.sources import solanatracker
    r = solanatracker.parse({"risk": {"snipers": {"count": 9, "totalPercentage": 31.2},
                                      "bundlers": {"count": 2, "totalPercentage": 4},
                                      "dev": {"percentage": 1.5}, "top10": 22}})
    assert r["snipers"]["pct"] == 31.2 and r["dev_pct"] == 1.5
    assert "snipers" in agents.st_risk_reject(r, cfg)
    r["snipers"]["pct"] = 5
    assert agents.st_risk_reject(r, cfg) is None
    assert solanatracker.risk("", "M") == {}  # χωρίς κλειδί: καμία κλήση
