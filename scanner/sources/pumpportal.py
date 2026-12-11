"""PumpPortal free WebSocket: every new pump.fun token, the second it is created."""
import asyncio
import json
import logging

import websockets

log = logging.getLogger("scanner")
WS_URL = "wss://pumpportal.fun/api/data"
_probe_left = [3]


def route(msg, on_new_token, on_migration=None, on_trade=None) -> None:
    """Create -> on_new_token, migrate -> on_migration, buy/sell (πορτοφόλια) -> on_trade.
    Handler errors never kill the stream."""
    if not isinstance(msg, dict) or not msg.get("mint"):
        return
    kind = msg.get("txType")
    handler = (on_new_token if kind == "create" else on_migration if kind == "migrate"
               else on_trade if kind in ("buy", "sell") else None)
    if handler is None:
        return
    try:
        handler(msg)
    except Exception:
        log.exception("%s handler failed", kind)


async def stream(on_new_token, duration_s: float | None = None, on_migration=None, api_key: str = "",
                 wallets: list[str] | None = None, on_trade=None):
    """Listen until `duration_s` seconds pass (None = forever). Reconnects on errors."""
    loop = asyncio.get_running_loop()
    end = loop.time() + duration_s if duration_s else None
    backoff = 2
    while end is None or loop.time() < end:
        try:
            url = f"{WS_URL}?api-key={api_key}" if api_key else WS_URL  # το κλειδί δεν εμφανίζεται στα logs
            async with websockets.connect(url, ping_interval=20, ping_timeout=20) as ws:
                await ws.send(json.dumps({"method": "subscribeNewToken"}))
                await ws.send(json.dumps({"method": "subscribeMigration"}))  # ποια νομίσματα έκαναν migration
                if wallets and api_key and on_trade:  # trades πορτοφολιών: χρεώνονται, μόνο με κλειδί
                    await ws.send(json.dumps({"method": "subscribeAccountTrade", "keys": list(wallets)}))
                log.info("PumpPortal connected (new tokens%s)", f" + {len(wallets)} πορτοφόλια" if wallets else "")
                backoff = 2
                while end is None or loop.time() < end:
                    timeout = None if end is None else max(0.1, end - loop.time())
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
                    except asyncio.TimeoutError:
                        return
                    try:
                        msg = json.loads(raw)
                    except ValueError:
                        continue
                    if _probe_left[0] > 0 and isinstance(msg, dict) and msg.get("txType") not in ("create", "buy", "sell"):
                        _probe_left[0] -= 1  # καταγράφουμε τα πρώτα μηνύματα migration για να δούμε τα πεδία τους
                        log.info("PROBE migration/other msg: %s", json.dumps(msg)[:600])
                    route(msg, on_new_token, on_migration, on_trade)
        except (OSError, websockets.WebSocketException) as e:
            log.warning("PumpPortal disconnected: %s — retry in %ss", e, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)
