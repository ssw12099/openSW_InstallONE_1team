import io
import json
import unittest
import zipfile

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from installone import monitor_bundle


class MonitorBundleTests(unittest.TestCase):

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)

        self.agent = self.root / monitor_bundle.AGENT_NAME
        self.agent.write_bytes(b"test-executable")

        self.cert = self.root / "monitor-cert.pem"
        self.cert.write_bytes(b"test-public-certificate")

        patches = {
            "find_monitor_agent": self.agent,
            "ensure_monitor_certificate": self.cert,
            "validate_local_monitor_host": "192.168.56.1",
        }

        for name, value in patches.items():
            mock = patch.object(
                monitor_bundle,
                name,
                return_value=value,
            )
            mock.start()
            self.addCleanup(mock.stop)

    def test_bundle_contents(self):
        files = monitor_bundle.monitor_bundle_files(
            "192.168.56.1"
        )

        self.assertEqual(set(files), {
            "InstallONE-Monitor-Agent.exe",
            "monitor-config.json",
            "monitor-cert.pem",
        })

    def test_config_uses_selected_address(self):
        files = monitor_bundle.monitor_bundle_files(
            "192.168.56.1"
        )

        config = json.loads(
            files["monitor-config.json"]
        )

        self.assertEqual(
            config["server_host"], "192.168.56.1"
        )
        self.assertEqual(config["server_port"], 8766)

    def test_bundle_contains_no_token_or_private_key(self):
        files = monitor_bundle.monitor_bundle_files(
            "192.168.56.1"
        )

        config = json.loads(
            files["monitor-config.json"]
        )

        self.assertEqual(set(config), {
            "server_host",
            "server_port",
            "certificate",
        })

        self.assertNotIn("monitor-key.pem", files)

    def test_write_bundle_to_existing_zip(self):
        data = io.BytesIO()

        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("setup.json", "{}")

            monitor_bundle.write_monitor_bundle(
                archive, "192.168.56.1"
            )

        with zipfile.ZipFile(data) as archive:
            self.assertEqual(len(archive.namelist()), 4)
            self.assertIn("setup.json", archive.namelist())

    def test_duplicate_files_rejected(self):
        data = io.BytesIO()

        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("monitor-config.json", "{}")

            with self.assertRaises(ValueError):
                monitor_bundle.write_monitor_bundle(
                    archive, "192.168.56.1"
                )


if __name__ == "__main__":
    unittest.main()