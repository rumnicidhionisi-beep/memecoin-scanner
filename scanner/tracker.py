"""Παρακολούθηση σημάτων: κερδοφόρο, χαμένο, rug.

Κάθε σήμα που στέλνουμε μπαίνει σε παρακολούθηση με την τιμή εισόδου (την τιμή τη στιγμή
του μηνύματος). Όποιο από τα δύο χτυπήσει ΠΡΩΤΟ κλείνει το σήμα:
  • +take_profit_pct  → κερδοφόρο
  • stop_loss_pct     → χαμένο
  • rug               → χαμένο (−100% στη στατιστική), όταν πέφτει ο όγκος/η ρευστότητα ή χάνεται το pair
Αν δεν χτυπήσει τίποτα μέσα σε max_track_hours, λήγει με την τελική τιμή.

Οι τιμές διαβάζονται σε κάθε κύκλο του scanner (~2-5 λεπτά), άρα μια κορυφή ανάμεσα σε δύο
δείγματα δεν φαίνεται. Γι' αυτό τα αποτελέσματα είναι προσέγγιση.
"""
import logging
import time
from datetime import datetime

from .alerts import _money
from .sources import dexscreener as dex
from .telegram import esc

log = logging.getLogger("scanner")
WEEK_S = 7 * 86400
KEEP_S = 8 * 86400


def _tc(cfg: dict) -> dict:
    return cfg.get("tracker") or {}


def _tz(cfg: dict):
    from zoneinfo import ZoneInfo
    return ZoneInfo(cfg.get("alerts", {}).get("timezone", "Europe/Athens"))


def book(store) -> dict:
    return store.data.setdefault("tracked", {})


def is_tracked(store, mint: str) -> bool:
    return mint in book(store)


def pct_of(v: dict) -> float:
    return (v["last"] / v["entry"] - 1) * 100


def _is_win(v: dict) -> bool:
    return v["status"] == "win" or (v["status"] == "expired" and (v["closed_pct"] or 0) > 0)


def _close(v: dict, status: str, pct: float, now: float, rug: bool = False) -> None:
    v.update(status=status, closed_pct=round(pct, 1), closed_ts=now, rug=rug)


# ---------------------------------------------------------------- 1. άνοιγμα
def track(cfg: dict, store, m: dict, lane: str, score: float) -> None:
    """Καλείται μετά από κάθε σήμα που στάλθηκε επιτυχώς."""
    if not _tc(cfg).get("enabled", True) or not m.get("mint"):
        return
    try:
        price = float(m.get("price") or 0)
    except (TypeError, ValueError):
        return
    if price <= 0:
        return
    now = time.time()
    mc = m.get("mc") or 0
    book(store)[m["mint"]] = {
        "symbol": m.get("symbol", ""), "lane": lane, "score": score,
        "entry": price, "entry_mc": mc, "last_mc": mc,
        "ts": now, "last": price, "last_ts": now,
        "peak_pct": 0.0, "trough_pct": 0.0, "misses": 0,
        "status": "open",            # open | win | loss | expired
        "rug": False, "closed_ts": None, "closed_pct": None,
    }


# ---------------------------------------------------------------- 2. ενημέρωση τιμών
def update(cfg: dict, store) -> None:
    tc = _tc(cfg)
    if not tc.get("enabled", True):
        return
    tr = book(store)
    open_ = [mint for mint, v in tr.items() if v["status"] == "open"]
    if not open_:
        return
    pairs = dex.pairs_for_tokens(open_)
    if not pairs:  # DexScreener δεν απάντησε: να μη μετρηθεί ως «χάθηκε το pair» (θα έβγαζε ψεύτικα rug)
        return
    best = dex.best_pair_per_token(pairs)
    tp = float(tc.get("take_profit_pct", 20))
    sl = float(tc.get("stop_loss_pct", -30))
    rug_pct = float(tc.get("rug_pct", -90))
    rug_liq = float(tc.get("rug_min_liquidity_usd", 1000))
    max_s = float(tc.get("max_track_hours", 24)) * 3600
    now = time.time()

    for mint in open_:
        v = tr[mint]
        p = best.get(mint)
        if p is None:
            v["misses"] += 1
            if v["misses"] >= 3:  # 3 κύκλοι χωρίς pair = η ρευστότητα έφυγε
                _close(v, "loss", min(pct_of(v), rug_pct), now, rug=True)
            continue
        m = dex.metrics(p)
        price = float(m.get("price") or 0)
        if price <= 0:
            continue
        v.update(misses=0, last=price, last_ts=now, last_mc=m.get("mc") or v["last_mc"])
        pct = pct_of(v)
        v["peak_pct"] = max(v["peak_pct"], pct)
        v["trough_pct"] = min(v["trough_pct"], pct)

        if pct <= rug_pct or (m.get("liq") or 0) < rug_liq:
            _close(v, "loss", min(pct, rug_pct), now, rug=True)
        elif pct >= tp:
            _close(v, "win", tp, now)
        elif pct <= sl:
            _close(v, "loss", sl, now)
        elif now - v["ts"] >= max_s:
            _close(v, "expired", pct, now)


