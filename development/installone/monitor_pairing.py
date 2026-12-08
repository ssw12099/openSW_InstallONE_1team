import secrets
import threading
import time

from dataclasses import dataclass
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PublicKey,
)


@dataclass(frozen=True)
class Challenge:
    device_id: str
    device_uuid: str
    revision: int
    nonce: bytes
    expires_at: float
    operator_key: str | None = None
    monitor_public_key: str | None = None

    def payload(self):
        return (
            f"InstallONE-Monitor-v1|"
            f"{self.device_id}|"
            f"{self.device_uuid}|"
            f"{self.revision}|"
            f"{self.nonce.hex()}"
        ).encode("ascii")


class MonitorPairing:

    def __init__(
        self, lifetime=60, limit=200,
        operator_validator=None,
    ):
        self.operator_validator = operator_validator
        self.lifetime = lifetime
        self.limit = limit
        self.pending = {}
        self.lock = threading.RLock()

    def operator_valid(self, operator_key):
        if self.operator_validator is None:
            return True

        if not operator_key:
            return False

        try:
            return bool(
                self.operator_validator(operator_key)
            )
        except Exception:
            return False

    def expire(self):
        now = time.monotonic()

        for key, challenge in list(self.pending.items()):
            if (
                challenge.expires_at <= now
                or not self.operator_valid(
                    challenge.operator_key
                )
            ):
                self.pending.pop(key, None)

    def issue(self, device, *, operator_key=None):
        if not self.operator_valid(operator_key):
            raise PermissionError(
                "Invalid operator session."
            )
        if device.get("approved_test_vm") is not True:
            raise PermissionError("Device not approved.")

        with self.lock:
            self.expire()

            device_id = device["id"]

            if (
                device_id not in self.pending
                and len(self.pending) >= self.limit
            ):
                raise RuntimeError("Too many challenges.")

            challenge = Challenge(
                device_id=device_id,
                device_uuid=device["device_uuid"],
                revision=device["revision"],
                nonce=secrets.token_bytes(32),
                expires_at=time.monotonic() + self.lifetime,
                operator_key=operator_key,
                monitor_public_key=device.get(
                    "monitor_public_key"
                ),
            )

            self.pending[device_id] = challenge
            return challenge

    def verify(self, device, public_key, signature):
        with self.lock:
            self.expire()

            challenge = self.pending.get(device["id"])

            if challenge is None:
                return False

            if (
                device.get("approved_test_vm") is not True
                or challenge.device_uuid != device["device_uuid"]
                or challenge.revision != device["revision"]
            ):
                self.pending.pop(device["id"], None)
                return False

            if (
                not isinstance(public_key, bytes)
                or len(public_key) != 32
                or not isinstance(signature, bytes)
                or len(signature) != 64
            ):
                return False

            try:
                Ed25519PublicKey.from_public_bytes(
                    public_key
                ).verify(
                    signature,
                    challenge.payload(),
                )
            except (ValueError, InvalidSignature):
                return False

            if not self.operator_valid(
                challenge.operator_key
            ):
                self.pending.pop(device["id"], None)
                return False

            self.pending.pop(device["id"], None)
            return True

    def revoke(self, device_id):
        with self.lock:
            self.pending.pop(device_id, None)

    def clear(self):
        with self.lock:
            self.pending.clear()
