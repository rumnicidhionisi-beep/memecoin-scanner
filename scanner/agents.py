"""The two agents.

Agent 1 — Narrative agent: X (posts, replies, retweets, quotes) + TikTok + news -> narratives ->
          finds the coin on DexScreener as soon as it appears (re-checks fresh narratives every cycle).
Agent 2 — On-chain agent: DexScreener new/boosted coins + pump.fun coins born on a narrative ->
          'early' lane (≥$50K within the first hour) and 'survivors' lane (48h) -> cross-check
          with live narratives -> finds on X WHY the coin exists.
Both share the same safety check, score, Claude explanation and Telegram alert.
"""
import logging
import time

from . import alerts, explain, legit, narratives as nar, scoring, tracker, wallets
from .sources import dexscreener as dex, jupiter, meta, solanatracker, news, rugcheck, tiktok, x_twitter, x_watch

log = logging.getLogger("scanner")


# ---------------------------------------------------------------- shared
def social_stats(mentions: list[dict], cfg: dict) -> dict:
    """How much REAL attention a coin has on X. Mention counts are easy to fake, so we
    weight unique authors and accounts with real followings."""
    min_f = cfg.get("social", {}).get("quality_min_followers", 5000)
    authors = {t["author"].lower() for t in mentions if t.get("author")}
    quality = {t["author"].lower() for t in mentions if (t.get("followers") or 0) >= min_f}
    big = sorted(mentions, key=lambda t: t.get("followers") or 0, reverse=True)[:3]
    return {"tweets": len(mentions), "authors": len(authors), "quality_authors": len(quality),
            "likes": sum(t.get("likes") or 0 for t in mentions),
            "top": [f"@{t['author']} ({(t.get('followers') or 0):,})" for t in big if t.get("author")]}



def best_narrative_for(m: dict, active: list[dict]) -> tuple[dict | None, float]:
    best, best_match, best_val = None, 0.0, 0.0
    for n in active:
        if m["mint"] in (n.get("mints") or []):
            return n, 1.0
        for k in n["keywords"]:
            s = nar.keyword_matches_token(k, m["symbol"], m["name"])
            if s * n["weight"] > best_val:
                best, best_match, best_val = n, s, s * n["weight"]
    return best, best_match


def focus_skip(m: dict, store, cfg: dict) -> str | None:
    """Τα νομίσματα που μας ενδιαφέρουν: MC ≥ focus.min_market_cap ΚΑΙ μετά το migration."""
    fc = cfg.get("focus") or {}
    lo = float(fc.get("min_market_cap", 50000))
    if float(m.get("mc") or 0) < lo:
        return f"MC κάτω από ${lo / 1000:.0f}K"
    if fc.get("require_migrated", True) and not legit.post_migration(m, store):
        return "δεν έχει κάνει migration ακόμα"
    mig_ts = store.data.get("migrated", {}).get(m.get("mint", ""))
    wait = float(fc.get("min_minutes_after_migration", 5)) * 60
    if mig_ts and time.time() - mig_ts < wait:
        return "μόλις έκανε migration (BOOST αγορές πρώτων λεπτών)"
    return None


def st_risk_reject(r: dict, cfg: dict) -> str | None:
    """Όρια από την έρευνα (Δεκ 2026): bundlers/snipers/insiders ≤ 20–25%, dev ≤ 5%. Πάνω από αυτά = δεν στέλνεται."""
    sc = cfg.get("safety", {})
    if r.get("rugged"):
        return "rugged"
    for name, lim in (("bundlers", sc.get("reject_bundlers_pct", 25)), ("snipers", sc.get("reject_snipers_pct", 25)),
                      ("insiders", sc.get("reject_insiders_pct", 40))):
        pct = (r.get(name) or {}).get("pct")
        if pct is not None and pct > float(lim):
            return f"{name} {pct:.0f}% > {lim}%"
    if r.get("dev_pct") is not None and r["dev_pct"] > float(sc.get("reject_dev_pct", 10)):
        return f"dev {r['dev_pct']:.0f}%"
    return None


STORY_RETRY_S = 20 * 60  # νόμισμα χωρίς ιστορία: ξαναελέγχεται σε 20' (μπορεί να το πιάσουν KOLs αργότερα)


