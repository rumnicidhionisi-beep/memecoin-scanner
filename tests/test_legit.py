from pathlib import Path

import pytest

from scanner import legit
from scanner.sources import pumpportal
from scanner.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(Path(tmp_path) / "state.json")


CFG = {"pumpfun": {"early_min_mentions": 2, "viral_hours": 6}}


def narr(source, kw="doge", pid=None, tier=1, author="x"):
    return {"keywords": [kw], "source": source, "author": author, "text": "t",
            "url": "", "weight": 1.0, "tier": tier, "pid": pid or f"{source}:{author}:{kw}", "mints": []}


def test_tiktok_and_random_tweets_are_not_legit():
    assert not legit.legit_source(narr("tiktok", tier=2))
    assert not legit.legit_source(narr("x", tier=2))
    assert legit.legit_source(narr("news"))
    assert legit.legit_source(narr("x", tier=1))


def test_one_mention_is_not_viral_enough(store):
    store.add_narrative(narr("news", pid="n1"))
    ok, why = legit.gate(narr("news", pid="n1"), store, CFG)
    assert not ok and "1 αναφορά" in why


def test_two_different_mentions_pass(store):
    store.add_narrative(narr("news", pid="n1", author="Reuters"))
    store.add_narrative(narr("x", pid="x1", author="elonmusk"))
    ok, _ = legit.gate(narr("news", pid="n1", author="Reuters"), store, CFG)
    assert ok


def test_mentions_for_other_keywords_do_not_count(store):
    store.add_narrative(narr("news", kw="pepe", pid="n1"))
    store.add_narrative(narr("x", kw="pepe", pid="x1"))
    ok, _ = legit.gate(narr("news", kw="doge", pid="n2"), store, CFG)
    assert not ok


def test_migrated_mint_is_recorded_and_pair_dex_is_detected(store):
    legit.mark_migrated("MINT", store, 1.0)
    assert legit.migrated("MINT", store)
    assert legit.is_migrated_pair({"dexId": "pumpswap"})
    assert not legit.is_migrated_pair({"dexId": "pumpfun"})


def test_route_sends_migrate_to_its_own_handler():
    created, migrated = [], []
    pumpportal.route({"txType": "create", "mint": "A"}, created.append, migrated.append)
    pumpportal.route({"txType": "migrate", "mint": "B"}, created.append, migrated.append)
    pumpportal.route({"txType": "buy", "mint": "C"}, created.append, migrated.append)
    assert [m["mint"] for m in created] == ["A"]
    assert [m["mint"] for m in migrated] == ["B"]
