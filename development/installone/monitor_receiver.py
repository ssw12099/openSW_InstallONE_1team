"""HTTPS receiver for approved InstallONE monitoring sessions."""

import asyncio
import ipaddress
import ssl

from threading import RLock

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

import uvicorn

from .settings import ROOT
from .monitoring import MAX_FRAME_BYTES


MONITOR_PORT = 8766
TLS_FOLDER = ROOT / "runtime" / "monitoring" / "tls"


def create_receiver_app(
    monitor_store=None,
    monitor_auth=None,
    device_lookup=None,
    *,
    shared_lock=None,
    enforce_source_ip=False,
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
):
    address = ipaddress.IPv4Address(host)

    if address != ipaddress.IPv4Address("192.168.120.1"):
        raise ValueError(
            "Only the approved VMware host is allowed."
        )

    certificate = TLS_FOLDER / "monitor-cert.pem"
    private_key = TLS_FOLDER / "monitor-key.pem"

    for path in (certificate, private_key):
        if not path.is_file():
            raise FileNotFoundError(path)

    app = create_receiver_app(
        monitor_store,
        monitor_auth,
        device_lookup,
        shared_lock=shared_lock,
        enforce_source_ip=True,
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