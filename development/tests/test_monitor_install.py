import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from installone import monitor_install


class MonitorInstallTests(unittest.TestCase):

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.root = Path(self.temp.name)
        self.source = self.root / "package"
        self.source.mkdir()

        self.destination = self.root / "installed"
        self.host = "192.168.120.1"

        self.config = {
            "server_host": self.host,
            "server_port": 8766,
            "certificate": "monitor-cert.pem",
        }

        self.make_bundle()

        mock = patch.object(
            monitor_install.ssl,
            "create_default_context",
        )

        mock.start()
        self.addCleanup(mock.stop)

    def make_bundle(self):
        (self.source / monitor_install.FILES[0]).write_bytes(
            b"MZ-test-executable"
        )

        (self.source / "monitor-config.json").write_text(
            json.dumps(self.config),
            encoding="utf-8",
        )

        (self.source / "monitor-cert.pem").write_bytes(
            b"test-public-cert"
        )

    def install(self):
        return monitor_install.install_monitor_agent(
            self.source,
            self.host,
            destination=self.destination,
        )

    def test_install_complete_bundle(self):
        agent = self.install()

        self.assertTrue(agent.is_file())

        self.assertEqual(
            {p.name for p in self.destination.iterdir()},
            set(monitor_install.FILES),
        )

    def test_existing_installation_not_overwritten(self):
        agent = self.install()
        original = agent.read_bytes()

        with self.assertRaises(FileExistsError):
            self.install()

        self.assertEqual(
            agent.read_bytes(), original
        )

    def test_wrong_controller_rejected(self):
        self.config["server_host"] = "192.168.56.1"
        self.make_bundle()

        with self.assertRaises(ValueError):
            self.install()

        self.assertFalse(self.destination.exists())

    def test_missing_file_rejected(self):
        (self.source / "monitor-cert.pem").unlink()

        with self.assertRaises(ValueError):
            self.install()

    def test_invalid_executable_rejected(self):
        (self.source / monitor_install.FILES[0]).write_bytes(
            b"invalid"
        )

        with self.assertRaises(ValueError):
            self.install()

    def test_legacy_package_without_monitoring(self):
        for name in monitor_install.FILES:
            (self.source / name).unlink()

        self.assertIsNone(self.install())
        self.assertFalse(self.destination.exists())

    def test_private_files_not_copied(self):
        (self.source / "monitor-key.pem").write_bytes(
            b"private-test-data"
        )

        self.install()

        self.assertFalse(
            (self.destination / "monitor-key.pem").exists()
        )


    def test_existing_agent_detected_without_overwrite(self):
        agent = self.install()
        identity = agent.parent / "identity"
        identity.mkdir()
        key = identity / "monitor-identity.key"
        key.write_bytes(b"a" * 32)
        (identity / "device.json").write_text(json.dumps({"device_uuid": str(uuid4())}))
        self.assertEqual(monitor_install.find_installed_agent(self.host, destination=self.destination), agent)
        self.assertEqual(key.read_bytes(), b"a" * 32)

    def test_missing_installation(self):
        self.assertIsNone(monitor_install.find_installed_agent(self.host, destination=self.destination))

    def test_incomplete_identity_rejected(self):
        self.install()
        with self.assertRaises(ValueError):
            monitor_install.find_installed_agent(self.host, destination=self.destination)

    def test_shortcut_uses_installed_agent(self):
        agent = self.install()
        with patch.dict(monitor_install.os.environ, {"WINDIR": "C:/Windows"}), patch.object(monitor_install.subprocess, "run") as run:
            monitor_install.create_monitor_shortcut(agent)
        self.assertEqual(run.call_args.kwargs["env"]["INSTALLONE_SHORTCUT_TARGET"], str(agent.resolve()))
        self.assertTrue(run.call_args.kwargs["check"])
        self.assertIn("InstallONE Monitor.lnk", run.call_args.args[0][-1])


if __name__ == "__main__":
    unittest.main()
