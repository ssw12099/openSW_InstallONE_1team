import json

"""Prepare monitoring TLS and export a public-only VM agent kit."""

import io
import ssl
import zipfile
from datetime import datetime, timezone
from ipaddress import IPv4Address

from cryptography import x509
from cryptography.hazmat.primitives import serialization

from .monitor_tls import (
    create_monitor_certificate,
    monitor_tls_folder,
    monitor_tls_paths,
)
from .monitor_network import (
    MONITOR_PORT,
    validate_local_monitor_host,
    monitor_url,
)
from .security import protect_tree
from .settings import ASSETS, ROOT


MONITOR_HOST = "192.168.120.1"

AGENT_FILES = (
    "monitor_agent.py",
    "monitor_capture.py",
)

AGENT_REQUIREMENTS = (
    "mss==10.2.0\n"
    "Pillow==13.0.0\n"
    "httpx==0.28.1\n"
)

AGENT_README = """InstallONE 화면 모니터링 에이전트
================================

승인된 VMware 테스트 PC 전용입니다.

1. ZIP 전체를 대상 VM의 바탕화면에 압축 해제합니다.
2. 신규 에이전트 전용 폴더를 사용합니다. 폴더 이름은 자유롭게 지정할 수 있습니다.
3. 아래 명령을 사용하려면 Python 3.11이 설치되어 있어야 합니다.
4. PowerShell에서 신규 ZIP을 압축 해제한 폴더로 이동합니다.
5. 다음 명령으로 실행 환경을 준비합니다.

py -3.11 -m venv .venv
.\\.venv\\Scripts\\python.exe -m pip install -r requirements.txt

6. 관리 화면에서 해당 PC의 모니터링을 시작합니다.
7. 관리 화면에서 제공하는 실행 명령을 복사합니다.
8. 신규 에이전트 폴더의 PowerShell에서 명령을 실행합니다. 기존 인증서와 혼용하지 마세요.
9. 화면 공유 안내를 읽고 동의하는 경우 y를 입력합니다.
10. 관리 화면에서 발급한 세션 토큰을 입력합니다.

화면 공유 종료: Ctrl+C

관리 서버: https://192.168.120.1:8766
전송 주기: 약 2초
최대 해상도: 1280 x 720

화면은 로컬 파일로 저장하거나 녹화하지 않습니다.
토큰은 ZIP에 포함되지 않습니다.
공개 인증서는 관리 담당자로부터 직접 전달받으세요.

학교 실습실 PC 또는 승인되지 않은 PC에서는
실행하지 마세요.
"""


def ensure_monitor_certificate(host=MONITOR_HOST):
    """Create TLS files only when neither file exists."""

    host = validate_local_monitor_host(host)

    folder = monitor_tls_folder(host, root=ROOT)

    cert_path, key_path = monitor_tls_paths(
        host, root=ROOT
    )

    if not cert_path.exists() and not key_path.exists():
        create_monitor_certificate(host, root=ROOT)

    if not cert_path.is_file() or not key_path.is_file():
        raise ValueError(
            "모니터링 인증서 또는 개인키가 누락되었습니다. "
            "기존 파일을 자동으로 변경하지 않습니다."
        )

    protect_tree(folder)

    certificate = x509.load_pem_x509_certificate(
        cert_path.read_bytes()
    )

    private_key = serialization.load_pem_private_key(
        key_path.read_bytes(),
        password=None,
    )

    cert_public = certificate.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )

    key_public = private_key.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )

    if cert_public != key_public:
        raise ValueError(
            "모니터링 인증서와 개인키가 일치하지 않습니다."
        )

    current = datetime.now(timezone.utc)

    if not (
        certificate.not_valid_before_utc
        <= current
        < certificate.not_valid_after_utc
    ):
        raise ValueError(
            "모니터링 인증서의 유효기간을 확인하세요. "
            "자동으로 갱신하지 않습니다."
        )

    addresses = certificate.extensions.get_extension_for_class(
        x509.SubjectAlternativeName
    ).value.get_values_for_type(x509.IPAddress)

    if IPv4Address(host) not in addresses:
        raise ValueError(
            "모니터링 인증서의 서버 주소가 일치하지 않습니다."
        )

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)

    context.load_cert_chain(
        certfile=str(cert_path),
        keyfile=str(key_path),
    )

    return cert_path


def build_monitor_agent_kit(host=MONITOR_HOST):
    """Return an agent ZIP containing only explicitly allowed files."""

    scripts = ASSETS / "scripts"

    for name in AGENT_FILES:
        path = scripts / name

        if (
            not path.is_file()
            or path.is_symlink()
            or getattr(
                path.lstat(),
                "st_file_attributes",
                0,
            ) & 0x400
        ):
            raise ValueError(
                f"에이전트 배포 파일을 확인하세요: {name}"
            )

    cert_path = ensure_monitor_certificate(host)

    certificate = x509.load_pem_x509_certificate(
        cert_path.read_bytes()
    )

    public_certificate = certificate.public_bytes(
        serialization.Encoding.PEM
    )

    output = io.BytesIO()

    with zipfile.ZipFile(
        output,
        "w",
        compression=zipfile.ZIP_DEFLATED,
    ) as archive:

        for name in AGENT_FILES:
            archive.writestr(
                name,
                (scripts / name).read_bytes(),
            )

        archive.writestr(
            "monitor-config.json",
            json.dumps({
                "server_host": host,
                "server_port": MONITOR_PORT,
                "certificate": "monitor-cert.pem",
            }, indent=2),
        )
        archive.writestr(
            "monitor-cert.pem",
            public_certificate,
        )

        archive.writestr(
            "requirements.txt",
            AGENT_REQUIREMENTS,
        )

        archive.writestr(
            "README.txt",
            AGENT_README.replace(
                "https://192.168.120.1:8766",
                monitor_url(host),
            ).encode("utf-8-sig"),
        )

    return output.getvalue()
