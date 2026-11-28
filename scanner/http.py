import logging
import time

import requests

log = logging.getLogger("scanner")
SESSION = requests.Session()
SESSION.headers["User-Agent"] = "memecoin-scanner/1.0"

# --- health: remember which services are broken (credits ran out, bad key, down) ---------
from urllib.parse import urlparse

HEALTH: dict[str, dict] = {}     # host -> {"code", "since", "last", "fails"}
PAUSE_S = 15 * 60                # 402/401/403: don't hammer a service with no credits
BILLING = {401, 402, 403}


def _host(url: str) -> str:
    return urlparse(url).netloc


def _bad(url: str, code) -> None:
    h = HEALTH.setdefault(_host(url), {"code": code, "since": time.time(), "fails": 0})
    h["code"], h["last"], h["fails"] = code, time.time(), h["fails"] + 1


OK_SEEN: set[str] = set()       # hosts that answered fine at least once in this process


def _ok(url: str) -> None:
    HEALTH.pop(_host(url), None)
    OK_SEEN.add(_host(url))


def paused(url: str) -> bool:
    h = HEALTH.get(_host(url))
    return bool(h and h["code"] in BILLING and time.time() - h.get("last", 0) < PAUSE_S)


def get_json(url, params=None, headers=None, timeout=20, retries=2):
    if paused(url):
        return None
    for attempt in range(retries + 1):
        try:
            r = SESSION.get(url, params=params, headers=headers, timeout=timeout)
            if r.status_code == 429:
                time.sleep(2 + attempt * 3)
                continue
            if r.status_code in BILLING:
                _bad(url, r.status_code)
                log.warning("GET %s -> HTTP %s (credits/key) — paused %d min", url.split("?")[0],
                            r.status_code, PAUSE_S // 60)
                return None
            r.raise_for_status()
            _ok(url)
            return r.json()
        except (requests.RequestException, ValueError) as e:
            if attempt == retries:
                log.warning("GET %s failed: %s", url.split("?")[0], e)
                _bad(url, getattr(getattr(e, "response", None), "status_code", None) or "down")
                return None
            time.sleep(1 + attempt)
    return None


def post_json(url, payload, headers=None, timeout=60):
    try:
        r = SESSION.post(url, json=payload, headers=headers, timeout=timeout)
        if r.status_code >= 400:
            log.warning("POST %s -> HTTP %s: %s", url.split("?")[0], r.status_code, r.text[:300])
            if r.status_code in BILLING or "credit" in r.text.lower():
                _bad(url, r.status_code)
            return None
        _ok(url)
        return r.json()
    except (requests.RequestException, ValueError) as e:
        log.warning("POST %s failed: %s", url.split("?")[0], e)
        return None


def get_text(url, timeout=20):
    try:
        r = SESSION.get(url, timeout=timeout)
        r.raise_for_status()
        return r.text
    except requests.RequestException as e:
        log.warning("GET %s failed: %s", url.split("?")[0], e)
        return None
