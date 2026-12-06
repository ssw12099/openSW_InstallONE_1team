# User-run onboarding for an approved lab PC, never the controller.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$preparationClock = [Diagnostics.Stopwatch]::StartNew()
function Write-SetupProgress([string]$Message) {
    Write-Host ('[{0:N0}초] {1}' -f $preparationClock.Elapsed.TotalSeconds, $Message)
}
function Assert-TrustedPath([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw '보호할 경로에 링크를 사용할 수 없습니다.' }
    $owner = (Get-Acl -LiteralPath $Path).GetOwner([Security.Principal.SecurityIdentifier]).Value
    $trustedOwners = @('S-1-5-18', 'S-1-5-32-544', [Security.Principal.WindowsIdentity]::GetCurrent().User.Value)
    if ($owner -notin $trustedOwners) { throw "신뢰할 수 없는 파일 소유자입니다. 관리자 확인이 필요합니다: $Path" }
}
function Set-PrivateAcl([string]$Path) {
    Assert-TrustedPath $Path
    $item = Get-Item -LiteralPath $Path -Force
    $acl = if ($item.PSIsContainer) { New-Object Security.AccessControl.DirectorySecurity } else { New-Object Security.AccessControl.FileSecurity }
    $inherit = if ($item.PSIsContainer) { 'OICI' } else { '' }
    # sshd runs as SYSTEM: an individual admin owner can pass -t but fail service startup.
    $acl.SetSecurityDescriptorSddlForm("O:BAD:P(A;$inherit;FA;;;SY)(A;$inherit;FA;;;BA)")
    Set-Acl -LiteralPath $Path -AclObject $acl
}
function Assert-RestrictedFirewall([string[]]$Controllers, [switch]$FirstPreparation) {
    $allowed = @($Controllers | ForEach-Object { $_; "$_/32" })
    $issues = @()
    $replace = @()
    $profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore)
    if ($profiles.Count -ne 3 -or @($profiles | Where-Object { $_.Enabled -ne 'True' -or $_.DefaultInboundAction -ne 'Block' }).Count) {
        $issues += '적용 중인 모든 방화벽 프로필이 켜져 있고 기본 인바운드 차단이어야 합니다.'
    }
    if (@($profiles | Where-Object { $_.AllowInboundRules -eq 'False' -or $_.AllowLocalFirewallRules -eq 'False' }).Count) {
        $issues += '학교 방화벽 정책이 인바운드 또는 로컬 규칙을 허용하지 않습니다.'
    }
    foreach ($rule in @(Get-NetFirewallRule -PolicyStore ActiveStore -TracePolicyStore -Enabled True -Direction Inbound)) {
        $port = $rule | Get-NetFirewallPortFilter
        if ([string]$port.Protocol -notin @('TCP','6','Any','256')) { continue }
        $includesSsh = $false
        foreach ($range in @($port.LocalPort)) {
            if ($range -in @('Any','22') -or ($range -match '^(\d+)-(\d+)$' -and [int]$Matches[1] -le 22 -and [int]$Matches[2] -ge 22)) { $includesSsh = $true }
        }
        if (-not $includesSsh) { continue }
        $application = $rule | Get-NetFirewallApplicationFilter
        if ([string]$application.Package -match '^S-1-15-2-\d+(-\d+)+$') { continue }
        # NetSecurity can omit the package-family condition; resolve only this exact local rule.
        if ([string]$application.Package -in @('','Any') -and $rule.PolicyStoreSourceType -eq 'Local' -and $rule.PolicyStoreSource -eq 'PersistentStore') {
            $registry = $null; $stored = $null
            try {
                $registry = Get-Item -LiteralPath 'Registry::HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules' -ErrorAction Stop
                $stored = $registry.GetValue([string]$rule.Name, $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
            } catch { $stored = $null } finally { if ($registry) { $registry.Dispose() } }
            if ($stored -is [string] -and $stored -cmatch '^v2\.\d+\|' -and $stored.EndsWith('|') -and $stored -notmatch '\|\|') {
                $families = @($stored -split '\|' | Where-Object { $_ -cmatch '^PFN=' })
                if ($families.Count -eq 1 -and $families[0] -match '^PFN=[a-z0-9.-]{3,50}_[0-9a-hjkmnp-tv-z]{13}\z') { continue }
            }
        }
        $program = [Environment]::ExpandEnvironmentVariables([string]$application.Program)
        $service = [string]($rule | Get-NetFirewallServiceFilter).Service
        if ($program -ne 'Any' -and $program -ine (Join-Path $env:WINDIR 'System32\OpenSSH\sshd.exe')) { continue }
        if ($service -notin @('Any','sshd')) { continue }
        $remote = @(($rule | Get-NetFirewallAddressFilter).RemoteAddress)
        if ($rule.Action -eq 'Block') {
            $issues += "SSH 차단 규칙을 확인해야 합니다: $($rule.Name) (주소: $($remote -join ', '), 출처: $($rule.PolicyStoreSource))."
            continue
        }
        # Adopt only local rules dedicated to TCP/22, never general port ranges or GPO rules.
        if ($FirstPreparation -and $rule.PolicyStoreSourceType -eq 'Local' -and $rule.PolicyStoreSource -eq 'PersistentStore' -and
            [string]$port.Protocol -in @('TCP','6') -and @($port.LocalPort).Count -eq 1 -and [string]$port.LocalPort -eq '22' -and
            ($rule.Name -eq 'OpenSSH-Server-In-TCP' -or $rule.Name -eq 'InstallONE-SSH' -or $rule.Name -like 'InstallONE-SSH-*')) {
            $replace += [string]$rule.Name
            continue
        }
        if (-not $remote.Count -or @($remote | Where-Object { $_ -notin $allowed }).Count) {
            $issues += "관리 PC 외에도 SSH를 허용하는 규칙이 있습니다: $($rule.Name) (주소: $($remote -join ', '), 출처: $($rule.PolicyStoreSource))."
        }
    }
    if ($issues.Count) { throw ('방화벽 사전 점검: ' + ($issues -join ' / ') + ' 학교 정책과 다른 서비스 규칙은 자동 변경하지 않습니다.') }
    $replace
}
function Assert-SshPolicy([string[]]$Effective, [string]$User) {
    $policy = @{}
    foreach ($line in $Effective) {
        $pair = $line -split '\s+', 2
        if ($pair.Count -eq 2) { $policy[$pair[0].ToLowerInvariant()] = $pair[1].Trim() }
    }
    $required = @{port='22'; pubkeyauthentication='yes'; passwordauthentication='no'; authenticationmethods='publickey';
        allowusers=$User.ToLowerInvariant(); authorizedkeysfile='__PROGRAMDATA__/ssh/installone_authorized_keys';
        allowtcpforwarding='no'; allowagentforwarding='no'; permittunnel='no'}
    foreach ($key in $required.Keys) {
        if ($policy[$key] -cne $required[$key]) { throw "SSH 적용 설정이 안전한 설치 정책과 다릅니다: $key" }
    }
}

