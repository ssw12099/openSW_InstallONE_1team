import unittest
from unittest.mock import patch

from installone.monitor_network import (
    MONITOR_PORT,
    monitor_addresses,
    monitor_url,
    validate_local_monitor_host,
    validate_monitor_host,
)


class MonitorNetworkTests(unittest.TestCase):

    def test_private_addresses(self):
        for host in (
            "192.168.120.1",
            "192.168.200.1",
            "192.168.0.10",
            "10.0.0.5",
            "172.16.0.10",
            "172.31.255.10",
        ):
            with self.subTest(host=host):
                self.assertEqual(
                    validate_monitor_host(host),
                    host,
                )

    def test_invalid_addresses(self):
        for host in (
            "",
            "localhost",
            "127.0.0.1",
            "0.0.0.0",
            "8.8.8.8",
            "169.254.1.1",
            "224.0.0.1",
            "192.168.1.999",
            "192.0.2.1",
            "::1",
            "172.32.0.1",
            "100.64.0.1",
            "192.168.1.1:8766",
            None,
        ):
            with self.subTest(host=host):
                with self.assertRaises(ValueError):
                    validate_monitor_host(host)

    def test_available_addresses(self):
        with patch(
            "installone.onboarding.local_addresses",
            return_value=[
                "192.168.200.1",
                "192.168.120.1",
                "192.168.120.1",
                "127.0.0.1",
                "8.8.8.8",
            ],
        ):
            self.assertEqual(
                monitor_addresses(),
                [
                    "192.168.120.1",
                    "192.168.200.1",
                ],
            )

    def test_local_address_allowed(self):
        with patch(
            "installone.onboarding.local_addresses",
            return_value=["192.168.200.1"],
        ):
            self.assertEqual(
                validate_local_monitor_host(
                    "192.168.200.1"
                ),
                "192.168.200.1",
            )

    def test_unassigned_address_rejected(self):
        with patch(
            "installone.onboarding.local_addresses",
            return_value=["192.168.200.1"],
        ):
            with self.assertRaises(ValueError):
                validate_local_monitor_host(
                    "192.168.120.1"
                )

    def test_monitor_url(self):
        self.assertEqual(
            monitor_url("192.168.200.1"),
            f"https://192.168.200.1:{MONITOR_PORT}",
        )


if __name__ == "__main__":
    unittest.main()