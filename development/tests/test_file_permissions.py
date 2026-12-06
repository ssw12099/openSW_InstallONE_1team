"""Exercise actual Windows ACLs in a temporary tree, never project or user files."""
import json
import base64
import ctypes
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from installone.security import private_directory, protect_tree, windows_identity, windows_owner


@unittest.skipUnless(os.name == 'nt', 'Windows DACL verification')
class FilePermissionsTests(unittest.TestCase):
    def test_real_start_preserves_source_acl_and_protects_only_private_data(self):
        from unittest.mock import patch
        import server
        from installone.settings import Settings
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            files = [root / 'desktop.py', root / 'node_modules/dependency.js', root / 'runtime/exe-build/artifact.txt']
            for path in files:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('fixture')
            env = root / '.env'
            env.write_text('')
            record = root / 'runtime/ssh.sqlite3'
            record.touch()
            def acl(path):
                environment = {k: v for k, v in os.environ.items() if k.upper() != 'PSMODULEPATH'}
                environment['INSTALLONE_ACL_TEST'] = str(path)
                return subprocess.check_output(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                    '(Get-Acl -LiteralPath $env:INSTALLONE_ACL_TEST).Sddl'], env=environment, timeout=15)
            before = {p: acl(p) for p in [root, *files]}
            import desktop
            with patch.object(desktop, 'Settings', return_value=Settings(env_path=env)):
                desktop.save_ai_settings('fixture-key', 'fixture-model')
            with patch.object(server, 'ROOT', root), patch.object(server, 'Settings', return_value=Settings('haigpt', 'ssh', env)), \
                 patch.object(server, 'create_app'):
                server.build_server(record, 'haigpt', 'ssh')
            for path in before:
                self.assertEqual(acl(path), before[path], str(path))
            for path in (env, record):
                self.assertIn(b'D:P', acl(path))

    @unittest.skipUnless(os.name == 'nt' and ctypes.windll.shell32.IsUserAnAdmin(),
                         '소유권 변경 검사는 관리자 권한의 Windows 터미널에서 실행하세요.')
    def test_python_and_pc_setup_refuse_untrusted_owners_without_changing_acl(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = private_directory(Path(temporary) / 'private')
            for directory in (False, True):
                with self.subTest(directory=directory):
                    target = root / ('folder' if directory else 'key.txt')
                    target.mkdir() if directory else target.write_text('test only')
                    environment = {**os.environ, 'INSTALLONE_ACL_TEST': str(target),
                                   'INSTALLONE_SETUP_TEST': str(Path(__file__).resolve().parents[1] / 'scripts/prepare_pc.ps1')}
                    # A pwsh parent otherwise passes incompatible modules through Python to Windows PowerShell.
                    environment = {key: value for key, value in environment.items() if key.upper() != 'PSMODULEPATH'}
                    def powershell(code):
                        result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-EncodedCommand',
                            base64.b64encode(("$ErrorActionPreference='Stop'\n" + code).encode('utf-16le')).decode()],
                            env=environment, capture_output=True, timeout=20)
                        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
                        return result.stdout.strip()
                    before = powershell("""
$acl = Get-Acl -LiteralPath $env:INSTALLONE_ACL_TEST
$acl.SetOwner([Security.Principal.SecurityIdentifier]::new('S-1-5-32-545'))
Set-Acl -LiteralPath $env:INSTALLONE_ACL_TEST -AclObject $acl
(Get-Acl -LiteralPath $env:INSTALLONE_ACL_TEST).Sddl
""")
                    self.assertEqual(windows_owner(target), 'S-1-5-32-545')
                    with self.assertRaisesRegex(ValueError, '소유자'):
                        protect_tree(target)
                    after = powershell("""
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText($env:INSTALLONE_SETUP_TEST, [Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
foreach ($name in @('Assert-TrustedPath','Set-PrivateAcl')) {
    $fn=@($ast.FindAll({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true))[0]
    . ([scriptblock]::Create($fn.Extent.Text))
}
$refused=$false
try { Set-PrivateAcl $env:INSTALLONE_ACL_TEST } catch { if ($_.Exception.Message -notmatch '소유자') { throw }; $refused=$true }
if (-not $refused) { throw 'Untrusted owner accepted' }
$safe = Join-Path (Split-Path -Parent $env:INSTALLONE_ACL_TEST) ('trusted-' + (Split-Path -Leaf $env:INSTALLONE_ACL_TEST))
if ((Get-Item -LiteralPath $env:INSTALLONE_ACL_TEST).PSIsContainer) { [IO.Directory]::CreateDirectory($safe) | Out-Null }
else { [IO.File]::WriteAllText($safe, 'test only') }
$userOwned = Get-Acl -LiteralPath $safe
$userOwned.SetOwner([Security.Principal.WindowsIdentity]::GetCurrent().User)
Set-Acl -LiteralPath $safe -AclObject $userOwned
Set-PrivateAcl $safe
$safeAcl = Get-Acl -LiteralPath $safe
if ($safeAcl.GetOwner([Security.Principal.SecurityIdentifier]).Value -ne 'S-1-5-32-544') { throw 'sshd service cannot trust an individual admin owner' }
if (-not $safeAcl.AreAccessRulesProtected) { throw 'Trusted file ACL was not restricted' }
foreach ($rule in $safeAcl.Access) {
    if ($rule.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value -notin @('S-1-5-18','S-1-5-32-544')) { throw 'Unexpected ACL entry' }
}
(Get-Acl -LiteralPath $env:INSTALLONE_ACL_TEST).Sddl
""")
                    self.assertEqual(after, before)
                    self.assertEqual(windows_owner(target), 'S-1-5-32-545')

    def test_explicit_broad_access_removed_and_new_files_inherit_private_acl(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = private_directory(Path(temporary) / 'private')
            existing = root / 'existing.txt'
            existing.write_text('test only')
            environment = {**os.environ, 'INSTALLONE_ACL_TEST': str(root)}
            environment = {key: value for key, value in environment.items() if key.upper() != 'PSMODULEPATH'}
            def powershell(script):
                result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                    "$ErrorActionPreference='Stop'; $root=$env:INSTALLONE_ACL_TEST; " + script],
                    env=environment, capture_output=True, text=True, encoding='utf-8', timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout.strip()
            powershell("""
                $path=Join-Path $root 'existing.txt'
                $acl=Get-Acl -LiteralPath $path
                $rule=[System.Security.AccessControl.FileSystemAccessRule]::new(
                    [System.Security.Principal.SecurityIdentifier]::new('S-1-5-32-545'), 'Modify', 'Allow')
                $acl.AddAccessRule($rule)
                Set-Acl -LiteralPath $path -AclObject $acl
            """)
            protect_tree(root)
            (root / 'new.txt').write_text('inherits private parent')
            results = json.loads(powershell("""
                @($root, (Join-Path $root 'existing.txt'), (Join-Path $root 'new.txt')) | ForEach-Object {
                    $acl=Get-Acl -LiteralPath $_
                    [pscustomobject]@{
                        protected=$acl.AreAccessRulesProtected
                        identities=@($acl.Access | ForEach-Object {
                            $_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value
                        })
                    }
                } | ConvertTo-Json -Depth 4 -Compress
            """))
            allowed = {windows_identity(), 'S-1-5-18', 'S-1-5-32-544'}
            self.assertEqual(len(results), 3)
            for row in results:
                self.assertEqual(set(row['identities']), allowed)
            for path in (root, existing, root / 'new.txt'):
                self.assertIn(windows_owner(path), allowed)
            self.assertTrue(results[0]['protected'])
            self.assertTrue(results[1]['protected'])
