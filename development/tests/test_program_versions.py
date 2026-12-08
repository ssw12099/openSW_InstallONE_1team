"""Offline regression tests for version cards and deployment defaults."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from auth_fixture import login
from installone.settings import Settings
from installone.storage import Store
from installone.web import create_app


class VersionCardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / 'db.sqlite3'
        app = create_app(self.db, Settings(env_path=self.db.parent / '.env'))
        self.client = self.enterContext(TestClient(app, base_url='http://127.0.0.1'))
        login(self.client)
        self.app = app
        self.headers = {'X-InstallONE-Token': self.catalog()['token']}

    def catalog(self):
        response = self.client.get('/api/catalog')
        self.assertEqual(response.status_code, 200)
        return response.json()

    def post(self, path, body, status=200):
        response = self.client.post('/api' + path, json=body, headers=self.headers)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def group(self, identifier):
        return next(g for g in self.catalog()['program_groups'] if g['id'] == identifier)

    def select(self, group_id, profile_id, version, status=200):
        return self.post('/programs/select-version', dict(group_id=group_id, profile_id=profile_id, version=version), status)

    def turn(self, text):
        return self.post('/conversations/turn', dict(text=text, lab_id='demo'))

    def discover(self, name, package_id, versions):
        item = dict(name=name, package_id=package_id, versions=versions)
        with patch.object(self.app.state.service.executor, 'search', return_value=[item]):
            self.post('/programs/search', dict(device_id=self.catalog()['devices'][0]['id'], query=name))
        return lambda version: self.post('/programs', dict(name=name, package_id=package_id, version=version, scope='machine'))

    def test_python_versions_preserved_and_selected_for_new_plan(self):
        original = self.group('python')['active_version']
        for v in ('3.12.10', '3.11.9'):
            self.post('/profile', dict(version=v, scope='machine'))
        group = self.group('python')
        self.assertEqual({p['version'] for p in group['versions']}, {original, '3.12.10', '3.11.9'})
        self.assertEqual(len(self.catalog()['program_groups']), 5)
        self.select('python', 'python-lab', '3.12.10')
        plan = self.turn('1번 PC에 파이썬 설치해 줘')
        self.assertEqual(plan['status'], 'ready')
        self.assertEqual(plan['plan']['profile']['version'], '3.12.10')
        self.assertEqual(Store(self.db, demo=True).catalog()['program_groups'], self.catalog()['program_groups'])

    def test_winget_versions_preserved_and_stale_plan_rejected(self):
        register = self.discover('Git', 'Git.Git', ['2.49.0', '2.48.1'])
        register('2.49.0')
        old = self.turn('1번 PC에 Git 설치해 줘')
        ref = dict(plan_id=old['plan_id'], version=old['plan_version'])
        self.post('/plans/confirm', ref)
        register('2.48.1')
        self.post('/jobs', ref, 409)
        group = self.group('winget:Git.Git')
        self.assertEqual({p['version'] for p in group['versions']}, {'2.56.1', '2.49.0', '2.48.1'})
        self.select(group['id'], 'winget:Git.Git', '2.49.0')
        self.assertEqual(self.turn('1번 PC에 Git 설치')['plan']['profile']['version'], '2.49.0')

    def test_python_cross_package_group_and_scope_metadata(self):
        old = self.turn('1번 PC에 파이썬 설치')
        ref = dict(plan_id=old['plan_id'], version=old['plan_version'])
        self.post('/plans/confirm', ref)
        register = self.discover('Python 3.12', 'Python.Python.3.12', ['3.12.10'])
        register('3.12.10')
        self.assertEqual(len(self.catalog()['program_groups']), 5)
        self.assertEqual(self.group('python')['active_profile_id'], 'winget:Python.Python.3.12')
        self.post('/jobs', ref, 409)
        plan = self.turn('1번 PC에 파이썬 설치')
        self.assertEqual(plan['plan']['profile']['package_id'], 'Python.Python.3.12')
        self.assertEqual(plan['plan']['profile']['engine'], 'winget')
        self.select('python', 'python-lab', '3.14.7')
        self.assertEqual(self.turn('1번 PC에 파이썬 설치')['plan']['profile']['id'], 'python-lab')

    def test_invalid_or_unrelated_version_cannot_be_selected(self):
        before = self.catalog()['program_groups']
        self.select('python', 'python-lab', '9.9.9', 400)
        self.select('python', 'winget:Git.Git', '2.56.1', 400)
        self.assertEqual(before, self.catalog()['program_groups'])

    def test_same_version_scope_change_and_restore(self):
        self.post('/profile', dict(version='3.12.10', scope='remote_user'))
        self.post('/profile', dict(version='3.11.9', scope='machine'))
        self.select('python', 'python-lab', '3.12.10')
        self.assertEqual(self.catalog()['profile']['scope'], 'remote_user')
        self.assertEqual(self.turn('1번 PC에 Python 설치')['plan']['profile']['scope'], 'remote_user')

    def test_registration_same_version_no_extra_card(self):
        self.post('/profile', dict(version='3.12.10', scope='machine'))
        self.post('/profile', dict(version='3.12.10', scope='remote_user'))
        self.assertEqual(len(self.group('python')['versions']), 2)
        self.assertEqual(len(self.catalog()['program_groups']), 5)

    def test_legacy_database_import_retains_records(self):
        with self.app.state.service.store.connect(write=True) as db:
            db.execute('DROP TABLE program_choices')
            db.execute('DROP TABLE program_versions')
        migrated = Store(self.db, demo=True).catalog()
        self.assertEqual(len(migrated['program_groups']), 5)
        self.assertEqual(len(migrated['devices']), 4)
        self.assertEqual(len(next(g for g in migrated['program_groups'] if g['id'] == 'python')['versions']), 1)
        self.post('/profile', dict(version='3.12.10', scope='machine'))
        self.assertEqual(len(self.group('python')['versions']), 2)
