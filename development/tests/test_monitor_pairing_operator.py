import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
)

from installone.monitor_pairing import MonitorPairing


class MonitorPairingOperatorTests(unittest.TestCase):

    def setUp(self):
        self.sessions = {"operator-a"}

        self.pairing = MonitorPairing(
            operator_validator=lambda key: (
                key in self.sessions
            )
        )

        self.device = {
            "id": "pc01",
            "device_uuid": "test-device",
            "revision": 1,
            "approved_test_vm": True,
        }

        self.key = Ed25519PrivateKey.generate()
        self.public = (
            self.key.public_key().public_bytes_raw()
        )

    def issue(self):
        return self.pairing.issue(
            self.device,
            operator_key="operator-a",
        )

    def test_authenticated_operator(self):
        challenge = self.issue()

        self.assertEqual(
            challenge.operator_key,
            "operator-a",
        )

        self.assertTrue(
            self.pairing.verify(
                self.device,
                self.public,
                self.key.sign(challenge.payload()),
            )
        )

    def test_missing_operator_rejected(self):
        with self.assertRaises(PermissionError):
            self.pairing.issue(self.device)

    def test_invalid_operator_rejected(self):
        with self.assertRaises(PermissionError):
            self.pairing.issue(
                self.device,
                operator_key="invalid",
            )

    def test_logout_invalidates_challenge(self):
        challenge = self.issue()

        signature = self.key.sign(
            challenge.payload()
        )

        self.sessions.clear()

        self.assertFalse(
            self.pairing.verify(
                self.device,
                self.public,
                signature,
            )
        )

    def test_expired_session_cannot_issue(self):
        self.sessions.clear()

        with self.assertRaises(PermissionError):
            self.issue()

    def test_validator_failure_rejects_request(self):
        def broken_validator(key):
            raise RuntimeError("Session unavailable.")

        self.pairing.operator_validator = (
            broken_validator
        )

        with self.assertRaises(PermissionError):
            self.issue()


if __name__ == "__main__":
    unittest.main()
