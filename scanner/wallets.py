"""Παρακολούθηση πορτοφολιών (π.χ. καλοί traders από Kolscan / GMGN).

Τα πορτοφόλια μπαίνουν στο config.yaml → wallets.list. Ο scanner γράφεται στο PumpPortal
(subscribeAccountTrade, στην ΙΔΙΑ σύνδεση με τα νέα tokens: το PumpPortal επιτρέπει μόνο μία).
Κάθε αγορά τους καταγράφεται· το νόμισμα περνάει από τα ίδια φίλτρα με όλα τα άλλα
(≥ $50K MC, μετά το migration, ασφάλεια) και το μήνυμα λέει ποιοι το αγόρασαν.

Κόστος: οι trade συνδρομές του PumpPortal χρεώνονται (≈0,01 SOL ανά 10.000 μηνύματα) από το
πορτοφόλι του PUMPPORTAL_API_KEY. Με άδεια λίστα δεν γίνεται καμία συνδρομή.
"""
import time

KEEP_S = 24 * 3600


def watched(cfg: dict) -> dict[str, str]:
    """address -> όνομα, μόνο αν wallets.enabled."""
    wc = cfg.get("wallets") or {}
    if not wc.get("enabled", True):
        return {}
    out = {}
    for w in wc.get("list") or []:
        if isinstance(w, str):
            out[w.strip()] = w.strip()[:4] + "…" + w.strip()[-4:]
        elif isinstance(w, dict) and w.get("address"):
            out[w["address"].strip()] = str(w.get("name") or w["address"][:6])
    return {a: n for a, n in out.items() if 32 <= len(a) <= 44}


def record_trade(msg: dict, cfg: dict, store, now: float | None = None) -> bool:
    """Μήνυμα trade από το PumpPortal. Κρατάει μόνο αγορές πορτοφολιών της λίστας."""
    names = watched(cfg)
    trader = msg.get("traderPublicKey") or msg.get("trader") or ""
    if trader not in names or (msg.get("txType") or "").lower() != "buy" or not msg.get("mint"):
        return False
    now = now or time.time()
    buys = store.data.setdefault("wallet_buys", {})
    rec = buys.setdefault(msg["mint"], {"ts": now, "wallets": {}, "symbol": msg.get("symbol", "")})
    rec["ts"] = now
    rec["wallets"][names[trader]] = {"ts": now, "sol": float(msg.get("solAmount") or 0)}
    return True


def recent_buys(store, cfg: dict, hours: float | None = None) -> dict[str, list[str]]:
    """mint -> ονόματα πορτοφολιών που αγόρασαν τις τελευταίες ώρες (καθαρίζει τα παλιά)."""
    wc = cfg.get("wallets") or {}
    hours = float(hours if hours is not None else wc.get("watch_hours", 6))
    now = time.time()
    buys = store.data.setdefault("wallet_buys", {})
    for m in [m for m, r in buys.items() if now - r.get("ts", 0) > KEEP_S]:
        buys.pop(m, None)
    need = int(wc.get("min_wallets", 1))
    out = {}
    for mint, r in buys.items():
        names = [n for n, v in r.get("wallets", {}).items() if now - v.get("ts", 0) <= hours * 3600]
        if len(names) >= need:
            out[mint] = names
    return out
