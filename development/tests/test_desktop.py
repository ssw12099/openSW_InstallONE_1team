"""Exercise launcher ownership without starting external services or opening windows."""
import gc
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(sys.platform == 'win32', 'Windows operator launcher')
class DesktopTests(unittest.TestCase):
    def setUp(self):
        # Collect destroyed Tk objects before a later test starts a worker thread.
        self.addCleanup(gc.collect)

    def test_browser_and_password_reset_use_selected_mode(self):
        import tkinter as tk
        import desktop
        from installone.security import OperatorAuth, operator_path
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'record.sqlite3'
            mock = OperatorAuth(operator_path(db, 'mock'))
            mock.configure('mock-password-only')
            session = mock.login('mock-password-only')
            app = desktop.Desktop.__new__(desktop.Desktop)
            app.root, app.path = root, Mock(return_value=db)
            app.mode = tk.StringVar(value='실제 운영')
            app.server = Mock(started=True, should_exit=False)
            app.url = 'http://127.0.0.1:8765/#setup=fixture'
            with patch.object(desktop.webbrowser, 'open') as browser, patch.object(desktop.messagebox, 'showinfo'):
                app.open_browser()
                browser.assert_called_with(app.url)
                app.reset_password()
                dialog = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
                frame = dialog.winfo_children()[0]
                for entry in (w for w in frame.winfo_children() if w.winfo_class() == 'TEntry'):
                    entry.insert(0, 'real-password-only')
                next(w for w in frame.winfo_children() if w.winfo_class() == 'TButton').invoke()
                self.assertTrue(OperatorAuth(operator_path(db, 'ssh')).login('real-password-only'))
                self.assertTrue(mock.authenticated(session))
                app.open_browser()
                browser.assert_called_with('http://127.0.0.1:8765/')

    def test_first_launch_setup_retry_and_saved_launch(self):
        import tkinter as tk
        import desktop
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / 'launcher.json'
            with patch.object(desktop, 'CONFIG', config), patch.object(desktop.Desktop, 'start') as start, \
                 patch.object(desktop, 'save_ai_settings') as save_ai, \
                 patch.object(desktop, 'prepare_startup', side_effect=[ValueError('missing files'), None]) as prepare:
                app = desktop.Desktop(root)
                app.launch()
                dialog = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
                frame = dialog.winfo_children()[0]
                fields = next(w for w in frame.winfo_children() if w.winfo_class() == 'TFrame')
                for entry in (w for w in fields.winfo_children() if w.winfo_class() == 'TEntry'):
                    entry.delete(0, 'end')
                    entry.insert(0, 'anything for mock')
                button = next(w for w in frame.winfo_children() if w.winfo_class() == 'TButton' and w['text'] == '준비하고 시작')
                button.invoke()
                start.assert_not_called()
                self.assertFalse(config.exists())
                self.assertTrue(dialog.winfo_exists())
                button.invoke()
                start.assert_called_once()
                self.assertEqual(prepare.call_count, 2)
                save_ai.assert_not_called()
                self.assertFalse(config.exists())  # Saved only after the server actually starts.
                config.write_text('{}')
                start.reset_mock()
                app.launch()
                start.assert_not_called()  # Reopening waits for mode selection and Start.
                self.assertFalse(any(isinstance(w, tk.Toplevel) for w in root.winfo_children()))

    def test_preparation_checks_assets_and_real_requirements_without_installing(self):
        import desktop
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(desktop, 'ROOT', root), patch.object(desktop, 'ASSETS', root), \
                 patch.object(desktop, 'Settings') as settings, \
                 patch.object(desktop.shutil, 'which', return_value=None) as which:
                settings.return_value.env_path = root / '.env'
                settings.return_value.secrets.return_value = {}
                with self.assertRaisesRegex(ValueError, '프로그램 파일'):
                    desktop.prepare_startup(False)
                for name in ('frontend/dist/index.html', 'scripts/prepare_pc.ps1', 'scripts/python_task.ps1', 'scripts/winget_task.ps1', 'scripts/launch_tools.ps1'):
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch()
                desktop.prepare_startup(False)
                with self.assertRaisesRegex(ValueError, 'OpenSSH'):
                    desktop.prepare_startup(True)
                which.return_value = 'fixture-ssh'
                with self.assertRaises(desktop.AISetupRequired):
                    desktop.prepare_startup(True)
                settings.return_value.secrets.return_value = {'HAIGPT_API_KEY': 'fixture', 'HAIGPT_MODEL': 'fixture'}
                desktop.prepare_startup(True)
                self.assertFalse((root / 'runtime/launcher.json').exists())

    def test_first_real_setup_opens_connections_then_ai_before_starting_server(self):
        import json
        import tkinter as tk
        import desktop
        from installone.settings import Settings
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        for previous_mock, proceed in ((False, True), (True, True), (True, False)):
            with self.subTest(previous_mock=previous_mock, proceed=proceed), tempfile.TemporaryDirectory() as folder:
                path = Path(folder).resolve()
                config = path / 'runtime/launcher.json'
                if previous_mock:
                    config.parent.mkdir()
                    config.write_text(json.dumps({'mode': 'mock', 'db': 'runtime/mock.sqlite3'}))
                def prepare(real):
                    if real:
                        raise desktop.AISetupRequired('missing')
                with patch.object(desktop, 'ROOT', path), patch.object(desktop, 'CONFIG', config), \
                     patch.object(desktop, 'Settings', return_value=Settings(env_path=path / '.env')), \
                     patch.object(desktop, 'prepare_startup', side_effect=prepare), \
                     patch.object(desktop.socket, 'socket') as network, \
                     patch.object(desktop, 'save_ai_settings') as save, \
                     patch.object(desktop, 'build_server') as build:
                    network.return_value.__enter__.return_value.connect_ex.return_value = 1
                    app = desktop.Desktop(root)
                    app.mode.set('실제 운영')
                    app.db.set('runtime/ssh.sqlite3')
                    def keys(**kwargs):
                        self.assertEqual(kwargs, {'first_setup': True})
                        self.assertFalse(any(isinstance(w, tk.Toplevel) for w in root.winfo_children()))
                        save.assert_not_called()
                        build.assert_not_called()
                        return proceed
                    app.access_keys = Mock(side_effect=keys)
                    if previous_mock:
                        app.start()
                    else:
                        app.initial_setup()
                        dialog = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
                        frame = dialog.winfo_children()[0]
                        fields = next(w for w in frame.winfo_children() if w.winfo_class() == 'TFrame')
                        self.assertEqual(fields.winfo_manager(), '', 'Real mode must not ask for AI first')
                        next(w for w in frame.winfo_children() if w.winfo_class() == 'TButton' and w['text'] == '연결 준비').invoke()
                    app.access_keys.assert_called_once_with(first_setup=True)
                    dialogs = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)]
                    self.assertEqual(len(dialogs), int(proceed))
                    if proceed:
                        self.assertEqual(dialogs[0].title(), '2/2 · HAI-GPT 연결')
                        dialogs[0].destroy()
                    self.assertFalse(app.real_setup_complete)
                    self.assertIsNone(app.thread)
                    self.assertEqual(config.exists(), previous_mock)
                    save.assert_not_called()
                    build.assert_not_called()

    def test_missing_real_config_opens_setup_without_starting_server(self):
        import tkinter as tk
        import desktop
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve()
            network = Mock()
            network.__enter__ = Mock(return_value=network)
            network.__exit__ = Mock()
            network.connect_ex.return_value = 1
            with patch.object(desktop, 'ROOT', path), patch.object(desktop, 'CONFIG', path / 'runtime/launcher.json'), \
                 patch.object(desktop.socket, 'socket', return_value=network), \
                 patch.object(desktop, 'prepare_startup', side_effect=desktop.AISetupRequired('missing')), \
                 patch.object(desktop, 'build_server') as build, \
                 patch.object(desktop.Desktop, 'ai_settings') as setup, \
                 patch.object(desktop.messagebox, 'showerror') as error:
                app = desktop.Desktop(root)
                app.mode.set('실제 운영')
                app.real_setup_complete = True
                app.start()
                setup.assert_called_once_with(start_after_save=True)
                build.assert_not_called()
                error.assert_not_called()
                self.assertIsNone(app.thread)

    def test_ai_dialog_cancel_retry_save_and_manual_edit(self):
        import tkinter as tk
        import desktop
        from installone.settings import Settings
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        for action in ('cancel', 'auto', 'manual', 'first_cancel', 'first_auto'):
            with self.subTest(action=action), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / '.env'
                app = desktop.Desktop.__new__(desktop.Desktop)
                app.root = root
                app.start = Mock()
                app.real_setup_complete = False
                with patch.object(desktop, 'Settings', return_value=Settings(env_path=path)), \
                     patch.object(desktop.messagebox, 'showerror') as error:
                    app.ai_settings(start_after_save=action != 'manual', first_setup=action.startswith('first_'))
                    dialog = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
                    frame = dialog.winfo_children()[0]
                    if action.endswith('cancel'):
                        dialog.destroy()
                        self.assertFalse(path.exists())
                    else:
                        save = next(w for w in frame.winfo_children() if w.winfo_class() == 'TButton' and w['text'] in ('저장하고 시작', '설정 저장'))
                        save.invoke()  # Blank key stays in the dialog and never starts a server.
                        error.assert_called_once()
                        app.start.assert_not_called()
                        entries = [w for w in frame.winfo_children() if w.winfo_class() == 'TEntry']
                        entries[0].insert(0, 'fixture-only-key')
                        save.invoke()
                        self.assertEqual(Settings(env_path=path).secrets()['HAIGPT_API_KEY'], 'fixture-only-key')
                    self.assertEqual(app.start.call_count, 1 if action.endswith('auto') else 0)
                    self.assertEqual(app.real_setup_complete, action == 'first_auto')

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
                 patch.object(desktop, 'prepare_startup'), \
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
                    self.assertEqual(str(app.access_button['state']), 'normal')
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
                config.write_text(json.dumps({'mode':'ssh','db':'runtime/existing.sqlite3','real_setup_complete':'true'}), encoding='utf-8')
                with self.assertRaises(ValueError):
                    desktop.load_config()

    def test_real_setup_completion_survives_mock_session_and_reopening(self):
        import json
        import tkinter as tk
        import desktop
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve()
            config = path / 'runtime/launcher.json'
            config.parent.mkdir()
            for completed in (False, True):
                with self.subTest(completed=completed):
                    config.write_text(json.dumps({'mode':'ssh','db':'runtime/ssh.sqlite3','real_setup_complete':completed}))
                    with patch.object(desktop, 'ROOT', path), patch.object(desktop, 'CONFIG', config), \
                         patch.object(desktop.Desktop, 'initial_setup') as setup:
                        app = desktop.Desktop(root)
                        app.launch()
                        self.assertEqual(setup.call_count, int(not completed))
                        app.mode.set('체험')
                        app.db.set('runtime/mock.sqlite3')
                        app.thread = Mock()
                        app.server = Mock(started=True, should_exit=False)
                        app.open_browser = Mock()
                        app.poll()
                        self.assertEqual(desktop.load_config()['real_setup_complete'], completed)
                        reopened = desktop.Desktop(root)
                        self.assertEqual(reopened.real_setup_complete, completed)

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
