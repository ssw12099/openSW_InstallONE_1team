"""First-use ownership and durable authentication, with temporary data only."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from installone.security import OperatorAuth, operator_path
from installone.settings import Settings
from installone.web import create_app

PASSWORD = 'operator-test-long-password'


class OperatorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.auth = OperatorAuth(operator_path(self.root / 'db', 'mock'))

    def test_durable_session_is_hashed_bounded_and_has_absolute_eight_hour_expiry(self):
        self.auth.configure(PASSWORD)
        with patch('installone.security.time', return_value=1000):
            first = self.auth.login(PASSWORD)
        other = OperatorAuth(self.auth.path)
        with patch('installone.security.time', return_value=1000 + self.auth.LIFETIME - 1):
            self.assertTrue(other.authenticated(first))
        self.assertNotIn(first.encode(), self.auth.path.with_name('operator-sessions.sqlite3').read_bytes())
        with patch('installone.security.time', return_value=1000 + self.auth.LIFETIME):
            self.assertFalse(other.authenticated(first))
        sessions = [other.login(PASSWORD) for _ in range(9)]
        self.assertFalse(self.auth.authenticated(sessions[0]))
        self.assertTrue(all(self.auth.authenticated(value) for value in sessions[1:]))
        self.auth.logout(sessions[-1])
        self.assertFalse(other.authenticated(sessions[-1]))

    def test_mock_and_real_passwords_sessions_and_resets_are_separate(self):
        self.auth.configure(PASSWORD)
        mock_session = self.auth.login(PASSWORD)
        legacy = self.root / 'operator.json'
        legacy.write_bytes(self.auth.path.read_bytes())
        app = create_app(self.root / 'real-db', Settings(executor='ssh', env_path=self.root / '.env'), setup_token='real-setup')
        with TestClient(app, base_url='http://127.0.0.1') as client:
            client.cookies.set(self.auth.COOKIE, mock_session, domain='127.0.0.1', path='/')
            status = client.get('/api/auth/status').json()
            self.assertEqual(status['mode'], 'ssh')
            self.assertFalse(status['configured'])
            self.assertFalse(status['authenticated'])
            headers = {'X-InstallONE-Token': status['token'], 'X-InstallONE-Setup': 'real-setup'}
            real_password = PASSWORD + '-real'
            self.assertEqual(client.post('/api/auth/setup', json={'password':real_password,'confirmation':real_password}, headers=headers).status_code, 200)
            real_auth = app.state.auth
            self.assertNotEqual(real_auth.path, self.auth.path)
            self.assertIsNone(real_auth.login(PASSWORD))
            self.assertIsNone(self.auth.login(real_password))
            self.assertFalse(real_auth.authenticated(mock_session))
            real_session = client.cookies.get(real_auth.COOKIE)
            self.assertFalse(self.auth.authenticated(real_session))
            self.auth.configure(PASSWORD + '-new')
            self.assertTrue(real_auth.authenticated(real_session))
            self.assertFalse(self.auth.authenticated(mock_session))
            self.assertTrue(legacy.exists(), 'Shared legacy credentials must not be silently adopted or deleted')

    def test_password_replacement_revokes_persisted_sessions(self):
        self.auth.configure(PASSWORD)
        session = self.auth.login(PASSWORD)
        OperatorAuth(self.auth.path).configure(PASSWORD + '-new')
        self.assertFalse(OperatorAuth(self.auth.path).authenticated(session))
        self.assertIsNone(self.auth.login(PASSWORD))

    def test_launcher_setup_link_uses_selected_mode(self):
        import server
        db = self.root / 'runtime' / 'test.sqlite3'
        OperatorAuth(operator_path(db, 'mock')).configure(PASSWORD)
        with patch.object(server, 'ROOT', self.root), patch.object(server, 'Settings', side_effect=lambda ai, executor: Settings(ai, executor, self.root / '.env')):
            for executor, needs_setup in [('mock', False), ('ssh', True)]:
                launcher, url = server.build_server(db, executor=executor)
                self.assertEqual('#setup=' in url, needs_setup)
                self.assertEqual(launcher.config.app.state.auth.path.resolve(), operator_path(db, executor).resolve())

    def test_two_initializers_cannot_overwrite_password(self):
        def initialize(password):
            try:
                OperatorAuth(self.auth.path).configure(password, initial=True)
                return password
            except FileExistsError:
                return None
        with ThreadPoolExecutor(2) as pool:
            values = list(pool.map(initialize, [PASSWORD, PASSWORD + '-other']))
        winners = [value for value in values if value]
        self.assertEqual(len(winners), 1)
        self.assertIsNotNone(self.auth.login(winners[0]))

    def test_setup_capability_csrf_expiry_and_one_time_use(self):
        app = create_app(self.root / 'db', Settings(env_path=self.root / '.env'), setup_token='only-launcher-knows')
        with TestClient(app, base_url='http://127.0.0.1') as client:
            status = client.get('/api/auth/status')
            self.assertNotIn('only-launcher-knows', status.text)
            headers = {'X-InstallONE-Token': status.json()['token'], 'X-InstallONE-Setup': 'only-launcher-knows'}
            body = {'password': PASSWORD, 'confirmation': PASSWORD}
            self.assertEqual(client.post('/api/auth/setup', json=body).status_code, 401)
            self.assertEqual(client.post('/api/auth/setup', json=body, headers={'X-InstallONE-Setup': 'only-launcher-knows'}).status_code, 403)
            self.assertEqual(client.post('/api/auth/setup', json=body, headers={**headers, 'Origin': 'https://evil.invalid'}).status_code, 403)
            self.assertFalse(self.auth.path.exists())
            self.assertEqual(client.post('/api/auth/setup', json={**body, 'confirmation': PASSWORD + 'x'}, headers=headers).status_code, 400)
            self.assertEqual(client.post('/api/auth/setup', json=body, headers=headers).status_code, 200)
            revision = self.auth.path.read_bytes()
            self.assertEqual(client.post('/api/auth/setup', json={**body, 'password': PASSWORD + 'x', 'confirmation': PASSWORD + 'x'}, headers=headers).status_code, 409)
            self.assertEqual(self.auth.path.read_bytes(), revision)
            self.assertEqual(client.get('/api/catalog').status_code, 200)
        app = create_app(self.root / 'unconfigured/db', Settings(env_path=self.root / '.env'), setup_token='expired')
        with TestClient(app, base_url='http://127.0.0.1') as client:
            with patch('installone.web.monotonic', return_value=10**15):
                token = client.get('/api/auth/status').json()['token']
                self.assertEqual(client.post('/api/auth/setup', json=body, headers={'X-InstallONE-Token':token, 'X-InstallONE-Setup':'expired'}).status_code, 401)
            self.assertFalse(app.state.auth.path.exists())

    def test_password_change_checks_current_password_and_revokes_other_browsers(self):
        self.auth.configure(PASSWORD)
        previous = self.auth.login(PASSWORD)
        app = create_app(self.root / 'db', Settings(env_path=self.root / '.env'))
        with TestClient(app, base_url='http://127.0.0.1') as client:
            client.cookies.set(self.auth.COOKIE, previous)
            headers = {'X-InstallONE-Token':client.get('/api/auth/status').json()['token']}
            body = {'current_password': 'wrong', 'password': PASSWORD + '-new', 'confirmation': PASSWORD + '-new'}
            self.assertEqual(client.post('/api/auth/password', json=body, headers=headers).status_code, 400)
            self.assertTrue(self.auth.authenticated(previous))
            self.assertEqual(client.post('/api/auth/password', json={**body, 'current_password': PASSWORD}, headers=headers).status_code, 200)
            self.assertFalse(self.auth.authenticated(previous))
            self.assertEqual(client.get('/api/catalog').status_code, 401)
