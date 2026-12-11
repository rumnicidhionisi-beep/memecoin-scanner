"""Περιγραφή νομίσματος: τι λέει το ίδιο για τον εαυτό του (description, site, X).

Πηγές, με τη σειρά (όλες δωρεάν, best effort):
  1. DexScreener token profiles (όταν ο dev έχει πληρώσει profile, έχει description)
  2. pump.fun API (description / twitter / website από τη δημιουργία του νομίσματος)
  3. Metaplex metadata JSON (IPFS) από το uri του pump.fun
Αν δεν βρεθεί τίποτα επιστρέφει κενά πεδία· το μήνυμα το λέει.
"""
import logging
import time

from ..http import get_json

log = logging.getLogger("scanner")
PROFILES: dict[str, dict] = {}   # mint -> {"description", "website"} από τα DexScreener profiles
_CACHE: dict[str, tuple[float, dict]] = {}
PUMP_API = ("https://frontend-api-v3.pump.fun/coins/{mint}", "https://frontend-api.pump.fun/coins/{mint}")
IPFS_GATEWAYS = ("https://ipfs.io/ipfs/", "https://cf-ipfs.com/ipfs/")


def remember_profile(t: dict) -> None:
    """Καλείται για κάθε DexScreener profile που διαβάζουμε (latest profiles / boosts)."""
    mint = t.get("tokenAddress")
    if not mint:
        return
    links = t.get("links") or []
    site = next((l.get("url") for l in links if isinstance(l, dict)
                 and (l.get("type") or l.get("label") or "").lower() in ("website", "site")), "")
    if t.get("description") or site:
        PROFILES[mint] = {"description": (t.get("description") or "").strip(), "website": site or ""}
    if len(PROFILES) > 3000:
        for k in list(PROFILES)[:1000]:
            PROFILES.pop(k, None)


def _ipfs(uri: str) -> dict:
    if not uri:
        return {}
    if "/ipfs/" in uri:
        cid = uri.split("/ipfs/", 1)[1]
        for g in IPFS_GATEWAYS:
            data = get_json(g + cid, timeout=8, retries=0)
            if isinstance(data, dict):
                return data
        return {}
    data = get_json(uri, timeout=8, retries=0) if uri.startswith("http") else None
    return data if isinstance(data, dict) else {}


def describe(mint: str) -> dict:
    """{"description", "website", "x"} — κενά αν δεν βρεθεί τίποτα. Cache 1 ώρα."""
    hit = _CACHE.get(mint)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    out = {"description": "", "website": "", "x": ""}
    prof = PROFILES.get(mint)
    if prof:
        out.update(description=prof["description"], website=prof["website"])
    if not out["description"]:
        pump = None
        for url in PUMP_API:
            pump = get_json(url.format(mint=mint), timeout=8, retries=0)
            if isinstance(pump, dict) and pump.get("mint"):
                break
            pump = None
        if pump:
            out["description"] = (pump.get("description") or "").strip()
            out["website"] = out["website"] or pump.get("website") or ""
            out["x"] = pump.get("twitter") or ""
            if not out["description"]:
                md = _ipfs(pump.get("metadata_uri") or "")
                out["description"] = (md.get("description") or "").strip()
    out["description"] = out["description"][:400]
    _CACHE[mint] = (time.time(), out)
    return out
