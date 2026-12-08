import sys
import unittest
from pathlib import Path

scripts = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(scripts))

from monitor_agent import server_url


class MonitorAgentNetworkTests(unittest.TestCase):

    def test_original_address(self):
        self.assertEqual(
            server_url("192.168.120.1"),
            "https://192.168.120.1:8766",
        )

    def test_alternate_addresses(self):
        for host in (
            "192.168.200.1",
            "192.168.56.1",
            "10.0.0.1",
            "172.16.0.1",
        ):
            with self.subTest(host=host):
                self.assertEqual(
                    server_url(host),
                    f"https://{host}:8766",
                )

    def test_invalid_addresses(self):
        for host in (
            "8.8.8.8",
            "127.0.0.1",
            "0.0.0.0",
            "localhost",
            "169.254.1.1",
            "192.168.1.1:8766",
            "https://192.168.1.1",
        ):
            with self.subTest(host=host):
                with self.assertRaises(ValueError):
                    server_url(host)


if __name__ == "__main__":
    unittest.main()