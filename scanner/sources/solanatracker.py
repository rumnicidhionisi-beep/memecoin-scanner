"""Solana Tracker Data API: bundles, snipers, insiders, dev — ό,τι βλέπεις στο Padre.

Δωρεάν πλάνο: 2.500 κλήσεις τον μήνα (~80 τη μέρα), γι' αυτό καλείται ΜΟΝΟ για νόμισμα που
πέρασε όλα τα άλλα φίλτρα και ετοιμάζεται να σταλεί. Χωρίς SOLANATRACKER_API_KEY δεν κάνει τίποτα.
Το σχήμα της απάντησης δεν είναι πλήρως τεκμηριωμένο: διαβάζεται αμυντικά.
"""
import time

from ..http import get_json

BASE = "https://data.solanatracker.io"
_CACHE: dict[str, tuple[float, dict]] = {}


def _pct(v):
    try:
        return round(float(v), 1)
    except (TypeError, ValueError):
        return None


def _part(risk: dict, name: str) -> dict:
    d = risk.get(name)
    if isinstance(d, dict):
        return {"count": d.get("count"), "pct": _pct(d.get("totalPercentage", d.get("percentage")))}
    return {}


def parse(data: dict) -> dict:
    risk = (data or {}).get("risk") or {}
    dev = risk.get("dev") or {}
    return {
        "snipers": _part(risk, "snipers"),
        "bundlers": _part(risk, "bundlers"),
        "insiders": _part(risk, "insiders"),
        "dev_pct": _pct(dev.get("percentage")) if isinstance(dev, dict) else None,
        "top10_pct": _pct(risk.get("top10")),
        "score": risk.get("score"),
        "rugged": bool(risk.get("rugged")),
        "holders": (data or {}).get("holders"),
    }


def risk(key: str, mint: str) -> dict:
    """{} αν δεν υπάρχει κλειδί ή δεν απαντήσει. Cache 30 λεπτά (εξοικονόμηση κλήσεων)."""
    if not key or not mint:
        return {}
    hit = _CACHE.get(mint)
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    data = get_json(f"{BASE}/tokens/{mint}", headers={"x-api-key": key}, timeout=15, retries=1)
    out = parse(data) if isinstance(data, dict) else {}
    _CACHE[mint] = (time.time(), out)
    return out
