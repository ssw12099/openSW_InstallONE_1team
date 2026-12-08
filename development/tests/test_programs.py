from auth_fixture import login
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import threading
import time
"""Multiple program catalog and onboarding tests; no target commands or live HTTP."""
import base64
import gzip
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid
import zipfile
from fastapi.testclient import TestClient
from installone.models import Device, ProgramInput, winget_profile, default_programs
from installone.onboarding import Enrollment, EnrollmentInput, enroll, kit
from installone.executors import SSHExecutor
from installone.settings import Settings
from installone.storage import Store, dump
from installone.web import create_app


def public_key():
    return 'ssh-ed25519 ' + base64.b64encode(b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + b'k' * 32).decode()


class ProgramTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.settings = Settings(env_path=self.root / '.env')
        self.app = create_app(self.root / 'db', self.settings)
        self.client = TestClient(self.app, base_url='http://127.0.0.1')
        self.client.__enter__()
        login(self.client)
        self.addCleanup(self.client.__exit__, None, None, None)
        self.catalog = self.client.get('/api/catalog').json()
        self.headers = {'X-InstallONE-Token': self.catalog['token']}
        self.guard = patch('subprocess.Popen', side_effect=AssertionError('No processes in offline tests'))
        self.guard.start(); self.addCleanup(self.guard.stop)

    def post(self, path, data, status=200):
        result = self.client.post('/api' + path, json=data, headers=self.headers)
        self.assertEqual(result.status_code, status, result.text)
        return result.json()

    def register(self, query='Git'):
        item = self.post('/programs/search', {'device_id':self.catalog['devices'][0]['id'], 'query':query})['items'][0]
        body = dict(name=item['name'], package_id=item['package_id'], version=item['versions'][0], scope='machine', aliases=['깃'] if query == 'Git' else [])
        return self.post('/programs', body), body

    def test_selected_program_versions_require_discovery_and_exact_identity(self):
        device_id = self.catalog['devices'][0]['id']
        self.post('/programs/search', dict(device_id=device_id, query='VideoLAN.VLC', exact=True), 400)
        found = self.post('/programs/search', dict(device_id=device_id, query='VLC'))['items'][0]
        selected = self.post('/programs/search', dict(device_id=device_id, query=found['package_id'], exact=True))['items']
        self.assertEqual(selected, [found])
        profile = self.post('/programs', dict(name=found['name'], package_id=found['package_id'], version=found['versions'][0], scope='machine'))
        self.assertEqual(profile['package_id'], 'VideoLAN.VLC')
        with patch.object(self.app.state.service.executor, 'search', return_value=[dict(found, package_id='Other.App')]):
            self.post('/programs/search', dict(device_id=device_id, query=found['package_id'], exact=True), 400)

    def test_defaults_are_available_without_search_or_registration(self):
        self.assertEqual(len(self.catalog['profiles']), 5)
        for name, identifier in [('깃', 'Git.Git'), ('VS Code', 'Microsoft.VisualStudioCode'),
                                  ('이클립스', 'EclipseFoundation.Eclipse.Java'), ('아두이노', 'ArduinoSA.IDE.stable')]:
            with self.subTest(name=name):
                response = self.post('/conversations/turn', {'text':f'1번 PC에 {name} 설치해줘', 'lab_id':'demo'})
                self.assertEqual(response['status'], 'ready')
                self.assertEqual(response['plan']['profile']['package_id'], identifier)
        eclipse = next(p for p in self.catalog['profiles'] if p.get('package_id') == 'EclipseFoundation.Eclipse.Java')
        self.assertEqual(eclipse['dependencies'][0]['package_id'], 'EclipseAdoptium.Temurin.21.JDK')
        self.assertTrue(eclipse['dependencies'][0]['version'].startswith('21.'))

    def test_default_migration_preserves_existing_settings_and_is_idempotent(self):
        path = self.root/'existing.sqlite3'
        store = Store(path)
        with store.connect(write=True) as db:
            custom = winget_profile(ProgramInput(name='수업용 Git', package_id='Git.Git', version='2.55.0', scope='remote_user'), 'ssh')
            db.execute('UPDATE profiles SET data=?, revision=7 WHERE id=?', (dump(custom), custom['id']))
            db.execute("DELETE FROM profiles WHERE id='winget:ArduinoSA.IDE.stable'")
            before = db.execute("SELECT data,revision FROM profiles WHERE id='python-lab'").fetchone()
            python_before = tuple(before)
        catalog = Store(path).catalog()
        self.assertEqual(len(catalog['profiles']), 5)
        self.assertEqual(next(p for p in catalog['profiles'] if p['id'] == custom['id']), {**custom, 'revision':7})
        self.assertEqual(Store(path).catalog(), catalog)
        with store.connect() as db:
            self.assertEqual(tuple(db.execute("SELECT data,revision FROM profiles WHERE id='python-lab'").fetchone()), python_before)
        self.assertTrue(all(p.get('catalog_mode') == 'mock' for p in Store(self.root/'db').catalog()['profiles'] if p.get('engine') == 'winget'))

    def test_dynamic_program_plan_and_registry_revision(self):
        profile, body = self.register()
        plan = self.post('/conversations/turn', {'text':'1~4번 깃 설치', 'lab_id':'demo'})
        self.assertEqual(plan['plan']['profile']['package_id'], 'Git.Git')
        self.assertEqual(plan['plan']['profile']['engine'], 'winget')
        ref = dict(plan_id=plan['plan_id'], version=plan['plan_version'])
        self.post('/plans/confirm', ref)
        self.post('/programs', {**body, 'scope':'remote_user'})
        self.post('/jobs', ref, 409)

    def test_multi_program_and_unknown_not_silently_python(self):
        self.register()
        for text in ('1번 Python Git 설치', '1번 Python Firefox 설치'):
            self.assertEqual(self.post('/conversations/turn', {'text':text,'lab_id':'demo'})['status'], 'unsupported')
        first = self.post('/conversations/turn', {'text':'1번 Python 설치','lab_id':'demo'})
        other = self.post('/conversations/turn', {'text':'Firefox 설치해줘','lab_id':'demo','conversation_id':first['conversation_id'],'version':first['version']})
        self.assertNotEqual(other['status'], 'ready')

    def test_search_registration_must_match_server_result(self):
        body = dict(name='Unknown', package_id='Fake.App', version='1.0', scope='machine')
        self.post('/programs', body, 400)
        profile, body = self.register()
        self.post('/programs', {**body,'version':'99.999'},400)
        self.post('/programs', {**body,'command':'whoami'},422)
        self.post('/programs', {**body,'package_id':"Git.Git';whoami"},422)
        self.post('/programs', {**body,'version':'latest'},422)
        self.post('/programs/search', {'device_id':'missing','query':'Git'},400)

    def test_requests_persist_deduplicate_and_resolve(self):
        first = self.post('/program-requests', {'name':'학교 전용 프로그램', 'note':'공식 배포 파일 필요'})
        self.assertEqual(first['id'], self.post('/program-requests', {'name':'학교 전용 프로그램'})['id'])
        profile, _ = self.register()
        self.post('/program-requests/' + first['id'] + '/resolve', {'name':profile['id']})
        saved = Store(self.root/'db').catalog()['program_requests']
        self.assertEqual(len(saved),1)
        self.assertEqual(saved[0]['state'],'registered')

    def test_resolve_missing_request_and_duplicate_completion(self):
        self.post('/program-requests/missing/resolve', {'name':'python-lab'}, 404)
        request = self.post('/program-requests', {'name':'audit app'})['id']
        for _ in range(2):
            self.assertEqual(self.post('/program-requests/'+request+'/resolve', {'name':'python-lab'})['status'], 'registered')
        other = next(p['id'] for p in self.catalog['profiles'] if p['id'] != 'python-lab')
        self.post('/program-requests/'+request+'/resolve', {'name':other}, 409)
        saved = next(r for r in self.app.state.service.store.catalog()['program_requests'] if r['id']==request)
        self.assertEqual(saved['profile_id'], 'python-lab')

    def test_mock_program_never_runs_on_real_executor(self):
        self.register()
        plan = self.post('/conversations/turn', {'text':'전체 PC에 Git 설치','lab_id':'demo'})
        self.app.state.service.settings.executor = 'ssh'
        # Build a current real-mode snapshot to isolate the mock catalog safeguard.
        ref = dict(plan_id=plan['plan_id'], version=plan['plan_version'])
        with self.app.state.service.store.connect(write=True) as db:
            snapshot = self.app.state.service.snapshot(db, 'demo', [1,2,3,4], 'winget:Git.Git')
            db.execute('UPDATE plans SET snapshot=? WHERE id=?', (json.dumps(snapshot),plan['plan_id']))
        self.post('/plans/confirm', ref)
        self.post('/jobs', ref,409)

    def test_mock_onboarding_cannot_create_keys(self):
        self.post('/setup/kit', {'controller_ip':'192.168.50.2'},404)
        self.assertFalse((self.root/'runtime/connections').exists())


class OnboardingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.settings = Settings(env_path=self.root/'.env')
        self.store = Store(self.root/'db', demo=True)
        self.folder = self.root/'runtime/connections'; self.folder.mkdir(parents=True)
        (self.folder/'controller_ed25519').write_text('test-private-do-not-export')
        (self.folder/'controller_ed25519.pub').write_text(public_key() + ' comment')
        from kit_fixture import template
        template(self.root)
        assets = patch('installone.onboarding.ASSETS', self.root)
        assets.start()
        self.addCleanup(assets.stop)

    def record(self, **changes):
        return Enrollment(seat=8, device_uuid=str(uuid.uuid4()), host='192.168.50.18', approved_test_vm=True,
                          user='labadmin', host_key=public_key(), **changes)

    def test_kit_contains_public_key_only_and_blocks_wrong_controller(self):
        runner = Mock(return_value=subprocess.CompletedProcess([],0,'"a","S-1-5-21-123-456-1001"',''))
        with patch('installone.onboarding.local_addresses', return_value=['192.168.50.2']):
            content = kit(self.settings, '192.168.50.2', runner)
            with zipfile.ZipFile(io.BytesIO(content)) as z:
                config = json.loads(z.read('_internal/pc-setup/setup.json'))
                self.assertEqual(config['public_key'], public_key())
                self.assertEqual(config['controller_ip'], '192.168.50.2')
                self.assertIn('InstallONE-PC-Setup.exe', z.namelist())
                self.assertFalse(any(n.lower().endswith(('.cmd', '.bat')) for n in z.namelist()))
                self.assertFalse(any(b'test-private' in z.read(n) for n in z.namelist()))
            with self.assertRaises(ValueError): kit(self.settings,'192.168.50.99',runner)

    def test_add_controller_kit_preserves_public_only_configuration(self):
        runner = Mock(return_value=subprocess.CompletedProcess([], 0, '"a","S-1-5-21-123-456-1001"', ''))
        with patch('installone.onboarding.local_addresses', return_value=['192.168.50.3']):
            content = kit(self.settings, '192.168.50.3', runner, mode='add_controller')
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                config = json.loads(archive.read('_internal/pc-setup/setup.json'))
                self.assertEqual(config['mode'], 'add_controller')
                self.assertEqual(config['controller_ip'], '192.168.50.3')
                self.assertEqual(config['public_key'], public_key())
                self.assertNotIn('test-private-do-not-export', json.dumps(config))
            with self.assertRaises(ValueError):
                kit(self.settings, '192.168.50.3', runner, mode='replace_everything')

    @unittest.skipUnless(os.name == 'nt', 'Windows preparation launcher')
    def test_kit_launcher_ignores_inherited_incompatible_powershell_modules(self):
        modules = self.root / 'incompatible-modules' / 'Microsoft.PowerShell.Security'
        modules.mkdir(parents=True)
        (modules / 'Microsoft.PowerShell.Security.psd1').write_text(
            "@{ModuleVersion='7.0.0';RootModule='Security.psm1';FunctionsToExport=@('Get-Acl')}")
        (modules / 'Security.psm1').write_text("throw 'Incompatible PowerShell runtime'; function Get-Acl { }")
        environment = {**os.environ, 'PSMODULEPATH': str(modules.parent)}
        probe = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                                "$ErrorActionPreference='Stop'; Get-Acl -LiteralPath $env:TEMP | Out-Null"],
                               env=environment, capture_output=True, timeout=20)
        self.assertNotEqual(probe.returncode, 0)
        # Run the EXE's environment helper against a harmless PowerShell probe.
        from pc_setup import powershell_environment
        probe_path = self.root / 'probe.ps1'
        probe_path.write_text("$ErrorActionPreference='Stop'\nGet-Acl -LiteralPath $PSScriptRoot | Out-Null\n"
                              "[IO.File]::WriteAllText((Join-Path $PSScriptRoot 'checked.txt'), $PSVersionTable.PSVersion.Major.ToString())\n")
        with patch.dict(os.environ, environment):
            result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(probe_path)],
                                    env=powershell_environment(), capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
        self.assertEqual((self.root / 'checked.txt').read_text(), '5')

    def test_simultaneous_kit_downloads_generate_only_one_controller_key(self):
        (self.folder/'controller_ed25519').unlink()
        (self.folder/'controller_ed25519.pub').unlink()
        ready = threading.Barrier(4)
        def generate(args, **options):
            self.assertEqual(options['timeout'], 30)
            time.sleep(.1)  # Allow competing requests to reach the shared key boundary.
            (self.folder/'controller_ed25519').write_text('test-private-do-not-export')
            (self.folder/'controller_ed25519.pub').write_text(public_key())
        runner = Mock(side_effect=generate)
        def download():
            ready.wait(5)
            return kit(self.settings, '192.168.50.2', runner)
        with patch('installone.onboarding.local_addresses', return_value=['192.168.50.2']), ThreadPoolExecutor(4) as pool:
            futures = [pool.submit(download) for _ in range(4)]
            for future in futures:
                with zipfile.ZipFile(io.BytesIO(future.result())) as archive:
                    self.assertNotIn(b'test-private', archive.read('_internal/pc-setup/setup.json'))
        runner.assert_called_once()

    def test_trusted_enrollment_reuses_saved_credentials_and_strict_host_keys(self):
        record = self.record()
        enroll(self.settings,self.store,'demo',EnrollmentInput(devices=[record],trusted_files=True))
        registered = next(d for d in self.store.catalog()['devices'] if d['seat']==8)
        credential = self.settings.credentials()[registered['credential_id']]
        self.assertEqual(Path(credential['known_hosts']).read_text(), '192.168.50.18 ' + public_key() + '\n')
        self.assertEqual(credential['user'],'labadmin')
        self.assertNotIn('identity_file',json.dumps(self.store.catalog()))
        with self.assertRaises(ValueError):
            enroll(self.settings,self.store,'demo',EnrollmentInput(devices=[record],trusted_files=False))
        record.host = '192.168.50.19'
        with self.assertRaises(ValueError):
            enroll(self.settings,self.store,'demo',EnrollmentInput(devices=[record],trusted_files=True))

    def test_enrollment_saves_only_managed_credentials_and_preserves_existing_entries(self):
        manual = {'manual': {'user':'manual-user','identity_file':'manual-key','known_hosts':'manual-hosts'}}
        legacy = {'legacy': {'user':'existing-user','identity_file':'existing-key','known_hosts':'existing-hosts'}}
        destination = self.folder/'connections.json'
        destination.write_text(json.dumps(legacy), encoding='utf-8')
        self.settings.secrets = lambda: {'SSH_CREDENTIALS_JSON':json.dumps(manual)}
        first, second = self.record(), self.record()
        second.seat, second.host = 9, '192.168.50.19'
        for record in (first, second):
            enroll(self.settings, self.store, 'demo', EnrollmentInput(devices=[record], trusted_files=True))
        saved = json.loads(destination.read_text(encoding='utf-8'))
        self.assertNotIn('manual', saved)
        self.assertEqual(saved['legacy'], legacy['legacy'])
        self.assertEqual(len(saved), 3)
        self.assertIn('manual', self.settings.credentials())
        manual.clear()
        self.assertNotIn('manual', self.settings.credentials())
        self.assertEqual(len(self.settings.managed_credentials()), 3)

    def test_invalid_managed_credentials_do_not_register_devices(self):
        for raw in ('[]', 'null', '{'):
            (self.folder/'connections.json').write_text(raw, encoding='utf-8')
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                enroll(self.settings, self.store, 'demo', EnrollmentInput(devices=[self.record()], trusted_files=True))
            self.assertEqual(len(self.store.catalog()['devices']), 4)

    def test_invalid_export_and_duplicate_records_do_not_register(self):
        with self.assertRaises(ValueError):
            Enrollment(seat=8,device_uuid=str(uuid.uuid4()),host='192.168.50.18',user='a',host_key='ssh-ed25519 ' + 'A'*68)
        record = self.record()
        with self.assertRaises(ValueError):
            enroll(self.settings,self.store,'demo',EnrollmentInput(devices=[record,record],trusted_files=True))
        self.assertEqual(len(self.store.catalog()['devices']),4)


    def test_parallel_enrollments_preserve_both_successful_records(self):
        records = [self.record(), self.record()]
        records[1].seat, records[1].host = 9, '192.168.50.19'
        barrier = threading.Barrier(2)
        read = self.settings.managed_credentials
        def delayed_read():
            value = read()
            time.sleep(.05)
            return value
        self.settings.managed_credentials = delayed_read
        def save(record):
            barrier.wait(5)
            return enroll(self.settings, self.store, 'demo', EnrollmentInput(devices=[record], trusted_files=True))
        with ThreadPoolExecutor(2) as pool:
            saved = list(pool.map(save, records))
        self.assertEqual([r['status'] for r in saved], ['saved', 'saved'])
        self.assertEqual(len(self.store.catalog()['devices']), 6)
        self.assertEqual(len(self.settings.managed_credentials()), 2)

    def test_disk_full_rolls_back_new_registration_without_touching_old_connections(self):
        enroll(self.settings, self.store, 'demo', EnrollmentInput(devices=[self.record()], trusted_files=True))
        before = self.store.catalog()
        old = (self.folder/'connections.json').read_bytes()
        record = self.record(); record.seat, record.host = 9, '192.168.50.19'
        with patch('installone.onboarding.stage_file', side_effect=OSError(28, 'disk full')):
            with self.assertRaises(OSError):
                enroll(self.settings, self.store, 'demo', EnrollmentInput(devices=[record], trusted_files=True))
        self.assertEqual(self.store.catalog(), before)
        self.assertEqual((self.folder/'connections.json').read_bytes(), old)
        self.assertEqual(list(self.folder.glob('*.tmp')), [])

    def test_file_replace_failure_restores_previously_written_host_file(self):
        before = self.store.catalog()
        original = Path.replace
        def fail_connections(path, target):
            if Path(target).name == 'connections.json':
                raise OSError('simulated replacement failure')
            return original(path, target)
        with patch.object(Path, 'replace', fail_connections), self.assertRaises(OSError):
            enroll(self.settings, self.store, 'demo', EnrollmentInput(devices=[self.record()], trusted_files=True))
        self.assertEqual(self.store.catalog(), before)
        self.assertEqual(list(self.folder.glob('*.hosts')), [])
        self.assertFalse((self.folder/'connections.json').exists())
        self.assertEqual(list(self.folder.glob('*.tmp')), [])

    def test_database_commit_failure_restores_existing_files_and_registration(self):
        enroll(self.settings, self.store, 'demo', EnrollmentInput(devices=[self.record()], trusted_files=True))
        before = self.store.catalog()
        files = {p.name:p.read_bytes() for p in self.folder.iterdir()}
        original = self.store.connect
        @contextmanager
        def fail_commit(write=False):
            with original(write=write) as db:
                yield db
                if write:
                    raise OSError('simulated database commit failure')
        record = self.record(); record.seat, record.host = 9, '192.168.50.19'
        with patch.object(self.store, 'connect', fail_commit), self.assertRaises(OSError):
            enroll(self.settings, self.store, 'demo', EnrollmentInput(devices=[record], trusted_files=True))
        self.assertEqual(self.store.catalog(), before)
        self.assertEqual({p.name:p.read_bytes() for p in self.folder.iterdir()}, files)


class WingetBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name); (root/'key').touch(); (root/'hosts').touch()
        settings=Settings(executor='ssh',env_path=root/'.env')
        settings.credentials=lambda: {'lab':dict(user='lab',identity_file=str(root/'key'),known_hosts=str(root/'hosts'))}
        self.runner=Mock(); self.engine=SSHExecutor(settings,runner=self.runner)
        self.device=Device(seat=1,device_uuid=str(uuid.uuid4()),host='192.168.50.11',approved_test_vm=True).model_dump()
        self.profile=winget_profile(ProgramInput(name='Git',package_id='Git.Git',version='2.49.0',scope='machine'),'ssh')

    def payload(self, **changes):
        return {**dict(status='verified',device_uuid=self.device['device_uuid'],package_id='Git.Git',version='2.49.0',
                     scope='machine',verification='package_inventory',scope_verified=True,student_verified=False,launch_ready=True),**changes}

    def test_enrolled_monitoring_key_preserves_ssh_access(self):
        credentials = self.engine.settings.credentials()
        self.engine.settings.credentials = lambda: credentials
        credentials['lab']['monitor_public_key'] = 'fixture'
        self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps(self.payload()), '')
        self.assertEqual(self.engine.call(self.device, self.profile, 'probe')['status'], 'verified')
        credentials['lab']['unexpected'] = 'fixture'
        self.assertEqual(self.engine.call(self.device, self.profile, 'probe')['status'], 'configuration_error')
        self.runner.assert_called_once()

    def test_winget_inventory_has_separate_verification_contract(self):
        self.runner.return_value=subprocess.CompletedProcess([],0,json.dumps(self.payload()),'')
        self.assertEqual(self.engine.call(self.device,self.profile,'probe')['status'],'verified')
        self.assertEqual(self.engine.call(self.device,self.profile,'probe')['package_id'],'Git.Git')
        for change in ({'package_id':'Fake.App'},{'version':'2.50'},{'scope_verified':False},{'scope_verified':None},
                       {'scope_verified':'true'},{'scope_verified':1},{'student_verified':True},{'verification':'python_runtime'}):
            self.runner.return_value=subprocess.CompletedProcess([],0,json.dumps(self.payload(**change)),'')
            self.assertEqual(self.engine.call(self.device,self.profile,'probe')['status'],'verification_failed')
        command=self.runner.call_args.args[0][-1]
        self.assertLess(len(command),8000)
        script=gzip.decompress(base64.b64decode(self.runner.call_args.kwargs['input'])).decode()
        self.assertIn("@('install','--id'",script)
        self.assertNotIn('Import-Module Microsoft.WinGet.Client',script)
        self.assertNotIn('python_task',script)
        self.assertIn("'--exact'",script)
        self.assertNotIn('-AllowHashMismatch',script)

    def test_search_rejects_unstructured_or_untrusted_package_metadata(self):
        payload=dict(status='found',device_uuid=self.device['device_uuid'],packages=[dict(name='Git',package_id='Git.Git',versions=['2.49.0'])])
        self.runner.return_value=subprocess.CompletedProcess([],0,json.dumps(payload),'')
        self.assertEqual(self.engine.search(self.device,'Git')[0]['package_id'],'Git.Git')
        payload['packages'][0]['versions']=['latest']
        self.runner.return_value=subprocess.CompletedProcess([],0,json.dumps(payload),'')
        with self.assertRaises(ValueError): self.engine.search(self.device,'Git')

    def test_search_reports_fixed_actionable_errors_without_remote_text(self):
        for status, reason, expected in [('unknown', 'package_manager_timeout', 'WinGet'),
                                         ('connection_failed', 'connection_refused', 'SSH'),
                                         ('package_manager_missing', '', '실행 파일')]:
            payload = dict(status=status, reason=reason, device_uuid=self.device['device_uuid'], message='remote secret')
            self.runner.return_value = (subprocess.CompletedProcess([], 255, '', 'connect: Connection refused remote secret')
                                        if status == 'connection_failed' else subprocess.CompletedProcess([], 0, json.dumps(payload), ''))
            with self.assertRaises(ValueError) as error:
                self.engine.search(self.device, 'VLC')
            self.assertIn(expected, str(error.exception))
            self.assertNotIn('remote secret', str(error.exception))
            self.assertNotIn('(unknown)', str(error.exception))

    def test_reviewed_msi_version_requires_exact_release_identity_and_scope(self):
        jdk = default_programs()[2]['dependencies'][0]
        code = '{EDA66F05-1E77-48BF-96D1-D74358434223}'
        payload = self.payload(package_id=jdk['package_id'], version='21.0.13.10002', product_code=code)
        for inventory_version in ('21.0.13.10002', '21.0.13.102'):
            self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps({**payload, 'version':inventory_version}), '')
            result = self.engine.call(self.device, jdk, 'probe')
            self.assertEqual(result['status'], 'verified')
            self.assertEqual(result['version'], inventory_version)
            self.assertEqual(result['expected_version'], '21.0.13.102')
            self.assertIs(result['version_mapping_verified'], True)
            self.assertNotIn('product_code', result)
            self.assertLess(len(self.runner.call_args.args[0][-1]), 8000)
        for change in ({'version':'21.0.13.1'}, {'version':'21.0.13.10003'}, {'product_code':None},
                       {'product_code':'{00000000-0000-0000-0000-000000000000}'}, {'scope_verified':False},
                       {'scope':'remote_user'}, {'package_id':'Other.JDK'}, {'verification':'python_runtime'}):
            with self.subTest(change=change):
                self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps({**payload, **change, 'version_mapping_verified':True}), '')
                result = self.engine.call(self.device, jdk, 'probe')
                self.assertEqual(result['status'], 'verification_failed')
                self.assertNotIn('version_mapping_verified', result)
        for change in ({'version':'21.0.13.103'}, {'package_id':'Other.JDK'}, {'scope':'remote_user'}):
            profile = {**jdk, **change}
            self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps({**payload,
                'package_id':profile['package_id'], 'scope':profile['scope'], 'version_mapping_verified':True}), '')
            self.assertEqual(self.engine.call(self.device, profile, 'probe')['status'], 'verification_failed')
        self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps(self.payload(version_mapping_verified=True)), '')
        self.assertNotIn('version_mapping_verified', self.engine.call(self.device, self.profile, 'probe'))

    def test_existing_unknown_scope_does_not_satisfy_all_users(self):
        self.runner.side_effect=[subprocess.CompletedProcess([],0,json.dumps(p),'') for p in
                                 (dict(status='ready',device_uuid=self.device['device_uuid']), self.payload(scope_verified=False))]
        self.assertEqual(self.engine.run(self.device,self.profile,Mock())['status'],'verification_failed')
        self.assertEqual(self.runner.call_count,2)

    def test_failed_inventory_preserves_only_bounded_diagnostics(self):
        for status in ('invalid', 'verification_failed'):
            payload = self.payload(status=status, version='2.50.0', reason='version_mismatch', expected_version='forged', raw_log='private')
            payload.pop('scope_verified')
            self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps(payload), '')
            result = self.engine.call(self.device, self.profile, 'probe')
            self.assertEqual(result['reason'], 'version_mismatch')
            self.assertEqual(result['version'], '2.50.0')
            self.assertEqual(result['expected_version'], self.profile['version'])
            self.assertNotIn('scope_verified', result)
            self.assertNotIn('raw_log', result)
        for change in ({'version': '2.50\nprivate'}, {'version': ['2.50']}, {'package_id': 'Other.App'}, {'scope': 'remote_user'}):
            self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps({**payload, **change}), '')
            result = self.engine.call(self.device, self.profile, 'probe')
            self.assertNotIn('reason', result)
            self.assertNotIn('version', result)
        self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps({**payload, 'reason': 'private details'}), '')
        self.assertNotIn('reason', self.engine.call(self.device, self.profile, 'probe'))
        self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps(self.payload(scope_verified=False)), '')
        result = self.engine.call(self.device, self.profile, 'probe')
        self.assertEqual(result['status'], 'verification_failed')
        self.assertEqual(result['reason'], 'scope_unverified')
        self.assertEqual(result['version'], self.profile['version'])
        self.assertEqual(result['expected_version'], self.profile['version'])

    def test_reboot_requirement_retains_review_instead_of_success(self):
        self.engine.call=Mock(side_effect=[{'status':'ready'},{'status':'missing'},{'status':'reboot_required'}])
        self.assertEqual(self.engine.run(self.device,self.profile,Mock())['status'],'needs_review')

    def test_portable_shortcut_repair_requires_install_action_and_reports_failure(self):
        profile = winget_profile(ProgramInput(name='Arduino', package_id='ArduinoSA.IDE.stable',
                                              version='2.3.11', scope='machine'), 'ssh')
        for status in ('reused', 'verification_failed'):
            self.engine.call = Mock(side_effect=[{'status':'ready'}, {'status':'verified'},
                                                {'status':status, 'reason':'shortcut_failed'}])
            result = self.engine.run(self.device, profile, Mock())
            self.assertEqual(result['status'], status)
            self.assertEqual([c.args[2] for c in self.engine.call.call_args_list], ['readiness', 'probe', 'install'])
        self.engine.call = Mock(return_value={'status':'verified'})
        self.assertEqual(self.engine.reconcile(self.device, profile, Mock())['reason'], 'launch_failed')
        self.assertEqual([c.args[2] for c in self.engine.call.call_args_list], ['probe'])

    def test_eclipse_bundle_stops_on_dependency_failure_and_never_reinstalls_on_review(self):
        profile = default_programs()[2]
        self.engine.call = Mock(side_effect=[{'status':'ready'}, {'status':'missing'}, {'status':'unknown'}, {'status':'busy'}])
        result = self.engine.run(self.device, profile, Mock())
        self.assertEqual(result['status'], 'needs_review')
        self.assertEqual(len(result['components']), 1)
        self.assertTrue(all(c.args[1]['package_id'] == 'EclipseAdoptium.Temurin.21.JDK' for c in self.engine.call.call_args_list))
        self.engine.call = Mock(side_effect=[{'status':'missing'}, {'status':'busy'}])
        result = self.engine.reconcile(self.device, profile, Mock())
        self.assertEqual(result['status'], 'needs_review')
        self.assertEqual(len(result['components']), 2)
        self.assertEqual([c.args[2] for c in self.engine.call.call_args_list], ['probe', 'probe'])

    def test_eclipse_bundle_requires_both_packages_and_preserves_partial_results(self):
        profile = default_programs()[2]
        for final, expected in [('verified','installed'), ('invalid','verification_failed')]:
            with self.subTest(final=final):
                responses = [{'status':'ready'}, {'status':'missing'}, {'status':'installed', 'version':'21.0.13.102'},
                             {'status':'ready'}, {'status':final, 'version':'2026-09'}]
                if final == 'verified':
                    responses.append({'status':'reused', 'version':'2026-09'})
                self.engine.call = Mock(side_effect=responses)
                result = self.engine.run(self.device, profile, Mock())
                self.assertEqual(result['status'], expected)
                self.assertEqual(result['components'][0]['version'], '21.0.13.102')
                self.assertEqual([c.args[1]['package_id'] for c in self.engine.call.call_args_list],
                                 ['EclipseAdoptium.Temurin.21.JDK'] * 3 + ['EclipseFoundation.Eclipse.Java'] * (3 if final == 'verified' else 2))
        for statuses, expected in [(('verified','verified'), 'reused'), (('verified','missing'), 'not_installed')]:
            self.engine.call = Mock(side_effect=[{'status':s, 'launch_ready':s == 'verified'} for s in statuses])
            result = self.engine.reconcile(self.device, profile, Mock())
            self.assertEqual(result['status'], 'verified_after_review' if expected == 'reused' else expected)

    def test_connection_file_change_invalidates_fingerprint(self):
        before=self.engine.settings.fingerprint()
        Path(self.engine.settings.credentials()['lab']['known_hosts']).write_text('changed')
        self.assertNotEqual(before,self.engine.settings.fingerprint())

    def test_reviewed_release_change_invalidates_pending_configuration(self):
        before = self.engine.settings.fingerprint()
        with patch.dict('installone.settings.WINGET_MSI_RELEASES', {}, clear=True):
            self.assertNotEqual(before, self.engine.settings.fingerprint())


if __name__ == '__main__': unittest.main()
