"""Parse target scripts; execute only extracted completion/cleanup with mocked file commands."""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('powershell'), 'Windows PowerShell is required for script checks')
class ScriptTests(unittest.TestCase):
    def test_cli_scope_requires_builtin_identity_version_and_requested_hive(self):
        path = str(ROOT/'scripts/winget_task.ps1').replace("'", "''")
        output = self.powershell(r'''
$ErrorActionPreference='Stop'; $tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__'),[ref]$tokens,[ref]$errors)
$fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Test-InstalledScope'},$true)
. ([scriptblock]::Create($fn.Extent.Text))
$cliMode=$true
function Get-ItemProperty { param($LiteralPath,$ErrorAction)
    if ($LiteralPath -ceq $script:path) { $script:entry }
}
foreach($case in @(@('Microsoft.VisualStudioCode','1.148.0','{EA457B21-F73E-494C-ACAB-524FDE069978}_is1'),
    @('ArduinoSA.IDE.stable','2.3.11','459fc68c-eb53-59f8-8957-9913bc627af3'),
    @('EclipseFoundation.Eclipse.Java','2026-09','EclipseFoundation.Eclipse.Java_Microsoft.Winget.Source_8wekyb3d8bbwe'))) {
    $config=[pscustomobject]@{package_id=$case[0];version=$case[1];scope='machine'}
    $script:path='Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\'+$case[2]
    $script:entry=[pscustomobject]@{DisplayVersion=$case[1];WinGetPackageIdentifier=$case[0];WinGetSourceIdentifier='Microsoft.Winget.Source_8wekyb3d8bbwe';WinGetInstallerType='portable'}
    if (-not (Test-InstalledScope $null)) { throw 'Built-in scope evidence rejected' }
    $config.scope='remote_user'
    if (Test-InstalledScope $null) { throw 'Wrong scope accepted' }
    $config.scope='machine'; $script:entry.DisplayVersion='0.0.0'
    if (Test-InstalledScope $null) { throw 'Wrong version accepted' }
}
'CLI scope checks passed'
'''.replace('__PATH__', path))
        self.assertIn('CLI scope checks passed', output)

    def test_winget_cli_preserves_inventory_scope_install_and_restart_boundaries(self):
        for scenario, status, installs, marker in (
                ('new', 'installed', 1, False), ('reused', 'reused', 0, False),
                ('empty-sources', 'installed', 1, False), ('missing-sources', 'unknown', 0, False),
                ('malformed-packages', 'unknown', 0, False),
                ('marker-completed', 'verified', 0, False), ('marker-missing', 'missing', 0, False),
                ('marker-after-reboot', 'verified', 0, False), ('marker-reboot-finished', 'verified', 0, False),
                ('marker-legacy', 'busy', 0, True), ('marker-reboot', 'busy', 0, True),
                ('marker-owner', 'busy', 0, True), ('marker-child', 'busy', 0, True),
                ('marker-installer', 'busy', 0, True), ('marker-process-error', 'busy', 0, True),
                ('marker-other-package', 'busy', 0, True), ('marker-readiness', 'busy', 0, True),
                ('marker-inventory-error', 'unknown', 0, True),
                ('marker-invalid-receipt', 'busy', 0, True), ('marker-wrong-version', 'invalid', 0, False),
                ('marker-extracted', 'busy', 0, True), ('marker-unrelated', 'verified', 0, False),
                ('wrong-version', 'invalid', 0, False), ('wrong-scope', 'reused', 0, False),
                ('duplicate', 'invalid', 0, False), ('wrong-source', 'unknown', 0, False),
                ('inventory-error', 'unknown', 0, False), ('install-error', 'unknown', 1, True),
                ('restart', 'reboot_required', 1, True)):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as root:
                quote = lambda value: "'" + str(value).replace("'", "''") + "'"
                code = "& ([scriptblock]::Create([IO.File]::ReadAllText(" + quote(ROOT/'tests/winget_cli_fixture.ps1') + "))) -TaskPath " + quote(ROOT/'scripts/winget_task.ps1') + " -Root " + quote(root) + " -Scenario " + quote(scenario)
                result = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-EncodedCommand',
                    base64.b64encode(code.encode('utf-16le')).decode()], capture_output=True, timeout=15,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
                payload, effects = map(json.loads, result.stdout.decode('utf-8').splitlines())
                self.assertEqual(payload['status'], status)
                self.assertEqual(effects, dict(installs=installs, marker=marker, inventoryFiles=0))
                if status in ('installed', 'reused'):
                    self.assertIs(payload['scope_verified'], scenario != 'wrong-scope')
                if status == 'busy':
                    expected = ('installer_running' if scenario in ('marker-owner', 'marker-child', 'marker-installer', 'marker-extracted')
                                else 'reboot_required' if scenario == 'marker-reboot'
                                else 'recheck_required' if scenario == 'marker-readiness' else 'marker_unverified')
                    self.assertEqual(payload['reason'], expected)
                if scenario in ('install-error', 'restart'):
                    receipt = json.loads((Path(root)/'InstallONE/winget.active.json').read_text(encoding='utf-8-sig'))
                    self.assertIs(receipt['completed'], True)
                    self.assertIs(receipt['reboot_required'], scenario == 'restart')

    def test_winget_inventory_failure_keeps_version_without_claiming_scope_check(self):
        path = str(ROOT/'scripts/winget_task.ps1').replace("'", "''")
        for phase, versions, status, reason in (
                ('before', ['21.0.13.10002'], 'invalid', 'version_mismatch'),
                ('after', ['21.0.13.10002'], 'verification_failed', 'version_mismatch'),
                ('after', [], 'verification_failed', 'inventory_missing'),
                ('after', ['21.0.13.102'] * 2, 'verification_failed', 'inventory_ambiguous'),
                ('after', ['21.0.13.102'], 'installed', '')):
            with self.subTest(phase=phase, versions=versions):
                output = self.powershell(r'''
$ErrorActionPreference='Stop'; $tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__', [Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
$fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Send-Result'},$true)
. ([scriptblock]::Create($fn.Extent.Text))
$fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Test-InstalledVersion'},$true)
. ([scriptblock]::Create($fn.Extent.Text))
$task=@($ast.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.TryStatementAst] })[0]
if ('__PHASE__' -eq 'before') {
    $statements=@($task.Body.Statements | Where-Object { $_.Extent.Text.StartsWith('if ($installed.Count -gt 0)') })
    if ($statements.Count -ne 1) { throw 'Preflight branch missing' }
} else { $statements=@($task.Body.Statements | Select-Object -Last 4) }
$actualUuid='fixture'; $config=[pscustomobject]@{package_id='EclipseAdoptium.Temurin.21.JDK';version='21.0.13.102';scope='machine';action='probe'}
$versions=ConvertFrom-Json '__VERSIONS__'
$installed=@($versions | ForEach-Object { [pscustomobject]@{InstalledVersion=$_} })
function Test-InstalledScope { param($package)
    if ($package.InstalledVersion -ne $config.version) { throw 'Scope check ran before exact version check' }
    return $false
}
& ([scriptblock]::Create(($statements | ForEach-Object {$_.Extent.Text}) -join [Environment]::NewLine))
'''.replace('__PATH__', path).replace('__PHASE__', phase).replace('__VERSIONS__', json.dumps(versions)))
                result = json.loads(output[-1])
                self.assertEqual(result['status'], status)
                self.assertEqual(result.get('reason', ''), reason)
                self.assertEqual(result['version'], versions[0] if len(versions) == 1 else '')
                if reason:
                    self.assertNotIn('scope_verified', result)
                else:
                    self.assertIs(result['scope_verified'], False)

    def test_winget_calls_support_old_and_new_agreement_parameters(self):
        path = str(ROOT/'scripts/winget_task.ps1').replace("'", "''")
        for modern in (False, True):
            with self.subTest(modern=modern):
                output = self.powershell(r'''
$ErrorActionPreference='Stop'; $tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__', [Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
$fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Get-AgreementOptions'},$true)
. ([scriptblock]::Create($fn.Extent.Text))
function Find-WinGetPackage { [CmdletBinding()] param($Query,$Id,$MatchOption,$Source,$Count __SOURCE__) return $PSBoundParameters }
function Get-WinGetPackage { [CmdletBinding()] param($Id,$MatchOption,$Source __SOURCE__) return $PSBoundParameters }
function Install-WinGetPackage { [CmdletBinding()] param($Id,$MatchOption,$Source,$Version,$Scope,$Mode __INSTALL__) return $PSBoundParameters }
$config=[pscustomobject]@{query='Git.Git'; package_id='Git.Git'; version='2.49.0'}
$scope='System'
$agreements=Get-AgreementOptions 'Find-WinGetPackage'
$getAgreements=Get-AgreementOptions 'Get-WinGetPackage'
$installAgreements=Get-AgreementOptions 'Install-WinGetPackage'
$commands=@($ast.FindAll({param($node) $node -is [Management.Automation.Language.CommandAst] -and $node.GetCommandName() -in @('Find-WinGetPackage','Get-WinGetPackage','Install-WinGetPackage')},$true))
if ($commands.Count -ne 4) { throw 'Expected all production package calls' }
foreach ($command in $commands) {
    $bound=& ([scriptblock]::Create($command.Extent.Text))
    if ($bound.Source -ne 'winget') { throw 'Wrong source' }
    if ([bool]$bound.AcceptSourceAgreements -ne __MODERN__) { throw 'Source agreement not passed correctly' }
    if ($command.GetCommandName() -eq 'Find-WinGetPackage' -and $bound.Query) {
        if ($bound.Query -ne 'Git.Git' -or $bound.Count -ne 20) { throw 'Wrong search' }
    } else {
        if ($bound.Id -ne 'Git.Git' -or $bound.MatchOption -ne 'Equals') { throw 'Not exact package' }
    }
    if ($command.GetCommandName() -eq 'Install-WinGetPackage') {
        if ($bound.Version -ne '2.49.0' -or $bound.Scope -ne 'System' -or $bound.Mode -ne 'Silent') { throw 'Wrong install' }
        if ([bool]$bound.AcceptPackageAgreements -ne __MODERN__) { throw 'Package agreement not passed correctly' }
    }
}
'package calls passed'
'''.replace('__PATH__', path)
                    .replace('__SOURCE__', ',[switch]$AcceptSourceAgreements' if modern else '')
                    .replace('__INSTALL__', ',[switch]$AcceptSourceAgreements,[switch]$AcceptPackageAgreements' if modern else '')
                    .replace('__MODERN__', '$true' if modern else '$false'))
                self.assertIn('package calls passed', output)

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
function Get-NetFirewallRule { param($PolicyStore,$Enabled,$Direction,$Action,[switch]$TracePolicyStore)
    if ($PolicyStore -ne 'ActiveStore') { throw 'Must include GPO' }
    if (-not $TracePolicyStore) { throw 'Rule source must be traced' }
    [pscustomobject]@{Name=$script:ruleName;PolicyStoreSourceType=$script:sourceType;PolicyStoreSource=$script:sourceStore}
}
function Get-NetFirewallPortFilter { param([Parameter(ValueFromPipeline)]$Rule) process { [pscustomobject]@{Protocol=$script:protocol; LocalPort=$script:ports} } }
function Get-NetFirewallApplicationFilter { param([Parameter(ValueFromPipeline)]$Rule) process { [pscustomobject]@{Program=$script:program;Package=$script:package} } }
function Get-NetFirewallServiceFilter { param([Parameter(ValueFromPipeline)]$Rule) process { [pscustomobject]@{Service=$script:service} } }
function Get-NetFirewallAddressFilter { param([Parameter(ValueFromPipeline)]$Rule) process { [pscustomobject]@{RemoteAddress=$script:remote} } }
$script:ruleName='fixture-rule'; $script:sourceType='GroupPolicy'; $script:sourceStore='fixture-gpo'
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
    $script:package='Any'; $script:service='Any'
    $script:protocol,$script:ports,$script:remote,$script:program,$script:enabled,$script:defaultAction,$expected=$case
    $actual=$true
    try { Assert-RestrictedFirewall '192.168.0.2' } catch { $actual=$false }
    if ($actual -ne $expected) { throw ('Firewall result differs: '+($case -join ',')) }
}
$script:protocol='Any'; $script:ports='Any'; $script:remote='Any'; $script:program='Any'; $script:enabled='True'; $script:defaultAction='Block'
$packageCases=@(
 @('S-1-15-2-1310292540-1029022339-4008023048-2190398717-53961996-4257829345-603366646','Any',$true),
 @('Any','Any',$false), @('','Any',$false), @($null,'Any',$false),
 @('unknown','Any',$false), @('S-1-15-2-1','Any',$false),
 @('Any','OtherService',$true), @('Any','sshd',$false)
)
foreach ($case in $packageCases) {
    $script:package,$script:service,$expected=$case
    $actual=$true
    try { Assert-RestrictedFirewall '192.168.0.2' } catch { $actual=$false }
    if ($actual -ne $expected) { throw ('Package firewall result differs: '+($case -join ',')) }
}
$script:package=''; $script:service='Any'
$script:ruleName='Microsoft.AAD.BrokerPlugin_cw5n1h2txyewyS-1-5-18-In-Allow-ServerCapability'
$script:registryReads=0
function Get-Item { param($LiteralPath,$ErrorAction)
    if ($LiteralPath -cne 'Registry::HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules') { throw 'Unexpected registry path' }
    $script:registryReads++
    if ($script:registryFailure) { throw 'Registry unreadable' }
    $key=New-Object psobject
    $key | Add-Member ScriptMethod GetValue { param($name,$default,$options)
        if ($name -cne $script:ruleName) { throw 'Rule ID lookup must be exact' }
        if ($options -ne [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames) { throw 'Registry value was expanded' }
        return $script:rawRule
    }
    $key | Add-Member ScriptMethod Dispose { }
    return $key
}
$pfn='PFN=Microsoft.AAD.BrokerPlugin_cw5n1h2txyewy'
$prefix='v2.33|Action=Allow|Active=TRUE|Dir=In|'
$familyCases=@(
 @('Local','PersistentStore',($prefix+$pfn+'|LUOwn=S-1-5-18|'),$false,$true),
 @('Local','PersistentStore',($prefix+'Name=AAD.BrokerPlugin|'),$false,$false),
 @('Local','PersistentStore',($prefix+'PFN=|'),$false,$false),
 @('Local','PersistentStore',($prefix+'PFN=Any|'),$false,$false),
 @('Local','PersistentStore',($prefix+'PFN=Unknown|'),$false,$false),
 @('Local','PersistentStore',($prefix+'PFN=*_cw5n1h2txyewy|'),$false,$false),
 @('Local','PersistentStore',($prefix+$pfn+'|PFN=Any|'),$false,$false),
 @('Local','PersistentStore',($prefix+'Name='+$pfn+'|'),$false,$false),
 @('Local','PersistentStore',($prefix+$pfn+'||'),$false,$false),
 @('Local','PersistentStore',$null,$false,$false),
 @('Local','PersistentStore',($prefix+$pfn+'|'),$true,$false),
 @('GroupPolicy','fixture-gpo',($prefix+$pfn+'|'),$false,$false),
 @('Dynamic','PersistentStore',($prefix+$pfn+'|'),$false,$false),
 @('Local','OtherStore',($prefix+$pfn+'|'),$false,$false)
)
foreach ($case in $familyCases) {
    $script:sourceType,$script:sourceStore,$script:rawRule,$script:registryFailure,$expected=$case
    $before=$script:registryReads; $actual=$true
    try { Assert-RestrictedFirewall '192.168.0.2' } catch { $actual=$false }
    if ($actual -ne $expected) { throw ('Package-family firewall result differs: '+($case -join ',')) }
    if (($script:sourceType -ne 'Local' -or $script:sourceStore -ne 'PersistentStore') -and $script:registryReads -ne $before) { throw 'A different policy source used a local rule shadow' }
}
'effective firewall cases passed: 34'
""".replace('__PATH__', quoted))
        self.assertIn('effective firewall cases passed: 34', output)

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
        # A pwsh parent otherwise passes incompatible modules through Python to Windows PowerShell.
        result = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-EncodedCommand',
                                 base64.b64encode(code.encode('utf-16le')).decode()],
                                capture_output=True, timeout=15,
                                env={key: value for key, value in os.environ.items() if key.upper() != 'PSMODULEPATH'},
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

    def test_launch_path_preserves_other_entries_and_moves_python_ahead_of_aliases(self):
        path = str(ROOT/'scripts/launch_tools.ps1').replace("'", "''")
        output = self.powershell(r'''
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__',[Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
$fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Merge-LaunchPath'},$true)
. ([scriptblock]::Create($fn.Extent.Text))
$old='%SystemRoot%\System32;C:\Users\student\AppData\Local\Microsoft\WindowsApps;C:\Program Files\InstallONE\Python314\;C:\Other Tool\bin'
$paths=@('C:\Program Files\InstallONE\Python314','C:\Program Files\InstallONE\Python314\Scripts')
$expected=($paths -join ';')+';%SystemRoot%\System32;C:\Users\student\AppData\Local\Microsoft\WindowsApps;C:\Other Tool\bin'
$actual=Merge-LaunchPath $old $paths
if ($actual -cne $expected -or (Merge-LaunchPath $actual $paths) -cne $actual) { throw 'PATH lost entries, kept duplicates or was not idempotent.' }
if ((Merge-LaunchPath '' $paths) -cne ($paths -join ';')) { throw 'Empty PATH produced an empty search entry.' }
'path merge passed'
'''.replace('__PATH__', path))
        self.assertIn('path merge passed', output)

    def test_launch_targets_use_verified_locations_and_refuse_missing_commands(self):
        path = str(ROOT/'scripts/winget_task.ps1').replace("'", "''")
        output = self.powershell(r'''
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__',[Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
$fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Set-ProgramAccess'},$true)
. ([scriptblock]::Create($fn.Extent.Text))
function Set-ApplicationAccess($Links,$Paths) { $script:target=$Links[0].target; $script:commandPath=$Paths[0] }
function Test-Path { return -not $script:missing }
$cases=@(
  @('Git.Git','git-bash.exe','cmd'),
  @('Microsoft.VisualStudioCode','Code.exe','bin'),
  @('EclipseFoundation.Eclipse.Java','eclipse\eclipse.exe','eclipse'),
  @('ArduinoSA.IDE.stable','Arduino IDE.exe',''))
foreach ($case in $cases) {
    $config=[pscustomobject]@{package_id=$case[0];scope='machine';action='install'}
    $script:installedEntry=[pscustomobject]@{InstallLocation='C:\Fixture Program';WinGetInstallerType='portable'}
    Set-ProgramAccess
    $expected=if ($case[2]) { Join-Path 'C:\Fixture Program' $case[2] } else { 'C:\Fixture Program' }
    if ($script:target -ne (Join-Path 'C:\Fixture Program' $case[1]) -or $script:commandPath -ne $expected) { throw 'Wrong launch path.' }
    $script:missing=$true; $rejected=$false
    try { Set-ProgramAccess } catch { $rejected=$true }
    if (-not $rejected) { throw 'Missing command was accepted.' }
    $script:missing=$false
}
'launch targets passed'
'''.replace('__PATH__', path))
        self.assertIn('launch targets passed', output)

    def test_start_menu_shortcut_is_idempotent_and_preserves_existing_commands(self):
        path = str(ROOT/'scripts/launch_tools.ps1').replace("'", "''")
        with tempfile.TemporaryDirectory(prefix='InstallONE shortcut ') as folder:
            code = r'''
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__', [Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
foreach ($name in @('Assert-PlainPath','Set-StartMenuShortcut')) {
    $fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true)
    . ([scriptblock]::Create($fn.Extent.Text))
}
$directory=(Get-Item -LiteralPath '__TEMP__').FullName
$fs=New-Object -ComObject Scripting.FileSystemObject
try { $paths=@($directory, $fs.GetFolder($directory).ShortPath) }
finally { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($fs) }
$case=0
foreach ($folder in $paths) {
$case++
$target=Join-Path $folder 'fixture.exe'
$shortcut=Join-Path $folder ('menu\Program'+$case+'.lnk')
[IO.File]::WriteAllText($target, 'not executable')
Set-StartMenuShortcut $target $shortcut
$hash=(Get-FileHash -LiteralPath $shortcut).Hash
Set-StartMenuShortcut $target $shortcut
if ((Get-FileHash -LiteralPath $shortcut).Hash -ne $hash) { throw 'Rewrote an unchanged shortcut' }
$shell=New-Object -ComObject WScript.Shell
$link=$shell.CreateShortcut($shortcut)
if ($link.TargetPath -ne (Join-Path $directory 'fixture.exe') -or $link.WorkingDirectory -ne $directory) { throw 'Wrong shortcut destination' }
$link.Arguments='--unrelated'; $link.Save()
[void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($link)
[void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($shell)
$hash=(Get-FileHash -LiteralPath $shortcut).Hash
$rejected=$false
try { Set-StartMenuShortcut $target $shortcut } catch { $rejected=$true }
if (-not $rejected -or (Get-FileHash -LiteralPath $shortcut).Hash -ne $hash) { throw 'Existing command overwritten' }
$rejected=$false
try { Set-StartMenuShortcut ($target+'.missing') ($shortcut+'.missing.lnk') } catch { $rejected=$true }
if (-not $rejected) { throw 'Missing executable accepted' }
}
'''.replace('__PATH__', path).replace('__TEMP__', folder.replace("'", "''"))
            self.powershell(code)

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
                    env={key: value for key, value in os.environ.items() if key.upper() != 'PSMODULEPATH'},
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

    def test_reviewed_msi_checks_catalog_product_and_registry_before_and_after_install(self):
        quoted = str(ROOT/'scripts/winget_task.ps1').replace("'", "''")
        for phase in ('before', 'after'):
            with self.subTest(phase=phase):
                output = self.powershell(r'''
$ErrorActionPreference='Stop'; $tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__', [Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
foreach ($name in @('Send-Result','Test-InstalledVersion','Test-InstalledScope')) {
    $fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true)
    . ([scriptblock]::Create($fn.Extent.Text))
}
$config=[pscustomobject]@{package_id='EclipseAdoptium.Temurin.21.JDK';version='21.0.13.102';scope='machine';action='probe';
    msi_release=[pscustomobject]@{version='21.0.13.10002';product_code='{EDA66F05-1E77-48BF-96D1-D74358434223}';scope='machine'}}
$actualUuid='fixture'
$package=[pscustomobject]@{InstalledVersion='21.0.13.10002'}
$package | Add-Member ScriptMethod GetPackageVersionInfo { param($version)
    if ($version -cne '21.0.13.102') { throw 'Must query the requested catalog release' }
    [pscustomobject]@{Id=$script:metadataId;ProductCodes=@($script:code)}
}
function Get-ItemProperty { param($LiteralPath,$ErrorAction)
    if ($LiteralPath -ceq $script:path) { [pscustomobject]@{DisplayVersion=$script:version} }
}
$prefix='Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\'
$script:metadataId=$config.package_id; $script:code=$config.msi_release.product_code.ToLowerInvariant()
$script:version='21.0.13.10002'; $script:path=$prefix+$config.msi_release.product_code
if (-not (Test-InstalledVersion $package) -or -not (Test-InstalledScope $package)) { throw 'Reviewed MSI was rejected' }
$package.InstalledVersion='21.0.13.102'
if (-not (Test-InstalledVersion $package)) { throw 'Catalog-normalized inventory rejected' }
$package.InstalledVersion='21.0.13.10003'
if (Test-InstalledVersion $package) { throw 'Unknown version accepted' }
$package.InstalledVersion='21.0.13.10002'
$script:version='21.0.13.102'
if (Test-InstalledScope $package) { throw 'Registry must match the verified MSI version' }
$script:version='21.0.13.10002'; $script:code='{00000000-0000-0000-0000-000000000000}'
if (Test-InstalledScope $package) { throw 'Wrong catalog product accepted' }
$script:code=$config.msi_release.product_code; $script:metadataId='Other.JDK'
if (Test-InstalledScope $package) { throw 'Wrong catalog package accepted' }
$script:metadataId=$config.package_id; $config.scope='remote_user'
if (Test-InstalledScope $package) { throw 'Wrong scope accepted' }
$config.scope='machine'; $script:path=$script:path.Replace('HKEY_LOCAL_MACHINE','HKEY_CURRENT_USER')
if (Test-InstalledScope $package) { throw 'Wrong hive accepted' }
$script:path=$prefix+$config.package_id+'_Microsoft.Winget.Source_8wekyb3d8bbwe'
if (Test-InstalledScope $package) { throw 'Portable fallback accepted for reviewed MSI' }
$script:path=$prefix+$script:code
$task=@($ast.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.TryStatementAst] })[0]
$installed=@($package)
if ('__PHASE__' -eq 'before') {
    $statements=@($task.Body.Statements | Where-Object { $_.Extent.Text.StartsWith('if ($installed.Count -gt 0)') })
} else { $statements=@($task.Body.Statements | Select-Object -Last 4) }
& ([scriptblock]::Create(($statements | ForEach-Object {$_.Extent.Text}) -join [Environment]::NewLine))
'''.replace('__PATH__', quoted).replace('__PHASE__', phase))
                result = json.loads(output[-1])
                self.assertEqual(result['status'], 'verified' if phase == 'before' else 'installed')
                self.assertEqual(result['version'], '21.0.13.10002')
                self.assertEqual(result['product_code'], '{EDA66F05-1E77-48BF-96D1-D74358434223}')
                self.assertIs(result['scope_verified'], True)

    def test_winget_install_invocation_pins_id_version_scope_and_safety_flags(self):
        quoted = str(ROOT/'scripts/winget_task.ps1').replace("'", "''")
        for scope, expected in (('machine', 'System'), ('remote_user', 'User')):
            with self.subTest(scope=scope):
                output = self.powershell(r"""
$ErrorActionPreference='Stop'; $tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__', [Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
$task=@($ast.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.TryStatementAst] })[0]
$fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Get-AgreementOptions'},$true)
. ([scriptblock]::Create($fn.Extent.Text))
$statements=@($task.Body.Statements | Where-Object { $_.Extent.Text.StartsWith('$scope = if') })
$branch=@($task.Body.Statements | Where-Object { $_.Extent.Text.StartsWith('if ($cliMode)') -and $_.Extent.Text.Contains('Install-WinGetPackage') })[0]
$statements+=@($branch.ElseClause.Statements | Where-Object { $_.Extent.Text.StartsWith('$installAgreements =') -or $_.Extent.Text.StartsWith('$result = Install-WinGetPackage') })
if ($statements.Count -ne 3) { throw 'Installation invocation not found' }
function Install-WinGetPackage { param($Id,$MatchOption,$Source,$Version,$Scope,$Mode,[switch]$AcceptSourceAgreements,[switch]$AcceptPackageAgreements)
    $script:captured=@{id=$Id;match=$MatchOption;source=$Source;version=$Version;scope=$Scope;mode=$Mode;sourceAgreement=[bool]$AcceptSourceAgreements;packageAgreement=[bool]$AcceptPackageAgreements;extra=@($args)}
}
$config=[pscustomobject]@{package_id='Git.Git';version='2.49.0';scope='__SCOPE__'}
& ([scriptblock]::Create(($statements | ForEach-Object {$_.Extent.Text}) -join [Environment]::NewLine))
$script:captured | ConvertTo-Json -Compress
""".replace('__PATH__', quoted).replace('__SCOPE__', scope))
                self.assertEqual(json.loads(output[-1]), dict(id='Git.Git', match='Equals', source='winget', version='2.49.0',
                    scope=expected, mode='Silent', sourceAgreement=True, packageAgreement=True, extra=[]))

    def test_winget_manifest_without_product_code_and_portable_scope(self):
        quoted = str(ROOT/'scripts/winget_task.ps1').replace("'", "''")
        output = self.powershell(r'''
$ErrorActionPreference='Stop'; $tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__', [Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
$fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Test-InstalledScope'},$true)
. ([scriptblock]::Create($fn.Extent.Text))
function Get-ItemProperty { param($LiteralPath,$ErrorAction)
    if ($LiteralPath -ceq $script:installedPath) { $script:entry }
}
$package=New-Object psobject
$package | Add-Member ScriptMethod GetPackageVersionInfo { param($version) [pscustomobject]@{Id=$script:metadataId;ProductCodes=@()} }
$prefix='Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\'
$config=[pscustomobject]@{package_id='Git.Git';version='2.56.1';scope='machine'}
$script:metadataId=$config.package_id
$script:installedPath=$prefix+'Git_is1'; $script:entry=[pscustomobject]@{DisplayVersion='2.56.1'}
if (-not (Test-InstalledScope $package)) { throw 'Git manifest fallback failed' }
$config.scope='remote_user'
if (Test-InstalledScope $package) { throw 'Wrong hive accepted' }
$config.scope='machine'; $script:metadataId='Fake.App'
if (Test-InstalledScope $package) { throw 'Wrong metadata accepted' }
$config.package_id='Microsoft.VisualStudioCode'; $script:metadataId=$config.package_id
$config.version='1.148.0'; $script:entry.DisplayVersion='1.148.0'
$script:installedPath=$prefix+'{EA457B21-F73E-494C-ACAB-524FDE069978}_is1'
if (-not (Test-InstalledScope $package)) { throw 'VS Code manifest fallback failed' }
$script:entry.DisplayVersion='1.147.0'
if (Test-InstalledScope $package) { throw 'Wrong version accepted' }
$config.package_id='EclipseFoundation.Eclipse.Java'; $script:metadataId=$config.package_id; $config.version='2026-09'
$script:installedPath=$prefix+$config.package_id+'_Microsoft.Winget.Source_8wekyb3d8bbwe'
$script:entry=[pscustomobject]@{DisplayVersion='2026-09';WinGetPackageIdentifier=$config.package_id;WinGetSourceIdentifier='Microsoft.Winget.Source_8wekyb3d8bbwe';WinGetInstallerType='portable'}
if (-not (Test-InstalledScope $package)) { throw 'Portable inventory failed' }
foreach ($field in @('WinGetPackageIdentifier','WinGetSourceIdentifier','WinGetInstallerType')) {
    $saved=$script:entry.$field; $script:entry.$field='Wrong'
    if (Test-InstalledScope $package) { throw ('Untrusted portable metadata accepted: '+$field) }
    $script:entry.$field=$saved
}
$config.package_id='Fake.App'; $script:metadataId=$config.package_id
if (Test-InstalledScope $package) { throw 'Unknown package matched a default' }
'default scope verification passed'
'''.replace('__PATH__', quoted))
        self.assertIn('default scope verification passed', output)

    def test_pc_setup_does_not_claim_ready_when_windows_requests_restart(self):
        quoted = str(ROOT/'scripts/prepare_pc.ps1').replace("'", "''")
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        output = self.powershell(r"""
$ErrorActionPreference='Stop'; $tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__', [Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
$writer=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Write-PrivateFile'},$true)
. ([scriptblock]::Create($writer.Extent.Text))
$condition=@($ast.FindAll({param($node) $node -is [Management.Automation.Language.IfStatementAst] -and $node.Extent.Text.StartsWith('if (-not (Get-Service sshd')},$true))[0]
if (-not $condition.Clauses.Count) { throw 'Setup capability block missing' }
function Add-WindowsCapability { [pscustomobject]@{RestartNeeded=$true} }
function Write-SetupProgress { }
function Test-Path { return $false }
function Set-PrivateAcl { }
function Get-NetFirewallRule { }
function Disable-NetFirewallRule { }
function New-NetFirewallRule { }
$mode='prepare'; $user='installone'; $setup=@{controller_ip='192.0.2.1'; public_key='fixture'}; $controllers=@($setup); $stamp='__TEMP__/stamp.json'; $folder='__TEMP__/ssh'
$stopped=$false
try { & ([scriptblock]::Create(($condition.Clauses[0].Item2.Statements | ForEach-Object {$_.Extent.Text}) -join [Environment]::NewLine)) }
catch { if ($_.Exception.Message -notmatch '재부팅') { throw }; $stopped=$true }
if ([IO.File]::Exists($stamp)) { throw 'Restart-required setup left a completed registration stamp' }
if (-not $stopped) { throw 'Restart requirement was silently discarded' }
'restart requires review'
""".replace('__PATH__', quoted).replace('__TEMP__', temporary.replace("'", "''")))
        self.assertIn('restart requires review', output)

    def test_controller_union_keeps_existing_access_and_rejects_conflicts(self):
        quoted = str(ROOT/'scripts/prepare_pc.ps1').replace("'", "''")
        key1 = 'ssh-ed25519 ' + base64.b64encode(b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + b'a'*32).decode()
        key2 = 'ssh-ed25519 ' + base64.b64encode(b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + b'b'*32).decode()
        self.assertIn('controller union passed', self.powershell(r"""
