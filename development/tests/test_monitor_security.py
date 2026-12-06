"""Security tests for InstallONE monitoring."""

import unittest

from io import BytesIO
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from installone.monitor_api import MonitoringManager
from installone.monitor_receiver import create_receiver_app


class MonitorSecurityTests(unittest.TestCase):

    def setUp(self):
        self.manager = MonitoringManager()

        self.device = {
            "id": "test-pc-01",
            "lab_id": "test-lab",
            "device_uuid": "12345678-1234-4321-8765-123456789012",
            "revision": 1,
            "host": "192.168.120.128",
            "approved_test_vm": True,
        }

        self.token = self.manager.issue(self.device)

        output = BytesIO()

        Image.new(
            "RGB", (640, 360), "blue"
        ).save(output, format="JPEG")

        self.jpeg = output.getvalue()

        self.app = create_receiver_app(
            self.manager.store,
            self.manager.auth,
            lambda device_id: (
                self.device
                if device_id == self.device["id"]
                else None
            ),
            shared_lock=self.manager.lock,
            enforce_source_ip=True,
        )

        self.headers = {
            "Authorization": f"Bearer {self.token}",
            "X-Device-UUID": self.device["device_uuid"],
            "X-Device-Revision": "1",
            "Content-Type": "image/jpeg",
        }

    def send_frame(self, ip="192.168.120.128"):
        with TestClient(
            self.app,
            client=(ip, 50000),
        ) as client:
            return client.post(
                "/frame/test-pc-01",
                headers=self.headers,
                content=self.jpeg,
            )

    def test_registered_ip_allowed(self):
        response = self.send_frame()

        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(
            self.manager.image(self.device)
        )

    def test_wrong_ip_rejected(self):
        response = self.send_frame(
            "192.168.120.129"
        )

        self.assertEqual(response.status_code, 403)

    def test_stop_removes_frame(self):
        self.assertEqual(
            self.send_frame().status_code, 200
        )

        self.manager.stop(self.device["id"])

        self.assertIsNone(
            self.manager.image(self.device)
        )

        self.assertEqual(
            self.send_frame().status_code, 403
        )

    def test_token_reissue_invalidates_old_token(self):
        new_token = self.manager.issue(self.device)

        self.assertNotEqual(self.token, new_token)

        self.assertEqual(
            self.send_frame().status_code, 403
        )

    def test_expired_token_removes_frame(self):
        self.assertEqual(
            self.send_frame().status_code, 200
        )

        with patch(
            "installone.monitor_auth.monotonic",
            return_value=float("inf"),
        ):
            self.manager.reconcile([self.device])

            self.assertIsNone(
                self.manager.image(self.device)
            )

            self.assertEqual(
                self.send_frame().status_code, 403
            )

    def test_changed_revision_rejected(self):
        self.device["revision"] = 2

        self.assertEqual(
            self.send_frame().status_code, 403
        )

    def test_approval_removed(self):
        self.assertEqual(
            self.send_frame().status_code, 200
        )

        self.device["approved_test_vm"] = False

        self.manager.reconcile([self.device])

        self.assertIsNone(
            self.manager.image(self.device)
        )

        self.assertEqual(
            self.send_frame().status_code, 403
        )

    def test_clear_all_sessions(self):
        self.assertEqual(
            self.send_frame().status_code, 200
        )

        self.manager.clear()

        self.assertIsNone(
            self.manager.image(self.device)
        )

        self.assertEqual(
            self.send_frame().status_code, 403
        )


if __name__ == "__main__":
    unittest.main()