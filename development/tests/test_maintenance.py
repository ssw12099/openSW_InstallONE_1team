from contextlib import closing
from pathlib import Path
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from installone.maintenance import RecoveryRequired, backup_records, restore_records
from installone.security import database_lock, private_directory
from installone.storage import Store
from scripts.build_release import build_release


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = private_directory(Path(self.tmp.name))
        self.path = self.root / 'test.sqlite3'
        self.store = Store(self.path, demo=True)

    def test_backup_restores_committed_wal_records_without_credentials_or_live_plans(self):
        (self.root / '.env').write_text('PRIVATE-TEST-SECRET')
        (self.root / 'operator.json').write_text('PASSWORD-HASH-FIXTURE')
        # Keep WAL open: copying just the main SQLite file would lose these records.
        with closing(sqlite3.connect(self.path)) as writer:
            writer.execute("INSERT INTO plans VALUES('plan','conversation',1,'{}','ready','2026-11-30')")
            writer.execute("UPDATE labs SET name='before' WHERE id='demo'")
            writer.commit()
            backup = backup_records(self.path)
            writer.execute("UPDATE labs SET name='after' WHERE id='demo'")
            writer.commit()
        previous = restore_records(self.path, backup)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT name FROM labs WHERE id='demo'").fetchone()[0], 'before')
            self.assertEqual(db.execute("SELECT state FROM plans WHERE id='plan'").fetchone()[0], 'superseded')
        with closing(sqlite3.connect(previous)) as db:
            self.assertEqual(db.execute("SELECT name FROM labs WHERE id='demo'").fetchone()[0], 'after')
        self.assertEqual({p.suffix for p in backup.parent.iterdir()}, {'.sqlite3'})
        self.assertNotIn(b'PRIVATE-TEST-SECRET', backup.read_bytes())
        self.assertEqual((self.root / 'operator.json').read_text(), 'PASSWORD-HASH-FIXTURE')

    def test_live_server_and_uncertain_job_prevent_maintenance(self):
        backup = backup_records(self.path)
        with database_lock(self.path):
            with self.assertRaises(RuntimeError):
                backup_records(self.path)
            with self.assertRaises(RuntimeError):
                restore_records(self.path, backup)
        with self.store.connect(write=True) as db:
            db.execute("INSERT INTO locks VALUES('pc','job')")
        with self.assertRaises(ValueError):
            backup_records(self.path)
        with self.assertRaises(ValueError):
            restore_records(self.path, backup)
        with self.assertRaises(ValueError):
            restore_records(self.path, backup, recovery_confirmed=True)

    def test_missing_or_corrupt_records_recover_only_after_remote_work_confirmation(self):
        backup = backup_records(self.path)
        for corrupt in (False, True):
            with self.subTest(corrupt=corrupt):
                self.path.unlink(missing_ok=True)
                raw = b'corrupted-records-preserve-verbatim'
                journals = {Path(str(self.path) + suffix): suffix.encode() for suffix in ('-wal', '-shm', '-journal')}
                if corrupt:
                    self.path.write_bytes(raw)
                    for path, data in journals.items():
                        path.write_bytes(data)
                original = {part.name: part.read_bytes() for part in (self.path, *journals) if part.exists()}
                with self.assertRaises(RecoveryRequired):
                    restore_records(self.path, backup)
                if corrupt:
                    self.assertEqual(self.path.read_bytes(), raw)
                else:
                    self.assertFalse(self.path.exists())
                previous = restore_records(self.path, backup, recovery_confirmed=True)
                if original:
                    self.assertEqual({part.name: part.read_bytes() for part in previous.iterdir()}, original)
                else:
                    self.assertIsNone(previous)
                for path in journals:
                    self.assertFalse(path.exists())
                self.assertEqual(Store(self.path).catalog()['labs'][0]['id'], 'demo')
                with self.store.connect() as db:
                    self.assertEqual(db.execute('SELECT count(*) FROM devices').fetchone()[0], 4)

    def test_failed_recovery_puts_raw_files_back(self):
        backup = backup_records(self.path)
        self.path.write_bytes(b'broken original')
        journal = Path(str(self.path) + '-journal')
        journal.write_bytes(b'preserve journal')
        replace = Path.replace
        def fail_staged_replace(path, target):
            if path.name.startswith('restore-'):
                raise OSError('fixture replacement denied')
            return replace(path, target)
        with patch.object(Path, 'replace', fail_staged_replace), self.assertRaises(OSError):
            restore_records(self.path, backup, recovery_confirmed=True)
        self.assertEqual(self.path.read_bytes(), b'broken original')
        self.assertEqual(journal.read_bytes(), b'preserve journal')
        self.assertFalse(list(self.root.glob('restore-*')))

    def test_recovery_does_not_bypass_known_running_jobs(self):
        backup = backup_records(self.path)
        with self.store.connect(write=True) as db:
            db.execute("INSERT INTO plans VALUES('plan','chat',1,'{}','executed','2026-11-30')")
            db.execute("INSERT INTO jobs VALUES('job','plan','mock','running','2026-11-30')")
        with self.assertRaises(ValueError):
            restore_records(self.path, backup, recovery_confirmed=True)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT state FROM jobs WHERE id='job'").fetchone()[0], 'running')

    def test_invalid_backup_leaves_existing_records_untouched(self):
        folder = private_directory(self.root / 'backups')
        invalid = folder / 'invalid.sqlite3'
        invalid.write_bytes(b'not a database')
        with self.assertRaises(ValueError):
            restore_records(self.path, invalid)
        with self.assertRaises(ValueError):
            restore_records(self.path, invalid, recovery_confirmed=True)
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM devices').fetchone()[0], 4)

    def test_release_allowlist_excludes_runtime_env_dependencies_and_untracked_files(self):
        for name in ('server.py', 'desktop.py', 'pc_setup.py', 'requirements.txt',
                     'requirements.lock.txt', '.env.example', 'README.md', 'OPERATIONS.md', 'VM_TEST.md', 'MONITORING.md',
                     'installone/__init__.py', 'scripts/prepare_pc.ps1', 'scripts/python_task.ps1',
                     'assets/installone.ico', 'assets/pc-setup.ico',
                     'scripts/winget_task.ps1', 'scripts/launch_tools.ps1', 'scripts/monitor_agent.py', 'scripts/monitor_capture.py', 'scripts/monitor_agent_gui.py', 'scripts/build_monitor_agent.py', 'frontend/package-lock.json', 'frontend/dist/index.html'):
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text('fixture')
        for name in ('.env', 'runtime/operator.json', 'runtime/keys/private.key', 'runtime/monitoring/tls/monitor-key.pem', 'runtime/monitoring/tls/monitor-cert.pem', '.venv/secret', 'other-secret.txt'):
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text('NEVER-IN-RELEASE')
        release = build_release(self.root)
        with zipfile.ZipFile(release) as archive:
            names = archive.namelist()
            self.assertFalse(any('/runtime/' in name or name.endswith('/.env') or '/.venv/' in name for name in names))
            self.assertFalse(any(b'NEVER-IN-RELEASE' in archive.read(name) for name in names))
            self.assertTrue(json.loads(archive.read('InstallONE/manifest.json')))
            self.assertIn('InstallONE/assets/installone.ico', names)
            self.assertIn('InstallONE/assets/pc-setup.ico', names)
            self.assertIn('InstallONE/MONITORING.md', names)
            self.assertIn('InstallONE/scripts/monitor_agent.py', names)
            self.assertIn('InstallONE/scripts/monitor_capture.py', names)
            self.assertIn('InstallONE/scripts/monitor_agent_gui.py', names)
            self.assertIn('InstallONE/scripts/build_monitor_agent.py', names)
            self.assertFalse(any(name.endswith('/monitor-key.pem') for name in names))
            self.assertFalse(any(name.endswith('/monitor-cert.pem') for name in names))
