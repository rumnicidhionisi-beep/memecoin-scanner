"""Έλεγχος όλων των API: τι δουλεύει, τι όχι και γιατί. Στέλνει αναφορά στο Telegram.

  python -m scanner.apicheck            # τυπώνει + στέλνει στο Telegram
  python -m scanner.apicheck --dry-run  # μόνο τυπώνει

Δεν τυπώνει ποτέ κλειδιά. Κάθε έλεγχος κάνει μία μικρή κλήση.
"""
import argparse
import asyncio
import json
import logging
import time

import requests
import websockets

from .config import load_config
from .store import Store
from .telegram import Telegram, esc

UA = {"User-Agent": "Mozilla/5.0 memecoin-scanner", "accept": "application/json"}
TEST_MINT = "So11111111111111111111111111111111111111112"  # wSOL: υπάρχει πάντα


def _get(url, headers=None, params=None, timeout=15):
    t = time.time()
    try:
        r = requests.get(url, headers={**UA, **(headers or {})}, params=params, timeout=timeout)
        return r.status_code, r, time.time() - t
    except requests.RequestException as e:
        return None, type(e).__name__, time.time() - t


def _post(url, body, headers=None, timeout=30):
    try:
        r = requests.post(url, json=body, headers={**UA, **(headers or {})}, timeout=timeout)
        return r.status_code, r
    except requests.RequestException as e:
        return None, type(e).__name__


def _line(ok, name, detail):
    return (ok, name, detail)


def check_dexscreener():
    out = []
    for path in ("/token-profiles/latest/v1", "/token-boosts/top/v1", "/community-takeovers/latest/v1",
                 f"/tokens/v1/solana/{TEST_MINT}", "/latest/dex/search?q=bonk"):
        code, r, dt = _get("https://api.dexscreener.com" + path)
        ok = code == 200
        n = ""
        if ok:
            try:
                d = r.json()
                n = f"{len(d) if isinstance(d, list) else len(d.get('pairs') or [])} εγγραφές"
            except ValueError:
                ok, n = False, "όχι JSON"
        out.append(_line(ok, f"DexScreener {path.split('?')[0][:28]}", f"HTTP {code} · {n} · {dt:.1f}s"))
    return out


def check_gecko():
    code, r, dt = _get("https://api.geckoterminal.com/api/v2/networks/solana/trending_pools",
                       params={"page": 1, "duration": "1h"})
    n = ""
    if code == 200:
        n = f"{len(r.json().get('data') or [])} trending pools"
    return [_line(code == 200, "GeckoTerminal trending", f"HTTP {code} · {n} · {dt:.1f}s")]


def check_pumpfun_api(mint: str):
    out = []
    for url in ("https://frontend-api-v3.pump.fun/coins/{m}", "https://frontend-api.pump.fun/coins/{m}"):
        code, r, dt = _get(url.format(m=mint))
        det = f"HTTP {code}"
        ok = False
        if code == 200:
            try:
                d = r.json()
                ok = bool(d.get("mint"))
                det += f" · περιγραφή: {'ναι' if d.get('description') else 'κενή'}"
            except ValueError:
                det += " · όχι JSON"
        out.append(_line(ok, "pump.fun API (εφεδρεία) " + url.split("//")[1].split("/")[0], det))
    return out


def check_jupiter(mint: str):
    code, r, dt = _get("https://api.jup.ag/tokens/v2/search", params={"query": mint})
    det = f"HTTP {code}"
    ok = code == 200
    if ok:
        d = r.json()
        t = d[0] if isinstance(d, list) and d else {}
        det += f" · organic {t.get('organicScore')} · κάτοχοι {t.get('holderCount')}"
    return [_line(ok, "Jupiter (organic score / κάτοχοι)", det)]


BONK = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"  # γνωστό token με metadata


