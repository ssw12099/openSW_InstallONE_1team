# User-run onboarding for a fresh approved Windows test PC, never the controller.
$ErrorActionPreference = 'Stop'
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
    Write-Host "승인된 테스트 PC만 진행하세요. $seat 번 / $hostAddress / 관리 PC $($setup.controller_ip)"
    Write-Host 'OpenSSH 연결 기능, 공개키 로그인, 관리 PC만 허용하는 방화벽 규칙, WinGet 모듈을 준비합니다.'
    Write-Host '개별 프로그램을 설치하지 않습니다. 이미 SSH가 설정된 PC는 수동 연결을 사용하세요.'
    if ((Read-Host '이 PC의 설정 변경을 승인하면 YES 입력') -cne 'YES') { exit 0 }
    $stamp = Join-Path $env:ProgramData 'InstallONE-setup.json'
    if (Get-Service sshd -ErrorAction SilentlyContinue) {
        if (-not (Test-Path -LiteralPath $stamp)) { throw '기존 SSH 설정을 보호하기 위해 중단했습니다. 수동 연결 절차를 사용하세요.' }
        $saved = Get-Content -LiteralPath $stamp -Raw | ConvertFrom-Json
        if ($saved.controller_ip -ne $setup.controller_ip -or $saved.public_key -ne $setup.public_key) { throw '기존 관리 PC와 다릅니다. 관리자 확인이 필요합니다.' }
    } else {
        $capability = Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
        # Disable only the default OpenSSH rule created by this installation.
        Get-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue | Disable-NetFirewallRule
        New-NetFirewallRule -Name 'InstallONE-SSH' -DisplayName 'InstallONE management PC' -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22 -RemoteAddress $setup.controller_ip | Out-Null
        $setup | ConvertTo-Json | Set-Content -LiteralPath $stamp -Encoding UTF8
        if ($capability.RestartNeeded) { throw 'Windows 기능 준비에 재부팅이 필요합니다. 자동 재부팅하지 않습니다. 관리자가 확인한 뒤 준비 도구를 다시 실행하세요.' }
    }
    $folder = Join-Path $env:ProgramData 'ssh'
    [IO.Directory]::CreateDirectory($folder) | Out-Null
    $sshdConfig = Join-Path $folder 'sshd_config'
    if (-not (Test-Path -LiteralPath $sshdConfig)) {
        @('Port 22', 'PubkeyAuthentication yes', 'PasswordAuthentication no', ('AllowUsers ' + $user.ToLowerInvariant()), 'AuthorizedKeysFile __PROGRAMDATA__/ssh/administrators_authorized_keys') | Set-Content -LiteralPath $sshdConfig -Encoding ascii
    }
    $authorized = Join-Path $folder 'administrators_authorized_keys'
    if (-not (Test-Path -LiteralPath $authorized) -or $setup.public_key -notin @(Get-Content -LiteralPath $authorized)) {
        Add-Content -LiteralPath $authorized -Value $setup.public_key -Encoding ascii
    }
    & icacls.exe $authorized /inheritance:r /grant '*S-1-5-32-544:F' /grant '*S-1-5-18:F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'SSH 공개키 권한 설정 실패' }
    Start-Service sshd
    Set-Service sshd -StartupType Automatic
    if (-not (Get-Module -ListAvailable Microsoft.WinGet.Client)) {
        Install-PackageProvider -Name NuGet -MinimumVersion 2.8.5.201 -Force | Out-Null
        Install-Module Microsoft.WinGet.Client -Repository PSGallery -Scope AllUsers -Force
    }
    Import-Module Microsoft.WinGet.Client
    try { Get-WinGetVersion | Out-Null } catch { Repair-WinGetPackageManager -AllUsers | Out-Null }
    Get-WinGetVersion | Out-Null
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
