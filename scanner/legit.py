"""Ποιο νόμισμα με αφήγημα αξίζει ειδοποίηση: αληθινό γεγονός + viral + ΠΡΙΝ το migration.

- Αληθινό: ειδήση (RSS) ή tweet από λογαριασμό tier-1. Όχι TikTok, όχι τυχαία tweets.
- Viral: τουλάχιστον `early_min_mentions` ξεχωριστές αναφορές (ειδήσεις/tweets) για τα ίδια
  keywords μέσα στις τελευταίες `viral_hours` ώρες.
- Πριν το migration: δεν έχει δει migrate event (PumpPortal) και το DexScreener δεν δείχνει
  ζευγάρι σε DEX (pumpswap, raydium κλπ)."""
import logging

log = logging.getLogger("scanner")
MIGRATED_DEX = {"pumpswap", "raydium", "meteora", "orca", "moonshot"}


def legit_source(n: dict) -> bool:
    return n.get("source") == "news" or (n.get("source") == "x" and n.get("tier") == 1)


def _key(n: dict) -> str:
    return n.get("pid") or f"{n.get('author', '')}|{(n.get('text') or '')[:60]}"


def mentions(n: dict, store, hours: float) -> int:
    """Ξεχωριστές αναφορές (ειδήσεις/tweets) που μοιράζονται keyword με το n, μέσα στις `hours` ώρες."""
    kws = {k.lower() for k in n.get("keywords", [])}
    seen = set()
    for m in store.active_narratives(hours):
        if kws & {k.lower() for k in m.get("keywords", [])}:
            seen.add(_key(m))
    seen.add(_key(n))
    return len(seen)


def gate(n: dict, store, cfg: dict) -> tuple[bool, str]:
    """(ok, λόγος). ok = αληθινό γεγονός και αρκετά viral. Δεν ελέγχει το migration."""
    if not legit_source(n):
        return False, "δεν είναι είδηση ή tweet από tier-1 λογαριασμό"
    gc = cfg.get("pumpfun", {})
    need = int(gc.get("early_min_mentions", 2))
    count = mentions(n, store, float(gc.get("viral_hours", 6)))
    if count < need:
        return False, f"μόνο {count} αναφορά(ές), θέλουμε {need}"
    return True, f"{count} αναφορές"


def migrated(mint: str, store) -> bool:
    return mint in store.data.get("migrated", {})


def mark_migrated(mint: str, store, now: float) -> None:
    store.data.setdefault("migrated", {})[mint] = now


def is_migrated_pair(pair: dict) -> bool:
    return (pair.get("dexId") or "").lower() in MIGRATED_DEX
