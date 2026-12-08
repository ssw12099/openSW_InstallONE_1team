
"""Unit tests for InstallONE monitoring frame storage."""

import unittest
from io import BytesIO
from unittest.mock import patch

from PIL import Image

from installone.monitoring import MonitoringStore


class MonitoringTests(unittest.TestCase):

    def setUp(self):
        self.store = MonitoringStore()

        self.device = {
            "id": "test-pc-01",
            "device_uuid": "12345678-1234-1234-1234-123456789abc",
            "revision": 1,
            "approved_test_vm": True,
        }

        output = BytesIO()

        Image.new(
            "RGB",
            (640, 360),
            color="blue",
        ).save(output, format="JPEG")

        self.jpeg = output.getvalue()

    def put_frame(self):
        return self.store.put(
            self.device,
            self.device["device_uuid"],
            self.device["revision"],
            self.jpeg,
        )

    def test_initial_disconnected(self):
        result = self.store.status(self.device)

        self.assertEqual(result["status"], "disconnected")
        self.assertFalse(result["has_frame"])

    def test_receive_valid_frame(self):
        self.put_frame()

        result = self.store.status(self.device)

        self.assertEqual(result["status"], "connected")
        self.assertTrue(result["has_frame"])
        self.assertIsNotNone(result["captured_at"])
        self.assertEqual(
            self.store.image(self.device),
            self.jpeg,
        )

    def test_wrong_uuid(self):
        with self.assertRaises(PermissionError):
            self.store.put(
                self.device,
                "wrong-uuid",
                1,
                self.jpeg,
            )

    def test_wrong_revision(self):
        with self.assertRaises(PermissionError):
            self.store.put(
                self.device,
                self.device["device_uuid"],
                2,
                self.jpeg,
            )

    def test_unapproved_device(self):
        self.device["approved_test_vm"] = False

        with self.assertRaises(PermissionError):
            self.put_frame()

        self.assertEqual(
            self.store.status(self.device)["status"],
            "unauthorized",
        )

    def test_invalid_image(self):
        with self.assertRaises(ValueError):
            self.store.put(
                self.device,
                self.device["device_uuid"],
                1,
                b"not-a-jpeg",
            )

    def test_oversized_image(self):
        with self.assertRaises(ValueError):
            self.store.put(
                self.device,
                self.device["device_uuid"],
                1,
                b"x" * 300001,
            )

    def test_rate_limit(self):
        with patch(
            "installone.monitoring.monotonic",
            return_value=100,
        ):
            self.put_frame()

            with self.assertRaises(ValueError):
                self.put_frame()

    def test_disconnected_keeps_last_frame(self):
        with patch(
            "installone.monitoring.monotonic",
            return_value=100,
        ):
            self.put_frame()

        with patch(
            "installone.monitoring.monotonic",
            return_value=109,
        ):
            result = self.store.status(self.device)

            self.assertEqual(result["status"], "disconnected")
            self.assertTrue(result["has_frame"])
            self.assertEqual(
                self.store.image(self.device),
                self.jpeg,
            )

    def test_expired_frame_removed(self):
        with patch(
            "installone.monitoring.monotonic",
            return_value=100,
        ):
            self.put_frame()

        with patch(
            "installone.monitoring.monotonic",
            return_value=161,
        ):
            self.assertIsNone(self.store.image(self.device))
            self.assertFalse(
                self.store.status(self.device)["has_frame"]
            )

    def test_replaced_device(self):
        self.put_frame()

        self.device["revision"] = 2

        self.assertIsNone(self.store.image(self.device))

    def test_removed_device(self):
        self.put_frame()

        self.store.reconcile([])

        self.assertIsNone(self.store.image(self.device))

    def test_clear_frames(self):
        self.put_frame()

        self.store.clear()

        self.assertIsNone(self.store.image(self.device))


if __name__ == "__main__":
    unittest.main()