def evaluate(m: dict, cfg: dict, store, tg, narrative=None, match=0.0, stats=None,
             lane: str = "", copies: int = 0) -> dict | None:
    """Φίλτρα (≥$50K, migration) + ασφάλεια + σκορ + ιστορία (είδηση/KOLs/πορτοφόλια) + εξήγηση + μήνυμα."""
    s = cfg["secrets"]
    if tracker.is_alert_tracked(store, m["mint"]):  # ένα σήμα ανά νόμισμα: δεν ξαναστέλνουμε το ίδιο (ούτε rug)
        return None
    skip = focus_skip(m, store, cfg)
    if skip:  # δεν σημειώνεται: όταν περάσει τα $50K / κάνει migration θα ξαναελεγχθεί
        log.debug("  ~ %s: %s", m.get("symbol", ""), skip)
        return None
    if not store.should_alert(m["mint"], 100):  # alerted recently: don't spend API calls again
        return None
    waiting = store.data.setdefault("no_story", {})
    if time.time() - waiting.get(m["mint"], 0) < STORY_RETRY_S:
        return None
    rug = rugcheck.summary(m["mint"])
    m["boosted"] = dex.is_boosted(m["mint"])
    x_age = None
    if cfg.get("safety", {}).get("check_x_account_age") and s["twitterapi_key"]:
        handle = scoring.x_handle(m.get("twitter", ""))
        if handle:
            x_age = x_twitter.account_age_days(s["twitterapi_key"], handle)
    res = scoring.score(m, rug, cfg, narrative, match, x_age, copies)
    if stats is not None:
        stats["evaluated"] = stats.get("evaluated", 0) + 1
    if res["rejected"]:
        log.info("  ✗ %s rejected: %s", m["symbol"], res["rejected"])
        store.mark_alerted(m["mint"], 0)  # don't re-check a rejected coin for a while
        return None
    mentions = []
    # πόσο το συζητάνε στο X: χρειάζεται για να ξέρουμε αν υπάρχει ιστορία (KOLs) — cache 15'
    # μόνο για νομίσματα κοντά στη γραμμή αποστολής (εξοικονόμηση credits twitterapi)
    if s["twitterapi_key"] and cfg.get("social", {}).get("enabled", True) \
            and res["score"] >= cfg.get("alerts", {}).get("min_score", 55) - 12:
        cache = store.data.setdefault("social_cache", {})
        hit = cache.get(m["mint"])
        if hit and time.time() - hit["ts"] < 15 * 60:
            mentions = hit["mentions"]
        else:
            mentions = x_twitter.mentions(s["twitterapi_key"], m["symbol"], m["mint"], limit=20)
            cache[m["mint"]] = {"ts": time.time(), "mentions": mentions}
            for k in [k for k, v in cache.items() if time.time() - v["ts"] > 3600]:
                cache.pop(k, None)
        res = scoring.score(m, rug, cfg, narrative, match, x_age, copies, social_stats(mentions, cfg))
    log.info("  • %s score %s %s", m["symbol"], res["score"], res["parts"])
    ac = cfg.get("alerts", {})
    if res["score"] < ac.get("min_score", 55) or not store.should_alert(m["mint"], res["score"]):
        return res
    fc = cfg.get("focus") or {}
    if fc.get("jupiter", True):  # organic score / holders / ύποπτο (δωρεάν, Jupiter)
        m["jup"] = jupiter.info(m["mint"])
        j = m["jup"]
        if j.get("sus"):
            log.info("  ✗ %s: το Jupiter το σημαδεύει ύποπτο", m["symbol"])
            store.mark_alerted(m["mint"], 0)
            return None
        min_org = float(fc.get("min_organic_score", 20))
        if j.get("organic") is not None and float(j["organic"]) < min_org:
            waiting[m["mint"]] = time.time()  # κυρίως bots: ξαναδοκιμάζουμε σε 20'
            log.info("  ~ %s: organic score %.0f < %.0f (bots)", m["symbol"], float(j["organic"]), min_org)
            return res
    ok, story_src = legit.story(narrative, res.get("social"), m.get("wallets"), store, cfg)
    if not ok and (cfg.get("focus") or {}).get("require_story", True):
        waiting[m["mint"]] = time.time()
        for k in [k for k, t in waiting.items() if time.time() - t > 86400]:
            waiting.pop(k, None)
        store.add_event({"type": "coin", "symbol": m["symbol"], "mint": m["mint"], "mc": m["mc"],
                         "score": res["score"], "why": f"{story_src} — δεν στάλθηκε"})
        log.info("  ~ %s: %s (lane %s)", m["symbol"], story_src, lane)
        return res
    res["story"] = story_src
    st_risk = solanatracker.risk(s.get("solanatracker_key", ""), m["mint"])  # bundles/snipers/insiders (λίγες κλήσεις)
    if st_risk:
        m["st"] = st_risk
        bad = st_risk_reject(st_risk, cfg)
        if bad:
            log.info("  ✗ %s: %s (Solana Tracker)", m["symbol"], bad)
            store.mark_alerted(m["mint"], 0)
            return None
    if not m.get("description"):
        m.update(meta.describe(m["mint"]))
    ex = explain.explain(m, res, narrative, mentions, copies,
                         s["anthropic_key"] if ac.get("explain", True) else "", s["anthropic_model"])
    sent = tg.send(alerts.token_alert(m, res, cfg, narrative, ex, lane),
                   buttons=tracker.decision_buttons(cfg, m["mint"]))
    store.mark_alerted(m["mint"], res["score"])  # σημειώνεται ακόμα κι αν απέτυχε: να μην ξαναμπεί στον επόμενο κύκλο
    if sent:
        if narrative:
            src = f"{narrative.get('source', '')}:{narrative.get('author', '')}"
        elif m.get("wallets"):
            src = "πορτοφόλια:" + ",".join(m["wallets"][:2])
        else:
            src = "KOLs στο X"
        if lane == "trending":
            src = "trending · " + src
        m["rug_warn"] = res.get("rug_warn") or []
        m["why"] = ex.get("why", "")
        m["story"] = story_src
        tracker.track(cfg, store, m, lane, res["score"], src, narrative)
        store.add_event({"type": "coin", "symbol": m["symbol"], "mint": m["mint"], "mc": m["mc"],
                         "score": res["score"], "why": ex["why"]})
        if stats is not None:
            stats["alerts"] = stats.get("alerts", 0) + 1
    return res


