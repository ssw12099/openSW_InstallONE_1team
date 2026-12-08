"""One-time, user-run PC kit. Never changes host SSH services or firewall."""
import base64
from contextlib import contextmanager
import io
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import threading
import zipfile
import uuid
from typing import Literal
from pydantic import Field, field_validator, model_validator
from .models import Device, StrictModel
from .settings import ASSETS


class SetupInput(StrictModel):
    mode: Literal['prepare', 'add_controller', 'rotate_controller', 'revoke_controller'] = 'prepare'
    controller_ip: str

    @field_validator('controller_ip')
    @classmethod
    def address(cls, value):
        return Device.host_value(value)


class KitRequest(SetupInput):
    key_id: str = Field(default='controller_ed25519', pattern=r'^controller_[a-z0-9_]{1,64}$')
    previous_key_id: str | None = Field(default=None, pattern=r'^controller_[a-z0-9_]{1,64}$')


class Enrollment(Device):
    monitor_public_key: str | None = Field(
        default=None,
        pattern=r'^[A-Za-z0-9+/]{43}=$',
    )
    user: str = Field(pattern=r'^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$')
    host_key: str = Field(pattern=r'^ssh-ed25519 [A-Za-z0-9+/]{68}$')
    controller_key: str | None = Field(default=None, pattern=r'^ssh-ed25519 [A-Za-z0-9+/]{68}$')
    revoked_key: str | None = Field(default=None, pattern=r'^ssh-ed25519 [A-Za-z0-9+/]{68}$')
    controller_keys: list[str] | None = Field(default=None, max_length=100)

    @field_validator('host_key')
    @classmethod
    def public_key(cls, value):
        blob = base64.b64decode(value.split()[1], validate=True)
        if blob[:19] != b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' or len(blob) != 51:
            raise ValueError('올바른 장치 공개키가 아닙니다.')
        return value

    @field_validator('controller_keys')
    @classmethod
    def reported_keys(cls, value):
        if value is not None:
            for key in value:
                if not re.fullmatch(r'ssh-ed25519 [A-Za-z0-9+/]{68}', key):
                    raise ValueError('관리 PC 공개키 형식 오류')
                cls.public_key(key)
        return value

    @model_validator(mode='after')
    def access_receipt(self):
        for value in (self.controller_key, self.revoked_key):
            if value is not None:
                self.public_key(value)
        if self.controller_key and self.revoked_key:
            raise ValueError('등록과 회수 결과를 동시에 사용할 수 없습니다.')
        if self.controller_key and self.controller_keys is not None and self.controller_key not in self.controller_keys:
            raise ValueError('등록한 키가 대상 PC의 적용 결과에 없습니다.')
        return self


class EnrollmentInput(StrictModel):
    devices: list[Enrollment] = Field(min_length=1, max_length=200)
    trusted_files: bool


def local_addresses():
    return sorted({i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None) if i[0] == socket.AF_INET and not i[4][0].startswith('127.')})


def key_fingerprint(public):
    if not re.fullmatch(r'ssh-ed25519 [A-Za-z0-9+/]{68}', public):
        raise ValueError('관리 PC 공개키 형식 오류')
    Enrollment.public_key(public)
    return 'SHA256:' + base64.b64encode(hashlib.sha256(base64.b64decode(public.split()[1])).digest()).decode().rstrip('=')


def controller_keys(settings):
    root = settings.env_path.parent / 'runtime/connections'
    if not root.exists():
        return {'keys': [], 'reports': {}, 'revocations': {}, 'assignments': {}}
    with enrollment_lock(root):
        keys = []
        for path in sorted(root.glob('controller_*.pub')):
            identifier = path.stem
            if re.fullmatch(r'controller_[a-z0-9_]{1,64}', identifier) and path.with_suffix('').is_file():
                public = ' '.join(path.read_text(encoding='utf-8').split()[:2])
                keys.append({'id': identifier, 'public_key': public, 'fingerprint': key_fingerprint(public)})
        reports = root / 'access.json'
        requests = root / 'revocations.json'
        return {'keys': keys, 'reports': json.loads(reports.read_text(encoding='utf-8')) if reports.exists() else {},
                'revocations': json.loads(requests.read_text(encoding='utf-8')) if requests.exists() else {},
                'assignments': {alias: Path(value['identity_file']).name for alias, value in settings.managed_credentials().items()}}


