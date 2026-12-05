import base64
from datetime import datetime, timedelta
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import home_desk
import te_ as homework
from parent_push import webpush


class AttendancePushTests(unittest.TestCase):
    def test_notification_and_parent_history_use_confirmed_today_records(self):
        now = datetime(2026, 12, 6, 14, 16, tzinfo=home_desk.KOREA)
        with tempfile.TemporaryDirectory() as temp, patch.object(
            homework, "DATA_FILE", str(Path(temp) / "demo.json")
        ), patch.object(home_desk, "datetime", wraps=datetime) as clock, patch.object(
            home_desk.parent_push, "notify"
        ) as notify, patch.dict(
            homework.ADMIN_SESSIONS, {"demo-token": homework.time.time() + 300}
        ):
            clock.now.return_value = now
            child = next(iter(homework.load_data()["children"]))
            with home_desk._db(homework.DATA_FILE) as db:
                db.executemany(
                    "INSERT INTO attendance (child, status, recorded_at) VALUES (?, ?, ?)",
                    [
                        (child, "귀가", (now - timedelta(days=1)).isoformat()),
                        (child, "외출", now.replace(hour=9, minute=30).isoformat()),
                        (child, "귀가", now.replace(hour=11).isoformat()),
                        (child, "잠시 들름", now.isoformat()),
                    ],
                )
                db.execute("INSERT INTO attendance_undo VALUES (?, ?, ?)", ("pending", 3, now.timestamp() + 10))

            home_desk._send_attendance(homework.DATA_FILE, 4)
            notify.assert_called_once_with(homework.DATA_FILE, {
                "title": f"{child} · 잠시 들름 · 오후 2:16",
                "body": f"오늘의 현관 기록\n{child} · 외출 · 오전 9:30",
                "destination": "door",
            })
            home_desk._send_attendance(homework.DATA_FILE, 99)
            self.assertEqual(notify.call_count, 1)

            response = TestClient(homework.app).get(
                "/api/home-desk/month",
                params={"child": child, "month": now.date().isoformat(), "family": True},
                headers={"Authorization": "Bearer demo-token"},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual([event["status"] for event in response.json()["history"]], ["잠시 들름", "외출"])


@unittest.skipIf(webpush is None, "Install requirements-push.txt to run push tests")
class ParentPushTests(unittest.TestCase):
    def test_requests_send_encrypted_push_to_each_registered_device(self):
        import requests
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        def encode(value):
            return base64.urlsafe_b64encode(value).decode().rstrip("=")

        receiver = ec.generate_private_key(ec.SECP256R1()).public_key()
        keys = {
            "p256dh": encode(receiver.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)),
            "auth": encode(b"x" * 16),
        }
        endpoints = ["https://fcm.googleapis.com/fcm/send/demo", "https://web.push.apple.com/Q/demo"]
        sent = []

        def transport(session, url, **kwargs):
            self.assertFalse(kwargs["allow_redirects"])
            self.assertTrue(kwargs["headers"]["authorization"].startswith("vapid "))
            self.assertEqual(kwargs["headers"]["content-encoding"], "aes128gcm")
            self.assertIsInstance(kwargs["data"], bytes)
            sent.append(url)
            result = requests.Response()
            result.status_code = 201
            result._content = b""
            return result

        with tempfile.TemporaryDirectory() as temp, patch.object(
            homework, "DATA_FILE", str(Path(temp) / "demo.json")
        ), patch.object(requests.Session, "post", transport), patch.dict(
            os.environ, {"PARENT_PUSH_CONTACT": "https://example.com"}
        ), patch.dict(
            homework.ADMIN_SESSIONS, {"demo-token": homework.time.time() + 300}
        ):
            client = TestClient(homework.app)
            self.assertEqual(client.get("/parent-worker.js").status_code, 200)
            config = "/api/parent-push/config"
            self.assertEqual(client.get(config).status_code, 403)
            headers = {"Authorization": "Bearer demo-token"}
            first_key = client.get(config, headers=headers).json()["public_key"]
            self.assertEqual(len(first_key), 87)
            self.assertEqual(client.get(config, headers=headers).json()["public_key"], first_key)

            for endpoint in [*endpoints, "https://127.0.0.1/push"]:
                response = client.post("/api/parent-push/register", json={
                    "admin_token": "demo-token", "subscription": {"endpoint": endpoint, "keys": keys}
                })
                self.assertEqual(response.status_code, 200 if endpoint in endpoints else 400)

            data = homework.load_data()
            child = next(iter(data["children"]))
            learner = data["children"][child]
            learner.update(points=100, reward_minutes=30)
            homework.save_data(data)
            subject = next(iter(learner["subjects_a"]))
            task = {"subject": subject, "index": 0}
            coupon = {"minutes": 5, "name": "demo"}
            for route, fields in [
                ("task/complete", task),
                ("reward/request", coupon),
                ("future-reward/request", {"request_type": "현금", "amount": 100}),
            ]:
                self.assertTrue(client.post("/api/" + route, json={"child": child, **fields}).json()["success"])
            self.assertEqual(sent, endpoints * 3)

            self.assertFalse(client.post("/api/task/complete", json={"child": child, **task}).json()["success"])
            self.assertEqual(len(sent), 6)
            self.assertEqual(client.post("/api/parent-push/remove", json={
                "admin_token": "demo-token", "endpoint": endpoints[0]
            }).status_code, 200)
            self.assertTrue(client.post("/api/reward/request", json={"child": child, **coupon}).json()["success"])
            self.assertEqual(sent[6:], [endpoints[1]])
