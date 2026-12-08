"""Local operator API for approved monitoring sessions."""

import base64
from threading import RLock
from .monitor_pairing import MonitorPairing

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from .monitoring import MonitoringStore
from .monitor_auth import MonitoringAuth, TOKEN_LIFETIME


class MonitoringManager:

    def __init__(self, operator_validator=None):
        self.store = MonitoringStore()
        self.auth = MonitoringAuth(operator_validator)
        self.pairing = MonitorPairing(
            operator_validator=operator_validator
        )
        self.lock = RLock()

    def clear(self):
        with self.lock:
            self.pairing.clear()
            self.auth.clear()
            self.store.clear()

    def stop(self, device_id):
        with self.lock:
            self.pairing.revoke(device_id)
            self.auth.revoke(device_id)
            self.store.remove(device_id)

    def reconcile(self, devices):
        with self.lock:
            current = {
                device["id"]: device
                for device in devices
            }

            with self.pairing.lock:
                self.pairing.expire()

                for device_id, challenge in list(
                    self.pairing.pending.items()
                ):
                    device = current.get(device_id)

                    if (
                        device is None
                        or device.get("approved_test_vm") is not True
                        or device["device_uuid"] != challenge.device_uuid
                        or device["revision"] != challenge.revision
                        or not device.get("monitor_public_key")
                    ):
                        self.pairing.revoke(device_id)

            self.auth.reconcile(devices)
            self.store.reconcile(devices)

            for device in devices:
                if not self.auth.active(device):
                    self.store.remove(device["id"])

    def issue(self, device, *, operator_key=None):
        with self.lock:
            self.stop(device["id"])
            return self.auth.issue(device, operator_key=operator_key)

    def request_pairing(self, device, *, operator_key):
        with self.lock:
            public = self.registered_public_key(device)

            if public is None:
                raise PermissionError(
                    "Monitoring identity is not registered."
                )

            self.stop(device["id"])

            return self.pairing.issue(
                device,
                operator_key=operator_key,
            )

    @staticmethod
    def registered_public_key(device):
        value = device.get("monitor_public_key")

        if not isinstance(value, str) or len(value) != 44:
            return None

        try:
            public = base64.b64decode(
                value, validate=True
            )

            if (
                len(public) != 32
                or base64.b64encode(public).decode("ascii") != value
            ):
                return None

            return public

        except ValueError:
            return None

    def pending_challenge(self, device):
        with self.lock, self.pairing.lock:
            self.pairing.expire()

            challenge = self.pairing.pending.get(
                device["id"]
            )

            if (
                challenge is None
                or device.get("approved_test_vm") is not True
                or challenge.device_uuid != device["device_uuid"]
                or challenge.revision != device["revision"]
                or self.registered_public_key(device) is None
            ):
                return None

            if challenge.monitor_public_key != device.get(
                "monitor_public_key"
            ):
                self.pairing.revoke(device["id"])
                return None

            return challenge

    def complete_pairing(self, device, signature):
        with self.lock, self.pairing.lock:
            challenge = self.pending_challenge(device)

            if challenge is None:
                raise PermissionError("No valid challenge.")

            public = self.registered_public_key(device)

            if not self.pairing.verify(
                device, public, signature
            ):
                raise PermissionError(
                    "Device authentication failed."
                )

            return self.issue(
                device,
                operator_key=challenge.operator_key,
            )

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
    allow_manual=True,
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

    @router.post("/pairing/{device_id}")
    async def request_pairing(
        device_id: str, request: Request
    ):
        if not enabled:
            return error("Monitoring is disabled.", 503)

        try:
            body = await request.json()
        except ValueError:
            return error("Invalid request.", 400)

        if (
            not isinstance(body, dict)
            or body.get("approved") is not True
        ):
            return error("Explicit approval is required.", 403)

        with manager.lock:
            if authorize is None or not authorize(request):
                return error("Unauthorized.", 401)

            if operator_key_for is None:
                return error("Operator session required.", 401)

            device = find_device(device_id)

            if device is None:
                return error("Device not found.", 404)

            if device.get("approved_test_vm") is not True:
                return error("Device not approved.", 403)

            try:
                manager.request_pairing(
                    device,
                    operator_key=operator_key_for(request),
                )
            except (PermissionError, ValueError):
                return error("Pairing request rejected.", 403)
            except RuntimeError:
                return error("Pairing unavailable.", 503)

            return JSONResponse(
                {
                    "device_id": device_id,
                    "state": "waiting_for_consent",
                    "expires_in": manager.pairing.lifetime,
                },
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
                item["monitor_allowed"] = device.get("monitor_allowed", True)

                item["can_request"] = bool(enabled and device.get("approved_test_vm") and manager.registered_public_key(device))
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
        if not allow_manual:
            return error("Manual authentication disabled.", 403)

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