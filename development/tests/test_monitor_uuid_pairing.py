import base64
import unittest

from fastapi.testclient import TestClient
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
)

from installone.monitor_api import MonitoringManager
from installone.monitor_receiver import create_receiver_app


class MonitorUUIDPairingTests(unittest.TestCase):

    def setUp(self):
        self.manager = MonitoringManager(
            operator_validator=lambda key: key == "operator-a"
        )

        self.key = Ed25519PrivateKey.generate()
        self.uuid = "cb1b4d56-d242-cf86-9a80-887f78314ca9"

        self.device = {
            "id": "pc01",
            "device_uuid": self.uuid,
            "revision": 1,
            "approved_test_vm": True,
            "host": "192.168.120.128",
            "monitor_public_key": base64.b64encode(
                self.key.public_key().public_bytes_raw()
            ).decode("ascii"),
        }

        app = create_receiver_app(
            self.manager.store,
            self.manager.auth,
            lambda value: (
                self.device if value == "pc01" else None
            ),
            shared_lock=self.manager.lock,
            monitor_manager=self.manager,
            uuid_lookup=lambda value: (
                self.device if value == self.uuid else None
            ),
        )

        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def request_pairing(self):
        self.manager.request_pairing(
            self.device,
            operator_key="operator-a",
        )

    def test_uuid_lookup(self):
        self.request_pairing()

        response = self.client.get(
            f"/pairing/{self.uuid}"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["device_id"], "pc01")
        self.assertEqual(response.json()["revision"], 1)

    def test_uuid_automatic_authentication(self):
        self.request_pairing()

        response = self.client.get(
            f"/pairing/{self.uuid}"
        )

        self.assertEqual(response.status_code, 200)

        payload = base64.b64decode(
            response.json()["payload"]
        )

        signature = base64.b64encode(
            self.key.sign(payload)
        ).decode("ascii")

        response = self.client.post(
            f"/pairing/{self.uuid}",
            json={
                "approved": True,
                "signature": signature,
            },
        )

        self.assertEqual(response.status_code, 200)

        result = response.json()

        self.assertEqual(result["device_id"], "pc01")
        self.assertEqual(result["device_uuid"], self.uuid)

        self.assertTrue(
            self.manager.auth.verify(
                self.device,
                result["token"],
            )
        )

    def test_unknown_uuid_rejected(self):
        response = self.client.get(
            "/pairing/11111111-1111-1111-1111-111111111111"
        )

        self.assertEqual(response.status_code, 403)

    def test_no_operator_request(self):
        response = self.client.get(
            f"/pairing/{self.uuid}"
        )

        self.assertEqual(response.status_code, 404)

    def test_existing_device_id_still_works(self):
        self.request_pairing()

        response = self.client.get("/pairing/pc01")

        self.assertEqual(response.status_code, 200)

    def test_unapproved_device_rejected(self):
        self.request_pairing()
        self.device["approved_test_vm"] = False

        response = self.client.get(
            f"/pairing/{self.uuid}"
        )

        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()