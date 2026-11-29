# Fixed WinGet adapter. The caller supplies data, never executable PowerShell.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$WarningPreference = 'SilentlyContinue'
$InformationPreference = 'SilentlyContinue'
$held = $false
$mutex = $null
$markerOwned = $false
$installationReturned = $false
function Send-Result($status, $version = '', [bool]$scopeVerified = $false) {
    @{status=$status; device_uuid=$actualUuid; version=$version; package_id=$config.package_id;
      scope=$config.scope; verification='package_inventory'; scope_verified=$scopeVerified; student_verified=$false} | ConvertTo-Json -Compress
}
function Test-InstalledScope($package) {
    # Requested installer scope is not evidence of the existing installation's scope.
    try {
        $metadata = $package.GetPackageVersionInfo($config.version)
        if ($metadata.Id -cne $config.package_id) { return $false }
        $codes = @($metadata.ProductCodes)
        if ($codes.Count -eq 0 -or $codes.Count -gt 64) { return $false }
        $hive = if ($config.scope -eq 'machine') { 'HKEY_LOCAL_MACHINE' } else { 'HKEY_CURRENT_USER' }
        foreach ($code in $codes) {
            if (-not ($code -is [string]) -or -not $code -or $code.Length -gt 256 -or $code -match '[\\/:*?"<>|\x00-\x1f]' -or $code -in @('.', '..')) { return $false }
        }
        foreach ($view in @('SOFTWARE', 'SOFTWARE\WOW6432Node')) {
            foreach ($code in $codes) {
                $path = 'Registry::' + $hive + '\' + $view + '\Microsoft\Windows\CurrentVersion\Uninstall\' + $code
                $entry = Get-ItemProperty -LiteralPath $path -ErrorAction SilentlyContinue
                if ($entry -and $entry.DisplayVersion -ceq $config.version) { return $true }
            }
        }
    } catch { return $false }
    # MSIX or packages without exact product-code/version evidence remain unverified.
    return $false
}
try {
    $actualUuid = (Get-CimInstance Win32_ComputerSystemProduct).UUID.ToLowerInvariant()
    if ($actualUuid -ne $config.device_uuid) { Send-Result 'identity_mismatch'; exit 0 }
    if (-not [Environment]::Is64BitOperatingSystem) { Send-Result 'unsupported_os'; exit 0 }
    if (-not (Get-Module -ListAvailable Microsoft.WinGet.Client)) { Send-Result 'package_manager_missing'; exit 0 }
    Import-Module Microsoft.WinGet.Client
    if ($config.action -eq 'search') {
        $packages = @(Find-WinGetPackage -Query $config.query -Source winget -Count 20 -AcceptSourceAgreements | ForEach-Object {
            @{name=$_.Name; package_id=$_.Id; versions=@($_.AvailableVersions | Select-Object -First 20)}
        })
        @{status='found'; device_uuid=$actualUuid; packages=$packages} | ConvertTo-Json -Depth 5 -Compress
        exit 0
    }
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if ($config.scope -eq 'machine' -and -not $isAdmin) { Send-Result 'permission_failed'; exit 0 }
    $root = Join-Path $env:LOCALAPPDATA 'InstallONE'
    $marker = Join-Path $root 'winget.active.json'
    $mutex = New-Object Threading.Mutex($false, 'Global\InstallONE.WinGet')
    try { $held = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $held = $true }
    if (-not $held -or (Test-Path -LiteralPath $marker)) { Send-Result 'busy'; exit 0 }
    if ($config.action -eq 'readiness') {
        Get-WinGetVersion | Out-Null
        Send-Result 'ready'; exit 0
    }
    $installed = @(Get-WinGetPackage -Id $config.package_id -MatchOption Equals -Source winget -AcceptSourceAgreements)
    if ($installed.Count -gt 0) {
        if ($installed.Count -ne 1 -or $installed[0].InstalledVersion -cne $config.version) { Send-Result 'invalid'; exit 0 }
        $status = if ($config.action -eq 'probe') { 'verified' } else { 'reused' }
        Send-Result $status $installed[0].InstalledVersion (Test-InstalledScope $installed[0]); exit 0
    }
    if ($config.action -eq 'probe') { Send-Result 'missing'; exit 0 }
    if ($config.action -ne 'install') { throw 'Invalid action' }
    $scope = if ($config.scope -eq 'machine') { 'System' } else { 'User' }
    [IO.Directory]::CreateDirectory($root) | Out-Null
    @{started=[DateTime]::UtcNow.ToString('o'); powershell_pid=$PID; package=$config.package_id} | ConvertTo-Json | Set-Content -LiteralPath $marker -Encoding UTF8
    $markerOwned = $true
    # No Force, overrides, hash bypass, update or reboot flags are accepted.
    $result = Install-WinGetPackage -Id $config.package_id -MatchOption Equals -Source winget -Version $config.version -Scope $scope -Mode Silent -AcceptSourceAgreements -AcceptPackageAgreements
    $installationReturned = $true
    if ($result.RebootRequired) {
        $installationReturned = $false
        Send-Result 'reboot_required'; exit 0
    }
    if ($result.Status.ToString() -ne 'Ok') { Send-Result 'install_failed'; exit 0 }
    $installed = @(Get-WinGetPackage -Id $config.package_id -MatchOption Equals -Source winget -AcceptSourceAgreements)
    if ($installed.Count -ne 1 -or $installed[0].InstalledVersion -cne $config.version) { Send-Result 'verification_failed'; exit 0 }
    Send-Result 'installed' $installed[0].InstalledVersion (Test-InstalledScope $installed[0])
} catch {
    # An exception may hide an installer still running; retain its marker and lock.
    Send-Result 'unknown'
} finally {
    if ($markerOwned -and $installationReturned) { Remove-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue }
    if ($held) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
}
