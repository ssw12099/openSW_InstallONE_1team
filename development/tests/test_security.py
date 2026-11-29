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
        response = self.client.get('/api/catalog')
        self.assertEqual(response.status_code, 200)
        return response

    def test_direct_local_access_preserves_host_peer_and_origin_checks(self):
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
        self.assertNotIn('set-cookie', catalog.headers)
        self.assertEqual(self.client.post('/api/labs', json={'name':'no csrf'}).status_code, 403)
        headers = {'X-InstallONE-Token': catalog.json()['token']}
        self.assertEqual(self.client.post('/api/labs', json={'name':'allowed'}, headers=headers).status_code, 200)

    def test_restart_allows_direct_access_but_invalidates_old_post_token(self):
        old_token = self.login().json()['token']
        other = create_app(self.root / 'other-db', Settings(env_path=self.root / '.env'))
        with TestClient(other, base_url='http://127.0.0.1') as client:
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