# ---------------------------------------------------------------- agent 1
def collect_posts(cfg: dict, store, sources=("x", "tiktok", "news")) -> list[dict]:
    s = cfg["secrets"]
    now = time.time()
    posts = []
    if "x" in sources and cfg.get("x", {}).get("enabled"):
        since = store.cursor("x_since") or now - 15 * 60
        vg = cfg.get("x", {}).get("viral_general") or {}
        viral_due = now - (store.cursor("x_viral_last") or 0) >= vg.get("every_minutes", 30) * 60
        vs = cfg.get("x", {}).get("viral_search") or {}
        meme_due = now - (store.cursor("x_meme_last") or 0) >= vs.get("every_minutes", 10) * 60
        posts += x_twitter.fetch(cfg, s["twitterapi_key"], since - 60, general_viral=viral_due,
                                 memecoin_search=meme_due)
        store.set_cursor("x_since", now)
        if meme_due and s["twitterapi_key"]:
            store.set_cursor("x_meme_last", now)
        if viral_due and s["twitterapi_key"]:
            store.set_cursor("x_viral_last", now)
    tc = cfg.get("tiktok", {})
    if "tiktok" in sources and tc.get("enabled"):
        last = store.cursor("tiktok_last") or 0
        if now - last >= tc.get("every_minutes", 180) * 60:
            posts += tiktok.fetch(cfg, s["apify_token"])
            if s["apify_token"]:
                store.set_cursor("tiktok_last", now)
    if "news" in sources and cfg.get("news", {}).get("enabled"):
        for p in news.fetch(cfg):
            if not store.seen(p["id"]):
                store.add_event({"type": "news", "text": p["text"], "url": p["url"]})
            posts.append(p)
    fresh = [p for p in posts if not store.seen(p["id"])]
    for p in fresh:
        store.mark_seen(p["id"])
    return fresh


