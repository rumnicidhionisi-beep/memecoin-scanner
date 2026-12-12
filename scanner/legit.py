"""Ποιο νόμισμα με αφήγημα αξίζει ειδοποίηση: αληθινό γεγονός + viral + ΠΡΙΝ το migration.

- Αληθινό: ειδήση (RSS) ή tweet από λογαριασμό tier-1. Όχι TikTok, όχι τυχαία tweets.
- Viral: τουλάχιστον `early_min_mentions` ξεχωριστές αναφορές (ειδήσεις/tweets) για τα ίδια
  keywords μέσα στις τελευταίες `viral_hours` ώρες.
- Πριν το migration: δεν έχει δει migrate event (PumpPortal) και το DexScreener δεν δείχνει
  ζευγάρι σε DEX (pumpswap, raydium κλπ)."""
import logging

log = logging.getLogger("scanner")
MIGRATED_DEX = {"pumpswap", "raydium", "meteora", "orca", "meteoradamm", "meteoradammv2", "raydiumcpmm",
                "raydiumclmm", "fluxbeam", "lifinity"}
# bonding curves (πριν το migration): δεν στέλνονται πια
BONDING_DEX = {"pumpfun", "launchlab", "moonshot", "meteoradbc", "boop", "believe", "bags", "heaven",
               "letsbonk", "bonkfun", "jupstudio", "dbc", "moonit", "printr", "rise",
               "raydium-launchpad", "raydiumlaunchpad", "launchpad"}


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


def post_migration(m: dict, store) -> bool:
    """Το νόμισμα έχει φύγει από τη bonding curve: event migration από PumpPortal ή pair σε κανονικό DEX.
    Άγνωστο dexId που ΔΕΝ είναι bonding curve μετράει ως DEX (π.χ. νέα έκδοση Raydium/Meteora)."""
    if migrated(m.get("mint", ""), store):
        return True
    dex = (m.get("dex") or "").lower()
    if not dex:
        return False
    return dex in MIGRATED_DEX or dex not in BONDING_DEX


NEWS_SOURCES = ("news", "truth")


def trusted(n: dict, store, hours: float = 6.0) -> bool:
    """Αφήγημα που επιτρέπεται να ανοίγει αναζήτηση νομισμάτων:
    • είδηση (RSS) ή ανάρτηση Truth Social
    • ή tweet από λογαριασμό tier-1 (άνθρωπος με επίσημη φωνή: ομιλητής, πολιτικός, μεγάλος δημιουργός)
    • ή οποιοδήποτε άλλο (tier-2 KOL, TikTok, viral) ΜΟΝΟ αν το επιβεβαιώνει είδηση μέσα σε `hours`.
    Τα viral tweets χωρίς είδηση δεν ανοίγουν αφήγημα (εκεί βγαίνουν τα ψεύτικα)."""
    if n.get("source") in NEWS_SOURCES:
        return True
    if n.get("source") == "x" and n.get("tier") == 1:
        return True
    return corroborated(n, store, hours)


def corroborated(n: dict, store, hours: float = 6.0) -> bool:
    kws = {k.lower() for k in n.get("keywords", [])}
    if not kws:
        return False
    for m in store.active_narratives(hours):
        if m.get("source") in NEWS_SOURCES and kws & {k.lower() for k in m.get("keywords", [])}:
            return True
    return False


def story(narrative: dict | None, social: dict | None, wallets: list | None, store, cfg: dict) -> tuple[bool, str]:
    """Υπάρχει πραγματική ιστορία πίσω από το νόμισμα; (ok, πηγή)
    • είδηση ή tweet tier-1 με αρκετές αναφορές (gate)
    • ή (μόνο αν focus.allow_kol_story = true) ποιοτικοί λογαριασμοί στο X (KOLs)
    • ή αγόρασαν πορτοφόλια που παρακολουθούμε"""
    fc = cfg.get("focus") or {}
    so = social or {}
    q, authors = int(so.get("quality_authors") or 0), int(so.get("authors") or 0)
    kol_q, kol_a = int(fc.get("kol_min_quality_accounts", 3)), int(fc.get("kol_min_authors", 5))
    allow_kol = bool(fc.get("allow_kol_story", False))
    if narrative:
        ok, why = gate(narrative, store, cfg)
        if ok:
            return True, f"είδηση/διάσημος ({why})"
        if allow_kol and q >= max(1, kol_q - 1):
            return True, f"αφήγημα + {q} ποιοτικοί λογαριασμοί στο X"
    if allow_kol and q >= kol_q and authors >= kol_a:
        return True, f"KOLs: {q} λογαριασμοί με 5K+ followers ({authors} συνολικά)"
    if wallets and (cfg.get("wallets") or {}).get("counts_as_story", True):
        return True, "αγόρασαν πορτοφόλια που παρακολουθούμε: " + ", ".join(wallets[:3])
    return False, "χωρίς είδηση/αναφορά από αξιόπιστη πηγή"
