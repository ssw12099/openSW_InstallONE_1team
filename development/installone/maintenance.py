"""Offline record backups. Credentials and session cookies are never exported."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
import secrets
import shutil
import sqlite3

from .security import database_lock, private_directory, protect


class RecoveryRequired(ValueError):
    """The current records cannot establish whether remote work is still running."""


def validate_records(path):
    path = Path(path)
    if not path.is_file():
        raise ValueError('기록 파일이 없습니다. 서버를 한 번 시작한 뒤 다시 시도하세요.')
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
            required = {'labs', 'devices', 'profiles', 'conversations', 'plans', 'jobs', 'results', 'events', 'locks'}
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not required <= tables:
                raise ValueError('InstallONE 작업 기록 파일이 아닙니다.')
            if db.execute("SELECT 1 FROM jobs WHERE state IN ('running','needs_review') LIMIT 1").fetchone() or db.execute('SELECT 1 FROM locks LIMIT 1').fetchone():
                raise ValueError('진행 중이거나 확인 필요한 작업이 있습니다. 작업 내역에서 상태를 정리한 뒤 백업·복원해 주세요.')
            if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise RecoveryRequired('기록 파일의 무결성 검사에 실패했습니다.')
    except sqlite3.DatabaseError as exc:
        code = getattr(exc, 'sqlite_errorcode', 0)
        if (code & 0xff) in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB) or code == sqlite3.SQLITE_READONLY_ROLLBACK:
            raise RecoveryRequired('기록 파일이 손상되어 작업 상태를 확인할 수 없습니다.') from exc
        raise


def copy_database(source, destination):
    with closing(sqlite3.connect(Path(source).as_uri() + '?mode=ro', uri=True)) as src:
        with closing(sqlite3.connect(destination)) as dst:
            src.backup(dst)


def _backup(path):
    folder = private_directory(path.parent / 'backups')
    destination = folder / f'{path.stem}-{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(4)}.sqlite3'
    try:
        copy_database(path, destination)
        protect(destination)
        with closing(sqlite3.connect(destination)) as db:
            db.execute('PRAGMA journal_mode=DELETE')
        validate_records(destination)
        return destination
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def backup_records(path):
    path = Path(path).absolute()
    with database_lock(path):
        protect(path)
        validate_records(path)
        return _backup(path)


def restore_records(path, backup, *, recovery_confirmed=False):
    path, backup = Path(path).absolute(), Path(backup).absolute()
    if path == backup or backup.parent != path.parent / 'backups':
        raise ValueError('이 기록 폴더의 backups에서 만든 백업을 선택하세요.')
    with database_lock(path):
        protect(backup)
        try:
            validate_records(backup)
        except RecoveryRequired as exc:
            raise ValueError('선택한 백업이 손상되었습니다. 다른 정상 백업을 선택하세요.') from exc
        damaged = not path.exists() and not path.is_symlink()
        if not damaged:
            protect(path)
            try:
                validate_records(path)
            except RecoveryRequired:
                damaged = True
        if damaged and not recovery_confirmed:
            raise RecoveryRequired('현재 기록이 없거나 손상되어 진행 중인 설치가 있는지 확인할 수 없습니다.')
        previous = None if damaged else _backup(path)
        staged = path.with_name('restore-' + secrets.token_hex(8) + '.sqlite3')
        try:
            copy_database(backup, staged)
            protect(staged)
            with closing(sqlite3.connect(staged)) as db:
                db.execute('PRAGMA journal_mode=DELETE')
                message = '기록을 복원하여 이전 설치 계획을 폐기했습니다. 설치하려면 새 요청을 입력해 주세요.'
                db.execute('''UPDATE conversations SET version=version+1,state='answer',
                    messages=json_insert(messages,'$[#]',json_object('role','assistant','content',?)),
                    response=json_set(json_remove(response,'$.plan','$.plan_id','$.plan_version','$.messages'),
                                      '$.status','answer','$.question',?)
                    WHERE json_extract(response,'$.plan_id') IN
                        (SELECT id FROM plans WHERE state IN ('ready','confirmed'))''', (message, message))
                db.execute("UPDATE plans SET state='superseded' WHERE state IN ('ready','confirmed')")
                db.commit()
            if damaged:
                # Preserve the raw database and journals before replacing an unreadable database.
                parts = [Path(str(path) + suffix) for suffix in ('', '-wal', '-shm', '-journal')]
                parts = [part for part in parts if part.exists() or part.is_symlink()]
                if parts:
                    previous = private_directory(path.parent / 'backups' / f'{path.stem}-recovery-{secrets.token_hex(8)}')
                    for part in parts:
                        protect(part)
                        shutil.copyfile(part, previous / part.name)
                        protect(previous / part.name)
                moved = []
                try:
                    for part in parts:
                        part.replace(previous / part.name)
                        moved.append(part)
                    staged.replace(path)
                except Exception:
                    for part in reversed(moved):
                        (previous / part.name).replace(part)
                    raise
            else:
                # SQLite backup atomically replaces records, including committed WAL data.
                copy_database(staged, path)
        finally:
            staged.unlink(missing_ok=True)
        return previous