def create_controller_key(settings, runner=subprocess.run):
    from .security import private_directory, protect_tree
    root = private_directory(settings.env_path.parent / 'runtime/connections')
    protect_tree(root)
    identifier = 'controller_' + uuid.uuid4().hex
    with enrollment_lock(root):
        runner(['ssh-keygen', '-t', 'ed25519', '-N', '', '-f', str(root / identifier), '-C', 'InstallONE'],
               stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=30,
               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return {'key_id': identifier}


KIT_DATA = '_internal/pc-setup'


def kit(settings, controller_ip, runner=subprocess.run, *, mode='prepare', key_id='controller_ed25519', previous_key_id=None, monitor_host=None):
    request = KitRequest(controller_ip=controller_ip, mode=mode, key_id=key_id, previous_key_id=previous_key_id)
    controller_ip = request.controller_ip
    if controller_ip not in local_addresses():
        raise ValueError('이 관리 PC의 IPv4 주소를 선택하세요. 고정 주소 또는 DHCP 예약이 필요합니다.')
    template = ASSETS / 'pc-setup.zip'
    if not template.exists():
        template = ASSETS / 'runtime/pc-setup.zip'
    if not template.exists():
        raise ValueError('대상 PC 준비 EXE가 없습니다. 개발 PC에서 scripts/build_release.py로 배포본을 먼저 빌드하세요.')
    root = settings.env_path.parent / 'runtime/connections'
    from .security import private_directory, protect_tree
    private_directory(root)
    protect_tree(root)
    key = root / request.key_id
    with enrollment_lock(root):
        if not key.exists():
            if request.key_id != 'controller_ed25519' or mode in ('rotate_controller', 'revoke_controller'):
                raise ValueError('관리 PC 키가 없습니다. 먼저 새 키를 만드세요.')
            runner(['ssh-keygen', '-t', 'ed25519', '-N', '', '-f', str(key), '-C', 'InstallONE'], stdin=subprocess.DEVNULL,
                   capture_output=True, check=True, timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        public = Path(str(key) + '.pub').read_text(encoding='utf-8').strip()
    Enrollment.public_key(' '.join(public.split()[:2]))
    configuration = dict(mode=mode, controller_ip=controller_ip, public_key=' '.join(public.split()[:2]))
    if mode == 'rotate_controller':
        if not request.previous_key_id or request.previous_key_id == request.key_id:
            raise ValueError('교체할 이전 키와 서로 다른 새 키를 선택하세요.')
        previous = root / (request.previous_key_id + '.pub')
        configuration['previous_public_key'] = ' '.join(previous.read_text(encoding='utf-8').split()[:2])
        Enrollment.public_key(configuration['previous_public_key'])
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w', zipfile.ZIP_DEFLATED) as archive:
        with zipfile.ZipFile(template) as executable:
            metadata = json.loads(executable.read('build.json'))
            if metadata['prepare_sha256'] != hashlib.sha256((ASSETS / 'scripts/prepare_pc.ps1').read_bytes()).hexdigest():
                raise ValueError('준비 EXE와 스크립트 버전이 다릅니다. 배포 도구를 다시 빌드하세요.')
            for name in executable.namelist():
                if name.startswith(('/', '\\')) or '..' in name.replace('\\', '/').split('/'):
                    raise ValueError('준비 EXE의 파일 경로가 올바르지 않습니다.')
                if name != 'build.json':
                    archive.writestr(name, executable.read(name))
        if monitor_host is not None:
            if mode != 'prepare':
                raise ValueError(
                    'Monitoring requires PC preparation mode.'
                )

            if monitor_host != controller_ip:
                raise ValueError(
                    'Monitoring and controller addresses must match.'
                )

            from .monitor_bundle import write_monitor_bundle
            write_monitor_bundle(archive, monitor_host, prefix=KIT_DATA + '/')

        archive.writestr(KIT_DATA + '/setup.json', json.dumps(configuration))
        entry = 'InstallONE-PC-Setup.exe'
        archive.writestr('먼저 읽어주세요.txt', f'승인된 대상 PC에서 ZIP 전체를 새 폴더에 풀고 {entry}를 관리자 권한으로 실행하세요.\n관리 PC에서 실행하지 마세요. 좌석 번호 입력 후 연결 설정 변경에 동의해야 진행합니다.\n생성된 pc-번호.json을 USB로 회수한 뒤 InstallONE에서 등록합니다.\n관리 PC 추가 모드는 최초 준비를 실행한 Windows 계정에서 실행하세요. 기존 관리 PC의 키와 허용 주소는 유지합니다.\n실패 시 일부 Windows 설정이 남을 수 있습니다.\n')
    if mode == 'revoke_controller':
        from .storage import now
        with enrollment_lock(root):
            path = root / 'revocations.json'
            requests = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
            requests[key_fingerprint(configuration['public_key'])] = now()
            stage_file(root, json.dumps(requests).encode()).replace(path)
    return data.getvalue()


_enrollment_mutex = threading.Lock()


@contextmanager
def enrollment_lock(root):
    # Different databases may share the same controller connection files.
    with _enrollment_mutex, (root / 'enrollment.lock').open('a+b') as lock:
        if os.fstat(lock.fileno()).st_size == 0:
            lock.write(b'1')
            lock.flush()
        lock.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def stage_file(root, content):
    name = None
    try:
        with tempfile.NamedTemporaryFile(dir=root, suffix='.tmp', delete=False) as stream:
            name = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        return name
    except BaseException:
        if name is not None:
            name.unlink(missing_ok=True)
        raise


def enroll(settings, store, lab, body):
    if not body.trusted_files:
        raise ValueError('직접 준비한 PC에서 회수한 파일인지 확인하세요. 파일의 호스트 키를 신뢰하게 됩니다.')
    root = settings.env_path.parent / 'runtime/connections'
    available = controller_keys(settings)['keys']
    owned = {entry['public_key']: root / entry['id'] for entry in available}
    if not owned:
        raise ValueError('이 관리 PC에서 먼저 준비 도구를 만드세요.')
    with enrollment_lock(root):
        records, credentials, files = [], settings.managed_credentials(), {}
        report_path = root / 'access.json'
        reports = json.loads(report_path.read_text(encoding='utf-8')) if report_path.exists() else {}
        for item in body.devices:
            if not item.approved_test_vm:
                raise ValueError('승인된 테스트 PC의 등록 파일만 사용할 수 있습니다.')
            alias = 'kit_' + item.device_uuid.replace('-', '')
            key = owned.get(item.controller_key) if item.controller_key else root / 'controller_ed25519'
            if item.revoked_key:
                if item.revoked_key not in owned or item.controller_keys is None or item.revoked_key in item.controller_keys:
                    raise ValueError('회수 결과의 키 정보가 올바르지 않습니다.')
            elif not key or not key.is_file():
                raise ValueError('등록 파일의 관리 PC 키가 이 관리 PC에 없습니다. 준비 도구를 만들었던 관리 PC의 연결키를 복원하거나, 현재 키로 대상 PC를 다시 준비한 뒤 새 등록 파일을 가져오세요.')
            known = root / (alias + '.hosts')
            address = f'[{item.host}]:{item.port}' if item.port != 22 else item.host
            line = address + ' ' + item.host_key + '\n'
            if known.exists():
                if known.read_text(encoding='utf-8') != line:
                    raise ValueError('이 장치의 주소/호스트 키가 변경되었습니다. 기존 연결을 관리자가 대조해야 합니다.')
            else:
                files[known] = line.encode()
            if item.revoked_key:
                if not known.exists():
                    raise ValueError('등록된 대상 PC의 회수 결과만 가져올 수 있습니다.')
                existing = credentials.get(alias)
                if existing and Path(existing['identity_file']).resolve() == owned[item.revoked_key].resolve():
                    del credentials[alias]
            else:
                records.append(Device(**{**item.model_dump(exclude={'user', 'host_key', 'controller_key', 'revoked_key', 'controller_keys', 'monitor_public_key'}), 'credential_id': alias}))
                credentials[alias] = dict(user=item.user, identity_file=str(key.resolve()), known_hosts=str(known.resolve()))

                if item.monitor_public_key is not None:
                    import base64

                    public = base64.b64decode(
                        item.monitor_public_key,
                        validate=True,
                    )

                    if (
                        len(public) != 32
                        or base64.b64encode(public).decode('ascii')
                        != item.monitor_public_key
                    ):
                        raise ValueError(
                            'Invalid monitoring public key.'
                        )

                    credentials[alias]['monitor_public_key'] = (
                        item.monitor_public_key
                    )
            if item.controller_keys is not None:
                from .storage import now
                reports[item.device_uuid] = {'fingerprints': [key_fingerprint(public) for public in item.controller_keys], 'reported_at': now(),
                                            'revoked_fingerprint': key_fingerprint(item.revoked_key) if item.revoked_key else None}
        files[root / 'connections.json'] = json.dumps(credentials).encode()
        files[report_path] = json.dumps(reports).encode()
        staged, applied, cleanup = [], [], True
        try:
            with store.connect(write=True) as db:
                for item in body.devices:
                    if item.revoked_key:
                        device = db.execute('SELECT id FROM devices WHERE device_uuid=? AND lab_id=?', (item.device_uuid, lab)).fetchone()
                        if not device:
                            raise ValueError('선택한 실습실에 등록된 PC의 회수 결과만 가져올 수 있습니다.')
                        if db.execute('SELECT 1 FROM locks JOIN devices ON devices.id=locks.device_id WHERE device_uuid=?', (item.device_uuid,)).fetchone():
                            raise ValueError('작업 중이거나 확인 필요한 PC는 접근권한을 변경할 수 없습니다.')
                        alias = 'kit_' + item.device_uuid.replace('-', '')
                        if alias not in credentials:
                            db.execute('UPDATE devices SET readiness=? WHERE device_uuid=?',
                                       (json.dumps({'status': 'configuration_error', 'message': '이 관리 PC의 접근키가 회수되었습니다. 새 키를 등록하세요.'}), item.device_uuid))
                if records:
                    store.register(lab, records, db)
                # Prepare replacements and rollback copies before modifying any existing file.
                for destination, content in files.items():
                    backup = stage_file(root, destination.read_bytes()) if destination.exists() else None
                    staged.append((destination, backup, None))
                    replacement = stage_file(root, content)
                    staged[-1] = (destination, backup, replacement)
                for destination, backup, replacement in staged:
                    replacement.replace(destination)
                    applied.append((destination, backup))
        except BaseException:
            cleanup = False
            for destination, backup in reversed(applied):
                if backup is None:
                    destination.unlink(missing_ok=True)
                else:
                    backup.replace(destination)
            cleanup = True
            raise
        finally:
            # Preserve rollback copies if rollback itself failed.
            if cleanup:
                for _, backup, replacement in staged:
                    if replacement:
                        replacement.unlink(missing_ok=True)
                    if backup:
                        backup.unlink(missing_ok=True)
        return {'status': 'saved', 'count': len(body.devices)}
