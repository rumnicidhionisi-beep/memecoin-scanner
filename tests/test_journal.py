"""Δεκ 2026: διαδρομή τιμής, πρώτος χρόνος TP/SL, αρχείο results/coins.jsonl και αναφορές."""
import json
import time

from scanner import journal, tracker
from scanner.store import Store


def _rec(key, pct_close, ts, lane="narrative", tp=20.0, sl=-30.0, status="win", **extra):
    v = {"mint": key, "symbol": "TST", "strategy": "A", "lane": lane, "src": "news:x", "tp": tp, "sl": sl,
         "entry": 1.0, "entry_mc": 60000, "ts": ts, "peak_pct": 25.0, "trough_pct": -5.0, "status": status,
         "closed_pct": pct_close, "closed_ts": ts + 600, "rug": False, "exit": "TP", "why": "", "news": "",
         "rugw": [], "feat": {}, "hits": {"tp_min": 4.0}, "path": [[0.0, 0.0], [4.0, 20.0]]}
    v.update(extra)
    return v


def test_note_path_records_first_tp_and_sl_times():
    v = {"ts": time.time() - 600, "lane": "narrative"}
    tracker._note_path(v, 5.0, 20.0, -30.0, time.time())
    assert v["hits"] == {} or "tp_min" not in v["hits"]
    now = time.time()
    tracker._note_path(v, 21.0, 20.0, -30.0, now)
    assert "tp_min" in v["hits"] and "sl_min" not in v["hits"]
    tracker._note_path(v, -31.0, 20.0, -30.0, now + 60)
    assert "sl_min" in v["hits"]
    first_tp = v["hits"]["tp_min"]
    tracker._note_path(v, 50.0, 20.0, -30.0, now + 120)
    assert v["hits"]["tp_min"] == first_tp  # μένει ο πρώτος χρόνος


def test_board_gets_path_but_no_hits():
    v = {"ts": time.time() - 300, "lane": "board"}
    tracker._note_path(v, 40.0, 0.0, -100.0, time.time())
    assert v["path"] and "hits" not in v


def test_export_writes_closed_once(tmp_path):
    store = Store(tmp_path / "s.json")
    now = time.time()
    store.data.setdefault("tracked", {})["M1"] = _rec("M1", 20.0, now)
    store.data["tracked"]["M2"] = _rec("M2", 0.0, now, status="open")
    base = tmp_path / "results"
    assert journal.export_closed(store, base) == 1
    assert journal.export_closed(store, base) == 0  # δεν ξαναγράφεται
    rows = journal.load(base)
    assert len(rows) == 1 and rows[0]["mint"] == "M1" and rows[0]["hits"]["tp_min"] == 4.0


def test_export_includes_choice_latency(tmp_path):
    store = Store(tmp_path / "s.json")
    now = time.time()
    store.data.setdefault("tracked", {})["M1"] = _rec("M1", 20.0, now)
    store.data["decisions"] = {"M1": {"dec": "A", "ts": now + 90}}
    journal.export_closed(store, tmp_path / "results")
    row = journal.load(tmp_path / "results")[0]
    assert row["decision"] == "A" and row["chosen_after_min"] == 1.5


def test_report_has_tp_sl_order_and_pl(tmp_path):
    now = time.time()
    rows = [_rec("M1", 20.0, now), _rec("M2", -30.0, now, tp=20.0, sl=-30.0, status="loss",
                                         hits={"sl_min": 2.0}, path=[[2.0, -30.0]])]
    md = journal.report_md(rows, "test")
    assert "Ποιο πρώτο" in md and "TP πρώτο 1" in md and "SL πρώτο 1" in md
    assert "+(-1.0)" not in md and "$" in md


def test_sync_writes_reports(tmp_path):
    store = Store(tmp_path / "s.json")
    now = time.time()
    store.data.setdefault("tracked", {})["M1"] = _rec("M1", 20.0, now)
    base = tmp_path / "results"
    assert journal.sync(store, base) == 1
    assert (base / "reports" / "total.md").exists()
    line = (base / "coins.jsonl").read_text(encoding="utf-8").splitlines()[0]
    assert json.loads(line)["mint"] == "M1"
