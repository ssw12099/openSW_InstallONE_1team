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
function Assert-RestrictedFirewall([string]$Controller) {
    $profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore)
    if ($profiles.Count -ne 3 -or @($profiles | Where-Object { $_.Enabled -ne 'True' -or $_.DefaultInboundAction -ne 'Block' }).Count) {
        throw '적용 중인 모든 방화벽 프로필이 켜져 있고 기본 인바운드 차단이어야 합니다. 관리자에게 정책 확인을 요청하세요.'
    }
    foreach ($rule in @(Get-NetFirewallRule -PolicyStore ActiveStore -Enabled True -Direction Inbound -Action Allow)) {
        $port = $rule | Get-NetFirewallPortFilter
        if ([string]$port.Protocol -notin @('TCP','6','Any','256')) { continue }
        $includesSsh = $false
        foreach ($range in @($port.LocalPort)) {
            if ($range -in @('Any','22') -or ($range -match '^(\d+)-(\d+)$' -and [int]$Matches[1] -le 22 -and [int]$Matches[2] -ge 22)) { $includesSsh = $true }
        }
        if (-not $includesSsh) { continue }
        $program = [Environment]::ExpandEnvironmentVariables([string]($rule | Get-NetFirewallApplicationFilter).Program)
        $service = [string]($rule | Get-NetFirewallServiceFilter).Service
        if ($program -ne 'Any' -and $program -ine (Join-Path $env:WINDIR 'System32\OpenSSH\sshd.exe')) { continue }
        if ($service -notin @('Any','sshd')) { continue }
        $remote = @(($rule | Get-NetFirewallAddressFilter).RemoteAddress)
        if (-not $remote.Count -or @($remote | Where-Object { $_ -notin @($Controller, "$Controller/32") }).Count) {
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
try {
    $addresses = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notmatch '^(127\.|169\.254\.)' })
    if ($setup.controller_ip -in $addresses.IPAddress) { throw '관리 PC에서는 실행할 수 없습니다.' }
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) { throw 'Start.cmd를 마우스 오른쪽 버튼으로 눌러 관리자 권한으로 실행하세요.' }
    $user = [Environment]::UserName
    if ($user -notmatch '^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$') { throw '영문 이름의 로컬 관리 계정이 필요합니다.' }
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    if (-not $identity.StartsWith($env:COMPUTERNAME + '\', [StringComparison]::OrdinalIgnoreCase)) { throw '로컬 Windows 관리 계정으로 실행하세요.' }
    $seatText = Read-Host '이 PC의 좌석 번호'
    $seat = 0
    if (-not [int]::TryParse($seatText, [ref]$seat) -or $seat -lt 1 -or $seat -gt 10000) { throw '좌석 번호는 1~10000입니다.' }
    $hostAddress = (Find-NetRoute -RemoteIPAddress $setup.controller_ip | Where-Object IPAddress | Select-Object -First 1).IPAddress
    if (-not $hostAddress) { throw '관리 PC로 연결되는 네트워크 주소를 찾지 못했습니다.' }
    Write-Host "승인된 실습실 PC만 진행하세요. $seat 번 / $hostAddress / 관리 PC $($setup.controller_ip)"
    Write-Host 'OpenSSH 연결 기능, 공개키 로그인, 관리 PC만 허용하는 방화벽 규칙, WinGet 모듈을 준비합니다.'
    Write-Host '개별 프로그램을 설치하지 않습니다. 이미 SSH가 설정된 PC는 수동 연결을 사용하세요.'
    while ($true) {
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
    # Inspect effective GPO + local rules, including Any and port ranges, before changing the PC.
    Assert-RestrictedFirewall $setup.controller_ip
    if (Get-Service sshd -ErrorAction SilentlyContinue) {
        if (-not (Test-Path -LiteralPath $stamp)) { throw '기존 SSH 설정을 보호하기 위해 중단했습니다. 수동 연결 절차를 사용하세요.' }
        Set-PrivateAcl $stamp
        $saved = Get-Content -LiteralPath $stamp -Raw | ConvertFrom-Json
        if ($saved.controller_ip -ne $setup.controller_ip -or $saved.public_key -ne $setup.public_key) { throw '기존 관리 PC와 다릅니다. 관리자 확인이 필요합니다.' }
    } else {
        if (Test-Path -LiteralPath $folder) { throw '이전 SSH 폴더가 남아 있습니다. 기존 키와 설정을 관리자에게 확인받은 뒤 진행하세요.' }
        $capability = Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
        # Disable only the default OpenSSH rule created by this installation.
        Get-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue | Disable-NetFirewallRule
        [IO.Directory]::CreateDirectory($folder) | Out-Null
        Set-PrivateAcl $folder
        if (Test-Path -LiteralPath $stamp) { Set-PrivateAcl $stamp }
        # Stage inside the private directory; a new ProgramData file must never start writable by others.
        $stagedStamp = Join-Path $folder ('setup-' + [guid]::NewGuid().ToString('N') + '.tmp')
        $setup | ConvertTo-Json | Set-Content -LiteralPath $stagedStamp -Encoding UTF8
        Set-PrivateAcl $stagedStamp
        if (Test-Path -LiteralPath $stamp) { [IO.File]::Replace($stagedStamp, $stamp, $null) }
        else { [IO.File]::Move($stagedStamp, $stamp) }
        if ($capability.RestartNeeded) { throw 'Windows 기능 준비에 재부팅이 필요합니다. 자동 재부팅하지 않습니다. 관리자가 확인한 뒤 준비 도구를 다시 실행하세요.' }
    }
    [IO.Directory]::CreateDirectory($folder) | Out-Null
    Set-PrivateAcl $folder
    Set-PrivateAcl $stamp
    if (Test-Path -LiteralPath $sshdConfig) { Set-PrivateAcl $sshdConfig }
    if ((Test-Path -LiteralPath $sshdConfig) -and -not (Test-Path -LiteralPath ($sshdConfig + '.installone-backup'))) {
        Copy-Item -LiteralPath $sshdConfig -Destination ($sshdConfig + '.installone-backup')
    }
    @('Port 22', 'PubkeyAuthentication yes', 'PasswordAuthentication no', 'AuthenticationMethods publickey',
      ('AllowUsers ' + $user.ToLowerInvariant()), 'AuthorizedKeysFile __PROGRAMDATA__/ssh/installone_authorized_keys',
      'AllowTcpForwarding no', 'AllowAgentForwarding no', 'PermitTunnel no') | Set-Content -LiteralPath $sshdConfig -Encoding ascii
    Set-PrivateAcl $sshdConfig
    $authorized = Join-Path $folder 'installone_authorized_keys'
    if (Test-Path -LiteralPath $authorized) { Set-PrivateAcl $authorized }
    $setup.public_key | Set-Content -LiteralPath $authorized -Encoding ascii
    Set-PrivateAcl $authorized
    $sshRoot = Join-Path $env:WINDIR 'System32\OpenSSH'
    $sshd = Join-Path $sshRoot 'sshd.exe'
    $serviceConfig = Get-CimInstance Win32_Service -Filter "Name='sshd'"
    if ($serviceConfig.PathName.Trim('"') -ine $sshd -or $serviceConfig.StartName -ne 'LocalSystem') { throw 'SSH 서비스 실행 경로 또는 계정이 기본 설정과 다릅니다. 관리자 확인이 필요합니다.' }
    & (Join-Path $sshRoot 'ssh-keygen.exe') -A
    if ($LASTEXITCODE -ne 0) { throw 'SSH 호스트 키 생성 실패' }
    Get-ChildItem -LiteralPath $folder -Filter 'ssh_host_*_key' | ForEach-Object { Set-PrivateAcl $_.FullName }
    & $sshd -t -f $sshdConfig
    if ($LASTEXITCODE -ne 0) { throw 'SSH 설정 구문 또는 키 검증 실패' }
    $effective = @(& $sshd -T -f $sshdConfig -C "user=$($user.ToLowerInvariant()),addr=$($setup.controller_ip),host=$($setup.controller_ip)")
    if ($LASTEXITCODE -ne 0) { throw 'SSH 적용 설정 조회 실패' }
    Assert-SshPolicy $effective $user
    if (Get-NetFirewallRule -Name 'InstallONE-SSH' -ErrorAction SilentlyContinue) {
        Set-NetFirewallRule -Name 'InstallONE-SSH' -Enabled True -Direction Inbound -Action Allow -Protocol TCP -LocalPort 22 -RemoteAddress $setup.controller_ip -Profile Any
    } else {
        New-NetFirewallRule -Name 'InstallONE-SSH' -DisplayName 'InstallONE management PC' -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22 -RemoteAddress $setup.controller_ip -Profile Any | Out-Null
    }
    Assert-RestrictedFirewall $setup.controller_ip
    Restart-Service sshd
    Set-Service sshd -StartupType Automatic
    if (-not (Get-Module -ListAvailable Microsoft.WinGet.Client)) {
        Install-PackageProvider -Name NuGet -MinimumVersion 2.8.5.201 -Force | Out-Null
        Install-Module Microsoft.WinGet.Client -Repository PSGallery -Scope AllUsers -Force
    }
    Import-Module Microsoft.WinGet.Client
    try { Get-WinGetVersion | Out-Null } catch { Repair-WinGetPackageManager -AllUsers | Out-Null }
    Get-WinGetVersion | Out-Null
    Assert-RestrictedFirewall $setup.controller_ip
    if ((Get-Service sshd).Status -ne 'Running') { throw 'SSH 서비스가 실행 중이 아닙니다.' }
    $activeRule = Get-NetFirewallRule -PolicyStore ActiveStore -Name 'InstallONE-SSH'
    if ($activeRule.Enabled -ne 'True' -or $activeRule.Action -ne 'Allow') { throw '관리 PC용 방화벽 규칙이 적용되지 않았습니다.' }
    $hostKey = ((Get-Content -LiteralPath (Join-Path $folder 'ssh_host_ed25519_key.pub') -Raw).Trim() -split ' ')[0..1] -join ' '
    $record = @{seat=$seat; device_uuid=(Get-CimInstance Win32_ComputerSystemProduct).UUID.ToLowerInvariant();
      host=$hostAddress; port=22; credential_id='lab'; approved_test_vm=$true; user=$user; host_key=$hostKey}
    $output = Join-Path $PSScriptRoot ("pc-$seat.json")
    $record | ConvertTo-Json | Set-Content -LiteralPath $output -Encoding UTF8
    Write-Host "준비 완료. $output 파일을 USB로 가져와 InstallONE에서 등록하세요."
} catch {
    Write-Host ('준비를 마치지 못했습니다: ' + $_.Exception.Message) -ForegroundColor Red
    Write-Host '진행한 Windows 설정은 자동으로 되돌리지 않습니다. 관리자에게 이 화면을 보여 주세요.'
    exit 1
}
