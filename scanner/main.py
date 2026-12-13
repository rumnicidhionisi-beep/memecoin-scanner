"""Entry point.

  python -m scanner.main --once              # one full scan (GitHub Actions / cron)
  python -m scanner.main --once --listen 120 # + 2 min listening to new pump.fun coins
  python -m scanner.main --live              # always-on server: X every 60s, full scan every 5 min,
                                             #   every new pump.fun coin in real time
  python -m scanner.main --once --dry-run    # print messages instead of sending
  python -m scanner.main --test-telegram     # send a test message
"""
import argparse
import asyncio
import logging
import time

from . import agents, alerts, journal, legit, narratives as nar, premigration, tracker, wallets
from .config import load_config
from .sources import pumpportal, x_twitter
from .store import Store
from .telegram import Telegram

log = logging.getLogger("scanner")


def run_once(cfg, store, tg, fast: bool = False) -> dict:
    """fast=True: X only + fresh narratives + on-chain (used every minute in live mode)."""
    stats = {}
    try:
        if fast:
            agents.narrative_agent(cfg, store, tg, stats, sources=("x",), recheck_older=False)
        else:
            agents.narrative_agent(cfg, store, tg, stats)
    except Exception:  # one source failing must never kill the whole run
        log.exception("narrative agent failed")
    if not fast:
        try:
            agents.social_watch(cfg, store, tg, stats)
        except Exception:
            log.exception("social watch failed")
    try:
        agents.onchain_agent(cfg, store, tg, stats)
    except Exception:
        log.exception("on-chain agent failed")
    try:  # trending σε ΚΑΘΕ κύκλο: θέλουμε το νόμισμα τη στιγμή που μπαίνει στη λίστα
        agents.trending_agent(cfg, store, tg, stats)
    except Exception:
        log.exception("trending agent failed")
    try:
        tracker.update(cfg, store)          # τιμές των ανοιχτών σημάτων (κερδοφόρο / χαμένο / rug)
        tracker.maybe_report(cfg, store, tg)  # έλεγχος κάθε 30' + σύνοψη ημέρας
    except Exception:
        log.exception("tracker failed")
    try:
        journal.sync(store)  # κλειστά σήματα + διαδρομή τιμής → results/ (commit στο GitHub στο τέλος της βάρδιας)
    except Exception:
        log.exception("journal sync failed")
    try:
        agents.maybe_digest(cfg, store, tg)
    except Exception:
        log.exception("digest failed")
    try:
        agents.health_check(cfg, store, tg)
    except Exception:
        log.exception("health check failed")
    store.save()
    log.info("Run stats: %s", stats)
    return stats


class Listener:
    """New pump.fun coin whose name matches a FRESH narrative -> watchlist (+ optional ⚡ early warning)."""

    def __init__(self, cfg, store, tg):
        self.cfg, self.store, self.tg = cfg, store, tg
        self.hits: dict[str, int] = {}
        self.pending: list[tuple[str, str, str]] = []  # (mint, pid, symbol) -> added to the store by the main loop
        self.refresh()

    def refresh(self):
        mc = self.cfg.get("matching", {})
        cutoff = time.time() - mc.get("watch_minutes", 90) * 60 * 2
        self.active = [n for n in self.store.active_narratives(mc.get("narrative_ttl_hours", 24))
                       if n["ts"] >= cutoff and (n.get("tier") == 1 or n["weight"] >= 1.0)]

    def on_new_token(self, msg):
        pc = self.cfg.get("pumpfun", {})
        if not pc.get("watch_new_tokens", True):
            return
        for n in self.active:
            if any(nar.keyword_matches_token(k, msg.get("symbol", ""), msg.get("name", "")) >= 1.0
                   for k in n["keywords"]):
                pid = n.get("pid", "")
                self.pending.append((msg["mint"], pid, msg.get("symbol", "")))
                self.hits[pid] = self.hits.get(pid, 0) + 1
                if pc.get("early_warning", True) and self.hits[pid] <= 2:
                    ok, why = legit.gate(n, self.store, self.cfg)
                    if ok and not legit.migrated(msg["mint"], self.store):
                        self._early_alert(msg, n)
                    else:
                        log.info("  ~ ⚡ %s παρακάμφθηκε: %s%s", msg.get("symbol", ""), why,
                                 " · έγινε migration" if legit.migrated(msg["mint"], self.store) else "")
                return

    def _early_alert(self, msg, n):
        """⚡ ειδοποίηση με τα κουμπιά απόφασης· καταγράφεται με είσοδο = MC τη στιγμή του μηνύματος."""
        now = time.time()
        if now - getattr(self, "_sol_at", 0) > 300:  # τιμή SOL: ανά 5 λεπτά, όχι σε κάθε μήνυμα
            self._sol, self._sol_at = premigration.sol_usd(), now
        mint = msg["mint"]
        if not self.store.should_alert(mint, 0):  # έχει ήδη σταλεί ειδοποίηση για αυτό το νόμισμα
            return
        sent = self.tg.send(alerts.new_token_alert(msg, n), buttons=tracker.decision_buttons(self.cfg, mint))
        mc_usd = float(msg.get("marketCapSol") or 0) * (getattr(self, "_sol", 0) or 0)
        if sent:
            self.store.mark_alerted(mint, 0)  # ένα μήνυμα ανά νόμισμα: η 🟢 ειδοποίηση δεν θα ξαναστείλει το ίδιο mint
        if sent and mc_usd > 0:
            tracker.track(self.cfg, self.store, {"mint": mint, "symbol": msg.get("symbol", ""),
                                                 "price": mc_usd / tracker.PUMP_SUPPLY, "mc": mc_usd},
                          "pumpfun", 0.0, f"{n.get('source', '')}:{n.get('author', '')}", n)

    def on_migration(self, msg):
        legit.mark_migrated(msg["mint"], self.store, time.time())

    def on_trade(self, msg):
        if wallets.record_trade(msg, self.cfg, self.store):
            log.info("👛 αγορά πορτοφολιού: %s", msg.get("mint"))

    def drain(self):
        while self.pending:
            mint, pid, symbol = self.pending.pop(0)
            self.store.watch(mint, pid, symbol)


