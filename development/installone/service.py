"""Conversation, confirmation and worker lifecycle share one server-owned plan."""
from concurrent.futures import ThreadPoolExecutor
import json
from .ai import AIError, Interpreter
from .models import AIResult
from .executors import SSHExecutor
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

    def job_context(self, db, job_id, lab):
        row = db.execute('SELECT jobs.mode,jobs.state,plans.snapshot FROM jobs JOIN plans ON jobs.plan_id=plans.id WHERE jobs.id=?', (job_id,)).fetchone()
        if not row:
            raise LookupError('작업을 찾을 수 없습니다.')
        plan = json.loads(row['snapshot'])
        if plan['lab_id'] != lab:
            raise ValueError('선택한 실습실의 작업만 함께 볼 수 있습니다.')
        results = []
        for item in db.execute('SELECT device_id,seat,status,detail FROM results WHERE job_id=? ORDER BY seat', (job_id,)):
            detail = json.loads(item['detail'])
            reason = detail.get('reason')
            event = db.execute('SELECT stage FROM events WHERE job_id=? AND device_id=? ORDER BY id DESC LIMIT 1', (job_id, item['device_id'])).fetchone()
            stage = event['stage'] if event else ''
            results.append(dict(seat=item['seat'], status=item['status'] if item['status'] in JOB_STATES else 'unknown',
                reason=reason if isinstance(reason, str) and reason in JOB_STATES else '',
                stage=stage if stage in JOB_STATES | {'connection','preflight','install','verification','reconcile'} else '',
                locked=bool(db.execute('SELECT 1 FROM locks WHERE device_id=?', (item['device_id'],)).fetchone())))
        # Only server-defined states leave the machine; raw logs, addresses and credentials stay local.
        return dict(mode=row['mode'], state=row['state'],
                    profile={k:plan['profile'][k] for k in ('id','name','version','scope')}, results=results)

    def turn(self, request):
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
                selection = {k:previous.get(k) for k in ('status','profile','seats','all_seats','scope')}
                raw = self.interpreter.interpret(messages, {**catalog, 'previous_selection': selection, 'job': job})
                result = AIResult.model_validate(raw.model_dump() if isinstance(raw, AIResult) else raw)
                response = result.model_dump()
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
                        response.update(question=result.question or '궁금한 내용이나 화면에 나온 문제를 편하게 알려 주세요.')
                    elif result.unsupported or result.status == 'unsupported':
                        response.update(status='unsupported', question=result.question or '목록에 없는 프로그램은 추가 요청으로 남길 수 있습니다. 삭제·업데이트는 지원하지 않습니다.')
                    elif not lab:
                        response.update(status='clarify', question='어느 실습실인가요? 실습실을 선택한 뒤 답변해 주세요.')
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
                    elif job and any(r['seat'] in seats and r['locked'] for r in job['results']):
                        response.update(status='answer', question='요청한 PC에 진행 중이거나 확인이 필요한 작업이 있습니다. 재설치 전에 설치 상태를 먼저 확인해 주세요.')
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
            for device in snapshot['devices']:
                if db.execute('SELECT 1 FROM locks WHERE device_id=?', (device['id'],)).fetchone():
                    raise Conflict('대상 PC에 진행 중이거나 확인 필요한 작업이 있습니다.')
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

    def run_seat(self, job, device, profile, review):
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
                engine = SSHExecutor(self.settings, engine.runner, expected_configuration=snapshot['configuration'])
            result = (engine.reconcile(device, profile, emit) if review else engine.run(device, profile, emit))
        except Exception:
            result = {'status': 'needs_review', 'message': '작업 처리 중 오류. 실제 상태 확인 전 재실행 금지.'}
        with self.store.connect(write=True) as db:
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
            if not row or row['status'] != 'needs_review':
                raise Conflict('확인 필요한 결과만 재조회할 수 있습니다.')
            snapshot = json.loads(db.execute('SELECT snapshot FROM plans JOIN jobs ON plans.id=jobs.plan_id WHERE jobs.id=?', (job,)).fetchone()[0])
            if snapshot['mode'] != self.settings.executor:
                raise Conflict('원래 실행 모드로 서버를 시작하세요.')
            device = next(d for d in snapshot['devices'] if d['id'] == device_id)
            db.execute("UPDATE results SET status='checking' WHERE job_id=? AND device_id=?", (job, device_id))
            db.execute("UPDATE jobs SET state='running' WHERE id=?", (job,))
        self.pool.submit(self.run_seat, job, device, snapshot['profile'], True)
        return {'status': 'checking'}
