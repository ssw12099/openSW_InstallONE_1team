import base64
import unittest

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PublicKey,
)

from installone import monitor_identity
from installone.monitor_pairing import MonitorPairing


class MonitorIdentityTests(unittest.TestCase):

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.folder = Path(self.temp.name) / "identity"

        def private_folder(path):
            path.mkdir(parents=True, exist_ok=True)
            return path

        for name, options in (
            ("private_directory", {"side_effect": private_folder}),
            ("protect_tree", {"return_value": None}),
        ):
            mock = patch.object(
                monitor_identity, name, **options
            )
            mock.start()
            self.addCleanup(mock.stop)

    def test_create_identity(self):
        key = monitor_identity.create_identity(self.folder)

        self.assertTrue(
            (self.folder / monitor_identity.KEY_NAME).is_file()
        )

        self.assertEqual(
            len(key.private_bytes_raw()), 32
        )

    def test_existing_identity_reused(self):
        first = monitor_identity.create_identity(self.folder)
        second = monitor_identity.create_identity(self.folder)

        self.assertEqual(
            first.private_bytes_raw(),
            second.private_bytes_raw(),
        )

    def test_different_devices_have_different_keys(self):
        first = monitor_identity.create_identity(self.folder)

        second = monitor_identity.create_identity(
            self.folder.parent / "other"
        )

        self.assertNotEqual(
            monitor_identity.public_identity(first),
            monitor_identity.public_identity(second),
        )

    def test_public_identity_contains_only_public_key(self):
        key = monitor_identity.create_identity(self.folder)

        public = base64.b64decode(
            monitor_identity.public_identity(key)
        )

        self.assertEqual(len(public), 32)
        self.assertNotEqual(public, key.private_bytes_raw())

    def test_invalid_key_rejected(self):
        monitor_identity.create_identity(self.folder)

        path = self.folder / monitor_identity.KEY_NAME
        path.write_bytes(b"invalid")

        with self.assertRaises(ValueError):
            monitor_identity.load_identity(self.folder)

    def test_challenge_signature(self):
        key = monitor_identity.create_identity(self.folder)

        payload = b"InstallONE-Monitor-v1|test"

        signature = base64.b64decode(
            monitor_identity.sign_challenge(key, payload)
        )

        public = base64.b64decode(
            monitor_identity.public_identity(key)
        )

        Ed25519PublicKey.from_public_bytes(public).verify(
            signature, payload
        )

    def test_unrelated_payload_rejected(self):
        key = monitor_identity.create_identity(self.folder)

        with self.assertRaises(ValueError):
            monitor_identity.sign_challenge(
                key, b"unrelated request"
            )

    def test_pairing_integration(self):
        key = monitor_identity.create_identity(self.folder)

        device = {
            "id": "pc01",
            "device_uuid": "test-device",
            "revision": 1,
            "approved_test_vm": True,
        }

        pairing = MonitorPairing()
        challenge = pairing.issue(device)

        public = base64.b64decode(
            monitor_identity.public_identity(key)
        )

        signature = base64.b64decode(
            monitor_identity.sign_challenge(
                key, challenge.payload()
            )
        )

        self.assertTrue(
            pairing.verify(device, public, signature)
        )

        self.assertFalse(
            pairing.verify(device, public, signature)
        )


if __name__ == "__main__":
    unittest.main()
