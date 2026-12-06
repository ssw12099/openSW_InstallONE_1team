"""Local operator API for approved monitoring sessions."""

from threading import RLock

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from .monitoring import MonitoringStore
from .monitor_auth import MonitoringAuth, TOKEN_LIFETIME


class MonitoringManager:

    def __init__(self, operator_validator=None):
        self.store = MonitoringStore()
        self.auth = MonitoringAuth(operator_validator)
        self.lock = RLock()

    def clear(self):
        with self.lock:
            self.auth.clear()
            self.store.clear()

    def stop(self, device_id):
        with self.lock:
            self.auth.revoke(device_id)
            self.store.remove(device_id)

    def reconcile(self, devices):
        with self.lock:
            self.auth.reconcile(devices)
            self.store.reconcile(devices)

            for device in devices:
                if not self.auth.active(device):
                    self.store.remove(device["id"])

    def issue(self, device, *, operator_key=None):
        with self.lock:
            self.stop(device["id"])
            return self.auth.issue(device, operator_key=operator_key)

    def status(self, device):
        with self.lock:
            if not self.auth.active(device):
                self.store.remove(device["id"])

            return self.store.status(device)

    def image(self, device):
        with self.lock:
            if not self.auth.active(device):
                self.store.remove(device["id"])
                return None

            return self.store.image(device)


def create_monitor_router(
    manager,
    get_devices,
    enabled=False,
    *,
    authorize=None,
    operator_key_for=None,
):
    router = APIRouter(prefix="/api/monitoring")

    def find_device(device_id):
        return next(
            (
                device
                for device in get_devices()
                if device["id"] == device_id
            ),
            None,
        )

    def error(message, status):
        return JSONResponse(
            {"detail": message},
            status_code=status,
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/status")
    def status(lab_id: str):
        with manager.lock:
            devices = get_devices()
            manager.reconcile(devices)

            items = []

            for device in devices:
                if device["lab_id"] != lab_id:
                    continue

                item = manager.status(device)

                if not enabled:
                    item.update(
                        status="disconnected",
                        captured_at=None,
                        has_frame=False,
                    )

                items.append(item)

            return {
                "enabled": enabled,
                "devices": items,
            }

    @router.get("/image/{device_id}")
    def image(device_id: str, request: Request):
        if not enabled:
            return error("Monitoring is disabled.", 503)

        with manager.lock:
            if authorize is None or not authorize(request):
                return error("Unauthorized.", 401)

            device = find_device(device_id)

            if device is None:
                manager.stop(device_id)
                return error("Device not found.", 404)

            data = manager.image(device)

            if data is None:
                return error("No screen available.", 404)

            return Response(
                content=data,
                media_type="image/jpeg",
                headers={
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                },
            )

    @router.post("/start/{device_id}")
    async def start(device_id: str, request: Request):
        if not enabled:
            return error("Monitoring is disabled.", 503)

        try:
            body = await request.json()
        except ValueError:
            return error("Invalid request.", 400)

        if not isinstance(body, dict):
            return error("Invalid request.", 400)

        if body.get("approved") is not True:
            return error("Explicit approval is required.", 403)

        with manager.lock:
            if authorize is None or not authorize(request):
                return error("Unauthorized.", 401)

            device = find_device(device_id)

            if device is None:
                return error("Device not found.", 404)

            if device.get("approved_test_vm") is not True:
                return error(
                    "Device is not authorized for monitoring.",
                    403,
                )

            try:
                operator_key = (
                    operator_key_for(request)
                    if operator_key_for is not None
                    else None
                )

                token = manager.issue(
                    device,
                    operator_key=operator_key,
                )

            except (PermissionError, ValueError):
                return error(
                    "Session could not be issued.",
                    403,
                )

            return JSONResponse(
                {
                    "device_id": device["id"],
                    "device_uuid": device["device_uuid"],
                    "revision": device["revision"],
                    "token": token,
                    "expires_in": TOKEN_LIFETIME,
                },
                headers={"Cache-Control": "no-store"},
            )

    @router.post("/stop/{device_id}")
    def stop(device_id: str):
        manager.stop(device_id)
        return {"status": "stopped"}

    @router.post("/stop-all")
    def stop_all():
        manager.clear()
        return {"status": "stopped"}

    return router