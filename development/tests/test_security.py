"""Local access and resource boundary regression tests. No external services."""
import asyncio
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from installone.settings import Settings
from installone.web import create_app
from auth_fixture import login, PASSWORD


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.app = create_app(self.root / 'db', Settings(env_path=self.root / '.env'))
        self.client = TestClient(self.app, base_url='http://127.0.0.1')
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def login(self):
        login(self.client)
        response = self.client.get('/api/catalog')
        self.assertEqual(response.status_code, 200)
        return response

    def test_direct_local_access_preserves_host_peer_and_origin_checks(self):
        for url in ('/api/catalog', '/api/jobs', '/api/setup'):
            self.assertEqual(self.client.get(url).status_code, 401)
        self.login()
        for url in ('/api/catalog', '/api/jobs', '/api/setup'):
            self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get('/api/catalog', headers={'Host':'untrusted.invalid'}).status_code, 403)
        token = self.login().json()['token']
        self.assertEqual(self.client.post('/api/labs', json={'name':'denied'},
            headers={'Origin':'https://untrusted.invalid','X-InstallONE-Token':token}).status_code, 403)
        remote = TestClient(self.app, base_url='http://127.0.0.1', client=('192.0.2.1', 50000))
        self.addCleanup(remote.close)
        self.assertEqual(remote.get('/api/catalog').status_code, 403)

    def test_direct_session_preserves_csrf(self):
        catalog = self.login()
        self.assertTrue(self.client.cookies.get('installone_session'))
        self.assertEqual(self.client.post('/api/labs', json={'name':'no csrf'}).status_code, 403)
        headers = {'X-InstallONE-Token': catalog.json()['token']}
        self.assertEqual(self.client.post('/api/labs', json={'name':'allowed'}, headers=headers).status_code, 200)

    def test_restart_revokes_sessions_and_invalidates_old_post_token(self):
        old_token = self.login().json()['token']
        other = create_app(self.root / 'other-db', Settings(env_path=self.root / '.env'))
        with TestClient(other, base_url='http://127.0.0.1') as client:
            client.cookies.update(self.client.cookies)
            self.assertEqual(client.get('/api/catalog').status_code, 401)
            login(client)
            self.assertEqual(client.get('/api/catalog').status_code, 200)
            self.assertEqual(client.post('/api/labs', json={'name':'old token'},
                headers={'X-InstallONE-Token':old_token}).status_code, 403)

    def test_rate_limit_recovers_without_restarting_or_calling_provider(self):
        self.login()
        token = self.client.get('/api/catalog').json()['token']
        with patch('installone.web.monotonic', return_value=100):
            for _ in range(30):
                self.assertEqual(self.client.post('/api/ai/check', json={}, headers={'X-InstallONE-Token':token}).status_code, 200)
            response = self.client.post('/api/ai/check', json={}, headers={'X-InstallONE-Token':token})
            self.assertEqual(response.status_code, 429)
            self.assertIn('Retry-After', response.headers)
        with patch('installone.web.monotonic', return_value=161):
            self.assertEqual(self.client.post('/api/ai/check', json={}, headers={'X-InstallONE-Token':token}).status_code, 200)

    def test_direct_startup_creates_no_access_file(self):
        self.login()
        self.assertFalse(hasattr(self.app.state, 'access_key'))
        self.assertEqual(list(self.root.rglob('*.html')), [])

    def test_chunked_body_is_stopped_before_the_full_payload_is_consumed(self):
        self.login()
        token = self.client.get('/api/catalog').json()['token']
        consumed = 0
        response = []
        async def receive():
            nonlocal consumed
            consumed += 10_000
            return {'type':'http.request', 'body':b' '*10_000, 'more_body':consumed<1_500_000}
        async def send(message):
            response.append(message)
        scope = {'type':'http','asgi':{'version':'3.0'},'http_version':'1.1','scheme':'http',
                 'method':'POST','path':'/api/labs','raw_path':b'/api/labs','query_string':b'',
                 'root_path':'','server':('127.0.0.1',80),'client':('127.0.0.1',50000),
                 'headers':[(b'host',b'127.0.0.1'),(b'content-type',b'application/json'),
                            (b'cookie', ('installone_session=' + self.client.cookies.get('installone_session')).encode()),
                            (b'x-installone-token',token.encode())]}
        asyncio.run(self.app(scope, receive, send))
        self.assertEqual(next(m['status'] for m in response if m['type']=='http.response.start'), 413)
        self.assertLessEqual(consumed, 110_000)

    def test_bounded_body_is_replayed_unchanged_to_json_parser(self):
        self.login()
        token = self.client.get('/api/catalog').json()['token']
        raw = json.dumps({'name':'chunked lab'}).encode()
        response = self.client.post('/api/labs', content=iter([raw[:7],raw[7:]]),
                                    headers={'X-InstallONE-Token':token,'Content-Type':'application/json'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['name'], 'chunked lab')
        self.assertEqual(self.client.post('/api/labs', content=b'{',
            headers={'X-InstallONE-Token':token,'Content-Type':'application/json'}).status_code, 422)


    def test_slow_request_body_times_out_without_dispatching_to_endpoint(self):
        from installone.web import BodyLimit
        from unittest.mock import AsyncMock
        downstream = AsyncMock()
        messages = []
        async def receive():
            await asyncio.sleep(1)
            return {'type':'http.request','body':b'','more_body':False}
        async def send(message):
            messages.append(message)
        original_timeout = asyncio.timeout
        async def run():
            with patch('installone.web.asyncio.timeout', side_effect=lambda _:original_timeout(.01)):
                await BodyLimit(downstream)({'type':'http','method':'POST'}, receive, send)
        asyncio.run(run())
        self.assertEqual(next(m['status'] for m in messages if m['type']=='http.response.start'), 408)
        downstream.assert_not_awaited()

    def test_login_needs_csrf_and_password_and_logout_revokes_stolen_cookie(self):
        self.app.state.auth.configure(PASSWORD)
        token = self.client.get('/api/auth/status').json()['token']
        headers = {'X-InstallONE-Token': token}
        self.assertEqual(self.client.post('/api/auth/login', json={'password': PASSWORD}).status_code, 403)
        self.assertEqual(self.client.post('/api/auth/login', json={'password': 'wrong'}, headers=headers).status_code, 401)
        self.assertEqual(self.client.post('/api/auth/login', json={'password': PASSWORD},
            headers={**headers, 'Origin': 'https://attacker.invalid'}).status_code, 403)
        response = self.client.post('/api/auth/login', json={'password': PASSWORD}, headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertIn('HttpOnly', response.headers['set-cookie'])
        self.assertIn('SameSite=strict', response.headers['set-cookie'])
        saved = self.client.cookies.get('installone_session')
        self.assertEqual(self.client.post('/api/auth/logout', json={}, headers=headers).status_code, 200)
        self.client.cookies.set('installone_session', saved)
        self.assertEqual(self.client.get('/api/jobs').status_code, 401)
        self.assertNotIn(PASSWORD, self.app.state.auth.path.read_text())

    def test_expired_session_and_login_rate_limit(self):
        self.login()
        with patch('installone.security.monotonic', return_value=10**15):
            self.assertEqual(self.client.get('/api/catalog').status_code, 401)
        token = self.client.get('/api/auth/status').json()['token']
        for _ in range(4):
            self.assertEqual(self.client.post('/api/auth/login', json={'password': 'wrong'},
                headers={'X-InstallONE-Token': token}).status_code, 401)
        self.assertEqual(self.client.post('/api/auth/login', json={'password': PASSWORD},
            headers={'X-InstallONE-Token': token}).status_code, 429)

    def test_no_browser_initialization_or_anonymous_state_changes(self):
        self.assertFalse(self.client.get('/api/auth/status').json()['configured'])
        for path in ('/labs', '/jobs', '/setup/kit', '/setup/enroll', '/conversations/turn', '/auth/setup'):
            self.assertEqual(self.client.post('/api' + path, json={}).status_code, 401)

    def test_password_reset_revokes_sessions_in_already_running_server(self):
        from installone.security import OperatorAuth
        self.login()
        OperatorAuth(self.app.state.auth.path).configure('new-offline-password-only')
        self.assertEqual(self.client.get('/api/catalog').status_code, 401)

    def test_password_reset_during_hash_check_cannot_accept_old_password(self):
        import hashlib
        from installone.security import OperatorAuth
        self.login()
        original = hashlib.pbkdf2_hmac
        def racing_hash(*args):
            with patch('installone.security.hashlib.pbkdf2_hmac', original):
                OperatorAuth(self.app.state.auth.path).configure('new-offline-password-only')
            return original(*args)
        with patch('installone.security.hashlib.pbkdf2_hmac', side_effect=racing_hash):
            self.assertIsNone(self.app.state.auth.login(PASSWORD))
