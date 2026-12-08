"""Tests for the local monitoring operator API."""

import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from installone.monitor_api import (
    MonitoringManager,
    create_monitor_router,
)


class MonitorAPITests(unittest.TestCase):

    def setUp(self):
        self.manager = MonitoringManager()
        self.authorized = True

        self.device = {
            "id": "test-pc-01",
            "lab_id": "test-lab",
            "device_uuid": "12345678-1234-4321-8765-123456789012",
            "revision": 1,
            "host": "192.168.120.128",
            "approved_test_vm": True,
        }

        self.devices = [self.device]
        self.client = self.create_client()

    def create_client(self, enabled=True):
        app = FastAPI()

        app.include_router(
            create_monitor_router(
                self.manager,
                lambda: self.devices,
                enabled=enabled,
                authorize=lambda request: self.authorized,
            )
        )

        return TestClient(app)

    def start(self, approved=True):
        return self.client.post(
            "/api/monitoring/start/test-pc-01",
            json={"approved": approved},
        )

    def test_authorized_operator_can_start(self):
        response = self.start()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["token"])
        self.assertEqual(response.json()["expires_in"], 3600)

    def test_unauthorized_operator_cannot_start(self):
        self.authorized = False

        self.assertEqual(
            self.start().status_code, 401
        )

        self.assertFalse(
            self.manager.auth.active(self.device)
        )

    def test_explicit_approval_required(self):
        self.assertEqual(
            self.start(approved=False).status_code,
            403,
        )

    def test_unapproved_device_cannot_start(self):
        self.device["approved_test_vm"] = False

        self.assertEqual(
            self.start().status_code, 403
        )

    def test_disabled_monitoring_cannot_start(self):
        self.client = self.create_client(enabled=False)

        self.assertEqual(
            self.start().status_code, 503
        )

    def test_unknown_device_cannot_start(self):
        self.devices.clear()

        self.assertEqual(
            self.start().status_code, 404
        )

    def test_revoked_device_cannot_restart(self):
        response = self.start()
        self.assertEqual(response.status_code, 200)

        old_token = response.json()["token"]

        self.device["approved_test_vm"] = False

        self.manager.reconcile(self.devices)

        self.assertFalse(
            self.manager.auth.verify(
                self.device, old_token
            )
        )

        self.assertEqual(
            self.start().status_code, 403
        )

    def test_registration_change_invalidates_token(self):
        response = self.start()
        self.assertEqual(response.status_code, 200)

        old_token = response.json()["token"]

        self.device["revision"] = 2

        self.manager.reconcile(self.devices)

        self.assertFalse(
            self.manager.auth.verify(
                self.device, old_token
            )
        )

    def test_removed_device_invalidates_token(self):
        response = self.start()
        self.assertEqual(response.status_code, 200)

        old_token = response.json()["token"]

        self.devices.clear()
        self.manager.reconcile(self.devices)

        self.assertFalse(
            self.manager.auth.verify(
                self.device, old_token
            )
        )

    def test_unauthorized_operator_cannot_read_image(self):
        self.authorized = False

        response = self.client.get(
            "/api/monitoring/image/test-pc-01"
        )

        self.assertEqual(response.status_code, 401)

    def test_stop_invalidates_token(self):
        response = self.start()
        self.assertEqual(response.status_code, 200)

        token = response.json()["token"]

        response = self.client.post(
            "/api/monitoring/stop/test-pc-01",
            json={},
        )

        self.assertEqual(response.status_code, 200)

        self.assertFalse(
            self.manager.auth.verify(
                self.device, token
            )
        )

    def test_stop_all_invalidates_token(self):
        response = self.start()
        self.assertEqual(response.status_code, 200)

        token = response.json()["token"]

        response = self.client.post(
            "/api/monitoring/stop-all",
            json={},
        )

        self.assertEqual(response.status_code, 200)

        self.assertFalse(
            self.manager.auth.verify(
                self.device, token
            )
        )

    def test_invalid_request_body(self):
        response = self.client.post(
            "/api/monitoring/start/test-pc-01",
            content="{invalid",
            headers={
                "Content-Type": "application/json"
            },
        )

        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()