$ErrorActionPreference='Stop'; $tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__',[Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw 'Script parse error' }
$fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Get-Controllers'},$true)
. ([scriptblock]::Create($fn.Extent.Text))
$legacy=@{controller_ip='192.168.0.2';public_key='__KEY1__';user='installone'}
$first=@(Get-Controllers $null '192.168.0.2' '__KEY1__' 'installone' 'prepare')
if ($first.Count -ne 1) { throw 'Initial setup broken' }
$repeat=@(Get-Controllers $legacy '192.168.0.2' '__KEY1__' 'installone' 'prepare')
if ($repeat.Count -ne 1) { throw 'Existing matching key no longer works' }
foreach ($mode in @('prepare','add_controller')) {
    $reason=''
    try { Get-Controllers $legacy '192.168.0.2' '__KEY2__' 'installone' $mode | Out-Null } catch { $reason=$_.Exception.Message }
    if ($reason -notmatch '주소는 같지만 연결키가 다릅니다' -or $reason -notmatch '기존 키' -or $reason -notmatch '키 교체') { throw 'Same-address key conflict has no actionable explanation' }
}
if ($legacy.public_key -cne '__KEY1__') { throw 'Conflict changed saved access' }
$union=@(Get-Controllers $legacy '192.168.0.3' '__KEY2__' 'installone' 'add_controller')
if ($union.Count -ne 2 -or $union[0].public_key -cne '__KEY1__' -or $union[0].controller_ip -ne '192.168.0.2') { throw 'Existing controller lost' }
$saved=@{controllers=$union;user='installone'}
$again=@(Get-Controllers $saved '192.168.0.3' '__KEY2__' 'installone' 'add_controller')
if ($again.Count -ne 2) { throw 'Repeated registration duplicated controller' }
$cases=@(
    { Get-Controllers $legacy '192.168.0.3' '__KEY2__' 'installone' 'prepare' },
    { Get-Controllers $null '192.168.0.3' '__KEY2__' 'installone' 'add_controller' },
    { Get-Controllers $legacy '192.168.0.3' '__KEY2__' 'other' 'add_controller' },
    { Get-Controllers $legacy '192.168.0.2' '__KEY2__' 'installone' 'add_controller' },
    { Get-Controllers $legacy '0.0.0.0/0' '__KEY2__' 'installone' 'add_controller' },
    { Get-Controllers $legacy '192.168.0.3' 'ssh-ed25519 invalid' 'installone' 'add_controller' }
)
foreach ($case in $cases) {
    $rejected=$false; try { & $case | Out-Null } catch { $rejected=$true }
    if (-not $rejected) { throw 'Invalid controller accepted' }
}
'controller union passed'
""".replace('__PATH__', quoted).replace('__KEY1__', key1).replace('__KEY2__', key2)))

    def test_controller_files_preserve_keys_and_recover_after_firewall_failure(self):
        quoted = str(ROOT/'scripts/prepare_pc.ps1').replace("'", "''")
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.assertIn('controller persistence passed', self.powershell(r"""
$ErrorActionPreference='Stop'; $tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__',[Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
foreach ($name in @('Write-PrivateFile','Set-ControllerAccess')) {
    $fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true)
    . ([scriptblock]::Create($fn.Extent.Text))
}
function Set-PrivateAcl { }
function Get-NetFirewallRule { $true }
function Set-NetFirewallRule {
    param($Name,$Enabled,$Direction,$Action,$Protocol,$LocalPort,$RemoteAddress,$Profile)
    if ($script:failFirewall) { throw 'simulated firewall failure' }
    $script:allowed=@($RemoteAddress)
}
function Assert-RestrictedFirewall { param($Controllers) if (@($Controllers).Count -ne $script:allowed.Count) { throw 'Firewall union mismatch' } }
$folder='__TEMP__'; $stamp=Join-Path $folder 'stamp.json'; $keys=Join-Path $folder 'installone_authorized_keys'
$first=@(@{controller_ip='192.168.0.2';public_key='old-key'})
$both=$first+@(@{controller_ip='192.168.0.3';public_key='new-key'})
Set-ControllerAccess $first 'installone' $folder $stamp
$script:failFirewall=$true
$failed=$false;try { Set-ControllerAccess $both 'installone' $folder $stamp } catch { if ($_.Exception.Message -ne 'simulated firewall failure') { throw };$failed=$true }
if (-not $failed) { throw 'Failure simulation did not run' }
$script:failFirewall=$false
Set-ControllerAccess $both 'installone' $folder $stamp
Set-ControllerAccess $both 'installone' $folder $stamp
$saved=Get-Content -LiteralPath $stamp -Raw | ConvertFrom-Json
$actual=@(Get-Content -LiteralPath $keys)
if ($saved.controllers.Count -ne 2 -or $actual.Count -ne 2 -or $actual[0] -ne 'old-key' -or $actual[1] -ne 'new-key' -or $script:allowed.Count -ne 2) { throw 'Access not preserved' }
$before=[IO.File]::ReadAllText($stamp)
Add-Content -LiteralPath $keys -Value 'unregistered-key'
$rejected=$false;try { Set-ControllerAccess $both 'installone' $folder $stamp } catch { $rejected=$true }
if (-not $rejected -or [IO.File]::ReadAllText($stamp) -cne $before -or 'unregistered-key' -notin @(Get-Content -LiteralPath $keys)) { throw 'Unknown key was overwritten' }
'controller persistence passed'
""".replace('__PATH__', quoted).replace('__TEMP__', temporary.replace("'", "''"))))

    def test_revocation_retry_survives_key_firewall_and_stamp_write_failures(self):
        quoted = str(ROOT/'scripts/prepare_pc.ps1').replace("'", "''")
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        keys = ['ssh-ed25519 ' + base64.b64encode(b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + byte*32).decode() for byte in (b'a', b'b')]
        code = r"""
