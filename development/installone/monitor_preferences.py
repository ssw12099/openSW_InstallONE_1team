import json

from .monitor_network import (
    monitor_addresses,
    validate_monitor_host,
)
from .security import private_directory, protect_tree
from .settings import ROOT


def preferences_path():
    return ROOT / "runtime" / "monitoring" / "addresses.json"


def load_saved_addresses():
    path = preferences_path()

    if not path.exists():
        return []

    protect_tree(path.parent)

    data = json.loads(path.read_text(encoding="utf-8"))

    if not isinstance(data, list):
        raise ValueError("Invalid monitoring address list.")

    return sorted({
        validate_monitor_host(host)
        for host in data
    })


def save_addresses(addresses):
    addresses = sorted({
        validate_monitor_host(host)
        for host in addresses
    })

    path = preferences_path()
    private_directory(path.parent)
    protect_tree(path.parent)

    temporary = path.with_suffix(".tmp")

    with temporary.open("x", encoding="utf-8") as file:
        file.write(json.dumps(addresses, indent=2))

    try:
        protect_tree(path.parent)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def available_addresses():
    return sorted(
        set(monitor_addresses())
        | set(load_saved_addresses())
    )


def add_address(host):
    host = validate_monitor_host(host)

    addresses = set(load_saved_addresses())
    addresses.add(host)

    save_addresses(addresses)

    return host


def remove_address(host):
    host = validate_monitor_host(host)

    addresses = set(load_saved_addresses())
    addresses.discard(host)

    save_addresses(addresses)