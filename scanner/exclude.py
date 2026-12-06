"""Πρόσωπα που δεν παρακολουθούμε (το tracker έδειξε ότι χάνουμε μαζί τους).

Κόβονται: τα δικά τους posts, οι απαντήσεις/quotes/retweets που έχουν σε αυτά (author ή context_author),
και κάθε κείμενο (post ή είδηση) που αναφέρει ένα από τα ονόματα.
"""
import re


def _norm(s) -> str:
    return str(s or "").strip().lower().lstrip("@")


def excluded(p: dict, cfg: dict) -> bool:
    ex = cfg.get("exclude") or {}
    authors = {_norm(a) for a in ex.get("authors", [])}
    if authors and ({_norm(p.get("author")), _norm(p.get("context_author"))} & authors):
        return True
    text = " ".join(str(p.get(k) or "") for k in ("text", "context", "title", "desc")).lower()
    for name in ex.get("names", []):
        if re.search(r"\b" + re.escape(str(name).lower()) + r"\b", text):
            return True
    return False
