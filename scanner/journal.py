"""Αρχείο αποτελεσμάτων στο repo: κάθε κλειστό σήμα (με τη διαδρομή της τιμής και τους χρόνους
TP/SL) μπαίνει στο results/coins.jsonl, και από αυτό γράφονται εβδομαδιαίες, μηνιαίες και συνολικές
αναφορές. Το commit στο GitHub το κάνει το workflow στο τέλος κάθε βάρδιας.

Δεν αγοράζει ούτε πουλάει τίποτα: μόνο καταγράφει και συγκρίνει."""
import json
import logging
from datetime import datetime
from pathlib import Path

from .config import ROOT

log = logging.getLogger("scanner")
RESULTS = ROOT / "results"
FIELDS = ("mint", "symbol", "strategy", "lane", "src", "tp", "sl", "entry", "entry_mc", "ts", "peak_pct",
          "trough_pct", "status", "closed_pct", "closed_ts", "rug", "exit", "why", "news", "rugw", "feat",
          "hits", "path")


def _tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Europe/Athens")
    except Exception:  # χωρίς tzdata: UTC
        return None


def export_closed(store, base: Path = RESULTS) -> int:
    """Γράφει στο coins.jsonl τα κλειστά σήματα που δεν έχουν γραφτεί ακόμα. Επιστρέφει πόσα."""
    decisions = store.data.get("decisions") or {}
    rows = []
    for key, v in store.data.get("tracked", {}).items():
        if v.get("status") == "open" or v.get("exported"):
            continue
        row = {k: v.get(k) for k in FIELDS}
        row["key"] = key
        dec = decisions.get(v.get("mint", key))
        row["decision"] = dec.get("dec") if dec else None
        row["chosen_after_min"] = round((dec["ts"] - v["ts"]) / 60, 1) if dec and v.get("ts") else None
        rows.append((v, row))
    if not rows:
        return 0
    base.mkdir(parents=True, exist_ok=True)
    with (base / "coins.jsonl").open("a", encoding="utf-8") as f:
        for v, row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            v["exported"] = True
    return len(rows)


def load(base: Path = RESULTS) -> list[dict]:
    p = base / "coins.jsonl"
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def _first(row: dict) -> str:
    h = row.get("hits") or {}
    tp, sl = h.get("tp_min"), h.get("sl_min")
    if tp is None and sl is None:
        return "καμία"
    if sl is None or (tp is not None and tp < sl):
        return "TP"
    return "SL"


def _median(xs: list[float]) -> str:
    if not xs:
        return "—"
    s = sorted(xs)
    return f"{s[len(s) // 2]:.0f}′"


def _pl(rows: list[dict]) -> float:
    return round(sum((r.get("closed_pct") or 0) for r in rows) / 100 * 10, 1)  # $10 ανά σήμα


def _wr(rows: list[dict]) -> str:
    if not rows:
        return "—"
    won = sum(1 for r in rows if (r.get("closed_pct") or 0) > 0)
    return f"{won / len(rows) * 100:.0f}%"


def _table(rows: list[dict], key: str) -> list[str]:
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(str(r.get(key) or "—"), []).append(r)
    out = ["| " + key + " | Σήματα | Κερδοφόρα | Win % | Rugs | P/L ($10/σήμα) |", "|---|---|---|---|---|---|"]
    for name, g in sorted(groups.items(), key=lambda kv: _pl(kv[1])):
        won = sum(1 for r in g if (r.get("closed_pct") or 0) > 0)
        out.append(f"| {name} | {len(g)} | {won} | {_wr(g)} | {sum(1 for r in g if r.get('rug'))} | {_pl(g):+.1f}$ |")
    return out