def find_tokens_for(n: dict, cfg: dict, limit: int = 3) -> tuple[list[tuple[dict, float]], int]:
    """Coins matching a narrative. Returns (top `limit` [(metrics, match)], number of copies found)."""
    found = {}
    if n.get("mints"):  # contract address written in the post itself
        for mint, p in dex.best_pair_per_token(dex.pairs_for_tokens(n["mints"])).items():
            found[mint] = (dex.metrics(p), 1.0)
    for k in n["keywords"][:3]:
        q = k.lstrip("$#")
        if len(q) < 3:
            continue
        for mint, p in dex.best_pair_per_token(dex.search(q)).items():
            m = dex.metrics(p)
            score = nar.keyword_matches_token(k, m["symbol"], m["name"])
            if score > 0 and (mint not in found or score > found[mint][1]):
                found[mint] = (m, score)
    mc = cfg.get("matching", {})
    young = {a: v for a, v in found.items()
             if v[0]["age_h"] is None or v[0]["age_h"] <= mc.get("max_token_age_hours", 48)}
    ok = [v for v in young.values() if not scoring.narrative_filter(v[0], mc)]
    # leader first: exact match, then volume
    ok.sort(key=lambda t: (t[1], t[0]["vol_1h"]), reverse=True)
    return ok[:limit], len(young)


def board_for(cfg: dict, store, tg, n: dict, coins: list, stats: dict | None = None) -> None:
    """Τα υπόλοιπα νομίσματα γύρω από το ίδιο αφήγημα: ένα μήνυμα «πίνακας», χωρίς κουμπιά,
    και παρακολούθηση για να μετράμε τι έγινε (15′, 1h, 6h, 24h, 10×)."""
    new = [m for m, _ in coins if m.get("mint") and not tracker.is_tracked(store, m["mint"])]
    if not new:
        return
    src = f"πίνακας {n.get('source', '')}:{n.get('author', '')}"
    reject = float((cfg.get("safety") or {}).get("reject_top10_pct") or 0)
    now = time.time()
    # ένα αντίγραφο ανά ticker και συγγραφέα μέσα σε 24 ώρες (τα ίδια ονόματα από το ίδιο άτομο = ένα νόμισμα)
    seen = {(r.get("symbol"), r.get("src")) for r in tracker.book(store).values()
            if r.get("lane") == "board" and now - float(r.get("ts") or 0) < 86400}
    rows = []
    for m in new:
        if (m.get("symbol"), src) in seen:
            continue
        rug = rugcheck.summary(m["mint"]) or {}
        t10 = rug.get("top10_pct")
        # Δεκ 2026: ΟΛΑ τα νομίσματα του πίνακα μπαίνουν· τα rugs (Top10 πάνω από το όριο) φαίνονται με τα νούμερά τους
        if reject and t10 is not None and t10 > reject:
            log.info("  ~ πίνακας: %s με Top10 %.0f%% (πάνω από %.0f%%)", m.get("symbol", ""), t10, reject)
        m["feat"] = {"top10_pct": t10, "dev_pct": rug.get("dev_pct"),
                     "lp_locked_pct": rug.get("lp_locked_pct"), "danger": len(rug.get("danger") or [])}
        if tracker.track_board(cfg, store, m, src, n):
            rows.append(m)
            seen.add((m.get("symbol"), src))
    if rows and cfg.get("alerts", {}).get("board_live", False):
        tg.send(alerts.board_alert(n, rows))
        if stats is not None:
            stats["board"] = stats.get("board", 0) + len(rows)


