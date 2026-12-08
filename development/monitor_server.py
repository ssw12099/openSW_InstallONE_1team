"""Standalone HTTPS receiver test."""

from installone.monitor_receiver import build_receiver


def main():
    host = "192.168.120.1"
    port = 8766

    server = build_receiver(host, port)

    print("InstallONE Monitoring HTTPS Test")
    print(f"Address: https://{host}:{port}")
    print("Press Ctrl+C to stop.")

    server.run()


if __name__ == "__main__":
    main()