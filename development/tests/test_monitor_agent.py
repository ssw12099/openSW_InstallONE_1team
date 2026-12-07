import io
import ssl
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import monitor_agent


class MonitorAgentTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.folder = Path(self.temp.name)
        self.cert = self.folder / "monitor-cert.pem"
        self.cert.write_text("test certificate")

        self.args = [
            "monitor_agent.py",
            "--device-id", "test-device",
            "--device-uuid",
            "cb1b4d56-d242-cf86-9a80-887f78314ca9",
            "--revision", "1",
            "--server-host", "192.168.120.1",
            "--cert", str(self.cert),
        ]

    def run_agent(
        self,
        *,
        args=None,
        error=None,
        status=200,
        consent="y",
    ):
        output = io.StringIO()

        client = MagicMock()

        health = MagicMock()
        health.json.return_value = {
            "service": "InstallONE Monitoring"
        }

        if error is not None:
            client.get.side_effect = error
        else:
            client.get.return_value = health

        response = MagicMock()
        response.status_code = status
        client.post.return_value = response

        with (
            patch.object(
                sys, "argv", args or self.args
            ),
            patch(
                "builtins.input",
                return_value=consent,
            ),
            patch.object(
                monitor_agent.getpass,
                "getpass",
                return_value="test-token",
            ) as token_input,
            patch.object(
                monitor_agent.ssl,
                "create_default_context",
            ) as tls_context,
            patch.object(
                monitor_agent.httpx,
                "Client",
            ) as http_client,
            patch.object(
                monitor_agent,
                "capture_screen",
                return_value=b"test-frame",
            ) as capture,
            patch.object(
                monitor_agent.time,
                "sleep",
                side_effect=KeyboardInterrupt,
            ),
            redirect_stdout(output),
        ):
            http_client.return_value.__enter__.return_value = (
                client
            )

            monitor_agent.main()

        return (
            output.getvalue(),
            client,
            tls_context,
            capture,
            token_input,
        )

    def test_absolute_certificate_path(self):
        _, _, tls, _, _ = self.run_agent()

        tls.assert_called_once_with(
            cafile=str(self.cert.resolve())
        )

    def test_relative_certificate_uses_agent_folder(self):
        args = self.args.copy()
        args[-1] = "monitor-cert.pem"

        with patch.object(
            monitor_agent,
            "__file__",
            str(self.folder / "monitor_agent.py"),
        ):
            _, _, tls, _, _ = self.run_agent(
                args=args
            )

        tls.assert_called_once_with(
            cafile=str(self.cert.resolve())
        )

    def test_missing_certificate_is_rejected(self):
        args = self.args.copy()
        args[-1] = str(
            self.folder / "missing.pem"
        )

        with (
            patch.object(sys, "argv", args),
            self.assertRaisesRegex(
                SystemExit,
                "Server certificate not found",
            ),
        ):
            monitor_agent.main()

    def test_tls_error_message(self):
        error = httpx.ConnectError(
            "TLS connection failed"
        )

        error.__cause__ = ssl.SSLCertVerificationError(
            "CERTIFICATE_VERIFY_FAILED"
        )

        output, _, _, capture, _ = self.run_agent(
            error=error
        )

        self.assertIn(
            "TLS certificate verification failed",
            output,
        )

        capture.assert_not_called()

    def test_network_error_message(self):
        output, _, _, capture, _ = self.run_agent(
            error=httpx.ConnectError(
                "Connection refused"
            )
        )

        self.assertIn(
            "Management server connection failed",
            output,
        )

        capture.assert_not_called()

    def test_timeout_message(self):
        output, _, _, capture, _ = self.run_agent(
            error=httpx.ConnectTimeout(
                "Connection timed out"
            )
        )

        self.assertIn(
            "Management server connection timed out",
            output,
        )

        capture.assert_not_called()

    def test_revoked_token_stops_transmission(self):
        output, client, _, _, _ = self.run_agent(
            status=403
        )

        self.assertIn(
            "Authorization expired or revoked",
            output,
        )

        client.post.assert_called_once()

        self.assertIn(
            "Total transmitted frames: 0",
            output,
        )

    def test_successful_frame_transmission(self):
        output, client, _, _, _ = self.run_agent()

        client.post.assert_called_once()

        self.assertIn(
            "Total transmitted frames: 1",
            output,
        )

    def test_consent_required(self):
        output, client, _, capture, token = (
            self.run_agent(consent="n")
        )

        self.assertIn(
            "Screen sharing cancelled",
            output,
        )

        client.get.assert_not_called()
        client.post.assert_not_called()
        capture.assert_not_called()
        token.assert_not_called()

    def test_token_not_printed(self):
        output, _, _, _, _ = self.run_agent()

        self.assertNotIn(
            "test-token",
            output,
        )


if __name__ == "__main__":
    unittest.main()