"""Local-only API and built React files served by a single FastAPI process."""
from contextlib import asynccontextmanager
import asyncio
import hashlib
import json
from pathlib import Path
from time import monotonic
import secrets
import sqlite3
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field
from .executors import MockExecutor, SSHExecutor
from .models import Device, LabLayout, PackageSearch, PlanRef, ProfileEdit, ProgramInput, ProgramRequest, ProgramVersionChoice, StrictModel, Turn, profile_data, winget_profile
from .service import Service
from .settings import ASSETS, ROOT, Settings
from .storage import Conflict, Store, dump, now, uid
from .onboarding import EnrollmentInput, enroll
from .ai import AIError
from .monitor_api import MonitoringManager, create_monitor_router
from .monitor_runtime import MonitorRuntime
from .security import OperatorAuth, database_lock, operator_path, private_directory, protect_tree


def source_digest():
    manifest = ASSETS / 'build.json'
    if manifest.exists():
        return json.loads(manifest.read_text(encoding='utf-8'))['source_sha256']
    paths = [ASSETS / 'server.py', ASSETS / 'desktop.py', ASSETS / 'pc_setup.py', ASSETS / 'requirements.txt', ASSETS / 'frontend/package-lock.json']
    paths += [ASSETS / 'assets' / name for name in ('installone.ico', 'pc-setup.ico')]
    for folder in ('installone', 'scripts', 'frontend/src'):
        paths.extend(p for p in (ASSETS / folder).rglob('*') if p.is_file() and p.suffix in ('.py', '.ps1', '.jsx', '.css', '.js'))
    content = b''.join(str(p.relative_to(ASSETS)).encode() + p.read_bytes() for p in sorted(paths) if p.exists())
    return hashlib.sha256(content).hexdigest()


class BodyLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['method'] in ('GET', 'HEAD'):
            return await self.app(scope, receive, send)
        body = bytearray()
        try:
            async with asyncio.timeout(15):
                while True:
                    message = await receive()
                    if message['type'] == 'http.disconnect':
                        return
                    chunk = message.get('body', b'')
                    if len(body) + len(chunk) > 100_000:
                        return await JSONResponse({'detail': '요청 크기 제한 초과'}, status_code=413,
                                                  headers={'Connection': 'close'})(scope, receive, send)
                    body.extend(chunk)
                    if not message.get('more_body', False):
                        break
        except TimeoutError:
            return await JSONResponse({'detail': '요청 본문 수신 시간 초과'}, status_code=408,
                                      headers={'Connection': 'close'})(scope, receive, send)
        pending = True
        async def replay():
            nonlocal pending
            if pending:
                pending = False
                return {'type': 'http.request', 'body': bytes(body), 'more_body': False}
            return await receive()
        await self.app(scope, replay, send)


class LabInput(StrictModel):
    name: str = Field(min_length=1, max_length=80)


class DevicesInput(StrictModel):
    devices: list[Device] = Field(min_length=1, max_length=200)


class LoginInput(StrictModel):
    password: str = Field(min_length=1, max_length=128)


class OperatorSetup(StrictModel):
    password: str = Field(min_length=12, max_length=128)
    confirmation: str = Field(min_length=12, max_length=128)


class PasswordChange(OperatorSetup):
    current_password: str = Field(min_length=1, max_length=128)


