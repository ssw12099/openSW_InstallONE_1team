import json
import os
import shutil
import ssl
import tempfile
import subprocess
from uuid import UUID
from pathlib import Path
from ipaddress import IPv4Address


FILES = (
    "InstallONE-Monitor-Agent.exe",
    "monitor-config.json",
    "monitor-cert.pem",
)


def validate_bundle(source, controller_ip):
    source = Path(source)

    present = [
        (source / name).exists()
        for name in FILES
    ]

    if not any(present):
        return False

    if not all(present):
        raise ValueError(
            "Incomplete monitoring package."
        )

    for name in FILES:
        path = source / name

        if not path.is_file() or path.is_symlink():
            raise ValueError(
                "Invalid monitoring package file."
            )

    config = json.loads(
        (source / "monitor-config.json")
        .read_text(encoding="utf-8-sig")
    )

    if config != {
        "server_host": str(IPv4Address(controller_ip)),
        "server_port": 8766,
        "certificate": "monitor-cert.pem",
    }:
        raise ValueError(
            "Monitoring configuration mismatch."
        )

    ssl.create_default_context(
        cafile=str(source / "monitor-cert.pem")
    )

    with (source / FILES[0]).open("rb") as stream:
        if stream.read(2) != b"MZ":
            raise ValueError(
                "Invalid Windows executable."
            )

    return True


def install_monitor_agent(
    source, controller_ip, *, destination=None
):
    source = Path(source)

    if not validate_bundle(source, controller_ip):
        return None

    if destination is None:
        destination = (
            Path(os.environ["LOCALAPPDATA"])
            / "InstallONE-Monitor"
        )

    destination = Path(destination)

    if destination.exists():
        raise FileExistsError(
            "Monitoring agent already exists. "
            "Close and remove the previous installation "
            "before reinstalling."
        )

    destination.parent.mkdir(
        parents=True, exist_ok=True
    )

    temporary = Path(tempfile.mkdtemp(
        prefix="InstallONE-Monitor-",
        dir=destination.parent,
    ))

    try:
        for name in FILES:
            shutil.copyfile(
                source / name,
                temporary / name,
            )

        validate_bundle(
            temporary, controller_ip
        )

        temporary.rename(destination)

    finally:
        if temporary.exists():
            shutil.rmtree(temporary)

    return destination / FILES[0]


def find_installed_agent(controller_ip, *, destination=None):
    folder = Path(destination) if destination is not None else (
        Path(os.environ["LOCALAPPDATA"]) / "InstallONE-Monitor"
    )
    if not folder.exists():
        return None
    if folder.is_symlink() or not validate_bundle(folder, controller_ip):
        raise ValueError("Invalid installed monitoring agent.")
    identity = folder / "identity"
    key = identity / "monitor-identity.key"
    device = identity / "device.json"
    if identity.is_symlink() or any(
        not p.is_file() or p.is_symlink() for p in (key, device)
    ) or key.stat().st_size != 32:
        raise ValueError("Incomplete monitoring identity.")
    UUID(json.loads(device.read_text(encoding="utf-8"))["device_uuid"])
    return folder / FILES[0]


def create_monitor_shortcut(agent):
    agent = Path(agent).resolve(strict=True)
    environment = dict(os.environ)
    environment.pop("PSMODULEPATH", None)
    environment["INSTALLONE_SHORTCUT_TARGET"] = str(agent)
    script = r"""
$ErrorActionPreference = 'Stop'
$desktop = [Environment]::GetFolderPath('Desktop')
if (-not $desktop) { throw 'Desktop folder unavailable' }
$target = $env:INSTALLONE_SHORTCUT_TARGET
$link = Join-Path $desktop 'InstallONE Monitor.lnk'
$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut($link)
$s.TargetPath = $target
$s.WorkingDirectory = Split-Path -Parent $target
$s.IconLocation = "$target,0"
$s.Save()
"""
    subprocess.run(
        [str(Path(os.environ["WINDIR"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
         "-NoProfile", "-NonInteractive", "-Command", script],
        env=environment, check=True, timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        capture_output=True,
    )
