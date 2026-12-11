from datetime import datetime
from zoneinfo import ZoneInfo

from .telegram import esc

POT_ICON = {"Υψηλό": "🟢", "Μεσαίο": "🟡", "Χαμηλό": "🔴"}


def _money(v) -> str:
    v = float(v or 0)
    if v >= 1e6:
        return f"${v/1e6:.2f}M"
    if v >= 1e3:
        return f"${v/1e3:.0f}K"
    return f"${v:.0f}"


def _age(h) -> str:
    if h is None:
        return "?"
    return f"{h*60:.0f} λεπτά" if h < 1 else f"{h:.1f} ώρες"


def _links(mint: str, url: str = "") -> str:
    url = url or f"https://dexscreener.com/solana/{mint}"
    return (f'<a href="{esc(url)}">DexScreener</a> · '
            f'<a href="https://rugcheck.xyz/tokens/{esc(mint)}">RugCheck</a> · '
            f'<a href="https://app.bubblemaps.io/sol/token/{esc(mint)}">Bubblemaps</a> · '
            f'<a href="https://x.com/search?q={esc(mint)}&amp;f=live">X</a>')


def token_alert(m: dict, res: dict, cfg: dict, narrative: dict | None, ex: dict, lane: str = "") -> str:
    hot = res["score"] >= cfg.get("alerts", {}).get("hot_score", 80)
    head = "🔥 ΖΕΣΤΟ" if hot else "🟢 ΣΗΜΑ"
    tag = {"narrative": "πάνω σε είδηση/αφήγημα", "early": "γρήγορο νόμισμα", "survivors": "48h survivor",
           "x_mint": "contract σε tweet", "pumpfun": "από pump.fun", "wallet": "αγορά πορτοφολιού",
           "trending": "📈 μπήκε στα trending"}.get(lane, "")
    lines = [
        f"{head} <b>${esc(m['symbol'])}</b> — {esc(m['name'])}{'  · ' + tag if tag else ''}",
        f"Σκορ <b>{res['score']}/100</b> · MC {_money(m['mc'])} · Ηλικία {_age(m['age_h'])}",
        f"Liq {_money(m['liq'])} · Vol1h {_money(m['vol_1h'])} · 1h {m['chg_1h']:+.0f}% · "
        f"B/S {m['buys_1h']}/{m['sells_1h']}",
        f"✅ Migration: ναι ({esc(m.get('dex') or '?')})"
        + (f" · στα trending εδώ και {m['trending_since_min']}'" if m.get("trending_since_min") is not None else ""),
        "",
        f"🪙 <b>Τι νόμισμα είναι:</b> {esc(ex.get('kind', ''))}",
        f"📌 <b>Βασίζεται σε:</b> {esc(ex.get('based_on', ''))}",
        f"❓ <b>Γιατί βγήκε:</b> {esc(ex['why'])}",
        f"📰 <b>Τι έγινε:</b> {esc(ex['what'])}",
        f"{POT_ICON.get(ex['potential'], '🟡')} <b>Περιθώριο να γίνει viral: {esc(ex['potential'])}</b> — "
        f"{esc(ex['potential_why'])}",
        f"⏱️ <b>Πόσο νωρίς:</b> {esc(ex['early'])}",
        f"⚠️ <b>Κίνδυνος:</b> {esc(ex['risk'])}",
    ]
    if res.get("story"):
        lines.append(f"🔎 <b>Γιατί σου το στέλνω:</b> {esc(res['story'])}")
    if m.get("description"):
        lines.append(f"📝 <b>Περιγραφή (από το ίδιο):</b> <i>{esc(m['description'][:300])}</i>")
    st = m.get("st") or {}
    if st:
        def _q(d):
            return "?" if not d or d.get("pct") is None else f"{d['pct']:.1f}%"
        dev = "?" if st.get("dev_pct") is None else f"{st['dev_pct']:.1f}%"
        lines.append(f"🧩 <b>Solana Tracker:</b> Bundlers {_q(st.get('bundlers'))} · Snipers {_q(st.get('snipers'))} · "
                     f"Insiders {_q(st.get('insiders'))} · Dev {dev}")
    j = m.get("jup") or {}
    if j.get("organic") is not None or j.get("holders"):
        hc = j.get("holder_change_1h")
        lines.append(f"🤖 <b>Organic (Jupiter):</b> {float(j.get('organic') or 0):.0f}/100"
                     f"{' (' + esc(j['organic_label']) + ')' if j.get('organic_label') else ''}"
                     f" · κάτοχοι {int(j.get('holders') or 0):,}"
                     f"{f' ({hc:+,.0f} σε 1h)' if isinstance(hc, (int, float)) else ''}")
    if m.get("wallets"):
        lines.append(f"👛 <b>Αγόρασαν:</b> {esc(', '.join(m['wallets'][:5]))}")
    site = m.get("website") or ""
    if site.startswith("http"):
        lines.append(f'🌐 <a href="{esc(site)}">Site</a>')
    so = res.get("social") or {}
    if so.get("tweets"):
        lines.append(f"🗣️ <b>Στο X:</b> {so['tweets']} tweets · {so['authors']} λογαριασμοί · "
                     f"{so['quality_authors']} με 5K+ followers"
                     f"{' · π.χ. ' + esc(', '.join(so['top'][:2])) if so.get('top') else ''}")
    h = res.get("holders") or {}
    if h.get("top10_pct") is not None or h.get("dev_pct") is not None or h.get("lp_locked_pct") is not None:
        def _p(v):
            return "?" if v is None else f"{v:.1f}%"
        lines.append(f"👥 <b>Holders:</b> Top10 {_p(h.get('top10_pct'))} · Dev {_p(h.get('dev_pct'))} · "
                     f"Insiders {_p(h.get('insiders_pct'))}"
                     f"{' (' + str(h.get('insiders_count')) + ')' if h.get('insiders_count') else ''}"
                     f" · LP κλειδωμένο {_p(h.get('lp_locked_pct'))}")
        for th in (h.get("top_holders") or [])[:5]:
            a = th.get("addr", "")
            short = f"{a[:4]}…{a[-4:]}" if len(a) > 10 else a or "?"
            lines.append(f"  • <code>{esc(short)}</code>: <b>{th.get('pct', 0):.1f}%</b>"
                         f"{' · insider' if th.get('insider') else ''}")
    allc = res.get("rug_checks") or []
    if allc:
        lines.append("🧪 " + " · ".join(esc(c) for c in allc[:20]))
    rw = res.get("rug_warn") or []
    if rw:
        lines.append("")
        lines.append("🛡️ <b>Έλεγχος RugCheck:</b>")
        lines += [f"• {esc(w)}" for w in rw[:12]]
    if narrative and narrative.get("url"):
        lines.append(f'🔗 <a href="{esc(narrative["url"])}">Η ανάρτηση</a>')
    extra = [f for f in res["flags"] if f != ex["risk"]][:3]
    if extra:
        lines.append("")
        lines += [f"• {esc(f)}" for f in extra]
    lines += [
        "",
        f"<code>{esc(m['mint'])}</code>",
        _links(m["mint"], m.get("url", "")),
        "Bundles/snipers δεν φαίνονται δωρεάν → γρήγορη ματιά στο Padre (Bundles ≤5%, Snipers ≤10%) πριν μπεις.",
        "Η απόφαση είναι δική σου: πάτα στρατηγική ή «Δεν μπαίνω» για να μετράει στις αναφορές.",
    ]
    return "\n".join(lines)


