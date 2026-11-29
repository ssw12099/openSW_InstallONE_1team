"""Provider, secret redaction and conversational error tests; all network is mocked."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import httpx
from fastapi.testclient import TestClient
from installone.ai import AIError, Interpreter
from installone.settings import Settings
from installone.web import create_app


def result(**changes):
    return dict(status='ready', seats=[1,2,3,4], all_seats=False, profile='python-lab',
                version='', scope='', question='', unsupported=[], **changes)


def response(content=None, **changes):
    return {'choices':[dict(finish_reason='stop',message={'content':json.dumps(result()) if content is None else content},**changes)]}


class AITests(unittest.TestCase):
    def setUp(self):
        self.settings=Settings(ai='haigpt')
        self.settings.secrets=lambda: {'HAIGPT_API_KEY':'test-only-secret','HAIGPT_MODEL':'gpt-6-luna'}

    def interpreter(self, handler):
        return Interpreter(self.settings,httpx.MockTransport(handler))

    def test_model_lookup_uses_only_official_origin_and_bearer(self):
        def handle(req):
            self.assertEqual(str(req.url),'https://factchat-cloud.mindlogic.ai/v1/gateway/models/?type=llm')
            self.assertEqual(req.method,'GET')
            self.assertEqual(req.headers['authorization'],'Bearer test-only-secret')
            self.assertEqual(req.headers['user-agent'],'InstallONE/1.0')
            return httpx.Response(200,json={'data':[{'id':'gpt-6-luna'}]})
        check=self.interpreter(handle).check_connection()
        self.assertEqual(check['status'],'connected')
        self.assertNotIn('secret',json.dumps(check))

    def test_configured_model_not_silently_replaced(self):
        with self.assertRaises(AIError) as error:
            self.interpreter(lambda req:httpx.Response(200,json={'data':[{'id':'different-model'}]})).check_connection()
        self.assertEqual(error.exception.code,'model_unavailable')

    def test_http_errors_are_distinct_and_never_echo_raw_body(self):
        codes={400:'invalid_request',401:'authentication_failed',402:'credits_exhausted',403:'access_denied',
               404:'model_unavailable',429:'rate_limited',503:'provider_error',302:'provider_error'}
        for status, expected in codes.items():
            with self.subTest(status=status), self.assertRaises(AIError) as error:
                self.interpreter(lambda req:httpx.Response(status,text='test-only-secret')).interpret([], {})
            self.assertEqual(error.exception.code,expected)
            self.assertEqual(error.exception.http_status,status)
            self.assertNotIn('test-only-secret',str(error.exception))

    def test_timeout_connection_and_configuration_errors(self):
        for exc, expected in [(httpx.ReadTimeout('test-only-secret'),'timeout'),(httpx.ConnectError('test-only-secret'),'connection_error')]:
            def handle(req): raise exc
            with self.assertRaises(AIError) as error:self.interpreter(handle).check_connection()
            self.assertEqual(error.exception.code,expected)
            self.assertNotIn('test-only-secret',str(error.exception))
        self.settings.secrets=lambda:{}
        with self.assertRaises(AIError) as error:self.interpreter(Mock(side_effect=AssertionError('Network forbidden'))).check_connection()
        self.assertEqual(error.exception.code,'configuration_error')

    def test_schema_and_minimal_catalog_reach_provider(self):
        def handle(req):
            payload=json.loads(req.content)
            self.assertEqual(payload['max_completion_tokens'],4096)
            self.assertEqual(payload['reasoning_effort'],'low')
            schema=payload['response_format']['json_schema']
            self.assertTrue(schema['strict'])
            self.assertFalse(schema['schema']['additionalProperties'])
            self.assertNotIn('private-host-value',json.dumps(payload))
            self.assertNotIn('local-secret-path',json.dumps(payload))
            self.assertIn('Python',payload['messages'][0]['content'])
            return httpx.Response(200,json=response())
        profile=dict(id='python-lab',name='Python',version='3.14.7',scope='remote_user',executable='local-secret-path')
        parsed=self.interpreter(handle).interpret([{'role':'user','content':'1~4번 Python 설치'}],dict(seats=[1,2,3,4],profiles=[profile],host='private-host-value'))
        self.assertEqual(parsed.profile,'python-lab')

    def test_bad_shapes_truncation_and_secret_echo_are_not_plans(self):
        values=[{}, {'choices':[]}, {'choices':[1]}, {'choices':[{'message':None}]},
                {'choices':[{'finish_reason':'length','message':{'content':''}}]},
                response('not JSON'), response('{"status":"ready","status":"clarify"}'),
                response(json.dumps({**result(),'command':'whoami'})), response('test-only-secret')]
        for value in values:
            with self.subTest(value=value),self.assertRaises(AIError):
                self.interpreter(lambda req:httpx.Response(200,json=value)).interpret([], {})
        with self.assertRaises(AIError):
            self.interpreter(lambda req:httpx.Response(200,content=b'x'*1_000_001)).check_connection()

    def test_provider_diagnostics_reach_api_and_failure_has_no_plan(self):
        with tempfile.TemporaryDirectory() as folder:
            settings=Settings(ai='haigpt',env_path=Path(folder)/'.env')
            settings.secrets=self.settings.secrets
            interpreter=Interpreter(settings,httpx.MockTransport(lambda req:httpx.Response(402,text='test-only-secret')))
            app=create_app(Path(folder)/'db',settings,interpreter=interpreter)
            with TestClient(app,base_url='http://127.0.0.1') as client:
                headers={'X-InstallONE-Token':client.get('/api/catalog').json()['token']}
                check=client.post('/api/ai/check',json={},headers=headers).json()
                self.assertEqual(check['error_code'],'credits_exhausted')
                turn=client.post('/api/conversations/turn',json={'text':'전체 PC에 Python 설치','lab_id':'demo'},headers=headers).json()
                self.assertEqual(turn['status'],'ai_error')
                self.assertEqual(turn['error_code'],'credits_exhausted')
                self.assertNotIn('plan_id',turn)
                self.assertNotIn('test-only-secret',json.dumps(turn))
                self.assertEqual(client.get('/api/jobs').json(),[])

    def test_mock_check_never_uses_live_provider(self):
        with tempfile.TemporaryDirectory() as folder:
            app=create_app(Path(folder)/'db',Settings(env_path=Path(folder)/'.env'))
            with TestClient(app,base_url='http://127.0.0.1') as client,patch('httpx.HTTPTransport.handle_request',side_effect=AssertionError('No network')):
                headers={'X-InstallONE-Token':client.get('/api/catalog').json()['token']}
                self.assertEqual(client.post('/api/ai/check',json={},headers=headers).json()['status'],'mock')


if __name__=='__main__':unittest.main()
