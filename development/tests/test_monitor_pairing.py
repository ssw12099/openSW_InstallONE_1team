import unittest

from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
)
from installone.monitor_pairing import MonitorPairing


class MonitorPairingTests(unittest.TestCase):

    def setUp(self):
        self.pairing = MonitorPairing()

        self.device = {
            "id": "pc01",
            "device_uuid": "cb1b4d56-d242-cf86-9a80-887f78314ca9",
            "revision": 1,
            "approved_test_vm": True,
        }

        self.key = Ed25519PrivateKey.generate()
        self.public = self.key.public_key().public_bytes_raw()

    def signature(self):
        challenge = self.pairing.issue(self.device)
        return self.key.sign(challenge.payload())

    def test_valid_signature(self):
        signature = self.signature()

        self.assertTrue(self.pairing.verify(
            self.device, self.public, signature
        ))

    def test_replay_rejected(self):
        signature = self.signature()

        self.assertTrue(self.pairing.verify(
            self.device, self.public, signature
        ))

        self.assertFalse(self.pairing.verify(
            self.device, self.public, signature
        ))

    def test_wrong_key_rejected(self):
        signature = self.signature()

        other = Ed25519PrivateKey.generate()
        public = other.public_key().public_bytes_raw()

        self.assertFalse(self.pairing.verify(
            self.device, public, signature
        ))

    def test_wrong_revision_rejected(self):
        signature = self.signature()
        self.device["revision"] = 2

        self.assertFalse(self.pairing.verify(
            self.device, self.public, signature
        ))

    def test_wrong_uuid_rejected(self):
        signature = self.signature()
        self.device["device_uuid"] = "different"

        self.assertFalse(self.pairing.verify(
            self.device, self.public, signature
        ))

    def test_unapproved_device_rejected(self):
        self.device["approved_test_vm"] = False

        with self.assertRaises(PermissionError):
            self.pairing.issue(self.device)

    def test_expired_challenge_rejected(self):
        with patch(
            "installone.monitor_pairing.time.monotonic",
            return_value=100,
        ):
            signature = self.signature()

        with patch(
            "installone.monitor_pairing.time.monotonic",
            return_value=161,
        ):
            self.assertFalse(self.pairing.verify(
                self.device, self.public, signature
            ))

    def test_revoked_challenge_rejected(self):
        signature = self.signature()
        self.pairing.revoke(self.device["id"])

        self.assertFalse(self.pairing.verify(
            self.device, self.public, signature
        ))

    def test_new_challenge_invalidates_previous(self):
        signature = self.signature()
        self.pairing.issue(self.device)

        self.assertFalse(self.pairing.verify(
            self.device, self.public, signature
        ))

    def test_clear_invalidates_challenges(self):
        signature = self.signature()
        self.pairing.clear()

        self.assertFalse(self.pairing.verify(
            self.device, self.public, signature
        ))


if __name__ == "__main__":
    unittest.main()
