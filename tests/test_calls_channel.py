from scanner import tracker
from scanner.sources import calls_channel
from scanner.store import Store

MINT = "CSgbRaZ3Gw4TDJvPfCWU3u2kPEQT4JF2v6iB59WwAaMJ"
MINT2 = "FtZ5Nr6MRDHmxcGafcA4nQuFiavymxwfsVffCjVipump"

PAGE = f'''
<div class="tgme_widget_message_text js-message_text" dir="auto">$BATON (<code>{MINT}</code>) soared</div>
<div class="tgme_widget_message_text js-message_text" dir="auto">call again <code>{MINT}</code> and <a href="https://dexscreener.com/solana/{MINT2}">{MINT2}</a></div>
<div class="tgme_widget_message_text js-message_text" dir="auto">hello world, no tokens here</div>
'''


def test_extract_mints_dedupes_and_ignores_plain_text():
    assert calls_channel.extract_mints(PAGE) == [MINT, MINT2]


def test_check_records_each_mint_once(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(calls_channel, "get_text", lambda url, timeout=20: calls.append(url) or PAGE)
    store = Store(tmp_path / "s.json")
    cfg = {"calls_channel": {"enabled": True, "channels": ["csolbix"]}}

    calls_channel.check(cfg, store)
    assert calls == ["https://t.me/s/csolbix"]
    assert set(store.data["calls"]) == {MINT, MINT2}
    assert store.data["calls"][MINT]["ch"] == "csolbix"

    # within the 10-minute gate: no fetch at all
    calls_channel.check(cfg, store)
    assert len(calls) == 1

    # gate passed again, same page: nothing new recorded
    store.set_cursor("calls_channel_last", 0)
    calls_channel.check(cfg, store)
    assert len(calls) == 2
    assert len(store.data["calls"]) == 2


def test_disabled_does_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(calls_channel, "get_text", lambda url, timeout=20: (_ for _ in ()).throw(AssertionError))
    store = Store(tmp_path / "s.json")
    calls_channel.check({"calls_channel": {"enabled": False, "channels": ["csolbix"]}}, store)
    assert store.data.get("calls", {}) == {}


def test_overlap_block_groups_closed_signals_by_channel(tmp_path):
    store = Store(tmp_path / "s.json")
    store.data["calls"] = {MINT: {"ch": "csolbix", "ts": 0}}
    rows = [
        {"mint": MINT, "status": "win", "closed_pct": 20.0},
        {"mint": MINT, "status": "loss", "closed_pct": -30.0},
        {"mint": MINT2, "status": "loss", "closed_pct": -30.0},  # not in the calls channel
        {"mint": MINT, "status": "open", "closed_pct": 0.0},      # still open: not counted
    ]
    text = tracker._overlap_block(store, rows, pos=10)
    assert "@csolbix" in text
    assert "1/2" in text
    assert "-1.0$" in text
    assert tracker._overlap_block(store, [rows[2]], pos=10) == ""
