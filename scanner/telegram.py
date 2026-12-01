import html
import logging
import time

from .http import get_json, post_json

log = logging.getLogger("scanner")


def strip_tags(s: str) -> str:
    """Κείμενο χωρίς HTML tags, με τις οντότητες (&amp; κλπ) ξανά σε κανονικούς χαρακτήρες."""
    import re
    return html.unescape(re.sub(r"<[^>]+>", "", s))


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=False)


def discover_chat_id(token: str) -> str:
    """If TELEGRAM_CHAT_ID is not set: use the last private chat that wrote to the bot (/start)."""
    data = get_json(f"https://api.telegram.org/bot{token}/getUpdates", timeout=15) or {}
    for upd in reversed(data.get("result") or []):
        msg = upd.get("message") or upd.get("my_chat_member") or {}
        chat = msg.get("chat") or {}
        if chat.get("id"):
            return str(chat["id"])
    return ""


class Telegram:
    def __init__(self, token: str, chat_id: str, dry_run: bool = False):
        self.token, self.chat_id, self.dry_run = token, chat_id, dry_run
        self.sent = []  # kept for tests / summary
        if token and not chat_id and not dry_run:
            self.chat_id = discover_chat_id(token)
            if self.chat_id:
                log.info("Telegram chat id found automatically: %s", self.chat_id)
            else:
                log.warning("No TELEGRAM_CHAT_ID and nobody wrote to the bot yet — send /start to your bot")

    def send(self, text: str) -> bool:
        self.sent.append(text)
        if self.dry_run or not (self.token and self.chat_id):
            print("\n----- TELEGRAM (dry-run) -----\n" + text + "\n------------------------------", flush=True)
            return self.dry_run  # not delivered when the chat id is missing
        # 1η προσπάθεια με HTML· αν αποτύχει (π.χ. ανοιχτό tag στην εξήγηση του Claude),
        # ξαναστέλνουμε το ίδιο κείμενο ως απλό κείμενο χωρίς tags.
        ok = False
        for attempt in range(3):  # timeouts happened often: retry before giving up
            plain = attempt > 0
            body = {"chat_id": self.chat_id, "text": (strip_tags(text) if plain else text)[:4000],
                    "disable_web_page_preview": True}
            if not plain:
                body["parse_mode"] = "HTML"
            res = post_json(f"https://api.telegram.org/bot{self.token}/sendMessage", body, timeout=40)
            ok = bool(res and res.get("ok"))
            if ok:
                break
            log.warning("Telegram send failed (attempt %d, %s): %s", attempt + 1,
                        "απλό κείμενο" if plain else "HTML", res)
            time.sleep(3)
        return ok