def narrative_agent(cfg: dict, store, tg, stats: dict, sources=("x", "tiktok", "news"),
                    recheck_older: bool = True) -> None:
    log.info("== Agent 1: narratives (%s) ==", ",".join(sources))
    s = cfg["secrets"]
    posts = collect_posts(cfg, store, sources)
    stats["posts"] = stats.get("posts", 0) + len(posts)
    new_narr = nar.extract(posts, s["anthropic_key"], s["anthropic_model"])
    for n in new_narr:
        store.add_narrative(n)
        if n.get("judged") or n.get("tier") == 1 or n.get("mints"):
            store.add_event({"type": "narrative", "author": n.get("author", ""), "keywords": n["keywords"],
                             "why": n.get("why", ""), "weight": n["weight"]})
    stats["narratives"] = stats.get("narratives", 0) + len(new_narr)

    mc = cfg.get("matching", {})
    new_ids = {n["pid"] for n in new_narr}
    now = time.time()
    # μόνο αξιόπιστα αφηγήματα (είδηση / tier-1 / επιβεβαιωμένα από είδηση) ανοίγουν αναζήτηση
    active = [n for n in store.active_narratives(mc.get("narrative_ttl_hours", 24)) if legit.trusted(n, store)]
    # FRESH narratives (< watch_minutes) are re-searched every cycle: the coin often appears minutes later
    fresh = [n for n in active if n.get("pid") not in new_ids
             and now - n["ts"] < mc.get("watch_minutes", 90) * 60]
    fresh.sort(key=lambda n: n["weight"], reverse=True)
    older = []
    if recheck_older:
        older = sorted([n for n in active if n.get("pid") not in new_ids and n not in fresh],
                       key=lambda n: n["weight"], reverse=True)[:5]
    for n in [n for n in new_narr if legit.trusted(n, store)] + fresh[:15] + older:
        tokens, copies = find_tokens_for(n, cfg, limit=8)
        if tokens:
            log.info("Narrative @%s %s -> %s", n.get("author"), n["keywords"], [t[0]["symbol"] for t in tokens])
        if tokens:  # only the LEADER (exact name + most volume) -> alert; the other copies -> πίνακας
            m, match = tokens[0]
            evaluate(m, cfg, store, tg, n, match, stats, lane="narrative", copies=copies)
            board_for(cfg, store, tg, n, tokens[1:], stats)
        # "narrative only" alerts need Claude's judgement, otherwise every Musk tweet would alert
        if n.get("pid") in new_ids and not tokens and n.get("judged") \
                and cfg.get("alerts", {}).get("narrative_only_alerts") \
                and (n.get("tier") == 1 or n["weight"] >= 1.2):
            key = "narr:" + "|".join(sorted(k.lower() for k in n["keywords"]))
            if not store.seen(key):
                tg.send(alerts.narrative_alert(n))
                store.mark_seen(key)


# ---------------------------------------------------------------- agent 2
def onchain_agent(cfg: dict, store, tg, stats: dict) -> None:
    log.info("== Agent 2: on-chain ==")
    oc = cfg.get("onchain", {})
    discovered = dex.latest_solana_tokens() if oc.get("enabled") else []
    watched = store.watched(cfg.get("pumpfun", {}).get("watch_hours", 6))
    wallet_buys = wallets.recent_buys(store, cfg)
    mints = list(dict.fromkeys(discovered + list(watched) + list(wallet_buys)))
    if not mints:
        return
    mc = cfg.get("matching", {})
    active = [n for n in store.active_narratives(mc.get("narrative_ttl_hours", 24)) if legit.trusted(n, store)]
    by_pid = {n.get("pid"): n for n in active}
    for mint, p in dex.best_pair_per_token(dex.pairs_for_tokens(mints)).items():
        m = dex.metrics(p)
        if mint in wallet_buys:
            m["wallets"] = wallet_buys[mint]
        if mint in watched and by_pid.get(watched[mint]["pid"]):
            n, match, lane = by_pid[watched[mint]["pid"]], 1.0, "pumpfun"
        else:
            n, match = best_narrative_for(m, active)
            lane = "narrative" if n else ("wallet" if m.get("wallets") else scoring.onchain_lane(m, oc))
        if n and scoring.narrative_filter(m, mc):
            continue
        if not n and not lane:
            continue
        evaluate(m, cfg, store, tg, n, match, stats, lane=lane)
    stats["onchain_checked"] = len(mints)


