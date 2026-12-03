"""Parent device registrations, stored separately from homework data."""
import base64
from contextlib import closing, contextmanager
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

try:
    import requests
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    from py_vapid import VapidException
    from pywebpush import WebPushException, webpush
except ImportError:
    webpush = None

logger = logging.getLogger(__name__)


class SubscriptionKeys(BaseModel):
    p256dh: str = Field(pattern=r"^[A-Za-z0-9_-]{87}$")
    auth: str = Field(pattern=r"^[A-Za-z0-9_-]{22}$")


class Subscription(BaseModel):
    endpoint: str = Field(max_length=2048)
    keys: SubscriptionKeys


def allowed_endpoint(endpoint):
    try:
        url = urlsplit(endpoint)
    except ValueError:
        return False
    host = url.hostname or ""
    allowed_host = host == "fcm.googleapis.com" or re.fullmatch(
        r"[a-z0-9-]+\.push\.apple\.com|(?:updates\.)?push\.services\.mozilla\.com",
        host,
    )
    return (
        url.scheme == "https" and bool(allowed_host) and url.netloc == host
        and bool(url.path) and not url.fragment
        and not any(c.isspace() or ord(c) < 32 for c in endpoint)
    )


@contextmanager
def store(data_file):
    path = Path(data_file).resolve().with_name(".parent-push.sqlite3")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS devices (endpoint TEXT PRIMARY KEY, subscription TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS vapid (id INTEGER PRIMARY KEY, private_key TEXT NOT NULL)")
        yield db


def public_key(data_file):
    if webpush is None or not os.environ.get("PARENT_PUSH_CONTACT"):
        return None
    with store(data_file) as db:
        with_key = db.execute("SELECT private_key FROM vapid WHERE id = 1").fetchone()
        if not with_key:
            private = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value
            encoded = base64.urlsafe_b64encode(private.to_bytes(32, "big")).decode().rstrip("=")
            db.execute("INSERT OR IGNORE INTO vapid VALUES (1, ?)", (encoded,))
            with_key = db.execute("SELECT private_key FROM vapid WHERE id = 1").fetchone()
    raw = base64.urlsafe_b64decode(with_key[0] + "=")
    public = ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1()).public_key()
    point = public.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(point).decode().rstrip("=")


def register(data_file, subscription):
    with store(data_file) as db:
        db.execute("INSERT OR REPLACE INTO devices VALUES (?, ?)",
                   (subscription.endpoint, subscription.model_dump_json()))


def unregister(data_file, endpoint):
    with store(data_file) as db:
        db.execute("DELETE FROM devices WHERE endpoint = ?", (endpoint,))


def notify(data_file, message=None):
    contact = os.environ.get("PARENT_PUSH_CONTACT")
    if webpush is None or not contact or not Path(data_file).resolve().with_name(".parent-push.sqlite3").exists():
        return
    try:
        with store(data_file) as db:
            key = db.execute("SELECT private_key FROM vapid WHERE id = 1").fetchone()
            devices = db.execute("SELECT endpoint, subscription FROM devices").fetchall()
        if not key:
            return

        class PushSession(requests.Session):
            def post(self, url, **kwargs):
                return super().post(url, allow_redirects=False, **kwargs)

        payload = json.dumps(message or {"title": "스스로 숲 · 새 요청", "body": "엄빠 모드에서 새 요청을 확인해 주세요."})
        with PushSession() as session:
            for endpoint, subscription in devices:
                if not allowed_endpoint(endpoint):
                    continue
                try:
                    webpush(
                        subscription_info=json.loads(subscription),
                        data=payload,
                        vapid_private_key=key[0],
                        vapid_claims={"sub": contact},
                        ttl=3600,
                        timeout=5,
                        requests_session=session,
                    )
                except WebPushException as exc:
                    status = exc.response.status_code if exc.response is not None else None
                    if status in (404, 410):
                        unregister(data_file, endpoint)
                    else:
                        logger.warning("Parent push rejected (status %s)", status)
                except (requests.RequestException, VapidException, ValueError):
                    logger.warning("Could not deliver parent push")
    except sqlite3.Error:
        logger.warning("Could not read parent push registrations")