def check_metadata(mint: str):
    from .sources import meta
    mint = BONK
    code, r = _post(meta.RPC, {"jsonrpc": "2.0", "id": 1, "method": "getHealth"}, timeout=10)
    if code != 200:
        return [_line(False, "Solana RPC (περιγραφή on-chain)", f"getHealth HTTP {code}")]
    md = meta.onchain_metadata(mint)
    ok = bool(md.get("uri"))
    det = f"uri {'βρέθηκε' if ok else 'δεν βρέθηκε'}"
    if ok:
        j = meta._ipfs(md["uri"])
        det += f" · περιγραφή: {'ναι' if j.get('description') else 'όχι'}"
    return [_line(ok, "Solana RPC (περιγραφή on-chain)", det)]


def check_solanatracker(key: str):
    if not key:
        return [_line(False, "Solana Tracker (bundles/snipers)", "λείπει SOLANATRACKER_API_KEY")]
    code, r, dt = _get(f"https://data.solanatracker.io/tokens/{BONK}", headers={"x-api-key": key})
    det = f"HTTP {code}"
    if code == 200:
        from .sources import solanatracker
        p = solanatracker.parse(r.json())
        det += f" · snipers {p['snipers'].get('pct')} · bundlers {p['bundlers'].get('pct')}"
    return [_line(code == 200, "Solana Tracker (bundles/snipers)", det)]


def check_rugcheck(mint: str):
    code, r, dt = _get(f"https://api.rugcheck.xyz/v1/tokens/{mint}/report/summary")
    return [_line(code == 200, "RugCheck", f"HTTP {code} · {dt:.1f}s")]


def check_twitter(key: str):
    if not key:
        return [_line(False, "twitterapi.io (X)", "λείπει TWITTERAPI_IO_KEY")]
    code, r, dt = _get("https://api.twitterapi.io/twitter/user/last_tweets", headers={"X-API-Key": key},
                       params={"userName": "elonmusk"})
    det = f"HTTP {code}"
    ok = code == 200
    if ok:
        d = r.json()
        if d.get("status") == "error":
            ok, det = False, f"σφάλμα: {str(d.get('msg'))[:80]}"
        else:
            n = len((d.get("data") or {}).get("tweets") or d.get("tweets") or [])
            det += f" · {n} tweets"
    elif code == 402:
        det += " · τελείωσαν τα credits"
    return [_line(ok, "twitterapi.io (X)", det)]


