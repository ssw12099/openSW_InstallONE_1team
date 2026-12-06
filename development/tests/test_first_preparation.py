"""Run the production first-preparation flow with isolated Windows/SSH/package fixtures."""
import base64
import ctypes
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == 'nt' and ctypes.windll.shell32.IsUserAnAdmin(),
                     '최초 준비·복구 검사는 관리자 권한의 Windows 터미널에서 실행하세요.')
class FirstPreparationTests(unittest.TestCase):
    def run_preparation(self, scenario, root=None, restore=None):
        resume = root is not None
        if root is None:
            directory = tempfile.TemporaryDirectory()
            self.addCleanup(directory.cleanup)
            root = Path(directory.name).resolve()
        production = (ROOT / 'scripts/prepare_pc.ps1').read_text(encoding='utf-8-sig')
        for old, new in (
            ('& $sshd ', 'Invoke-FixtureSshd '),
            ("& (Join-Path $sshRoot 'ssh-keygen.exe') -A", 'Invoke-FixtureKeygen'),
        ):
            self.assertIn(old, production)
            production = production.replace(old, new)
        script = root / 'prepare.ps1'
        script.write_text(production, encoding='utf-8-sig')
        key = 'ssh-ed25519 ' + base64.b64encode(b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + b'a' * 32).decode()
        env = {k: v for k, v in os.environ.items() if k.upper() != 'PSMODULEPATH'}
        result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                                 '-File', str(ROOT / 'tests/first_preparation_fixture.ps1'), '-Root', str(root),
                                 '-Script', str(script), '-Scenario', scenario, '-PublicKey', key]
                                + (['-Resume'] if resume else []) + (['-RestoreBackup', str(restore)] if restore else []),
                                env=env, capture_output=True, timeout=30)
        output = (result.stdout + result.stderr).decode('utf-8', errors='replace')
        self.assertTrue((root / 'after.json').exists(), output)
        before = json.loads((root / 'before.json').read_text(encoding='utf-8-sig'))
        after = json.loads((root / 'after.json').read_text(encoding='utf-8-sig'))
        return root, result.returncode, output, before, after

    def test_fresh_and_preinstalled_ssh_without_record_complete_first_registration(self):
        for scenario in ('fresh', 'fresh-module', 'existing', 'disabled-service'):
            with self.subTest(scenario=scenario):
                root, code, output, before, after = self.run_preparation(scenario)
                self.assertEqual(code, 0, output)
                record = json.loads((root / 'output/pc-1.json').read_text())
                self.assertEqual(record['host'], '192.168.0.16')
                self.assertEqual(record['seat'], 1)
                self.assertTrue((root / 'InstallONE-setup.json').is_file())
                rules = {r['Name']: r for r in after['rules']}
                self.assertEqual(rules['InstallONE-SSH']['RemoteAddress'], ['192.168.0.2'])
                self.assertEqual(rules['InstallONE-SSH']['Service'], 'Any')
                self.assertTrue(rules['InstallONE-SSH']['Program'].lower().endswith('system32\\openssh\\sshd.exe'))
                self.assertRegex(output, r'\[\d+초\]')
                if scenario in ('fresh', 'fresh-module'):
                    self.assertIn('PC 연결에 필요한 Windows 기능을 설치', output)
                self.assertEqual(str(rules['OpenSSH-Server-In-TCP']['Enabled']).lower(), 'false')
                self.assertEqual(rules['Unrelated-Application'], next(r for r in before['rules'] if r['Name'] == 'Unrelated-Application'))
                self.assertEqual(after['serviceState'], 'Running')
                self.assertEqual(after['startMode'], 'Auto')
                self.assertTrue(after['backupAcls'][0]['protected'])
                self.assertEqual(set(after['backupAcls'][0]['trustees']), {'S-1-5-18', 'S-1-5-32-544'})
                if scenario == 'fresh-module':
                    self.assertLess(after['mutations'].index('install:module'), after['mutations'].index('startup:sshd'))
                if scenario == 'existing':
                    self.assertEqual((root / 'ssh/administrators_authorized_keys').read_text(), 'ORIGINAL-ADMIN-KEY-FIXTURE')
                    self.assertEqual((root / 'ssh/ssh_host_ed25519_key').read_text(), 'ORIGINAL-PRIVATE-KEY-FIXTURE')
                    self.assertEqual(str(rules['InstallONE-SSH-HostOnly']['Enabled']).lower(), 'false')

    def test_preflight_and_dependency_failures_leave_existing_ssh_unchanged(self):
        for scenario, expected in (
            ('policy', 'School-SSH-GPO'),
            ('block', 'SSH 차단 규칙을 확인해야 합니다: School-SSH-Block'),
            ('range', '관리 PC 외에도 SSH를 허용하는 규칙이 있습니다: InstallONE-SSH-TooBroad'),
            ('reserved', 'InstallONE-SSH 이름을 다른 용도로 사용하는 규칙이 있습니다'),
            ('foreign-service', 'SSH 서비스 실행 경로 또는 계정이 Windows 기본 OpenSSH와 다릅니다'),
            ('pending-reboot', 'Windows 재부팅 대기 상태입니다'),
            ('dependency-failure', 'injected WinGet repair failure'),
            ('cli-version-failure', 'injected WinGet repair failure'),
            ('catalog-failure', 'WinGet 공식 프로그램 목록을 조회하지 못했습니다'),
        ):
            with self.subTest(scenario=scenario):
                root, code, output, before, after = self.run_preparation(scenario)
                self.assertNotEqual(code, 0, output)
                self.assertIn(expected, output)
                self.assertFalse(after['mutations'], output)
                self.assertEqual(before['rules'], after['rules'], output)
                self.assertEqual(before['acls'], after['acls'], output)
                self.assertEqual(after['serviceState'], 'Running', output)
                self.assertIn('PasswordAuthentication yes', (root / 'ssh/sshd_config').read_text())
                self.assertFalse((root / 'InstallONE-setup.json').exists())
                if scenario == 'policy':
                    self.assertIn('Other-SSH-Rule', output)

    def test_failed_conversion_restores_configuration_keys_rules_and_service(self):
        for scenario, expected in (
            ('firewall-failure', 'injected firewall failure after creation'),
            ('service-failure', 'injected service failure'),
            ('policy-failure', 'SSH 적용 설정이 안전한 설치 정책과 다릅니다: passwordauthentication'),
            ('output-failure', '최종 서비스·방화벽 상태를 확인하고 등록 파일을 저장합니다'),
        ):
            with self.subTest(scenario=scenario):
                root, code, output, before, after = self.run_preparation(scenario)
                self.assertNotEqual(code, 0, output)
                self.assertIn(expected, output)
                self.assertIn('SSH 설정·키·방화벽·서비스를 실행 전 상태로 복원했습니다', output)
                self.assertEqual(before['rules'], after['rules'], output)
                self.assertEqual(before['acls'], after['acls'], output)
                self.assertEqual(after['serviceState'], before['serviceState'], output)
                self.assertEqual(after['startMode'], before['startMode'], output)
                self.assertIn('PasswordAuthentication yes', (root / 'ssh/sshd_config').read_text())
                self.assertEqual((root / 'ssh/administrators_authorized_keys').read_text(), 'ORIGINAL-ADMIN-KEY-FIXTURE')
                self.assertEqual((root / 'ssh/ssh_host_ed25519_key').read_text(), 'ORIGINAL-PRIVATE-KEY-FIXTURE')
                self.assertFalse((root / 'InstallONE-setup.json').exists(), output)
                self.assertFalse((root / 'ssh/installone_authorized_keys').exists(), output)
                self.assertEqual(len(list((root / 'InstallONE-setup-backups').glob('*/state.json'))), 1, output)
                if scenario == 'output-failure':
                    self.assertEqual((root / 'output/pc-1.json').read_text(), 'previous-registration')

    def test_restart_required_does_not_leave_a_completed_record_or_running_new_service(self):
        root, code, output, before, after = self.run_preparation('restart')
        self.assertNotEqual(code, 0, output)
        self.assertIn('Windows 기능 준비에 재부팅이 필요합니다', output)
        self.assertFalse((root / 'InstallONE-setup.json').exists(), output)
        self.assertEqual(after['serviceState'], 'Stopped', output)
        self.assertEqual(after['startMode'], 'Manual', output)

    def test_retry_after_rollback_and_repeat_registration(self):
        for scenario in ('firewall-failure', 'service-failure', 'restart'):
            with self.subTest(scenario=scenario):
                root, code, output, before, after = self.run_preparation(scenario)
                self.assertNotEqual(code, 0, output)
                self.assertIn('SSH 설정·키·방화벽·서비스를 실행 전 상태로 복원했습니다', output)
                for attempt in range(2):
                    root, code, output, before, after = self.run_preparation('retry', root)
                    self.assertEqual(code, 0, output)
                    self.assertTrue((root / 'output/pc-1.json').is_file())
                    self.assertEqual(after['serviceState'], 'Running', output)

    def test_manual_restore_and_invalid_backup_rejected_before_changes(self):
        root, code, output, original, after = self.run_preparation('existing')
        self.assertEqual(code, 0, output)
        state_file = next((root / 'InstallONE-setup-backups').glob('*/state.json'))
        state = json.loads(state_file.read_text(encoding='utf-8'))
        for field, value, expected in (
            ('computer', 'WRONG-PC', '이 PC에서 만든 백업이 아닙니다'),
            ('service_start', 'invalid', 'SSH 서비스 상태 백업이 올바르지 않습니다'),
            ('folder_sddl', 'invalid', 'sddlForm'),
            ('files', state['files'] + [dict(name='../escape', existed=False)], '허용되지 않은 백업 경로입니다'),
        ):
            with self.subTest(field=field):
                state_file.write_text(json.dumps(dict(state, **{field: value})), encoding='utf-8')
                root, code, output, before, after = self.run_preparation('restore', root, state_file.parent)
                self.assertNotEqual(code, 0, output)
                self.assertIn(expected, output)
                self.assertFalse(after['mutations'], output)
                self.assertEqual(before['acls'], after['acls'], output)
        state_file.write_text(json.dumps(state), encoding='utf-8')
        root, code, output, before, after = self.run_preparation('restore', root, state_file.parent)
        self.assertEqual(code, 0, output)
        self.assertEqual(original['rules'], after['rules'])
        self.assertEqual(original['acls'], after['acls'])
        self.assertFalse((root / 'InstallONE-setup.json').exists())