# ---------------------------------------------------------------- 3. μηνύματα
def _when(ts: float, tz) -> str:
    return datetime.fromtimestamp(ts, tz).strftime("%H:%M")


def _open_line(v: dict, tz) -> str:
    pct = pct_of(v)
    dot = "🟢" if pct >= 0 else "🔴"
    return (f"{dot} <b>${esc(v['symbol'])}</b> {pct:+.0f}% · κορυφή {v['peak_pct']:+.0f}% · "
            f"MC {_money(v['entry_mc'])} → {_money(v['last_mc'])} · μπήκε {_when(v['ts'], tz)}")


def _closed_line(v: dict, tz) -> str:
    sym = esc(v["symbol"])
    if v["status"] == "win":
        head = f"🚀 <b>${sym}</b> πήρε +{v['closed_pct']:.0f}% → <b>κερδοφόρο</b>"
    elif v["rug"]:
        head = f"💀 <b>${sym}</b> <b>RUG</b> → χαμένο ({v['closed_pct']:+.0f}%)"
    elif v["status"] == "loss":
        head = f"🔴 <b>${sym}</b> {v['closed_pct']:+.0f}% → <b>χαμένο</b>"
    else:
        head = f"⌛ <b>${sym}</b> έληξε → {v['closed_pct']:+.0f}%"
    return f"{head} · μπήκε {_when(v['ts'], tz)} @ MC {_money(v['entry_mc'])}"


def _send_check(cfg: dict, store, tg, since: float, tz) -> None:
    tr = book(store)
    open_ = [v for v in tr.values() if v["status"] == "open"]
    new = [v for v in tr.values() if v["closed_ts"] and v["closed_ts"] > since]
    if not open_ and not new:
        return
    lines = [f"📊 <b>Έλεγχος τιμών</b> · {datetime.now(tz):%H:%M}",
             f"Ανοιχτά: <b>{len(open_)}</b> · κλειστά από τον προηγούμενο: <b>{len(new)}</b>"]
    if new:
        lines.append("\n<b>Έκλεισαν</b>")
        lines += [_closed_line(v, tz) for v in sorted(new, key=lambda v: v["closed_ts"])]
    if open_:
        open_.sort(key=pct_of, reverse=True)
        mx = int(_tc(cfg).get("max_lines", 15))
        lines.append("\n<b>Ανοιχτά</b> (πάνω → κάτω)")
        lines += [_open_line(v, tz) for v in open_[:mx]]
        if len(open_) > mx:
            lines.append(f"… +{len(open_) - mx} ακόμα")
    tg.send("\n".join(lines))


def _stats(rows: list[dict], pos: float) -> dict:
    closed = [v for v in rows if v["status"] != "open"]
    open_ = [v for v in rows if v["status"] == "open"]
    won = [v for v in closed if _is_win(v)]
    lost = [v for v in closed if not _is_win(v)]
    closed_pct = sum(v["closed_pct"] for v in closed)
    open_pct = sum(pct_of(v) for v in open_)
    return {
        "n": len(rows), "won": len(won), "lost": len(lost), "open": len(open_),
        "rugs": sum(1 for v in lost if v["rug"]),
        "winrate": (len(won) / (len(won) + len(lost)) * 100) if (won or lost) else 0.0,
        "closed_usd": pos / 100 * closed_pct, "open_usd": pos / 100 * open_pct,
        "usd": pos / 100 * (closed_pct + open_pct),
        "best": max(closed, key=lambda v: v["closed_pct"], default=None),
        "worst": min(closed, key=lambda v: v["closed_pct"], default=None),
    }


