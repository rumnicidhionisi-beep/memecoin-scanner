"""Δεκ 2026: το trending agent έσπαγε (KeyError) όταν ένα νόμισμα ήταν πάνω από 2 μέρες στη λίστα."""
import time

from scanner import agents
from scanner.store import Store


class FakeTG:
    def send(self, *a, **k):
        return True


def test_trending_token_older_than_two_days_does_not_crash(tmp_path, monkeypatch):
    store = Store(tmp_path / "s.json")
    old = "OLDTOKEN111111111111111111111111111111111pump"
    store.data["trend_seen"] = {old: time.time() - 3 * 86400}
    monkeypatch.setattr(agents.dex, "trending_solana_tokens", lambda gecko=True: [old])
    calls = []
    monkeypatch.setattr(agents.dex, "pairs_for_tokens", lambda addrs: calls.append(list(addrs)) or [])
    agents.trending_agent({"trending": {"enabled": True}}, store, FakeTG(), {})  # δεν πρέπει να σκάσει
    assert all(old not in c for c in calls)  # πολύ παλιό νόμισμα δεν ξαναελέγχεται


def test_fresh_trending_token_is_still_considered(tmp_path, monkeypatch):
    store = Store(tmp_path / "s.json")
    fresh = "FRESHTOKEN11111111111111111111111111111111pump"
    seen_calls = []
    monkeypatch.setattr(agents.dex, "trending_solana_tokens", lambda gecko=True: [fresh])
    monkeypatch.setattr(agents.dex, "pairs_for_tokens", lambda addrs: seen_calls.append(list(addrs)) or [])
    agents.trending_agent({"trending": {"enabled": True}}, store, FakeTG(), {})
    assert seen_calls and fresh in seen_calls[0]
