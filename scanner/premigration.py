"""Alert when a narrative coin's market cap crosses a threshold BEFORE it migrates to PumpSwap.

Alert only: it never buys or sells. Off unless pre_migration.enabled is true AND a PumpPortal key exists."""
import logging
import time

from . import alerts, tracker
from .sources import dexscreener as dex
from .sources import pumptrade

log = logging.getLogger("scanner")
WSOL = "So11111111111111111111111111111111111111112"


def sol_usd() -> float:
    pairs = dex.pairs_for_tokens([WSOL])
    best, liq_best = 0.0, -1.0
    for p in pairs:
        if (p.get("baseToken") or {}).get("address") != WSOL:
            continue
        liq = float((p.get("liquidity") or {}).get("usd") or 0)
        try:
            price = float(p.get("priceUsd") or 0)
        except ValueError:
            continue
        if price > 0 and liq > liq_best:
            best, liq_best = price, liq
    return best


def hits(mcs_sol: dict[str, float], price_sol: float, cfg: dict, store, now: float | None = None) -> list[tuple[str, float]]:
    """Mints whose market cap (USD) is inside [alert_mc_usd, max_mc_usd) and not alerted in the last 24h."""
    pm = cfg.get("pre_migration", {})
    lo, hi = float(pm.get("alert_mc_usd", 25000)), float(pm.get("max_mc_usd", 60000))
    now = now or time.time()
    done = store.data.setdefault("pre_alerted", {})
    out = []
    for mint, sol in mcs_sol.items():
        mc = sol * price_sol
        if not (lo <= mc < hi):
            continue
        if now - done.get(mint, 0) < 24 * 3600:
            continue
        out.append((mint, mc))
    return out


async def check(cfg: dict, store, tg) -> int:
    pm = cfg.get("pre_migration", {})
    key = cfg.get("secrets", {}).get("pumpportal_key", "")
    if not pm.get("enabled") or not key:
        return 0
    watch = store.watched(cfg.get("pumpfun", {}).get("watch_hours", 6))
    mints = list(watch)[-int(pm.get("max_mints", 40)):]
    if not mints:
        return 0
    mcs = await pumptrade.latest_market_caps(key, mints, float(pm.get("listen_seconds", 60)))
    if not mcs:
        return 0
    price = sol_usd()
    if not price:
        log.warning("pre-migration: no SOL price, skipping")
        return 0
    sent = 0
    for mint, mc in hits(mcs, price, cfg, store):
        rec = watch.get(mint, {})
        store.data["pre_alerted"][mint] = time.time()  # σημειώνεται ακόμα κι αν αποτύχει
        if not store.should_alert(mint, 0):  # ήδη ειδοποιήθηκε ως άλλο είδος σήματος
            continue
        sent_ok = tg.send(alerts.pre_migration_alert(mint, rec.get("symbol", ""), mc),
                          buttons=tracker.decision_buttons(cfg, mint))
        if sent_ok:
            store.mark_alerted(mint, 0)
            tracker.track(cfg, store, {"mint": mint, "symbol": rec.get("symbol", ""),
                                       "price": mc / tracker.PUMP_SUPPLY, "mc": mc},
                          "pre_migration", 0.0, "πριν το migration")
        store.add_event({"type": "coin", "mint": mint, "why": "πριν το migration"})
        sent += 1
    return sent
