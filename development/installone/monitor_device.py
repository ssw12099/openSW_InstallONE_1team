import json
from pathlib import Path
from uuid import UUID


def load_device_uuid(folder):
    path = Path(folder) / "identity" / "device.json"

    if not path.is_file() or path.is_symlink():
        raise ValueError("Device is not prepared.")

    data = json.loads(
        path.read_text(encoding="utf-8-sig")
    )

    if not isinstance(data, dict):
        raise ValueError("Invalid device configuration.")

    if set(data) != {"device_uuid"}:
        raise ValueError("Invalid device configuration.")

    value = data["device_uuid"]

    if not isinstance(value, str):
        raise ValueError("Invalid device UUID.")

    uuid = UUID(value)

    if uuid.int in (0, (1 << 128) - 1):
        raise ValueError("Invalid device UUID.")

    return str(uuid)