$ErrorActionPreference='Stop'; $tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__',[Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
foreach ($name in @('Get-Controllers','Write-PrivateFile','Set-ControllerAccess','Assert-RestrictedFirewall')) {
    $fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true)
    . ([scriptblock]::Create($fn.Extent.Text))
}
$task=@($ast.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.TryStatementAst] })[0]
$preflight=@($task.Body.Statements | Where-Object { $_.Extent.Text.StartsWith('$controllers =') -or $_.Extent.Text.StartsWith('$before =') })
$preflightCode=(($preflight | ForEach-Object {$_.Extent.Text}) -join [Environment]::NewLine) + "`nAssert-RestrictedFirewall @((@(`$before.controller_ip) + @(`$controllers.controller_ip)) | Select-Object -Unique)"
if ($preflight.Count -ne 2) { throw 'Production controller calculation not found' }
function Set-PrivateAcl { }
function Get-NetFirewallProfile { 1..3 | ForEach-Object { [pscustomobject]@{Enabled='True';DefaultInboundAction='Block'} } }
function Get-NetFirewallRule { param($Name) if ($Name -or $script:enabled) { [pscustomobject]@{Name='InstallONE-SSH'} } }
function Get-NetFirewallPortFilter { process { [pscustomobject]@{Protocol='TCP';LocalPort='22'} } }
function Get-NetFirewallApplicationFilter { process { [pscustomobject]@{Program='Any';Package=''} } }
function Get-NetFirewallServiceFilter { process { [pscustomobject]@{Service='Any'} } }
function Get-NetFirewallAddressFilter { process { [pscustomobject]@{RemoteAddress=$script:addresses} } }
function Set-NetFirewallRule { param($Name,$Enabled,$Direction,$Action,$Protocol,$LocalPort,$RemoteAddress,$Profile)
    if ($script:failure -eq 'firewall') { throw 'simulated failure' }
    if ($Name -ne 'InstallONE-SSH') { throw 'Unrelated rule changed' }
    $script:enabled=([string]$Enabled -eq 'True'); $script:addresses=@($RemoteAddress)
}
function New-NetFirewallRule { throw 'Unexpected firewall creation' }
$script:write=(Get-Command Write-PrivateFile).ScriptBlock
function Write-PrivateFile { param($Path,$Content,$Folder)
    if (($script:failure -eq 'authorized' -and $Path -eq $authorized) -or ($script:failure -eq 'stamp' -and $Path -eq $stamp)) { throw 'simulated failure' }
    & $script:write $Path $Content $Folder
}
$folder='__TEMP__'; $stamp=Join-Path $folder 'stamp.json'; $authorized=Join-Path $folder 'installone_authorized_keys'
$all=@(@{controller_ip='192.168.0.2';public_key='__KEY0__'},@{controller_ip='192.168.0.3';public_key='__KEY1__'})
$setup=[pscustomobject]@{controller_ip='192.168.0.2';public_key='__KEY0__'}; $mode='revoke_controller'; $user='installone'
foreach ($count in @(1,2)) {
    foreach ($phase in @('authorized','firewall','stamp')) {
        $original=@($all | Select-Object -First $count)
        $originalState=@{user=$user;controllers=$original} | ConvertTo-Json -Depth 4
        & $script:write $stamp $originalState $folder
        & $script:write $authorized ($original.public_key -join "`n") $folder
        $script:enabled=$true; $script:addresses=@($original.controller_ip); $script:failure=''
        $saved=Get-Content -Raw -LiteralPath $stamp | ConvertFrom-Json
        . ([scriptblock]::Create($preflightCode))
        $script:failure=$phase; $failed=$false
        try { Set-ControllerAccess $controllers $user $folder $stamp $setup.public_key }
        catch { if ($_.Exception.Message -ne 'simulated failure') { throw }; $failed=$true }
        if (-not $failed -or [IO.File]::ReadAllText($stamp) -cne $originalState) { throw 'Previous stamp lost during failure' }
        $script:failure=''
        foreach ($retry in @(1,2)) {
            $saved=Get-Content -Raw -LiteralPath $stamp | ConvertFrom-Json
            . ([scriptblock]::Create($preflightCode))
            Set-ControllerAccess $controllers $user $folder $stamp $setup.public_key
        }
        $saved=Get-Content -Raw -LiteralPath $stamp | ConvertFrom-Json
        if (@($saved.controllers).Count -ne ($count-1) -or '__KEY0__' -cin @(Get-Content -LiteralPath $authorized)) { throw 'Revocation incomplete' }
        if ($count -eq 1 -and $script:enabled) { throw 'Last controller still allowed' }
        if ($count -eq 2 -and (-not $script:enabled -or $script:addresses.Count -ne 1 -or $script:addresses[0] -ne '192.168.0.3')) { throw 'Other controller lost access' }
    }
}
'revocation interruption recovery passed'
""".replace('__PATH__', quoted).replace('__TEMP__', temporary.replace("'", "''"))
        for index, key in enumerate(keys):
            code = code.replace(f'__KEY{index}__', key)
        self.assertIn('revocation interruption recovery passed', self.powershell(code))

    def test_rotation_and_revocation_preserve_other_controllers_and_retry_safely(self):
        quoted = str(ROOT/'scripts/prepare_pc.ps1').replace("'", "''")
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        keys = ['ssh-ed25519 ' + base64.b64encode(b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20' + byte*32).decode() for byte in (b'a', b'b', b'c')]
        code = r"""
