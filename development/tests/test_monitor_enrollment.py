import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
)
from installone.monitor_identity import public_identity
from installone.onboarding import Enrollment
from installone.models import Device


class MonitorEnrollmentTests(unittest.TestCase):

    def test_public_key_is_optional(self):
        field = Enrollment.model_fields["monitor_public_key"]

        self.assertFalse(field.is_required())
        self.assertIsNone(field.default)

    def test_public_key_not_in_normal_device_model(self):
        self.assertNotIn(
            "monitor_public_key",
            Device.model_fields,
        )

    def test_public_key_format(self):
        key = Ed25519PrivateKey.generate()
        public = public_identity(key)

        self.assertEqual(len(public), 44)
        self.assertTrue(public.endswith("="))

    def test_private_key_not_in_enrollment_model(self):
        self.assertNotIn(
            "monitor_private_key",
            Enrollment.model_fields,
        )

    def test_token_not_in_enrollment_model(self):
        self.assertNotIn(
            "monitor_token",
            Enrollment.model_fields,
        )


if __name__ == "__main__":
    unittest.main()
