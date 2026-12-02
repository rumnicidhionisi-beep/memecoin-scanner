import pytest


@pytest.fixture(autouse=True)
def no_boost_lookup(monkeypatch):
    """Tests never call DexScreener's boost list."""
    from scanner.sources import dexscreener
    monkeypatch.setattr(dexscreener, "is_boosted", lambda mint: False)
