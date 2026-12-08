"""Exercise executable inputs and asset boundaries without preparing this computer."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from installone import onboarding
from installone.settings import ASSETS, Settings
from scripts.build_exe import archive_folder


class PackagingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.public = 'ssh-ed25519 ' + base64.b64encode(b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + b'a' * 32).decode()

    def test_frozen_data_is_separate_from_assets_and_working_directory(self):
        environment = {**os.environ, 'LOCALAPPDATA': str(self.root)}
        result = subprocess.run([sys.executable, '-c',
            "import sys,json;sys.frozen=True;from installone.settings import ROOT,ASSETS;print(json.dumps([str(ROOT),str(ASSETS)]))"],
            cwd=ASSETS, env=environment, capture_output=True, text=True, check=True, timeout=15)
        root, assets = map(Path, json.loads(result.stdout))
        self.assertEqual(root, self.root / 'InstallONE')
        self.assertEqual(assets, ASSETS)
        self.assertNotEqual(root, assets)

    @unittest.skipUnless(os.name == 'nt', 'Windows preparation GUI')
    def test_setup_config_cannot_supply_consent_or_commands_and_preserves_unicode_path(self):
        from pc_setup import KitConfig, load_config, preparation_script
        config = dict(controller_ip='192.168.50.2', mode='prepare', public_key=self.public)
        for field, value in [('approved', True), ('command', 'anything'), ('seat', 2)]:
            with self.assertRaises(ValueError):
                KitConfig.model_validate({**config, field: value})
        for key in ('bad', 'ssh-ed25519 ' + 'A' * 68):
            with self.assertRaises(ValueError):
                KitConfig.model_validate({**config, 'public_key': key})
        folder = self.root / "한글 경로 ' 등록"
        folder.mkdir()
        content = preparation_script(config, 3, folder)
        self.assertEqual(content.count(b'\xef\xbb\xbf'), 1)
        import re
        encoded = re.search(r"FromBase64String\('([^']+)'\)", content.decode('utf-8-sig'))[1]
        actual = json.loads(base64.b64decode(encoded))
        self.assertEqual(actual['output_directory'], str(folder))
        self.assertIs(actual['approved'], True)
        for seat in (0, 10001, True, '3'):
            with self.assertRaises(ValueError):
                preparation_script(config, seat, folder)
        path = self.root / 'setup.json'
        path.write_text(json.dumps(config), encoding='utf-8-sig')
        self.assertEqual(load_config(path), config)

    def test_exe_kit_contains_public_configuration_and_rejects_stale_template(self):
        (self.root / 'scripts').mkdir()
        script = b'\xef\xbb\xbf# preparation fixture\n'
        (self.root / 'scripts/prepare_pc.ps1').write_bytes(script)
        connections = self.root / 'runtime/connections'
        connections.mkdir(parents=True)
        (connections / 'controller_ed25519').write_text('NEVER-EXPORT-PRIVATE')
        (connections / 'controller_ed25519.pub').write_text(self.public)
        with zipfile.ZipFile(self.root / 'pc-setup.zip', 'w') as archive:
            archive.writestr('InstallONE-PC-Setup.exe', b'fixture')
            archive.writestr('build.json', json.dumps({'prepare_sha256': hashlib.sha256(script).hexdigest()}))
        with patch.object(onboarding, 'ASSETS', self.root), patch.object(onboarding, 'local_addresses', return_value=['192.168.50.2']), \
             patch('installone.monitor_bundle.monitor_bundle_files', return_value={'InstallONE-Monitor-Agent.exe': b'agent'}):
            result = onboarding.kit(Settings(env_path=self.root / '.env'), '192.168.50.2', monitor_host='192.168.50.2')
            with zipfile.ZipFile(io.BytesIO(result)) as archive:
                self.assertEqual({n for n in archive.namelist() if '/' not in n},
                                 {'InstallONE-PC-Setup.exe', '먼저 읽어주세요.txt'})
                self.assertIn('_internal/pc-setup/InstallONE-Monitor-Agent.exe', archive.namelist())
                self.assertFalse(any(n.lower().endswith(('.cmd', '.bat')) for n in archive.namelist()))
                self.assertEqual(json.loads(archive.read('_internal/pc-setup/setup.json'))['public_key'], self.public)
                self.assertFalse(any(b'NEVER-EXPORT-PRIVATE' in archive.read(n) for n in archive.namelist()))
            (self.root / 'scripts/prepare_pc.ps1').write_bytes(script + b'# changed')
            with self.assertRaisesRegex(ValueError, '버전'):
                onboarding.kit(Settings(env_path=self.root / '.env'), '192.168.50.2')

    @unittest.skipUnless(os.name == 'nt', 'Windows preparation GUI')
    def test_preparation_failure_shows_actual_reason_and_readable_retry_log(self):
        import gc
        import tkinter as tk
        from tkinter import font
        from types import SimpleNamespace
        from pc_setup import Preparation
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(gc.collect)
        self.addCleanup(root.destroy)
        window = Preparation(root, dict(controller_ip='192.168.50.2', mode='prepare', public_key=self.public), self.root)
        reason = '관리 PC 주소는 같지만 연결키가 다릅니다. 기존 키로 ZIP을 다시 저장하세요.'
        with patch('pc_setup.messagebox.askyesno', return_value=True), patch('pc_setup.messagebox.showerror') as popup, \
             patch('pc_setup.threading.Thread', side_effect=lambda target, daemon: SimpleNamespace(start=target)), \
             patch('pc_setup.subprocess.Popen') as process:
            child = process.return_value.__enter__.return_value
            child.stdout = ['승인된 테스트 PC입니다.\n', '준비를 마치지 못했습니다: ' + reason + '\n']
            child.wait.return_value = 1
            for _ in range(2):
                window.run()
                self.assertTrue(window.running)
                self.assertEqual(window.result.get(), '연결 준비 중…')
                window.poll()
                self.assertEqual(window.detail.get(), reason)
                self.assertEqual(window.result.get(), '준비가 중단되었습니다')
                self.assertFalse(window.running)
                self.assertEqual(str(window.start['state']), 'normal')
                self.assertEqual(window.log.get('1.0', 'end').count(reason), 1, 'Retry replaces previous log; result is not duplicated')
            popup.assert_not_called()
        # Windows returns a localized family name for the same installed font.
        self.assertIn(font.Font(font=window.log['font']).actual()['family'], ('맑은 고딕', 'Malgun Gothic'))
        self.assertGreater(int(window.log['spacing3']), 0)
        self.assertTrue(window.log['yscrollcommand'])
        window.messages.put(('done', '등록 파일을 관리 PC에서 가져오세요.'))
        window.poll()
        self.assertEqual(window.result.get(), '준비 완료')

    @unittest.skipUnless(os.name == 'nt', 'PowerShell 5.1')
    def test_generated_kit_prefix_executes_in_windows_powershell_without_bom_command(self):
        from pc_setup import preparation_script
        script = preparation_script(dict(controller_ip='192.168.50.2', mode='prepare', public_key=self.public), 1, self.root).decode('utf-8-sig')
        self.assertNotIn('\ufeff', script)
        # Execute only the configuration/comment prefix, never PC setup.
        prefix = script.split('function Set-PrivateAcl', 1)[0]
        probe = self.root / 'prefix.ps1'
        probe.write_text(prefix + "\nif ($PSVersionTable.PSVersion.Major -ne 5) { throw 'Wrong PowerShell' }; Write-Output 'prefix-ok'", encoding='utf-8-sig')
        environment = {k: v for k, v in os.environ.items() if k.upper() != 'PSMODULEPATH'}
        result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(probe)],
                                env=environment, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b'')
        self.assertEqual(result.stdout.strip(), b'prefix-ok')

    def test_missing_executable_never_falls_back_to_cmd_or_creates_keys(self):
        with patch.object(onboarding, 'ASSETS', self.root), patch.object(onboarding, 'local_addresses', return_value=['192.168.50.2']):
            with self.assertRaisesRegex(ValueError, 'EXE'):
                onboarding.kit(Settings(env_path=self.root / '.env'), '192.168.50.2')
        self.assertFalse((self.root / 'runtime/connections').exists())

    def test_release_rejects_private_data(self):
        folder = self.root / 'application'
        folder.mkdir()
        (folder / 'InstallONE.exe').write_bytes(b'fixture')
        (folder / '.env').write_text('private')
        with self.assertRaises(ValueError):
            archive_folder(folder, self.root / 'release.zip')