def _stream(cfg, li, seconds: float | None = None):
    return pumpportal.stream(li.on_new_token, seconds, on_migration=li.on_migration,
                             api_key=cfg['secrets']['pumpportal_key'],
                             wallets=list(wallets.watched(cfg)), on_trade=li.on_trade)


async def live(cfg, store, tg, every_min: float, duration_s: float | None = None):
    li = Listener(cfg, store, tg)
    stream = asyncio.create_task(_stream(cfg, li))
    poll = cfg.get("x", {}).get("poll_seconds", 60)
    last_full = 0.0
    end = time.time() + duration_s if duration_s else None
    while end is None or time.time() < end:
        li.drain()
        full = time.time() - last_full >= every_min * 60
        await asyncio.to_thread(run_once, cfg, store, tg, not full)
        try:
            await premigration.check(cfg, store, tg)
        except Exception:  # the pre-migration check must never stop the scanner
            log.exception("pre-migration check failed")
        if full:
            last_full = time.time()
        li.refresh()
        wait = poll if end is None else max(0.0, min(poll, end - time.time()))
        # κλικ στα κουμπιά: διαβάζονται κάθε 5 δευτερόλεπτα, αλλιώς το Telegram λήγει την απάντηση (400 «too old»)
        t_end = time.time() + wait
        while time.time() < t_end:
            await asyncio.sleep(min(5.0, max(0.0, t_end - time.time())))
            try:
                await asyncio.to_thread(tracker.poll_decisions, cfg, store, tg)
            except Exception:
                log.exception("decision poll failed")
        if stream.done():
            stream = asyncio.create_task(_stream(cfg, li))
    stream.cancel()
    li.drain()
    store.save()
    log.info("Live shift finished")


async def listen_for(cfg, store, tg, seconds: float):
    li = Listener(cfg, store, tg)
    await _stream(cfg, li, seconds)
    li.drain()


def main():
    ap = argparse.ArgumentParser(description="Memecoin narrative scanner")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--listen", type=float, default=0, help="seconds to listen to new pump.fun coins after --once")
    ap.add_argument("--every", type=float, default=5, help="minutes between FULL scans in --live")
    ap.add_argument("--duration", type=float, default=0, help="seconds to run --live (0 = forever)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--test-telegram", action="store_true")
    ap.add_argument("--config")
    a = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config(a.config)
    s = cfg["secrets"]
    # chat id: secret > remembered from an earlier run > config > auto-discovery (getUpdates, last 24h only)
    store = Store()
    chat_id = (s["telegram_chat_id"] or store.cursor("telegram_chat_id")
               or str(cfg.get("telegram", {}).get("chat_id") or ""))
    tg = Telegram(s["telegram_token"], chat_id, dry_run=a.dry_run)
    if tg.chat_id and not a.dry_run:
        store.set_cursor("telegram_chat_id", tg.chat_id)
        store.save()
    if not (tg.token and tg.chat_id) and not a.dry_run:
        log.warning("Telegram not ready (token or chat id missing) — printing messages only")

    if a.test_telegram:
        ok = tg.send("✅ Memecoin scanner συνδέθηκε.\nΠηγές: "
                     f"X {x_twitter.check(s['twitterapi_key'])} · "
                     f"TikTok {'✓' if s['apify_token'] else '✗'} · "
                     f"Claude {'✓' if s['anthropic_key'] else '✗ (χωρίς εξηγήσεις AI)'} · "
                     "Ειδήσεις ✓ · DexScreener ✓ · RugCheck ✓ · pump.fun ✓\n"
                     f"Πορτοφόλια σε παρακολούθηση: {len(wallets.watched(cfg))}\n"
                     "Φίλτρα: MC ≥ $50K · μετά το migration · με είδηση ή KOLs.\n"
                     "Αναφορές: τέλος ημέρας, εβδομάδας και μήνα.")
        raise SystemExit(0 if ok else 1)

    if a.live:
        asyncio.run(live(cfg, store, tg, a.every, a.duration or None))
    else:
        if a.listen > 0:  # listen first, so the scan right after already checks the new coins
            asyncio.run(listen_for(cfg, store, tg, a.listen))
        run_once(cfg, store, tg)


if __name__ == "__main__":
    main()
