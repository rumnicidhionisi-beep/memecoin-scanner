import html
import logging
import re
import time

import requests

from .http import SESSION, get_json, post_json

log = logging.getLogger("scanner")
URL = "https://api.telegram.org/bot{token}/sendMessage"


def strip_tags(s: str) -> str:
    """Κείμενο χωρίς HTML tags, με τις οντότητες (&amp; κλπ) ξανά σε κανονικούς χαρακτήρες."""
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


def _post(url: str, body: dict) -> str:
    """ok | parse (broken HTML) | retry (not delivered, safe to send again) | unknown (may be delivered: never resend)."""
    try:
        r = SESSION.post(url, json=body, timeout=40)
    except requests.exceptions.ConnectTimeout:
        return "retry"  # ποτέ δεν συνδέθηκε, άρα δεν στάλθηκε
    except requests.exceptions.ConnectionError:
        return "retry"
    except requests.exceptions.RequestException as e:
        log.warning("Telegram: %s — δεν ξαναστέλνουμε (μπορεί να έφτασε)", type(e).__name__)
        return "unknown"
    if r.status_code == 400 and "parse" in r.text.lower():
        return "parse"
    if r.status_code >= 500:
        return "retry"
    if r.status_code >= 400:
        log.warning("Telegram HTTP %s: %s", r.status_code, r.text[:200])
        return "unknown"
    return "ok" if (r.json() or {}).get("ok") else "unknown"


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

    def send(self, text: str, buttons: list | None = None) -> bool:
        """buttons: γραμμές από (ετικέτα, callback_data) — κουμπιά κάτω από το μήνυμα."""
        self.sent.append(text)
        if self.dry_run or not (self.token and self.chat_id):
            print("\n----- TELEGRAM (dry-run) -----\n" + text + "\n------------------------------", flush=True)
            return self.dry_run  # not delivered when the chat id is missing
        url = URL.format(token=self.token)
        markup = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in buttons]} \
            if buttons else None
        html_body = {"chat_id": self.chat_id, "text": text[:4000], "parse_mode": "HTML",
                     "disable_web_page_preview": True}
        plain_body = {"chat_id": self.chat_id, "text": strip_tags(text)[:4000],
                      "disable_web_page_preview": True}
        if markup:
            html_body["reply_markup"] = markup
            plain_body["reply_markup"] = markup
        body = html_body
        result = _post(url, body)
        if result == "parse":  # σπασμένο HTML: ίδιο κείμενο χωρίς tags
            body = plain_body
            result = _post(url, body)
        for _ in range(2):  # μόνο για σφάλματα σύνδεσης ή 5xx, ποτέ μετά από timeout ανάγνωσης
            if result != "retry":
                break
            time.sleep(3)
            result = _post(url, body)
        return result == "ok"


def get_updates(token: str, offset: int) -> list[dict]:
    """Νέα μηνύματα/κλικ στο bot από το offset. Χρησιμοποιείται για τα κουμπιά επιλογής."""
    data = get_json(f"https://api.telegram.org/bot{token}/getUpdates",
                    params={"offset": offset, "timeout": 0, "allowed_updates": '["callback_query"]'},
                    timeout=15) or {}
    return data.get("result") or []


def mark_chosen(token: str, chat_id, message_id, label: str) -> None:
    """Αντικαθιστά τα κουμπιά του μηνύματος με την επιλογή σου: φαίνεται στο ίδιο το μήνυμα."""
    post_json(f"https://api.telegram.org/bot{token}/editMessageReplyMarkup",
              {"chat_id": chat_id, "message_id": message_id,
               "reply_markup": {"inline_keyboard": [[{"text": f"✅ {label}", "callback_data": "d|X|done"}]]}},
              timeout=15)


def answer_callback(token: str, callback_id: str, text: str) -> None:
    """Σβήνει το «φόρτωμα» στο κουμπί και δείχνει μικρό μήνυμα επιβεβαίωσης."""
    post_json(f"https://api.telegram.org/bot{token}/answerCallbackQuery",
              {"callback_query_id": callback_id, "text": text[:180]}, timeout=15)
