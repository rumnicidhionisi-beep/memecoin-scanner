"""Περιγραφή νομίσματος: τι λέει το ίδιο για τον εαυτό του (description, site, X).

Πηγές, με τη σειρά (όλες δωρεάν, best effort):
  1. DexScreener token profiles (όταν ο dev έχει πληρώσει profile, έχει description)
  2. Metaplex metadata on-chain (δημόσιο Solana RPC) → uri → JSON με description/twitter/website.
     Αυτό δουλεύει για ΚΑΘΕ token (pump.fun, bonk κ.λπ.), χωρίς κλειδί.
  3. pump.fun API (Δεκ 2026: απαντά 404/530, κρατιέται μόνο ως εφεδρεία)
Αν δεν βρεθεί τίποτα επιστρέφει κενά πεδία· το μήνυμα το λέει.
"""
import base64
import logging
import struct
import time

from ..http import get_json, post_json

RPC = "https://api.mainnet-beta.solana.com"
METAPLEX = "metaqbxxUerdq28cj1RbAWkYQm3ybzjb6a8bt518x1s"


def _metadata_pda(mint: str) -> str:
    from solders.pubkey import Pubkey
    mp = Pubkey.from_string(METAPLEX)
    return str(Pubkey.find_program_address([b"metadata", bytes(mp), bytes(Pubkey.from_string(mint))], mp)[0])


def parse_metadata(raw: bytes) -> dict:
    """Metaplex Metadata (Borsh): key u8 · update_authority 32 · mint 32 · name/symbol/uri (u32 μήκος + bytes)."""
    off = 1 + 32 + 32
    out = {}
    for field in ("name", "symbol", "uri"):
        n = struct.unpack_from("<I", raw, off)[0]
        off += 4
        out[field] = raw[off:off + n].decode("utf-8", "ignore").rstrip("\x00").strip()
        off += n
    return out


def onchain_metadata(mint: str) -> dict:
    """name/symbol/uri από το Metaplex metadata account, μέσω δημόσιου RPC."""
    try:
        pda = _metadata_pda(mint)
    except Exception:
        return {}
    data = post_json(RPC, {"jsonrpc": "2.0", "id": 1, "method": "getAccountInfo",
                           "params": [pda, {"encoding": "base64"}]}, timeout=10) or {}
    val = (data.get("result") or {}).get("value") or {}
    try:
        return parse_metadata(base64.b64decode((val.get("data") or ["", ""])[0]))
    except Exception:
        return {}

log = logging.getLogger("scanner")
PROFILES: dict[str, dict] = {}   # mint -> {"description", "website"} από τα DexScreener profiles
_CACHE: dict[str, tuple[float, dict]] = {}
PUMP_API = ("https://frontend-api-v3.pump.fun/coins/{mint}", "https://frontend-api.pump.fun/coins/{mint}")
IPFS_GATEWAYS = ("https://ipfs.io/ipfs/", "https://gateway.pinata.cloud/ipfs/", "https://dweb.link/ipfs/")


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
        md = _ipfs(onchain_metadata(mint).get("uri", ""))
        if md:
            out["description"] = (md.get("description") or "").strip()
            out["website"] = out["website"] or md.get("website") or ""
            out["x"] = md.get("twitter") or ""
    if not out["description"]:
        for url in PUMP_API:
            pump = get_json(url.format(mint=mint), timeout=8, retries=0)
            if isinstance(pump, dict) and pump.get("mint"):
                out["description"] = (pump.get("description") or "").strip()
                out["website"] = out["website"] or pump.get("website") or ""
                out["x"] = out["x"] or pump.get("twitter") or ""
                break
    out["description"] = out["description"][:400]
    _CACHE[mint] = (time.time(), out)
    return out
