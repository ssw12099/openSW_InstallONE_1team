import base64
import sys
import unittest

from pathlib import Path

from fastapi.testclient import TestClient
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
)

from installone.monitor_api import MonitoringManager
from installone.monitor_receiver import create_receiver_app

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "scripts"),
)

from monitor_agent_gui import authenticate


class MonitorAgentAutoTests(unittest.TestCase):

    def setUp(self):
        self.key = Ed25519PrivateKey.generate()

        self.manager = MonitoringManager(
            operator_validator=lambda key: key == "operator-a"
        )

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
            lambda value: None,
            shared_lock=self.manager.lock,
            monitor_manager=self.manager,
            uuid_lookup=lambda value: (
                self.device if value == self.uuid else None
            ),
        )

        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def request(self):
        self.manager.request_pairing(
            self.device,
            operator_key="operator-a",
        )

    def test_no_request(self):
        result = authenticate(
            self.client,
            "",
            self.uuid,
            self.key,
        )

        self.assertIsNone(result)

    def test_automatic_authentication(self):
        self.request()

        result = authenticate(
            self.client,
            "",
            self.uuid,
            self.key,
        )

        self.assertEqual(result["device_id"], "pc01")
        self.assertEqual(result["revision"], 1)

        self.assertTrue(
            self.manager.auth.verify(
                self.device,
                result["token"],
            )
        )

    def test_wrong_identity_rejected(self):
        self.request()

        with self.assertRaises(Exception):
            authenticate(
                self.client,
                "",
                self.uuid,
                Ed25519PrivateKey.generate(),
            )

    def test_request_consumed(self):
        self.request()

        authenticate(
            self.client,
            "",
            self.uuid,
            self.key,
        )

        result = authenticate(
            self.client,
            "",
            self.uuid,
            self.key,
        )

        self.assertIsNone(result)

    def test_stopped_session_rejected(self):
        self.request()

        result = authenticate(
            self.client,
            "",
            self.uuid,
            self.key,
        )

        self.manager.stop("pc01")

        self.assertFalse(
            self.manager.auth.verify(
                self.device,
                result["token"],
            )
        )


if __name__ == "__main__":
    unittest.main()