def report_md(rows: list[dict], label: str) -> str:
    tz = _tz()
    if rows:
        ts = [r.get("closed_ts") or r.get("ts") or 0 for r in rows]
        period = f"{datetime.fromtimestamp(min(ts), tz):%d/%m %H:%M} → {datetime.fromtimestamp(max(ts), tz):%d/%m %H:%M}"
    else:
        period = "—"
    alert = [r for r in rows if r.get("lane") != "board"]
    board = [r for r in rows if r.get("lane") == "board"]
    lines = [f"# Αναφορά: {label}", "", f"Περίοδος: {period} · κλειστά: {len(rows)} "
             f"(σήματα {len(alert)}, πίνακας {len(board)})", "", "## Σήματα (αυτά που στείλαμε)", ""]
    lines += _table(alert, "strategy") if alert else ["(κανένα)"]
    lines += ["", "## Ποιο πρώτο: TP ή SL (μόνο σήματα με στρατηγική)", ""]
    for strat in sorted({r.get("strategy") for r in alert if r.get("strategy")}):
        g = [r for r in alert if r.get("strategy") == strat]
        first = [_first(r) for r in g]
        tp_t = [r["hits"]["tp_min"] for r in g if (r.get("hits") or {}).get("tp_min") is not None]
        sl_t = [r["hits"]["sl_min"] for r in g if (r.get("hits") or {}).get("sl_min") is not None]
        lines.append(f"- {strat}: TP πρώτο {first.count('TP')} · SL πρώτο {first.count('SL')} · "
                     f"κανένα {first.count('καμία')} · διάμεσος χρόνος TP {_median(tp_t)} · SL {_median(sl_t)}")
    lines += ["", "## Κορυφή μετά την είσοδο", ""]
    peaks = [r.get("peak_pct") or 0 for r in alert]
    lines.append(f"- κάτω από 10%: {sum(1 for p in peaks if p < 10)} · 10–20%: "
                 f"{sum(1 for p in peaks if 10 <= p < 20)} · πάνω από 20%: {sum(1 for p in peaks if p >= 20)}")
    lines += ["", "## Ανά πηγή (σήματα)", ""]
    lines += _table(alert, "src") if alert else ["(κανένα)"]
    lines += ["", "## Πίνακας αφηγημάτων (χωρίς κουμπιά)", ""]
    if board:
        lines.append(f"- {len(board)} νομίσματα · rugs {sum(1 for r in board if r.get('rug'))} · "
                     f"πάνω από 2×: {sum(1 for r in board if (r.get('peak_pct') or 0) >= 100)} · "
                     f"πάνω από 10×: {sum(1 for r in board if (r.get('peak_pct') or 0) >= 900)}")
    else:
        lines.append("(κανένα)")
    lines += ["", "## Ταχύτητα επιλογής", ""]
    chosen = [r["chosen_after_min"] for r in alert if r.get("chosen_after_min") is not None]
    lines.append(f"- Διάμεσος χρόνος από το alert μέχρι το κουμπί: {_median(chosen)} "
                 f"({len(chosen)} επιλογές)" if chosen else "- Καμία επιλογή καταγεγραμμένη ακόμα.")
    return "\n".join(lines) + "\n"


def _in(rows: list[dict], start: float, end: float) -> list[dict]:
    return [r for r in rows if start <= (r.get("closed_ts") or r.get("ts") or 0) < end]


def write_reports(base: Path = RESULTS, now: float | None = None) -> list[Path]:
    """Εβδομαδιαία (τρέχουσα ISO εβδομάδα), μηνιαία (τρέχων μήνας) και συνολική αναφορά."""
    import time as _t
    now = now or _t.time()
    rows = load(base)
    tz = _tz()
    here = datetime.fromtimestamp(now, tz)
    out = base / "reports"
    out.mkdir(parents=True, exist_ok=True)
    written = []

    iso = here.isocalendar()
    week_start = datetime.fromisocalendar(iso[0], iso[1], 1).replace(tzinfo=tz).timestamp()
    week_end = week_start + 7 * 86400
    p = out / f"week-{iso[0]}-W{iso[1]:02d}.md"
    p.write_text(report_md(_in(rows, week_start, week_end), f"εβδομάδα {iso[0]}-W{iso[1]:02d}"), encoding="utf-8")
    written.append(p)

    month_start = datetime(here.year, here.month, 1, tzinfo=tz).timestamp()
    nm = datetime(here.year + (here.month == 12), here.month % 12 + 1, 1, tzinfo=tz).timestamp()
    p = out / f"month-{here:%Y-%m}.md"
    p.write_text(report_md(_in(rows, month_start, nm), f"μήνας {here:%Y-%m}"), encoding="utf-8")
    written.append(p)

    p = out / "total.md"
    p.write_text(report_md(rows, "συνολικά"), encoding="utf-8")
    written.append(p)
    return written


def sync(store, base: Path = RESULTS) -> int:
    n = export_closed(store, base)
    if n:
        write_reports(base)
        log.info("αποτελέσματα: %d κλειστά σήματα γράφτηκαν στο %s", n, base)
    return n
