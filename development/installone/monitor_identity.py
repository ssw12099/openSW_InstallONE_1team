import base64
import os
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
)

from .security import private_directory, protect_tree


KEY_NAME = "monitor-identity.key"


def load_identity(folder):
    folder = Path(folder)
    path = folder / KEY_NAME

    if not path.is_file() or path.is_symlink():
        raise ValueError("Invalid device identity file.")

    protect_tree(folder)

    data = path.read_bytes()

    if len(data) != 32:
        raise ValueError("Invalid device identity key.")

    return Ed25519PrivateKey.from_private_bytes(data)


def create_identity(folder):
    folder = private_directory(Path(folder))
    path = folder / KEY_NAME

    if path.exists():
        return load_identity(folder)

    key = Ed25519PrivateKey.generate()

    with path.open("xb") as stream:
        stream.write(key.private_bytes_raw())

    protect_tree(folder)

    return key


def public_identity(key):
    return base64.b64encode(
        key.public_key().public_bytes_raw()
    ).decode("ascii")


def sign_challenge(key, payload):
    if not isinstance(payload, bytes):
        raise ValueError("Invalid challenge payload.")

    if not payload.startswith(b"InstallONE-Monitor-v1|"):
        raise ValueError("Invalid challenge domain.")

    if len(payload) > 512:
        raise ValueError("Challenge too large.")

    return base64.b64encode(
        key.sign(payload)
    ).decode("ascii")
