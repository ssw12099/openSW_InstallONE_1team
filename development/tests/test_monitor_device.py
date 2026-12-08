import json
import unittest

from pathlib import Path
from tempfile import TemporaryDirectory

from installone.monitor_device import load_device_uuid


class MonitorDeviceTests(unittest.TestCase):

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.folder = Path(self.temp.name)
        identity = self.folder / "identity"
        identity.mkdir()

        self.path = identity / "device.json"
        self.uuid = "cb1b4d56-d242-cf86-9a80-887f78314ca9"

    def write(self, data):
        self.path.write_text(
            json.dumps(data),
            encoding="utf-8",
        )

    def test_valid_uuid(self):
        self.write({"device_uuid": self.uuid})

        self.assertEqual(
            load_device_uuid(self.folder),
            self.uuid,
        )

    def test_uppercase_uuid(self):
        self.write({"device_uuid": self.uuid.upper()})

        self.assertEqual(
            load_device_uuid(self.folder),
            self.uuid,
        )

    def test_missing_configuration(self):
        with self.assertRaises(ValueError):
            load_device_uuid(self.folder)

    def test_invalid_uuid(self):
        self.write({"device_uuid": "invalid"})

        with self.assertRaises(ValueError):
            load_device_uuid(self.folder)

    def test_zero_uuid(self):
        self.write({
            "device_uuid":
                "00000000-0000-0000-0000-000000000000"
        })

        with self.assertRaises(ValueError):
            load_device_uuid(self.folder)

    def test_extra_secret_rejected(self):
        self.write({
            "device_uuid": self.uuid,
            "token": "test-token",
        })

        with self.assertRaises(ValueError):
            load_device_uuid(self.folder)


if __name__ == "__main__":
    unittest.main()