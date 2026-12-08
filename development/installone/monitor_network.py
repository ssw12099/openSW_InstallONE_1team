from ipaddress import IPv4Address, IPv4Network

MONITOR_PORT = 8766

PRIVATE_NETWORKS = (
    IPv4Network("10.0.0.0/8"),
    IPv4Network("172.16.0.0/12"),
    IPv4Network("192.168.0.0/16"),
)


def validate_monitor_host(host: str) -> str:
    if not isinstance(host, str):
        raise ValueError("IPv4 주소를 입력하세요.")

    try:
        address = IPv4Address(host.strip())
    except ValueError as exc:
        raise ValueError("올바른 IPv4 주소를 입력하세요.") from exc

    if not any(address in network for network in PRIVATE_NETWORKS):
        raise ValueError("사설 IPv4 주소만 사용할 수 있습니다.")

    return str(address)


def monitor_addresses() -> list[str]:
    from .onboarding import local_addresses

    addresses = set()

    for host in local_addresses():
        try:
            addresses.add(validate_monitor_host(host))
        except ValueError:
            continue

    return sorted(addresses, key=IPv4Address)


def validate_local_monitor_host(host: str) -> str:
    host = validate_monitor_host(host)

    if host not in monitor_addresses():
        raise ValueError(
            "현재 관리 PC에 할당된 IPv4 주소를 선택하세요."
        )

    return host


def monitor_url(host: str) -> str:
    host = validate_monitor_host(host)
    return f"https://{host}:{MONITOR_PORT}"