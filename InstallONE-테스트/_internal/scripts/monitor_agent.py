"""InstallONE screen sharing agent for approved test VMs."""

import argparse
import getpass
import ssl
import sys
from ipaddress import IPv4Address, IPv4Network
import time
from pathlib import Path
from uuid import UUID

import httpx

from monitor_capture import capture_screen


FRAME_INTERVAL = 2.0
MAX_FRAME_BYTES = 300_000
PRIVATE_NETWORKS = (
    IPv4Network("10.0.0.0/8"),
    IPv4Network("172.16.0.0/12"),
    IPv4Network("192.168.0.0/16"),
)


def server_url(host):
    address = IPv4Address(host)

    if not any(address in network for network in PRIVATE_NETWORKS):
        raise ValueError("Private IPv4 address required.")

    return f"https://{address}:8766"


def agent_folder():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent

    return Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(
        description="InstallONE Monitoring Agent"
    )

    parser.add_argument("--device-id", required=True)
    parser.add_argument("--device-uuid", required=True)
    parser.add_argument("--revision", required=True, type=int)
    parser.add_argument("--cert", required=True)
    parser.add_argument("--server-host", required=True)

    args = parser.parse_args()

    try:
        url = server_url(args.server_host)
    except ValueError:
        raise SystemExit("Invalid management server address.")

    try:
        device_uuid = str(UUID(args.device_uuid))
    except ValueError:
        raise SystemExit("Invalid device UUID.")

    if args.revision < 1:
        raise SystemExit("Invalid device revision.")

    if not args.device_id or not all(
        c.isascii() and (c.isalnum() or c in "-_")
        for c in args.device_id
    ):
        raise SystemExit("Invalid device ID.")

    cert_path = Path(args.cert)

    if not cert_path.is_absolute():
        cert_path = agent_folder() / cert_path

    cert_path = cert_path.resolve()

    if not cert_path.is_file():
        raise SystemExit("Server certificate not found.")

    context = ssl.create_default_context(
        cafile=str(cert_path)
    )

    print("=" * 55)
    print("InstallONE Monitoring Agent")
    print("=" * 55)
    print(f"Management server: {url}")
    print(f"Device ID: {args.device_id}")
    print(f"Device UUID: {device_uuid}")
    print("Screen sharing interval: 2 seconds")
    print("Maximum resolution: 1280 x 720")
    print("The primary display will be shared.")
    print("No local recording or image files.")
    print("Press Ctrl+C to stop screen sharing.")
    print("=" * 55)

    answer = input(
        "Allow screen sharing to this server? (y/n): "
    )

    if answer.strip().lower() != "y":
        print("Screen sharing cancelled.")
        return

    token = getpass.getpass("Monitoring session token: ")

    if not token or len(token) > 128:
        raise SystemExit("Invalid monitoring token.")

    headers = {
        "Authorization": f"Bearer {token}",
        "X-Device-UUID": device_uuid,
        "X-Device-Revision": str(args.revision),
        "Content-Type": "image/jpeg",
    }

    frame_url = f"{url}/frame/{args.device_id}"

    sent = 0

    try:
        with httpx.Client(
            verify=context,
            timeout=5.0,
            trust_env=False,
            follow_redirects=False,
        ) as client:

            health = client.get(f"{url}/health")
            health.raise_for_status()

            if health.json().get("service") != "InstallONE Monitoring":
                raise RuntimeError("Unexpected monitoring server.")

            print("\nServer connection verified.")
            print("SCREEN SHARING ACTIVE")
            print("Press Ctrl+C to stop.\n")

            while True:
                data = capture_screen()

                if len(data) > MAX_FRAME_BYTES:
                    print("Frame skipped: size limit exceeded.")
                    time.sleep(FRAME_INTERVAL)
                    continue

                response = client.post(
                    frame_url,
                    headers=headers,
                    content=data,
                )

                if response.status_code in (401, 403):
                    print("Authorization expired or revoked.")
                    break

                if response.status_code != 200:
                    print(
                        f"Transmission stopped: "
                        f"HTTP {response.status_code}"
                    )
                    break

                sent += 1

                print(
                    f"Frame {sent}: "
                    f"{len(data):,} bytes transmitted",
                    flush=True,
                )

                time.sleep(FRAME_INTERVAL)

    except KeyboardInterrupt:
        print("\nScreen sharing stopped by user.")

    except httpx.ConnectError as exc:
        cause = exc
        tls_error = False

        while cause is not None:
            if (
                isinstance(cause, ssl.SSLError)
                or "CERTIFICATE_VERIFY_FAILED" in str(cause)
            ):
                tls_error = True
                break

            cause = cause.__cause__

        if tls_error:
            print("\nTLS certificate verification failed.")
            print("Use the certificate from the current agent kit.")
        else:
            print("\nManagement server connection failed.")
            print("Check server status, network and port 8766.")

    except httpx.TimeoutException:
        print("\nManagement server connection timed out.")

    except httpx.HTTPStatusError as exc:
        print(
            f"\nServer returned HTTP "
            f"{exc.response.status_code}."
        )

    except httpx.HTTPError:
        print("\nScreen sharing stopped: network error.")

    except Exception as exc:
        print(
            f"\nScreen sharing stopped: "
            f"{type(exc).__name__}"
        )

    finally:
        headers.clear()
        token = None

        print(f"Total transmitted frames: {sent}")
        print("SCREEN SHARING INACTIVE")


if __name__ == "__main__":
    main()