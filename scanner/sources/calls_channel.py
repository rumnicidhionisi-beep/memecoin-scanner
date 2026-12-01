"""Δημόσια κανάλια κλήσεων στο Telegram (χωρίς κλειδί), μόνο για καταγραφή.

Διαβάζουμε την δημόσια σελίδα t.me/s/<κανάλι>, βρίσκουμε τις διευθύνσεις Solana (mints)
που δημοσιεύει το κανάλι και τις αποθηκεύουμε με την ώρα. Δεν στέλνουμε ειδοποιήσεις από εδώ.
Η σύνοψη δείχνει ξεχωριστά πόσα από τα σήματά μας είχαν κληθεί και στο κανάλι, και πώς πήγαν.
"""
import html
import logging
import re
import time

from ..http import get_text

log = logging.getLogger(__name__)

MINT_RE = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b")
MSG_RE = re.compile(r'tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', re.S)
TAG_RE = re.compile(r"<[^>]+>")
EVERY_S = 600  # ανά 10 λεπτά, για να μην φορτώνουμε το t.me


def extract_mints(page: str) -> list[str]:
    """Τα μοναδικά mints από τα κείμενα των μηνυμάτων μιας σελίδας t.me/s/..."""
    found: list[str] = []
    for body in MSG_RE.findall(page):
        text = html.unescape(TAG_RE.sub(" ", body))
        for mint in MINT_RE.findall(text):
            if mint not in found:
                found.append(mint)
    return found


def check(cfg: dict, store) -> None:
    """Διαβάζει τα κανάλια και καταγράφει τα νέα mints (ένα φορά ανά mint)."""
    cc = cfg.get("calls_channel", {})
    if not cc.get("enabled", False):
        return
    now = time.time()
    last = store.cursor("calls_channel_last")
    if last is not None and now - last < EVERY_S:
        return
    store.set_cursor("calls_channel_last", now)
    calls = store.data.setdefault("calls", {})
    for ch in cc.get("channels", []):
        page = get_text(f"https://t.me/s/{ch}")
        if not page:
            continue
        new = [m for m in extract_mints(page) if m not in calls]
        for m in new:
            calls[m] = {"ch": ch, "ts": now}
        if new:
            log.info("calls channel @%s: %d νέα mints", ch, len(new))
