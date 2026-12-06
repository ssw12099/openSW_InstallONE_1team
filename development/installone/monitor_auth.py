
"""Separate authentication for approved monitoring sessions."""

import hashlib
import hmac
import secrets

from dataclasses import dataclass
from threading import RLock
from time import monotonic


TOKEN_LIFETIME = 3600
MAX_SESSIONS = 200


@dataclass(frozen=True)
class MonitorSession:
    device_uuid: str
    revision: int
    token_hash: str
    expires_at: float


class MonitoringAuth:

    def __init__(self):
        self._sessions = {}
        self._lock = RLock()

    @staticmethod
    def _hash(token):
        return hashlib.sha256(
            token.encode("utf-8")
        ).hexdigest()

    @staticmethod
    def _matches(session, device):
        return (
            device.get("approved_test_vm") is True
            and session.device_uuid == device["device_uuid"]
            and session.revision == device["revision"]
        )

    def _expire(self):
        current = monotonic()

        for device_id, session in list(self._sessions.items()):
            if session.expires_at <= current:
                self._sessions.pop(device_id, None)

    def issue(self, device):
        """Issue a temporary token after explicit approval."""

        if device.get("approved_test_vm") is not True:
            raise PermissionError("승인된 테스트 PC가 아닙니다.")

        with self._lock:
            self._expire()

            device_id = device["id"]

            if (
                device_id not in self._sessions
                and len(self._sessions) >= MAX_SESSIONS
            ):
                raise ValueError("모니터링 세션 수 제한 초과")

            token = secrets.token_urlsafe(32)

            self._sessions[device_id] = MonitorSession(
                device_uuid=device["device_uuid"],
                revision=device["revision"],
                token_hash=self._hash(token),
                expires_at=monotonic() + TOKEN_LIFETIME,
            )

            return token

    def verify(self, device, token):

        if not isinstance(token, str):
            return False

        if not 1 <= len(token) <= 128:
            return False

        with self._lock:
            self._expire()

            device_id = device["id"]
            session = self._sessions.get(device_id)

            if session is None:
                return False

            if not self._matches(session, device):
                self._sessions.pop(device_id, None)
                return False

            return hmac.compare_digest(
                session.token_hash,
                self._hash(token),
            )

    def active(self, device):
        with self._lock:
            self._expire()

            device_id = device["id"]
            session = self._sessions.get(device_id)

            if session is None:
                return False

            if not self._matches(session, device):
                self._sessions.pop(device_id, None)
                return False

            return True

    def revoke(self, device_id):
        with self._lock:
            self._sessions.pop(device_id, None)

    def reconcile(self, devices):
        active = {
            device["id"]: device
            for device in devices
        }

        with self._lock:
            self._expire()

            for device_id, session in list(
                self._sessions.items()
            ):
                device = active.get(device_id)

                if not device or not self._matches(
                    session, device
                ):
                    self._sessions.pop(device_id, None)

    def clear(self):
        with self._lock:
            self._sessions.clear()
