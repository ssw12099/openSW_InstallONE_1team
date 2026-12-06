
"""Local TLS certificate generation for monitoring VM tests."""

import ipaddress
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID

from .security import private_directory, protect_tree
from .settings import ROOT


def create_monitor_certificate(host):
    address = ipaddress.IPv4Address(host)

    if (
        not address.is_private
        or address.is_loopback
        or address.is_unspecified
        or address.is_multicast
        or address.is_link_local
    ):
        raise ValueError("사설망 IPv4 주소만 허용합니다.")

    folder = private_directory(
        ROOT / "runtime" / "monitoring" / "tls"
    )

    cert_path = folder / "monitor-cert.pem"
    key_path = folder / "monitor-key.pem"

    if cert_path.exists() or key_path.exists():
        raise FileExistsError(
            "기존 인증서가 있습니다. 자동으로 덮어쓰지 않습니다."
        )

    key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    subject = x509.Name([
        x509.NameAttribute(
            NameOID.COMMON_NAME,
            "InstallONE Monitoring",
        )
    ])

    current = datetime.now(timezone.utc)

    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(current - timedelta(minutes=5))
        .not_valid_after(current + timedelta(days=30))
        .add_extension(
            x509.SubjectAlternativeName([
                x509.IPAddress(address)
            ]),
            critical=False,
        )
        .add_extension(
            x509.BasicConstraints(
                ca=False,
                path_length=None,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([
                ExtendedKeyUsageOID.SERVER_AUTH
            ]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )

    try:
        key_path.write_bytes(
            key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.PKCS8,
                encryption_algorithm=serialization.NoEncryption(),
            )
        )

        cert_path.write_bytes(
            certificate.public_bytes(
                serialization.Encoding.PEM
            )
        )

        protect_tree(folder)

    except Exception:
        key_path.unlink(missing_ok=True)
        cert_path.unlink(missing_ok=True)
        raise

    return {
        "certificate": str(cert_path),
        "private_key": str(key_path),
        "fingerprint": certificate.fingerprint(
            hashes.SHA256()
        ).hex(),
    }
