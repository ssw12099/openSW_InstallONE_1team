import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from installone.settings import Settings
from installone.storage import Store
from test_access_keys import public


@unittest.skipUnless(sys.platform == 'win32', 'Windows key management window')
class DesktopKeyTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from installone.desktop_keys import AccessKeyWindow
        from kit_fixture import template
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.keys = self.folder / 'runtime/connections'
        self.keys.mkdir(parents=True)
        self.old, self.new = public(b'a'), public(b'b')
        for name, key in [('controller_old', self.old), ('controller_new', self.new)]:
            (self.keys / name).write_text('PRIVATE-NOT-FOR-EXPORT')
            (self.keys / (name + '.pub')).write_text(key)
        template(self.folder)
        self.store = Store(self.folder / 'runtime/ssh.sqlite3', demo=True)
        self.settings = Settings(executor='ssh', env_path=self.folder / '.env')
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.close_gui)
        self.addresses = patch('installone.desktop_keys.local_addresses', return_value=['192.168.50.2'])
        self.addresses.start()
        self.addCleanup(self.addresses.stop)
        self.window = AccessKeyWindow(self.root, self.settings, self.store.path)
        self.window.withdraw()

    def close_gui(self):
        import gc
        if getattr(self, 'window', None):
            self.window.destroy()
            self.window = None
        self.root.destroy()
        self.root = None
        gc.collect()

    def test_public_export_and_native_tools_keep_private_keys_local(self):
        import io
        import zipfile
        from installone.desktop_keys import PURPOSES
        from installone.onboarding import key_fingerprint
        self.assertEqual(self.window.address.get(), '192.168.50.2')
        self.window.key_id.set('controller_new')
        self.window.show_key()
        with patch('installone.desktop_keys.filedialog.asksaveasfilename', return_value=str(self.folder / 'export.pub')):
            self.window.export_public()
        self.assertEqual((self.folder / 'export.pub').read_text().strip(), self.new)
        self.window.address.set('192.168.50.2')
        self.assertTrue(self.window.include_monitor.get())
        self.window.include_monitor.set(False)
        self.window.previous.set('controller_old')
        with patch('installone.onboarding.local_addresses', return_value=['192.168.50.2']), \
             patch('installone.onboarding.ASSETS', self.folder), \
             patch('installone.desktop_keys.messagebox.askyesno', return_value=True):
            for title, mode in PURPOSES.items():
                self.window.purpose.set(title)
                destination = self.folder / (mode + '.zip')
                with patch('installone.desktop_keys.filedialog.asksaveasfilename', return_value=str(destination)):
                    self.window.save_kit()
                with zipfile.ZipFile(io.BytesIO(destination.read_bytes())) as archive:
                    config = json.loads(archive.read('_internal/pc-setup/setup.json'))
                    self.assertEqual(config['mode'], mode)
                    self.assertEqual(config['public_key'], self.new)
                    if mode == 'rotate_controller':
                        self.assertEqual(config['previous_public_key'], self.old)
                    self.assertTrue(all(b'PRIVATE-NOT-FOR-EXPORT' not in archive.read(name) for name in archive.namelist()))
        self.assertIn(key_fingerprint(self.new), self.window.info['revocations'])
        self.assertEqual(self.window.info['reports'], {}, 'Saving the revoke tool does not confirm revocation')

    def test_monitoring_default_applies_only_to_new_pc_setup(self):
        from installone.desktop_keys import PURPOSES
        self.window.key_id.set('controller_new')
        destination = self.folder / 'prepare.zip'
        with patch('installone.desktop_keys.kit', return_value=b'fixture') as kit, \
             patch('installone.desktop_keys.filedialog.asksaveasfilename', return_value=str(destination)):
            self.window.save_kit()
            self.assertEqual(kit.call_args.kwargs['monitor_host'], self.window.address.get())
            other_purpose = next(title for title, mode in PURPOSES.items() if mode == 'add_controller')
            self.window.purpose.set(other_purpose)
            self.window.show_purpose()
            self.assertFalse(self.window.monitor_options.winfo_manager())
            self.window.save_kit()
            self.assertIsNone(kit.call_args.kwargs['monitor_host'])
            self.window.purpose.set(next(iter(PURPOSES)))
            self.window.show_purpose()
            self.assertEqual(self.window.monitor_options.winfo_manager(), 'grid')
            self.window.include_monitor.set(False)
            self.window.save_kit()
            self.assertIsNone(kit.call_args.kwargs['monitor_host'])

    def test_cancel_and_invalid_selections_do_not_generate_tools(self):
        from installone.desktop_keys import PURPOSES
        self.window.key_id.set('controller_new')
        with patch('installone.desktop_keys.kit') as kit, \
             patch('installone.desktop_keys.filedialog.asksaveasfilename', return_value='') as choose, \
             patch('installone.desktop_keys.messagebox.askyesno', return_value=False):
            self.window.address.set('192.168.50.99')
            with self.assertRaisesRegex(ValueError, '주소'):
                self.window.save_kit()
            self.window.address.set('192.168.50.2')
            self.window.save_kit()
            for title, mode in PURPOSES.items():
                if mode == 'rotate_controller':
                    self.window.purpose.set(title)
                    with self.assertRaisesRegex(ValueError, '이전 키'):
                        self.window.save_kit()
                elif mode == 'revoke_controller':
                    self.window.purpose.set(title)
                    self.window.save_kit()
            choose.assert_called_once()
            kit.assert_not_called()

    def test_new_key_uses_native_action_and_preserves_existing_keys(self):
        def generate(settings):
            self.assertIs(settings, self.settings)
            (self.keys / 'controller_created').write_text('NEW-PRIVATE')
            (self.keys / 'controller_created.pub').write_text(public(b'd'))
            return {'key_id': 'controller_created'}
        with patch('installone.desktop_keys.messagebox.askyesno', return_value=True), \
             patch('installone.desktop_keys.create_controller_key', side_effect=generate) as create:
            self.window.new_key()
        create.assert_called_once()
        self.assertEqual(self.window.key_id.get(), 'controller_created')
        self.assertEqual((self.keys / 'controller_old').read_text(), 'PRIVATE-NOT-FOR-EXPORT')

    def test_key_status_distinguishes_pending_revoke_from_confirmed_receipt(self):
        from installone.desktop_keys import key_status
        from installone.onboarding import key_fingerprint
        device = self.store.catalog()['devices'][0]
        key = {'id': 'controller_new', 'fingerprint': key_fingerprint(self.new)}
        info = {'reports': {}, 'assignments': {}, 'revocations': {}}
        self.assertEqual(key_status(info, device, key), '적용 여부 미확인')
        info['assignments'][device['credential_id']] = key['id']
        self.assertEqual(key_status(info, device, key), '등록됨 · 연결 확인 필요')
        device['readiness'] = {'status': 'ready'}
        self.assertEqual(key_status(info, device, key), '연결 확인')
        info['revocations'][key['fingerprint']] = '2026-12-01T01:00:00Z'
        self.assertEqual(key_status(info, device, key), '회수 대기 · 결과 파일 필요')
        info['reports'][device['device_uuid']] = {'fingerprints': [], 'reported_at': '2026-12-01T02:00:00Z',
                                                'revoked_fingerprint': key['fingerprint']}
        self.assertEqual(key_status(info, device, key), '회수 확인')

    def test_launcher_allows_key_management_while_server_owns_database(self):
        import desktop
        from installone.security import database_lock
        app = desktop.Desktop.__new__(desktop.Desktop)
        app.monitor_host = Mock()
        app.monitor_host.get.return_value = ""
        app.root, app.mode, app.thread = Mock(), Mock(), None
        app.path = Mock(return_value=self.store.path)
        self.window.key_id.set('controller_new')
        with patch.object(desktop, 'AccessKeyWindow') as window, patch.object(desktop.messagebox, 'showinfo'):
            app.mode.get.return_value = '체험'
            app.access_keys()
            window.assert_not_called()
            app.mode.get.return_value = '실제 운영'
            app.thread = Mock()
            app.thread.is_alive.return_value = True
            with database_lock(self.store.path), patch.object(desktop.messagebox, 'showerror') as error:
                self.assertTrue(app.access_keys())
                self.window.refresh()
                self.assertEqual(len(self.window.table.get_children()), 4)
                error.assert_not_called()
            window.assert_called_once()
            app.root.wait_window.assert_called_once_with(window.return_value)

    def test_multiple_keys_require_selection_and_refresh_keeps_that_choice(self):
        self.assertEqual(self.window.key_id.get(), '')
        self.assertIn('처음 준비할 때', self.window.fingerprint.get())
        with self.assertRaisesRegex(ValueError, '키를 선택'):
            self.window.selected()
        self.window.key_id.set('controller_old')
        self.window.refresh()
        self.assertEqual(self.window.selected()['id'], 'controller_old')

    def test_first_setup_requires_next_button_and_close_cancels(self):
        from installone.desktop_keys import AccessKeyWindow
        import desktop
        self.window.destroy()
        self.window = None
        app = desktop.Desktop.__new__(desktop.Desktop)
        app.monitor_host = Mock()
        app.monitor_host.get.return_value = ""
        app.root, app.mode = self.root, Mock()
        app.mode.get.return_value = '실제 운영'
        app.path = Mock(return_value=self.store.path)
        for proceed in (False, True):
            with self.subTest(proceed=proceed), patch.object(desktop, 'Settings', return_value=self.settings):
                def close():
                    window = next(w for w in self.root.winfo_children() if isinstance(w, AccessKeyWindow))
                    self.assertFalse(window.completed)
                    if proceed:
                        frame = window.winfo_children()[0]
                        next(w for w in frame.winfo_children() if w.winfo_class() == 'TButton' and w['text'] == '다음: HAI-GPT 연결').invoke()
                    else:
                        window.destroy()
                self.root.after(10, close)
                self.assertEqual(app.access_keys(first_setup=True), proceed)
