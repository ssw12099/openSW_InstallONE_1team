from auth_fixture import login
"""Provider, secret redaction and conversational error tests; all network is mocked."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import httpx
from fastapi.testclient import TestClient
from installone.ai import AIError, Interpreter, compact_job_context
from installone.models import AI_TEXT_LIMIT
from installone.settings import Settings
from installone.web import create_app


def result(**changes):
    return dict(status='ready', seats=[1,2,3,4], all_seats=False, profile='python-lab',
                version='', scope='', question='', unsupported=[], **changes)


def response(content=None, **changes):
    return {'choices':[dict(finish_reason='stop',message={'content':json.dumps(result()) if content is None else content},**changes)]}


class AITests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.settings=Settings(ai='haigpt', env_path=Path(folder.name)/'.env')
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

    def test_usage_metadata_is_provider_owned_and_not_generated_schema(self):
        data = response()
        data['usage'] = dict(prompt_tokens=10, completion_tokens=4, total_tokens=14, secret='do-not-copy')
        parsed = self.interpreter(lambda req: httpx.Response(200, json=data)).interpret([], {})
        self.assertEqual(parsed._ai_call['usage'], dict(prompt_tokens=10, completion_tokens=4, total_tokens=14))
        self.assertEqual(parsed._ai_call['model'], 'gpt-6-luna')
        self.assertNotIn('_ai_call', parsed.model_json_schema()['properties'])
        self.assertNotIn('_ai_call', parsed.model_dump())
        data['usage'] = dict(prompt_tokens=True, completion_tokens=-1, total_tokens='secret')
        self.assertEqual(self.interpreter(lambda req: httpx.Response(200, json=data)).interpret([], {})._ai_call['usage'], {})
        data['usage'] = None
        self.assertEqual(self.interpreter(lambda req: httpx.Response(200, json=data)).interpret([], {})._ai_call['usage'], {})

    def test_empty_answer_is_an_error_even_when_provider_reports_completion(self):
        for text in ('', ' \n\t\u3000'):
            with self.subTest(text=text):
                data = response(json.dumps({**result(), 'status':'answer', 'question':text}))
                with self.assertRaises(AIError) as error:
                    self.interpreter(lambda req: httpx.Response(200, json=data)).interpret([], {})
                self.assertEqual(error.exception.code, 'response_invalid')

    def test_long_faq_survives_provider_api_and_conversation_reload(self):
        text = 'FAQ 초안\n\n' + '확인된 근거: 저장된 검증 결과이며 실시간 점검 결과는 아닙니다.\n' * 50 + '\n해결 확인 기준: 이후 검증이 완료된 기록이 있으므로 추가 설치는 필요하지 않습니다.'
        self.assertGreater(len(text), 1200)
        def handle(req):
            payload = json.loads(req.content)
            self.assertEqual(payload['response_format']['json_schema']['schema']['properties']['question']['maxLength'], AI_TEXT_LIMIT)
            return httpx.Response(200, json=response(json.dumps({**result(), 'status':'answer', 'question':text})))
        with tempfile.TemporaryDirectory() as folder:
            app = create_app(Path(folder)/'db', self.settings, interpreter=self.interpreter(handle))
            with TestClient(app, base_url='http://127.0.0.1') as client:
                login(client)
                headers = {'X-InstallONE-Token':client.get('/api/catalog').json()['token']}
                turn = client.post('/api/conversations/turn', json={'text':'FAQ 초안 작성해줘', 'lab_id':'demo'}, headers=headers).json()
                self.assertEqual(turn['status'], 'answer')
                self.assertEqual(turn['question'], text)
                restored = client.get('/api/conversations/' + turn['conversation_id']).json()
                self.assertEqual(restored['question'], text)
                self.assertEqual(restored['messages'][-1]['content'], text)
                self.assertEqual(client.get('/api/jobs').json(), [])

    def test_character_or_token_limit_is_not_a_completed_answer(self):
        for length, finish, expected in ((AI_TEXT_LIMIT,'stop','incomplete_response'),
                                         (AI_TEXT_LIMIT+1,'stop','response_invalid'),
                                         (1200,'length','incomplete_response')):
            with self.subTest(length=length, finish=finish):
                data = response(json.dumps({**result(), 'status':'answer', 'question':'가' * length}))
                data['choices'][0]['finish_reason'] = finish
                with self.assertRaises(AIError) as error:
                    self.interpreter(lambda req: httpx.Response(200, json=data)).interpret([], {})
                self.assertEqual(error.exception.code, expected)

    def test_support_context_is_sent_to_real_provider_contract(self):
        context = dict(results=[dict(seat=4, status='needs_review', reason='unknown', locked=True,
            connection_check=dict(status='ready', checked='2026-11-29T10:01:00+00:00', mode='ssh'),
            evidence={'installer_exit_code': 1}, timeline=[dict(stage='install', at='2026-11-29T10:00:00+00:00')])], recent_jobs=[])
        messages = [{'role':'user','content':'실패 원인 알려줘'}, {'role':'assistant','content':'연결을 확인해 주세요.'}, {'role':'user','content':'눌렀어'}]
        def handle(req):
            payload = json.loads(req.content)
            self.assertEqual(req.method, 'POST')
            supplied = json.loads(payload['messages'][0]['content'].split('서버 문맥: ')[-1])
            self.assertEqual(supplied['job'], context)
            self.assertEqual(payload['messages'][1:], messages)
            return httpx.Response(200, json=response(json.dumps({**result(), 'status':'answer', 'question':'먼저 상태를 확인해 주세요.'})))
        self.assertEqual(self.interpreter(handle).interpret(messages, {'job':context}).status, 'answer')

    def test_compaction_preserves_uncertain_results_and_different_success_evidence(self):
        base = dict(status='installed', reason='', locked=False, registered_target_matches=True,
                    recorded_at='2026-11-29T10:00:00+00:00', evidence={'version':'3.14.7','example':'42'},
                    timeline=[{'stage':'installed','at':'2026-11-29T10:00:00+00:00'}])
        rows = [{**base, 'seat':seat} for seat in range(1, 31)]
        changes = [{'status':'needs_review'}, {'locked':True}, {'registered_target_matches':False},
                   {'same_profile':False}, {'same_connection':False}, {'recorded_seat':99},
                   {'reason':'scope_unverified'}, {'recorded_at':None}]
        for row, change in zip(rows, changes):
            row.update(change)
        rows[8]['evidence'] = {'version':'3.13.1','example':'42'}
        rows[9]['status'] = 'verified_after_review'
        rows[10]['recorded_at'] = '2026-11-29T10:01:00+00:00'
        job = {'results':rows, 'later_results':rows, 'recent_jobs':[{'results':rows}]}
        before = json.dumps(job, sort_keys=True)
        compact = compact_job_context(job)
        self.assertEqual(json.dumps(job, sort_keys=True), before)
        for context, field in ((compact,'results'), (compact,'later_results'), (compact['recent_jobs'][0],'results')):
            self.assertEqual(context[field], rows[:8])
            groups = context[field + '_groups']
            self.assertEqual(sorted(row['seat'] for row in context[field]) + sorted(seat for g in groups for seat in g['seats']), list(range(1,31)))
            self.assertEqual(len(groups), 3)
            self.assertEqual(next(g for g in groups if 9 in g['seats'])['evidence']['version'], '3.13.1')
            self.assertEqual(next(g for g in groups if 10 in g['seats'])['status'], 'verified_after_review')
            grouped = next(g for g in groups if 11 in g['seats'])
            self.assertEqual(grouped['recorded_at_range'], ['2026-11-29T10:00:00+00:00','2026-11-29T10:01:00+00:00'])
            self.assertEqual(grouped['timeline_stages'], ['installed'])

    def test_provider_diagnostics_reach_api_and_failure_has_no_plan(self):
        with tempfile.TemporaryDirectory() as folder:
            settings=Settings(ai='haigpt',env_path=Path(folder)/'.env')
            settings.secrets=self.settings.secrets
            interpreter=Interpreter(settings,httpx.MockTransport(lambda req:httpx.Response(402,text='test-only-secret')))
            app=create_app(Path(folder)/'db',settings,interpreter=interpreter)
            with TestClient(app,base_url='http://127.0.0.1') as client:
                login(client)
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
                login(client)
                headers={'X-InstallONE-Token':client.get('/api/catalog').json()['token']}
                self.assertEqual(client.post('/api/ai/check',json={},headers=headers).json()['status'],'mock')


if __name__=='__main__':unittest.main()
