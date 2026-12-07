import base64
"""HTTPS receiver for approved InstallONE monitoring sessions."""

import asyncio
import ssl

from threading import RLock

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

import uvicorn

from .monitor_network import (
    MONITOR_PORT,
    validate_local_monitor_host,
)
from .monitor_tls import monitor_tls_paths
from .monitor_deploy import ensure_monitor_certificate
from .monitoring import MAX_FRAME_BYTES




def create_receiver_app(
    monitor_store=None,
    monitor_auth=None,
    device_lookup=None,
    *,
    shared_lock=None,
    enforce_source_ip=False,
    monitor_manager=None,
    uuid_lookup=None,
):
    lock = shared_lock if shared_lock is not None else RLock()

    app = FastAPI(
        title="InstallONE Monitoring Receiver",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    def response(data, status=200):
        return JSONResponse(
            data,
            status_code=status,
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    def pairing_device(device_id, request):
        if monitor_manager is None or device_lookup is None:
            return None

        device = device_lookup(device_id)

        if device is None and uuid_lookup is not None:
            device = uuid_lookup(device_id)

        if (
            device is None
            or device.get("approved_test_vm") is not True
        ):
            return None

        if enforce_source_ip and (
            request.client is None
            or request.client.host != device.get("host")
        ):
            return None

        return device

    @app.get("/pairing/{device_id}")
    def get_pairing(device_id: str, request: Request):
        if monitor_manager is None:
            return response({"detail": "Disabled."}, 503)

        with lock:
            device = pairing_device(device_id, request)

            if device is None:
                return response({"detail": "Forbidden."}, 403)

            challenge = monitor_manager.pending_challenge(device)

            if challenge is None:
                return response(
                    {"detail": "No pending request."}, 404
                )

            return response({
                "device_id": challenge.device_id,
                "device_uuid": challenge.device_uuid,
                "revision": challenge.revision,
                "payload": base64.b64encode(
                    challenge.payload()
                ).decode("ascii"),
            })

    @app.post("/pairing/{device_id}")
    async def complete_pairing(
        device_id: str, request: Request
    ):
        if monitor_manager is None:
            return response({"detail": "Disabled."}, 503)

        try:
            import asyncio
            import json

            async def read_body():
                data = bytearray()

                async for chunk in request.stream():
                    if len(data) + len(chunk) > 1024:
                        raise ValueError("Request too large.")
                    data.extend(chunk)

                return json.loads(data)

            body = await asyncio.wait_for(
                read_body(), timeout=5
            )

            if (
                not isinstance(body, dict)
                or body.get("approved") is not True
                or not isinstance(body.get("signature"), str)
                or len(body["signature"]) != 88
            ):
                raise ValueError("Invalid request.")

            signature = base64.b64decode(
                body["signature"], validate=True
            )

            if len(signature) != 64:
                raise ValueError("Invalid signature.")

        except (ValueError, TimeoutError):
            return response(
                {"detail": "Invalid request."}, 400
            )

        with lock:
            device = pairing_device(device_id, request)

            if device is None:
                return response({"detail": "Forbidden."}, 403)

            try:
                token = monitor_manager.complete_pairing(
                    device, signature
                )
            except (PermissionError, ValueError):
                return response(
                    {"detail": "Authentication failed."}, 403
                )

            return response({
                "device_id": device["id"],
                "device_uuid": device["device_uuid"],
                "revision": device["revision"],
                "token": token,
            })

    def authorized_device(device_id, token, request):
        device = device_lookup(device_id)

        if device is None:
            return None

        if enforce_source_ip:
            if request.client is None:
                return None

            if request.client.host != device.get("host"):
                return None

        if not monitor_auth.verify(device, token):
            return None

        return device

    @app.post("/session/{device_id}/stop")
    def stop_session(device_id: str, request: Request):
        if monitor_manager is None:
            return response({"detail": "Disabled."}, 503)

        authorization = request.headers.get(
            "Authorization", ""
        )

        if not authorization.startswith("Bearer "):
            return response({"detail": "Forbidden."}, 403)

        token = authorization[7:]

        with lock:
            device = authorized_device(
                device_id, token, request
            )

            if device is None:
                return response(
                    {"detail": "Forbidden."}, 403
                )

            if (
                request.headers.get("X-Device-UUID")
                != device["device_uuid"]
                or request.headers.get("X-Device-Revision")
                != str(device["revision"])
            ):
                return response(
                    {"detail": "Forbidden."}, 403
                )

            monitor_manager.stop(device["id"])

        return response({"status": "stopped"})

    @app.get("/health")
    def health():
        return response({
            "service": "InstallONE Monitoring",
            "status": "ready",
            "transport": "https",
        })

    @app.post("/frame/{device_id}")
    async def receive_frame(device_id: str, request: Request):

        if (
            monitor_store is None
            or monitor_auth is None
            or device_lookup is None
        ):
            return response(
                {"error": "monitoring_disabled"},
                503,
            )

        authorization = request.headers.get(
            "Authorization", ""
        )

        if not authorization.startswith("Bearer "):
            return response(
                {"error": "unauthorized"},
                403,
            )

        token = authorization[7:]

        with lock:
            device = authorized_device(
                device_id, token, request
            )

            if device is None:
                return response(
                    {"error": "unauthorized"},
                    403,
                )

        device_uuid = request.headers.get(
            "X-Device-UUID", ""
        )

        try:
            revision = int(
                request.headers.get("X-Device-Revision", "")
            )
        except ValueError:
            return response(
                {"error": "invalid_revision"},
                400,
            )

        if (
            device_uuid != device["device_uuid"]
            or revision != device["revision"]
        ):
            return response(
                {"error": "device_mismatch"},
                403,
            )

        if request.headers.get("Content-Type") != "image/jpeg":
            return response(
                {"error": "invalid_content_type"},
                415,
            )

        data = bytearray()

        try:
            async with asyncio.timeout(5):
                async for chunk in request.stream():
                    if len(data) + len(chunk) > MAX_FRAME_BYTES:
                        return response(
                            {"error": "frame_too_large"},
                            413,
                        )

                    data.extend(chunk)

        except TimeoutError:
            return response(
                {"error": "request_timeout"},
                408,
            )

        with lock:
            device = authorized_device(
                device_id, token, request
            )

            if device is None:
                return response(
                    {"error": "unauthorized"},
                    403,
                )

            try:
                frame = monitor_store.put(
                    device,
                    device_uuid,
                    revision,
                    bytes(data),
                )

            except PermissionError:
                return response(
                    {"error": "unauthorized"},
                    403,
                )

            except ValueError:
                return response(
                    {"error": "invalid_frame"},
                    400,
                )

        return response({
            "status": "received",
            "device_id": frame.device_id,
            "captured_at": frame.captured_at,
        })

    return app


def build_receiver(
    host,
    port=MONITOR_PORT,
    *,
    monitor_store=None,
    monitor_auth=None,
    device_lookup=None,
    shared_lock=None,
    monitor_manager=None,
    uuid_lookup=None,
):
    address = validate_local_monitor_host(host)

    ensure_monitor_certificate(address)

    certificate, private_key = monitor_tls_paths(address)

    for path in (certificate, private_key):
        if not path.is_file():
            raise FileNotFoundError(path)

    app = create_receiver_app(
        monitor_store,
        monitor_auth,
        device_lookup,
        shared_lock=shared_lock,
        enforce_source_ip=True,
        monitor_manager=monitor_manager,
        uuid_lookup=uuid_lookup,
    )

    config = uvicorn.Config(
        app,
        host=str(address),
        port=port,
        ssl_certfile=str(certificate),
        ssl_keyfile=str(private_key),
        ssl_version=ssl.PROTOCOL_TLS_SERVER,
        proxy_headers=False,
        access_log=False,
        limit_concurrency=32,
        timeout_keep_alive=5,
    )

    return uvicorn.Server(config)