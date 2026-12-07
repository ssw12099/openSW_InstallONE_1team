import tempfile
import unittest
from pathlib import Path

from cryptography import x509

from installone.monitor_tls import (
    create_monitor_certificate,
    monitor_tls_folder,
    monitor_tls_paths,
)


class MonitorTLSNetworkTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_separate_address_folders(self):
        first = monitor_tls_folder(
            "192.168.120.1",
            root=self.root,
        )

        second = monitor_tls_folder(
            "192.168.200.1",
            root=self.root,
        )

        self.assertNotEqual(first, second)
        self.assertEqual(first.name, "192.168.120.1")
        self.assertEqual(second.name, "192.168.200.1")

    def test_create_certificates_for_multiple_addresses(self):
        for host in (
            "192.168.120.1",
            "192.168.200.1",
            "10.0.0.5",
        ):
            with self.subTest(host=host):
                result = create_monitor_certificate(
                    host,
                    root=self.root,
                )

                cert_path = Path(result["certificate"])
                key_path = Path(result["private_key"])

                self.assertTrue(cert_path.is_file())
                self.assertTrue(key_path.is_file())

                certificate = x509.load_pem_x509_certificate(
                    cert_path.read_bytes()
                )

                addresses = (
                    certificate.extensions
                    .get_extension_for_class(
                        x509.SubjectAlternativeName
                    )
                    .value
                    .get_values_for_type(x509.IPAddress)
                )

                self.assertEqual(
                    [str(address) for address in addresses],
                    [host],
                )

    def test_existing_certificate_not_overwritten(self):
        host = "192.168.120.1"

        create_monitor_certificate(
            host,
            root=self.root,
        )

        cert, key = monitor_tls_paths(
            host,
            root=self.root,
        )

        before = (
            cert.read_bytes(),
            key.read_bytes(),
        )

        with self.assertRaises(FileExistsError):
            create_monitor_certificate(
                host,
                root=self.root,
            )

        self.assertEqual(
            before,
            (
                cert.read_bytes(),
                key.read_bytes(),
            ),
        )

    def test_partial_certificate_not_overwritten(self):
        host = "192.168.200.1"

        cert, key = monitor_tls_paths(
            host,
            root=self.root,
        )

        cert.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        cert.write_bytes(b"existing-certificate")

        with self.assertRaises(FileExistsError):
            create_monitor_certificate(
                host,
                root=self.root,
            )

        self.assertEqual(
            cert.read_bytes(),
            b"existing-certificate",
        )

        self.assertFalse(key.exists())

    def test_invalid_address_rejected(self):
        for host in (
            "127.0.0.1",
            "0.0.0.0",
            "8.8.8.8",
            "../invalid",
        ):
            with self.subTest(host=host):
                with self.assertRaises(ValueError):
                    create_monitor_certificate(
                        host,
                        root=self.root,
                    )


if __name__ == "__main__":
    unittest.main()