# ---------------------------------------------------------------- trending
def trending_agent(cfg: dict, store, tg, stats: dict) -> None:
    """Νομίσματα στα trending (GeckoTerminal trending pools + DexScreener boosts).
    Κάθε νόμισμα ξαναελέγχεται για `recheck_hours` από τη στιγμή που μπήκε στη λίστα, γιατί συχνά
    μπαίνει πριν τα $50K ή πριν το migration. Στέλνεται μόνο αν έχει ιστορία (είδηση / KOLs / πορτοφόλια)."""
    tc = cfg.get("trending") or {}
    if not tc.get("enabled", True):
        return
    now = time.time()
    seen = store.data.setdefault("trend_seen", {})
    current = dex.trending_solana_tokens(tc.get("geckoterminal", True))
    for a in current:
        seen.setdefault(a, now)  # πότε το πρωτοείδαμε στα trending
    for k in [k for k, t in seen.items() if now - t > 2 * 86400]:
        seen.pop(k, None)
    window = float(tc.get("recheck_hours", 6)) * 3600
    # .get: ένα νόμισμα που έμεινε πάνω από 2 μέρες έχει ήδη σβηστεί από το `seen` παραπάνω
    addrs = [a for a in current if now - seen.get(a, 0) <= window and not tracker.is_alert_tracked(store, a)]
    if not addrs:
        return
    active = [n for n in store.active_narratives(cfg.get("matching", {}).get("narrative_ttl_hours", 24))
              if legit.trusted(n, store)]
    for mint, p in list(dex.best_pair_per_token(dex.pairs_for_tokens(addrs[: tc.get("max_per_cycle", 30)])).items()):
        m = dex.metrics(p)
        m["trending_since_min"] = round((now - seen.get(mint, now)) / 60)
        n, match = best_narrative_for(m, active)
        evaluate(m, cfg, store, tg, n, match, stats, lane="trending")
    stats["trending"] = stats.get("trending", 0) + len(addrs)


# ---------------------------------------------------------------- watch famous accounts
def social_watch(cfg: dict, store, tg, stats: dict) -> None:
    """Profile/bio/name changes + new follows of famous accounts (quiet early signals)."""
    key = cfg["secrets"]["twitterapi_key"]
    wc = cfg.get("x", {}).get("watch") or {}
    if not key or not wc.get("enabled", True):
        return
    import time as _t
    now = _t.time()
    snaps = store.data.setdefault("profiles", {})
    follows = store.data.setdefault("follows", {})

    if now - (store.cursor("watch_profiles_last") or 0) >= wc.get("profiles_every_minutes", 60) * 60:
        store.set_cursor("watch_profiles_last", now)
        for h in wc.get("profiles", []):
            new = x_watch.profile(key, h)
            if not new:
                continue
            changes = x_watch.profile_changes(snaps.get(h), new)
            snaps[h] = new
            if changes:
                text = f"Ο @{h} άλλαξε " + " · ".join(changes)
                tg.send(alerts.watch_alert("👤 Αλλαγή προφίλ", text, f"https://x.com/{h}"))
                kws = nar.heuristic_keywords(new["name"] + " " + new["description"]) or [new["name"]]
                store.add_narrative({"keywords": kws[:4], "source": "x", "author": h, "text": text,
                                     "url": f"https://x.com/{h}", "weight": 1.6, "tier": 1,
                                     "pid": f"profile:{h}:{int(now)}", "kind": "profile", "judged": True})
                store.add_event({"type": "narrative", "author": h, "keywords": kws[:3],
                                 "why": "αλλαγή προφίλ", "weight": 1.6})
                stats["profile_changes"] = stats.get("profile_changes", 0) + 1

    if now - (store.cursor("watch_follows_last") or 0) >= wc.get("follows_every_minutes", 60) * 60:
        store.set_cursor("watch_follows_last", now)
        for h in wc.get("follows", []):
            latest = x_watch.recent_followings(key, h, 20)
            if not latest:
                continue
            fresh = x_watch.new_follows(follows.get(h), latest)
            follows[h] = list(dict.fromkeys([u["handle"] for u in latest] + (follows.get(h) or [])))[:200]
            for u in fresh[:5]:
                store.add_narrative({"keywords": [u["handle"]] + nar.heuristic_keywords(u["name"])[:2],
                                     "source": "x", "author": h, "text": f"Ο @{h} ακολούθησε @{u['handle']}: {u['bio'][:150]}",
                                     "url": f"https://x.com/{u['handle']}", "weight": 1.2, "tier": 1,
                                     "pid": f"follow:{h}:{u['handle']}", "kind": "follow", "judged": True})
                store.add_event({"type": "narrative", "author": h, "keywords": [u["handle"]],
                                 "why": f"νέο follow ({u['followers']:,} followers)", "weight": 1.2})
                if x_watch.looks_crypto(u):
                    tg.send(alerts.watch_alert(
                        "➕ Νέο follow", f"Ο @{h} ακολούθησε @{u['handle']} ({u['followers']:,} followers)\n«{u['bio'][:200]}»",
                        f"https://x.com/{u['handle']}"))
                stats["new_follows"] = stats.get("new_follows", 0) + 1


