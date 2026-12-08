"""Lifecycle management for the test monitoring receiver."""

import threading

from time import monotonic, sleep

from .monitor_receiver import build_receiver


class MonitorRuntime:

    def __init__(self, manager, device_lookup, get_devices):
        self.manager = manager
        self.device_lookup = device_lookup
        self.get_devices = get_devices

        self.server = None
        self.thread = None
        self.cleanup_thread = None
        self.stopped = threading.Event()

    @property
    def running(self):
        return bool(
            self.server
            and self.server.started
            and self.thread
            and self.thread.is_alive()
            and not self.server.should_exit
        )

    def cleanup_loop(self):
        while not self.stopped.wait(2.0):
            try:
                with self.manager.lock:
                    if not self.running:
                        self.manager.clear()
                        return

                    self.manager.reconcile(
                        self.get_devices()
                    )

            except Exception:
                self.manager.clear()

    def lookup_uuid(self, value):
        from uuid import UUID

        try:
            value = str(UUID(value))
        except (ValueError, TypeError, AttributeError):
            return None

        matches = [
            device
            for device in self.get_devices()
            if device.get("device_uuid") == value
        ]

        return matches[0] if len(matches) == 1 else None

    def start(self, host, port=8766):
        if self.thread and self.thread.is_alive():
            raise RuntimeError(
                "Monitoring receiver already running."
            )

        self.stopped.clear()

        self.server = build_receiver(
            host,
            port,
            monitor_store=self.manager.store,
            monitor_auth=self.manager.auth,
            device_lookup=self.device_lookup,
            shared_lock=self.manager.lock,
            monitor_manager=self.manager,
            uuid_lookup=self.lookup_uuid,
        )

        self.thread = threading.Thread(
            target=self.server.run,
            name="installone-monitoring",
            daemon=True,
        )

        self.thread.start()

        deadline = monotonic() + 10

        while monotonic() < deadline:
            if self.running:
                self.cleanup_thread = threading.Thread(
                    target=self.cleanup_loop,
                    name="installone-monitoring-cleanup",
                    daemon=True,
                )

                self.cleanup_thread.start()
                return

            if not self.thread.is_alive():
                break

            sleep(0.1)

        self.stop()

        raise RuntimeError(
            "Monitoring receiver failed to start."
        )

    def stop(self):
        self.stopped.set()

        if self.server:
            self.server.should_exit = True

        self.manager.clear()

        if self.cleanup_thread and self.cleanup_thread.is_alive():
            self.cleanup_thread.join(timeout=10)

        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=10)

        self.manager.clear()

        if self.thread and self.thread.is_alive():
            raise RuntimeError(
                "Monitoring receiver failed to stop."
            )

        if self.cleanup_thread and self.cleanup_thread.is_alive():
            raise RuntimeError(
                "Monitoring cleanup failed to stop."
            )

        self.server = None
        self.thread = None
        self.cleanup_thread = None