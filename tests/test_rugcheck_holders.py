from scanner.sources import rugcheck
from scanner import alerts

CREATOR = "CreatorWallet111111111111111111111111111111"


def _report(**extra):
    base = {"score_normalised": 10, "risks": [], "topHolders": [
        {"address": CREATOR, "pct": 7.5, "insider": False},
        {"address": "Other2222222222222222222222222222222222222", "pct": 4.0, "insider": False}]}
    base.update(extra)
    return base


def test_dev_pct_falls_back_to_creator_holding():
    r = rugcheck._from_report(_report(creator=CREATOR))  # no creatorBalance in this report
    assert r["dev_pct"] == 7.5


def test_dev_pct_from_creator_balance_when_present():
    r = rugcheck._from_report(_report(creator=CREATOR, creatorBalance=5_000_000,
                                      token={"supply": 1_000_000_000, "decimals": 6}))
    assert abs(r["dev_pct"] - 0.5) < 1e-9


def test_lp_locked_pct_read_from_markets_or_top_level():
    top = rugcheck._from_report(_report(lpLockedPct=99.5))
    assert top["lp_locked_pct"] == 99.5
    mk = rugcheck._from_report(_report(markets=[{"lp": {"lpLockedPct": 88.0}}]))
    assert mk["lp_locked_pct"] == 88.0
    assert rugcheck._from_summary({"risks": []})["lp_locked_pct"] is None


def test_alert_shows_dev_and_lp_line():
    res = {"score": 80, "flags": [], "rug_checks": [], "rug_warn": [], "social": {},
           "holders": {"top10_pct": 20.0, "dev_pct": 7.5, "insiders_pct": 0.0, "insiders_count": 0,
                       "top_holders": [], "lp_locked_pct": 95.0}}
    m = {"symbol": "X", "name": "x", "mc": 50000, "age_h": 0.5, "liq": 9000, "vol_1h": 20000,
         "chg_1h": 5.0, "buys_1h": 10, "sells_1h": 4, "mint": "M" * 44, "url": ""}
    ex = {"why": "w", "what": "w", "potential": "Υψηλό", "potential_why": "p", "early": "e", "risk": "r"}
    text = alerts.token_alert(m, res, {"alerts": {}}, None, ex, "narrative")
    assert "Dev 7.5%" in text and "LP κλειδωμένο 95.0%" in text
