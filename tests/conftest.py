import pytest


@pytest.fixture(autouse=True)
def no_boost_lookup(monkeypatch):
    """Tests never call DexScreener's boost list."""
    from scanner.sources import dexscreener
    monkeypatch.setattr(dexscreener, "is_boosted", lambda mint: False)


@pytest.fixture(autouse=True)
def no_network_trending(monkeypatch):
    """Tests never call GeckoTerminal / pump.fun."""
    from scanner.sources import dexscreener, jupiter, meta
    monkeypatch.setattr(dexscreener, "gecko_trending_tokens", lambda *a, **k: [])
    monkeypatch.setattr(meta, "describe", lambda mint: {"description": "", "website": "", "x": ""})
    monkeypatch.setattr(jupiter, "info", lambda mint: {})


def legacy(cfg: dict) -> dict:
    """Οι ρυθμίσεις πριν τον Δεκέμβριο 2026 (χωρίς φίλτρα $50K / migration / ιστορίας), για τα παλιά tests."""
    cfg["focus"] = {"min_market_cap": 0, "require_migrated": False, "require_story": False}
    cfg["matching"]["min_market_cap"] = 10000
    cfg["onchain"]["early"]["min_market_cap"] = 50000
    cfg["onchain"]["survivors"]["min_market_cap"] = 80000
    cfg["alerts"].update(narrative_only_alerts=True, board_live=True, digest_every_minutes=30)
    cfg["pumpfun"]["early_warning"] = True
    cfg["tracker"].update(report_every_minutes=30, strategies=[
        {"name": "A", "take_profit_pct": 20, "stop_loss_pct": -30},
        {"name": "B", "take_profit_pct": 50, "stop_loss_pct": -30}])
    return cfg
