"""Parse target scripts; execute only extracted completion/cleanup with mocked file commands."""
import base64
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('powershell'), 'Windows PowerShell is required for script checks')
class ScriptTests(unittest.TestCase):
    def test_effective_firewall_rejects_broad_rules_any_ports_ranges_and_disabled_profiles(self):
        quoted = str(ROOT/'scripts/prepare_pc.ps1').replace("'", "''")
        output = self.powershell(r"""
$ErrorActionPreference='Stop'; $tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__', [Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
$fn=@($ast.FindAll({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Assert-RestrictedFirewall'},$true))[0]
. ([scriptblock]::Create($fn.Extent.Text))
function Get-NetFirewallProfile { param($PolicyStore)
    if ($PolicyStore -ne 'ActiveStore') { throw 'Must inspect effective policy' }
    1..3 | ForEach-Object { [pscustomobject]@{Enabled=$script:enabled; DefaultInboundAction=$script:defaultAction} }
}
function Get-NetFirewallRule { param($PolicyStore,$Enabled,$Direction,$Action)
    if ($PolicyStore -ne 'ActiveStore') { throw 'Must include GPO' }
    [pscustomobject]@{Name='fixture-rule'}
}
function Get-NetFirewallPortFilter { param([Parameter(ValueFromPipeline)]$Rule) process { [pscustomobject]@{Protocol=$script:protocol; LocalPort=$script:ports} } }
function Get-NetFirewallApplicationFilter { param([Parameter(ValueFromPipeline)]$Rule) process { [pscustomobject]@{Program=$script:program} } }
function Get-NetFirewallServiceFilter { param([Parameter(ValueFromPipeline)]$Rule) process { [pscustomobject]@{Service='Any'} } }
function Get-NetFirewallAddressFilter { param([Parameter(ValueFromPipeline)]$Rule) process { [pscustomobject]@{RemoteAddress=$script:remote} } }
$cases=@(
 @('TCP','22','192.168.0.2','Any','True','Block',$true),
 @('TCP','22','Any','Any','True','Block',$false),
 @('TCP','Any','LocalSubnet','Any','True','Block',$false),
 @('TCP','20-30','Any','Any','True','Block',$false),
 @('Any','Any','Any','Any','True','Block',$false),
 @('TCP','2222','Any','Any','True','Block',$true),
 @('UDP','22','Any','Any','True','Block',$true),
 @('TCP','Any','Any','C:\OtherService.exe','True','Block',$true),
 @('TCP','22','192.168.0.2/32','Any','True','Block',$true),
 @('TCP','22','192.168.0.0/24','Any','True','Block',$false),
 @('TCP','22','192.168.0.2','Any','False','Block',$false),
 @('TCP','22','192.168.0.2','Any','True','Allow',$false)
)
foreach ($case in $cases) {
    $script:protocol,$script:ports,$script:remote,$script:program,$script:enabled,$script:defaultAction,$expected=$case
    $actual=$true
    try { Assert-RestrictedFirewall '192.168.0.2' } catch { $actual=$false }
    if ($actual -ne $expected) { throw ('Firewall result differs: '+($case -join ',')) }
}
'effective firewall cases passed: 12'
""".replace('__PATH__', quoted))
        self.assertIn('effective firewall cases passed: 12', output)

    def test_sshd_effective_policy_rejects_password_extra_users_and_forwarding(self):
        quoted = str(ROOT/'scripts/prepare_pc.ps1').replace("'", "''")
        output = self.powershell(r"""
$ErrorActionPreference='Stop'; $tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__', [Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
$fn=@($ast.FindAll({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Assert-SshPolicy'},$true))[0]
. ([scriptblock]::Create($fn.Extent.Text))
$valid=@('port 22','pubkeyauthentication yes','passwordauthentication no','authenticationmethods publickey',
'allowusers installone','authorizedkeysfile __PROGRAMDATA__/ssh/installone_authorized_keys',
'allowtcpforwarding no','allowagentforwarding no','permittunnel no')
Assert-SshPolicy $valid 'InstallONE'
foreach ($changed in @('passwordauthentication yes','allowusers installone other','port 2222','authenticationmethods any','allowtcpforwarding yes','authorizedkeysfile .ssh/authorized_keys')) {
    $key=($changed -split ' ')[0]
    $invalid=@($valid | Where-Object { -not $_.StartsWith($key+' ') }) + $changed
    $rejected=$false
    try { Assert-SshPolicy $invalid 'installone' } catch { $rejected=$true }
    if (-not $rejected) { throw ('Unsafe policy accepted: '+$changed) }
}
'effective ssh policies passed: 7'
""".replace('__PATH__', quoted))
        self.assertIn('effective ssh policies passed: 7', output)

    def powershell(self, code):
        code = "$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); $OutputEncoding=[Console]::OutputEncoding\n" + code
        result = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-EncodedCommand',
                                 base64.b64encode(code.encode('utf-16le')).decode()],
                                capture_output=True, timeout=15,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8'))
        self.assertEqual(result.stderr.decode('utf-8'), '')
        return result.stdout.decode('utf-8').splitlines()

    def test_all_target_scripts_parse_without_execution(self):
        for path in (ROOT/'scripts').glob('*.ps1'):
            with self.subTest(script=path.name):
                quoted = str(path).replace("'", "''")
                self.powershell(f"""
$tokens=$null; $parseErrors=$null
[void][Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('{quoted}', [Text.Encoding]::UTF8), [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count) {{ throw 'PowerShell syntax error' }}
""")

    def test_setup_consent_reprompts_and_cancels_before_mutation(self):
        path = str(ROOT/'scripts/prepare_pc.ps1').replace("'", "''")
        for answers, cancelled in ((['YES'], False), (['yes'], False), ([' Yes '], False),
                                   (['', 'maybe', 'y', 'yes'], False), (['NO'], True),
                                   (['no'], True), ([' No '], True), (['wrong', 'no'], True)):
            with self.subTest(answers=answers):
                code = r'''
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__', [Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
$task=@($ast.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.TryStatementAst] })[0]
$loop=@($task.Body.Statements | Where-Object { $_ -is [Management.Automation.Language.WhileStatementAst] })
if ($errors.Count -or $loop.Count -ne 1) { throw 'Consent loop not found' }
$stamp=@($task.Body.Statements | Where-Object { $_.Extent.Text.StartsWith('$stamp =') })[0]
if ($loop[0].Extent.EndOffset -ge $stamp.Extent.StartOffset) { throw 'Consent must precede settings changes' }
$script:answers=[Collections.Generic.Queue[string]]::new()
foreach ($a in (ConvertFrom-Json '__ANSWERS__')) { $script:answers.Enqueue([string]$a) }
function Read-Host {
    if (-not $script:answers.Count) { throw 'Unexpected extra prompt' }
    Write-Output $script:answers.Dequeue()
}
function Write-Host { }
Invoke-Expression $loop[0].Extent.Text
if ($script:answers.Count) { throw 'Invalid input was incorrectly accepted' }
Write-Output 'approved'
'''.replace('__PATH__', path).replace('__ANSWERS__', json.dumps(answers))
                completed = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-EncodedCommand',
                    base64.b64encode(code.encode('utf-16le')).decode()], capture_output=True, timeout=15,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                self.assertEqual(completed.returncode, 2 if cancelled else 0, completed.stderr.decode(errors='replace'))
                self.assertEqual(completed.stdout.strip(), b'' if cancelled else b'approved')

    def test_actual_python_start_process_arguments_disable_reboot(self):
        quoted = str(ROOT/'scripts/python_task.ps1').replace("'", "''")
        for scope, all_users in (('machine', 1), ('remote_user', 0)):
            with self.subTest(scope=scope):
                output = self.powershell(r"""
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__', [Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
$task=@($ast.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.TryStatementAst] })[0]
$install=@($task.Body.Statements | Where-Object { $_.Extent.Text.StartsWith('if (-not $reused)') })[0]
$statements=@($install.Clauses[0].Item2.Statements)
$start=@($statements | Where-Object { $_.Extent.Text.StartsWith('$allUsers =') })[0]
$end=@($statements | Where-Object { $_.Extent.Text.StartsWith('$process = Start-Process') })[0]
if (-not $start -or -not $end -or $errors.Count) { throw 'Installer invocation not found' }
function Start-Process { param($FilePath,$ArgumentList,[switch]$PassThru,$WindowStyle)
    $script:captured=@{file=$FilePath; arguments=$ArgumentList; hidden=($WindowStyle -eq 'Hidden'); passThru=[bool]$PassThru}
}
$config=[pscustomobject]@{scope='__SCOPE__'}; $target='C:\Program Files\InstallONE\Python314'; $installer='fixture-installer.exe'
$block=($statements | Where-Object { $_.Extent.StartOffset -ge $start.Extent.StartOffset -and $_.Extent.EndOffset -le $end.Extent.EndOffset } | ForEach-Object { $_.Extent.Text }) -join [Environment]::NewLine
& ([scriptblock]::Create($block))
$script:captured | ConvertTo-Json -Compress
""".replace('__PATH__', quoted).replace('__SCOPE__', scope))
                result = json.loads(output[-1])
                self.assertRegex(result['arguments'], r'(?i)(?:^|\s)/norestart(?:\s|$)')
                self.assertIn('/quiet', result['arguments'])
                self.assertIn(f'InstallAllUsers={all_users}', result['arguments'])
                self.assertIn('TargetDir="C:\\Program Files\\InstallONE\\Python314"', result['arguments'])
                self.assertEqual(result['file'], 'fixture-installer.exe')
                self.assertTrue(result['hidden'] and result['passThru'])

    def test_python_exit_codes_preserve_reboot_marker_but_clean_finished_installer(self):
        quoted = str(ROOT/'scripts/python_task.ps1').replace("'", "''")
        for exit_code in (0, 3010, 1603):
            with self.subTest(exit_code=exit_code):
                code = """
$ErrorActionPreference='Stop'
$tokens=$null; $parseErrors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__', [Text.Encoding]::UTF8), [ref]$tokens, [ref]$parseErrors)
$task=@($ast.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.TryStatementAst] })[0]
$install=@($task.Body.Statements | Where-Object { $_.Extent.Text.StartsWith('if (-not $reused)') })[0]
$statements=@($install.Clauses[0].Item2.Statements)
$wait=@($statements | Where-Object { $_.Extent.Text -eq '$process.WaitForExit()' })[0]
if (-not $wait -or $parseErrors.Count) { throw 'Completion block not found' }
$newline=[Environment]::NewLine
$completion=($statements | Where-Object { $_.Extent.StartOffset -gt $wait.Extent.EndOffset } | ForEach-Object { $_.Extent.Text }) -join $newline
$cleanup=($task.Finally.Statements | ForEach-Object { $_.Extent.Text }) -join $newline
function Send-Result($status) { 'status:' + $status }
function Test-Path { param($LiteralPath) return $true }
function Remove-Item { param($LiteralPath, [switch]$Force, $ErrorAction) 'removed:' + $LiteralPath }
$process=[pscustomobject]@{ExitCode=__EXIT__; HasExited=$true}
$rebootRequired=$false; $markerOwned=$true; $marker='marker'; $installer='installer'; $held=$false; $mutex=$null
& ([scriptblock]::Create('try {' + $newline + $completion + $newline + "'normal'" + $newline + "} catch { Send-Result 'install_failed' } finally {" + $newline + $cleanup + $newline + '}'))
"""
                output = self.powershell(code.replace('__PATH__', quoted).replace('__EXIT__', str(exit_code)))
                self.assertIn('removed:installer', output)
                if exit_code == 3010:
                    self.assertIn('status:reboot_required', output)
                    self.assertNotIn('removed:marker', output)
                    self.assertNotIn('normal', output)
                else:
                    self.assertIn('removed:marker', output)
                    self.assertIn('normal' if exit_code == 0 else 'status:install_failed', output)

    def test_winget_scope_requires_matching_product_code_hive_and_version(self):
        quoted = str(ROOT/'scripts/winget_task.ps1').replace("'", "''")
        output = self.powershell(r"""
$ErrorActionPreference='Stop'; $tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__', [Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
$fn=@($ast.FindAll({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Test-InstalledScope'},$true))[0]
if (-not $fn) { throw 'Scope verification function missing' }
. ([scriptblock]::Create($fn.Extent.Text))
function Get-ItemProperty { param($LiteralPath,$ErrorAction)
    if ($LiteralPath -eq $script:installedPath) { [pscustomobject]@{DisplayVersion=$script:installedVersion} }
}
$package=New-Object psobject
$package | Add-Member ScriptMethod GetPackageVersionInfo { param($version) [pscustomobject]@{Id='Git.Git';ProductCodes=$script:codes} }
$machine='Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Git_is1'
$user='Registry::HKEY_CURRENT_USER\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Git_is1'
$cases=@(
    @('machine',$machine,'2.49.0','Git_is1',$true),
    @('machine',$user,'2.49.0','Git_is1',$false),
    @('remote_user',$user,'2.49.0','Git_is1',$true),
    @('remote_user',$machine,'2.49.0','Git_is1',$false),
    @('machine',$machine,'2.48.0','Git_is1',$false),
    @('machine',$machine,'2.49.0','',$false),
    @('machine',$machine,'2.49.0','..\Git_is1',$false)
)
foreach ($case in $cases) {
    $config=[pscustomobject]@{scope=$case[0];version='2.49.0';package_id='Git.Git'}
    $script:installedPath=$case[1]; $script:installedVersion=$case[2]; $script:codes=@($case[3])
    $actual=Test-InstalledScope $package
    if ($actual -isnot [bool] -or $actual -ne $case[4]) { throw ('Unexpected scope result: ' + ($case -join ',')) }
}
'scope cases passed: 7'
""".replace('__PATH__', quoted))
        self.assertIn('scope cases passed: 7', output)

    def test_winget_install_invocation_pins_id_version_scope_and_safety_flags(self):
        quoted = str(ROOT/'scripts/winget_task.ps1').replace("'", "''")
        for scope, expected in (('machine', 'System'), ('remote_user', 'User')):
            with self.subTest(scope=scope):
                output = self.powershell(r"""
$ErrorActionPreference='Stop'; $tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__', [Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
$task=@($ast.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.TryStatementAst] })[0]
$statements=@($task.Body.Statements | Where-Object { $_.Extent.Text.StartsWith('$scope = if') -or $_.Extent.Text.StartsWith('$result = Install-WinGetPackage') })
if ($statements.Count -ne 2) { throw 'Installation invocation not found' }
function Install-WinGetPackage { param($Id,$MatchOption,$Source,$Version,$Scope,$Mode,[switch]$AcceptSourceAgreements,[switch]$AcceptPackageAgreements)
    $script:captured=@{id=$Id;match=$MatchOption;source=$Source;version=$Version;scope=$Scope;mode=$Mode;sourceAgreement=[bool]$AcceptSourceAgreements;packageAgreement=[bool]$AcceptPackageAgreements;extra=@($args)}
}
$config=[pscustomobject]@{package_id='Git.Git';version='2.49.0';scope='__SCOPE__'}
& ([scriptblock]::Create(($statements | ForEach-Object {$_.Extent.Text}) -join [Environment]::NewLine))
$script:captured | ConvertTo-Json -Compress
""".replace('__PATH__', quoted).replace('__SCOPE__', scope))
                self.assertEqual(json.loads(output[-1]), dict(id='Git.Git', match='Equals', source='winget', version='2.49.0',
                    scope=expected, mode='Silent', sourceAgreement=True, packageAgreement=True, extra=[]))

    def test_pc_setup_does_not_claim_ready_when_windows_requests_restart(self):
        quoted = str(ROOT/'scripts/prepare_pc.ps1').replace("'", "''")
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        output = self.powershell(r"""
$ErrorActionPreference='Stop'; $tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__', [Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
$condition=@($ast.FindAll({param($node) $node -is [Management.Automation.Language.IfStatementAst] -and $node.Extent.Text.StartsWith('if (Get-Service sshd')},$true))[0]
if (-not $condition.ElseClause) { throw 'Setup capability block missing' }
function Add-WindowsCapability { [pscustomobject]@{RestartNeeded=$true} }
function Test-Path { return $false }
function Set-PrivateAcl { }
function Get-NetFirewallRule { }
function Disable-NetFirewallRule { }
function New-NetFirewallRule { }
$setup=@{controller_ip='192.0.2.1'}; $stamp='__TEMP__/stamp.json'; $folder='__TEMP__/ssh'
$stopped=$false
try { & ([scriptblock]::Create(($condition.ElseClause.Statements | ForEach-Object {$_.Extent.Text}) -join [Environment]::NewLine)) }
catch { if ($_.Exception.Message -notmatch '재부팅') { throw }; $stopped=$true }
if (-not [IO.File]::Exists($stamp) -or (Get-Content -LiteralPath $stamp -Raw | ConvertFrom-Json).controller_ip -ne '192.0.2.1') { throw 'Setup failed before the restart check' }
if (-not $stopped) { throw 'Restart requirement was silently discarded' }
'restart requires review'
""".replace('__PATH__', quoted).replace('__TEMP__', temporary.replace("'", "''")))
        self.assertIn('restart requires review', output)
