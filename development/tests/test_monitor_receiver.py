
"""Synthetic JPEG receiver integration tests."""

import unittest
from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image

from installone.monitoring import MonitoringStore
from installone.monitor_auth import MonitoringAuth
from installone.monitor_receiver import create_receiver_app


class MonitorReceiverTests(unittest.TestCase):

    def setUp(self):
        self.store = MonitoringStore()
        self.auth = MonitoringAuth()

        self.device = {
            "id": "test-pc-01",
            "device_uuid": "12345678-1234-1234-1234-123456789abc",
            "revision": 1,
            "approved_test_vm": True,
        }

        self.token = self.auth.issue(self.device)

        app = create_receiver_app(
            self.store,
            self.auth,
            lambda device_id: (
                self.device
                if device_id == self.device["id"]
                else None
            ),
        )

        self.client = TestClient(app)

        output = BytesIO()

        Image.new(
            "RGB",
            (640, 360),
            color="blue",
        ).save(output, format="JPEG")

        self.jpeg = output.getvalue()

        self.headers = {
            "Authorization": f"Bearer {self.token}",
            "X-Device-UUID": self.device["device_uuid"],
            "X-Device-Revision": "1",
            "Content-Type": "image/jpeg",
        }

        self.path = "/frame/test-pc-01"

    def send(self, data=None):
        return self.client.post(
            self.path,
            headers=self.headers,
            content=self.jpeg if data is None else data,
        )

    def test_valid_frame(self):
        result = self.send()

        self.assertEqual(result.status_code, 200)
        self.assertEqual(
            result.json()["status"],
            "received",
        )
        self.assertEqual(
            self.store.image(self.device),
            self.jpeg,
        )

    def test_invalid_token(self):
        self.headers["Authorization"] = "Bearer invalid"
        self.assertEqual(self.send().status_code, 403)

    def test_missing_token(self):
        self.headers.pop("Authorization")
        self.assertEqual(self.send().status_code, 403)

    def test_wrong_uuid(self):
        self.headers["X-Device-UUID"] = "wrong"
        self.assertEqual(self.send().status_code, 403)

    def test_wrong_revision(self):
        self.headers["X-Device-Revision"] = "2"
        self.assertEqual(self.send().status_code, 403)

    def test_revoked_token(self):
        self.auth.revoke(self.device["id"])
        self.assertEqual(self.send().status_code, 403)

    def test_unapproved_device(self):
        self.device["approved_test_vm"] = False
        self.assertEqual(self.send().status_code, 403)

    def test_invalid_jpeg(self):
        self.assertEqual(
            self.send(b"invalid-image").status_code,
            400,
        )

    def test_oversized_frame(self):
        self.assertEqual(
            self.send(b"x" * 300001).status_code,
            413,
        )

    def test_invalid_content_type(self):
        self.headers["Content-Type"] = "text/plain"
        self.assertEqual(self.send().status_code, 415)

    def test_unknown_device(self):
        self.path = "/frame/unknown"
        self.assertEqual(self.send().status_code, 403)

    def test_disabled_receiver(self):
        client = TestClient(create_receiver_app())

        result = client.post(
            self.path,
            headers=self.headers,
            content=self.jpeg,
        )

        self.assertEqual(result.status_code, 503)


if __name__ == "__main__":
    unittest.main()
