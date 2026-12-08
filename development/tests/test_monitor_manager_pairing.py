import base64
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
)

from installone.monitor_api import MonitoringManager


class MonitorManagerPairingTests(unittest.TestCase):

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
            "monitor_public_key": base64.b64encode(
                self.key.public_key().public_bytes_raw()
            ).decode("ascii"),
        }

    def request(self):
        return self.manager.request_pairing(
            self.device,
            operator_key="operator-a",
        )

    def connect(self):
        challenge = self.request()

        return self.manager.complete_pairing(
            self.device,
            self.key.sign(challenge.payload()),
        )

    def test_automatic_token_issuance(self):
        token = self.connect()

        self.assertTrue(
            self.manager.auth.verify(
                self.device, token
            )
        )

    def test_replay_rejected(self):
        challenge = self.request()
        signature = self.key.sign(challenge.payload())

        self.manager.complete_pairing(
            self.device, signature
        )

        with self.assertRaises(PermissionError):
            self.manager.complete_pairing(
                self.device, signature
            )

    def test_unregistered_identity_rejected(self):
        self.device.pop("monitor_public_key")

        with self.assertRaises(PermissionError):
            self.request()

    def test_wrong_signature_rejected(self):
        challenge = self.request()

        other = Ed25519PrivateKey.generate()

        with self.assertRaises(PermissionError):
            self.manager.complete_pairing(
                self.device,
                other.sign(challenge.payload()),
            )

    def test_logout_before_authentication(self):
        challenge = self.request()
        self.sessions.clear()

        with self.assertRaises(PermissionError):
            self.manager.complete_pairing(
                self.device,
                self.key.sign(challenge.payload()),
            )

    def test_logout_after_authentication(self):
        token = self.connect()
        self.sessions.clear()

        self.assertFalse(
            self.manager.auth.verify(
                self.device, token
            )
        )

    def test_stop_revokes_pending_request(self):
        self.request()
        self.manager.stop(self.device["id"])

        self.assertIsNone(
            self.manager.pending_challenge(self.device)
        )

    def test_stop_revokes_token(self):
        token = self.connect()
        self.manager.stop(self.device["id"])

        self.assertFalse(
            self.manager.auth.verify(
                self.device, token
            )
        )

    def test_clear_revokes_pending_request(self):
        self.request()
        self.manager.clear()

        self.assertIsNone(
            self.manager.pending_challenge(self.device)
        )

    def test_registration_change_revokes_request(self):
        self.request()
        self.device["revision"] += 1

        self.manager.reconcile([self.device])

        self.assertIsNone(
            self.manager.pending_challenge(self.device)
        )

    def test_device_removal_revokes_request(self):
        self.request()
        self.manager.reconcile([])

        self.assertIsNone(
            self.manager.pending_challenge(self.device)
        )

    def test_new_request_revokes_previous_token(self):
        token = self.connect()
        self.request()

        self.assertFalse(
            self.manager.auth.verify(
                self.device, token
            )
        )


if __name__ == "__main__":
    unittest.main()
