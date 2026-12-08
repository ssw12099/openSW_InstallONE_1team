from auth_fixture import login
"""Offline API, database, concurrency and provider-contract regression checks."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
import subprocess
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
import uuid
import httpx
from fastapi.testclient import TestClient
from fastapi.staticfiles import StaticFiles
from installone.ai import AIError, Interpreter, strict_json
from installone.executors import MockExecutor, SSHExecutor, CONNECTION_MESSAGES
from installone.maintenance import backup_records, restore_records
from installone.models import AIResult, Device, ProfileEdit, Turn, profile_data
from installone.service import Service
from installone.settings import Settings
from installone.storage import Conflict, Store, dump
from installone.web import create_app

def setUpModule():
    global network_guard, process_guard
    network_guard = patch('httpx.HTTPTransport.handle_request', side_effect=AssertionError('External HTTP forbidden'))
    process_guard = patch('subprocess.Popen', side_effect=AssertionError('External process forbidden'))
    network_guard.start()
    process_guard.start()


def tearDownModule():
    network_guard.stop()
    process_guard.stop()


def parsed(**changes):
    return dict(status='ready', seats=[1, 2, 3, 4], all_seats=False, profile='python-lab',
                version='', scope='', question='', unsupported=[], **changes)


class APITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'test.sqlite3'
        self.settings = Settings(env_path=Path(self.tmp.name) / '.env')
        self.app = create_app(self.path, self.settings, executor=MockExecutor({}))
        self.client = TestClient(self.app, base_url='http://127.0.0.1:8765')
        self.client.__enter__()
        login(self.client)
        self.addCleanup(self.client.__exit__, None, None, None)
        self.catalog = self.client.get('/api/catalog').json()
        self.headers = {'X-InstallONE-Token': self.catalog['token']}
        self.service = self.app.state.service

    def post(self, path, body, status=200):
        response = self.client.post('/api' + path, json=body, headers=self.headers)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_monitor_permission_is_persistent_and_scoped_to_device(self):
        device, other = self.catalog['devices'][:2]
        path = '/monitoring/permission/' + device['id']
        self.post(path, {'allowed': False, 'device_uuid': other['device_uuid']}, 409)
        auth = self.app.state.auth
        operator = auth.session_key(self.client.cookies.get(auth.COOKIE))
        manager = self.app.state.monitoring
        approved = {**device, 'approved_test_vm': True}
        token = manager.issue(approved, operator_key=operator)
        self.assertTrue(manager.auth.verify(approved, token))
        self.post(path, {'allowed': False, 'device_uuid': device['device_uuid']})
        self.assertFalse(manager.auth.verify(approved, token))
        with self.service.store.connect() as db:
            self.assertEqual([row[0] for row in db.execute('SELECT device_uuid FROM monitoring_blocks')],
                             [device['device_uuid']])
        items = self.client.get('/api/monitoring/status?lab_id=demo').json()['devices']
        allowed = {item['device_id']: item['monitor_allowed'] for item in items}
        self.assertFalse(allowed[device['id']])
        self.assertTrue(allowed[other['id']])
        self.post(path, {'allowed': True, 'device_uuid': device['device_uuid']})
        with self.service.store.connect() as db:
            self.assertIsNone(db.execute('SELECT device_uuid FROM monitoring_blocks').fetchone())

    def plan(self, text='1~4번 파이썬 준비해줘', **changes):
        return self.post('/conversations/turn', {'text': text, 'lab_id': 'demo', **changes})

    def ref(self, plan):
        return {'plan_id': plan['plan_id'], 'version': plan['plan_version']}

    def execute(self, plan):
        ref = self.ref(plan)
        self.post('/plans/confirm', ref)
        return self.post('/jobs', ref)['job_id']

    def finish(self, job):
        for _ in range(100):
            result = self.client.get('/api/jobs/' + job).json()
            if result['state'] != 'running':
                return result
            time.sleep(.01)
        self.fail('background job timed out')

    def test_requery_releases_only_legacy_checks_without_install_dispatch(self):
        for dispatched, reason, initial_timeout in [(False, 'response_timeout', True), (True, 'response_timeout', True), (False, 'busy', True), (False, 'response_timeout', False)]:
            with self.subTest(dispatched=dispatched, reason=reason, initial_timeout=initial_timeout):
                class LegacyUncertainExecutor(MockExecutor):
                    def run(engine, device, profile, emit):
                        emit('connection', 'Connection check')
                        if dispatched:
                            emit('install', 'Install request sent')
                        return {'status': 'needs_review', 'reason': 'unknown', 'message': CONNECTION_MESSAGES['response_timeout'] if initial_timeout else 'Remote installation busy'}

                    def reconcile(engine, device, profile, emit):
                        return {'status': 'needs_review', 'reason': reason}

                self.service.executor = LegacyUncertainExecutor()
                job = self.execute(self.plan('1번 파이썬 설치'))
                result = self.finish(job)
                device = result['results'][0]['device_id']
                blocked = self.plan('1번 Git 설치')
                self.assertEqual(blocked['status'], 'answer')
                self.assertIn('1번 PC (Python 실습환경)', blocked['question'])
                self.assertIn('다른 프로그램도', blocked['question'])
                self.assertNotIn('plan', blocked)
                self.post(f'/jobs/{job}/devices/{device}/reconcile', {})
                result = self.finish(job)
                held = dispatched or reason == 'busy' or not initial_timeout
                self.assertEqual(result['results'][0]['status'], 'needs_review' if held else 'connection_failed')
                with self.service.store.connect() as db:
                    self.assertEqual(bool(db.execute('SELECT 1 FROM locks WHERE device_id=?', (device,)).fetchone()), held)
                    context = self.service.job_context(db, job, 'demo')
                self.assertEqual(context['results'][0]['reason'], reason)
                self.service.executor = MockExecutor({})
                if held:
                    self.post(f'/jobs/{job}/devices/{device}/reconcile', {})
                    self.finish(job)
                next_job = self.execute(self.plan('1번 Git 설치'))
                self.assertEqual(self.finish(next_job)['results'][0]['status'], 'mock_installed')

    def test_empty_lab_reports_missing_registration_and_preserves_install_request(self):
        with self.service.store.connect(write=True) as db:
            db.execute('DELETE FROM devices')
        profile = next(p for p in self.catalog['profiles'] if p['name'] == 'Visual Studio Code')
        for seats in ([], [1]):
            with self.subTest(seats=seats), patch.object(self.service.interpreter, 'interpret', return_value={
                'status': 'ready', 'seats': seats, 'all_seats': not seats, 'profile': profile['id'],
                'version': '', 'scope': '', 'question': '', 'unsupported': [],
            }):
                response = self.plan('전체 PC에 Visual Studio Code 설치해 줘')
                self.assertEqual(response['status'], 'clarify')
                self.assertIn('등록된 PC가 없습니다', response['question'])
                self.assertIn('PC 연결', response['question'])
                self.assertEqual(response['profile'], profile['id'])
                self.assertEqual(response['all_seats'], not seats)
                self.assertNotIn('plan_id', response)
        with self.service.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM plans').fetchone()[0], 0)

    def test_lab_rename_and_removal_preserve_history_but_revoke_pending_install(self):
        finished = self.plan('1번 Python 설치')
        job = self.execute(finished)
        self.finish(job)
        pending = self.plan('2번 Python 설치')
        self.post('/plans/confirm', self.ref(pending))
        before = self.service.store.job(job)
        self.post('/labs/demo/rename', {'name': '  공학관 1224호  '})
        self.assertEqual(self.service.store.catalog()['labs'], [{'id': 'demo', 'name': '공학관 1224호'}])
        self.assertEqual(self.service.store.job(job), before)
        self.post('/labs/demo/rename', {'name': '   '}, 400)
        self.post('/labs/demo/rename', {'name': 'x' * 81}, 422)
        self.post('/labs/missing/rename', {'name': 'x'}, 404)
        devices = self.service.store.catalog()['devices']
        self.post('/labs/demo/remove', {})
        catalog = self.service.store.catalog()
        self.assertEqual(catalog['labs'], [])
        self.assertEqual(catalog['devices'], [])
        self.assertEqual(catalog['archived_labs'], [{'id': 'demo', 'name': '공학관 1224호'}])
        self.assertEqual(self.service.store.job(job), before)
        self.assertEqual(len(self.client.get('/api/conversations?lab_id=demo').json()), 2)
        self.post('/jobs', self.ref(pending), 409)
        self.post('/conversations/turn', {'lab_id': 'demo', 'text': 'Python 설치'}, 400)
        self.post('/labs/demo/devices', {'devices': [{k: d[k] for k in ('seat','device_uuid','host','port','credential_id','approved_test_vm')} for d in devices]}, 400)
        self.assertEqual(Store(self.path, demo=True).catalog()['labs'], [], 'Restart must not resurrect deleted demo labs')
        self.post('/labs/demo/remove', {}, 404)

    def test_lab_layout_saves_validates_and_is_removed_with_lab(self):
        self.assertEqual(self.catalog['layouts'], {})
        layout = {'cols': 6, 'rows': 4, 'cells': {'1': 0, '2': 1, '4': 23}}
        self.assertEqual(self.post('/labs/demo/layout', layout), layout)
        self.assertEqual(self.client.get('/api/catalog').json()['layouts'], {'demo': layout})
        moved = {**layout, 'cells': {'1': 5, '3': 6}}
        self.post('/labs/demo/layout', moved)
        self.assertEqual(self.service.store.catalog()['layouts'], {'demo': moved}, 'Saving replaces the whole map')
        self.post('/labs/demo/layout', {**layout, 'cells': {'9': 0}}, 400)
        self.post('/labs/demo/layout', {**layout, 'cells': {'1': 24}}, 422)
        self.post('/labs/demo/layout', {**layout, 'cells': {'1': 0, '2': 0}}, 422)
        self.post('/labs/demo/layout', {**layout, 'cells': {'01': 0}}, 422)
        self.post('/labs/demo/layout', {**layout, 'cols': 31}, 422)
        self.post('/labs/demo/layout', {**layout, 'extra': True}, 422)
        self.post('/labs/missing/layout', layout, 404)
        self.assertEqual(self.service.store.catalog()['layouts'], {'demo': moved}, 'Rejected maps leave the saved one intact')
        self.post('/labs/demo/remove', {})
        self.assertEqual(self.service.store.catalog()['layouts'], {})
        self.assertEqual(self.service.store.catalog()['archived_labs'], [{'id': 'demo', 'name': '모의 실습실'}])

    def test_lab_removal_is_atomic_and_blocks_locks_and_interpretation(self):
        store = self.service.store
        before = store.catalog()
        device = before['devices'][0]['id']
        with store.connect(write=True) as db:
            db.execute('INSERT INTO locks VALUES(?,?)', (device, 'test-unresolved'))
        self.post('/labs/demo/remove', {}, 409)
        self.assertEqual(store.catalog(), before)
        with store.connect(write=True) as db:
            db.execute('DELETE FROM locks')
            db.execute('INSERT INTO conversations VALUES(?,?,?,?,?,?)', ('test-inflight','demo',1,'[]','interpreting','{}'))
        self.post('/labs/demo/remove', {}, 409)
        self.assertEqual(store.catalog(), before)

    def test_saved_chats_cover_unexecuted_and_job_history_and_resume_without_reexecution(self):
        pending = self.plan('파이썬 수업 준비해줘')
        plan = self.plan('1번 Python 설치')
        job = self.execute(plan)
        self.finish(job)
        detail = self.client.get('/api/jobs/' + job).json()
        saved = next(c for c in detail['conversations'] if c['conversation_id'] == plan['conversation_id'])
        self.assertEqual(saved['messages'][:-1], plan['messages'])
        self.assertIn('설치를 시작했습니다', saved['messages'][-1]['content'])
        self.assertEqual(saved['lab_id'], 'demo')
        self.assertEqual(saved['job_id'], job)
        self.assertEqual(saved['status'], 'answer')
        self.assertNotIn('plan_id', saved)
        summaries = self.client.get('/api/conversations?lab_id=demo').json()
        self.assertEqual({c['conversation_id'] for c in summaries}, {pending['conversation_id'], plan['conversation_id']})
        self.assertTrue(all('messages' not in c for c in summaries))
        self.assertEqual(self.client.get('/api/conversations?lab_id=other').json(), [])
        self.service.interpreter.interpret = Mock(return_value=AIResult(**{**parsed(), 'status':'answer', 'question':'작업 기록을 함께 확인합니다.', 'seats':[], 'profile':''}))
        followup = self.plan('지금 어디까지 됐나요?', conversation_id=saved['conversation_id'], version=saved['version'], job_id=job)
        self.assertEqual(len(followup['messages']), len(saved['messages']) + 2)
        self.assertEqual(followup['messages'][0]['content'], '1번 Python 설치')
        self.assertEqual(len(self.client.get('/api/jobs').json()), 1)
        # A separate Store instance reads the same committed record, without browser storage.
        reopened = Store(self.path).conversations(conversation_id=saved['conversation_id'])[0]
        self.assertEqual(reopened['messages'], followup['messages'])
        self.assertEqual(reopened['job_id'], job)
        self.post('/conversations/turn', {'text':'오래된 탭', 'lab_id':'demo', 'conversation_id':saved['conversation_id'],
            'version':saved['version'], 'job_id':job}, 409)
        self.client.get('/api/conversations/' + saved['conversation_id'])
        self.assertEqual(len(self.client.get('/api/jobs').json()), 1)

    def test_followup_install_keeps_chat_but_moves_context_to_new_job(self):
        plan = self.plan('1번 Python 설치')
        first = self.execute(plan)
        self.finish(first)
        saved = self.client.get('/api/conversations/' + plan['conversation_id']).json()
        next_plan = self.plan('2번 Python 설치', conversation_id=saved['conversation_id'], version=saved['version'], job_id=first)
        second = self.execute(next_plan)
        self.finish(second)
        resumed = self.client.get('/api/conversations/' + plan['conversation_id']).json()
        self.assertEqual(resumed['job_id'], second)
        self.assertEqual([m['content'] for m in resumed['messages'] if m['role']=='user'], ['1번 Python 설치', '2번 Python 설치'])
        self.service.interpreter.interpret = Mock(return_value=AIResult(**{**parsed(), 'status':'answer', 'question':'기록을 확인합니다.'}))
        result = self.plan('이어서 설명해줘', conversation_id=resumed['conversation_id'], version=resumed['version'], job_id=second)
        self.assertEqual(result['status'], 'answer')
        self.assertEqual(len(self.client.get('/api/jobs').json()), 2)
        self.assertEqual(self.client.get('/api/jobs/' + first).json()['conversations'][0]['conversation_id'], plan['conversation_id'])

    def test_discard_plan_invalidates_old_tabs_without_touching_other_conversations(self):
        plan = self.plan('1번 Python 설치')
        other = self.plan('2번 Python 설치')
        ref = self.ref(plan)
        self.post('/plans/confirm', ref)
        self.post('/plans/discard', {**ref, 'version': ref['version'] + 1}, 409)
        self.assertEqual(self.client.post('/api/plans/discard', json=ref).status_code, 403)
        self.assertEqual(self.post('/plans/discard', ref)['status'], 'superseded')
        self.assertEqual(self.post('/plans/discard', ref)['status'], 'superseded')
        self.post('/plans/confirm', ref, 409)
        self.post('/jobs', ref, 409)
        restored = self.client.get('/api/conversations/' + plan['conversation_id']).json()
        self.assertEqual(restored['status'], 'answer')
        self.assertEqual(restored['version'], plan['version'] + 1)
        self.assertNotIn('plan_id', restored)
        self.assertNotIn('plan', restored)
        self.post('/conversations/turn', {'text':'1번', 'conversation_id':plan['conversation_id'], 'version':plan['version']}, 409)
        self.post('/plans/confirm', self.ref(other))

    def test_restored_conversation_requires_a_new_plan_and_preserves_messages(self):
        for confirmed in (False, True):
            with self.subTest(confirmed=confirmed):
                path = self.path.with_name(f'restore-{confirmed}.sqlite3')
                with TestClient(create_app(path, self.settings), base_url='http://127.0.0.1') as client:
                    login(client)
                    headers = {'X-InstallONE-Token': client.get('/api/catalog').json()['token']}
                    response = client.post('/api/conversations/turn', json={'text':'1번 Python 설치', 'lab_id':'demo'}, headers=headers)
                    self.assertEqual(response.status_code, 200)
                    plan = response.json()
                    if confirmed:
                        self.assertEqual(client.post('/api/plans/confirm', json=self.ref(plan), headers=headers).status_code, 200)
                backup = backup_records(path)
                restore_records(path, backup)
                with TestClient(create_app(path, self.settings), base_url='http://127.0.0.1') as client:
                    login(client)
                    headers = {'X-InstallONE-Token': client.get('/api/catalog').json()['token']}
                    restored = client.get('/api/conversations/' + plan['conversation_id']).json()
                    self.assertEqual(restored['status'], 'answer')
                    self.assertEqual(restored['version'], plan['version'] + 1)
                    self.assertEqual(restored['messages'][:-1], plan['messages'])
                    self.assertIn('새 요청', restored['messages'][-1]['content'])
                    for key in ('plan', 'plan_id', 'plan_version'):
                        self.assertNotIn(key, restored)
                    for endpoint in ('/api/plans/confirm', '/api/jobs'):
                        self.assertEqual(client.post(endpoint, json=self.ref(plan), headers=headers).status_code, 409)
                    self.assertEqual(client.post('/api/conversations/turn', json={'text':'1번',
                        'conversation_id':plan['conversation_id'], 'version':plan['version']}, headers=headers).status_code, 409)
                    fresh = client.post('/api/conversations/turn', json={'text':'1번 Python 설치', 'lab_id':'demo',
                        'conversation_id':restored['conversation_id'], 'version':restored['version']}, headers=headers)
                    self.assertEqual(fresh.status_code, 200)
                    self.assertNotEqual(fresh.json()['plan_id'], plan['plan_id'])
                    self.assertEqual(client.post('/api/plans/confirm', json=self.ref(fresh.json()), headers=headers).status_code, 200)
                    self.assertEqual(client.get('/api/jobs').json(), [])

    def test_discard_executed_or_superseded_plan_preserves_current_work(self):
        plan = self.plan('1번 Python 설치')
        with patch.object(self.service.pool, 'submit'):
            job = self.execute(plan)
        self.assertEqual(self.post('/plans/discard', self.ref(plan))['status'], 'executed')
        self.assertEqual(self.client.get('/api/jobs/' + job).json()['state'], 'running')
        with self.service.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM locks WHERE job_id=?', (job,)).fetchone()[0], 1)
        pending = self.plan('2번 Python 설치')
        newer = self.plan('3번 Python 설치', conversation_id=pending['conversation_id'], version=pending['version'])
        self.post('/plans/discard', self.ref(pending))
        self.post('/plans/confirm', self.ref(newer))

    def test_failed_turn_is_retryable_and_never_leaks_exception_or_stale_plan(self):
        original = self.service.interpreter
        for failure in ('snapshot', 'provider'):
            with self.subTest(failure=failure):
                first = self.plan('Python 설치')
                target = patch.object(self.settings, 'fingerprint', side_effect=ValueError('private-config')) if failure == 'snapshot' else patch.object(
                    original, 'interpret', side_effect=RuntimeError('private-provider'))
                with target:
                    failed = self.plan('1번', conversation_id=first['conversation_id'], version=first['version'])
                self.assertEqual(failed['status'], 'ai_error')
                self.assertEqual(failed['error_code'], 'request_failed')
                self.assertNotIn('private-', json.dumps(failed))
                self.assertNotIn('plan_id', failed)
                restored = self.client.get('/api/conversations/' + first['conversation_id']).json()
                self.assertEqual(restored, failed)
                retried = self.plan('1번', conversation_id=failed['conversation_id'], version=failed['version'])
                self.assertEqual(retried['status'], 'ready')
                with self.service.store.connect() as db:
                    row = db.execute('SELECT messages,response FROM conversations WHERE id=?', (first['conversation_id'],)).fetchone()
                self.assertNotIn('messages', json.loads(row['response']))
                self.assertEqual(json.loads(row['messages']), retried['messages'])
                self.assertEqual(self.client.get('/api/conversations/' + first['conversation_id']).json(), retried)

    def test_restart_finishes_interrupted_first_and_followup_turns_without_old_plan(self):
        for previous in ({}, {'ai':'mock', 'job_id':'retained-job', 'plan_id':'stale', 'plan':{'unsafe':'stale'}}):
            identifier = uuid.uuid4().hex
            with self.service.store.connect(write=True) as db:
                db.execute('INSERT INTO conversations VALUES(?,?,?,?,?,?)', (identifier, 'demo', 1,
                    dump([{'role':'user','content':'Python 설치'}]), 'interpreting', dump(previous)))
            self.service.store.recover()
            restored = self.client.get('/api/conversations/' + identifier).json()
            self.assertEqual(restored['status'], 'ai_error')
            self.assertEqual(restored['error_code'], 'server_interrupted')
            self.assertEqual(restored['messages'][-1]['content'], restored['question'])
            self.assertNotIn('plan_id', restored)
            self.assertNotIn('plan', restored)
            self.assertEqual(restored.get('job_id'), previous.get('job_id'))
            if not previous:
                self.assertEqual(self.plan('1번', conversation_id=identifier, version=1)['status'], 'ready')

    def test_existing_database_gets_event_index_without_changing_history(self):
        job = self.execute(self.plan('1번 Python 설치'))
        self.finish(job)
        before = self.service.store.history()
        with self.service.store.connect(write=True) as db:
            db.execute('DROP INDEX events_job')
        reopened = Store(self.path)
        self.assertEqual(reopened.history(), before)
        with reopened.connect() as db:
            query = db.execute('EXPLAIN QUERY PLAN SELECT * FROM events WHERE job_id=? ORDER BY id', (job,)).fetchall()
        self.assertTrue(any('USING INDEX events_job' in row['detail'] for row in query))

    def test_paraphrases_and_exclusion(self):
        cases = [('1번부터 4번 PC에 Python 설치해 줘', [1,2,3,4]),
                 ('1~4번 파이썬 준비해줘', [1,2,3,4]), ('1-4번에 파이썬 깔아줘', [1,2,3,4]),
                 ('1, 2, 3, 4번 컴퓨터 파이썬 설치', [1,2,3,4]),
                 ('1~4번 중 2번 빼고 파이썬 설치', [1,3,4]), ('전체 PC에 파이썬 설치', [1,2,3,4])]
        for text, seats in cases:
            with self.subTest(text=text):
                plan = self.plan(text)
                self.assertEqual(plan['status'], 'ready')
                self.assertEqual([d['seat'] for d in plan['plan']['devices']], seats)

    def test_clarification_retains_context_and_reloads(self):
        first = self.plan('파이썬 수업 준비해줘')
        self.assertEqual(first['status'], 'clarify')
        loaded = self.client.get('/api/conversations/' + first['conversation_id']).json()
        self.assertEqual(loaded['messages'][0]['content'], '파이썬 수업 준비해줘')
        second = self.plan('1~4번', conversation_id=first['conversation_id'], version=first['version'])
        self.assertEqual(second['status'], 'ready')
        self.assertEqual(len(second['messages']), 4)

    def test_missing_lab_unknown_seat_and_unsupported(self):
        self.assertEqual(self.post('/conversations/turn', {'text': '전체 PC에 Python 설치'})['status'], 'clarify')
        self.assertEqual(self.plan('1~5번 파이썬 설치')['status'], 'clarify')
        self.assertEqual(self.plan('1번 Python Git 설치')['status'], 'unsupported')
        self.assertEqual(self.plan('저쪽 컴퓨터에 설치해줘')['status'], 'clarify')

    def test_strict_ai_result_and_no_silent_subset(self):
        for changes, state in [({'seats': [True]}, 'ai_error'), ({'seats': ['1']}, 'ai_error'),
                               ({'seats': [1, 99]}, 'clarify'), ({'profile': 'shell'}, 'unsupported'),
                               ({'version': '3.12.10'}, 'clarify'), ({'scope': 'remote_user'}, 'clarify'),
                               ({'command': 'whoami'}, 'ai_error')]:
            raw = parsed(); raw.update(changes)
            self.service.interpreter = Mock(interpret=Mock(return_value=raw))
            self.assertEqual(self.plan()['status'], state)

    def test_ai_failure_is_not_mock_success(self):
        self.service.interpreter = Mock(interpret=Mock(side_effect=AIError('provider secret response')))
        result = self.plan()
        self.assertEqual(result['status'], 'ai_error')
        self.assertNotIn('plan_id', result)
        self.assertNotIn('secret', json.dumps(result))

    def test_lost_job_response_confirmation_recovers_same_job_after_configuration_changes(self):
        plan = self.plan('1번 Python 설치')
        job = self.execute(plan)
        self.finish(job)
        self.post('/profile', {'version':'3.14.8', 'scope':'machine'})
        recovered = self.post('/plans/confirm', self.ref(plan))
        self.assertEqual(recovered['status'], 'executed')
        self.assertEqual(recovered['job_id'], job)
        self.assertEqual(self.post('/jobs', self.ref(plan))['job_id'], job)
        self.post('/plans/confirm', {**self.ref(plan), 'version':plan['plan_version']+1}, 409)
        with self.service.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT state FROM plans WHERE id=?', (plan['plan_id'],)).fetchone()[0], 'executed')

    def test_confirmation_version_and_client_override(self):
        plan = self.plan()
        ref = self.ref(plan)
        self.post('/jobs', ref, 409)
        self.post('/plans/confirm', {**ref, 'approved': True}, 422)
        self.post('/plans/confirm', {**ref, 'version': ref['version'] + 1}, 409)
        self.post('/plans/confirm', ref)
        self.post('/jobs', {**ref, 'seats': [1]}, 422)

    def test_mock_flow_history_events_and_statistics(self):
        self.service.executor = MockExecutor({2: 'connection_failed', 3: 'verification_failed', 4: 'mock_reused'})
        job = self.execute(self.plan())
        result = self.finish(job)
        self.assertEqual([r['status'] for r in result['results']], ['mock_installed', 'connection_failed', 'verification_failed', 'mock_reused'])
        self.assertEqual(result['summary']['real_success'], 0)
        self.assertEqual(result['summary']['mock_success'], 2)
        self.assertEqual(result['summary']['completed'], 4)
        failed_id = result['results'][1]['device_id']
        reused_id = result['results'][3]['device_id']
        self.assertNotIn('install', [e['stage'] for e in result['events'] if e['device_id'] in (failed_id, reused_id)])
        self.assertNotIn('version', result['results'][1]['detail'])
        self.assertEqual(self.client.get('/api/jobs').json()[0]['id'], job)

    def test_default_demo_has_four_outcomes_and_read_only_followup(self):
        self.service.executor = MockExecutor()
        job = self.execute(self.plan())
        result = self.finish(job)
        self.assertEqual([r['status'] for r in result['results']], ['mock_installed', 'mock_reused', 'connection_failed', 'verification_failed'])
        self.assertEqual(result['summary']['mock_success'], 2)
        self.assertEqual(result['summary']['real_success'], 0)
        self.assertEqual(result['summary']['completed'], 4)
        answer = self.plan('이 작업의 결과와 원인을 분석해줘', job_id=job)
        self.assertEqual(answer['status'], 'answer')
        self.assertIn('3번 PC: 연결 실패', answer['question'])
        self.assertIn('4번 PC: 설치 검증 실패', answer['question'])
        self.assertIn('실제 PC 상태는 아닙니다', answer['question'])
        self.assertEqual(self.service.store.job(job)['results'], result['results'])
        self.post(f"/jobs/{job}/devices/{result['results'][3]['device_id']}/reconcile", {})
        reviewed = self.finish(job)
        self.assertEqual(reviewed['results'][3]['status'], 'not_installed')
        self.assertEqual(reviewed['summary']['real_success'], 0)

    def test_support_acknowledgements_do_not_revive_the_executed_plan(self):
        self.service.executor = MockExecutor()
        plan = self.plan()
        job = self.execute(plan)
        self.finish(job)
        saved = self.client.get('/api/conversations/' + plan['conversation_id']).json()
        for text in ('결과와 원인을 분석해줘', '눌렀어', '아직 똑같아', '그럼 어떻게 해?', '설치하지 말고 설명해줘'):
            saved = self.plan(text, conversation_id=saved['conversation_id'], version=saved['version'])
            self.assertEqual(saved['status'], 'answer', text)
            self.assertNotIn('plan_id', saved)
            self.assertEqual(saved['job_id'], job)
            self.assertEqual(len(self.client.get('/api/jobs').json()), 1)
        retry = self.plan('3번만 다시 설치해줘', conversation_id=saved['conversation_id'], version=saved['version'])
        self.assertEqual(retry['status'], 'ready')
        self.assertEqual([d['seat'] for d in retry['plan']['devices']], [3])
        self.assertEqual(len(self.client.get('/api/jobs').json()), 1)

    def test_support_distinguishes_pending_and_completed_installation_checks(self):
        self.service.executor = MockExecutor()
        job = self.execute(self.plan())
        result = self.finish(job)
        device = result['results'][3]['device_id']
        def context():
            with self.service.store.connect() as db:
                return self.service.job_context(db, job, 'demo')['results'][3]
        self.assertNotIn('installation_check', context())
        answer = self.plan('눌렀어', job_id=job)
        self.assertEqual(answer['status'], 'answer')
        self.assertNotIn('installation_check', context())
        gate = threading.Event()
        self.addCleanup(gate.set)
        original = self.service.executor.reconcile
        def slow(*args):
            gate.wait(3)
            return original(*args)
        with patch.object(self.service.executor, 'reconcile', side_effect=slow):
            self.post(f'/jobs/{job}/devices/{device}/reconcile', {})
            pending = context()['installation_check']
            self.assertEqual(pending['status'], 'checking')
            self.assertIsNone(pending['checked'])
            gate.set()
            self.finish(job)
        completed = context()
        self.assertEqual(completed['installation_check']['status'], 'not_installed')
        self.assertEqual(completed['installation_check']['checked'], completed['recorded_at'])
        self.assertGreater(completed['installation_check']['checked'], pending['started_at'])
        self.assertFalse(completed['locked'])
        self.assertEqual(len(self.client.get('/api/jobs').json()), 1)

    def test_support_receives_fresh_connection_checks_without_private_details(self):
        self.service.executor = MockExecutor()
        job = self.execute(self.plan())
        result = self.finish(job)
        device = result['results'][2]['device_id']
        answer = self.plan('원인을 분석해줘', job_id=job)
        self.post(f'/devices/{device}/readiness', {})
        followup = self.plan('눌렀어', conversation_id=answer['conversation_id'], version=answer['version'])
        self.assertEqual(followup['status'], 'answer')
        self.assertIn('연결 확인도 실패', followup['question'])
        self.assertIn('4번', followup['question'])
        self.service.interpreter = Mock(interpret=Mock(return_value={**parsed(), 'status':'answer', 'question':'확인 결과를 읽었습니다.'}))
        with self.service.store.connect(write=True) as db:
            stored = json.loads(db.execute('SELECT readiness FROM devices WHERE id=?', (device,)).fetchone()[0])
            stored.update(message='private-message', host='private-host', key='private-key')
            db.execute('UPDATE devices SET readiness=? WHERE id=?', (dump(stored), device))
        self.plan('다시 봐줘', job_id=job)
        context = self.service.interpreter.interpret.call_args.args[1]['job']
        check = context['results'][2]['connection_check']
        self.assertEqual(check['status'], 'connection_failed')
        self.assertEqual(check['mode'], 'mock')
        self.assertIn('checked', check)
        self.assertNotIn('private-', json.dumps(context))
        self.assertNotIn('configuration', json.dumps(check))
        self.assertEqual(self.service.store.job(job)['results'], result['results'])
        for change in ({'checked': '2000-01-01T00:00:00+00:00'}, {'mode':'ssh'}, {'configuration':'old-settings'}):
            with self.subTest(change=change), self.service.store.connect(write=True) as db:
                db.execute('UPDATE devices SET readiness=? WHERE id=?', (dump({**stored, **change}), device))
            self.plan('다시 봐줘', job_id=job)
            context = self.service.interpreter.interpret.call_args.args[1]['job']
            self.assertNotIn('connection_check', context['results'][2])

    def test_concurrent_duplicate_and_overlapping_plan(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        original = self.service.executor.run
        def slow(*args):
            gate.wait(3)
            return original(*args)
        self.service.executor.run = Mock(side_effect=slow)
        plan = self.plan('1번 Python 설치')
        other = self.plan('1번 Python 설치')
        ref = self.ref(plan)
        self.post('/plans/confirm', ref)
        with ThreadPoolExecutor(8) as pool:
            responses = list(pool.map(lambda _: self.post('/jobs', ref), range(8)))
        self.assertEqual(len({r['job_id'] for r in responses}), 1)
        self.assertEqual(sum(r['created'] for r in responses), 1)
        self.post('/plans/confirm', self.ref(other))
        self.post('/jobs', self.ref(other), 409)
        gate.set()
        self.finish(responses[0]['job_id'])
        self.assertEqual(self.service.executor.run.call_count, 1)

    def test_at_most_four_workers_and_all_device_locks_are_released(self):
        devices = [Device(seat=seat, device_uuid=str(uuid.uuid4()), host=f'192.0.2.{seat}') for seat in range(5, 9)]
        self.service.store.register('demo', devices)
        gate, full = threading.Event(), threading.Event()
        guard = threading.Lock()
        active = peak = 0
        def blocked(device, profile, emit):
            nonlocal active, peak
            with guard:
                active += 1
                peak = max(active, peak)
                if active == 4:
                    full.set()
            try:
                if not gate.wait(3):
                    raise TimeoutError('test gate')
                return {'status': 'mock_installed'}
            finally:
                with guard:
                    active -= 1
        self.service.executor.run = blocked
        try:
            job = self.execute(self.plan('1~8번 Python 설치'))
            self.assertTrue(full.wait(2))
            with self.service.store.connect() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM locks').fetchone()[0], 8)
            self.assertEqual(peak, 4)
        finally:
            gate.set()
        result = self.finish(job)
        self.assertEqual(result['summary']['mock_success'], 8)
        self.assertEqual(peak, 4)
        with self.service.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM locks').fetchone()[0], 0)

    def test_profile_changes_invalidate_confirmation(self):
        plan = self.plan()
        self.post('/plans/confirm', self.ref(plan))
        self.post('/profile', {'version': '3.14.7', 'scope': 'remote_user'})
        self.post('/jobs', self.ref(plan), 409)

    def test_all_seats_plan_invalidated_when_registry_grows(self):
        plan = self.plan('전체 PC에 파이썬 설치')
        self.post('/plans/confirm', self.ref(plan))
        device = Device(seat=5, device_uuid=str(uuid.uuid4()), host='192.168.50.15')
        self.post('/labs/demo/devices', {'devices': [device.model_dump()]})
        self.post('/jobs', self.ref(plan), 409)

    def test_conflicting_all_seats_flag_requests_clarification(self):
        value = parsed(); value.update(seats=[1,3,4], all_seats=True)
        self.service.interpreter = Mock(interpret=Mock(return_value=value))
        self.assertEqual(self.plan()['status'], 'clarify')

    def test_completed_and_pending_records_survive_new_server(self):
        dbpath = Path(self.tmp.name) / 'restart.sqlite3'
        first_app = create_app(dbpath, self.settings)
        with TestClient(first_app, base_url='http://127.0.0.1') as first:
            login(first)
            token = first.get('/api/catalog').json()['token']
            headers = {'X-InstallONE-Token': token}
            response = first.post('/api/conversations/turn', json={'text':'1번 Python 설치', 'lab_id':'demo'}, headers=headers).json()
            ref = self.ref(response)
            first.post('/api/plans/confirm', json=ref, headers=headers)
            with patch.object(first_app.state.service.pool, 'submit'):
                job = first.post('/api/jobs', json=ref, headers=headers).json()['job_id']
        with TestClient(create_app(dbpath, self.settings), base_url='http://127.0.0.1') as second:
            login(second)
            result = second.get('/api/jobs/' + job).json()
            self.assertEqual(result['state'], 'needs_review')
            self.assertEqual(result['results'][0]['status'], 'needs_review')
            self.assertEqual(len(result['events']), 2)
            resumed = second.get('/api/conversations/' + response['conversation_id']).json()
            self.assertEqual(resumed['messages'][:len(response['messages'])], response['messages'])
            self.assertEqual(resumed['job_id'], job)
            self.assertNotIn('plan_id', resumed)

    def test_device_changes_invalidate_confirmation(self):
        plan = self.plan()
        self.post('/plans/confirm', self.ref(plan))
        d = Device(seat=1, device_uuid=str(uuid.uuid4()), host='192.168.50.11')
        self.post('/labs/demo/devices', {'devices': [d.model_dump()]})
        self.post('/jobs', self.ref(plan), 409)

    def test_new_turn_supersedes_old_plan(self):
        plan = self.plan()
        self.post('/plans/confirm', self.ref(plan))
        self.plan('1번만 파이썬 설치', conversation_id=plan['conversation_id'], version=plan['version'])
        self.post('/jobs', self.ref(plan), 409)
        self.post('/conversations/turn', {'text': '2번', 'conversation_id': plan['conversation_id'], 'version': plan['version']}, 409)

    def test_explanation_is_not_installation_and_keeps_full_dialogue(self):
        plan = self.plan('1번 Python 설치')
        answer = {**parsed(), 'status':'answer', 'question':'현재 설정은 관리 계정용입니다. 학생 계정 사용은 따로 확인해야 해요.'}
        self.service.interpreter = Mock(interpret=Mock(return_value=answer))
        text = '잠깐만요, 그럼 학생들이 로그인해도 바로 쓰는 거예요? 아직 설치는 하지 마세요'
        response = self.plan(text, conversation_id=plan['conversation_id'], version=plan['version'])
        self.assertEqual(response['status'], 'answer')
        self.assertNotIn('plan_id', response)
        self.assertEqual(self.client.get('/api/jobs').json(), [])
        messages, context = self.service.interpreter.interpret.call_args.args
        self.assertEqual([m for m in messages if m['role'] == 'user'][-1], {'role':'user','content':text})
        self.assertEqual(messages[0]['content'], '1번 Python 설치')
        self.assertEqual(context['previous_selection']['profile'], 'python-lab')
        self.post('/plans/confirm', self.ref(plan), 409)

    def test_job_help_uses_minimal_fresh_evidence_without_executing(self):
        self.service.executor = MockExecutor({2:'needs_review'})
        job = self.execute(self.plan())
        outcome = self.finish(job)
        second = outcome['results'][1]
        with self.service.store.connect(write=True) as db:
            db.execute('UPDATE results SET detail=? WHERE job_id=? AND seat=2',
                       (dump({'reason':'permission_failed','message':'private-log-value','host':'private-host-value','key':'private-key-value'}), job))
            self.service.store.event(db, job, second['device_id'], 'private-stage-value', 'private-event-value')
        self.service.interpreter = Mock(interpret=Mock(return_value={**parsed(), 'status':'answer','question':'2번 PC의 상태를 먼저 확인해 주세요.'}))
        first = self.plan('아까 하나만 안 됐잖아. 왜 그래?', job_id=job)
        context = self.service.interpreter.interpret.call_args.args[1]['job']
        self.assertEqual(context['results'][1]['reason'], 'permission_failed')
        self.assertEqual(context['results'][1]['status'], 'needs_review')
        self.assertTrue(context['results'][1]['locked'])
        encoded = json.dumps(context)
        self.assertNotIn('private-', encoded)
        self.assertNotIn('device_id', encoded)
        self.assertNotIn(outcome['plan']['devices'][0]['host'], encoded)
        self.assertEqual(len(self.client.get('/api/jobs').json()), 1)
        self.assertNotIn('plan_id', first)
        self.post(f'/jobs/{job}/devices/{second["device_id"]}/reconcile', {})
        self.finish(job)
        next_turn = self.plan('그럼 지금은?', conversation_id=first['conversation_id'], version=first['version'])
        self.assertEqual(next_turn['job_id'], job)
        self.assertEqual(self.service.interpreter.interpret.call_args.args[1]['job']['results'][1]['status'], 'not_installed')
        self.assertEqual(len(self.client.get('/api/jobs').json()), 1)

    def test_empty_support_answer_keeps_evidence_and_allows_retry_without_installing(self):
        job = self.execute(self.plan('1번 Python 설치'))
        self.finish(job)
        before = self.service.store.job(job)
        reply = {**parsed(), 'status':'answer', 'question':''}
        self.service.interpreter = Mock(interpret=Mock(return_value=reply))
        text = '설치된 앱에는 JDK 21.0.13.10002가 보여. 설정을 바꾸지 않는 다음 확인을 알려줘.'
        failed = self.plan(text, job_id=job)
        self.assertEqual(failed['status'], 'ai_error')
        self.assertEqual(failed['error_code'], 'response_invalid')
        self.assertEqual(failed['job_id'], job)
        self.assertNotIn('plan_id', failed)
        self.assertEqual(self.client.get('/api/conversations/' + failed['conversation_id']).json(), failed)
        self.assertEqual(failed['messages'][-2], {'role':'user', 'content':text})
        reply['question'] = '알려주신 앱 목록과 저장된 검증 결과는 구분해서 확인하겠습니다.'
        retried = self.plan(text, conversation_id=failed['conversation_id'], version=failed['version'])
        self.assertEqual(retried['status'], 'answer')
        self.assertEqual(retried['question'], reply['question'])
        self.assertEqual(retried['job_id'], job)
        self.assertNotIn('plan_id', retried)
        messages, context = self.service.interpreter.interpret.call_args.args
        self.assertEqual(messages[0], {'role':'user', 'content':text})
        self.assertEqual(context['job']['results'][0]['seat'], 1)
        self.assertEqual(self.service.store.job(job), before)
        self.assertEqual(len(self.client.get('/api/jobs').json()), 1)
        with self.service.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM plans').fetchone()[0], 1)

    def test_other_lab_job_and_context_switch_rejected(self):
        job = self.execute(self.plan('1번 Python 설치'))
        self.finish(job)
        other = self.execute(self.plan('2번 Python 설치'))
        self.finish(other)
        lab = self.post('/labs', {'name':'다른 실습실'})['id']
        interpreter = Mock(interpret=Mock(return_value={**parsed(), 'status':'answer','question':'결과를 확인했습니다.'}))
        self.service.interpreter = interpreter
        self.post('/conversations/turn', {'text':'왜 안 돼?', 'lab_id':lab, 'job_id':job}, 400)
        interpreter.interpret.assert_not_called()
        first = self.plan('이 결과 설명해 줘', job_id=job)
        self.plan('이어서 설명해 줘', job_id=job, conversation_id=first['conversation_id'], version=first['version'])
        self.post('/conversations/turn', {'text':'다른 거', 'lab_id':'demo', 'job_id':other,
                  'conversation_id':first['conversation_id'], 'version':first['version'] + 1}, 409)

    def test_support_evidence_history_privacy_and_read_only_analysis(self):
        old = self.execute(self.plan('1번 Python 설치'))
        self.finish(old)
        job = self.execute(self.plan('1~4번 Python 설치'))
        finished = self.finish(job)
        device = finished['results'][3]['device_id']
        with self.service.store.connect(write=True) as db:
            db.execute('UPDATE results SET status=?,detail=? WHERE job_id=? AND seat=4', ('install_failed', dump(dict(
                reason='unknown', installer_exit_code=1, version='private-version', pip='private-pip',
                example='private-example', scope_verified='private-scope', message='private-log', api_key='private-key')), job))
            self.service.store.event(db, job, device, 'install_failed', 'private-stderr')
        answer = AIResult(**{**parsed(), 'status':'answer', 'question':'FAQ 초안: 4번 설치기 오류 코드 1. 원인은 추가 확인이 필요합니다.'})
        answer._ai_call = dict(model='fixture', completed_at='2026-11-29T10:00:00+00:00', usage={'total_tokens':14})
        self.service.interpreter = Mock(interpret=Mock(return_value=answer))
        before = self.service.store.job(job)
        reply = self.plan('문의와 기록으로 FAQ 초안 작성해줘', job_id=job)
        context = self.service.interpreter.interpret.call_args.args[1]['job']
        self.assertEqual(context['results'][3]['evidence'], {'installer_exit_code':1})
        self.assertEqual(context['results'][3]['timeline'][-1]['stage'], 'install_failed')
        self.assertEqual(context['counts']['install_failed'], 1)
        self.assertGreaterEqual(context['elapsed_seconds'], 0)
        self.assertEqual(len(context['recent_jobs']), 1)
        self.assertEqual(context['recent_jobs'][0]['created'], self.service.store.job(old)['created'])
        self.assertNotIn('private-', json.dumps(context))
        self.assertNotIn('device_uuid', json.dumps(context))
        self.assertEqual(before, self.service.store.job(job))
        self.assertEqual(len(self.service.store.history()), 2)
        self.assertNotIn('plan_id', reply)
        saved = self.client.get('/api/conversations/' + reply['conversation_id']).json()
        self.assertEqual(saved['ai_call'], answer._ai_call)
        self.assertEqual(saved['evidence_at'], context['observed_at'])

    def test_recent_support_cases_are_bounded_and_lab_scoped(self):
        ids = []
        for _ in range(5):
            job = self.execute(self.plan('1번 Python 설치'))
            self.finish(job)
            ids.append(job)
        other = self.post('/labs', {'name':'다른 실습실'})['id']
        with self.service.store.connect(write=True) as db:
            row = db.execute('SELECT plans.id,snapshot FROM plans JOIN jobs ON jobs.plan_id=plans.id WHERE jobs.id=?', (ids[-2],)).fetchone()
            snapshot = json.loads(row['snapshot'])
            snapshot['lab_id'] = other
            db.execute('UPDATE plans SET snapshot=? WHERE id=?', (dump(snapshot), row['id']))
            context = self.service.job_context(db, ids[-1], 'demo')
        self.assertEqual(len(context['recent_jobs']), 3)
        excluded = self.service.store.job(ids[-2])['created']
        self.assertNotIn(excluded, [j['created'] for j in context['recent_jobs']])
        self.assertTrue(all('recent_jobs' not in j for j in context['recent_jobs']))

    def test_large_lab_support_keeps_failure_and_recovery_evidence_below_request_limit(self):
        provider_settings = Settings(ai='haigpt', env_path=Path(self.tmp.name)/'.env')
        provider_settings.secrets = lambda: {'HAIGPT_API_KEY':'fixture-large-lab-key','HAIGPT_MODEL':'gpt-6-luna'}
        for count in (60, 100, 200):
            with self.subTest(seats=count):
                lab = self.post('/labs', {'name':f'{count}석 시험'})['id']
                self.post(f'/labs/{lab}/devices', {'devices':[
                    Device(seat=seat, device_uuid=str(uuid.uuid4()), host=f'10.{count}.0.{seat}').model_dump()
                    for seat in range(1,count+1)]})
                with self.service.store.connect(write=True) as db:
                    snapshot = self.service.snapshot(db, lab, list(range(1,count+1)))
                    jobs = []
                    for attempt in range(5):
                        identifier = f'large-{count}-{attempt}'
                        jobs.append(identifier)
                        created = datetime(2026,11,29,10,attempt,tzinfo=timezone.utc)
                        db.execute('INSERT INTO plans VALUES(?,?,?,?,?,?)', (identifier,'fixture',1,dump(snapshot),'consumed',created.isoformat()))
                        db.execute('INSERT INTO jobs VALUES(?,?,?,?,?)', (identifier,identifier,'ssh','finished',created.isoformat()))
                        for device in snapshot['devices']:
                            status = 'needs_review' if attempt == 3 and device['seat'] == 4 else (
                                'verified_after_review' if attempt == 4 and device['seat'] == 4 else 'installed')
                            detail = {'version':'3.14.7','pip':'26.2.1','example':'42','student_verified':False}
                            db.execute('INSERT INTO results VALUES(?,?,?,?,?)', (identifier,device['id'],device['seat'],status,dump(detail)))
                            for step, stage in enumerate(('queued','connection','preflight','install','verification',status)):
                                at = (created + timedelta(seconds=step+device['seat']/1000)).isoformat()
                                db.execute('INSERT INTO events(job_id,device_id,stage,message,created) VALUES(?,?,?,?,?)',
                                           (identifier,device['id'],stage,'private fixture log',at))
                before = self.service.store.job(jobs[3])
                captured = []
                def handle(request):
                    captured.append(request)
                    context = json.loads(json.loads(request.content)['messages'][0]['content'].split('서버 문맥: ')[-1])['job']
                    self.assertLess(len(request.content), 100_000)
                    self.assertEqual(context['results'][0]['seat'], 4)
                    self.assertEqual(context['results'][0]['status'], 'needs_review')
                    self.assertEqual(context['results'][0]['timeline'][-1]['stage'], 'needs_review')
                    self.assertEqual(sum(len(g['seats']) for g in context['results_groups']), count-1)
                    recovered = next(g for g in context['later_results_groups'] if 4 in g['seats'])
                    self.assertEqual(recovered['status'], 'verified_after_review')
                    self.assertTrue(recovered['same_profile'] and recovered['same_connection'])
                    self.assertEqual(recovered['evidence']['pip'], '26.2.1')
                    self.assertEqual(len(context['recent_jobs']), 3)
                    self.assertTrue(all(sum(len(g['seats']) for g in old['results_groups']) == count for old in context['recent_jobs']))
                    self.assertNotIn('private fixture log', request.content.decode())
                    answer = {**parsed(), 'status':'answer','question':'4번 후속 기록에서 검증됐습니다.'}
                    return httpx.Response(200, json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(answer)}}]})
                self.service.interpreter = Interpreter(provider_settings, httpx.MockTransport(handle))
                reply = self.post('/conversations/turn', {'text':'이후 해결 기록까지 보고 FAQ 초안을 작성해줘', 'lab_id':lab,'job_id':jobs[3]})
                self.assertEqual(reply['status'], 'answer')
                self.assertEqual(len(captured), 1)
                self.assertEqual(self.service.store.job(jobs[3]), before)
                self.assertNotIn('plan_id', reply)

    def test_old_failure_support_includes_later_device_recovery_without_execution(self):
        self.service.executor = MockExecutor({4:'connection_failed'})
        old = self.execute(self.plan())
        self.finish(old)
        self.service.executor = MockExecutor({})
        recovered = self.execute(self.plan('4번 Python 설치'))
        recovery = self.finish(recovered)
        # Later work on other seats must not push this PC's recovery outside a global history limit.
        for _ in range(4):
            self.finish(self.execute(self.plan('1번 Python 설치')))
        with self.service.store.connect(write=True) as db:
            db.execute("UPDATE results SET status='verified_after_review',detail=? WHERE job_id=?", (dump({
                'version':'3.14.7','example':'42','pip':'26.2.1','message':'private-recovery-log','key':'private-secret'}), recovered))
            self.service.store.event(db, recovered, recovery['results'][0]['device_id'], 'verified_after_review', 'private-event')
        before = self.client.get('/api/jobs').json()
        self.service.interpreter = Mock(interpret=Mock(return_value={**parsed(), 'status':'answer','question':'이후 검증 기록이 있습니다.'}))
        reply = self.plan('실패했던 4번은 지금 어떻게 해야 해?', job_id=old)
        context = self.service.interpreter.interpret.call_args.args[1]['job']
        self.assertEqual(context['results'][3]['status'], 'connection_failed')
        later = next(r for r in context['later_results'] if r['seat'] == 4)
        self.assertEqual(later['status'], 'verified_after_review')
        self.assertEqual(later['job_created'], recovery['created'])
        self.assertEqual(later['evidence'], {'version':'3.14.7','example':'42','pip':'26.2.1'})
        self.assertTrue(later['same_profile'] and later['same_connection'])
        self.assertTrue(context['results'][3]['registered_target_matches'])
        self.assertIsNotNone(later['recorded_at'])
        self.assertEqual(len(context['later_results']), 2)
        encoded = json.dumps(context)
        for secret in ('private-', 'device_uuid', 'device_id', self.catalog['devices'][3]['host'], self.catalog['devices'][3]['device_uuid']):
            self.assertNotIn(secret, encoded)
        self.assertEqual(self.client.get('/api/jobs').json(), before)
        self.assertNotIn('plan_id', reply)

    def test_later_support_uses_latest_attempt_even_when_failed_running_or_uncertain(self):
        jobs = []
        for _ in range(3):
            job = self.execute(self.plan('4번 Python 설치'))
            self.finish(job)
            jobs.append(job)
        self.service.interpreter = Mock(interpret=Mock(return_value={**parsed(), 'status':'answer','question':'마지막 기록을 확인했습니다.'}))
        previous = {}
        for status in ('authentication_failed', 'running', 'needs_review'):
            with self.subTest(status=status):
                with self.service.store.connect(write=True) as db:
                    db.execute('UPDATE results SET status=? WHERE job_id=?', (status, jobs[-1]))
                reply = self.plan('그럼 지금은?', job_id=jobs[0], **previous)
                context = self.service.interpreter.interpret.call_args.args[1]['job']
                self.assertEqual(len(context['later_results']), 1)
                self.assertEqual(context['later_results'][0]['status'], status)
                self.assertEqual(context['later_results'][0]['job_created'], self.service.store.job(jobs[-1])['created'])
                self.assertNotIn('plan_id', reply)
                previous = {'conversation_id':reply['conversation_id'], 'version':reply['version']}
        self.assertEqual(len(self.service.store.history()), 3)

    def test_later_support_matches_snapshot_identity_and_separates_configuration_changes(self):
        old = self.execute(self.plan('1번 Python 설치'))
        self.finish(old)
        newer = self.execute(self.plan('1번 Python 설치'))
        later = self.finish(newer)
        with self.service.store.connect() as db:
            row = db.execute('SELECT plans.id,snapshot FROM plans JOIN jobs ON jobs.plan_id=plans.id WHERE jobs.id=?', (newer,)).fetchone()
        original_snapshot = row['snapshot']
        for change in ('uuid', 'lab', 'program', 'mode', 'version', 'scope', 'connection', 'registration', 'reregistered'):
            with self.subTest(change=change), self.service.store.connect(write=True) as db:
                snapshot = json.loads(original_snapshot)
                if change == 'uuid': snapshot['devices'][0]['device_uuid'] = str(uuid.uuid4())
                if change == 'lab': snapshot['lab_id'] = 'another-lab'
                if change == 'program': snapshot['profile']['id'] = 'another-program'
                if change == 'version': snapshot['profile']['version'] = '3.14.8'
                if change == 'scope': snapshot['profile']['scope'] = 'remote_user'
                if change == 'connection': snapshot['devices'][0]['credential_id'] = 'another-account'
                if change == 'registration': db.execute('UPDATE devices SET device_uuid=? WHERE id=?', (str(uuid.uuid4()), later['results'][0]['device_id']))
                if change == 'reregistered': snapshot['devices'][0]['id'] = 'new-registration-id'
                db.execute('UPDATE results SET device_id=? WHERE job_id=?', (snapshot['devices'][0]['id'], newer))
                db.execute('UPDATE plans SET snapshot=? WHERE id=?', (dump(snapshot), row['id']))
                db.execute('UPDATE jobs SET mode=? WHERE id=?', ('ssh' if change == 'mode' else 'mock', newer))
                context = self.service.job_context(db, old, 'demo')
                if change in ('uuid','lab','program','mode'):
                    self.assertEqual(context['later_results'], [])
                else:
                    result = context['later_results'][0]
                    self.assertEqual(result['same_profile'], change not in ('version','scope'))
                    self.assertEqual(result['same_connection'], change != 'connection')
                    self.assertEqual(context['results'][0]['registered_target_matches'], change != 'registration')
                db.execute('UPDATE devices SET device_uuid=? WHERE id=?', (later['plan']['devices'][0]['device_uuid'], later['results'][0]['device_id']))

    def test_ai_cannot_plan_reinstall_for_locked_job_seats(self):
        self.service.executor = MockExecutor({2:'needs_review'})
        job = self.execute(self.plan('2번 Python 설치'))
        self.finish(job)
        self.service.interpreter = Mock(interpret=Mock(return_value={**parsed(), 'seats':[2]}))
        result = self.plan('그냥 또 깔아 줘', job_id=job)
        self.assertEqual(result['status'], 'answer')
        self.assertNotIn('plan_id', result)
        self.assertEqual(len(self.client.get('/api/jobs').json()), 1)

    def test_bulk_registration_is_atomic_and_identity_unique(self):
        lab = self.post('/labs', {'name': '실습실 A'})['id']
        a = Device(seat=8, device_uuid=str(uuid.uuid4()), host='192.168.50.18').model_dump()
        b = {**a, 'seat': 9}
        self.post(f'/labs/{lab}/devices', {'devices': [a,b]}, 409)
        self.assertFalse(any(d['lab_id'] == lab for d in self.client.get('/api/catalog').json()['devices']))
        self.post(f'/labs/{lab}/devices', {'devices': [a]})
        self.post('/labs/demo/devices', {'devices': [{**a, 'seat': 99, 'host': '192.168.50.19'}]}, 409)

    def test_pending_restart_keeps_locks_until_reconciliation(self):
        other = self.plan('1번 Python 설치')
        with patch.object(self.service.pool, 'submit'):
            job = self.execute(self.plan('1번 Python 설치'))
        self.service.store.recover()
        result = self.client.get('/api/jobs/' + job).json()
        self.assertEqual(result['results'][0]['status'], 'needs_review')
        device = result['results'][0]['device_id']
        self.post(f'/devices/{device}/remove', {}, 409)
        blocked = self.plan('1번 Python 설치')
        self.assertEqual(blocked['status'], 'answer')
        self.assertIn('다른 프로그램도', blocked['question'])
        self.post('/plans/confirm', self.ref(other))
        self.post('/jobs', self.ref(other), 409)
        self.post(f'/jobs/{job}/devices/{device}/reconcile', {})
        self.assertEqual(self.finish(job)['results'][0]['status'], 'not_installed')
        self.post('/jobs', self.ref(other))

    def test_static_files_reject_unc_before_filesystem_resolution(self):
        folder = Path(self.tmp.name) / 'assets'
        folder.mkdir()
        (folder / 'ok.txt').write_text('public asset', encoding='utf-8')
        self.app.mount('/audit-assets', StaticFiles(directory=folder))
        original = os.path.realpath
        def local_path(path, *args, **kwargs):
            self.assertFalse(str(path).startswith((chr(92)*2, '//')), 'UNC must be rejected before filesystem I/O')
            return original(path, *args, **kwargs)
        with patch('starlette.staticfiles.os.path.realpath', side_effect=local_path):
            self.assertEqual(self.client.get('/audit-assets/ok.txt').text, 'public asset')
            for path in ('%5C%5Caudit.invalid%5Cshare%5Cx', '%5C%5C%3F%5CUNC%5Caudit.invalid%5Cshare%5Cx'):
                self.assertEqual(self.client.get('/audit-assets/' + path).status_code, 404)

    def test_history_summary_preserves_totals_and_legacy_details_with_bounded_queries(self):
        for seat in range(1,5):
            job = self.execute(self.plan(f'{seat}번 Python 설치'))
            self.finish(job)
        legacy = self.client.get('/api/jobs').json()
        summary = self.client.get('/api/jobs?summary=true').json()
        self.assertEqual([j['id'] for j in legacy], [j['id'] for j in summary])
        for full, brief in zip(legacy, summary):
            self.assertEqual(full['summary'], brief['summary'])
            self.assertEqual(full['plan']['profile'], brief['plan']['profile'])
            self.assertNotIn('results', brief)
            self.assertNotIn('events', brief)
            self.assertNotIn('devices', brief['plan'])
        statements = []
        original = self.service.store.connect
        from contextlib import contextmanager
        @contextmanager
        def traced(write=False):
            with original(write) as db:
                db.set_trace_callback(statements.append)
                yield db
        with patch.object(self.service.store, 'connect', traced):
            self.service.store.history()
        queries = [q for q in statements if q.lstrip().upper().startswith(('SELECT','WITH'))]
        self.assertEqual(len(queries), 4)

    def test_history_preserves_pending_jobs_and_limits_finished_per_lab(self):
        self.service.executor = MockExecutor({1: 'needs_review'})
        pending = self.execute(self.plan('1번 Python 설치'))
        self.assertEqual(self.finish(pending)['state'], 'needs_review')
        with patch.object(self.service.pool, 'submit'):
            running = self.execute(self.plan('2번 Python 설치'))
        snapshot = self.service.store.job(pending)['plan']
        with self.service.store.connect(write=True) as db:
            for lab in ('demo', 'other-lab'):
                for n in range(51):
                    identifier = f'history-{lab}-{n}'
                    created = f'2099-01-01T00:00:{n:02d}+00:00'
                    db.execute('INSERT INTO plans VALUES(?,?,?,?,?,?)',
                               (identifier, 'history-fixture', 1, dump({**snapshot, 'lab_id':lab}), 'executed', created))
                    db.execute('INSERT INTO jobs VALUES(?,?,?,?,?)', (identifier, identifier, 'mock', 'finished', created))
        jobs = self.client.get('/api/jobs').json()
        ids = {j['id'] for j in jobs}
        self.assertIn(pending, ids)
        self.assertIn(running, ids)
        for lab in ('demo', 'other-lab'):
            self.assertEqual(sum(j['state']=='finished' and j['plan']['lab_id']==lab for j in jobs), 50)
            self.assertNotIn(f'history-{lab}-0', ids)
            self.assertIn(f'history-{lab}-50', ids)
        device = self.service.store.job(pending)['results'][0]['device_id']
        self.post(f'/jobs/{pending}/devices/{device}/reconcile', {})
        self.assertEqual(self.finish(pending)['state'], 'finished')
        with self.service.store.connect() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM locks WHERE device_id=?', (device,)).fetchone())

    def test_unrelated_credentials_do_not_block_saved_job_recovery(self):
        key, hosts = Path(self.tmp.name)/'key', Path(self.tmp.name)/'known_hosts'
        key.touch(); hosts.touch()
        credentials = {'lab': {'user':'audit', 'identity_file':str(key), 'known_hosts':str(hosts)}}
        self.settings.executor = 'ssh'
        self.settings.credentials = lambda: credentials
        data = {k:self.catalog['devices'][0][k] for k in Device.model_fields}
        data['approved_test_vm'] = True
        self.service.store.register('demo', [Device(**data)])
        self.service.executor = MockExecutor({1:'needs_review'})
        plan = self.plan('1번 Python 설치')
        job = self.execute(plan)
        result = self.finish(job)
        device = result['results'][0]['device_id']
        self.assertEqual(set(plan['plan']['configuration']), {device})
        credentials['another-pc'] = {**credentials['lab'], 'user':'another'}
        payload = dict(status='verified', device_uuid=data['device_uuid'], version='3.14.7', example='42',
                       pip='26.2.1', scope='machine', student_verified=False, launch_ready=True)
        runner = Mock(return_value=subprocess.CompletedProcess([], 0, json.dumps(payload), ''))
        self.service.executor = SSHExecutor(self.settings, runner=runner)
        self.post(f'/jobs/{job}/devices/{device}/reconcile', {})
        result = self.finish(job)
        self.assertEqual(result['results'][0]['status'], 'verified_after_review')
        self.assertEqual(runner.call_count, 1)
        with self.service.store.connect() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM locks WHERE device_id=?', (device,)).fetchone())

    def prepare_remote_fixture(self):
        key, hosts = Path(self.tmp.name)/'key', Path(self.tmp.name)/'hosts'
        key.touch(); hosts.touch()
        self.settings.executor = 'ssh'
        self.settings.credentials = lambda: {'lab': dict(user='audit', identity_file=str(key), known_hosts=str(hosts))}
        data = {k: self.catalog['devices'][0][k] for k in Device.model_fields}
        data['approved_test_vm'] = True
        self.service.store.register('demo', [Device(**data)])
        return data

    def test_install_phase_reuse_scope_reaches_db_api_and_releases_lock(self):
        device = self.prepare_remote_fixture()
        with self.service.store.connect(write=True) as db:
            profile = json.loads(db.execute("SELECT data FROM profiles WHERE id='winget:Git.Git'").fetchone()[0])
            profile['catalog_mode'] = 'ssh'
            db.execute("UPDATE profiles SET data=? WHERE id='winget:Git.Git'", (dump(profile),))
        for remote_status in ('verified', 'reused', 'installed'):
            for scope_verified in (False, True, None):
                with self.subTest(status=remote_status, scope_verified=scope_verified):
                    payload = dict(status=remote_status, device_uuid=device['device_uuid'], package_id=profile['package_id'],
                                   version=profile['version'], scope='machine', verification='package_inventory', student_verified=False, launch_ready=True)
                    if scope_verified is not None:
                        payload['scope_verified'] = scope_verified
                    stages = ('ready',) if remote_status == 'verified' else ('ready', 'missing')
                    responses = [dict(status=s, device_uuid=device['device_uuid']) for s in stages] + [payload]
                    runner = Mock(side_effect=[subprocess.CompletedProcess([], 0, json.dumps(r), '') for r in responses])
                    self.service.executor = SSHExecutor(self.settings, runner=runner)
                    result = self.finish(self.execute(self.plan('1번 Git 설치')))
                    expected = ('reused' if remote_status == 'verified' else remote_status) if scope_verified is True else 'verification_failed'
                    self.assertEqual(result['results'][0]['status'], expected)
                    self.assertEqual(result['summary']['real_success'], int(scope_verified is True))
                    self.assertEqual(result['state'], 'finished')
                    self.assertEqual(runner.call_count, len(responses))
                    with self.service.store.connect() as db:
                        self.assertIsNone(db.execute('SELECT 1 FROM locks').fetchone())
                        self.assertEqual(db.execute('SELECT status FROM results WHERE job_id=?', (result['id'],)).fetchone()[0], expected)
                        if scope_verified is not True:
                            self.assertEqual(self.service.job_context(db, result['id'], 'demo')['results'][0]['reason'], 'scope_unverified')

    def test_eclipse_partial_install_review_and_ai_component_evidence(self):
        device = self.prepare_remote_fixture()
        identifier = 'winget:EclipseFoundation.Eclipse.Java'
        with self.service.store.connect(write=True) as db:
            profile = self.service.store.profile(db, identifier)
            profile['catalog_mode'] = 'ssh'
            profile['dependencies'][0]['catalog_mode'] = 'ssh'
            db.execute('UPDATE profiles SET data=? WHERE id=?', (dump(profile), identifier))
        jdk = profile['dependencies'][0]
        def reply(status, part):
            return subprocess.CompletedProcess([], 0, json.dumps(dict(status=status, device_uuid=device['device_uuid'],
                package_id=part['package_id'], version=part['version'], scope=part['scope'],
                verification='package_inventory', scope_verified=True, student_verified=False, launch_ready=True,
                product_code='{EDA66F05-1E77-48BF-96D1-D74358434223}' if part is jdk else '')), '')
        runner = Mock(side_effect=[reply(s, p) for s, p in [('ready',jdk), ('missing',jdk), ('installed',jdk),
                                                          ('ready',profile), ('missing',profile), ('unknown',profile), ('busy',profile)]])
        self.service.executor = SSHExecutor(self.settings, runner=runner)
        job = self.execute(self.plan('1번 이클립스 설치'))
        result = self.finish(job)
        self.assertEqual(result['state'], 'needs_review')
        self.assertEqual([c['status'] for c in result['results'][0]['detail']['components']], ['installed', 'needs_review'])
        with self.service.store.connect() as db:
            context = self.service.job_context(db, job, 'demo')
        evidence = context['results'][0]['evidence']['components']
        self.assertEqual(evidence[0]['package_id'], jdk['package_id'])
        self.assertEqual(evidence[0]['version'], jdk['version'])
        self.assertEqual(evidence[1]['status'], 'needs_review')
        self.assertTrue(context['results'][0]['locked'])
        runner = Mock(side_effect=[reply('verified',jdk), reply('verified',profile)])
        self.service.executor = SSHExecutor(self.settings, runner=runner)
        self.post(f'/jobs/{job}/devices/{result["results"][0]["device_id"]}/reconcile', {})
        self.finish(job)
        with self.service.store.connect() as db:
            context = self.service.job_context(db, job, 'demo')
        self.assertFalse(context['results'][0]['locked'])
        self.assertEqual(context['results'][0]['status'], 'verified_after_review')
        self.assertEqual(context['results'][0]['evidence']['version'], '2026-09')
        self.assertEqual(len(context['results'][0]['evidence']['components']), 2)
        pending = self.plan('1번 이클립스 설치')
        self.post('/plans/confirm', self.ref(pending))
        with self.service.store.connect(write=True) as db:
            profile['dependencies'][0]['version'] = '21.0.13.9'
            db.execute('UPDATE profiles SET data=? WHERE id=?', (dump(profile), identifier))
        self.post('/jobs', self.ref(pending), 409)

    def test_failed_jdk_requery_preserves_evidence_and_never_installs(self):
        device = self.prepare_remote_fixture()
        identifier = 'winget:EclipseFoundation.Eclipse.Java'
        with self.service.store.connect(write=True) as db:
            profile = self.service.store.profile(db, identifier)
            profile['catalog_mode'] = profile['dependencies'][0]['catalog_mode'] = 'ssh'
            db.execute('UPDATE profiles SET data=? WHERE id=?', (dump(profile), identifier))
        jdk = profile['dependencies'][0]
        payload = dict(status='verification_failed', device_uuid=device['device_uuid'], package_id=jdk['package_id'],
                       version='21.0.13.10002', reason='version_mismatch', scope='machine', verification='package_inventory', student_verified=False, launch_ready=True)
        responses = [dict(status=s, device_uuid=device['device_uuid']) for s in ('ready', 'missing')] + [payload]
        runner = Mock(side_effect=[subprocess.CompletedProcess([], 0, json.dumps(r), '') for r in responses])
        self.service.executor = SSHExecutor(self.settings, runner=runner)
        job = self.execute(self.plan('1번 이클립스 설치'))
        result = self.finish(job)
        self.assertEqual(result['summary']['real_success'], 0)
        self.assertEqual(runner.call_count, 3)  # Eclipse was never invoked after the JDK failure.
        device_id = result['results'][0]['device_id']
        with self.service.store.connect() as db:
            context = self.service.job_context(db, job, 'demo')['results'][0]
        self.assertEqual(context['reason'], 'version_mismatch')
        component = context['evidence']['components'][0]
        self.assertEqual(component['reason'], 'version_mismatch')
        self.assertEqual(component['version'], '21.0.13.10002')
        self.assertEqual(component['expected_version'], jdk['version'])
        self.assertNotIn('scope_verified', component)
        self.assertFalse(context['locked'])

        # Probe both bundle parts, but no installation even when Eclipse is absent.
        runner = Mock(side_effect=[subprocess.CompletedProcess([], 0, json.dumps(r), '') for r in
                                  ({**payload, 'status':'invalid'}, dict(status='missing', device_uuid=device['device_uuid']))])
        self.service.executor = SSHExecutor(self.settings, runner=runner)
        with patch.object(SSHExecutor, 'run', side_effect=AssertionError('Requery must never install')):
            self.post(f'/jobs/{job}/devices/{device_id}/reconcile', {})
            result = self.finish(job)
        self.assertEqual(runner.call_count, 2)
        self.assertEqual([c['status'] for c in result['results'][0]['detail']['components']], ['verification_failed', 'not_installed'])
        self.assertEqual(result['summary']['real_success'], 0)
        with self.service.store.connect() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM locks').fetchone())

        # A corrected JDK probe must not claim that the absent Eclipse was installed.
        verified = {**payload, 'status':'verified', 'scope_verified':True,
                    'product_code':'{EDA66F05-1E77-48BF-96D1-D74358434223}'}
        verified.pop('reason')
        runner = Mock(side_effect=[subprocess.CompletedProcess([], 0, json.dumps(r), '') for r in
                                  (verified, dict(status='missing', device_uuid=device['device_uuid']))])
        self.service.executor = SSHExecutor(self.settings, runner=runner)
        with patch.object(SSHExecutor, 'run', side_effect=AssertionError('Requery must never install')):
            self.post(f'/jobs/{job}/devices/{device_id}/reconcile', {})
            result = self.finish(job)
        self.assertEqual(runner.call_count, 2)
        self.assertEqual(result['results'][0]['status'], 'not_installed')
        self.assertEqual(result['summary']['real_success'], 0)
        with self.service.store.connect() as db:
            context = self.service.job_context(db, job, 'demo')['results'][0]
        components = context['evidence']['components']
        self.assertEqual([c['status'] for c in components], ['verified_after_review', 'not_installed'])
        self.assertEqual(components[0]['version'], '21.0.13.10002')
        self.assertEqual(components[0]['expected_version'], '21.0.13.102')
        self.assertIs(components[0]['version_mapping_verified'], True)
        self.assertNotIn('version_mapping_verified', components[1])

    def test_failed_verification_requery_holds_lock_and_rejects_other_work(self):
        self.service.executor = MockExecutor({1:'verification_failed'})
        job = self.execute(self.plan('1번 Python 설치'))
        device = self.finish(job)['results'][0]['device_id']
        pending = self.plan('1번 Python 설치')
        self.post('/plans/confirm', self.ref(pending))
        with patch.object(self.service.pool, 'submit') as submit:
            self.post(f'/jobs/{job}/devices/{device}/reconcile', {})
            self.post(f'/jobs/{job}/devices/{device}/reconcile', {}, 409)
            self.post('/jobs', self.ref(pending), 409)
            self.assertEqual(submit.call_count, 1)
            with self.service.store.connect() as db:
                self.assertEqual(db.execute('SELECT job_id FROM locks WHERE device_id=?', (device,)).fetchone()[0], job)
        self.service.store.recover()
        self.post(f'/jobs/{job}/devices/{device}/reconcile', {})
        self.assertEqual(self.finish(job)['results'][0]['status'], 'not_installed')

        failed = self.execute(self.plan('1번 Python 설치'))
        self.finish(failed)
        with patch.object(self.service.pool, 'submit'):
            newer = self.execute(self.plan('1번 Python 설치'))
            self.post(f'/jobs/{failed}/devices/{device}/reconcile', {}, 409)
        with self.service.store.connect() as db:
            self.assertEqual(db.execute('SELECT job_id FROM locks WHERE device_id=?', (device,)).fetchone()[0], newer)

    def test_repeated_review_keeps_reason_until_verified_then_unlocks_new_plan(self):
        device = self.prepare_remote_fixture()
        self.service.executor = MockExecutor({1:'needs_review'})
        job = self.execute(self.plan('1번 Python 설치'))
        device_id = self.finish(job)['results'][0]['device_id']
        runner = Mock()
        self.service.executor = SSHExecutor(self.settings, runner=runner)
        for reason in ('installer_running', 'marker_unverified', 'reboot_required'):
            runner.return_value = subprocess.CompletedProcess([], 0, json.dumps(dict(
                status='busy', reason=reason, device_uuid=device['device_uuid'])), '')
            self.post(f'/jobs/{job}/devices/{device_id}/reconcile', {})
            result = self.finish(job)
            self.assertEqual(result['results'][0]['detail']['reason'], reason)
            with self.service.store.connect() as db:
                context = self.service.job_context(db, job, 'demo')['results'][0]
                self.assertTrue(context['locked'])
                self.assertEqual(context['reason'], reason)
            self.assertNotIn('plan', self.plan('1번 Python 설치'))
        payload = dict(status='verified', device_uuid=device['device_uuid'], version='3.14.7', example='42',
                       pip='26.2.1', scope='machine', student_verified=False, launch_ready=True)
        runner.return_value = subprocess.CompletedProcess([], 0, json.dumps(payload), '')
        with patch.object(SSHExecutor, 'run', side_effect=AssertionError('Requery must never install')):
            self.post(f'/jobs/{job}/devices/{device_id}/reconcile', {})
            result = self.finish(job)
        self.assertEqual(result['results'][0]['status'], 'verified_after_review')
        with self.service.store.connect() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM locks').fetchone())
        self.assertIn('plan', self.plan('1번 Python 설치'))
        self.assertEqual(runner.call_count, 4)

    def test_explicit_requery_uses_current_configuration_without_reapproving_install(self):
        device = self.prepare_remote_fixture()
        self.service.executor = MockExecutor({1:'verification_failed'})
        job = self.execute(self.plan('1번 Python 설치'))
        result = self.finish(job)
        device_id = result['results'][0]['device_id']
        snapshot = result['plan']
        snapshot['configuration'] = {device_id:'older-script-hash'}
        with self.service.store.connect(write=True) as db:
            db.execute('UPDATE plans SET snapshot=? WHERE id=(SELECT plan_id FROM jobs WHERE id=?)', (dump(snapshot), job))
        payload = dict(status='verified', device_uuid=device['device_uuid'], version='3.14.7', example='42',
                       pip='26.2.1', scope='machine', student_verified=False, launch_ready=True)
        runner = Mock(return_value=subprocess.CompletedProcess([], 0, json.dumps(payload), ''))
        self.service.executor = SSHExecutor(self.settings, runner=runner)
        with patch.object(SSHExecutor, 'run', side_effect=AssertionError('Requery must never install')):
            self.post(f'/jobs/{job}/devices/{device_id}/reconcile', {})
            result = self.finish(job)
        self.assertEqual(result['results'][0]['status'], 'verified_after_review')
        self.assertEqual(result['plan']['configuration'], snapshot['configuration'])
        self.assertEqual(runner.call_count, 1)

    def test_queued_install_and_requery_reject_configuration_changes(self):
        self.prepare_remote_fixture()
        for review in (False, True):
            with self.subTest(review=review):
                self.service.executor = MockExecutor({1:'verification_failed'})
                if review:
                    job = self.execute(self.plan('1번 Python 설치'))
                    device_id = self.finish(job)['results'][0]['device_id']
                    with patch.object(self.service.pool, 'submit') as submit:
                        self.post(f'/jobs/{job}/devices/{device_id}/reconcile', {})
                else:
                    with patch.object(self.service.pool, 'submit') as submit:
                        job = self.execute(self.plan('1번 Python 설치'))
                runner = Mock(side_effect=AssertionError('Changed settings must not reach SSH'))
                self.service.executor = SSHExecutor(self.settings, runner=runner)
                worker, *args = submit.call_args.args
                with patch.object(self.settings, 'fingerprint', return_value='changed-after-request'):
                    worker(*args)
                result = self.finish(job)['results'][0]
                self.assertEqual(result['status'], 'needs_review' if review else 'connection_failed')
                self.assertEqual(result['detail']['reason'], 'configuration_error')
                runner.assert_not_called()

    def test_failed_job_requery_rejects_changed_registered_target(self):
        self.service.executor = MockExecutor({1:'verification_failed'})
        job = self.execute(self.plan('1번 Python 설치'))
        device_id = self.finish(job)['results'][0]['device_id']
        with self.service.store.connect() as db:
            original = json.loads(db.execute('SELECT data FROM devices WHERE id=?', (device_id,)).fetchone()[0])
        for field, value in dict(seat=99, device_uuid=str(uuid.uuid4()), host='192.0.2.99', port=2222,
                                 credential_id='changed', approved_test_vm=not original['approved_test_vm']).items():
            with self.subTest(field=field):
                with self.service.store.connect(write=True) as db:
                    db.execute('UPDATE devices SET data=? WHERE id=?', (dump({**original, field:value}), device_id))
                with patch.object(self.service.pool, 'submit') as submit:
                    self.post(f'/jobs/{job}/devices/{device_id}/reconcile', {}, 409)
                    submit.assert_not_called()
        with self.service.store.connect() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM locks WHERE device_id=?', (device_id,)).fetchone())

    def test_reboot_required_is_not_failed_or_success_and_retains_lock(self):
        device = self.prepare_remote_fixture()
        responses = [dict(status=s, device_uuid=device['device_uuid']) for s in ('ready', 'missing', 'reboot_required')]
        responses[-1]['installer_exit_code'] = 3010
        runner = Mock(side_effect=[subprocess.CompletedProcess([], 0, json.dumps(r), '') for r in responses])
        self.service.executor = SSHExecutor(self.settings, runner=runner)
        result = self.finish(self.execute(self.plan('1번 Python 설치')))
        self.assertEqual(result['state'], 'needs_review')
        self.assertEqual(result['summary']['real_success'], 0)
        self.assertEqual(result['results'][0]['detail']['reason'], 'reboot_required')
        self.assertEqual(result['results'][0]['detail']['installer_exit_code'], 3010)
        self.assertIn('자동 재부팅하지 않습니다', result['results'][0]['detail']['message'])
        with self.service.store.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM locks WHERE job_id=?', (result['id'],)).fetchone()[0], 1)

    def test_guard_origin_host_peer_token_and_validation(self):
        self.assertEqual(self.client.post('/api/labs', json={'name': 'x'}).status_code, 403)
        self.assertEqual(self.client.post('/api/labs', json={'name': 'x'}, headers={**self.headers, 'Origin': 'https://evil.example'}).status_code, 403)
        self.assertEqual(self.client.get('/api/catalog', headers={'Host': 'evil.example'}).status_code, 403)
        self.post('/labs/demo/devices', {'devices': [{'seat': True}]}, 422)
        remote = TestClient(self.app, base_url='http://127.0.0.1', client=('192.168.1.2', 9000))
        self.assertEqual(remote.get('/api/catalog').status_code, 403)

    def test_second_server_cannot_recover_live_jobs(self):
        second = create_app(self.path, self.settings)
        with self.assertRaises(RuntimeError):
            with TestClient(second, base_url='http://127.0.0.1'):
                pass

    def test_readiness_is_explicitly_mock_and_no_credentials_exposed(self):
        device = self.catalog['devices'][0]['id']
        result = self.post(f'/devices/{device}/readiness', {})
        self.assertEqual(result['status'], 'mock_ready')
        self.assertEqual(result['mode'], 'mock')
        response = self.client.get('/api/catalog').text
        self.assertNotIn('identity_file', response)
        self.assertNotIn('HAIGPT_API_KEY', response)


class ProviderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.env_path = Path(folder.name)/'.env'

    def test_haigpt_contract_with_mock_transport(self):
        settings = Settings(ai='haigpt', env_path=self.env_path)
        settings.secrets = lambda: {'HAIGPT_API_KEY': 'test-only-key', 'HAIGPT_MODEL': 'gpt-6-luna'}
        def handler(request):
            self.assertEqual(str(request.url), 'https://factchat-cloud.mindlogic.ai/v1/gateway/chat/completions/')
            payload = json.loads(request.content)
            self.assertEqual(payload['messages'][-1]['content'], '1-4번에 파이썬 깔아줘')
            self.assertEqual(payload['model'], 'gpt-6-luna')
            return httpx.Response(200, json={'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(parsed())}}]})
        result = Interpreter(settings, httpx.MockTransport(handler)).interpret([{'role':'user','content':'1-4번에 파이썬 깔아줘'}], {'seats':[1,2,3,4]})
        self.assertEqual(result.seats, [1,2,3,4])

    def test_failure_redirect_and_malformed_responses(self):
        settings = Settings(ai='haigpt', env_path=self.env_path)
        settings.secrets = lambda: {'HAIGPT_API_KEY': 'test-secret', 'HAIGPT_MODEL': 'gpt-6-luna'}
        for code in (302, 401, 403, 429, 500):
            provider = Interpreter(settings, httpx.MockTransport(lambda req: httpx.Response(code, text='test-secret')))
            with self.assertRaises(AIError) as error:
                provider.interpret([], {})
            self.assertNotIn('test-secret', str(error.exception))
        with self.assertRaises(ValueError):
            strict_json('{"seats":[],"seats":[1]}')

    def test_provider_never_returns_echoed_secret(self):
        settings = Settings(ai='haigpt', env_path=self.env_path)
        settings.secrets = lambda: {'HAIGPT_API_KEY':'sensitive-test-key', 'HAIGPT_MODEL':'gpt-6-luna'}
        value = parsed(); value['question'] = 'sensitive-test-key'
        response = {'choices':[{'finish_reason':'stop','message':{'content':json.dumps(value)}}]}
        provider = Interpreter(settings, httpx.MockTransport(lambda req: httpx.Response(200, json=response)))
        with self.assertRaises(AIError) as error:
            provider.interpret([], {})
        self.assertNotIn('sensitive-test-key', str(error.exception))

    def test_profile_version_and_source_constraints(self):
        for version in ('latest', "3.14.7';whoami", '2.7.18'):
            with self.assertRaises(ValueError):
                ProfileEdit(version=version, scope='remote_user')
        self.assertEqual(profile_data()['version'], '3.14.7')
        for address in ('127.0.0.1', '0.0.0.0', '8.8.8.8', '169.254.1.2'):
            with self.assertRaises(ValueError):
                Device(seat=1, device_uuid=str(uuid.uuid4()), host=address)


if __name__ == '__main__':
    unittest.main()
