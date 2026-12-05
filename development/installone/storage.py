"""SQLite snapshots and durable device locks, adapted from sunwoong's transaction model."""
from contextlib import contextmanager
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import uuid
from .models import default_programs, profile_data, launch_info


class Conflict(ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def uid():
    return uuid.uuid4().hex


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


class Store:
    def __init__(self, path, demo=False):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS labs(id TEXT PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS archived_labs(id TEXT PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS devices(
                  id TEXT PRIMARY KEY, lab_id TEXT NOT NULL REFERENCES labs(id), seat INTEGER NOT NULL,
                  device_uuid TEXT UNIQUE NOT NULL, host TEXT UNIQUE NOT NULL, data TEXT NOT NULL,
                  revision INTEGER NOT NULL, readiness TEXT NOT NULL DEFAULT '{}', UNIQUE(lab_id,seat));
                CREATE TABLE IF NOT EXISTS profiles(id TEXT PRIMARY KEY, data TEXT NOT NULL, revision INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY, lab_id TEXT, version INTEGER NOT NULL,
                  messages TEXT NOT NULL, state TEXT NOT NULL, response TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS plans(id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL,
                  version INTEGER NOT NULL, snapshot TEXT NOT NULL, state TEXT NOT NULL, created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, plan_id TEXT UNIQUE NOT NULL REFERENCES plans(id),
                  mode TEXT NOT NULL, state TEXT NOT NULL, created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS results(job_id TEXT NOT NULL REFERENCES jobs(id), device_id TEXT NOT NULL,
                  seat INTEGER NOT NULL, status TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '{}', PRIMARY KEY(job_id,device_id));
                CREATE TABLE IF NOT EXISTS locks(device_id TEXT PRIMARY KEY, job_id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, job_id TEXT NOT NULL,
                  device_id TEXT NOT NULL, stage TEXT NOT NULL, message TEXT NOT NULL, created TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS events_job ON events(job_id);
                CREATE TABLE IF NOT EXISTS program_requests(id TEXT PRIMARY KEY, name TEXT NOT NULL,
                  note TEXT NOT NULL, state TEXT NOT NULL, created TEXT NOT NULL, profile_id TEXT);
                -- Seat map per lab, kept apart from labs so archived_labs can still copy labs rows as-is.
                CREATE TABLE IF NOT EXISTS lab_layouts(lab_id TEXT PRIMARY KEY, data TEXT NOT NULL);
            ''')
            db.execute('INSERT OR IGNORE INTO profiles VALUES(?,?,1)', ('python-lab', dump(profile_data())))
            for profile in default_programs('mock' if demo else 'ssh'):
                db.execute('INSERT OR IGNORE INTO profiles VALUES(?,?,1)', (profile['id'], dump(profile)))
            if demo and not db.execute('SELECT 1 FROM labs UNION ALL SELECT 1 FROM archived_labs').fetchone():
                db.execute('INSERT INTO labs VALUES(?,?)', ('demo', '모의 실습실'))
                for seat in range(1, 5):
                    device = dict(seat=seat, device_uuid=str(uuid.uuid5(uuid.NAMESPACE_DNS, f'installone-demo-{seat}')),
                                  host=f'192.0.2.{seat}', port=22, credential_id='lab', approved_test_vm=False)
                    db.execute('INSERT INTO devices(id,lab_id,seat,device_uuid,host,data,revision) VALUES(?,?,?,?,?,?,1)',
                               (uid(), 'demo', seat, device['device_uuid'], device['host'], dump(device)))

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def recover(self):
        with self.connect(write=True) as db:
            rows = db.execute("SELECT job_id,device_id FROM results WHERE status IN ('queued','running','checking')").fetchall()
            for row in rows:
                db.execute("UPDATE results SET status='needs_review',detail=? WHERE job_id=? AND device_id=?",
                           (dump({'reason': 'server_interrupted', 'message': '서버 중단. 원격 작업 종료는 확인되지 않았습니다.'}), *row))
                self.event(db, *row, 'needs_review', '서버 재시작: 잠금을 보존하고 자동 재실행하지 않음')
            db.execute("UPDATE jobs SET state='needs_review' WHERE state='running'")
            for row in db.execute("SELECT id,version FROM conversations WHERE state='interpreting'").fetchall():
                self.finish_turn(db, row['id'], row['version'], dict(status='ai_error', error_code='server_interrupted',
                    question='요청 처리 중 서버가 중단되었습니다. 같은 요청을 다시 보내 주세요.'))

    @staticmethod
    def finish_turn(db, conversation_id, version, response):
        row = db.execute('SELECT * FROM conversations WHERE id=?', (conversation_id,)).fetchone()
        if not row or row['version'] != version or row['state'] != 'interpreting':
            raise Conflict('대화가 변경되었습니다. 새로고침하세요.')
        pending = json.loads(row['response'])
        response = {**{k: pending[k] for k in ('ai', 'job_id') if k in pending}, **response,
                    'conversation_id': conversation_id, 'lab_id': row['lab_id'], 'version': version, 'updated_at': now()}
        messages = json.loads(row['messages'])
        messages.append({'role': 'assistant', 'content': response['question']})
        db.execute('UPDATE conversations SET state=?,messages=?,response=? WHERE id=?',
                   (response['status'], dump(messages), dump(response), conversation_id))
        return {**response, 'messages': messages}

    @staticmethod
    def event(db, job, device, stage, message):
        db.execute('INSERT INTO events(job_id,device_id,stage,message,created) VALUES(?,?,?,?,?)',
                   (job, device, stage, message, now()))

    @staticmethod
    def devices(db, lab=None):
        rows = db.execute('SELECT * FROM devices' + (' WHERE lab_id=?' if lab else '') + ' ORDER BY seat', (lab,) if lab else ())
        return [{**json.loads(r['data']), 'id': r['id'], 'lab_id': r['lab_id'], 'revision': r['revision'],
                 'readiness': json.loads(r['readiness'])} for r in rows]

    @staticmethod
    def profile(db, identifier='python-lab'):
        row = db.execute('SELECT * FROM profiles WHERE id=?', (identifier,)).fetchone()
        if not row:
            raise Conflict('프로그램이 변경되었습니다. 다시 선택하세요.')
        return {**json.loads(row['data']), 'revision': row['revision']}

    @staticmethod
    def profiles(db):
        return [{**json.loads(row['data']), 'revision': row['revision']}
                for row in db.execute('SELECT * FROM profiles ORDER BY id')]

    def catalog(self):
        with self.connect() as db:
            return {'labs': [dict(r) for r in db.execute('SELECT * FROM labs ORDER BY name')],
                    'archived_labs': [dict(r) for r in db.execute('SELECT * FROM archived_labs ORDER BY name')],
                    'devices': self.devices(db), 'profile': self.profile(db), 'profiles': self.profiles(db),
                    'layouts': {r['lab_id']: json.loads(r['data']) for r in db.execute('SELECT * FROM lab_layouts')},
                    'program_requests': [dict(r) for r in db.execute('SELECT * FROM program_requests ORDER BY created DESC LIMIT 100')]}

    def register(self, lab, devices, db=None):
        if db is None:
            with self.connect(write=True) as connection:
                return self.register(lab, devices, connection)
        if not db.execute('SELECT 1 FROM labs WHERE id=?', (lab,)).fetchone():
            raise ValueError('실습실을 먼저 등록하세요.')
        if len({d.seat for d in devices}) != len(devices):
            raise ValueError('일괄 등록에 중복 좌석이 있습니다.')
        for model in devices:
            data = model.model_dump()
            old = db.execute('SELECT * FROM devices WHERE lab_id=? AND seat=?', (lab, model.seat)).fetchone()
            if old and db.execute('SELECT 1 FROM locks WHERE device_id=?', (old['id'],)).fetchone():
                raise Conflict('작업 중이거나 확인 필요한 PC는 교체할 수 없습니다.')
            identifier, revision = (old['id'], old['revision'] + 1) if old else (uid(), 1)
            db.execute('''INSERT INTO devices(id,lab_id,seat,device_uuid,host,data,revision) VALUES(?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET device_uuid=excluded.device_uuid,host=excluded.host,
               data=excluded.data,revision=excluded.revision,readiness='{}' ''',
                       (identifier, lab, model.seat, model.device_uuid, model.host, dump(data), revision))

    def rename_lab(self, lab_id, name):
        name = name.strip()
        if not name:
            raise ValueError('실습실 이름을 입력하세요.')
        with self.connect(write=True) as db:
            if not db.execute('UPDATE labs SET name=? WHERE id=?', (name, lab_id)).rowcount:
                raise LookupError('실습실 없음')
        return {'id': lab_id, 'name': name}

    def remove_lab(self, lab_id):
        with self.connect(write=True) as db:
            if not db.execute('SELECT 1 FROM labs WHERE id=?', (lab_id,)).fetchone():
                raise LookupError('실습실 없음')
            if db.execute('SELECT 1 FROM locks JOIN devices ON devices.id=locks.device_id WHERE devices.lab_id=?', (lab_id,)).fetchone():
                raise Conflict('작업 중이거나 확인 필요한 PC가 있는 실습실은 삭제할 수 없습니다.')
            if db.execute("SELECT 1 FROM conversations WHERE lab_id=? AND state='interpreting'", (lab_id,)).fetchone():
                raise Conflict('요청 해석 중입니다. 답변이 완료된 뒤 삭제하세요.')
            # Keep the lab identity so saved jobs and chats remain browsable after removal.
            db.execute('INSERT INTO archived_labs SELECT * FROM labs WHERE id=?', (lab_id,))
            db.execute("UPDATE plans SET state='superseded' WHERE json_extract(snapshot,'$.lab_id')=? AND state IN ('ready','confirmed')", (lab_id,))
            db.execute('DELETE FROM devices WHERE lab_id=?', (lab_id,))
            db.execute('DELETE FROM lab_layouts WHERE lab_id=?', (lab_id,))
            db.execute('DELETE FROM labs WHERE id=?', (lab_id,))

    def save_layout(self, lab_id, layout):
        """Replace the lab's seat map; every placed seat must be registered in that lab."""
        with self.connect(write=True) as db:
            if not db.execute('SELECT 1 FROM labs WHERE id=?', (lab_id,)).fetchone():
                raise LookupError('실습실 없음')
            seats = {row['seat'] for row in db.execute('SELECT seat FROM devices WHERE lab_id=?', (lab_id,))}
            unknown = sorted(int(seat) for seat in layout.cells if int(seat) not in seats)
            if unknown:
                raise ValueError(f"등록되지 않은 PC가 배치에 있습니다: {', '.join(map(str, unknown[:10]))}번")
            data = layout.model_dump()
            db.execute('INSERT INTO lab_layouts VALUES(?,?) ON CONFLICT(lab_id) DO UPDATE SET data=excluded.data',
                       (lab_id, dump(data)))
        return data

    def remove_device(self, device_id):
        with self.connect(write=True) as db:
            if db.execute('SELECT 1 FROM locks WHERE device_id=?', (device_id,)).fetchone():
                raise Conflict('작업 중이거나 확인 필요한 PC는 해제할 수 없습니다.')
            db.execute('DELETE FROM devices WHERE id=?', (device_id,))

    @staticmethod
    def read_jobs(db, identifiers, summary=False):
        if not identifiers:
            return []
        selected = '(SELECT value FROM json_each(?))'
        args = (dump(identifiers),)
        rows = db.execute('SELECT jobs.*,plans.snapshot FROM jobs JOIN plans ON plans.id=jobs.plan_id '
                          'WHERE jobs.id IN ' + selected, args).fetchall()
        results, events, counts = defaultdict(list), defaultdict(list), defaultdict(Counter)
        if summary:
            for row in db.execute('SELECT job_id,status,COUNT(*) AS total FROM results WHERE job_id IN '
                                  + selected + ' GROUP BY job_id,status', args):
                counts[row['job_id']][row['status']] = row['total']
        else:
            for row in db.execute('SELECT * FROM results WHERE job_id IN ' + selected + ' ORDER BY seat', args):
                results[row['job_id']].append({**dict(row), 'detail': json.loads(row['detail'])})
                counts[row['job_id']][row['status']] += 1
            for row in db.execute('SELECT * FROM events WHERE job_id IN ' + selected + ' ORDER BY id', args):
                events[row['job_id']].append(dict(row))
        jobs = {}
        for row in rows:
            job = {k:row[k] for k in ('id', 'plan_id', 'mode', 'state', 'created')}
            plan = json.loads(row['snapshot'])
            job['plan'] = {'lab_id': plan['lab_id'], 'profile': plan['profile']} if summary else plan
            job['launch'] = launch_info(plan['profile'])
            states = counts[job['id']]
            job['summary'] = {
                'total': sum(states.values()),
                'completed': sum(n for status,n in states.items() if status not in ('queued','running','checking')),
                'real_success': sum(states[s] for s in ('installed','reused','verified_after_review')) if job['mode']=='ssh' else 0,
                'mock_success': sum(states[s] for s in ('mock_installed','mock_reused')) if job['mode']=='mock' else 0,
                'needs_review': states['needs_review']}
            if not summary:
                job.update(results=results[job['id']], events=events[job['id']])
            jobs[job['id']] = job
        return [jobs[identifier] for identifier in identifiers if identifier in jobs]

    def conversations(self, lab_id=None, job_id=None, conversation_id=None, summary=False):
        with self.connect() as db:
            rows = db.execute('''
                SELECT c.*,j.id AS executed_job FROM conversations c
                LEFT JOIN plans p ON p.id=json_extract(c.response,'$.plan_id')
                LEFT JOIN jobs j ON j.plan_id=p.id
                WHERE (? IS NULL OR c.lab_id=?) AND (? IS NULL OR c.id=?)
                  AND (? IS NULL OR json_extract(c.response,'$.job_id')=? OR c.id IN (
                    SELECT plans.conversation_id FROM plans JOIN jobs ON jobs.plan_id=plans.id WHERE jobs.id=?))
                ORDER BY COALESCE(json_extract(c.response,'$.updated_at'),'') DESC,c.rowid DESC
                LIMIT 50
            ''', (lab_id, lab_id, conversation_id, conversation_id, job_id, job_id, job_id)).fetchall()
            records = []
            for row in rows:
                response = {**json.loads(row['response']), 'status': row['state'], 'version': row['version'],
                            'conversation_id': row['id'], 'lab_id': row['lab_id']}
                messages = json.loads(row['messages'])
                # Old saved conversations can still contain a plan that was already executed.
                if row['executed_job']:
                    response.update(status='answer', job_id=row['executed_job'])
                    for key in ('plan', 'plan_id', 'plan_version'):
                        response.pop(key, None)
                if summary:
                    records.append({k: response.get(k) for k in
                        ('conversation_id', 'lab_id', 'status', 'version', 'job_id', 'updated_at')} |
                        {'title': next((m['content'][:120] for m in messages if m['role'] == 'user'), '대화'),
                         'message_count': len(messages)})
                else:
                    records.append({**response, 'messages': messages})
            return records

    def job(self, job_id):
        with self.connect() as db:
            db.execute('BEGIN')
            jobs = self.read_jobs(db, [job_id])
            if not jobs:
                raise LookupError('작업 없음')
            return jobs[0]

    def history(self, summary=False):
        with self.connect() as db:
            db.execute('BEGIN')
            ids = [r[0] for r in db.execute('''
                WITH ranked AS (
                    SELECT jobs.id,jobs.state,jobs.created,
                           ROW_NUMBER() OVER (
                               PARTITION BY json_extract(plans.snapshot,'$.lab_id'),jobs.state
                               ORDER BY jobs.created DESC,jobs.id DESC) AS position
                    FROM jobs JOIN plans ON plans.id=jobs.plan_id
                )
                SELECT id FROM ranked WHERE state!='finished' OR position<=50
                ORDER BY created DESC,id DESC
            ''')]
            return self.read_jobs(db, ids, summary)
