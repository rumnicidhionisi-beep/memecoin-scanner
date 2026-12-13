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
from datetime import datetime, timedelta

from . import telegram as tg_api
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


def is_alert_tracked(store, mint: str) -> bool:
    """Έχει σταλεί ΣΗΜΑ για αυτό το νόμισμα (όχι απλώς μπει στον πίνακα αφηγημάτων)."""
    rec = book(store).get(mint)
    return rec is not None and rec.get("lane") != "board"


def pct_of(v: dict) -> float:
    return (v["last"] / v["entry"] - 1) * 100


def _is_win(v: dict) -> bool:
    return v["status"] == "win" or (v["status"] == "expired" and (v["closed_pct"] or 0) > 0)


def value_pct(v: dict) -> float:
    """Αποτέλεσμα της στρατηγικής (%): κλειστό = τελικό, ανοιχτό = ό,τι πουλήθηκε + το υπόλοιπο στην τρέχουσα τιμή,
    μείον fees/slippage."""
    if v["status"] != "open":
        return v["closed_pct"] or 0.0
    fee = float((v.get("plan") or {}).get("fee", 0))
    return v.get("realized", 0.0) + v.get("left", 1.0) * pct_of(v) - fee


def _close(v: dict, status: str, pct: float, now: float, rug: bool = False, reason: str = "") -> None:
    """Κλείνει ΟΛΟ το υπόλοιπο της θέσης στο pct. Το closed_pct είναι το καθαρό αποτέλεσμα της στρατηγικής."""
    left = v.get("left", 1.0)
    fee = float((v.get("plan") or {}).get("fee", 0))
    total = v.get("realized", 0.0) + left * pct - fee
    if "left" in v:
        v.update(left=0.0, realized=v.get("realized", 0.0) + left * pct)
    if status in ("win", "loss") and "plan" in v:
        status = "win" if total > 0 else "loss"
    v.update(status=status, closed_pct=round(total, 1), closed_ts=now, rug=rug, exit=reason or status)


# ---------------------------------------------------------------- στρατηγικές
def _strategies(cfg: dict) -> list[dict]:
    """Οι στρατηγικές που τρέχουν παράλληλα σε ΚΑΘΕ σήμα· η πρώτη είναι η «κύρια» (κλειδί = mint).
    Πεδία: take_profit_pct (όλα έξω), stop_loss_pct, partials [{at, sell}], trail_pct ή trail_steps
    [[κορυφή_από, trail]], trail_after_pct, time_stop_minutes, fee_pct (fees+slippage όλου του κύκλου)."""
    tc = _tc(cfg)
    raw = tc.get("strategies") or [{"name": "A", "take_profit_pct": tc.get("take_profit_pct", 20),
                                    "stop_loss_pct": tc.get("stop_loss_pct", -30)}]
    out = []
    for st in raw:
        out.append({
            "name": str(st["name"]), "label": str(st.get("label") or ""),
            "tp": float(st["take_profit_pct"]) if st.get("take_profit_pct") is not None else 0.0,
            "sl": float(st.get("stop_loss_pct", -30)),
            "partials": [{"at": float(x["at"]), "sell": float(x["sell"])} for x in st.get("partials") or []],
            "trail": float(st.get("trail_pct") or 0),
            "trail_steps": [[float(a), float(b)] for a, b in st.get("trail_steps") or []],
            "trail_after": float(st.get("trail_after_pct") or 0),
            "time_min": float(st.get("time_stop_minutes") or 0),
            "fee": float(st.get("fee_pct", tc.get("fee_pct", 0)) or 0),
        })
    return out


def _short(st: dict) -> str:
    """π.χ. «+30/−20» ή «½ στο 2× · trail 30%»."""
    bits = []
    for x in st.get("partials") or []:
        bits.append(f"{x['sell']:.0f}% στο +{x['at']:.0f}%")
    if st.get("tp"):
        bits.append(f"+{st['tp']:.0f}")
    if st.get("trail") or st.get("trail_steps"):
        bits.append("trail")
    bits.append(f"{st['sl']:.0f}")
    return "/".join(bits)


