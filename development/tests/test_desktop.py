"""Exercise launcher ownership without starting external services or opening windows."""
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(sys.platform == 'win32', 'Windows operator launcher')
class DesktopTests(unittest.TestCase):
    def test_one_owned_server_stops_before_controls_are_reenabled(self):
        import tkinter as tk
        import desktop
        class Server:
            started = False
            should_exit = False
            def run(self):
                self.started = True
                started.set()
                while not self.should_exit:
                    released.wait(.02)
        started, released = threading.Event(), threading.Event()
        server = Server()
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        def unexpected_dialog(title, message, **kwargs):
            self.fail(f'{title}: {message}')
        with tempfile.TemporaryDirectory() as folder:
            # Match settings.ROOT, including expansion of Windows short temp paths.
            path = Path(folder).resolve()
            network = Mock()
            network.__enter__ = Mock(return_value=network)
            network.__exit__ = Mock()
            network.connect_ex.return_value = 1
            with patch.object(desktop, 'ROOT', path), patch.object(desktop, 'CONFIG', path / 'runtime/launcher.json'), \
                 patch.object(desktop.socket, 'socket', return_value=network), \
                 patch.object(desktop, 'build_server', return_value=(server, 'http://127.0.0.1:8765/')) as build, \
                 patch.object(desktop.webbrowser, 'open') as browser, \
                 patch.object(desktop.messagebox, 'showerror', side_effect=unexpected_dialog), \
                 patch.object(desktop.messagebox, 'showinfo', side_effect=unexpected_dialog):
                app = desktop.Desktop(root)
                try:
                    app.start()
                    self.assertTrue(started.wait(2))
                    app.start()
                    build.assert_called_once()
                    app.poll()
                    browser.assert_called_once()
                    self.assertEqual(str(app.start_button['state']), 'disabled')
                    app.stop()
                    app.thread.join(timeout=2)
                    self.assertFalse(app.thread.is_alive())
                    app.poll()
                    self.assertEqual(str(app.start_button['state']), 'normal')
                    self.assertIsNone(app.thread)
                    self.assertTrue(desktop.CONFIG.exists())
                    self.assertEqual(desktop.load_config()['mode'], 'mock')
                finally:
                    server.should_exit = True
                    released.set()
                    if app.thread:
                        app.thread.join(timeout=2)

    def test_real_config_is_read_without_localized_mode_values(self):
        import desktop
        import json
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve()
            config = path / 'launcher.json'
            with patch.object(desktop, 'ROOT', path), patch.object(desktop, 'CONFIG', config):
                config.write_text(json.dumps({'mode':'ssh','db':'runtime/existing.sqlite3'}), encoding='utf-8')
                self.assertEqual(desktop.load_config(), {'mode':'ssh','db':'runtime/existing.sqlite3'})
                config.write_text(json.dumps({'mode':'?? ??','db':'runtime/existing.sqlite3'}), encoding='utf-8')
                with self.assertRaises(ValueError):
                    desktop.load_config()

    def test_damaged_record_restore_requires_confirmation_and_honors_cancel(self):
        import desktop
        for accept in (False, True):
            with self.subTest(accept=accept):
                app = desktop.Desktop.__new__(desktop.Desktop)
                app.root = Mock()
                app.path = Mock(return_value=Path('test.sqlite3'))
                with patch.object(desktop.filedialog, 'askopenfilename', return_value='backups/good.sqlite3'), \
                     patch.object(desktop.messagebox, 'askyesno', side_effect=[True, accept]), \
                     patch.object(desktop.messagebox, 'showinfo') as info, \
                     patch.object(desktop.messagebox, 'showerror') as error, \
                     patch.object(desktop, 'restore_records', side_effect=[desktop.RecoveryRequired('damaged'), None]) as restore:
                    app.restore()
                    self.assertEqual(restore.call_count, 2 if accept else 1)
                    if accept:
                        self.assertTrue(restore.call_args.kwargs['recovery_confirmed'])
                        info.assert_called_once()
                    else:
                        info.assert_not_called()
                    error.assert_not_called()
