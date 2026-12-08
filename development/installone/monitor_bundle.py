import json
from pathlib import Path

from .settings import ASSETS
from .monitor_network import validate_local_monitor_host
from .monitor_deploy import ensure_monitor_certificate


AGENT_NAME = "InstallONE-Monitor-Agent.exe"


def find_monitor_agent():
    candidates = (
        ASSETS / AGENT_NAME,
        ASSETS / "runtime" / "monitor-agent-build"
        / "dist" / AGENT_NAME,
    )

    for path in candidates:
        if path.is_file() and not path.is_symlink():
            return path

    raise FileNotFoundError(
        "Monitoring agent EXE not found. "
        "Build the release first."
    )


def monitor_bundle_files(host):
    host = validate_local_monitor_host(host)

    agent = find_monitor_agent()
    certificate = ensure_monitor_certificate(host)

    config = {
        "server_host": host,
        "server_port": 8766,
        "certificate": "monitor-cert.pem",
    }

    return {
        AGENT_NAME: agent.read_bytes(),
        "monitor-config.json": json.dumps(
            config, indent=2
        ).encode("utf-8"),
        "monitor-cert.pem": certificate.read_bytes(),
    }


def write_monitor_bundle(archive, host, *, prefix=''):
    files = {prefix + name: content for name, content in monitor_bundle_files(host).items()}

    if set(files).intersection(archive.namelist()):
        raise ValueError("Duplicate monitoring bundle files.")

    for name, content in files.items():
        archive.writestr(name, content)
