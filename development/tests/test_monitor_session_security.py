import base64
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
)

from installone.monitor_api import (
    MonitoringManager,
    create_monitor_router,
)
from installone.monitor_receiver import create_receiver_app


class MonitorSessionSecurityTests(unittest.TestCase):

    def setUp(self):
        self.manager = MonitoringManager(
            operator_validator=lambda key: key == "operator-a"
        )

        self.key = Ed25519PrivateKey.generate()

        self.device = {
            "id": "pc01",
            "device_uuid": "cb1b4d56-d242-cf86-9a80-887f78314ca9",
            "revision": 1,
            "approved_test_vm": True,
            "host": "192.168.120.128",
            "monitor_public_key": self.public_key(self.key),
        }

        app = create_receiver_app(
            self.manager.store,
            self.manager.auth,
            lambda value: (
                self.device if value == "pc01" else None
            ),
            shared_lock=self.manager.lock,
            monitor_manager=self.manager,
        )

        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    @staticmethod
    def public_key(key):
        return base64.b64encode(
            key.public_key().public_bytes_raw()
        ).decode("ascii")

    def issue(self):
        return self.manager.issue(
            self.device,
            operator_key="operator-a",
        )

    def headers(self, token):
        return {
            "Authorization": f"Bearer {token}",
            "X-Device-UUID": self.device["device_uuid"],
            "X-Device-Revision": str(
                self.device["revision"]
            ),
        }

    def test_agent_stop_revokes_token(self):
        token = self.issue()

        response = self.client.post(
            "/session/pc01/stop",
            headers=self.headers(token),
        )

        self.assertEqual(response.status_code, 200)

        self.assertFalse(
            self.manager.auth.verify(self.device, token)
        )

    def test_invalid_token_cannot_stop(self):
        token = self.issue()

        response = self.client.post(
            "/session/pc01/stop",
            headers=self.headers("invalid-token"),
        )

        self.assertEqual(response.status_code, 403)

        self.assertTrue(
            self.manager.auth.verify(self.device, token)
        )

    def test_old_token_cannot_stop_new_session(self):
        old_token = self.issue()
        new_token = self.issue()

        response = self.client.post(
            "/session/pc01/stop",
            headers=self.headers(old_token),
        )

        self.assertEqual(response.status_code, 403)

        self.assertTrue(
            self.manager.auth.verify(
                self.device, new_token
            )
        )

    def test_wrong_revision_cannot_stop(self):
        token = self.issue()

        headers = self.headers(token)
        headers["X-Device-Revision"] = "999"

        response = self.client.post(
            "/session/pc01/stop",
            headers=headers,
        )

        self.assertEqual(response.status_code, 403)

        self.assertTrue(
            self.manager.auth.verify(self.device, token)
        )

    def test_public_key_change_revokes_token(self):
        token = self.issue()

        self.device["monitor_public_key"] = (
            self.public_key(
                Ed25519PrivateKey.generate()
            )
        )

        self.assertFalse(
            self.manager.auth.verify(self.device, token)
        )

    def test_public_key_removal_revokes_token(self):
        token = self.issue()

        self.device.pop("monitor_public_key")

        self.assertFalse(
            self.manager.auth.verify(self.device, token)
        )

    def test_public_key_change_revokes_challenge(self):
        self.manager.request_pairing(
            self.device,
            operator_key="operator-a",
        )

        self.device["monitor_public_key"] = (
            self.public_key(
                Ed25519PrivateKey.generate()
            )
        )

        self.assertIsNone(
            self.manager.pending_challenge(self.device)
        )

    def test_manual_authentication_disabled(self):
        app = FastAPI()

        app.include_router(
            create_monitor_router(
                self.manager,
                lambda: [self.device],
                enabled=True,
                authorize=lambda request: True,
                operator_key_for=lambda request: "operator-a",
                allow_manual=False,
            )
        )

        with TestClient(app) as client:
            response = client.post(
                "/api/monitoring/start/pc01",
                json={"approved": True},
            )

        self.assertEqual(response.status_code, 403)

    def test_automatic_request_still_allowed(self):
        app = FastAPI()

        app.include_router(
            create_monitor_router(
                self.manager,
                lambda: [self.device],
                enabled=True,
                authorize=lambda request: True,
                operator_key_for=lambda request: "operator-a",
                allow_manual=False,
            )
        )

        with TestClient(app) as client:
            response = client.post(
                "/api/monitoring/pairing/pc01",
                json={"approved": True},
            )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("token", response.json())

        self.assertIsNotNone(
            self.manager.pending_challenge(self.device)
        )


if __name__ == "__main__":
    unittest.main()