def _key(mint: str, idx: int, name: str) -> str:
    return mint if idx == 0 else f"{mint}|{name}"


def _strategy_of(v: dict) -> str:
    return v.get("strategy", "A")  # παλιές εγγραφές χωρίς πεδίο = στρατηγική A


# ---------------------------------------------------------------- 1. άνοιγμα
PUMP_SUPPLY = 1_000_000_000  # όλα τα νομίσματα pump.fun έχουν 1 δισ. κομμάτια: τιμή = MC / 1e9


def _record(m: dict, st: dict, lane: str, score: float, src: str, narr: dict | None,
            price: float, now: float) -> dict:
    mc = m.get("mc") or 0
    rugw = [w.split(": ")[0].lstrip("🔴🟡 ").strip() for w in (m.get("rug_warn") or [])
            if not w.startswith("🔴 RugCheck")]
    return {
        "mint": m["mint"], "strategy": st["name"], "tp": st["tp"], "sl": st["sl"], "src": src or lane,
        "plan": {k: st[k] for k in ("partials", "trail", "trail_steps", "trail_after", "time_min", "fee")
                 if k in st},
        "left": 1.0, "realized": 0.0, "done": [], "exit": "",
        "why": (m.get("why") or "")[:160], "story": (m.get("story") or "")[:120],
        "desc": (m.get("description") or "")[:160], "dex": m.get("dex", ""),
        "symbol": m.get("symbol", ""), "lane": lane, "score": score,
        "entry": price, "entry_mc": mc, "last_mc": mc,
        "ts": now, "last": price, "last_ts": now,
        "peak_pct": 0.0, "trough_pct": 0.0, "misses": 0,
        "status": "open",            # open | win | loss | expired
        "rug": False, "closed_ts": None, "closed_pct": None,
        "news": ((narr or {}).get("text") or "").strip()[:90], "news_url": (narr or {}).get("url", "") or "",
        "rugw": rugw, "feat": dict(m.get("feat") or {}), "snap": {},
    }


def _entry_price(m: dict) -> float:
    try:
        return float(m.get("price") or 0)
    except (TypeError, ValueError):
        return 0.0


def track(cfg: dict, store, m: dict, lane: str, score: float, src: str = "", narr: dict | None = None) -> None:
    """Καλείται μετά από κάθε σήμα που στάλθηκε επιτυχώς. Ένα record ανά στρατηγική."""
    if not _tc(cfg).get("enabled", True) or not m.get("mint"):
        return
    price = _entry_price(m)
    if price <= 0:
        return
    now = time.time()
    for idx, st in enumerate(_strategies(cfg)):
        key = _key(m["mint"], idx, st["name"])
        cur = book(store).get(key, {})
        if cur.get("status") == "open" and cur.get("lane") != "board":
            continue  # ήδη ανοιχτό σήμα για αυτό το νόμισμα: η είσοδος δεν αλλάζει
        book(store)[key] = _record(m, st, lane, score, src, narr, price, now)


def track_board(cfg: dict, store, m: dict, src: str, narr: dict | None = None) -> bool:
    """Νόμισμα γύρω από αφήγημα που ΔΕΝ στέλνουμε ως σήμα: παρακολουθείται μόνο για να μετράμε την εξέλιξη.
    Δεν κλείνει σε TP/SL· κλείνει μόνο σε rug ή μετά από max_track_hours. Ένα record ανά νόμισμα."""
    if not _tc(cfg).get("enabled", True) or not m.get("mint"):
        return False
    price = _entry_price(m)
    if price <= 0 or m["mint"] in book(store):
        return False
    st = {"name": "A", "tp": 0.0, "sl": -100.0, "partials": [], "trail": 0.0, "trail_steps": [],
          "trail_after": 0.0, "time_min": 0.0, "fee": 0.0}
    book(store)[m["mint"]] = _record(m, st, "board", 0.0, src, narr, price, time.time())
    return True


# ---------------------------------------------------------------- 2. ενημέρωση τιμών
HORIZONS = (("15m", 15), ("1h", 60), ("6h", 360), ("24h", 1440))


