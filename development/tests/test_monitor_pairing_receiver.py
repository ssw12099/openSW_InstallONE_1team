import base64
import unittest

from fastapi.testclient import TestClient
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
)

from installone.monitor_api import MonitoringManager
from installone.monitor_receiver import create_receiver_app


class PairingReceiverTests(unittest.TestCase):

    def setUp(self):
        self.sessions = {"operator-a"}

        self.manager = MonitoringManager(
            operator_validator=lambda key: (
                key in self.sessions
            )
        )

        self.key = Ed25519PrivateKey.generate()

        self.device = {
            "id": "pc01",
            "device_uuid": "cb1b4d56-d242-cf86-9a80-887f78314ca9",
            "revision": 1,
            "approved_test_vm": True,
            "host": "192.168.120.128",
            "monitor_public_key": base64.b64encode(
                self.key.public_key().public_bytes_raw()
            ).decode("ascii"),
        }

        self.app = create_receiver_app(
            self.manager.store,
            self.manager.auth,
            lambda device_id: (
                self.device if device_id == "pc01" else None
            ),
            shared_lock=self.manager.lock,
            monitor_manager=self.manager,
        )

        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def request(self):
        self.manager.request_pairing(
            self.device,
            operator_key="operator-a",
        )

    def signed_body(self):
        response = self.client.get("/pairing/pc01")
        self.assertEqual(response.status_code, 200)

        payload = base64.b64decode(
            response.json()["payload"]
        )

        return {
            "approved": True,
            "signature": base64.b64encode(
                self.key.sign(payload)
            ).decode("ascii"),
        }

    def test_automatic_authentication(self):
        self.request()

        response = self.client.post(
            "/pairing/pc01",
            json=self.signed_body(),
        )

        self.assertEqual(response.status_code, 200)

        token = response.json()["token"]

        self.assertTrue(
            self.manager.auth.verify(self.device, token)
        )

        self.assertEqual(
            response.headers["cache-control"], "no-store"
        )

    def test_no_pending_request(self):
        response = self.client.get("/pairing/pc01")
        self.assertEqual(response.status_code, 404)

    def test_unknown_device(self):
        response = self.client.get("/pairing/unknown")
        self.assertEqual(response.status_code, 403)

    def test_consent_required(self):
        self.request()

        body = self.signed_body()
        body["approved"] = False

        response = self.client.post(
            "/pairing/pc01", json=body
        )

        self.assertEqual(response.status_code, 400)

    def test_replay_rejected(self):
        self.request()
        body = self.signed_body()

        first = self.client.post(
            "/pairing/pc01", json=body
        )

        second = self.client.post(
            "/pairing/pc01", json=body
        )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 403)

    def test_logout_rejected(self):
        self.request()
        body = self.signed_body()
        self.sessions.clear()

        response = self.client.post(
            "/pairing/pc01", json=body
        )

        self.assertEqual(response.status_code, 403)

    def test_wrong_signature(self):
        self.request()

        response = self.client.post(
            "/pairing/pc01",
            json={
                "approved": True,
                "signature": base64.b64encode(
                    bytes(64)
                ).decode("ascii"),
            },
        )

        self.assertEqual(response.status_code, 403)

    def test_oversized_request(self):
        response = self.client.post(
            "/pairing/pc01",
            content=b"x" * 2048,
        )

        self.assertEqual(response.status_code, 400)

    def test_unapproved_device(self):
        self.device["approved_test_vm"] = False

        response = self.client.get("/pairing/pc01")

        self.assertEqual(response.status_code, 403)

    def test_registration_changed(self):
        self.request()
        body = self.signed_body()

        self.device["revision"] += 1

        response = self.client.post(
            "/pairing/pc01", json=body
        )

        self.assertEqual(response.status_code, 403)

    def test_wrong_source_ip(self):
        self.request()

        app = create_receiver_app(
            self.manager.store,
            self.manager.auth,
            lambda device_id: self.device,
            shared_lock=self.manager.lock,
            enforce_source_ip=True,
            monitor_manager=self.manager,
        )

        with TestClient(app) as client:
            response = client.get("/pairing/pc01")

        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