function Get-Controllers($Saved, [string]$Controller, [string]$PublicKey, [string]$User, [string]$Mode, [string]$PreviousKey='') {
    if ($Mode -notin @('prepare','add_controller','rotate_controller','revoke_controller')) { throw '알 수 없는 연결 목적입니다.' }
    $controllers = @()
    if ($Saved) {
        if ($Saved.user -and $Saved.user -ine $User) { throw '최초 준비에 사용한 Windows 계정으로 실행하세요.' }
        if ($null -ne $Saved.controllers) { $controllers = @($Saved.controllers) } else { $controllers = @($Saved) }
    } elseif ($Mode -ne 'prepare') { throw 'InstallONE으로 준비한 PC만 접근권한을 변경할 수 있습니다.' }
    foreach ($entry in @($controllers) + @(@{controller_ip=$Controller; public_key=$PublicKey})) {
        $ip = $null
        if (-not [Net.IPAddress]::TryParse([string]$entry.controller_ip, [ref]$ip) -or
            $ip.AddressFamily -ne [Net.Sockets.AddressFamily]::InterNetwork -or
            $ip.ToString() -cne $entry.controller_ip -or $ip.GetAddressBytes()[0] -in @(0,127) -or
            $ip.GetAddressBytes()[0] -ge 224) { throw '관리 PC 주소는 유효한 IPv4 단일 주소여야 합니다.' }
        if ($entry.public_key -cnotmatch '^ssh-ed25519 [A-Za-z0-9+/]{68}$') { throw '관리 PC 공개키 형식이 올바르지 않습니다.' }
        $bytes = [Convert]::FromBase64String(($entry.public_key -split ' ')[1])
        if ($bytes.Length -ne 51 -or [BitConverter]::ToString($bytes[0..18]) -cne '00-00-00-0B-73-73-68-2D-65-64-32-35-35-31-39-00-00-00-20') { throw '관리 PC 공개키가 올바르지 않습니다.' }
    }
    if ($Mode -eq 'revoke_controller') {
        foreach ($entry in @($controllers | Where-Object { $_.public_key -cne $PublicKey })) {
            @{controller_ip=[string]$entry.controller_ip; public_key=[string]$entry.public_key}
        }
        return
    }
    if ($Mode -eq 'rotate_controller' -and ($PreviousKey -ceq $PublicKey -or -not @($controllers | Where-Object { $_.controller_ip -eq $Controller -and $_.public_key -ceq $PreviousKey }).Count)) {
        throw '교체할 이전 키가 이 관리 PC 주소에 등록되어 있지 않습니다.'
    }
    $matching = @($controllers | Where-Object { $_.controller_ip -eq $Controller -and $_.public_key -ceq $PublicKey })
    if (-not $matching.Count) {
        if ($Mode -ne 'rotate_controller' -and @($controllers | Where-Object { $_.controller_ip -eq $Controller }).Count) {
            throw '관리 PC 주소는 같지만 연결키가 다릅니다. 같은 관리 PC라면 InstallONE 실행 창의 연결 준비·접근키에서 기존 키로 ZIP을 다시 저장하세요. 새 키로 바꾸려면 키 교체를 선택하세요. 별도 관리 PC라면 주소 충돌을 먼저 확인하세요.'
        }
        if ($Saved -and $Mode -notin @('add_controller','rotate_controller')) { throw '이 대상 PC에 등록되지 않은 관리 PC 주소·키입니다. InstallONE 실행 창의 연결 준비·접근키에서 기존 PC에 관리 PC 추가를 선택해 ZIP을 다시 저장하세요.' }
        $controllers += @{controller_ip=$Controller; public_key=$PublicKey}
    }
    # Persist only connection fields; no kit options or private material belong in the stamp.
    foreach ($entry in $controllers) { @{controller_ip=[string]$entry.controller_ip; public_key=[string]$entry.public_key} }
}
function Write-PrivateFile([string]$Path, [string]$Content, [string]$Folder) {
    if (Test-Path -LiteralPath $Path) { Set-PrivateAcl $Path }
    $staged = Join-Path $Folder ('setup-' + [guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::WriteAllText($staged, $Content, [Text.UTF8Encoding]::new($false))
        Set-PrivateAcl $staged
        if (Test-Path -LiteralPath $Path) { [IO.File]::Replace($staged, $Path, [NullString]::Value) }
        else { [IO.File]::Move($staged, $Path) }
    } finally {
        if (Test-Path -LiteralPath $staged) { Remove-Item -LiteralPath $staged }
    }
}
function Get-PreparationFiles {
    'ssh/sshd_config'; 'ssh/administrators_authorized_keys'; 'ssh/installone_authorized_keys'; 'InstallONE-setup.json'
    if (Test-Path -LiteralPath "$env:ProgramData\ssh") {
        Assert-TrustedPath "$env:ProgramData\ssh"
        Get-ChildItem -LiteralPath "$env:ProgramData\ssh" -Filter 'ssh_host_*' -Force |
            Where-Object { $_.Name -match '^ssh_host_[a-z0-9]+_key(\.pub)?$' } | ForEach-Object { 'ssh/' + $_.Name }
    }
}
function Save-PreparationState([string[]]$Rules) {
    $root = Join-Path $env:ProgramData 'InstallONE-setup-backups'
    foreach ($directory in @($root, (Join-Path $root ((Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N'))))) {
        if (Test-Path -LiteralPath $directory) { Assert-TrustedPath $directory }
        [IO.Directory]::CreateDirectory($directory) | Out-Null
        Set-PrivateAcl $directory
    }
    $backup = $directory
    $files = @(foreach ($name in Get-PreparationFiles) {
        $path = Join-Path $env:ProgramData $name
        $exists = Test-Path -LiteralPath $path
        $content = $null; $sddl = $null
        if ($exists) {
            Assert-TrustedPath $path
            if ((Get-Item -LiteralPath $path).Length -gt 2MB) { throw "백업 대상이 너무 큽니다: $path" }
            $content = [Convert]::ToBase64String([IO.File]::ReadAllBytes($path))
            $sddl = (Get-Acl -LiteralPath $path).Sddl
        }
        @{name=$name; existed=$exists; content=$content; sddl=$sddl}
    })
    $rulesBefore = @(Get-NetFirewallRule -PolicyStore PersistentStore | Where-Object { $_.Name -in @($Rules + 'InstallONE-SSH') } | ForEach-Object {
        $port = $_ | Get-NetFirewallPortFilter
        $app = $_ | Get-NetFirewallApplicationFilter
        $service = $_ | Get-NetFirewallServiceFilter
        $address = $_ | Get-NetFirewallAddressFilter
        @{name=[string]$_.Name; enabled=[string]$_.Enabled; direction=[string]$_.Direction; action=[string]$_.Action;
          profile=[string]$_.Profile; protocol=[string]$port.Protocol; local_port=@($port.LocalPort);
          remote_address=@($address.RemoteAddress); program=[string]$app.Program; service=[string]$service.Service}
    })
    $serviceBefore = Get-CimInstance Win32_Service -Filter "Name='sshd'"
    $folder = Join-Path $env:ProgramData 'ssh'
    $state = @{version=1; computer=$env:COMPUTERNAME; root=[IO.Path]::GetFullPath($env:ProgramData); files=$files; rules=$rulesBefore;
        folder_sddl=$(if (Test-Path -LiteralPath $folder) { (Get-Acl -LiteralPath $folder).Sddl } else { $null });
        service_state=$(if ($serviceBefore) { [string]$serviceBefore.State } else { 'Absent' });
        service_start=$(if ($serviceBefore) { [string]$serviceBefore.StartMode } else { 'Manual' })}
    Write-PrivateFile (Join-Path $backup 'state.json') ($state | ConvertTo-Json -Depth 6) $backup
    return $backup
}
function Restore-PreparationState([string]$Backup) {
    $backupRoot = [IO.Path]::GetFullPath((Join-Path $env:ProgramData 'InstallONE-setup-backups'))
    $Backup = [IO.Path]::GetFullPath($Backup).TrimEnd('\')
    if ([IO.Path]::GetDirectoryName($Backup) -ine $backupRoot) { throw '이 PC의 InstallONE 백업 폴더만 복원할 수 있습니다.' }
    foreach ($path in @($env:ProgramData, $backupRoot, $Backup, (Join-Path $Backup 'state.json'))) { Assert-TrustedPath $path }
    $state = Get-Content -LiteralPath (Join-Path $Backup 'state.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($state.version -ne 1 -or $state.computer -cne $env:COMPUTERNAME -or $state.root -ine [IO.Path]::GetFullPath($env:ProgramData)) { throw '이 PC에서 만든 백업이 아닙니다.' }
    $names = @($state.files.name)
    if ($names.Count -gt 32 -or @($names | Select-Object -Unique).Count -ne $names.Count -or
        @('ssh/sshd_config','ssh/administrators_authorized_keys','ssh/installone_authorized_keys','InstallONE-setup.json' | Where-Object { $_ -notin $names }).Count) { throw '백업 파일 목록이 올바르지 않습니다.' }
    $folder = Join-Path $env:ProgramData 'ssh'
    if (Test-Path -LiteralPath $folder) { Assert-TrustedPath $folder }
    $startup = @{Auto='Automatic'; Manual='Manual'; Disabled='Disabled'}[[string]$state.service_start]
    if (-not $startup -or $state.service_state -notin @('Running','Stopped','Absent')) { throw 'SSH 서비스 상태 백업이 올바르지 않습니다.' }
    if ($state.folder_sddl) { $null = [Security.AccessControl.RawSecurityDescriptor]::new($state.folder_sddl) }
    foreach ($entry in $state.files) {
        if ($entry.name -notin @('ssh/sshd_config','ssh/administrators_authorized_keys','ssh/installone_authorized_keys','InstallONE-setup.json') -and
            $entry.name -cnotmatch '^ssh/ssh_host_[a-z0-9]+_key(\.pub)?$') { throw '허용되지 않은 백업 경로입니다.' }
        $path = Join-Path $env:ProgramData $entry.name
        if (Test-Path -LiteralPath $path) { Assert-TrustedPath $path }
        if ($entry.existed) { $null = [Convert]::FromBase64String($entry.content); $null = [Security.AccessControl.RawSecurityDescriptor]::new($entry.sddl) }
    }
    foreach ($entry in $state.rules) {
        if ($entry.name -ne 'OpenSSH-Server-In-TCP' -and $entry.name -ne 'InstallONE-SSH' -and $entry.name -notlike 'InstallONE-SSH-*') { throw '허용되지 않은 방화벽 백업입니다.' }
    }
    $serviceNow = Get-CimInstance Win32_Service -Filter "Name='sshd'"
    if ($serviceNow -and ($serviceNow.PathName.Trim('"') -ine (Join-Path $env:WINDIR 'System32\OpenSSH\sshd.exe') -or $serviceNow.StartName -ne 'LocalSystem')) { throw 'SSH 서비스가 변경되어 자동 복원할 수 없습니다.' }
    if ($serviceNow -and $serviceNow.State -ne 'Stopped') { Stop-Service sshd }
    foreach ($entry in $state.files) {
        $path = Join-Path $env:ProgramData $entry.name
        if ($entry.existed) {
            $parent = Split-Path -Parent $path
            [IO.Directory]::CreateDirectory($parent) | Out-Null
            $temporary = Join-Path $Backup ([guid]::NewGuid().ToString('N') + '.tmp')
            try {
                $exists = Test-Path -LiteralPath $path
                if (-not $exists -or [Convert]::ToBase64String([IO.File]::ReadAllBytes($path)) -cne $entry.content) {
                    [IO.File]::WriteAllBytes($temporary, [Convert]::FromBase64String($entry.content))
                    Set-PrivateAcl $temporary
                    if ($exists) { [IO.File]::Replace($temporary, $path, [NullString]::Value) }
                    else { [IO.File]::Move($temporary, $path) }
                }
                $acl = Get-Acl -LiteralPath $path
                if ($acl.Sddl -cne $entry.sddl) {
                    $acl.SetSecurityDescriptorSddlForm($entry.sddl)
                    Set-Acl -LiteralPath $path -AclObject $acl
                }
            } finally { if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary } }
        } elseif ($entry.name -in @('ssh/sshd_config','ssh/installone_authorized_keys','InstallONE-setup.json') -and (Test-Path -LiteralPath $path)) { Remove-Item -LiteralPath $path }
    }
    if ($state.folder_sddl -and (Test-Path -LiteralPath $folder)) {
        $acl = Get-Acl -LiteralPath $folder
        $acl.SetSecurityDescriptorSddlForm($state.folder_sddl)
        Set-Acl -LiteralPath $folder -AclObject $acl
    }
    if ('InstallONE-SSH' -notin @($state.rules.name)) {
        Get-NetFirewallRule -PolicyStore PersistentStore -Name 'InstallONE-SSH' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    }
    foreach ($entry in $state.rules) {
        if ($entry.name -eq 'InstallONE-SSH') {
            Set-NetFirewallRule -PolicyStore PersistentStore -Name $entry.name -Enabled $entry.enabled -Direction $entry.direction -Action $entry.action -Profile $entry.profile -Protocol $entry.protocol -LocalPort $entry.local_port -RemoteAddress $entry.remote_address -Program $entry.program -Service $entry.service
        } else { Set-NetFirewallRule -PolicyStore PersistentStore -Name $entry.name -Enabled $entry.enabled }
    }
    if ($serviceNow) {
        if ($state.service_state -eq 'Running') { Set-Service sshd -StartupType Manual; Start-Service sshd }
        Set-Service sshd -StartupType $startup
    }
}
function Set-ControllerAccess($Controllers, [string]$User, [string]$Folder, [string]$Stamp, [string]$RemoveKey='') {
    $authorized = Join-Path $Folder 'installone_authorized_keys'
    $keys = @($Controllers.public_key | Select-Object -Unique)
    if (Test-Path -LiteralPath $authorized) {
        Set-PrivateAcl $authorized
        $existing = @(Get-Content -LiteralPath $authorized | Where-Object { $_.Trim() })
        if (@($existing | Where-Object { $_.Trim() -cnotin @($keys + $RemoveKey) }).Count) { throw '등록 기록에 없는 SSH 키가 있습니다. 기존 키를 덮어쓰지 않고 중단합니다.' }
    }
    $state = @{user=$User; controllers=@($Controllers)}
    if (@($Controllers).Count) { $state.controller_ip=$Controllers[0].controller_ip; $state.public_key=$Controllers[0].public_key }
    Write-PrivateFile $authorized (($keys -join "`n") + "`n") $Folder
    $ips = @($Controllers.controller_ip | Select-Object -Unique)
    if (-not $ips.Count) {
        if (Get-NetFirewallRule -Name 'InstallONE-SSH' -ErrorAction SilentlyContinue) {
            Set-NetFirewallRule -Name 'InstallONE-SSH' -Enabled False
        }
        Assert-RestrictedFirewall @()
        Write-PrivateFile $Stamp ($state | ConvertTo-Json -Depth 4) $Folder
        return
    }
    # A service-name filter requires a service SID; keep the executable, port and controller IP restrictions.
    if (Get-NetFirewallRule -Name 'InstallONE-SSH' -ErrorAction SilentlyContinue) {
        Set-NetFirewallRule -Name 'InstallONE-SSH' -Enabled True -Direction Inbound -Action Allow -Protocol TCP -LocalPort 22 -RemoteAddress $ips -Profile Any -Program (Join-Path $env:WINDIR 'System32\OpenSSH\sshd.exe') -Service Any
    } else {
        New-NetFirewallRule -Name 'InstallONE-SSH' -DisplayName 'InstallONE management PCs' -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22 -RemoteAddress $ips -Profile Any -Program (Join-Path $env:WINDIR 'System32\OpenSSH\sshd.exe') -Service Any | Out-Null
    }
    Assert-RestrictedFirewall $ips
    # Keep the previous stamp until success so retries still allow the old firewall scope.
    Write-PrivateFile $Stamp ($state | ConvertTo-Json -Depth 4) $Folder
}
$setupMutex = $null
$ownsMutex = $false
$backup = $null
$rollbackNeeded = $false
$originalTls = [Net.ServicePointManager]::SecurityProtocol
try {
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) { throw '대상 PC 준비 도구를 관리자 권한으로 실행하세요.' }
    if ($env:SSH_CONNECTION) { throw 'SSH 연결을 종료하고 대상 PC의 로컬 화면에서 실행하세요. 준비 중 SSH 서비스가 재시작됩니다.' }
    $setupMutex = [Threading.Mutex]::new($false, 'Global\InstallONE-PC-Setup')
    try { $ownsMutex = $setupMutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $ownsMutex = $true }
    if (-not $ownsMutex) { throw '다른 준비 도구가 실행 중입니다. 완료된 뒤 다시 실행하세요.' }
    if ($args.Count) {
        if ($args.Count -ne 2 -or $args[0] -ne '-RestoreBackup') { throw '복원 명령: prepare_pc.ps1 -RestoreBackup <백업 폴더>' }
        Restore-PreparationState $args[1]
        Write-Host 'SSH 설정·키·방화벽·서비스를 백업 시점으로 복원했습니다.'
        exit 0
    }
    if (-not [Environment]::Is64BitOperatingSystem -or -not [Environment]::Is64BitProcess) { throw '64비트 Windows PowerShell에서 실행하세요.' }
    $addresses = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notmatch '^(127\.|169\.254\.)' })
    if ($setup.controller_ip -in $addresses.IPAddress) { throw '관리 PC에서는 실행할 수 없습니다.' }
    $user = [Environment]::UserName
    if ($user -notmatch '^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$') { throw '영문 이름의 로컬 관리 계정이 필요합니다.' }
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    if (-not $identity.StartsWith($env:COMPUTERNAME + '\', [StringComparison]::OrdinalIgnoreCase)) { throw '로컬 Windows 관리 계정으로 실행하세요.' }
    $seatText = if ($setup.seat) { [string]$setup.seat } else { Read-Host '이 PC의 좌석 번호' }
    $seat = 0
    if (-not [int]::TryParse($seatText, [ref]$seat) -or $seat -lt 1 -or $seat -gt 10000) { throw '좌석 번호는 1~10000입니다.' }
    $hostAddress = (Find-NetRoute -RemoteIPAddress $setup.controller_ip | Where-Object IPAddress | Select-Object -First 1).IPAddress
    if (-not $hostAddress) { throw '관리 PC로 연결되는 네트워크 주소를 찾지 못했습니다.' }
    Write-Host "승인된 실습실 PC만 진행하세요. $seat 번 / $hostAddress / 관리 PC $($setup.controller_ip)"
    $mode = if ($setup.mode) { [string]$setup.mode } else { 'prepare' }
    if ($mode -eq 'revoke_controller') {
        Write-Host '지정한 관리 PC 공개키를 이 대상 PC에서 회수합니다. 마지막 키이면 InstallONE-SSH 규칙도 끕니다.'
        Write-Host '관리 PC에서 실행 중인 설치 작업이 모두 끝났는지 먼저 확인하세요.'
    } elseif ($mode -eq 'rotate_controller') {
        Write-Host '이전 키를 유지하면서 새 관리 PC 공개키를 추가합니다. 새 키 연결을 확인한 뒤 이전 키를 별도로 회수하세요.'
    } elseif ($mode -eq 'add_controller') {
        Write-Host '기존 관리 PC 연결을 유지하면서 이 관리 PC의 공개키와 주소를 추가합니다.'
        Write-Host '기존에 준비한 Windows 계정으로 실행해야 합니다. SSH 설정과 WinGet은 변경하지 않습니다.'
    } else {
        Write-Host 'OpenSSH 연결 기능, 공개키 로그인, 관리 PC만 허용하는 방화벽 규칙, WinGet 모듈을 준비합니다.'
        Write-Host '기존 SSH 설정·키·관련 방화벽 규칙을 백업하고 InstallONE용으로 전환합니다. 기존 SSH 접속 방식은 바뀔 수 있습니다.'
    }
    while ($true) {
        if ($setup.approved -eq $true) { break }
        $answer = ([string](Read-Host '설정 변경을 승인하려면 YES, 취소하려면 NO 입력 (대소문자 구분 없음)')).Trim()
        if ($answer -ieq 'yes') { break }
        if ($answer -ieq 'no') {
            Write-Host '취소했습니다. PC 설정은 변경하지 않았습니다.'
            exit 2 # Start.cmd skips its pause only for user cancellation.
        }
        Write-Host 'YES 또는 NO를 입력해 주세요. 예: yes / no'
    }
    Write-SetupProgress '파일·서비스·방화벽 사전 점검을 시작합니다.'
    $stamp = Join-Path $env:ProgramData 'InstallONE-setup.json'
    $folder = Join-Path $env:ProgramData 'ssh'
    $sshdConfig = Join-Path $folder 'sshd_config'
    $saved = $null
    if (Test-Path -LiteralPath $stamp) {
        Assert-TrustedPath $stamp
        $saved = Get-Content -LiteralPath $stamp -Raw | ConvertFrom-Json
    }
    $controllers = @(Get-Controllers $saved $setup.controller_ip $setup.public_key $user $mode $setup.previous_public_key)
    $before = if ($saved -and $null -ne $saved.controllers) { @($saved.controllers) } elseif ($saved) { @($saved) } else { @() }
    $issues = @()
    $legacyRules = @()
    try {
        $legacyRules = @(Assert-RestrictedFirewall @((@($before.controller_ip) + @($controllers.controller_ip)) | Select-Object -Unique) -FirstPreparation:($mode -eq 'prepare' -and -not $saved))
    } catch { $issues += $_.Exception.Message }
    foreach ($path in @($env:ProgramData, $folder, (Join-Path $env:ProgramData 'InstallONE-setup-backups')) + @(Get-PreparationFiles | ForEach-Object { Join-Path $env:ProgramData $_ })) {
        if (Test-Path -LiteralPath $path) {
            try { Assert-TrustedPath $path } catch { $issues += $_.Exception.Message }
        }
    }
    $sshRoot = Join-Path $env:WINDIR 'System32\OpenSSH'
    $sshd = Join-Path $sshRoot 'sshd.exe'
    $serviceConfig = Get-CimInstance Win32_Service -Filter "Name='sshd'"
    if ($serviceConfig -and ($serviceConfig.PathName.Trim('"') -ine $sshd -or $serviceConfig.StartName -ne 'LocalSystem')) {
        $issues += 'SSH 서비스 실행 경로 또는 계정이 Windows 기본 OpenSSH와 다릅니다.'
    }
    if ($mode -ne 'prepare' -and (-not $serviceConfig -or $serviceConfig.State -ne 'Running')) { $issues += 'SSH 서비스가 실행 중이어야 접근권한을 변경할 수 있습니다.' }
    $ownedRule = @(Get-NetFirewallRule -PolicyStore PersistentStore | Where-Object Name -eq 'InstallONE-SSH')
    foreach ($rule in $ownedRule) {
        $port = $rule | Get-NetFirewallPortFilter
        $app = $rule | Get-NetFirewallApplicationFilter
        $ruleService = [string]($rule | Get-NetFirewallServiceFilter).Service
        if ([string]$port.Protocol -notin @('TCP','6') -or @($port.LocalPort).Count -ne 1 -or [string]$port.LocalPort -ne '22' -or
            ([Environment]::ExpandEnvironmentVariables([string]$app.Program) -notin @('Any',$sshd)) -or $ruleService -notin @('Any','sshd') -or $rule.Action -ne 'Allow') {
            $issues += 'InstallONE-SSH 이름을 다른 용도로 사용하는 규칙이 있습니다. 자동으로 덮어쓰지 않습니다.'
        }
    }
    if ($mode -eq 'prepare' -and ((Test-Path -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending') -or
        (Test-Path -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired') -or
        (Get-ItemProperty -LiteralPath 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager' -Name PendingFileRenameOperations -ErrorAction SilentlyContinue).PendingFileRenameOperations)) {
        $issues += 'Windows 재부팅 대기 상태입니다. 재부팅 후 처음 준비를 다시 실행하세요.'
    }
    if ($issues.Count) { throw ('변경 전 사전 점검: ' + (($issues | Select-Object -Unique) -join ' / ')) }
    if ($mode -eq 'prepare') {
        $backup = Save-PreparationState $legacyRules
        Write-Host "실행 전 SSH·키·방화벽 백업: $backup"
        Write-Host ('전환할 로컬 SSH 규칙: ' + $(if ($legacyRules.Count) { $legacyRules -join ', ' } else { '없음' }))
        [Net.ServicePointManager]::SecurityProtocol = $originalTls -bor [Net.SecurityProtocolType]::Tls12
        Write-SetupProgress 'WinGet 실행 환경을 먼저 확인합니다. 이 단계가 실패하면 SSH 설정은 변경하지 않습니다.'
        if (-not (Get-Module -ListAvailable Microsoft.WinGet.Client)) {
            Write-SetupProgress 'NuGet 패키지 공급자를 준비합니다. 인터넷 다운로드가 필요할 수 있습니다.'
            Install-PackageProvider -Name NuGet -MinimumVersion 2.8.5.201 -Force | Out-Null
            Write-SetupProgress 'Microsoft.WinGet.Client 모듈을 다운로드·설치합니다.'
            Install-Module Microsoft.WinGet.Client -Repository PSGallery -Scope AllUsers -Force
        }
        Write-SetupProgress 'WinGet 모듈을 불러오고 실행 상태를 확인합니다.'
        Import-Module Microsoft.WinGet.Client
        try {
            Get-WinGetVersion | Out-Null
            & winget.exe --version | Out-Null
            if ($LASTEXITCODE -ne 0) { throw 'WinGet CLI unavailable' }
        } catch {
            Write-SetupProgress 'WinGet 실행 환경을 복구합니다. 추가 다운로드가 필요할 수 있습니다.'
            Repair-WinGetPackageManager -AllUsers | Out-Null
        }
        Get-WinGetVersion | Out-Null
        & winget.exe --version | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'WinGet 실행 파일을 확인하지 못했습니다. App Installer 설치 상태를 확인하세요.' }
        Write-SetupProgress 'WinGet 공식 프로그램 목록을 조회합니다. 버전 확인만으로 준비 완료로 처리하지 않습니다.'
        & winget.exe show --id Git.Git --exact --source winget --accept-source-agreements --disable-interactivity | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'WinGet 공식 프로그램 목록을 조회하지 못했습니다. 인터넷·학교 정책·WinGet 소스를 확인한 뒤 다시 준비하세요. SSH 설정은 변경하지 않았습니다.' }
        Write-SetupProgress 'WinGet 실행·공식 목록 조회를 확인했습니다. 원격 설치 점검은 관리 PC에서 진행하세요.'
        $rollbackNeeded = $true
        if ($serviceConfig -and $serviceConfig.State -ne 'Stopped') { Stop-Service sshd }
    }
    if (-not (Get-Service sshd -ErrorAction SilentlyContinue)) {
        if ($mode -ne 'prepare') { throw 'SSH 서비스가 없습니다. 기존 연결 상태를 먼저 확인하세요.' }
        Write-SetupProgress 'PC 연결에 필요한 Windows 기능을 설치하고 있습니다. 처음에는 몇 분 정도 걸릴 수 있습니다.'
        $capability = Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
        Write-SetupProgress 'Windows OpenSSH 서버 설치 요청이 끝났습니다.'
        Get-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue | Disable-NetFirewallRule
        if ($capability.RestartNeeded) { throw 'Windows 기능 준비에 재부팅이 필요합니다. 자동 재부팅하지 않습니다. 관리자가 확인한 뒤 준비 도구를 다시 실행하세요.' }
    }
    [IO.Directory]::CreateDirectory($folder) | Out-Null
    Set-PrivateAcl $folder
    if (Test-Path -LiteralPath $stamp) { Set-PrivateAcl $stamp }
    $serviceConfig = Get-CimInstance Win32_Service -Filter "Name='sshd'"
    if (-not $serviceConfig -or $serviceConfig.PathName.Trim('"') -ine $sshd -or $serviceConfig.StartName -ne 'LocalSystem') { throw 'SSH 서비스 실행 경로 또는 계정이 기본 설정과 다릅니다. 관리자 확인이 필요합니다.' }
    if ($mode -eq 'prepare') {
        Write-SetupProgress 'SSH 설정·호스트 키를 준비합니다.'
        foreach ($name in $legacyRules) { Set-NetFirewallRule -PolicyStore PersistentStore -Name $name -Enabled False }
        $configuration = @('Port 22', 'PubkeyAuthentication yes', 'PasswordAuthentication no', 'AuthenticationMethods publickey',
          ('AllowUsers ' + $user.ToLowerInvariant()), 'AuthorizedKeysFile __PROGRAMDATA__/ssh/installone_authorized_keys',
          'AllowTcpForwarding no', 'AllowAgentForwarding no', 'PermitTunnel no') -join "`n"
        Write-PrivateFile $sshdConfig ($configuration + "`n") $folder
        & (Join-Path $sshRoot 'ssh-keygen.exe') -A
        if ($LASTEXITCODE -ne 0) { throw 'SSH 호스트 키 생성 실패' }
        Get-ChildItem -LiteralPath $folder -Filter 'ssh_host_*_key' | ForEach-Object { Set-PrivateAcl $_.FullName }
    }
    & $sshd -t -f $sshdConfig
    if ($LASTEXITCODE -ne 0) { throw 'SSH 설정 구문 또는 키 검증 실패' }
    foreach ($controller in $controllers) {
        $effective = @(& $sshd -T -f $sshdConfig -C "user=$($user.ToLowerInvariant()),addr=$($controller.controller_ip),host=$($controller.controller_ip)")
        if ($LASTEXITCODE -ne 0) { throw 'SSH 적용 설정 조회 실패' }
        Assert-SshPolicy $effective $user
    }
    $removeKey = if ($mode -eq 'revoke_controller') { $setup.public_key } else { '' }
    Write-SetupProgress '관리 PC 공개키와 방화벽 허용 주소를 적용합니다.'
    Set-ControllerAccess $controllers $user $folder $stamp $removeKey
    if ($mode -eq 'prepare') {
        Write-SetupProgress 'SSH 서비스를 시작합니다.'
        Set-Service sshd -StartupType Automatic
        Start-Service sshd
    }
    Write-SetupProgress '최종 서비스·방화벽 상태를 확인하고 등록 파일을 저장합니다.'
    Assert-RestrictedFirewall @($controllers.controller_ip)
    if ((Get-Service sshd).Status -ne 'Running') { throw 'SSH 서비스가 실행 중이 아닙니다.' }
    $activeRule = Get-NetFirewallRule -PolicyStore ActiveStore -Name 'InstallONE-SSH'
    if ($controllers.Count -and ($activeRule.Enabled -ne 'True' -or $activeRule.Action -ne 'Allow')) { throw '관리 PC용 방화벽 규칙이 적용되지 않았습니다.' }
    if (-not $controllers.Count -and $activeRule.Enabled -ne 'False') { throw '마지막 관리 PC의 방화벽 접근이 회수되지 않았습니다.' }
    $hostKey = ((Get-Content -LiteralPath (Join-Path $folder 'ssh_host_ed25519_key.pub') -Raw).Trim() -split ' ')[0..1] -join ' '
    $record = @{seat=$seat; device_uuid=(Get-CimInstance Win32_ComputerSystemProduct).UUID.ToLowerInvariant();
      host=$hostAddress; port=22; credential_id='lab'; approved_test_vm=$true; user=$user; host_key=$hostKey}
    $record.controller_keys = @($controllers.public_key | Select-Object -Unique)
    if ($mode -eq 'revoke_controller') { $record.revoked_key=$setup.public_key }
    else { $record.controller_key=$setup.public_key }
    $outputFolder = if ($setup.output_directory) { [string]$setup.output_directory } else { $PSScriptRoot }
    $output = Join-Path $outputFolder ("pc-$seat.json")
    # Public registration files must remain copyable by Explorer and on removable drives.
    $temporary = Join-Path $outputFolder ('pc-' + [guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::WriteAllText($temporary, ($record | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
        if (Test-Path -LiteralPath $output) { [IO.File]::Replace($temporary, $output, [NullString]::Value) }
        else { [IO.File]::Move($temporary, $output) }
    } finally { if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary } }
    $rollbackNeeded = $false
    Write-SetupProgress '대상 PC 준비와 등록 파일 저장을 마쳤습니다. 관리 PC에서 실제 연결을 확인하세요.'
    Write-Host "준비 완료. $output 파일을 USB로 가져와 InstallONE에서 등록하세요."
} catch {
    Write-Host ('준비를 마치지 못했습니다: ' + $_.Exception.Message) -ForegroundColor Red
    if ($rollbackNeeded -and $backup) {
        try {
            Restore-PreparationState $backup
            Write-Host 'SSH 설정·키·방화벽·서비스를 실행 전 상태로 복원했습니다. 설치한 Windows 기능과 WinGet은 유지됩니다.'
        } catch { Write-Host ('자동 복원을 완료하지 못했습니다: ' + $_.Exception.Message + ' / 로컬 콘솔에서 백업 복원이 필요합니다: ' + $backup) }
    } elseif ($mode -eq 'prepare') { Write-Host 'SSH 전환 전 중단했습니다. 연결 설정은 변경하지 않았습니다.' }
    else { Write-Host '진행 기록을 확인하세요. 이미 진행한 접근권한 변경은 남아 있을 수 있습니다.' }
    exit 1
}
 finally {
    [Net.ServicePointManager]::SecurityProtocol = $originalTls
    if ($ownsMutex) { $setupMutex.ReleaseMutex() }
    if ($setupMutex) { $setupMutex.Dispose() }
}
