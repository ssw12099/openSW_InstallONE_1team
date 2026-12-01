"""Secrets are read only from the ignored local .env; never returned to the UI."""
import hashlib
import json
import os
from pathlib import Path
import sys
from dotenv import dotenv_values
from .models import WINGET_MSI_RELEASES

ASSETS = Path(__file__).resolve().parents[1]
ROOT = (Path(os.environ['LOCALAPPDATA']) / 'InstallONE').resolve() if getattr(sys, 'frozen', False) else ASSETS
GATEWAY = 'https://factchat-cloud.mindlogic.ai/v1/gateway'


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class Settings:
    def __init__(self, ai='mock', executor='mock', env_path=None):
        if ai not in ('mock', 'haigpt') or executor not in ('mock', 'ssh'):
            raise ValueError('지원하지 않는 실행 모드')
        self.ai, self.executor = ai, executor
        self.env_path = Path(env_path) if env_path else ROOT / '.env'

    def secrets(self):
        return dotenv_values(self.env_path, interpolate=False) if self.env_path.exists() else {}

    def managed_credentials(self):
        try:
            path = self.env_path.parent / 'runtime/connections/connections.json'
            value = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
            if not isinstance(value, dict):
                raise ValueError()
            return value
        except (ValueError, TypeError, OSError):
            raise ValueError('관리자 로컬 SSH 자격 증명 설정 오류') from None

    def credentials(self):
        try:
            value = json.loads(self.secrets().get('SSH_CREDENTIALS_JSON') or '{}')
            if not isinstance(value, dict):
                raise ValueError()
            return {**self.managed_credentials(), **value}
        except (ValueError, TypeError, OSError):
            raise ValueError('관리자 로컬 SSH 자격 증명 설정 오류') from None

    def fingerprint(self, credential_id=None):
        scripts = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (ASSETS / 'scripts').glob('*.ps1')}
        credentials = self.credentials() if self.executor == 'ssh' else {}
        if credential_id is not None and self.executor == 'ssh':
            credentials = {credential_id: credentials.get(credential_id)}
        files = {}
        for entry in credentials.values():
            if not isinstance(entry, dict):
                continue
            for name in ('identity_file', 'known_hosts'):
                path = entry.get(name)
                if isinstance(path, str):
                    try:
                        stat = Path(path).stat()
                        files[path] = [stat.st_size, stat.st_mtime_ns]
                    except OSError:
                        files[path] = None
        return digest([self.ai, self.executor, credentials, files, scripts, WINGET_MSI_RELEASES])