def _wr(rows: list[dict]) -> str:
    closed = [v for v in rows if v["status"] != "open"]
    if not closed:
        return "—"
    won = sum(1 for v in closed if _is_win(v))
    return f"{won / len(closed) * 100:.0f}% ({len(closed)})"


def _summary(title: str, rows: list[dict], pos: float) -> str:
    s = _stats(rows, pos)
    lines = [title,
             f"Σήματα: <b>{s['n']}</b> · 🚀 κερδοφόρα: <b>{s['won']}</b> · 🔴 χαμένα: <b>{s['lost']}</b> "
             f"(rug: <b>{s['rugs']}</b>) · ⏳ ανοιχτά: <b>{s['open']}</b>"]
    if s["won"] + s["lost"]:
        lines.append(f"Win rate (έκλεισαν): <b>{s['winrate']:.0f}%</b>")
    lines.append(f"P/L σε ${pos:.0f} ανά σήμα (πριν fees): <b>{s['usd']:+,.0f}$</b> "
                 f"· κλειστά {s['closed_usd']:+,.0f}$ · ανοιχτά τώρα {s['open_usd']:+,.0f}$")
    small = [v for v in rows if v["entry_mc"] and v["entry_mc"] < 30000]
    big = [v for v in rows if v["entry_mc"] and v["entry_mc"] >= 30000]
    lines.append(f"Νίκες ανά MC: κάτω από $30K {_wr(small)} · πάνω από $30K {_wr(big)}")
    if s["best"]:
        lines.append(f"Καλύτερο: ${esc(s['best']['symbol'])} {s['best']['closed_pct']:+.0f}% · "
                     f"Χειρότερο: ${esc(s['worst']['symbol'])} {s['worst']['closed_pct']:+.0f}%")
    return "\n".join(lines)


def _maybe_summary(cfg: dict, store, tg, now: float, tz) -> None:
    tc = _tc(cfg)
    hour = int(tc.get("summary_hour", 23))
    pos = float(tc.get("position_usd", 100))
    local = datetime.fromtimestamp(now, tz)
    day = local.strftime("%Y-%m-%d")
    if local.hour < hour or store.cursor("tracker_summary_day") == day:
        return
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    rows = [v for v in book(store).values() if v["ts"] >= midnight]
    if rows:
        text = _summary("🧾 <b>Σύνοψη ημέρας</b> (σήματα από 00:00)", rows, pos)
    else:
        text = "🧾 <b>Σύνοψη ημέρας</b>: σήμερα δεν στάλθηκε κανένα σήμα."
    if local.weekday() == 6:  # Κυριακή: και εβδομαδιαία σύνοψη
        week = [v for v in book(store).values() if v["ts"] >= now - WEEK_S]
        text += "\n\n" + _summary("📅 <b>Εβδομάδα</b> (7 μέρες)", week, pos)
    if tg.send(text):
        store.set_cursor("tracker_summary_day", day)


def maybe_report(cfg: dict, store, tg) -> None:
    """Κάθε 30' ο έλεγχος τιμών, και μία φορά τη μέρα η σύνοψη."""
    tc = _tc(cfg)
    if not tc.get("enabled", True):
        return
    tz = _tz(cfg)
    now = time.time()
    every = float(tc.get("report_every_minutes", 30))
    last = store.cursor("tracker_report_last")
    if last is None:  # πρώτο τρέξιμο: ξεκινάμε το ρολόι, δεν στέλνουμε
        store.set_cursor("tracker_report_last", now)
        last = now
    if now - last >= every * 60 - 30:
        store.set_cursor("tracker_report_last", now)
        _send_check(cfg, store, tg, last, tz)
    _maybe_summary(cfg, store, tg, now, tz)
