"""Conversation, confirmation and worker lifecycle share one server-owned plan."""
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from datetime import datetime
import json
import re
from .ai import AIError, Interpreter, reject_secrets
from .models import AIResult, launch_info
from .executors import SSHExecutor, VERIFICATION_MESSAGES, CONNECTION_MESSAGES, PACKAGE_MANAGER_MESSAGES, REVIEW_MESSAGES
from .settings import digest
from .storage import Conflict, dump, now, uid


JOB_STATES = set('queued running checking needs_review finished mock_installed mock_reused installed reused verified_after_review not_installed connection_failed install_failed verification_failed authentication_failed host_key_failed identity_mismatch permission_failed configuration_error package_manager_missing reboot_required scope_unverified unsupported_os busy unknown missing invalid verified server_interrupted'.split())


class Service:
    def __init__(self, store, settings, executor, interpreter=None):
        self.store, self.settings, self.executor = store, settings, executor
        self.interpreter = interpreter or Interpreter(settings)
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix='installone')
        store.recover()

    def close(self):
        self.pool.shutdown(wait=True)

    def snapshot(self, db, lab, seats, profile_id='python-lab'):
        registered = self.store.devices(db, lab)
        for device in registered:
            device.pop('readiness')
        devices = [d for d in registered if d['seat'] in seats]
        if not devices or len(devices) != len(set(seats)):
            raise Conflict('등록 대상이 변경되었습니다. 새 계획을 확인하세요.')
        return dict(lab_id=lab, devices=devices, profile=self.store.profile(db, profile_id),
                    registry=digest(registered), ai=self.settings.ai, mode=self.settings.executor,
                    configuration={d['id']: self.settings.fingerprint(d['credential_id']) for d in devices})

    def result_context(self, db, job_id, item):
        detail = json.loads(item['detail'])
        reason = detail.get('reason')
        events = db.execute('SELECT id,stage,created FROM events WHERE job_id=? AND device_id=? ORDER BY id DESC LIMIT 8', (job_id, item['device_id'])).fetchall()
        timeline = [dict(stage=e['stage'], at=e['created']) for e in reversed(events)
                    if e['stage'] in JOB_STATES | {'connection','preflight','install','verification','reconcile'}]
        evidence = {}
        for key in ('version', 'expected_version', 'pip'):
            pattern = r'[0-9]+(?:\.[0-9]+){1,3}' if key == 'pip' else r'[0-9][0-9A-Za-z._+-]{0,63}'
            if isinstance(detail.get(key), str) and re.fullmatch(pattern, detail[key]):
                evidence[key] = detail[key]
        if detail.get('example') == '42':
            evidence['example'] = '42'
        if type(detail.get('installer_exit_code')) is int:
            evidence['installer_exit_code'] = detail['installer_exit_code']
        for key in ('scope_verified', 'student_verified', 'version_mapping_verified', 'launch_ready'):
            if type(detail.get(key)) is bool:
                evidence[key] = detail[key]
        if detail.get('verification') == 'package_inventory':
            evidence['verification'] = 'package_inventory'
        components = []
        for component in detail.get('components', [])[:2]:
            if not isinstance(component, dict) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+-]{1,100}', str(component.get('package_id', ''))):
                continue
            component_evidence = dict(package_id=component['package_id'], status=component['status'] if component.get('status') in JOB_STATES else 'unknown')
            for key in ('version', 'expected_version'):
                if isinstance(component.get(key), str) and re.fullmatch(r'[0-9][0-9A-Za-z._+-]{0,63}', component[key]):
                    component_evidence[key] = component[key]
            if isinstance(component.get('reason'), str) and component['reason'] in JOB_STATES | VERIFICATION_MESSAGES.keys() | CONNECTION_MESSAGES.keys() | PACKAGE_MANAGER_MESSAGES.keys() | REVIEW_MESSAGES.keys():
                component_evidence['reason'] = component['reason']
            if type(component.get('scope_verified')) is bool:
                component_evidence['scope_verified'] = component['scope_verified']
            if type(component.get('launch_ready')) is bool:
                component_evidence['launch_ready'] = component['launch_ready']
            if component.get('version_mapping_verified') is True:
                component_evidence['version_mapping_verified'] = True
            components.append(component_evidence)
        if components:
            evidence['components'] = components
        result = dict(seat=item['seat'], status=item['status'] if item['status'] in JOB_STATES else 'unknown',
            reason=reason if isinstance(reason, str) and reason in JOB_STATES | VERIFICATION_MESSAGES.keys() | CONNECTION_MESSAGES.keys() | PACKAGE_MANAGER_MESSAGES.keys() | REVIEW_MESSAGES.keys() else '',
            stage=timeline[-1]['stage'] if timeline else '', evidence=evidence, timeline=timeline,
            recorded_at=events[0]['created'] if events else None,
            locked=bool(db.execute('SELECT 1 FROM locks WHERE device_id=?', (item['device_id'],)).fetchone()))
        recheck = db.execute("SELECT id,created FROM events WHERE job_id=? AND device_id=? AND stage='reconcile' ORDER BY id DESC LIMIT 1", (job_id, item['device_id'])).fetchone()
        if recheck:
            completed = (item['status'] not in ('queued', 'running', 'checking') and events and
                         events[0]['id'] > recheck['id'] and events[0]['stage'] == item['status'])
            result['installation_check'] = dict(started_at=recheck['created'],
                status=result['status'] if completed else 'checking', checked=result['recorded_at'] if completed else None)
        return result

    def job_context(self, db, job_id, lab, include_history=True):
        row = db.execute('SELECT jobs.mode,jobs.state,jobs.created,plans.snapshot FROM jobs JOIN plans ON jobs.plan_id=plans.id WHERE jobs.id=?', (job_id,)).fetchone()
        if not row:
            raise LookupError('작업을 찾을 수 없습니다.')
        plan = json.loads(row['snapshot'])
        if plan['lab_id'] != lab:
            raise ValueError('선택한 실습실의 작업만 함께 볼 수 있습니다.')
        results = [self.result_context(db, job_id, item) for item in
                   db.execute('SELECT device_id,seat,status,detail FROM results WHERE job_id=? ORDER BY seat', (job_id,))]
        last = db.execute('SELECT MAX(created) FROM events WHERE job_id=?', (job_id,)).fetchone()[0]
        elapsed = max(0, round((datetime.fromisoformat(last) - datetime.fromisoformat(row['created'])).total_seconds(), 1)) if last else None
        # Allowlisted evidence only; raw messages, addresses, paths and credentials stay local.
        context = dict(mode=row['mode'], state=row['state'], observed_at=now(), created=row['created'],
                    last_event_at=last, elapsed_seconds=elapsed, counts=dict(Counter(r['status'] for r in results)),
                    profile={k:plan['profile'][k] for k in ('id','name','version','scope')}, results=results,
                    launch=launch_info(plan['profile']))
        if include_history:
            registered = {d['seat']: dict(device_uuid=d['device_uuid'], readiness=json.loads(d['readiness']),
                                         credential_id=json.loads(d['data'])['credential_id'])
                          for d in db.execute('SELECT * FROM devices WHERE lab_id=?', (lab,))}
            original = {d['seat']: d for d in plan['devices']}
            for result in results:
                result['registered_target_matches'] = registered.get(result['seat'], {}).get('device_uuid') == original[result['seat']]['device_uuid']
            # Match snapshot UUIDs locally, then take the latest attempt, including failures and work still running.
            later = db.execute('''WITH matching AS (
                SELECT r.*,j.created,p.snapshot,d.value AS device_snapshot,
                       json_extract(o.value,'$.seat') AS original_seat,
                       ROW_NUMBER() OVER (PARTITION BY json_extract(o.value,'$.id')
                                         ORDER BY j.created DESC,j.id DESC) AS position
                FROM jobs j JOIN plans p ON p.id=j.plan_id JOIN results r ON r.job_id=j.id
                JOIN json_each(p.snapshot,'$.devices') d ON json_extract(d.value,'$.id')=r.device_id
                JOIN json_each(?,'$.devices') o ON json_extract(o.value,'$.device_uuid')=json_extract(d.value,'$.device_uuid')
                WHERE json_extract(p.snapshot,'$.lab_id')=? AND json_extract(p.snapshot,'$.profile.id')=?
                  AND j.mode=? AND j.created>?
            ) SELECT * FROM matching WHERE position=1 ORDER BY original_seat''',
                (row['snapshot'], lab, plan['profile']['id'], row['mode'], row['created'])).fetchall()
            context['later_results'] = []
            for item in later:
                newer = json.loads(item['snapshot'])['profile']
                newer_device = json.loads(item['device_snapshot'])
                result = self.result_context(db, item['job_id'], item)
                result.update(seat=item['original_seat'], recorded_seat=item['seat'], job_created=item['created'],
                    profile={k:newer[k] for k in ('id','name','version','scope')}, launch=launch_info(newer),
                    same_profile=all(plan['profile'].get(k) == newer.get(k) for k in ('id','version','scope','engine','package_id','executable','dependencies')),
                    same_connection=original[item['original_seat']]['credential_id'] == newer_device['credential_id'])
                context['later_results'].append(result)
            configurations = {}
            for result in results + context['later_results']:
                device = registered.get(result['seat'])
                if not device or device['device_uuid'] != original[result['seat']]['device_uuid']:
                    continue
                check = device['readiness']
                if check.get('mode') != row['mode'] or check.get('status') not in JOB_STATES | {'ready', 'mock_ready'}:
                    continue
                credential = device['credential_id']
                if credential not in configurations:
                    configurations[credential] = self.settings.fingerprint(credential)
                if check.get('configuration') != configurations[credential]:
                    continue
                try:
                    if datetime.fromisoformat(check['checked']) < datetime.fromisoformat(result['recorded_at'] or row['created']):
                        continue
                except (KeyError, TypeError, ValueError):
                    continue
                result['connection_check'] = {k:check[k] for k in ('status', 'checked', 'mode')}
                if isinstance(check.get('reason'), str) and check['reason'] in JOB_STATES | CONNECTION_MESSAGES.keys() | PACKAGE_MANAGER_MESSAGES.keys() | REVIEW_MESSAGES.keys():
                    result['connection_check']['reason'] = check['reason']
            recent = db.execute('''SELECT jobs.id FROM jobs JOIN plans ON jobs.plan_id=plans.id
                WHERE json_extract(plans.snapshot,'$.lab_id')=? AND json_extract(plans.snapshot,'$.profile.id')=?
                AND jobs.id!=? AND jobs.created<=? ORDER BY jobs.created DESC,jobs.id DESC LIMIT 3''',
                (lab, plan['profile']['id'], job_id, row['created'])).fetchall()
            context['recent_jobs'] = []
            for previous in recent:
                other = self.job_context(db, previous['id'], lab, include_history=False)
                for result in other['results']:
                    result.pop('timeline')
                context['recent_jobs'].append(other)
        return context

    def turn(self, request):
        reject_secrets(request.text, self.settings)
        text = request.text.strip()
        if not text:
            raise ValueError('요청을 입력하세요.')
        conversation_id = request.conversation_id or uid()
        with self.store.connect(write=True) as db:
            row = db.execute('SELECT * FROM conversations WHERE id=?', (conversation_id,)).fetchone()
            if request.conversation_id and not row:
                raise LookupError()
            if row and (row['version'] != request.version or row['state'] == 'interpreting'):
                raise Conflict('대화가 변경되었거나 해석 중입니다. 새로고침하세요.')
            lab = request.lab_id or (row['lab_id'] if row else None)
            if row and row['lab_id'] and lab != row['lab_id']:
                raise Conflict('실습실 변경은 새 대화에서 시작하세요.')
            if lab and not db.execute('SELECT 1 FROM labs WHERE id=?', (lab,)).fetchone():
                raise ValueError('등록된 실습실을 선택하세요.')
            previous = json.loads(row['response']) if row else {}
            if previous.get('plan_id'):
                executed = db.execute('SELECT id FROM jobs WHERE plan_id=?', (previous['plan_id'],)).fetchone()
                if executed:
                    previous['job_id'] = executed['id']
            job_id = request.job_id or previous.get('job_id')
            if previous.get('job_id') and job_id != previous['job_id']:
                raise Conflict('다른 작업은 새 대화에서 질문해 주세요.')
            job = self.job_context(db, job_id, lab) if job_id else None
            messages = json.loads(row['messages']) if row else []
            if len(messages) >= 40:
                raise ValueError('대화 길이 제한입니다. 새 요청을 시작하세요.')
            messages.append({'role': 'user', 'content': text})
            version = (row['version'] if row else 0) + 1
            db.execute('INSERT INTO conversations VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET '
                       'lab_id=excluded.lab_id,version=excluded.version,messages=excluded.messages,state=excluded.state,response=excluded.response',
                       (conversation_id, lab, version, dump(messages), 'interpreting', dump(dict(ai=self.settings.ai, job_id=job_id, updated_at=now()))))
            db.execute("UPDATE plans SET state='superseded' WHERE conversation_id=? AND state IN ('ready','confirmed')", (conversation_id,))
            catalog = dict(seats=[d['seat'] for d in self.store.devices(db, lab)] if lab else [],
                           lab_id=lab, profiles=self.store.profiles(db))
            catalog_digest = digest(catalog)
        try:
            try:
                selection = {k:previous.get(k) for k in ('status','profile','seats','all_seats','scope','evidence_at')}
                raw = self.interpreter.interpret(messages, {**catalog, 'previous_selection': selection, 'job': job})
                result = AIResult.model_validate(raw.model_dump() if isinstance(raw, AIResult) else raw)
                response = result.model_dump()
                if isinstance(raw, AIResult) and raw._ai_call:
                    response['ai_call'] = raw._ai_call
                if job:
                    response['evidence_at'] = job['observed_at']
            except AIError as exc:
                response = dict(status='ai_error', question=str(exc), error_code=exc.code, http_status=exc.http_status)
            except ValueError:
                response = dict(status='ai_error', question=str(AIError('response_invalid')), error_code='response_invalid')
            with self.store.connect(write=True) as db:
                current = dict(seats=[d['seat'] for d in self.store.devices(db, lab)] if lab else [],
                               lab_id=lab, profiles=self.store.profiles(db))
                if response['status'] != 'ai_error':
                    seats = catalog['seats'] if result.all_seats else result.seats
                    profile = next((p for p in catalog['profiles'] if p['id'] == result.profile), None)
                    if result.status == 'answer':
                        return self.store.finish_turn(db, conversation_id, version, response)
                    elif result.unsupported or result.status == 'unsupported':
                        response.update(status='unsupported', question=result.question or '목록에 없는 프로그램은 추가 요청으로 남길 수 있습니다. 삭제·업데이트는 지원하지 않습니다.')
                    elif not lab:
                        response.update(status='clarify', question='어느 실습실인가요? 실습실을 선택한 뒤 답변해 주세요.')
                    elif not catalog['seats']:
                        response.update(status='clarify', question='현재 선택한 실습실에 등록된 PC가 없습니다. PC 연결에서 PC를 먼저 등록한 뒤 다시 요청해 주세요.')
                    elif set(result.seats) - set(catalog['seats']):
                        unknown = sorted(set(result.seats) - set(catalog['seats']))
                        response.update(status='clarify', question=f'{", ".join(map(str, unknown))}번 PC는 이 실습실에 등록되어 있지 않습니다. 좌석을 다시 알려 주세요.')
                    elif result.all_seats and result.seats and set(result.seats) != set(catalog['seats']):
                        response.update(status='clarify', question='전체 좌석과 개별 대상 해석이 다릅니다. 제외 조건을 포함해 다시 알려 주세요.')
                    elif result.profile and not profile:
                        response.update(status='unsupported', question='아직 등록되지 않은 프로그램입니다. 프로그램 추가 요청으로 남겨 주세요.')
                    elif profile and ((result.version and result.version != profile['version']) or
                          (result.scope and result.scope != profile['scope'])):
                        scope = '모든 사용자' if profile['scope'] == 'machine' else '원격 관리 계정'
                        response.update(status='clarify', question=f'등록된 설정은 {profile["name"]} {profile["version"]}, {scope}용입니다. 이 설정으로 진행할까요? 다른 설정이 필요하면 프로그램 관리에서 변경할 수 있습니다.')
                    elif not seats or not result.profile or result.status == 'clarify':
                        response.update(status='clarify', question=result.question or '어느 좌석에 어떤 프로그램을 설치할까요?')
                    elif catalog_digest != digest(current):
                        response.update(status='clarify', question='해석 중 등록 정보가 바뀌었습니다. 다시 요청해 주세요.')
                    elif blocked := self.blocking_message(db, lab, seats):
                        response.update(status='answer', question=blocked)
                    else:
                        plan_id = uid()
                        snapshot = self.snapshot(db, lab, sorted(set(seats)), profile['id'])
                        db.execute('INSERT INTO plans VALUES(?,?,?,?,?,?)',
                                   (plan_id, conversation_id, version, dump(snapshot), 'ready', now()))
                        response.update(status='ready', plan_id=plan_id, plan_version=version, plan=snapshot, question='계획의 대상·버전·설치 범위를 확인해 주세요.')
                return self.store.finish_turn(db, conversation_id, version, response)
        except Exception:
            # A failed snapshot or provider must not leave the conversation permanently busy.
            with self.store.connect(write=True) as db:
                return self.store.finish_turn(db, conversation_id, version, dict(status='ai_error', error_code='request_failed',
                    question='요청을 마치지 못했습니다. 서버 설정을 확인한 뒤 같은 요청을 다시 보내 주세요.'))

    def discard_plan(self, ref):
        with self.store.connect(write=True) as db:
            row = db.execute('SELECT * FROM plans WHERE id=?', (ref.plan_id,)).fetchone()
            if not row:
                raise LookupError()
            if row['version'] != ref.version:
                raise Conflict('계획 버전 불일치')
            if row['state'] in ('ready', 'confirmed'):
                db.execute("UPDATE plans SET state='superseded' WHERE id=?", (ref.plan_id,))
                conversation = db.execute('SELECT * FROM conversations WHERE id=?', (row['conversation_id'],)).fetchone()
                response = json.loads(conversation['response'])
                for key in ('plan', 'plan_id', 'plan_version', 'messages'):
                    response.pop(key, None)
                version = conversation['version'] + 1
                response.update(status='answer', version=version, question='이전 설치 계획을 폐기했습니다. 새 요청을 시작해 주세요.')
                messages = json.loads(conversation['messages'])
                messages.append({'role': 'assistant', 'content': response['question']})
                db.execute("UPDATE conversations SET version=?,state='answer',messages=?,response=? WHERE id=?",
                           (version, dump(messages), dump(response), row['conversation_id']))
                return {'status': 'superseded'}
            return {'status': row['state']}

    def checked_plan(self, db, ref):
        row = db.execute('SELECT * FROM plans WHERE id=?', (ref.plan_id,)).fetchone()
        if not row:
            raise LookupError()
        if row['version'] != ref.version or row['state'] not in ('ready', 'confirmed', 'executed'):
            raise Conflict('계획이 변경되었거나 폐기되었습니다. 새 계획을 확인하세요.')
        snapshot = json.loads(row['snapshot'])
        if snapshot['profile']['id'] not in {p['id'] for p in self.store.profiles(db)}:
            raise Conflict('기본 배포 버전이 변경되었습니다. 새 계획을 확인하세요.')
        current = self.snapshot(db, snapshot['lab_id'], [d['seat'] for d in snapshot['devices']], snapshot['profile']['id'])
        if snapshot != current:
            raise Conflict('PC·프로필·서버 설정이 변경되었습니다. 새 계획을 확인하세요.')
        return row, snapshot

    def confirm(self, ref):
        with self.store.connect(write=True) as db:
            old = db.execute('SELECT jobs.id,plans.version FROM jobs JOIN plans ON plans.id=jobs.plan_id WHERE plan_id=?',
                             (ref.plan_id,)).fetchone()
            if old:
                if old['version'] != ref.version:
                    raise Conflict('계획 버전 불일치')
                return {'status': 'executed', 'job_id': old['id'], 'plan_id': ref.plan_id, 'version': ref.version}
            self.checked_plan(db, ref)
            db.execute("UPDATE plans SET state='confirmed' WHERE id=?", (ref.plan_id,))
        return {'status': 'confirmed', 'plan_id': ref.plan_id, 'version': ref.version}

    @staticmethod
    def blocking_message(db, lab, seats):
        rows = db.execute('''SELECT devices.seat,json_extract(plans.snapshot,'$.profile.name') AS name
            FROM locks JOIN devices ON devices.id=locks.device_id JOIN jobs ON jobs.id=locks.job_id
            JOIN plans ON plans.id=jobs.plan_id
            WHERE devices.lab_id=? AND devices.seat IN (SELECT value FROM json_each(?)) ORDER BY devices.seat''',
            (lab, dump(seats))).fetchall()
        if rows:
            targets = ', '.join(f"{row['seat']}번 PC ({row['name']})" for row in rows[:10])
            return f'{targets}의 이전 작업이 진행 중이거나 완료 여부를 확인하지 못했습니다. 다른 프로그램도 아직 설치할 수 없어요. 작업 내역에서 해당 작업을 열고, 확인 필요 상태라면 ‘설치 상태 다시 확인’을 눌러 주세요.'

    def execute(self, ref):
        with self.store.connect(write=True) as db:
            old = db.execute('SELECT jobs.id,plans.version FROM jobs JOIN plans ON plans.id=jobs.plan_id WHERE plan_id=?', (ref.plan_id,)).fetchone()
            if old:
                if old['version'] != ref.version:
                    raise Conflict('계획 버전 불일치')
                return {'job_id': old['id'], 'created': False}
            row, snapshot = self.checked_plan(db, ref)
            if row['state'] != 'confirmed':
                raise Conflict('먼저 서버에 저장된 계획을 확인하세요.')
            if self.settings.executor == 'ssh' and snapshot['profile'].get('catalog_mode') == 'mock':
                raise Conflict('체험용 프로그램입니다. 실제 검색 결과로 다시 등록하세요.')
            if blocked := self.blocking_message(db, snapshot['lab_id'], [d['seat'] for d in snapshot['devices']]):
                raise Conflict(blocked)
            for device in snapshot['devices']:
                if self.settings.executor == 'ssh' and not device['approved_test_vm']:
                    raise Conflict('관리자가 승인한 테스트 VM만 실행할 수 있습니다.')
            job = uid()
            db.execute('INSERT INTO jobs VALUES(?,?,?,?,?)', (job, ref.plan_id, snapshot['mode'], 'running', now()))
            for device in snapshot['devices']:
                db.execute('INSERT INTO locks VALUES(?,?)', (device['id'], job))
                db.execute('INSERT INTO results(job_id,device_id,seat,status) VALUES(?,?,?,?)', (job, device['id'], device['seat'], 'queued'))
                self.store.event(db, job, device['id'], 'queued', '확인된 서버 계획 실행 대기')
            db.execute("UPDATE plans SET state='executed' WHERE id=?", (ref.plan_id,))
            conversation = db.execute('SELECT * FROM conversations WHERE id=?', (row['conversation_id'],)).fetchone()
            response = json.loads(conversation['response'])
            for key in ('plan', 'plan_id', 'plan_version'):
                response.pop(key, None)
            version = conversation['version'] + 1
            response.update(status='answer', version=version, job_id=job, updated_at=now(),
                            question='설치를 시작했습니다. 작업 내역에서 진행 상황을 확인하거나 이 대화를 이어갈 수 있습니다.')
            messages = json.loads(conversation['messages'])
            messages.append({'role':'assistant', 'content':response['question']})
            db.execute("UPDATE conversations SET state='answer',version=?,messages=?,response=? WHERE id=?",
                       (version, dump(messages), dump(response), row['conversation_id']))
        for device in snapshot['devices']:
            self.pool.submit(self.run_seat, job, device, snapshot['profile'], False)
        return {'job_id': job, 'created': True}

    def run_seat(self, job, device, profile, review, review_configuration=None):
        def emit(stage, message):
            with self.store.connect(write=True) as db:
                self.store.event(db, job, device['id'], stage, message)
        with self.store.connect(write=True) as db:
            db.execute('UPDATE results SET status=? WHERE job_id=? AND device_id=?', ('checking' if review else 'running', job, device['id']))
        try:
            engine = self.executor
            if isinstance(engine, SSHExecutor):
                with self.store.connect() as db:
                    snapshot = json.loads(db.execute('SELECT snapshot FROM plans JOIN jobs ON plans.id=jobs.plan_id WHERE jobs.id=?', (job,)).fetchone()[0])
                configuration = review_configuration if review and review_configuration is not None else snapshot['configuration']
                engine = SSHExecutor(self.settings, engine.runner, expected_configuration=configuration)
            result = (engine.reconcile(device, profile, emit) if review else engine.run(device, profile, emit))
        except Exception:
            result = {'status': 'needs_review', 'message': '작업 처리 중 오류. 실제 상태 확인 전 재실행 금지.'}
        with self.store.connect(write=True) as db:
            # Older records preserve the initial timeout reason only in their event message.
            if review and result['status'] == 'needs_review' and result.get('reason') in ({'unknown', 'connection_failed', 'authentication_failed', 'host_key_failed', 'configuration_error'} | CONNECTION_MESSAGES.keys()):
                events = db.execute('SELECT stage,message FROM events WHERE job_id=? AND device_id=? ORDER BY id', (job, device['id'])).fetchall()
                stages = {e['stage'] for e in events}
                initial = next((e['message'] for e in events if e['stage'] == 'needs_review'), None)
                if 'connection' in stages and 'install' not in stages and initial == CONNECTION_MESSAGES['response_timeout']:
                    result = {**result, 'status': 'connection_failed',
                              'message': '이전 작업은 설치 명령을 보내기 전 점검에서 중단됐습니다. 설치를 실행하지 않은 기록을 확인해 새 설치 제한을 해제했습니다. PC 연결 상태는 별도로 확인해 주세요.'}
            status = result['status']
            db.execute('UPDATE results SET status=?,detail=? WHERE job_id=? AND device_id=?', (status, dump(result), job, device['id']))
            self.store.event(db, job, device['id'], status, result.get('message', status))
            if status != 'needs_review':
                db.execute('DELETE FROM locks WHERE device_id=? AND job_id=?', (device['id'], job))
            statuses = [r[0] for r in db.execute('SELECT status FROM results WHERE job_id=?', (job,))]
            state = 'running' if any(s in ('queued', 'running', 'checking') for s in statuses) else ('needs_review' if 'needs_review' in statuses else 'finished')
            db.execute('UPDATE jobs SET state=? WHERE id=?', (state, job))

    def reconcile(self, job, device_id):
        with self.store.connect(write=True) as db:
            row = db.execute('SELECT * FROM results WHERE job_id=? AND device_id=?', (job, device_id)).fetchone()
            if not row or row['status'] not in ('needs_review', 'verification_failed'):
                raise Conflict('확인 필요 또는 검증 실패 결과만 재조회할 수 있습니다.')
            snapshot = json.loads(db.execute('SELECT snapshot FROM plans JOIN jobs ON plans.id=jobs.plan_id WHERE jobs.id=?', (job,)).fetchone()[0])
            if snapshot['mode'] != self.settings.executor:
                raise Conflict('원래 실행 모드로 서버를 시작하세요.')
            device = next(d for d in snapshot['devices'] if d['id'] == device_id)
            registered = next((d for d in self.store.devices(db, snapshot['lab_id']) if d['id'] == device_id), None)
            fields = ('seat', 'device_uuid', 'host', 'port', 'credential_id', 'approved_test_vm')
            if not registered or any(registered[key] != device[key] for key in fields):
                raise Conflict('이 작업 이후 PC 등록 정보가 변경되었습니다. PC 연결 화면에서 현재 대상을 확인하세요.')
            lock = db.execute('SELECT job_id FROM locks WHERE device_id=?', (device_id,)).fetchone()
            if lock and lock['job_id'] != job:
                raise Conflict('이 PC의 다른 작업을 먼저 확인하세요. 동시에 상태를 재조회할 수 없습니다.')
            if not lock:
                db.execute('INSERT INTO locks(device_id,job_id) VALUES(?,?)', (device_id, job))
            # A new read-only request uses current code/settings; installation keeps its approved snapshot.
            configuration = {device_id: self.settings.fingerprint(device['credential_id'])}
            self.store.event(db, job, device_id, 'reconcile', '현재 연결 설정으로 설치 상태만 재조회합니다. 설치 명령은 보내지 않습니다.')
            db.execute("UPDATE results SET status='checking' WHERE job_id=? AND device_id=?", (job, device_id))
            db.execute("UPDATE jobs SET state='running' WHERE id=?", (job,))
        self.pool.submit(self.run_seat, job, device, snapshot['profile'], True, configuration)
        return {'status': 'checking'}