def create_app(db_path=None, settings=None, executor=None, interpreter=None, *, setup_token=None, monitor_host=None):
    settings = settings or Settings()
    db_path = Path(db_path or ROOT / 'runtime' / f'{settings.executor}.sqlite3')
    token = secrets.token_urlsafe(32)
    auth = OperatorAuth(operator_path(db_path, settings.executor))
    setup_deadline = monotonic() + 20 * 60
    monitor_manager = MonitoringManager(
        operator_validator=auth.authenticated_key,
    )
    monitor_runtime = None
    rate_windows = {}
    discovered = {}
    info = {'started': now(), 'source_sha256': source_digest(), 'ai': settings.ai, 'executor': settings.executor,
            'auth': '관리 담당자 로그인 / localhost 전용'}

    @asynccontextmanager
    async def lifespan(app):
        nonlocal monitor_runtime
        private_directory(db_path.parent)
        if auth.path.exists():
            protect_tree(auth.path)
        with database_lock(db_path):
            store = Store(db_path, demo=settings.executor == 'mock')
            engine = executor or (MockExecutor() if settings.executor == 'mock' else SSHExecutor(settings))
            service = Service(store, settings, engine, interpreter)
            app.state.service = service
            try:
                if monitor_host:
                    if settings.executor != 'ssh':
                        raise ValueError('Monitoring requires SSH mode.')
                    monitor_runtime = MonitorRuntime(
                        monitor_manager,
                        monitoring_device_lookup,
                        monitoring_devices,
                    )
                    await asyncio.to_thread(monitor_runtime.start, monitor_host)
                yield
            finally:
                try:
                    if monitor_runtime:
                        await asyncio.to_thread(monitor_runtime.stop)
                finally:
                    monitor_manager.clear()
                    service.close()

    app = FastAPI(title='InstallONE FR-01', lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.auth = auth
    app.state.monitoring = monitor_manager

    app.add_middleware(BodyLimit)

    @app.middleware('http')
    async def local_only(request: Request, call_next):
        peer = request.client.host if request.client else ''
        if peer not in ('127.0.0.1', '::1', 'testclient') or request.url.hostname not in ('localhost', '127.0.0.1', '[::1]', '::1'):
            return JSONResponse({'detail': 'localhost 개발 모드만 허용합니다.'}, status_code=403)
        if request.url.path.startswith('/api/'):
            initializing = (request.url.path == '/api/auth/setup' and setup_token
                and monotonic() < setup_deadline and not auth.path.exists()
                and secrets.compare_digest(request.headers.get('x-installone-setup', '').encode(), setup_token.encode()))
            if request.url.path not in ('/api/auth/status', '/api/auth/login') and not initializing and not auth.authenticated(request.cookies.get(auth.COOKIE)):
                return JSONResponse({'detail': '담당자 로그인이 필요합니다.'}, status_code=401, headers={'Cache-Control': 'no-store'})
            category = 'login' if request.url.path in ('/api/auth/login', '/api/auth/setup', '/api/auth/password') else 'ai' if request.url.path in ('/api/ai/check', '/api/conversations/turn', '/api/programs/search') else 'read' if request.method in ('GET', 'HEAD') else 'write'
            limit = {'login': 5, 'ai': 30, 'read': 1200, 'write': 240}[category]
            start, count = rate_windows.get(category, (monotonic(), 0))
            current = monotonic()
            if current - start >= 60:
                start, count = current, 0
            if count >= limit:
                return JSONResponse({'detail': '요청이 많습니다. 잠시 뒤 다시 시도해 주세요.'}, status_code=429,
                                    headers={'Retry-After': str(max(1, int(60 - (current - start))))})
            rate_windows[category] = (start, count + 1)
        if request.method not in ('GET', 'HEAD'):
            origin = request.headers.get('origin')
            expected = f'{request.url.scheme}://{request.url.netloc}'
            if origin and origin != expected:
                return JSONResponse({'detail': '요청 토큰/출처 오류. 새로고침하세요.'}, status_code=403)
            if not secrets.compare_digest(request.headers.get('x-installone-token', '').encode(), token.encode()):
                return JSONResponse({'detail': '요청 토큰이 만료되었습니다.', 'code': 'csrf_expired'}, status_code=403)
            if request.headers.get('content-type', '').split(';')[0] != 'application/json':
                return JSONResponse({'detail': 'JSON 요청만 허용합니다.'}, status_code=415)
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return JSONResponse({'detail': '요청의 자료형·필드·값을 확인하세요.'}, status_code=422)

    @app.exception_handler(Conflict)
    async def conflict(request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=409)

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=400)

    @app.exception_handler(LookupError)
    async def missing(request, exc):
        return JSONResponse({'detail': '요청한 항목이 없습니다.'}, status_code=404)

    @app.exception_handler(sqlite3.IntegrityError)
    async def duplicate(request, exc):
        return JSONResponse({'detail': '좌석·UUID·주소가 이미 등록되어 있습니다. 일괄 변경은 적용되지 않았습니다.'}, status_code=409)

    def service():
        return app.state.service

    @app.get('/api/auth/status')
    def auth_status(request: Request):
        return {'configured': auth.path.is_file(), 'authenticated': auth.authenticated(request.cookies.get(auth.COOKIE)), 'token': token, 'mode': settings.executor}

    def session_response(session):
        response = JSONResponse({'authenticated': True})
        response.set_cookie(auth.COOKIE, session, httponly=True, samesite='strict', max_age=auth.LIFETIME, path='/')
        return response

    @app.post('/api/auth/setup')
    def setup_operator(body: OperatorSetup, request: Request):
        with auth.lock:
            if not setup_token or monotonic() >= setup_deadline or not secrets.compare_digest(request.headers.get('x-installone-setup', '').encode(), setup_token.encode()):
                return JSONResponse({'detail': '초기 설정 시간이 만료되었습니다. 서버를 종료한 뒤 다시 시작해 주세요.'}, status_code=403)
            if body.password != body.confirmation:
                raise ValueError('두 비밀번호가 다릅니다. 다시 확인해 주세요.')
            try:
                auth.configure(body.password, initial=True)
            except FileExistsError:
                raise Conflict('이미 비밀번호가 설정되었습니다. 로그인해 주세요.') from None
            session = auth.login(body.password)
            return session_response(session) if session else JSONResponse({'detail': '설정이 변경되었습니다. 다시 로그인해 주세요.'}, status_code=401)

    @app.post('/api/auth/login')
    def login(body: LoginInput):
        session = auth.login(body.password)
        if not session:
            return JSONResponse({'detail': '비밀번호를 확인해 주세요.'}, status_code=401)
        return session_response(session)

    @app.post('/api/auth/password')
    def change_password(body: PasswordChange):
        if body.password != body.confirmation:
            raise ValueError('두 비밀번호가 다릅니다. 다시 확인해 주세요.')
        with auth.lock:
            verified = auth.login(body.current_password)
            if not verified:
                return JSONResponse({'detail': '현재 비밀번호를 확인해 주세요.'}, status_code=400)
            with monitor_manager.lock:
                auth.logout(verified)
                auth.configure(body.password)
                monitor_manager.clear()
        response = JSONResponse({'authenticated': False})
        response.delete_cookie(auth.COOKIE, path='/', httponly=True, samesite='strict')
        return response

    @app.post('/api/auth/logout')
    def logout(request: Request):
        with monitor_manager.lock:
            auth.logout(request.cookies.get(auth.COOKIE))
            monitor_manager.clear()
        response = JSONResponse({'authenticated': False})
        response.delete_cookie(auth.COOKIE, path='/', httponly=True, samesite='strict')
        return response

    @app.get('/api/catalog')
    def catalog():
        return {**service().store.catalog(), 'server': info, 'token': token}

    @app.post('/api/ai/check')
    def check_ai():
        if settings.ai == 'mock':
            return {'status': 'mock', 'message': '개발용 모의 해석입니다. 실제 HaiGPT 연결은 확인하지 않습니다.'}
        try:
            return service().interpreter.check_connection()
        except AIError as exc:
            return {'status': 'ai_error', 'error_code': exc.code, 'http_status': exc.http_status, 'message': str(exc)}

    @app.post('/api/labs')
    def add_lab(body: LabInput):
        name = body.name.strip()
        if not name:
            raise ValueError('실습실 이름을 입력하세요.')
        identifier = uid()
        with service().store.connect(write=True) as db:
            db.execute('INSERT INTO labs VALUES(?,?)', (identifier, name))
        return {'id': identifier, 'name': name}

    @app.post('/api/labs/{lab_id}/rename')
    def rename_lab(lab_id: str, body: LabInput):
        return service().store.rename_lab(lab_id, body.name)

    @app.post('/api/labs/{lab_id}/remove')
    def remove_lab(lab_id: str):
        with monitor_manager.lock:
            service().store.remove_lab(lab_id)
            monitor_manager.reconcile(monitoring_devices())
        return {'status': 'removed'}

    @app.post('/api/labs/{lab_id}/devices')
    def register(lab_id: str, body: DevicesInput):
        with monitor_manager.lock:
            service().store.register(lab_id, body.devices)
            monitor_manager.reconcile(monitoring_devices())
        return {'status': 'saved'}

    @app.post('/api/labs/{lab_id}/layout')
    def save_layout(lab_id: str, body: LabLayout):
        return service().store.save_layout(lab_id, body)

    @app.get('/api/setup')
    def setup_info():
        executable = (ASSETS / 'pc-setup.zip').is_file() or (ASSETS / 'runtime/pc-setup.zip').is_file()
        return {'executable': executable}

    @app.post('/api/labs/{lab_id}/enroll')
    def enroll_pcs(lab_id: str, body: EnrollmentInput):
        if settings.executor != 'ssh':
            raise ValueError('실제 연결 모드에서 PC 파일을 등록하세요.')
        with monitor_manager.lock:
            result = enroll(settings, service().store, lab_id, body)

            revoked_uuids = {
                item.device_uuid
                for item in body.devices
                if item.revoked_key
            }

            devices = monitoring_devices()

            for device in devices:
                if device["device_uuid"] in revoked_uuids:
                    monitor_manager.stop(device["id"])

            monitor_manager.reconcile(devices)

            return result

    @app.post('/api/devices/{device_id}/remove')
    def remove(device_id: str):
        with monitor_manager.lock:
            service().store.remove_device(device_id)
            monitor_manager.stop(device_id)
        return {'status': 'removed'}

    @app.post('/api/profile')
    def edit_profile(body: ProfileEdit):
        with service().store.connect(write=True) as db:
            service().store.register_version(db, profile_data(body))
        return {'status': 'saved'}

    @app.post('/api/programs/search')
    def search_programs(body: PackageSearch):
        with service().store.connect() as db:
            device = next((d for d in service().store.devices(db) if d['id'] == body.device_id), None)
        if not device:
            raise ValueError('검색에 사용할 등록 PC를 선택하세요.')
        query = body.query.strip()
        if body.exact and query not in discovered:
            raise ValueError('검색 결과에서 프로그램을 선택하세요.')
        items = service().executor.search(device, query, exact=body.exact)
        if body.exact and (len(items) != 1 or items[0]['package_id'] != query):
            raise ValueError('선택한 프로그램의 버전을 확인하지 못했습니다. 다시 검색하세요.')
        for item in items:
            discovered[item['package_id']] = item
        return {'items': items, 'mode': settings.executor}

    @app.post('/api/programs')
    def add_program(body: ProgramInput):
        item = discovered.get(body.package_id)
        if not item or body.version not in item['versions'] or body.name != item['name']:
            raise ValueError('검색 결과에서 프로그램과 정확한 버전을 선택하세요. 서버 재시작 후에는 다시 검색하세요.')
        profile = winget_profile(body, settings.executor)
        with service().store.connect(write=True) as db:
            return service().store.register_version(db, profile)

    @app.post('/api/programs/select-version')
    def select_program_version(body: ProgramVersionChoice):
        with service().store.connect(write=True) as db:
            return service().store.select_version(db, body, settings.executor)

    @app.post('/api/program-requests')
    def program_request(body: ProgramRequest):
        if not body.name.strip():
            raise ValueError('프로그램 이름을 입력하세요.')
        with service().store.connect(write=True) as db:
            existing = db.execute("SELECT id FROM program_requests WHERE name=? AND state='pending'", (body.name.strip(),)).fetchone()
            identifier = existing[0] if existing else uid()
            if not existing:
                db.execute('INSERT INTO program_requests VALUES(?,?,?,?,?,NULL)', (identifier, body.name.strip(), body.note, 'pending', now()))
        return {'id': identifier, 'status': 'pending'}

    @app.post('/api/program-requests/{request_id}/resolve')
    def resolve_request(request_id: str, body: ProgramRequest):
        with service().store.connect(write=True) as db:
            row = db.execute('SELECT state,profile_id FROM program_requests WHERE id=?', (request_id,)).fetchone()
            if not row:
                raise LookupError()
            service().store.profile(db, body.name)
            if row['state'] == 'registered' and row['profile_id'] != body.name:
                raise Conflict('이미 다른 프로그램에 연결된 요청입니다. 새로고침하세요.')
            db.execute("UPDATE program_requests SET state='registered',profile_id=? WHERE id=?", (body.name, request_id))
        return {'status': 'registered'}

    @app.post('/api/devices/{device_id}/readiness')
    def readiness(device_id: str):
        with service().store.connect() as db:
            device = next((d for d in service().store.devices(db) if d['id'] == device_id), None)
            if not device:
                raise LookupError()
            profile = service().store.profile(db)
        configuration = settings.fingerprint(device['credential_id'])
        result = {**service().executor.readiness(device, profile), 'checked': now(), 'mode': settings.executor}
        with service().store.connect(write=True) as db:
            # Never attach an old probe to a replaced device or edited profile.
            if service().store.profile(db)['revision'] == profile['revision'] and settings.fingerprint(device['credential_id']) == configuration:
                db.execute('UPDATE devices SET readiness=? WHERE id=? AND revision=?',
                           (dump({**result, 'configuration': configuration}), device_id, device['revision']))
        return result

    @app.post('/api/conversations/turn')
    def turn(body: Turn):
        return service().turn(body)

    @app.get('/api/conversations')
    def conversations(lab_id: str):
        return service().store.conversations(lab_id=lab_id, summary=True)

    @app.get('/api/conversations/{conversation_id}')
    def conversation(conversation_id: str):
        records = service().store.conversations(conversation_id=conversation_id)
        if not records:
            raise LookupError()
        return records[0]

    @app.post('/api/plans/discard')
    def discard_plan(body: PlanRef):
        return service().discard_plan(body)

    @app.post('/api/plans/confirm')
    def confirm(body: PlanRef):
        return service().confirm(body)

    @app.post('/api/jobs')
    def execute(body: PlanRef):
        return service().execute(body)

    @app.get('/api/jobs')
    def jobs(summary: bool = False):
        return service().store.history(summary=summary)

    @app.get('/api/jobs/{job_id}')
    def job(job_id: str):
        result = service().store.job(job_id)
        result['conversations'] = service().store.conversations(job_id=job_id)
        return result

    @app.post('/api/jobs/{job_id}/devices/{device_id}/reconcile')
    def reconcile(job_id: str, device_id: str):
        return service().reconcile(job_id, device_id)

    def monitoring_devices():
        with service().store.connect() as db:
            devices = service().store.devices(db)
            blocked = {row[0] for row in db.execute('SELECT device_uuid FROM monitoring_blocks')}

        credentials = (
            settings.managed_credentials()
            if settings.executor == 'ssh' and monitor_host
            else {}
        )

        return [
            {
                **device,
                'monitor_allowed': device['device_uuid'] not in blocked,
                'monitor_public_key': credentials.get(
                    device.get('credential_id'), {}
                ).get('monitor_public_key'),
                'approved_test_vm': (
                    device.get('approved_test_vm') is True
                    and device['device_uuid'] not in blocked
                    and device.get('credential_id') ==
                        'kit_' + device['device_uuid'].replace('-', '')
                    and device.get('credential_id') in credentials
                ),
            }
            for device in devices
        ]

    class MonitorPermission(StrictModel):
        device_uuid: str
        allowed: bool = Field(strict=True)

    @app.post('/api/monitoring/permission/{device_id}')
    def set_monitor_permission(device_id: str, body: MonitorPermission):
        with monitor_manager.lock:
            with service().store.connect(write=True) as db:
                device = next((d for d in service().store.devices(db) if d['id'] == device_id), None)
                if device is None or device['device_uuid'] != body.device_uuid:
                    raise Conflict('PC 등록 정보가 변경되었습니다. 목록을 새로고침하세요.')
                if body.allowed:
                    db.execute('DELETE FROM monitoring_blocks WHERE device_uuid=?', (body.device_uuid,))
                else:
                    db.execute('INSERT OR IGNORE INTO monitoring_blocks VALUES(?)', (body.device_uuid,))
            if not body.allowed:
                monitor_manager.stop(device_id)
        return {'allowed': body.allowed}

    def monitoring_device_lookup(device_id):
        return next((d for d in monitoring_devices()
                     if d['id'] == device_id), None)

    app.include_router(create_monitor_router(
        monitor_manager,
        monitoring_devices,
        enabled=bool(monitor_host) and settings.executor == 'ssh',
        authorize=lambda request: auth.authenticated(
            request.cookies.get(auth.COOKIE)
        ),
        allow_manual=False,
        operator_key_for=lambda request: auth.session_key(
            request.cookies.get(auth.COOKIE, '')
        ),
    ))

    dist = ASSETS / 'frontend/dist'
    if (dist / 'assets').exists():
        app.mount('/assets', StaticFiles(directory=dist / 'assets'), name='assets')

    @app.get('/')
    def index():
        if not (dist / 'index.html').exists():
            return JSONResponse({'detail': 'frontend에서 npm run build를 실행하세요.'}, status_code=503)
        return FileResponse(dist / 'index.html')

    return app
