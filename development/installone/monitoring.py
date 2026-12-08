
"""In-memory screen state for approved InstallONE monitoring sessions."""

from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
from threading import RLock
from time import monotonic

from PIL import Image


MAX_FRAME_BYTES = 300_000
MAX_WIDTH = 1280
MAX_HEIGHT = 720
MIN_FRAME_INTERVAL = 1.0
DISCONNECT_AFTER = 8.0
MAX_FRAME_AGE = 60.0
MAX_DEVICES = 200


@dataclass(frozen=True)
class ScreenFrame:
    device_id: str
    device_uuid: str
    revision: int
    captured_at: str
    received_at: float
    jpeg: bytes


class MonitoringStore:
    """Keep only the latest frame of each approved device."""

    def __init__(self):
        self._frames = {}
        self._lock = RLock()

    @staticmethod
    def _validate_image(data):
        if not isinstance(data, bytes):
            raise ValueError("이미지 자료형 오류")

        if not data or len(data) > MAX_FRAME_BYTES:
            raise ValueError("이미지 크기 제한 초과")

        try:
            with Image.open(BytesIO(data)) as image:
                if image.format != "JPEG":
                    raise ValueError("JPEG 이미지만 허용합니다.")

                if not (
                    1 <= image.width <= MAX_WIDTH
                    and 1 <= image.height <= MAX_HEIGHT
                ):
                    raise ValueError("이미지 해상도 제한 초과")

                image.verify()

            with Image.open(BytesIO(data)) as image:
                image.load()

        except Exception as exc:
            raise ValueError("올바르지 않은 JPEG 이미지") from exc

    @staticmethod
    def _validate_device(device, device_uuid, revision):
        if not device.get("approved_test_vm"):
            raise PermissionError("승인된 테스트 PC가 아닙니다.")

        if device["device_uuid"] != device_uuid:
            raise PermissionError("장치 UUID 불일치")

        if device["revision"] != revision:
            raise PermissionError("장치 등록 정보가 변경되었습니다.")

    @staticmethod
    def _matches(frame, device):
        return (
            frame.device_uuid == device["device_uuid"]
            and frame.revision == device["revision"]
            and device.get("approved_test_vm", False)
        )

    def put(self, device, device_uuid, revision, jpeg):
        """Accept a frame after transport authentication."""

        self._validate_device(device, device_uuid, revision)

        device_id = device["id"]

        with self._lock:
            self._expire()

            previous = self._frames.get(device_id)

            if previous and self._matches(previous, device):
                if monotonic() - previous.received_at < MIN_FRAME_INTERVAL:
                    raise ValueError("화면 수신 빈도 제한 초과")

            if device_id not in self._frames:
                if len(self._frames) >= MAX_DEVICES:
                    raise ValueError("모니터링 장치 수 제한 초과")

            self._validate_image(jpeg)

            frame = ScreenFrame(
                device_id=device_id,
                device_uuid=device_uuid,
                revision=revision,
                captured_at=datetime.now(timezone.utc).isoformat(),
                received_at=monotonic(),
                jpeg=jpeg,
            )

            self._frames[device_id] = frame

            return frame

    def _expire(self):
        current = monotonic()

        expired = [
            device_id
            for device_id, frame in self._frames.items()
            if current - frame.received_at > MAX_FRAME_AGE
        ]

        for device_id in expired:
            self._frames.pop(device_id, None)

    def status(self, device):
        with self._lock:
            self._expire()

            frame = self._frames.get(device["id"])

            result = {
                "device_id": device["id"],
                "device_uuid": device["device_uuid"],
                "status": "disconnected",
                "captured_at": None,
                "has_frame": False,
            }

            if not device.get("approved_test_vm"):
                self._frames.pop(device["id"], None)
                result["status"] = "unauthorized"
                return result

            if not frame:
                return result

            if not self._matches(frame, device):
                self._frames.pop(device["id"], None)
                return result

            age = monotonic() - frame.received_at

            result.update(
                status=(
                    "connected"
                    if age <= DISCONNECT_AFTER
                    else "disconnected"
                ),
                captured_at=frame.captured_at,
                has_frame=True,
            )

            return result

    def image(self, device):
        with self._lock:
            self._expire()

            frame = self._frames.get(device["id"])

            if not frame:
                return None

            if not self._matches(frame, device):
                self._frames.pop(device["id"], None)
                return None

            return frame.jpeg

    def reconcile(self, devices):
        """Remove frames for deleted or replaced devices."""

        active = {
            device["id"]: device
            for device in devices
        }

        with self._lock:
            self._expire()

            for device_id, frame in list(self._frames.items()):
                device = active.get(device_id)

                if not device or not self._matches(frame, device):
                    self._frames.pop(device_id, None)

    def remove(self, device_id):
        with self._lock:
            self._frames.pop(device_id, None)

    def clear(self):
        with self._lock:
            self._frames.clear()
