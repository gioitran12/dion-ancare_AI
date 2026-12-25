import hashlib
import hmac
import json
import os
import time
from urllib.parse import urlsplit

import httpx
from sqlalchemy import text
from ancare.storage.db import EVENT_FIELDS, engine


def signature(secret, timestamp, payload):
    return hmac.new(secret.encode(), timestamp.encode() + b"." + payload, hashlib.sha256).hexdigest()


def dispatch_one(send, secret):
    with engine.begin() as conn:
        job = conn.execute(text("""
            SELECT event_id, attempts FROM webhook_deliveries
            WHERE sent_at IS NULL AND due_at<=now() ORDER BY due_at
            LIMIT 1 FOR UPDATE SKIP LOCKED
        """)).mappings().first()
        if job is None:
            return False
        event = conn.execute(text(f"SELECT {EVENT_FIELDS} FROM events WHERE event_id=:id"),
                             {"id": job["event_id"]}).mappings().one()
        body = dict(event, schema_version=1)
        body["event_id"] = str(body["event_id"])
        if body.get("subject_id") is not None:
            body["subject_id"] = str(body["subject_id"])
        for key in ("occurred_at", "detected_at"):
            body[key] = body[key].isoformat()
        payload = json.dumps(body, separators=(",", ":")).encode()
        stamp = str(int(time.time()))
        headers = {"Content-Type": "application/json", "X-Ancare-Timestamp": stamp,
                   "X-Ancare-Signature": signature(secret, stamp, payload)}
        try:
            delivered = 200 <= send(payload, headers).status_code < 300
        except httpx.RequestError:
            delivered = False
        conn.execute(text("""
            UPDATE webhook_deliveries SET attempts=attempts+1,
            sent_at=CASE WHEN :ok THEN now() ELSE NULL END,
            due_at=now()+make_interval(secs => :delay) WHERE event_id=:id
        """), dict(id=job["event_id"], ok=delivered, delay=min(300, 2 ** min(9, job["attempts"]))))
        return True


def main():
    url = os.environ.get("WEBHOOK_URL")
    if not url:
        print("Webhook disabled. Events remain queued.")
        return
    if urlsplit(url).scheme != "https":
        raise ValueError("WEBHOOK_URL requires HTTPS")
    secret = os.environ["WEBHOOK_SECRET"]
    if not secret:
        raise ValueError("WEBHOOK_SECRET required")
    with httpx.Client(timeout=5) as client:
        def send(payload, headers):
            return client.post(url, content=payload, headers=headers)
        while True:
            if not dispatch_one(send, secret):
                time.sleep(1)


if __name__ == "__main__":
    main()
