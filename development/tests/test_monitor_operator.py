"""Tests for monitoring sessions bound to operator authentication."""

import tempfile
import unittest

from pathlib import Path
from io import BytesIO
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from installone.security import OperatorAuth, operator_path
from installone.monitor_api import (
    MonitoringManager,
    create_monitor_router,
)
from installone.monitor_receiver import create_receiver_app


PASSWORD = "monitor-operator-test-password"


class MonitorOperatorTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

        root = Path(self.tmp.name)

        self.operator = OperatorAuth(
            operator_path(root / "db", "mock")
        )

        self.operator.configure(PASSWORD)

        self.session = self.operator.login(PASSWORD)

        self.operator_key = self.operator.session_key(
            self.session
        )

        self.manager = MonitoringManager(
            operator_validator=self.operator.authenticated_key
        )

        self.device = {
            "id": "test-pc-01",
            "lab_id": "test-lab",
            "device_uuid": "12345678-1234-4321-8765-123456789012",
            "revision": 1,
            "host": "192.168.120.128",
            "approved_test_vm": True,
        }

        self.devices = [self.device]

        app = FastAPI()

        app.include_router(
            create_monitor_router(
                self.manager,
                lambda: self.devices,
                enabled=True,
                authorize=lambda request:
                    self.operator.authenticated(
                        request.cookies.get(
                            self.operator.COOKIE
                        )
                    ),
                operator_key_for=lambda request:
                    self.operator.session_key(
                        request.cookies.get(
                            self.operator.COOKIE, ""
                        )
                    ),
            )
        )

        self.client = TestClient(app)
        self.addCleanup(self.client.close)

        self.client.cookies.set(
            self.operator.COOKIE,
            self.session,
        )

        self.receiver = TestClient(
            create_receiver_app(
                self.manager.store,
                self.manager.auth,
                lambda device_id: (
                    self.device
                    if device_id == self.device["id"]
                    else None
                ),
                shared_lock=self.manager.lock,
            )
        )

        self.addCleanup(self.receiver.close)

        output = BytesIO()

        Image.new(
            "RGB", (640, 360), "blue"
        ).save(output, format="JPEG")

        self.jpeg = output.getvalue()

    def start(self):
        return self.client.post(
            "/api/monitoring/start/test-pc-01",
            json={"approved": True},
        )

    def issue(self):
        response = self.start()

        self.assertEqual(response.status_code, 200)

        return response.json()["token"]

    def send_frame(self, token):
        return self.receiver.post(
            "/frame/test-pc-01",
            headers={
                "Authorization": f"Bearer {token}",
                "X-Device-UUID": self.device["device_uuid"],
                "X-Device-Revision": "1",
                "Content-Type": "image/jpeg",
            },
            content=self.jpeg,
        )

    def test_valid_operator_session(self):
        token = self.issue()

        self.assertEqual(
            self.send_frame(token).status_code,
            200,
        )

    def test_operator_hash_is_valid(self):
        self.assertTrue(
            self.operator.authenticated_key(
                self.operator_key
            )
        )

        self.assertNotEqual(
            self.operator_key,
            self.session,
        )

        self.assertEqual(
            len(self.operator_key), 64
        )

    def test_invalid_operator_hash_rejected(self):
        for value in (
            None,
            "",
            "x" * 64,
            "0" * 64,
            self.session,
        ):
            with self.subTest(value_type=type(value)):
                self.assertFalse(
                    self.operator.authenticated_key(value)
                )

    def test_missing_operator_binding_rejected(self):
        with self.assertRaises(PermissionError):
            self.manager.issue(self.device)

    def test_operator_expiry_blocks_frames(self):
        token = self.issue()

        self.assertEqual(
            self.send_frame(token).status_code,
            200,
        )

        with patch(
            "installone.security.time",
            return_value=10**15,
        ):
            self.assertEqual(
                self.send_frame(token).status_code,
                403,
            )

            self.manager.reconcile(self.devices)

            self.assertIsNone(
                self.manager.image(self.device)
            )

            self.assertFalse(
                self.manager.auth.active(self.device)
            )

    def test_operator_logout_blocks_frames(self):
        token = self.issue()

        self.assertEqual(
            self.send_frame(token).status_code,
            200,
        )

        self.operator.logout(self.session)

        self.assertEqual(
            self.send_frame(token).status_code,
            403,
        )

        self.manager.reconcile(self.devices)

        self.assertIsNone(
            self.manager.image(self.device)
        )

    def test_password_change_blocks_frames(self):
        token = self.issue()

        self.assertEqual(
            self.send_frame(token).status_code,
            200,
        )

        self.operator.configure(
            PASSWORD + "-changed"
        )

        self.assertEqual(
            self.send_frame(token).status_code,
            403,
        )

        self.manager.reconcile(self.devices)

        self.assertIsNone(
            self.manager.image(self.device)
        )

    def test_expired_operator_cannot_issue_token(self):
        with patch(
            "installone.security.time",
            return_value=10**15,
        ):
            self.assertEqual(
                self.start().status_code,
                401,
            )

    def test_new_login_does_not_restore_old_token(self):
        old_token = self.issue()

        self.operator.logout(self.session)

        new_session = self.operator.login(PASSWORD)

        self.client.cookies.set(
            self.operator.COOKIE,
            new_session,
        )

        self.assertEqual(
            self.send_frame(old_token).status_code,
            403,
        )

        new_token = self.issue()

        self.assertNotEqual(old_token, new_token)

        self.assertEqual(
            self.send_frame(new_token).status_code,
            200,
        )

    def test_validator_failure_blocks_frames(self):
        token = self.issue()

        with patch.object(
            self.manager.auth,
            "_operator_validator",
            side_effect=RuntimeError("Database unavailable"),
        ):
            self.assertEqual(
                self.send_frame(token).status_code,
                403,
            )

            self.assertFalse(
                self.manager.auth.active(self.device)
            )


if __name__ == "__main__":
    unittest.main()