def narrative_alert(n: dict) -> str:
    src = {"x": "𝕏", "tiktok": "🎵 TikTok", "news": "📰", "truth": "🇺🇸 Truth Social"}.get(n["source"], n["source"])
    kind = {"reply": " απάντησε", "retweet": " έκανε retweet", "quote": " έκανε quote"}.get(n.get("kind"), "")
    who = esc(n.get("author", "")) if n["source"] == "news" else f"@{esc(n.get('author',''))}"  # ειδήσεις: όχι «@»
    lines = [f"📣 <b>Νέο αφήγημα</b> — {src} {who}{kind}",
             f"Πιθανό όνομα νομίσματος: <b>{esc(', '.join(n['keywords']))}</b>"]
    if n.get("why"):
        lines.append(f"💬 {esc(n['why'])}")
    lines.append(f"<i>«{esc(n['text'][:220])}»</i>")
    if n.get("context"):
        lines.append(f"↪️ σε @{esc(n.get('context_author',''))}: <i>«{esc(n['context'][:180])}»</i>")
    if n.get("url"):
        lines.append(f'<a href="{esc(n["url"])}">Άνοιγμα</a>')
    lines.append("Δεν υπάρχει ακόμα token με κίνηση. Ψάχνω σε κάθε κύκλο, θα σου στείλω μόλις εμφανιστεί.")
    return "\n".join(lines)