def check_anthropic(key: str, model: str):
    if not key:
        return [_line(False, "Claude (εξηγήσεις)", "λείπει ANTHROPIC_API_KEY")]
    code, r = _post("https://api.anthropic.com/v1/messages",
                    {"model": model, "max_tokens": 20, "messages": [{"role": "user", "content": "Πες OK"}]},
                    headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
    det = f"HTTP {code} · μοντέλο {model}"
    if code and code != 200:
        try:
            det += " · " + str(r.json().get("error", {}).get("message", ""))[:90]
        except Exception:
            pass
    return [_line(code == 200, "Claude (εξηγήσεις)", det)]


def check_apify(token: str):
    if not token:
        return [_line(False, "Apify (TikTok)", "λείπει APIFY_TOKEN")]
    code, r, dt = _get("https://api.apify.com/v2/users/me/limits", params={"token": token})
    det = f"HTTP {code}"
    ok = code == 200
    if ok:
        d = (r.json() or {}).get("data") or {}
        cur = (d.get("current") or {}).get("monthlyUsageUsd")
        lim = (d.get("limits") or {}).get("maxMonthlyUsageUsd")
        if cur is not None and lim:
            det += f" · χρήση μήνα ${cur:.2f} από ${lim:.2f}"
            ok = cur < lim - 0.01
            if not ok:
                det += " · ΤΕΛΕΙΩΣΑΝ τα credits"
    return [_line(ok, "Apify (TikTok)", det)]


def check_news(cfg):
    out = []
    feeds = (cfg.get("news") or {}).get("feeds") or []
    for url in feeds[:1] + [f for f in feeds if "google" not in f][:6]:
        code, r, dt = _get(url, timeout=12)
        name = url.split("//")[1].split("/")[0]
        out.append(_line(code == 200, f"Ειδήσεις {name}", f"HTTP {code} · {dt:.1f}s"))
    return out


def check_telegram(token: str):
    if not token:
        return [_line(False, "Telegram bot", "λείπει TELEGRAM_BOT_TOKEN")]
    code, r, dt = _get(f"https://api.telegram.org/bot{token}/getMe")
    name = r.json().get("result", {}).get("username", "") if code == 200 else ""
    return [_line(code == 200, "Telegram bot", f"HTTP {code} · @{name}")]


async def _pumpportal(key: str, seconds: float = 25):
    url = f"wss://pumpportal.fun/api/data?api-key={key}" if key else "wss://pumpportal.fun/api/data"
    got = {"create": 0, "migrate": 0, "errors": []}
    try:
        async with websockets.connect(url, ping_interval=20) as ws:
            await ws.send(json.dumps({"method": "subscribeNewToken"}))
            await ws.send(json.dumps({"method": "subscribeMigration"}))
            end = time.time() + seconds
            while time.time() < end:
                try:
                    m = json.loads(await asyncio.wait_for(ws.recv(), timeout=end - time.time()))
                except asyncio.TimeoutError:
                    break
                if isinstance(m, dict):
                    if m.get("txType") == "create":
                        got["create"] += 1
                    elif m.get("txType") == "migrate":
                        got["migrate"] += 1
                    elif m.get("errors") or m.get("error"):
                        got["errors"].append(str(m.get("errors") or m.get("error"))[:120])
    except Exception as e:
        got["errors"].append(type(e).__name__)
    return got


def check_pumpportal(key: str):
    g = asyncio.run(_pumpportal(key))
    ok = g["create"] > 0
    det = f"{g['create']} νέα tokens σε 25'' · {g['migrate']} migrations"
    if not key:
        det += " · χωρίς PUMPPORTAL_API_KEY (δεν γίνεται παρακολούθηση πορτοφολιών)"
    out = [_line(ok, "PumpPortal (νέα tokens)", det)]
    for e in dict.fromkeys(g["errors"]):
        low = e.lower()
        hint = (" → βάλε ≥0,02 SOL στο πορτοφόλι του PumpPortal key (χρειάζεται για PumpSwap δεδομένα και πορτοφόλια)"
                if "balance" in low else "")
        out.append(_line(False, "PumpPortal μήνυμα", e + hint))
    return out


def run(cfg) -> list[tuple]:
    s = cfg["secrets"]
    store = Store()
    sample = next(iter(store.data.get("tracked", {}).values()), {}).get("mint") or \
        "Fb4gLiTrb82ZjuyzjrsjqGjQ7Ly5EdG2rfcYVQwMKWPe"
    checks = []
    for fn in (lambda: check_telegram(s["telegram_token"]), check_dexscreener, check_gecko,
               lambda: check_rugcheck(sample), lambda: check_metadata(sample), lambda: check_jupiter(BONK),
               lambda: check_solanatracker(s.get("solanatracker_key", "")),
               lambda: check_pumpfun_api(sample),
               lambda: check_twitter(s["twitterapi_key"]),
               lambda: check_anthropic(s["anthropic_key"], s["anthropic_model"]),
               lambda: check_apify(s["apify_token"]), lambda: check_news(cfg),
               lambda: check_pumpportal(s["pumpportal_key"])):
        try:
            checks += fn()
        except Exception as e:  # ένας έλεγχος που σκάει δεν σταματά τους άλλους
            checks.append((False, getattr(fn, "__name__", "έλεγχος"), f"σφάλμα: {type(e).__name__}"))
    return checks


def report(checks) -> str:
    bad = [c for c in checks if not c[0]]
    lines = [f"🩺 <b>Έλεγχος API</b> · {sum(1 for c in checks if c[0])}/{len(checks)} δουλεύουν"]
    for ok, name, det in checks:
        lines.append(f"{'✅' if ok else '❌'} {esc(name)} — {esc(det)}")
    if not bad:
        lines.append("\nΌλα δουλεύουν.")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.WARNING)
    cfg = load_config()
    text = report(run(cfg))
    print(text)
    s = cfg["secrets"]
    chat = s["telegram_chat_id"] or str((cfg.get("telegram") or {}).get("chat_id") or "")
    Telegram(s["telegram_token"], chat, dry_run=a.dry_run).send(text)


if __name__ == "__main__":
    main()
