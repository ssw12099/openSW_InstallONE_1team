"""Privacy, durable cost ceilings and concurrent reservations without paid requests."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import Mock
import httpx
from fastapi.testclient import TestClient
from installone.ai import AIError, Interpreter, reject_secrets
from installone.ai_budget import AIBudget, BudgetExceeded
from installone.settings import Settings
from installone.web import create_app
from auth_fixture import login


class AISecurityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.settings = Settings(ai='haigpt', env_path=self.root/'.env')
        self.settings.secrets = lambda: {'HAIGPT_API_KEY': 'fixture-provider-secret', 'HAIGPT_MODEL': 'gpt-6-luna'}

    def test_secret_input_never_reaches_database_or_provider(self):
        interpreter = Mock()
        app = create_app(self.root/'db', self.settings, interpreter=interpreter)
        with TestClient(app, base_url='http://127.0.0.1') as client:
            login(client)
            token = client.get('/api/catalog').json()['token']
            for text in ('비밀번호는 Fixture123!', '비밀번호는 Fixture123! 입니다', '비밀번호는 "노출금지"',
                         '암호는 1234', 'password=Fixture123!', 'API 키: fixture-value',
                         '-----BEGIN OPENSSH PRIVATE KEY-----', 'fixture-provider-secret', '{"password":"json-fixture"}'):
                response = client.post('/api/conversations/turn', json={'text': text, 'lab_id':'demo'},
                                       headers={'X-InstallONE-Token':token})
                self.assertEqual(response.status_code, 400)
                self.assertNotIn(text, response.text)
            interpreter.interpret.assert_not_called()
            with app.state.service.store.connect() as db:
                self.assertEqual(db.execute('SELECT count(*) FROM conversations').fetchone()[0], 0)
                self.assertEqual(db.execute('SELECT count(*) FROM plans').fetchone()[0], 0)

    def test_ordinary_security_questions_and_answers_reach_provider_and_are_saved(self):
        answer = dict(status='answer', seats=[], all_seats=False, profile='', version='', scope='',
                      question='비밀번호는 해시로 저장합니다. API 키는 설정 파일에서 관리합니다.', unsupported=[])
        calls = []
        def handle(request):
            calls.append(json.loads(request.content))
            return httpx.Response(200, json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(answer)}}]})
        provider = Interpreter(self.settings, httpx.MockTransport(handle))
        app = create_app(self.root/'db', self.settings, interpreter=provider)
        with TestClient(app, base_url='http://127.0.0.1') as client:
            login(client)
            headers = {'X-InstallONE-Token':client.get('/api/catalog').json()['token']}
            for text in ('로그인 비밀번호는 어디에 저장되나요?', 'API 키는 어디에서 설정하나요?',
                         '비밀번호는 어떻게 바꾸나요?', '암호는 무엇을 입력하나요?'):
                response = client.post('/api/conversations/turn', json={'text':text,'lab_id':'demo'}, headers=headers)
                self.assertEqual(response.status_code, 200)
                reply = response.json()
                self.assertEqual(reply['status'], 'answer')
                saved = client.get('/api/conversations/' + reply['conversation_id']).json()
                self.assertEqual(saved['messages'][0]['content'], text)
                self.assertEqual(saved['messages'][-1]['content'], answer['question'])
            self.assertEqual(len(calls), 4)
            self.assertEqual(client.get('/api/jobs').json(), [])

    def test_old_history_and_catalog_secrets_are_not_transmitted(self):
        transport = httpx.MockTransport(lambda req: self.fail('Secret payload left process'))
        provider = Interpreter(self.settings, transport)
        for messages, catalog in (([{'role':'assistant','content':'password=legacy-fixture'}], {}),
                                  ([], {'profiles':[{'id':'p', 'name':'fixture-provider-secret'}]})):
            with self.assertRaises(AIError) as error:
                provider.interpret(messages, catalog)
            self.assertEqual(error.exception.code, 'sensitive_input')
        for text in ('비밀번호가 틀렸다고 나와요', '공개키 인증 실패', 'Python 설치 오류 원인을 알려줘'):
            reject_secrets(text, self.settings)

    def test_json_escaped_secret_echo_is_rejected_after_decoding(self):
        result = dict(status='answer', seats=[], all_seats=False, profile='', version='', scope='',
                      question='fixture-provider-secret', unsupported=[])
        content = json.dumps(result).replace('fixture-provider-secret', ''.join('\\u%04x' % ord(c) for c in 'fixture-provider-secret'))
        payload = {'choices':[{'finish_reason':'stop', 'message':{'content':content}}]}
        provider = Interpreter(self.settings, httpx.MockTransport(lambda req: httpx.Response(200, json=payload)))
        with self.assertRaises(AIError) as error:
            provider.interpret([], {})
        self.assertEqual(error.exception.code, 'response_invalid')

    def test_budget_is_atomic_durable_and_not_refunded_on_timeout(self):
        budget = AIBudget(self.root/'usage.db')
        budget.DAILY_CALLS = 2
        with budget.reserve(100):
            pass
        with self.assertRaises(TimeoutError), budget.reserve(100):
            raise TimeoutError()
        restarted = AIBudget(budget.path)
        restarted.DAILY_CALLS = 2
        with self.assertRaises(BudgetExceeded), restarted.reserve(100):
            self.fail('Restart reset the budget')
        # Closing permits immediate file deletion on Windows too.
        budget.path.unlink()

    def test_concurrency_and_size_limits_reject_before_reservation(self):
        budget = AIBudget(self.root/'usage.db')
        with budget.reserve(100), budget.reserve(100):
            with self.assertRaises(BudgetExceeded), budget.reserve(100):
                self.fail('Third concurrent request')
        with self.assertRaises(BudgetExceeded) as error, budget.reserve(budget.MAX_REQUEST_BYTES + 1):
            self.fail('Oversized input')
        self.assertEqual(error.exception.code, 'request_too_large')
        with closing(sqlite3.connect(budget.path)) as db:
            self.assertEqual(db.execute('SELECT calls FROM usage').fetchone()[0], 2)
        budget.DAILY_TOKEN_CEILING = 1
        with self.assertRaises(BudgetExceeded), budget.reserve(1):
            self.fail('Token ceiling ignored')

    def test_parallel_last_budget_slot_has_only_one_winner(self):
        budget = AIBudget(self.root/'usage.db')
        budget.DAILY_CALLS = 1
        ready = threading.Barrier(2)
        def reserve():
            ready.wait(5)
            try:
                with budget.reserve(100):
                    return True
            except BudgetExceeded:
                return False
        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(reserve) for _ in range(2)]
            self.assertEqual(sorted(f.result() for f in futures), [False, True])

    def test_local_limit_override_preserves_usage_and_default_limit(self):
        budget = AIBudget(self.root/'usage.db')
        budget.DAILY_CALLS = 1
        with budget.reserve(100):
            pass
        with self.assertRaises(BudgetExceeded), budget.reserve(100):
            self.fail('Default limit ignored')
        with budget.reserve(100, daily_calls='2', daily_token_ceiling='50000'):
            pass
        with self.assertRaises(BudgetExceeded), budget.reserve(100, daily_calls='2'):
            self.fail('Local override reset the usage ledger')
        self.assertEqual(budget.DAILY_CALLS, 1)
        with closing(sqlite3.connect(budget.path)) as db:
            self.assertEqual(db.execute('SELECT calls FROM usage').fetchone()[0], 2)

    def test_invalid_local_limits_fail_before_paid_request(self):
        for field in ('AI_DAILY_CALLS', 'AI_DAILY_TOKEN_CEILING'):
            for value in ('0', '-1', '1.5', 'unlimited', '100000001', True):
                with self.subTest(field=field, value=value):
                    settings = Settings(ai='haigpt', env_path=self.root/'.env')
                    settings.secrets = lambda: {**self.settings.secrets(), field:value}
                    provider = Interpreter(settings, httpx.MockTransport(lambda req:self.fail('Invalid limit transmitted')))
                    with self.assertRaises(AIError) as error:
                        provider.interpret([], {})
                    self.assertEqual(error.exception.code, 'configuration_error')
                    self.assertFalse(provider.budget.path.exists())

    def test_interpreter_reads_only_its_local_limit_settings(self):
        self.settings.env_path.write_text('HAIGPT_API_KEY=fixture-provider-secret\nHAIGPT_MODEL=gpt-6-luna\n'
                                         'AI_DAILY_CALLS=2\nAI_DAILY_TOKEN_CEILING=50000\n', encoding='utf-8')
        settings = Settings(ai='haigpt', env_path=self.settings.env_path)
        provider = Interpreter(settings, httpx.MockTransport(lambda req:httpx.Response(200,json={'ok':True})))
        provider.budget.DAILY_CALLS = 1
        provider.request('POST','/fixture',{})
        provider.request('POST','/fixture',{})
        with self.assertRaises(AIError) as error:
            provider.request('POST','/fixture',{})
        self.assertEqual(error.exception.code,'usage_limited')
        other = AIBudget(self.root/'other.db')
        self.assertEqual(other.DAILY_CALLS,100)
        self.assertEqual(other.DAILY_TOKEN_CEILING,2_000_000)

    def test_oversized_chat_reports_size_not_daily_quota_without_provider_call(self):
        provider = Interpreter(self.settings, httpx.MockTransport(lambda req:self.fail('Oversized request transmitted')))
        with self.assertRaises(AIError) as error:
            provider.interpret([{'role':'user','content':'가' * 40_000}], {})
        self.assertEqual(error.exception.code, 'request_too_large')
        self.assertFalse(provider.budget.path.exists())
