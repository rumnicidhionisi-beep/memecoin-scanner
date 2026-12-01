"""Pre-migration prices: PumpPortal trade stream for coins that are still on the bonding curve.

Needs a PumpPortal API key (PUMPPORTAL_API_KEY, GitHub Secret, account funded with ~0.02 SOL).
Without a key this module never opens a connection."""
import asyncio
import json
import logging

import websockets

log = logging.getLogger("scanner")
WS_URL = "wss://pumpportal.fun/api/data"


async def latest_market_caps(api_key: str, mints: list[str], listen_s: float) -> dict[str, float]:
    """Subscribe to trades of `mints`, listen `listen_s` seconds, return {mint: marketCapSol} (last seen)."""
    if not api_key or not mints:
        return {}
    wanted = set(mints)
    out: dict[str, float] = {}
    loop = asyncio.get_running_loop()
    end = loop.time() + listen_s
    try:
        async with websockets.connect(f"{WS_URL}?api-key={api_key}", ping_interval=20,
                                      ping_timeout=20, open_timeout=15) as ws:
            await ws.send(json.dumps({"method": "subscribeTokenTrade", "keys": list(wanted)}))
            while True:
                left = end - loop.time()
                if left <= 0:
                    break
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=left)
                except asyncio.TimeoutError:
                    break
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(msg, dict) and msg.get("mint") in wanted and msg.get("marketCapSol"):
                    out[msg["mint"]] = float(msg["marketCapSol"])
    except (OSError, websockets.WebSocketException, asyncio.TimeoutError) as e:
        # never log the URL: it carries the API key
        log.warning("pre-migration stream stopped: %s", type(e).__name__)
    return out
