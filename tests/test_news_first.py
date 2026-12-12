"""Δεκ 2026: αφήγημα μόνο από είδηση / tier-1 / επιβεβαιωμένο από είδηση· Top10 με ελλείποντα = άγνωστο."""
from scanner import legit
from scanner.sources import rugcheck
from scanner.store import Store


def _narr(source, tier=2, kws=("gta6",), ts=None):
    import time
    return {"keywords": list(kws), "source": source, "tier": tier, "author": "x", "pid": f"{source}{tier}{kws}",
            "ts": ts or time.time(), "weight": 1.0}


def test_news_and_tier1_are_trusted(tmp_path):
    store = Store(tmp_path / "s.json")
    assert legit.trusted(_narr("news", tier=2), store)
    assert legit.trusted(_narr("truth", tier=1), store)
    assert legit.trusted(_narr("x", tier=1), store)


def test_kol_and_viral_are_not_trusted_without_news(tmp_path):
    store = Store(tmp_path / "s.json")
    assert not legit.trusted(_narr("x", tier=2), store)
    assert not legit.trusted(_narr("x", tier=3), store)
    assert not legit.trusted(_narr("tiktok", tier=2), store)


def test_kol_narrative_becomes_trusted_when_news_confirms(tmp_path):
    store = Store(tmp_path / "s.json")
    kol = _narr("x", tier=2, kws=("gta6",))
    assert not legit.trusted(kol, store)
    store.add_narrative(_narr("news", tier=2, kws=("gta6",)))
    assert legit.trusted(kol, store)


def test_news_on_other_keyword_does_not_confirm(tmp_path):
    store = Store(tmp_path / "s.json")
    store.add_narrative(_narr("news", tier=2, kws=("bitcoin",)))
    assert not legit.trusted(_narr("x", tier=2, kws=("gta6",)), store)


def test_missing_top10_holder_pct_is_unknown_not_zero():
    data = {"topHolders": [{"address": "a", "pct": 5.0}, {"address": "b"}], "risks": []}
    out = rugcheck._from_report(data)
    assert out["top10_pct"] is None


def test_complete_top10_is_summed():
    data = {"topHolders": [{"address": "a", "pct": 5.0}, {"address": "b", "pct": 2.5}], "risks": []}
    out = rugcheck._from_report(data)
    assert out["top10_pct"] == 7.5