def new_token_alert(msg: dict, n: dict) -> str:
    mint = msg.get("mint", "")
    return "\n".join([
        f"⚡ <b>Μόλις φτιάχτηκε στο pump.fun</b>: <b>${esc(msg.get('symbol',''))}</b> — {esc(msg.get('name',''))}",
        f"Αφήγημα: @{esc(n.get('author',''))} → {esc(', '.join(n['keywords']))}",
        f"<code>{esc(mint)}</code>",
        f'<a href="https://pump.fun/coin/{esc(mint)}">pump.fun</a> · '
        f'<a href="https://dexscreener.com/solana/{esc(mint)}">DexScreener</a>',
        "⚠️ Πρώτα λεπτά: συνήθως βγαίνουν πολλά αντίγραφα. Το παρακολουθώ και θα σου στείλω "
        "πλήρη ανάλυση αν πιάσει κίνηση.",
    ])


def pre_migration_alert(mint: str, symbol: str, mc_usd: float) -> str:
    return "\n".join([
        f"🎯 <b>Πριν το migration</b>: <b>${esc(symbol or mint[:6])}</b> — MC ≈ {_money(mc_usd)}",
        "Έχει αφήγημα και ανεβαίνει στη bonding curve. Το migration γίνεται κοντά στα $69K.",
        f"<code>{esc(mint)}</code>",
        f'<a href="https://pump.fun/coin/{esc(mint)}">pump.fun</a> · '
        f'<a href="https://dexscreener.com/solana/{esc(mint)}">DexScreener</a>',
        "Μόνο ειδοποίηση: καμία εντολή αγοράς ή πώλησης.",
    ])


def digest(events: list[dict], minutes: int, tz: str = "Europe/Athens") -> str:
    coins = [e for e in events if e["type"] == "coin"]
    narrs = [e for e in events if e["type"] == "narrative"]
    news = [e for e in events if e["type"] == "news"]
    lines = [f"🗞️ <b>Σύνοψη τελευταίων {minutes}'</b> · {datetime.now(ZoneInfo(tz)).strftime('%H:%M')}"]
    if coins:
        lines.append("\n<b>Νομίσματα</b>")
        for e in sorted(coins, key=lambda e: e["score"], reverse=True)[:8]:
            lines.append(f"• <b>${esc(e['symbol'])}</b> {e['score']}/100 · MC {_money(e['mc'])} · "
                         f"{esc(e['why'][:90])}\n  <code>{esc(e['mint'])}</code>")
    if narrs:
        lines.append("\n<b>Αφηγήματα (X / TikTok)</b>")
        for e in sorted(narrs, key=lambda e: e["weight"], reverse=True)[:8]:
            lines.append(f"• @{esc(e['author'])}: {esc(', '.join(e['keywords'][:3]))}"
                         f"{' — ' + esc(e['why']) if e.get('why') else ''}")
    if news:
        lines.append("\n<b>Ειδήσεις</b>")
        for e in news[:6]:
            lines.append(f'• <a href="{esc(e["url"])}">{esc(e["text"][:110])}</a>')
    if len(lines) == 1:
        lines.append("Τίποτα σημαντικό σε αυτό το διάστημα.")
    return "\n".join(lines)


def watch_alert(title: str, text: str, url: str = "") -> str:
    lines = [f"<b>{esc(title)}</b>", esc(text)]
    if url:
        lines.append(f'<a href="{esc(url)}">Άνοιγμα</a>')
    lines.append("Ο scanner ψάχνει τώρα για νόμισμα με αυτό το όνομα και θα σου στείλει μόλις εμφανιστεί.")
    return "\n".join(lines)


def board_alert(n: dict, rows: list[dict]) -> str:
    """Νομίσματα γύρω από ένα αφήγημα που ΔΕΝ στέλνονται ως σήμα: μόνο για παρακολούθηση (χωρίς κουμπιά)."""
    lines = [f"📋 <b>Νομίσματα γύρω από αφήγημα</b>: <b>{esc(', '.join(n.get('keywords', [])))}</b> "
             f"· {esc(n.get('source', ''))}:{esc(n.get('author', ''))}"]
    for m in rows:
        f = m.get("feat") or {}

        def _p(v):
            return "?" if v is None else f"{v:.1f}%"
        lines.append(f"• <b>${esc(m['symbol'])}</b> MC {_money(m['mc'])} · Ηλικία {_age(m['age_h'])} · "
                     f"Liq {_money(m['liq'])} · B/S {m['buys_1h']}/{m['sells_1h']}\n"
                     f"   Top10 {_p(f.get('top10_pct'))} · Dev {_p(f.get('dev_pct'))} · "
                     f"LP {_p(f.get('lp_locked_pct'))} · 🔴{f.get('danger', 0)}")
    lines.append("Παρακολουθούνται χωρίς κουμπιά. Η εξέλιξη θα βγει στη σύνοψη της ημέρας.")
    return "\n".join(lines)
