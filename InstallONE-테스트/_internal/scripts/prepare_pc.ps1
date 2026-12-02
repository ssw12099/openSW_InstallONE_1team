# User-run onboarding for an approved lab PC, never the controller.
$ErrorActionPreference = 'Stop'
function Set-PrivateAcl([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw '보호할 경로에 링크를 사용할 수 없습니다.' }
    $owner = (Get-Acl -LiteralPath $Path).GetOwner([Security.Principal.SecurityIdentifier]).Value
    $trustedOwners = @('S-1-5-18', 'S-1-5-32-544', [Security.Principal.WindowsIdentity]::GetCurrent().User.Value)
    if ($owner -notin $trustedOwners) { throw "신뢰할 수 없는 파일 소유자입니다. 관리자 확인이 필요합니다: $Path" }
    $acl = if ($item.PSIsContainer) { New-Object Security.AccessControl.DirectorySecurity } else { New-Object Security.AccessControl.FileSecurity }
    $inherit = if ($item.PSIsContainer) { 'OICI' } else { '' }
    $acl.SetSecurityDescriptorSddlForm("D:P(A;$inherit;FA;;;SY)(A;$inherit;FA;;;BA)")
    Set-Acl -LiteralPath $Path -AclObject $acl
}
function Assert-RestrictedFirewall([string[]]$Controllers) {
    $allowed = @($Controllers | ForEach-Object { $_; "$_/32" })
    $profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore)
    if ($profiles.Count -ne 3 -or @($profiles | Where-Object { $_.Enabled -ne 'True' -or $_.DefaultInboundAction -ne 'Block' }).Count) {
        throw '적용 중인 모든 방화벽 프로필이 켜져 있고 기본 인바운드 차단이어야 합니다. 관리자에게 정책 확인을 요청하세요.'
    }
    foreach ($rule in @(Get-NetFirewallRule -PolicyStore ActiveStore -TracePolicyStore -Enabled True -Direction Inbound -Action Allow)) {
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
        if (-not $remote.Count -or @($remote | Where-Object { $_ -notin $allowed }).Count) {
            throw "관리 PC 외에도 SSH를 허용하는 규칙이 있습니다: $($rule.Name). 이 규칙을 만든 관리자에게 범위 수정을 요청하세요. 다른 서비스 규칙은 자동 삭제하지 않습니다."
        }
    }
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
    if (Get-NetFirewallRule -Name 'InstallONE-SSH' -ErrorAction SilentlyContinue) {
        Set-NetFirewallRule -Name 'InstallONE-SSH' -Enabled True -Direction Inbound -Action Allow -Protocol TCP -LocalPort 22 -RemoteAddress $ips -Profile Any
    } else {
        New-NetFirewallRule -Name 'InstallONE-SSH' -DisplayName 'InstallONE management PCs' -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22 -RemoteAddress $ips -Profile Any | Out-Null
    }
    Assert-RestrictedFirewall $ips
    # Keep the previous stamp until success so retries still allow the old firewall scope.
    Write-PrivateFile $Stamp ($state | ConvertTo-Json -Depth 4) $Folder
}
$setupMutex = $null
$ownsMutex = $false
try {
    $addresses = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notmatch '^(127\.|169\.254\.)' })
    if ($setup.controller_ip -in $addresses.IPAddress) { throw '관리 PC에서는 실행할 수 없습니다.' }
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) { throw '대상 PC 준비 도구를 관리자 권한으로 실행하세요.' }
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
        Write-Host '개별 프로그램을 설치하지 않습니다. 다른 도구로 설정한 SSH는 수동 연결을 사용하세요.'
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
    $stamp = Join-Path $env:ProgramData 'InstallONE-setup.json'
    $folder = Join-Path $env:ProgramData 'ssh'
    $sshdConfig = Join-Path $folder 'sshd_config'
    $setupMutex = [Threading.Mutex]::new($false, 'Global\InstallONE-PC-Setup')
    try { $ownsMutex = $setupMutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $ownsMutex = $true }
    if (-not $ownsMutex) { throw '다른 준비 도구가 실행 중입니다. 완료된 뒤 다시 실행하세요.' }
    $saved = $null
    if (Test-Path -LiteralPath $stamp) {
        Set-PrivateAcl $stamp
        $saved = Get-Content -LiteralPath $stamp -Raw | ConvertFrom-Json
    }
    $controllers = @(Get-Controllers $saved $setup.controller_ip $setup.public_key $user $mode $setup.previous_public_key)
    $before = if ($saved -and $null -ne $saved.controllers) { @($saved.controllers) } elseif ($saved) { @($saved) } else { @() }
    Assert-RestrictedFirewall @((@($before.controller_ip) + @($controllers.controller_ip)) | Select-Object -Unique)
    if (Get-Service sshd -ErrorAction SilentlyContinue) {
        if (-not $saved) { throw '기존 SSH 설정을 보호하기 위해 중단했습니다. 수동 연결 절차를 사용하세요.' }
    } else {
        if ($mode -ne 'prepare') { throw 'SSH 서비스가 없습니다. 기존 연결 상태를 먼저 확인하세요.' }
        if (Test-Path -LiteralPath $folder) { throw '이전 SSH 폴더가 남아 있습니다. 기존 키와 설정을 관리자에게 확인받은 뒤 진행하세요.' }
        $capability = Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
        Get-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue | Disable-NetFirewallRule
        [IO.Directory]::CreateDirectory($folder) | Out-Null
        Set-PrivateAcl $folder
        $initialState = @{user=$user; controller_ip=$controllers[0].controller_ip; public_key=$controllers[0].public_key; controllers=@($controllers)}
        Write-PrivateFile $stamp ($initialState | ConvertTo-Json -Depth 4) $folder
        if ($capability.RestartNeeded) { throw 'Windows 기능 준비에 재부팅이 필요합니다. 자동 재부팅하지 않습니다. 관리자가 확인한 뒤 준비 도구를 다시 실행하세요.' }
    }
    [IO.Directory]::CreateDirectory($folder) | Out-Null
    Set-PrivateAcl $folder
    Set-PrivateAcl $stamp
    $sshRoot = Join-Path $env:WINDIR 'System32\OpenSSH'
    $sshd = Join-Path $sshRoot 'sshd.exe'
    $serviceConfig = Get-CimInstance Win32_Service -Filter "Name='sshd'"
    if ($serviceConfig.PathName.Trim('"') -ine $sshd -or $serviceConfig.StartName -ne 'LocalSystem') { throw 'SSH 서비스 실행 경로 또는 계정이 기본 설정과 다릅니다. 관리자 확인이 필요합니다.' }
    if ($mode -ne 'prepare' -and (Get-Service sshd).Status -ne 'Running') { throw 'SSH 서비스가 실행 중이어야 접근권한을 변경할 수 있습니다.' }
    if ($mode -eq 'prepare') {
        if (Test-Path -LiteralPath $sshdConfig) { Set-PrivateAcl $sshdConfig }
        if ((Test-Path -LiteralPath $sshdConfig) -and -not (Test-Path -LiteralPath ($sshdConfig + '.installone-backup'))) {
            Copy-Item -LiteralPath $sshdConfig -Destination ($sshdConfig + '.installone-backup')
        }
        @('Port 22', 'PubkeyAuthentication yes', 'PasswordAuthentication no', 'AuthenticationMethods publickey',
          ('AllowUsers ' + $user.ToLowerInvariant()), 'AuthorizedKeysFile __PROGRAMDATA__/ssh/installone_authorized_keys',
          'AllowTcpForwarding no', 'AllowAgentForwarding no', 'PermitTunnel no') | Set-Content -LiteralPath $sshdConfig -Encoding ascii
        Set-PrivateAcl $sshdConfig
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
    Set-ControllerAccess $controllers $user $folder $stamp $removeKey
    if ($mode -eq 'prepare') {
        Restart-Service sshd
        Set-Service sshd -StartupType Automatic
        if (-not (Get-Module -ListAvailable Microsoft.WinGet.Client)) {
            Install-PackageProvider -Name NuGet -MinimumVersion 2.8.5.201 -Force | Out-Null
            Install-Module Microsoft.WinGet.Client -Repository PSGallery -Scope AllUsers -Force
        }
        Import-Module Microsoft.WinGet.Client
        try { Get-WinGetVersion | Out-Null } catch { Repair-WinGetPackageManager -AllUsers | Out-Null }
        Get-WinGetVersion | Out-Null
    }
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
    $record | ConvertTo-Json | Set-Content -LiteralPath $output -Encoding UTF8
    Write-Host "준비 완료. $output 파일을 USB로 가져와 InstallONE에서 등록하세요."
} catch {
    Write-Host ('준비를 마치지 못했습니다: ' + $_.Exception.Message) -ForegroundColor Red
    Write-Host '진행한 Windows 설정은 자동으로 되돌리지 않습니다. 관리자에게 이 화면을 보여 주세요.'
    exit 1
}
 finally {
    if ($ownsMutex) { $setupMutex.ReleaseMutex() }
    if ($setupMutex) { $setupMutex.Dispose() }
}
