"""One-time, user-run PC kit. Never changes host SSH services or firewall."""
import base64
from contextlib import contextmanager
import io
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import threading
import zipfile
from pydantic import Field, field_validator
from .models import Device, StrictModel
from .settings import ROOT


class SetupInput(StrictModel):
    controller_ip: str

    @field_validator('controller_ip')
    @classmethod
    def address(cls, value):
        return Device.host_value(value)


class Enrollment(Device):
    user: str = Field(pattern=r'^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$')
    host_key: str = Field(pattern=r'^ssh-ed25519 [A-Za-z0-9+/]{68}$')

    @field_validator('host_key')
    @classmethod
    def public_key(cls, value):
        blob = base64.b64decode(value.split()[1], validate=True)
        if blob[:19] != b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' or len(blob) != 51:
            raise ValueError('올바른 장치 공개키가 아닙니다.')
        return value


class EnrollmentInput(StrictModel):
    devices: list[Enrollment] = Field(min_length=1, max_length=200)
    trusted_files: bool


def local_addresses():
    return sorted({i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None) if i[0] == socket.AF_INET and not i[4][0].startswith('127.')})


def kit(settings, controller_ip, runner=subprocess.run):
    if controller_ip not in local_addresses():
        raise ValueError('이 관리 PC의 IPv4 주소를 선택하세요. 고정 주소 또는 DHCP 예약이 필요합니다.')
    root = settings.env_path.parent / 'runtime/connections'
    root.mkdir(parents=True, exist_ok=True)
    if os.name == 'nt':
        owner = runner(['whoami', '/user', '/fo', 'csv', '/nh'], capture_output=True, text=True, check=True,
                               creationflags=subprocess.CREATE_NO_WINDOW)
        sid = re.search(r'S-1-5-(?:\d+-)*\d+', owner.stdout)
        if not sid:
            raise ValueError('로컬 키 폴더 권한을 확인할 수 없습니다.')
        runner(['icacls', str(root), '/inheritance:r', '/grant:r', '*' + sid[0] + ':(OI)(CI)F', '*S-1-5-18:(OI)(CI)F'],
               capture_output=True, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        root.chmod(0o700)
    key = root / 'controller_ed25519'
    if not key.exists():
        runner(['ssh-keygen', '-t', 'ed25519', '-N', '', '-f', str(key), '-C', 'InstallONE'], stdin=subprocess.DEVNULL,
               capture_output=True, check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    public = Path(str(key) + '.pub').read_text(encoding='utf-8').strip()
    Enrollment.public_key(' '.join(public.split()[:2]))
    config = base64.b64encode(json.dumps(dict(controller_ip=controller_ip, public_key=' '.join(public.split()[:2]))).encode()).decode()
    script = "$setup = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + config + "')) | ConvertFrom-Json\n"
    script += (ROOT / 'scripts/prepare_pc.ps1').read_text(encoding='utf-8')
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('Prepare-PC.ps1', b'\xef\xbb\xbf' + script.encode())
        archive.writestr('Start.cmd', '@echo off\r\ncd /d "%~dp0"\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Prepare-PC.ps1"\r\npause\r\n')
        archive.writestr('먼저 읽어주세요.txt', '승인된 테스트 PC에서 압축을 풀고 Start.cmd를 관리자 권한으로 실행하세요.\n관리 PC에서 실행하지 마세요. 좌석 번호 입력 후 연결 설정 변경에 동의해야 진행합니다.\nPC 옆에 생성된 pc-번호.json을 USB로 회수한 뒤 InstallONE에서 일괄 등록합니다.\n기존 SSH 설정이 있는 PC는 변경하지 않고 중단합니다. VM_TEST.md의 수동 연결을 사용하세요.\n')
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
    key = root / 'controller_ed25519'
    if not key.is_file():
        raise ValueError('이 관리 PC에서 먼저 준비 도구를 만드세요.')
    with enrollment_lock(root):
        records, credentials, files = [], settings.managed_credentials(), {}
        for item in body.devices:
            if not item.approved_test_vm:
                raise ValueError('승인된 테스트 PC의 등록 파일만 사용할 수 있습니다.')
            alias = 'kit_' + item.device_uuid.replace('-', '')
            known = root / (alias + '.hosts')
            address = f'[{item.host}]:{item.port}' if item.port != 22 else item.host
            line = address + ' ' + item.host_key + '\n'
            if known.exists():
                if known.read_text(encoding='utf-8') != line:
                    raise ValueError('이 장치의 주소/호스트 키가 변경되었습니다. 기존 연결을 관리자가 대조해야 합니다.')
            else:
                files[known] = line.encode()
            records.append(Device(**{**item.model_dump(exclude={'user', 'host_key'}), 'credential_id': alias}))
            credentials[alias] = dict(user=item.user, identity_file=str(key.resolve()), known_hosts=str(known.resolve()))
        files[root / 'connections.json'] = json.dumps(credentials).encode()
        staged, applied, cleanup = [], [], True
        try:
            with store.connect(write=True) as db:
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
        return {'status': 'saved', 'count': len(records)}