$ErrorActionPreference='Stop'; $tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText('__PATH__',[Text.Encoding]::UTF8),[ref]$tokens,[ref]$errors)
foreach ($name in @('Get-Controllers','Write-PrivateFile','Set-ControllerAccess')) {
    $fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true)
    . ([scriptblock]::Create($fn.Extent.Text))
}
function Set-PrivateAcl { }
function Get-NetFirewallRule { param($Name,$ErrorAction) if ($Name -ne 'InstallONE-SSH') { throw 'Unrelated rule' }; $true }
function Set-NetFirewallRule { param($Name,$Enabled,$Direction,$Action,$Protocol,$LocalPort,$RemoteAddress,$Profile)
    if ($Name -ne 'InstallONE-SSH') { throw 'Unrelated rule changed' }
    $script:firewallEnabled=$Enabled; $script:addresses=@($RemoteAddress)
}
function Assert-RestrictedFirewall { param($Controllers) }
$folder='__TEMP__'; $stamp=Join-Path $folder 'stamp.json'; $authorized=Join-Path $folder 'installone_authorized_keys'
$original=@(@{controller_ip='192.168.0.2';public_key='__KEY0__'},@{controller_ip='192.168.0.3';public_key='__KEY2__'})
Set-ControllerAccess $original 'installone' $folder $stamp
$saved=Get-Content -Raw -LiteralPath $stamp | ConvertFrom-Json
$rotated=@(Get-Controllers $saved '192.168.0.2' '__KEY1__' 'installone' 'rotate_controller' '__KEY0__')
if ($rotated.Count -ne 3) { throw 'Rotation removed existing access' }
Set-ControllerAccess $rotated 'installone' $folder $stamp
$saved=Get-Content -Raw -LiteralPath $stamp | ConvertFrom-Json
$repeated=@(Get-Controllers $saved '192.168.0.2' '__KEY1__' 'installone' 'rotate_controller' '__KEY0__')
if ($repeated.Count -ne 3) { throw 'Rotation duplicated key' }
$remaining=@(Get-Controllers $saved '192.168.0.2' '__KEY0__' 'installone' 'revoke_controller')
Set-ControllerAccess $remaining 'installone' $folder $stamp '__KEY0__'
if ('__KEY0__' -cin @(Get-Content -LiteralPath $authorized) -or '__KEY2__' -cnotin @(Get-Content -LiteralPath $authorized)) { throw 'Wrong key revoked' }
$saved=Get-Content -Raw -LiteralPath $stamp | ConvertFrom-Json
$remaining=@(Get-Controllers $saved '192.168.0.2' '__KEY1__' 'installone' 'revoke_controller')
Set-ControllerAccess $remaining 'installone' $folder $stamp '__KEY1__'
if ($script:addresses.Count -ne 1 -or $script:addresses[0] -ne '192.168.0.3') { throw 'Wrong address removed' }
$saved=Get-Content -Raw -LiteralPath $stamp | ConvertFrom-Json
$remaining=@(Get-Controllers $saved '192.168.0.3' '__KEY2__' 'installone' 'revoke_controller')
Set-ControllerAccess $remaining 'installone' $folder $stamp '__KEY2__'
if ($script:firewallEnabled -ne 'False' -or (Get-Content -Raw -LiteralPath $authorized).Trim()) { throw 'Last key still allowed' }
$saved=Get-Content -Raw -LiteralPath $stamp | ConvertFrom-Json
$remaining=@(Get-Controllers $saved '192.168.0.3' '__KEY2__' 'installone' 'revoke_controller')
if ($remaining.Count) { throw 'Empty state became a legacy controller' }
Set-ControllerAccess $remaining 'installone' $folder $stamp '__KEY2__'
$restored=@(Get-Controllers $saved '192.168.0.2' '__KEY1__' 'installone' 'add_controller')
Set-ControllerAccess $restored 'installone' $folder $stamp
if ($script:firewallEnabled -ne 'True') { throw 'Explicit re-enrollment failed' }
Add-Content -LiteralPath $authorized -Value 'unregistered-key'
$before=[IO.File]::ReadAllText($stamp)
$rejected=$false;try { Set-ControllerAccess @() 'installone' $folder $stamp '__KEY1__' } catch { $rejected=$true }
if (-not $rejected -or [IO.File]::ReadAllText($stamp) -cne $before) { throw 'Unrelated key overwritten' }
'rotation and revocation passed'
""".replace('__PATH__', quoted).replace('__TEMP__', temporary.replace("'", "''"))
        for index, key in enumerate(keys):
            code = code.replace(f'__KEY{index}__', key)
        self.assertIn('rotation and revocation passed', self.powershell(code))
