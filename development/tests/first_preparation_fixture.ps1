# All machine/service/firewall/package operations are fixtures; file/ACL operations use a temporary root.
param($Root, $Script, $Scenario, $PublicKey, [switch]$Resume, $RestoreBackup)
$ErrorActionPreference = 'Stop'
$env:ProgramData = $Root
$env:SSH_CONNECTION = ''
$script:failed = $false
$script:mutations = @()
$script:rules = @()
$script:serviceExists = $Scenario -notin @('fresh','fresh-module','restart')
$script:moduleExists = $Scenario -ne 'fresh-module'
$script:serviceState = 'Running'
$script:startMode = 'Auto'
if ($Scenario -eq 'disabled-service') { $script:serviceState='Stopped'; $script:startMode='Disabled' }
function Add-FixtureRule($Name, $Remote, $Program='Any', $Source='Local', $Ports='22', $Action='Allow') {
    $script:rules += [pscustomobject]@{Name=$Name;RemoteAddress=@($Remote);Program=$Program;Service='Any';Protocol='TCP';LocalPort=@($Ports);Package='';Enabled='True';Direction='Inbound';Action=$Action;Profile='Any';PolicyStoreSourceType=$Source;PolicyStoreSource=$(if ($Source -eq 'Local') {'PersistentStore'} else {'school-policy'})}
}
if (-not $Resume -and $script:serviceExists) {
    Add-FixtureRule 'OpenSSH-Server-In-TCP' 'Any' "$env:WINDIR\System32\OpenSSH\sshd.exe"
    Add-FixtureRule 'InstallONE-SSH-HostOnly' '172.29.144.1'
    Add-FixtureRule 'InstallONE-SSH-From-Host-PC01' '192.168.0.2'
    [IO.Directory]::CreateDirectory("$Root\ssh") | Out-Null
    [IO.File]::WriteAllText("$Root\ssh\sshd_config", "PasswordAuthentication yes`nAuthorizedKeysFile __PROGRAMDATA__/ssh/administrators_authorized_keys`n")
    [IO.File]::WriteAllText("$Root\ssh\administrators_authorized_keys", 'ORIGINAL-ADMIN-KEY-FIXTURE')
    [IO.File]::WriteAllText("$Root\ssh\ssh_host_ed25519_key", 'ORIGINAL-PRIVATE-KEY-FIXTURE')
    [IO.File]::WriteAllText("$Root\ssh\ssh_host_ed25519_key.pub", $PublicKey)
}
Add-FixtureRule 'Unrelated-Application' 'Any' 'C:\Other\application.exe' 'Local' 'Any'
if ($Scenario -eq 'policy') {
    Add-FixtureRule 'School-SSH-GPO' 'Any' 'Any' 'GroupPolicy'
    Add-FixtureRule 'Other-SSH-Rule' 'Any'
}
if ($Scenario -eq 'block') { Add-FixtureRule 'School-SSH-Block' 'Any' 'Any' 'GroupPolicy' '22' 'Block' }
if ($Scenario -eq 'range') { Add-FixtureRule 'InstallONE-SSH-TooBroad' 'Any' 'Any' 'Local' '1-65535' }
if ($Scenario -eq 'reserved') { Add-FixtureRule 'InstallONE-SSH' 'Any' 'C:\Other\application.exe' }
if ($Resume) {
    $previous = Get-Content -LiteralPath "$Root\after.json" -Raw -Encoding UTF8 | ConvertFrom-Json
    $script:rules = @($previous.rules)
    $script:serviceExists = $previous.serviceExists
    $script:serviceState = $previous.serviceState
    $script:startMode = $previous.startMode
}
function Get-FixtureAcls {
    $acls = @{}
    foreach ($path in @("$Root\ssh", "$Root\InstallONE-setup.json") + @(Get-ChildItem "$Root\ssh" -ErrorAction SilentlyContinue | ForEach-Object FullName)) {
        # Windows may mark a restored inherited DACL as auto-inherited; its ACEs and protection must match.
        if (Microsoft.PowerShell.Management\Test-Path -LiteralPath $path) { $acls[$path] = (Get-Acl -LiteralPath $path).Sddl -replace 'D:AI\(', 'D:(' }
    }
    return $acls
}
$before = @{rules=$script:rules;serviceExists=$script:serviceExists;serviceState=$script:serviceState;startMode=$script:startMode;acls=(Get-FixtureAcls)}
$before | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath "$Root\before.json" -Encoding UTF8
function Get-NetIPAddress { [pscustomobject]@{IPAddress='192.168.0.16'} }
function Find-NetRoute { [pscustomobject]@{IPAddress='192.168.0.16'} }
function Get-NetFirewallProfile {
    1..3 | ForEach-Object { [pscustomobject]@{Enabled='True';DefaultInboundAction='Block';AllowInboundRules='True';AllowLocalFirewallRules=$(if ($Scenario -eq 'policy') {'False'} else {'True'})} }
}
function Get-NetFirewallRule {
    [CmdletBinding()] param($PolicyStore,$Name,$Enabled,$Direction,$Action,[switch]$TracePolicyStore)
    $script:rules | Where-Object { (-not $Name -or $_.Name -eq $Name) -and (-not $Enabled -or $_.Enabled -eq $Enabled) -and ($PolicyStore -ne 'PersistentStore' -or $_.PolicyStoreSourceType -eq 'Local') }
}
function Get-NetFirewallPortFilter { param([Parameter(ValueFromPipeline)]$Rule) process { $Rule } }
function Get-NetFirewallApplicationFilter { param([Parameter(ValueFromPipeline)]$Rule) process { $Rule } }
function Get-NetFirewallServiceFilter { param([Parameter(ValueFromPipeline)]$Rule) process { $Rule } }
function Get-NetFirewallAddressFilter { param([Parameter(ValueFromPipeline)]$Rule) process { $Rule } }
function Set-NetFirewallRule {
    param($PolicyStore,$Name,$Enabled,$Direction,$Action,$Profile,$Protocol,$LocalPort,$RemoteAddress,$Program,$Service)
    $rule = @($script:rules | Where-Object Name -eq $Name)[0]
    if (-not $rule) { throw 'Fixture rule not found' }
    $script:mutations += 'firewall:' + $Name
    foreach ($key in @('Enabled','Direction','Action','Profile','Protocol','LocalPort','RemoteAddress','Program','Service')) {
        if ($PSBoundParameters.ContainsKey($key)) { $rule.$key = $PSBoundParameters[$key] }
    }
}
function New-NetFirewallRule {
    param($Name,$DisplayName,$Enabled,$Direction,$Action,$Profile,$Protocol,$LocalPort,$RemoteAddress,$Program,$Service)
    Add-FixtureRule $Name $RemoteAddress $Program
    Set-NetFirewallRule -Name $Name -Enabled $Enabled -Direction $Direction -Action $Action -Profile $Profile -Protocol $Protocol -LocalPort $LocalPort -RemoteAddress $RemoteAddress -Program $Program -Service $Service
    if ($Scenario -eq 'firewall-failure' -and -not $script:failed) { $script:failed=$true; throw 'injected firewall failure after creation' }
}
function Disable-NetFirewallRule { param([Parameter(ValueFromPipeline)]$Rule) process { Set-NetFirewallRule -Name $Rule.Name -Enabled False } }
function Remove-NetFirewallRule { param([Parameter(ValueFromPipeline)]$Rule) process { $script:rules=@($script:rules | Where-Object Name -ne $Rule.Name); $script:mutations += 'remove:' + $Rule.Name } }
function Get-CimInstance {
    param($ClassName,$Filter)
    if ($ClassName -eq 'Win32_ComputerSystemProduct') { return [pscustomobject]@{UUID='11111111-2222-3333-4444-555555555555'} }
    if ($ClassName -ne 'Win32_Service') { throw 'Unexpected CIM request' }
    if ($script:serviceExists) {
        [pscustomobject]@{State=$script:serviceState;StartMode=$script:startMode;StartName='LocalSystem';PathName=$(if ($Scenario -eq 'foreign-service') {'C:\Other\sshd.exe'} else {"$env:WINDIR\System32\OpenSSH\sshd.exe"})}
    }
}
function Get-Service { param($Name,$ErrorAction) if ($script:serviceExists) { [pscustomobject]@{Status=$script:serviceState} } }
function Stop-Service { param($Name) $script:serviceState='Stopped'; $script:mutations += 'stop:sshd' }
function Start-Service {
    param($Name)
    if ($script:startMode -eq 'Disabled') { throw 'Cannot start a disabled service' }
    $script:serviceState='Running'; $script:mutations += 'start:sshd'
    if ($Scenario -eq 'service-failure' -and -not $script:failed) { $script:failed=$true; throw 'injected service failure' }
}
function Set-Service { param($Name,$StartupType) $script:startMode=$(if ($StartupType -eq 'Automatic') {'Auto'} else {[string]$StartupType}); $script:mutations += 'startup:sshd' }
function Add-WindowsCapability {
    param([switch]$Online,$Name)
    $script:serviceExists=$true; $script:serviceState='Stopped'; $script:startMode='Manual'
    Add-FixtureRule 'OpenSSH-Server-In-TCP' 'Any'
    [pscustomobject]@{RestartNeeded=($Scenario -eq 'restart')}
}
function Get-Module { param([switch]$ListAvailable,$Name) if ($script:moduleExists) { [pscustomobject]@{Name='Microsoft.WinGet.Client'} } }
function Import-Module { param($Name) }
function Install-Module { param($Name,$Repository,$Scope,[switch]$Force) if ($Scenario -ne 'fresh-module') { throw 'Unexpected package installation' }; $script:moduleExists=$true; $script:mutations += 'install:module' }
function Install-PackageProvider { param($Name,$MinimumVersion,[switch]$Force) if ($Scenario -ne 'fresh-module') { throw 'Unexpected package provider installation' }; $script:mutations += 'install:provider' }
function Get-WinGetVersion { if ($Scenario -eq 'dependency-failure') { throw 'injected WinGet failure' }; 'fixture-version' }
function Repair-WinGetPackageManager { param([switch]$AllUsers) throw 'injected WinGet repair failure' }
function winget.exe {
    $global:LASTEXITCODE=0
    if ($args[0] -eq '--version') {
        if ($Scenario -eq 'cli-version-failure') { $global:LASTEXITCODE=1 }; return
    }
    if (($args -join ' ') -cne 'show --id Git.Git --exact --source winget --accept-source-agreements --disable-interactivity') { throw 'Unexpected WinGet command' }
    if ($Scenario -eq 'catalog-failure') { $global:LASTEXITCODE=1 }
}
function Get-ItemProperty { param($LiteralPath,$Name,$ErrorAction) if ($Scenario -eq 'pending-reboot') { [pscustomobject]@{PendingFileRenameOperations=@('fixture')} } }
function Test-Path {
    [CmdletBinding()] param($LiteralPath,$Path)
    $value = if ($LiteralPath) {$LiteralPath} else {$Path}
    if ($value -like 'HKLM:*') { return $false }
    Microsoft.PowerShell.Management\Test-Path -LiteralPath $value
}
function Invoke-FixtureKeygen {
    if (-not (Test-Path -LiteralPath "$Root\ssh\ssh_host_ed25519_key")) {
        [IO.File]::WriteAllText("$Root\ssh\ssh_host_ed25519_key", 'NEW-PRIVATE-KEY-FIXTURE')
        [IO.File]::WriteAllText("$Root\ssh\ssh_host_ed25519_key.pub", $PublicKey)
    }
    $global:LASTEXITCODE=0
}
function Invoke-FixtureSshd {
    $global:LASTEXITCODE=0
    if ($args[0] -ceq '-T') {
        Get-Content -LiteralPath "$Root\ssh\sshd_config" | ForEach-Object { $pair=$_ -split ' ',2; $pair[0].ToLowerInvariant() + ' ' + $pair[1] }
        if ($Scenario -eq 'policy-failure') { 'passwordauthentication yes' }
    }
}
[IO.Directory]::CreateDirectory("$Root\output") | Out-Null
if ($Scenario -eq 'output-failure') { [IO.File]::WriteAllText("$Root\output\pc-1.json", 'previous-registration'); $hold=[IO.File]::Open("$Root\output\pc-1.json",'Open','Read','None') }
$setup=[pscustomobject]@{controller_ip='192.168.0.2';public_key=$PublicKey;mode='prepare';seat=1;approved=$true;output_directory="$Root\output"}
try {
    $global:LASTEXITCODE = 0
    if ($RestoreBackup) { . $Script -RestoreBackup $RestoreBackup } else { . $Script }
    $result = $LASTEXITCODE
}
finally {
    if ($hold) { $hold.Dispose() }
    $backupAcls = @(Get-ChildItem "$Root\InstallONE-setup-backups\*\state.json" -ErrorAction SilentlyContinue | ForEach-Object {
        $acl = Get-Acl -LiteralPath $_.FullName
        @{protected=$acl.AreAccessRulesProtected; trustees=@($acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]) | ForEach-Object { $_.IdentityReference.Value })}
    })
    @{rules=$script:rules;serviceExists=$script:serviceExists;serviceState=$script:serviceState;startMode=$script:startMode;mutations=$script:mutations;acls=(Get-FixtureAcls);backupAcls=$backupAcls} | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath "$Root\after.json" -Encoding UTF8
}
exit $result
