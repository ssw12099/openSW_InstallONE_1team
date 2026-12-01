import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

from installone.onboarding import Enrollment, EnrollmentInput, KitRequest, controller_keys, enroll, key_fingerprint, kit
from installone.settings import Settings
from installone.storage import Store


def public(byte):
    return 'ssh-ed25519 ' + base64.b64encode(b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + byte * 32).decode()


class AccessKeyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.folder = self.root / 'runtime/connections'
        self.folder.mkdir(parents=True)
        self.settings = Settings(env_path=self.root / '.env')
        from kit_fixture import template
        template(self.root)
        assets = patch('installone.onboarding.ASSETS', self.root)
        assets.start()
        self.addCleanup(assets.stop)
        self.store = Store(self.root / 'db', demo=True)
        self.old, self.new = public(b'a'), public(b'b')
        for name, key in [('controller_ed25519', self.old), ('controller_new', self.new)]:
            (self.folder / name).write_text('PRIVATE-DO-NOT-EXPORT')
            (self.folder / (name + '.pub')).write_text(key)
        self.record = dict(seat=8, device_uuid=str(uuid.uuid4()), host='192.168.50.18', approved_test_vm=True,
                           user='labadmin', host_key=public(b'c'))

    def save(self, **fields):
        return enroll(self.settings, self.store, 'demo', EnrollmentInput(devices=[Enrollment(**self.record, **fields)], trusted_files=True))

    def test_key_listing_waits_for_incomplete_key_generation(self):
        from concurrent.futures import ThreadPoolExecutor, TimeoutError
        from threading import Event
        from installone.onboarding import enrollment_lock
        started = Event()
        def read():
            started.set()
            return controller_keys(self.settings)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with enrollment_lock(self.folder):
                key = self.folder / 'controller_creating'
                key.write_text('PRIVATE-DO-NOT-EXPORT')
                key.with_suffix('.pub').write_text('incomplete')
                future = pool.submit(read)
                self.assertTrue(started.wait(2))
                try:
                    with self.assertRaises(TimeoutError):
                        future.result(timeout=.05)
                finally:
                    key.with_suffix('.pub').write_text(public(b'd'))
            self.assertIn('controller_creating', [key['id'] for key in future.result(timeout=2)['keys']])

    def test_rotation_switches_only_imported_devices_then_revoke_preserves_new_key(self):
        self.save(controller_key=self.old, controller_keys=[self.old])
        alias = 'kit_' + self.record['device_uuid'].replace('-', '')
        self.assertTrue(self.settings.credentials()[alias]['identity_file'].endswith('controller_ed25519'))
        self.save(controller_key=self.new, controller_keys=[self.old, self.new])
        self.assertTrue(self.settings.credentials()[alias]['identity_file'].endswith('controller_new'))
        self.save(revoked_key=self.old, controller_keys=[self.new])
        self.assertTrue(self.settings.credentials()[alias]['identity_file'].endswith('controller_new'))
        self.assertTrue((self.folder / 'controller_ed25519').is_file())
        info = controller_keys(self.settings)
        self.assertNotIn('PRIVATE-DO-NOT-EXPORT', json.dumps(info))
        self.assertNotIn('identity_file', json.dumps(info))
        self.assertEqual(info['reports'][self.record['device_uuid']]['revoked_fingerprint'], key_fingerprint(self.old))

    def test_revoke_active_key_removes_local_credential_but_preserves_device_and_blocks_locked_pc(self):
        self.save(controller_key=self.old, controller_keys=[self.old])
        device = next(d for d in self.store.catalog()['devices'] if d['device_uuid'] == self.record['device_uuid'])
        with self.store.connect(write=True) as db:
            db.execute('INSERT INTO locks VALUES(?,?)', (device['id'], 'fixture'))
        before = (self.folder / 'connections.json').read_bytes()
        with self.assertRaises(ValueError):
            self.save(revoked_key=self.old, controller_keys=[])
        self.assertEqual(before, (self.folder / 'connections.json').read_bytes())
        with self.store.connect(write=True) as db:
            db.execute('DELETE FROM locks')
        self.save(revoked_key=self.old, controller_keys=[])
        self.assertEqual(self.settings.managed_credentials(), {})
        device = next(d for d in self.store.catalog()['devices'] if d['id'] == device['id'])
        self.assertEqual(device['readiness']['status'], 'configuration_error')
        self.save(revoked_key=self.old, controller_keys=[])

    def test_invalid_key_paths_receipts_and_unknown_keys_are_rejected(self):
        for identifier in ('../private', 'controller_x.pub', 'C:/private'):
            with self.assertRaises(ValueError):
                KitRequest(controller_ip='192.168.50.2', key_id=identifier)
        with self.assertRaises(ValueError):
            self.save(controller_key=self.new, controller_keys=[self.old])
        with self.assertRaises(ValueError):
            self.save(controller_key=self.old, revoked_key=self.old)
        with self.assertRaises(ValueError):
            self.save(controller_key=public(b'd'))
        self.save(controller_key=self.old, controller_keys=[self.old])
        with self.assertRaises(ValueError):
            self.save(revoked_key=self.old, controller_keys=[self.old])

    def test_revoke_download_is_pending_until_target_receipt(self):
        self.save(controller_key=self.old, controller_keys=[self.old])
        with patch('installone.onboarding.local_addresses', return_value=['192.168.50.2']):
            kit(self.settings, '192.168.50.2', mode='revoke_controller')
        info = controller_keys(self.settings)
        self.assertIn(key_fingerprint(self.old), info['revocations'])
        self.assertIsNone(info['reports'][self.record['device_uuid']]['revoked_fingerprint'])

    def test_authenticated_web_cannot_list_generate_or_export_key_tools(self):
        from fastapi.testclient import TestClient
        from auth_fixture import login
        from installone.web import create_app
        for mode in ('mock', 'ssh'):
            with self.subTest(mode=mode):
                settings = Settings(executor=mode, env_path=self.root / '.env')
                app = create_app(self.root / f'{mode}.sqlite3', settings)
                with TestClient(app, base_url='http://127.0.0.1') as client, \
                     patch('installone.onboarding.create_controller_key') as create_key, \
                     patch('installone.onboarding.kit') as make_kit:
                    login(client)
                    headers = {'X-InstallONE-Token': client.get('/api/catalog').json()['token']}
                    info = client.get('/api/setup')
                    self.assertEqual(info.status_code, 200)
                    self.assertEqual(set(info.json()), {'executable'})
                    self.assertEqual(client.post('/api/setup/keys', json={}, headers=headers).status_code, 404)
                    for purpose in ('prepare', 'add_controller', 'rotate_controller', 'revoke_controller'):
                        response = client.post('/api/setup/kit', headers=headers, json={
                            'controller_ip': '192.168.50.2', 'mode': purpose, 'key_id': 'controller_new',
                            'previous_key_id': 'controller_ed25519'})
                        self.assertEqual(response.status_code, 404)
                    create_key.assert_not_called()
                    make_kit.assert_not_called()
                self.assertEqual((self.folder / 'controller_ed25519').read_text(), 'PRIVATE-DO-NOT-EXPORT')
