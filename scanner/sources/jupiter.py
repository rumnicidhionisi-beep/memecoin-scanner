"""Jupiter Tokens API v2 (δωρεάν, χωρίς κλειδί, ~0,5 κλήσεις/δευτ.).

Δίνει ό,τι λείπει από το DexScreener:
  • organicScore 0–100: πόσο από τις συναλλαγές είναι αληθινοί άνθρωποι και όχι bots
  • holderCount: πόσοι κάτοχοι
  • audit.isSus: το Jupiter το έχει σημαδέψει ύποπτο
"""
import time

from ..http import get_json

URL = "https://api.jup.ag/tokens/v2/search"
_CACHE: dict[str, tuple[float, dict]] = {}
_LAST = [0.0]


def info(mint: str) -> dict:
    """{} αν δεν απαντήσει. Cache 10 λεπτά."""
    hit = _CACHE.get(mint)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    wait = 2.1 - (time.time() - _LAST[0])  # όριο χωρίς κλειδί: 0,5/δευτ.
    if wait > 0:
        time.sleep(wait)
    _LAST[0] = time.time()
    data = get_json(URL, params={"query": mint}, timeout=10, retries=1)
    tok = next((t for t in data if isinstance(t, dict) and t.get("id") == mint), None) \
        if isinstance(data, list) else None
    out = {}
    if tok:
        audit = tok.get("audit") or {}
        st = tok.get("stats1h") or {}
        out = {"organic": tok.get("organicScore"), "organic_label": tok.get("organicScoreLabel") or "",
               "holders": tok.get("holderCount"), "holder_change_1h": st.get("holderChange"),
               "sus": bool(audit.get("isSus")), "verified": bool(tok.get("isVerified"))}
    _CACHE[mint] = (time.time(), out)
    return out
