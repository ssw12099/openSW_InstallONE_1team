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
from installone.models import Device, ProgramInput, winget_profile
from installone.onboarding import Enrollment, EnrollmentInput, enroll, kit
from installone.executors import SSHExecutor
from installone.settings import Settings
from installone.storage import Store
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
        self.post('/setup/kit', {'controller_ip':'192.168.50.2'},400)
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

    def record(self, **changes):
        return Enrollment(seat=8, device_uuid=str(uuid.uuid4()), host='192.168.50.18', approved_test_vm=True,
                          user='labadmin', host_key=public_key(), **changes)

    def test_kit_contains_public_key_only_and_blocks_wrong_controller(self):
        runner = Mock(return_value=subprocess.CompletedProcess([],0,'"a","S-1-5-21-123-456-1001"',''))
        with patch('installone.onboarding.local_addresses', return_value=['192.168.50.2']):
            content = kit(self.settings, '192.168.50.2', runner)
            with zipfile.ZipFile(io.BytesIO(content)) as z:
                encoded_script = z.read('Prepare-PC.ps1')
                self.assertTrue(encoded_script.startswith(b'\xef\xbb\xbf'))
                script = encoded_script.decode('utf-8-sig')
                self.assertNotIn('test-private',script)
                config = json.loads(base64.b64decode(re.search(r"FromBase64String\('([^']+)'\)",script)[1]))
                self.assertEqual(config['public_key'], public_key())
                self.assertEqual(config['controller_ip'],'192.168.50.2')
                self.assertIn('Start.cmd',z.namelist())
                launcher = z.read('Start.cmd').decode()
                self.assertIn('if "%errorlevel%"=="2" exit /b 0\r\npause', launcher)
            with self.assertRaises(ValueError): kit(self.settings,'192.168.50.99',runner)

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
        with patch('installone.onboarding.local_addresses', return_value=['192.168.50.2']):
            with zipfile.ZipFile(io.BytesIO(kit(self.settings, '192.168.50.2'))) as archive:
                (self.root / 'Start.cmd').write_bytes(archive.read('Start.cmd'))
        # Exercise the real launcher with a harmless probe, never the actual PC setup script.
        (self.root / 'Prepare-PC.ps1').write_text(
            "$ErrorActionPreference='Stop'\nGet-Acl -LiteralPath $PSScriptRoot | Out-Null\n"
            "[IO.File]::WriteAllText((Join-Path $PSScriptRoot 'checked.txt'), $PSVersionTable.PSVersion.Major.ToString())\nexit 2\n")
        result = subprocess.run(['cmd.exe', '/d', '/c', str(self.root / 'Start.cmd')],
                                env=environment, capture_output=True, timeout=20)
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
                    self.assertNotIn(b'test-private', archive.read('Prepare-PC.ps1'))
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
                     scope='machine',verification='package_inventory',scope_verified=True,student_verified=False),**changes}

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
        script=gzip.decompress(base64.b64decode(re.search(r"FromBase64String\('([^']+)'\)",command)[1])).decode()
        self.assertIn('Install-WinGetPackage',script)
        self.assertNotIn('python_task',script)
        self.assertIn('-MatchOption Equals',script)
        self.assertNotIn('-AllowHashMismatch',script)

    def test_search_rejects_unstructured_or_untrusted_package_metadata(self):
        payload=dict(status='found',device_uuid=self.device['device_uuid'],packages=[dict(name='Git',package_id='Git.Git',versions=['2.49.0'])])
        self.runner.return_value=subprocess.CompletedProcess([],0,json.dumps(payload),'')
        self.assertEqual(self.engine.search(self.device,'Git')[0]['package_id'],'Git.Git')
        payload['packages'][0]['versions']=['latest']
        self.runner.return_value=subprocess.CompletedProcess([],0,json.dumps(payload),'')
        with self.assertRaises(ValueError): self.engine.search(self.device,'Git')

    def test_existing_unknown_scope_does_not_satisfy_all_users(self):
        self.runner.side_effect=[subprocess.CompletedProcess([],0,json.dumps(p),'') for p in
                                 (dict(status='ready',device_uuid=self.device['device_uuid']), self.payload(scope_verified=False))]
        self.assertEqual(self.engine.run(self.device,self.profile,Mock())['status'],'verification_failed')
        self.assertEqual(self.runner.call_count,2)

    def test_reboot_requirement_retains_review_instead_of_success(self):
        self.engine.call=Mock(side_effect=[{'status':'ready'},{'status':'missing'},{'status':'reboot_required'}])
        self.assertEqual(self.engine.run(self.device,self.profile,Mock())['status'],'needs_review')

    def test_connection_file_change_invalidates_fingerprint(self):
        before=self.engine.settings.fingerprint()
        Path(self.engine.settings.credentials()['lab']['known_hosts']).write_text('changed')
        self.assertNotEqual(before,self.engine.settings.fingerprint())


if __name__ == '__main__': unittest.main()
