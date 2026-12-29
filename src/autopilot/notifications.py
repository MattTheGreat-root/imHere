"""Durable optional Telegram outbox, delivered independently of the browser."""
import json
import threading
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .browser import exclusive


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def send(token, chat, text):
    if not token or not chat:
        return False
    body = json.dumps({"chat_id": chat, "text": text}, ensure_ascii=False).encode()
    request = Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body,
                      headers={"Content-Type": "application/json"}, method="POST")
    try:
        with build_opener(NoRedirect()).open(request, timeout=5) as response:
            return json.loads(response.read(16_384)).get("ok") is True
    except (OSError, HTTPError, ValueError):
        return False


def enqueue(store, key, event, body, *, test=False):
    if not store.get("telegram_chat") or (not test and event not in store.get("telegram_events")):
        return
    with store.db() as db:
        identifier = f"{key}/{event}"
        db.execute("""INSERT OR IGNORE INTO outbox(id, body, available)
                      SELECT ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM delivered WHERE id=?)""",
                   (identifier, body, time.time(), identifier))


def drain(store, secrets, sender=send):
    chat = store.get("telegram_chat")
    if not chat:
        return
    token = secrets.get("telegram_token")
    if not token:
        return
    with exclusive(store.root / "notifications.lock") as acquired:
        if not acquired:
            return
        with store.db() as db:
            db.execute("DELETE FROM delivered WHERE stamp < ?", (time.time() - 30 * 86400,))
            pending = list(db.execute("SELECT * FROM outbox WHERE available <= ? LIMIT 10", (time.time(),)))
        for row in pending:
            delivered = sender(token, chat, row["body"])
            with store.db() as db:
                if delivered:
                    db.execute("INSERT OR REPLACE INTO delivered VALUES (?, ?)", (row["id"], time.time()))
                    db.execute("DELETE FROM outbox WHERE id=?", (row["id"],))
                else:
                    delay = min(3600, 20 * (2 ** min(row["attempts"], 8)))
                    db.execute("UPDATE outbox SET attempts=attempts+1, available=? WHERE id=?",
                               (time.time() + delay, row["id"]))


def start_delivery(store, secrets):
    stop = threading.Event()

    def deliver():
        while not stop.is_set():
            try:
                drain(store, secrets)
            except Exception:
                # Vault availability can change on resume. Delivery must never halt automation.
                pass
            stop.wait(10)

    thread = threading.Thread(target=deliver, daemon=True)
    thread.start()
    return stop, thread