# ---------------------------------------------------------------- digest
def maybe_digest(cfg: dict, store, tg) -> None:
    ac = cfg.get("alerts", {})
    every = ac.get("digest_every_minutes", 30)
    if not every or not store.digest_due(every):
        return
    events = store.pop_events()
    if not events and not ac.get("digest_send_empty", False):
        return
    tg.send(alerts.digest(events, int(every), ac.get("timezone", "Europe/Athens")))


# --- health: tell the user when a paid service stops working, + a daily "I'm alive" ----------
SERVICES = {
    "api.twitterapi.io": ("twitterapi.io (X / Twitter)", "https://twitterapi.io/dashboard",
                          "δεν βλέπω tweets, replies ούτε KOLs — τα σήματα σχεδόν σταματούν"),
    "api.anthropic.com": ("Anthropic (Claude)", "https://console.anthropic.com/settings/billing",
                          "τα μηνύματα έρχονται χωρίς τη δική μου εξήγηση"),
    "api.apify.com": ("Apify (TikTok)", "https://console.apify.com/billing",
                      "δεν βλέπω TikTok"),
}
REPEAT_S = 6 * 3600


def health_check(cfg: dict, store, tg) -> None:
    from .http import BILLING, HEALTH, OK_SEEN
    from datetime import datetime
    from zoneinfo import ZoneInfo

    h = store.data.setdefault("health_warned", {})   # host -> ts of last DELIVERED warning
    now = time.time()
    for host, (name, link, impact) in SERVICES.items():
        st = HEALTH.get(host)
        if st and st["code"] in BILLING:
            if now - h.get(host, 0) > REPEAT_S:
                why = "τελείωσαν τα credits" if st["code"] == 402 else "το κλειδί (API key) δεν δουλεύει"
                ok = tg.send(f"⚠️ <b>Πρόβλημα: {name}</b>\n"
                        f"HTTP {st['code']} — {why}.\n"
                        f"Τι σημαίνει: {impact}.\n"
                        f"Λύση: βάλε υπόλοιπο εδώ → {link}\n"
                        f"Ο scanner συνεχίζει με τις υπόλοιπες πηγές και θα σου πει όταν φτιάξει.")
                if ok:
                    h[host] = now
        elif host in h and host in OK_SEEN and not st:
            tg.send(f"✅ <b>{name}</b> δουλεύει ξανά κανονικά.")
            h.pop(host, None)

    # daily heartbeat
    ac = cfg.get("alerts", {})
    hour = ac.get("heartbeat_hour", 9)
    if hour is None:
        return
    tz = ZoneInfo(ac.get("timezone", "Europe/Athens"))
    local = datetime.now(tz)
    day = local.strftime("%Y-%m-%d")
    if local.hour < hour or store.cursor("heartbeat_sent") == day:
        return
    sigs = [v for v in store.data.get("alerted", {}).values()
            if v.get("score", 0) > 0 and now - v.get("ts", 0) < 86400]
    lines = []
    for host, (name, _, _) in SERVICES.items():
        st = HEALTH.get(host)
        mark = "❌" if st and st["code"] in BILLING else ("✅" if host in OK_SEEN else "➖")
        lines.append(f"{mark} {name}")
    if tg.send(f"☀️ <b>Καλημέρα — ο scanner τρέχει</b>\n"
               f"Σήματα τελευταίες 24 ώρες: <b>{len(sigs)}</b>\n\n" + "\n".join(lines)):
        store.set_cursor("heartbeat_sent", day)