def _snapshots(v: dict, pct: float, mc: float, now: float) -> None:
    """Η εξέλιξη σε σταθερά σημεία: 15 λεπτά, 1 ώρα, 6 ώρες, 24 ώρες από την είσοδο."""
    snap = v.setdefault("snap", {})
    age_min = (now - v["ts"]) / 60
    for name, mins in HORIZONS:
        if name not in snap and age_min >= mins:
            snap[name] = {"pct": round(pct, 1), "mc": mc}


def _note_path(v: dict, pct: float, tp: float, sl: float, now: float) -> None:
    """Διαδρομή της τιμής (λεπτά από το alert, %) και ο πρώτος χρόνος που φτάνει TP ή SL.
    Όλα τα σημεία τα πρώτα 60′, μετά ένα ανά 15′. Οι πίνακες (board) παίρνουν μόνο τη διαδρομή."""
    el = (now - v["ts"]) / 60
    path = v.setdefault("path", [])
    if not path or el <= 60 or int(el // 15) != int(path[-1][0] // 15):
        path.append([round(el, 1), round(pct, 1)])
    if v.get("lane") != "board":
        hits = v.setdefault("hits", {})
        if pct >= tp and "tp_min" not in hits:
            hits["tp_min"] = round(el, 1)
        if pct <= sl and "sl_min" not in hits:
            hits["sl_min"] = round(el, 1)


def update(cfg: dict, store) -> None:
    tc = _tc(cfg)
    if not tc.get("enabled", True):
        return
    tr = book(store)
    open_ = [k for k, v in tr.items() if v["status"] == "open"]
    if not open_:
        return
    mints = list(dict.fromkeys(tr[k].get("mint", k) for k in open_))
    pairs = dex.pairs_for_tokens(mints)
    if not pairs:  # DexScreener δεν απάντησε: να μη μετρηθεί ως «χάθηκε το pair» (θα έβγαζε ψεύτικα rug)
        return
    best = dex.best_pair_per_token(pairs)
    rug_pct = float(tc.get("rug_pct", -90))
    rug_liq = float(tc.get("rug_min_liquidity_usd", 1000))
    max_s = float(tc.get("max_track_hours", 24)) * 3600
    now = time.time()

    for key in open_:
        v = tr[key]
        mint = v.get("mint", key)
        tp = float(v.get("tp", tc.get("take_profit_pct", 20)))
        sl = float(v.get("sl", tc.get("stop_loss_pct", -30)))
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
        _snapshots(v, pct, v["last_mc"], now)
        _note_path(v, pct, tp, sl, now)

        if v.get("lane") == "board":  # παρακολούθηση: μόνο rug ή λήξη, για να μετράμε και τα 10×
            if pct <= rug_pct or (m.get("liq") or 0) < rug_liq:
                _close(v, "loss", min(pct, rug_pct), now, rug=True)
            elif now - v["ts"] >= max_s:
                _close(v, "expired", pct, now)
            continue

        _apply_exits(v, pct, m, now, tp, sl, rug_pct, rug_liq, max_s)


def _trail_for(plan: dict, peak: float) -> float:
    steps = plan.get("trail_steps") or []
    if steps:
        t = steps[0][1]
        for frm, tr in steps:
            if peak >= frm:
                t = tr
        return t
    return float(plan.get("trail") or 0)


def _apply_exits(v: dict, pct: float, m: dict, now: float, tp: float, sl: float,
                 rug_pct: float, rug_liq: float, max_s: float) -> None:
    """Οι κανόνες εξόδου με τη σειρά: rug → μερικές πωλήσεις → TP → trailing → stop → χρόνος.
    Το stop/trailing γεμίζει στην τιμή που ΕΙΔΑΜΕ (όχι στο ακριβές επίπεδο): έτσι γίνεται στην πράξη
    όταν ελέγχουμε ανά λίγα λεπτά."""
    plan = v.get("plan") or {}
    if pct <= rug_pct or (m.get("liq") or 0) < rug_liq:
        _close(v, "loss", min(pct, rug_pct), now, rug=True, reason="rug")
        return
    for i, x in enumerate(plan.get("partials") or []):
        if i not in v.setdefault("done", []) and pct >= x["at"] and v.get("left", 1.0) > 0:
            frac = min(v["left"], x["sell"] / 100)
            v["realized"] = v.get("realized", 0.0) + frac * x["at"]
            v["left"] = round(v["left"] - frac, 4)
            v["done"].append(i)
    if v.get("left", 1.0) <= 1e-6:
        _close(v, "win", 0.0, now, reason="μερικές πωλήσεις")
        return
    if tp and pct >= tp:
        _close(v, "win", tp, now, reason=f"TP +{tp:.0f}%")
        return
    trail = _trail_for(plan, v["peak_pct"])
    armed = v.get("done") or (plan.get("trail_after") and v["peak_pct"] >= plan["trail_after"])
    if trail and armed:
        level = ((1 + v["peak_pct"] / 100) * (1 - trail / 100) - 1) * 100
        if pct <= level:
            _close(v, "win", pct, now, reason=f"trailing {trail:.0f}% από κορυφή {v['peak_pct']:+.0f}%")
            return
    if pct <= sl:
        _close(v, "loss", pct if "plan" in v else sl, now, reason=f"stop {sl:.0f}%")
        return
    tmin = float(plan.get("time_min") or 0)
    if (tmin and now - v["ts"] >= tmin * 60) or now - v["ts"] >= max_s:
        _close(v, "expired", pct, now, reason="χρόνος")


# ---------------------------------------------------------------- 3. μηνύματα
def _when(ts: float, tz) -> str:
    return datetime.fromtimestamp(ts, tz).strftime("%H:%M")


def _tag(v: dict) -> str:
    s = _strategy_of(v)
    return "" if s == "A" else f" [{esc(s)}]"


def _open_line(v: dict, tz) -> str:
    pct = pct_of(v)
    dot = "🟢" if pct >= 0 else "🔴"
    return (f"{dot} <b>${esc(v['symbol'])}</b>{_tag(v)} {pct:+.0f}% · κορυφή {v['peak_pct']:+.0f}% · "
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
    return f"{head}{_tag(v)} · μπήκε {_when(v['ts'], tz)} @ MC {_money(v['entry_mc'])}"


def _send_check(cfg: dict, store, tg, since: float, tz) -> None:
    tr = book(store)
    open_ = [v for v in tr.values() if v["status"] == "open" and v.get("lane") != "board"]
    new = [v for v in tr.values() if v["closed_ts"] and v["closed_ts"] > since and v.get("lane") != "board"]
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
    open_pct = sum(value_pct(v) for v in open_)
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


def strategy_names(cfg: dict) -> list[str]:
    return [s["name"] for s in _strategies(cfg)]


def decision_buttons(cfg: dict, mint: str) -> list[list[tuple[str, str]]]:
    """Κουμπιά κάτω από κάθε σήμα: ένα ανά στρατηγική (A / B / C) και «δεν μπαίνω». Ένα σε κάθε γραμμή."""
    rows = [[(f"Μπαίνω {s['name']}{' · ' + s['label'] if s['label'] else ''} ({_short(s)})", f"d|{s['name']}|{mint}")]
            for s in _strategies(cfg)]
    return rows + [[("❌ Δεν μπαίνω", f"d|N|{mint}")]]


def poll_decisions(cfg: dict, store, tg) -> None:
    """Διαβάζει τα κλικ σου στα κουμπιά. Δέχεται μόνο από τη δική σου συνομιλία."""
    if not tg.token or tg.dry_run or not tg.chat_id:
        return
    names = set(strategy_names(cfg))
    off = int(store.cursor("tg_offset") or 0)
    updates = tg_api.get_updates(tg.token, off)
    handled = False
    for u in updates:
        off = max(off, int(u.get("update_id", 0)) + 1)
        cb = u.get("callback_query")
        if not cb:
            continue
        chat = str(((cb.get("message") or {}).get("chat") or {}).get("id", ""))
        if chat != str(tg.chat_id):
            continue
        parts = (cb.get("data") or "").split("|", 2)
        if len(parts) != 3 or parts[0] != "d" or (parts[1] != "N" and parts[1] not in names):
            continue
        _, dec, mint = parts
        sym = book(store).get(mint, {}).get("symbol", "")
        label = "δεν μπαίνω" if dec == "N" else f"μπαίνω με στρατηγική {dec}"
        store.data.setdefault("decisions", {})[mint] = {"dec": dec, "ts": time.time(), "symbol": sym}
        log.info("απόφαση: $%s → %s (%s)", sym or mint[:8], dec, mint)
        msg_id = (cb.get("message") or {}).get("message_id")
        if msg_id:  # η επιλογή φαίνεται στο ίδιο το μήνυμα, ακόμα κι αν χαθεί το αναδυόμενο
            tg_api.mark_chosen(tg.token, tg.chat_id, msg_id, label.capitalize() if dec == "N" else label)
        tg_api.answer_callback(tg.token, cb.get("id", ""), f"Καταγράφηκε: ${sym} → {label}")
        handled = True
    if off:
        store.set_cursor("tg_offset", off)
    if handled:
        store.save()  # να μη χαθεί η επιλογή αν σταματήσει το run


def _outcome(store, mint: str, strategy: str, cfg: dict) -> dict | None:
    key = mint if strategy == strategy_names(cfg)[0] else f"{mint}|{strategy}"
    return book(store).get(key)


def _decisions_block(cfg: dict, store, since: float, pos: float) -> str:
    dec = {m: d for m, d in store.data.get("decisions", {}).items() if d.get("ts", 0) >= since}
    if not dec:
        return "🎯 <b>Οι επιλογές σου</b>: καμία απάντηση στα κουμπιά."
    pl_in = 0.0
    out_in, out_out = [], []
    for mint, d in dec.items():
        rec = _outcome(store, mint, d["dec"], cfg) if d["dec"] != "N" else None
        if d["dec"] != "N":
            if rec is None:
                continue
            pct = value_pct(rec)
            pl_in += pos / 100 * pct
            out_in.append(f"• ${esc(d.get('symbol', ''))} με {esc(d['dec'])}: {pct:+.0f}% "
                          f"({pos / 100 * pct:+.1f}$){'' if rec['status'] != 'open' else ' · ανοιχτό'}")
        else:
            first = _outcome(store, mint, strategy_names(cfg)[0], cfg)
            if first is None:
                continue
            pct = value_pct(first)
            tag = "θα είχε κερδίσει" if pct > 0 else "δεν θα είχε κερδίσει"
            out_out.append(f"• ${esc(d.get('symbol', ''))}: {tag} ({pct:+.0f}% με {strategy_names(cfg)[0]})")
    lines = ["🎯 <b>Οι επιλογές σου</b>"]
    lines.append(f"Μπήκα: <b>{len(out_in)}</b> · P/L ({pos:.0f}$ ανά σήμα): <b>{pl_in:+,.1f}$</b>")
    lines += out_in[:15]
    if out_out:
        lines.append(f"Δεν μπήκα: <b>{len(out_out)}</b>")
        lines += out_out[:10]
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
    if not book(store):
        text = "🧾 <b>Σύνοψη ημέρας</b>: σήμερα δεν στάλθηκε κανένα σήμα."
    else:
        text = _strategy_blocks(cfg, store, midnight, pos, "🧾 <b>Σύνοψη ημέρας</b> (σήματα από 00:00)")
    parts = [text]
    if book(store):
        parts.append(_coins_block(cfg, store, midnight, pos, "🪙 <b>Νομίσματα ημέρας</b>"))
    if local.weekday() == 6:  # Κυριακή: και εβδομαδιαία σύνοψη
        parts.append(_strategy_blocks(cfg, store, now - WEEK_S, pos, "📅 <b>Εβδομάδα</b> (7 μέρες)"))
        parts.append(_coins_block(cfg, store, now - WEEK_S, pos, "🪙 <b>Νομίσματα εβδομάδας</b>"))
    if (local + timedelta(days=1)).month != local.month:  # τελευταία μέρα του μήνα: και μηνιαία
        month_start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
        parts.append(_strategy_blocks(cfg, store, month_start, pos, f"🗓️ <b>Μήνας</b> ({local:%m/%Y})"))
        parts.append(_coins_block(cfg, store, month_start, pos, "🪙 <b>Νομίσματα μήνα</b>"))
    ok = True
    for part in parts:
        for chunk in _chunks(part):
            ok = tg.send(chunk) and ok
    if ok:
        store.set_cursor("tracker_summary_day", day)
    for part in _board_messages(store, midnight):  # ο πίνακας αφηγημάτων: χωρισμένος σε μηνύματα
        tg.send(part)


def _chunks(text: str, limit: int = 3800) -> list[str]:
    """Το Telegram δέχεται ~4000 χαρακτήρες ανά μήνυμα: χωρίζουμε σε γραμμές."""
    out, cur = [], ""
    for ln in text.split("\n"):
        if len(cur) + len(ln) + 1 > limit and cur:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n{ln}" if cur else ln
    if cur:
        out.append(cur)
    return out


def _coins_block(cfg: dict, store, since: float, pos: float, title: str) -> str:
    """Ένα-ένα τα νομίσματα: από πού ήρθε, γιατί έγινε viral, τι έβγαλε κάθε στρατηγική, τι διάλεξες."""
    sts = _strategies(cfg)
    first = sts[0]["name"]
    rows = [v for v in book(store).values() if v.get("lane") != "board" and v["ts"] >= since
            and _strategy_of(v) == first]
    if not rows:
        return f"{title}: κανένα σήμα."
    decs = store.data.get("decisions", {})

    def res(mint, name):
        rec = _outcome(store, mint, name, cfg)
        return None if rec is None else value_pct(rec)

    def best_of(v):
        vals = [x for x in (res(v["mint"], st["name"]) for st in sts) if x is not None]
        return max(vals) if vals else 0.0
    rows.sort(key=best_of, reverse=True)
    lines = [f"{title} ({len(rows)}) · από το καλύτερο στο χειρότερο"]
    if len(rows) > 1:
        lines.append(f"🏆 Καλύτερο: <b>${esc(rows[0]['symbol'])}</b> ({best_of(rows[0]):+.0f}%) · "
                     f"💀 Χειρότερο: <b>${esc(rows[-1]['symbol'])}</b> ({best_of(rows[-1]):+.0f}%)")
    shown = rows if len(rows) <= 15 else rows[:10] + rows[-5:]
    for v in shown:
        per = " · ".join(f"{st['name']} {res(v['mint'], st['name']):+.0f}%"
                         for st in sts if res(v["mint"], st["name"]) is not None)
        d = decs.get(v["mint"])
        if d and d.get("dec") not in (None, "N") and res(v["mint"], d["dec"]) is not None:
            pl = res(v["mint"], d["dec"])
            mine = f"μπήκες με {esc(d['dec'])} → {'✅ κέρδος' if pl > 0 else '❌ ζημιά'} {pl:+.0f}% ({pos / 100 * pl:+.1f}$)"
        elif d and d.get("dec") == "N":
            mine = "δεν μπήκες"
        else:
            mine = "χωρίς επιλογή"
        state = "ανοιχτό" if v["status"] == "open" else ("RUG" if v.get("rug") else (v.get("exit") or v["status"]))
        lines.append(f"• <b>${esc(v['symbol'])}</b> MC {_money(v['entry_mc'])} → κορυφή {v['peak_pct']:+.0f}% · {esc(state)}")
        lines.append(f"   📡 Πηγή: {esc(v.get('src') or '?')}")
        why = v.get("why") or v.get("news") or ""
        if why:
            lines.append(f"   ❓ Γιατί: {esc(why[:140])}")
        if v.get("story"):
            lines.append(f"   🔎 Ιστορία: {esc(v['story'][:110])}")
        lines.append(f"   📈 {per} · 🎯 {mine}")
    if len(rows) > 15:
        lines.append(f"(δείχνω 10 καλύτερα και 5 χειρότερα από {len(rows)})")
    return "\n".join(lines)


def _p(v) -> str:
    return "?" if v is None else f"{v:.1f}%"


def _board_messages(store, since: float) -> list[str]:
    rows = [v for v in book(store).values() if v.get("lane") == "board" and v["ts"] >= since]
    if not rows:
        return []
    rows.sort(key=lambda v: v["peak_pct"], reverse=True)
    tenx = sum(1 for v in rows if v["peak_pct"] >= 900)
    dbl = sum(1 for v in rows if v["peak_pct"] >= 100)
    rugs = sum(1 for v in rows if v["rug"])
    head = (f"📋 <b>Πίνακας αφηγημάτων</b> σήμερα: {len(rows)} νομίσματα γύρω από αφηγήματα · "
            f"rugs {rugs} · πάνω από 2×: {dbl} · πάνω από 10×: {tenx}\n"
            f"(κατάταξη κατά κορυφή· 15′/1h/6h/24h = μεταβολή από την είσοδο)")
    lines = []
    for v in rows:
        snap = v.get("snap") or {}

        def s(k):
            return f"{snap[k]['pct']:+.0f}%" if k in snap else "–"
        status = "RUG" if v["rug"] else ("ανοιχτό" if v["status"] == "open" else f"{v['closed_pct']:+.0f}%")
        f = v.get("feat") or {}
        feat = (f"Top10 {_p(f.get('top10_pct'))} · Dev {_p(f.get('dev_pct'))} · "
                f"LP {_p(f.get('lp_locked_pct'))} · 🔴{f.get('danger', 0)}")
        lines.append(f"• <b>${esc(v['symbol'])}</b> MC {_money(v['entry_mc'])} · 15′ {s('15m')} · 1h {s('1h')} · "
                     f"6h {s('6h')} · 24h {s('24h')} · κορυφή {v['peak_pct']:+.0f}% · {status}\n"
                     f"   {esc(v['src'])} · {feat}")
    out, chunk = [], [head]
    for ln in lines:
        if sum(len(c) for c in chunk) + len(ln) > 3500:
            out.append("\n".join(chunk))
            chunk = []
        chunk.append(ln)
    out.append("\n".join(chunk))
    return out


def _by_source(rows: list[dict], pos: float) -> str:
    """Αποτελέσματα ανά πηγή αφηγήματος (X:λογαριασμός, news:…, TikTok, trending…)."""
    groups: dict[str, list[dict]] = {}
    for v in rows:
        if v["status"] != "open":
            groups.setdefault(v.get("src") or "χωρίς πηγή (παλιά σήματα)", []).append(v)
    if not groups:
        return ""
    stats = []
    for src, vs in groups.items():
        won = sum(1 for v in vs if _is_win(v))
        pl = pos / 100 * sum(v["closed_pct"] for v in vs)
        stats.append((pl, src, len(vs), won))
    stats.sort(reverse=True)
    # αν είναι πολλές πηγές, δείχνουμε τις 5 καλύτερες ΚΑΙ τις 5 χειρότερες (οι χειρότερες είναι αυτές που ψάχνουμε)
    shown = stats if len(stats) <= 10 else stats[:5] + stats[-5:]
    title = "<b>Ανά πηγή</b> (κλειστά, από το καλύτερο P/L)"
    if len(stats) > 10:
        title = f"<b>Ανά πηγή</b> ({len(stats)} πηγές · 5 καλύτερες και 5 χειρότερες)"
    lines = [title]
    rugs = {src: sum(1 for v in vs if v.get("rug")) for src, vs in groups.items()}
    for pl, src, n, won in shown:
        lines.append(f"• {esc(src)}: {won}/{n} κερδοφόρα · rugs {rugs[src]} · P/L {pl:+.1f}$")
    return "\n".join(lines)


def _by_news(rows: list[dict], pos: float) -> str:
    """Κλειστά σήματα ανά είδηση/tweet που τα προκάλεσε (καλύτερες 5 και χειρότερες 5)."""
    groups: dict[str, list[dict]] = {}
    for v in rows:
        if v["status"] != "open":
            key = (v.get("news") or "").strip() or f"(χωρίς κείμενο: {v.get('src') or 'άγνωστη'})"
            groups.setdefault(key[:80], []).append(v)
    if not groups:
        return ""
    stats = []
    for key, vs in groups.items():
        won = sum(1 for v in vs if _is_win(v))
        pl = pos / 100 * sum(v["closed_pct"] for v in vs)
        stats.append((pl, key, len(vs), won))
    stats.sort(reverse=True)
    shown = stats if len(stats) <= 10 else stats[:5] + stats[-5:]
    lines = ["<b>Ανά είδηση</b> (κλειστά, από το καλύτερο P/L)"]
    for pl, key, n, won in shown:
        lines.append(f"• {esc(key)}: {won}/{n} κερδοφόρα · P/L {pl:+.1f}$")
    return "\n".join(lines)


def _by_flag(rows: list[dict]) -> str:
    """Πόσα rugs είχαν κάθε σημαία RugCheck, σε σύγκριση με όλα τα κλειστά σήματα που την είχαν."""
    closed = [v for v in rows if v["status"] != "open"]
    rugs = [v for v in closed if v["rug"]]
    if not closed:
        return ""
    count_all: dict[str, int] = {}
    count_rug: dict[str, int] = {}
    for v in closed:
        for f in set(v.get("rugw") or []):
            count_all[f] = count_all.get(f, 0) + 1
            if v["rug"]:
                count_rug[f] = count_rug.get(f, 0) + 1
    if not count_all:
        return ""
    lines = [f"<b>Σημαίες RugCheck</b> (rugs: {len(rugs)} από {len(closed)} κλειστά)"]
    for f, n in sorted(count_all.items(), key=lambda kv: -count_rug.get(kv[0], 0))[:8]:
        lines.append(f"• {esc(f)}: σε {count_rug.get(f, 0)} rugs · σε {n} σήματα συνολικά")
    return "\n".join(lines)


def _strategy_blocks(cfg: dict, store, since: float, pos: float, title: str) -> str:
    parts = [title]
    for st in _strategies(cfg):
        rows = [v for v in book(store).values() if _strategy_of(v) == st["name"] and v["ts"] >= since
                and v.get("lane") != "board"]
        label = f"Στρατηγική {st['name']}{' ' + st['label'] if st['label'] else ''} ({_short(st)})"
        parts.append(_summary(f"📘 <b>{label}</b>", rows, pos) if rows else f"📘 <b>{label}</b>: καμία εγγραφή")
        if rows and st["name"] == strategy_names(cfg)[0]:
            src_block = _by_source(rows, pos)
            if src_block:
                parts.append(src_block)
            flag_block = _by_flag(rows)
            if flag_block:
                parts.append(flag_block)
            news_block = _by_news(rows, pos)
            if news_block:
                parts.append(news_block)
    parts.append(_decisions_block(cfg, store, since, pos))
    return "\n\n".join(parts)


def maybe_report(cfg: dict, store, tg) -> None:
    """Κάθε 30' ο έλεγχος τιμών, και μία φορά τη μέρα η σύνοψη."""
    tc = _tc(cfg)
    if not tc.get("enabled", True):
        return
    poll_decisions(cfg, store, tg)
    tz = _tz(cfg)
    now = time.time()
    every = float(tc.get("report_every_minutes", 0) or 0)
    if every <= 0:  # ο έλεγχος τιμών κάθε 30' είναι κλειστός: μόνο σύνοψη ημέρας / εβδομάδας / μήνα
        _maybe_summary(cfg, store, tg, now, tz)
        return
    last = store.cursor("tracker_report_last")
    if last is None:  # πρώτο τρέξιμο: ξεκινάμε το ρολόι, δεν στέλνουμε
        store.set_cursor("tracker_report_last", now)
        last = now
    if now - last >= every * 60 - 30:
        store.set_cursor("tracker_report_last", now)
        _send_check(cfg, store, tg, last, tz)
    _maybe_summary(cfg, store, tg, now, tz)
