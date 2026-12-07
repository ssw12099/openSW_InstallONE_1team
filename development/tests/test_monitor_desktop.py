"""Test monitoring launcher controls without network or AI calls."""
import io
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch
import zipfile


@unittest.skipUnless(sys.platform == 'win32', 'Windows operator launcher')
class MonitorDesktopTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        import desktop
        self.desktop = desktop
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        folder = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.path = Path(folder).resolve()
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        def mock(name, **kwargs):
            return self.stack.enter_context(patch.object(desktop, name, **kwargs))
        mock('ROOT', new=self.path)
        mock('CONFIG', new=self.path / 'launcher.json')
        self.config = mock('load_config', return_value={
            'mode': 'mock', 'db': 'runtime/mock.sqlite3',
            'real_setup_complete': True,
        })
        mock('prepare_startup')
        mock('private_directory')
        self.certificate = mock('ensure_monitor_certificate')
        self.server = Mock()
        self.build = mock('build_server', return_value=(self.server, 'http://127.0.0.1:8765/'))
        self.network = self.stack.enter_context(patch.object(desktop.socket, 'socket'))
        self.network.return_value.__enter__.return_value.connect_ex.return_value = 1
        self.thread = self.stack.enter_context(patch.object(desktop.threading, 'Thread'))
        self.confirm = self.stack.enter_context(patch.object(desktop.messagebox, 'askyesno', return_value=True))
        self.info = self.stack.enter_context(patch.object(desktop.messagebox, 'showinfo'))
        self.error = self.stack.enter_context(patch.object(desktop.messagebox, 'showerror'))
        self.save = self.stack.enter_context(patch.object(desktop.filedialog, 'asksaveasfilename'))
        self.addresses = mock(
            'monitor_addresses',
            return_value=['192.168.120.1', '192.168.56.1'],
        )
        self.app = desktop.Desktop(self.root)

    def real(self, enabled=True):
        self.app.mode.set('실제 운영')
        self.app.db.set('runtime/ssh.sqlite3')
        self.app.monitor_enabled.set(enabled)
        self.app.monitor_host.set('192.168.120.1')

    def run_worker(self):
        self.thread.return_value.start.assert_called_once()
        self.thread.call_args.kwargs['target']()
        self.server.run.assert_called_once()

    def assert_not_started(self):
        self.thread.assert_not_called()
        self.build.assert_not_called()
        self.assertIsNone(self.app.thread)

    def test_default_disabled(self):
        self.assertFalse(self.app.monitor_enabled.get())

    def test_reopened_disabled(self):
        self.real()
        self.config.return_value = {'mode': 'ssh', 'db': 'runtime/ssh.sqlite3', 'real_setup_complete': True}
        reopened = self.desktop.Desktop(self.root)
        self.assertFalse(reopened.monitor_enabled.get())

    def test_mock_without_monitoring(self):
        self.app.start()
        self.run_worker()
        self.build.assert_called_once_with(self.app.path(), 'mock', 'mock', monitor_host=None)
        self.certificate.assert_not_called()
        self.confirm.assert_not_called()

    def test_mock_monitoring_blocked(self):
        self.app.monitor_enabled.set(True)
        self.app.start()
        self.assert_not_started()
        self.info.assert_called_once()
        self.certificate.assert_not_called()

    def test_real_without_monitoring(self):
        self.real(False)
        self.app.start()
        self.run_worker()
        self.build.assert_called_once_with(self.app.path(), 'haigpt', 'ssh', monitor_host=None)
        self.certificate.assert_not_called()
        self.confirm.assert_not_called()

    def test_real_with_monitoring(self):
        self.real()
        self.app.start()
        self.run_worker()
        self.confirm.assert_called_once()
        self.certificate.assert_called_once_with('192.168.120.1')
        self.build.assert_called_once_with(self.app.path(), 'haigpt', 'ssh', monitor_host='192.168.120.1')

    def test_alternate_monitor_address(self):
        self.real()
        self.app.monitor_host.set('192.168.56.1')
        self.app.start()
        self.run_worker()
        self.certificate.assert_called_once_with('192.168.56.1')
        self.build.assert_called_once_with(
            self.app.path(), 'haigpt', 'ssh',
            monitor_host='192.168.56.1',
        )

    def test_missing_monitor_address_blocks_start(self):
        self.real()
        self.app.monitor_host.set('')
        self.app.start()
        self.assert_not_started()
        self.certificate.assert_not_called()
        self.error.assert_called_once()

    def test_nonlocal_monitor_address_blocks_start(self):
        self.real()
        self.app.monitor_host.set('192.168.99.1')
        self.app.start()
        self.assert_not_started()
        self.certificate.assert_not_called()

    def test_refresh_removes_unavailable_address(self):
        self.real()
        self.addresses.return_value = ['192.168.56.1']
        self.app.refresh_monitor_addresses()
        self.assertEqual(
            self.app.monitor_host.get(), '192.168.56.1'
        )

    def test_monitoring_consent_cancelled(self):
        self.real()
        self.confirm.return_value = False
        self.app.start()
        self.assert_not_started()
        self.certificate.assert_not_called()

    def test_certificate_failure_blocks_start(self):
        self.real()
        self.certificate.side_effect = ValueError('certificate fixture error')
        self.app.start()
        self.assert_not_started()
        self.error.assert_called_once()
        self.assertIn('certificate fixture error', self.error.call_args.args[1])

    def test_running_disables_monitor_controls(self):
        self.app.controls(True)
        self.assertEqual(str(self.app.monitor_check['state']), 'disabled')
        self.assertFalse(
            hasattr(self.app, "export_monitor_agent")
        )

    def test_stopped_enables_monitor_controls(self):
        self.app.controls(True)
        self.app.controls(False)
        self.assertEqual(str(self.app.monitor_check['state']), 'normal')

    def test_legacy_export_removed(self):
        self.assertFalse(
            hasattr(self.app, "monitor_export")
        )
        self.assertFalse(
            hasattr(self.app, "export_monitor_agent")
        )








if __name__ == '__main__':
    unittest.main()
