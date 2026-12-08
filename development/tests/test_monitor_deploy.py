
"""Test monitoring deployment without modifying real credentials."""

import io
import tempfile
import unittest
import zipfile

from pathlib import Path
from unittest.mock import patch

from cryptography import x509

from installone import monitor_deploy
from installone import monitor_tls


class MonitorDeployTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name).resolve()

        self.tls = (
            self.root / "runtime" / "monitoring" / "tls" / "192.168.120.1"
        )

        self.cert = self.tls / "monitor-cert.pem"
        self.key = self.tls / "monitor-key.pem"

        self.scripts = self.root / "scripts"
        self.scripts.mkdir()

        for name in monitor_deploy.AGENT_FILES:
            (self.scripts / name).write_text(
                "# Test fixture\n",
                encoding="utf-8",
            )

        patches = (
            patch("installone.monitor_network.monitor_addresses", return_value=["192.168.120.1", "192.168.120.2"]),
            patch.object(monitor_deploy, "ROOT", self.root),
            patch.object(monitor_deploy, "ASSETS", self.root),
            patch.object(monitor_tls, "ROOT", self.root),
        )

        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def test_certificate_created_when_missing(self):
        result = monitor_deploy.ensure_monitor_certificate()

        self.assertEqual(result, self.cert)
        self.assertTrue(self.cert.is_file())
        self.assertTrue(self.key.is_file())

    def test_existing_certificate_is_reused(self):
        monitor_deploy.ensure_monitor_certificate()

        old_cert = self.cert.read_bytes()
        old_key = self.key.read_bytes()

        monitor_deploy.ensure_monitor_certificate()

        self.assertEqual(self.cert.read_bytes(), old_cert)
        self.assertEqual(self.key.read_bytes(), old_key)

    def test_unapproved_host_is_rejected(self):
        for host in (
            "127.0.0.1",
            "0.0.0.0",
            "192.168.1.1",
            "8.8.8.8",
        ):
            with self.subTest(host=host):
                with self.assertRaises(ValueError):
                    monitor_deploy.ensure_monitor_certificate(host)

        self.assertFalse(self.cert.exists())
        self.assertFalse(self.key.exists())

    def test_missing_private_key_is_not_recreated(self):
        monitor_deploy.ensure_monitor_certificate()

        old_cert = self.cert.read_bytes()
        self.key.unlink()

        with self.assertRaises(ValueError):
            monitor_deploy.ensure_monitor_certificate()

        self.assertFalse(self.key.exists())
        self.assertEqual(self.cert.read_bytes(), old_cert)

    def test_missing_certificate_is_not_recreated(self):
        monitor_deploy.ensure_monitor_certificate()

        old_key = self.key.read_bytes()
        self.cert.unlink()

        with self.assertRaises(ValueError):
            monitor_deploy.ensure_monitor_certificate()

        self.assertFalse(self.cert.exists())
        self.assertEqual(self.key.read_bytes(), old_key)

    def test_mismatched_private_key_is_rejected(self):
        monitor_deploy.ensure_monitor_certificate()

        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives import serialization

        other_key = rsa.generate_private_key(
            public_exponent=65537,
            key_size=2048,
        )

        self.key.write_bytes(
            other_key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.PKCS8,
                encryption_algorithm=serialization.NoEncryption(),
            )
        )

        with self.assertRaises(ValueError):
            monitor_deploy.ensure_monitor_certificate()

    def test_certificate_for_other_host_is_rejected(self):
        monitor_deploy.ensure_monitor_certificate()

        monitor_tls.create_monitor_certificate(
            "192.168.120.2"
        )

        other_cert, other_key = monitor_tls.monitor_tls_paths(
            "192.168.120.2", root=self.root
        )

        self.cert.write_bytes(other_cert.read_bytes())
        self.key.write_bytes(other_key.read_bytes())

        with self.assertRaises(ValueError):
            monitor_deploy.ensure_monitor_certificate()

    def test_certificate_validation_is_independent_of_host_network(self):
        with patch.object(
            monitor_deploy,
            "validate_local_monitor_host",
            side_effect=lambda host: host,
        ):
            first = monitor_deploy.ensure_monitor_certificate(
                "192.168.120.1"
            )
            second = monitor_deploy.ensure_monitor_certificate(
                "192.168.56.1"
            )

        self.assertNotEqual(first, second)
        self.assertTrue(first.is_file())
        self.assertTrue(second.is_file())
        self.assertNotEqual(
            first.read_bytes(),
            second.read_bytes(),
        )

    def test_invalid_certificate_is_rejected(self):
        monitor_deploy.ensure_monitor_certificate()

        self.cert.write_bytes(b"INVALID CERTIFICATE")

        with self.assertRaises(ValueError):
            monitor_deploy.ensure_monitor_certificate()

        self.assertEqual(
            self.cert.read_bytes(),
            b"INVALID CERTIFICATE",
        )

    def test_agent_zip_contains_only_allowed_files(self):
        data = monitor_deploy.build_monitor_agent_kit()

        expected = {
            "monitor_agent.py",
            "monitor_capture.py",
            "monitor-config.json",
            "monitor-cert.pem",
            "requirements.txt",
            "README.txt",
        }

        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(
                set(archive.namelist()),
                expected,
            )

            self.assertIsNone(archive.testzip())

            for name in archive.namelist():
                self.assertNotIn(
                    b"PRIVATE KEY-----",
                    archive.read(name),
                )

            certificate = x509.load_pem_x509_certificate(
                archive.read("monitor-cert.pem")
            )

            self.assertIsNotNone(certificate)

    def test_agent_zip_excludes_local_private_data(self):
        (self.root / ".env").write_text(
            "PRIVATE-API-KEY-FIXTURE",
            encoding="utf-8",
        )

        (self.scripts / "secret.txt").write_text(
            "PRIVATE-TOKEN-FIXTURE",
            encoding="utf-8",
        )

        data = monitor_deploy.build_monitor_agent_kit()

        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for name in archive.namelist():
                content = archive.read(name)

                self.assertNotIn(
                    b"PRIVATE-API-KEY-FIXTURE",
                    content,
                )

                self.assertNotIn(
                    b"PRIVATE-TOKEN-FIXTURE",
                    content,
                )

                self.assertNotIn(
                    b"PRIVATE KEY-----",
                    content,
                )

    def test_missing_agent_file_is_rejected(self):
        (self.scripts / "monitor_agent.py").unlink()

        with self.assertRaises(ValueError):
            monitor_deploy.build_monitor_agent_kit()

        self.assertFalse(self.cert.exists())
        self.assertFalse(self.key.exists())

    def test_agent_requirements_are_pinned(self):
        data = monitor_deploy.build_monitor_agent_kit()

        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            requirements = archive.read(
                "requirements.txt"
            ).decode("utf-8").splitlines()

        self.assertEqual(
            requirements,
            [
                "mss==10.2.0",
                "Pillow==13.0.0",
                "httpx==0.28.1",
            ],
        )


if __name__ == "__main__":
    unittest.main()
