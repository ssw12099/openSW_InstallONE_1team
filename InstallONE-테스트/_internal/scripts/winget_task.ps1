# Fixed WinGet adapter. The caller supplies data, never executable PowerShell.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$WarningPreference = 'SilentlyContinue'
$InformationPreference = 'SilentlyContinue'
$held = $false
$mutex = $null
$markerOwned = $false
$installationReturned = $false
function Get-AgreementOptions($command) {
    # Older WinGet modules accept agreements in non-interactive sessions without these switches.
    $parameters = (Get-Command $command -ErrorAction Stop).Parameters
    $options = @{}
    foreach ($name in @('AcceptSourceAgreements', 'AcceptPackageAgreements')) {
        if ($parameters.ContainsKey($name)) { $options[$name] = $true }
    }
    return $options
}
function Set-ProgramAccess {
    $programs = @{
        'Git.Git' = @('Git Bash', 'git-bash.exe', 'cmd', 'git.exe')
        'Microsoft.VisualStudioCode' = @('Visual Studio Code', 'Code.exe', 'bin', 'code.cmd')
        'EclipseFoundation.Eclipse.Java' = @('Eclipse IDE', 'eclipse\eclipse.exe', 'eclipse', 'eclipse.exe')
        'ArduinoSA.IDE.stable' = @('Arduino IDE', 'Arduino IDE.exe', '', 'Arduino IDE.exe')
    }
    if (-not $programs.ContainsKey([string]$config.package_id)) { return }
    if (-not $script:installedEntry) { throw 'Verified installation entry missing.' }
    $program = $programs[[string]$config.package_id]
    $root = [string]$script:installedEntry.InstallLocation
    if ($script:installedEntry.WinGetInstallerType -eq 'portable') {
        if (-not $root) {
            $packages = if ($config.scope -eq 'machine') { Join-Path $env:ProgramFiles 'WinGet\Packages' } else { Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages' }
            $root = Join-Path $packages ($config.package_id + '_Microsoft.Winget.Source_8wekyb3d8bbwe')
        }
    } elseif ($config.package_id -eq 'EclipseFoundation.Eclipse.Java') { throw 'Unsupported Eclipse installation layout.' }
    if (-not $root -or -not [IO.Path]::IsPathRooted($root) -or $root.StartsWith('\\')) { throw 'Verified local installation directory missing.' }
    $commandPath = if ($program[2]) { Join-Path $root $program[2] } else { $root }
    if (-not (Test-Path -LiteralPath (Join-Path $commandPath $program[3]) -PathType Leaf)) { throw 'Command executable missing.' }
    Set-ApplicationAccess @(@{name=($program[0] + ' (InstallONE)');target=(Join-Path $root $program[1]);arguments=''}) @($commandPath)
}

function Send-Result($status, $version = '', $scopeVerified = $null, $reason = '') {
    $launchReady = $null
    if ($status -in @('verified', 'installed', 'reused') -and $scopeVerified -eq $true -and
        $config.package_id -in @('Git.Git','Microsoft.VisualStudioCode','EclipseFoundation.Eclipse.Java','ArduinoSA.IDE.stable')) {
        try { Set-ProgramAccess; $launchReady = $true } catch {
            $launchReady = $false
            if ($config.action -eq 'install') { $status = 'verification_failed'; $reason = 'launch_failed' }
        }
    }
    $payload = @{status=$status; device_uuid=$actualUuid; version=$version; package_id=$config.package_id;
      scope=$config.scope; verification='package_inventory'; student_verified=$false}
    if ($scopeVerified -is [bool]) { $payload.scope_verified = $scopeVerified }
    if ($scopeVerified -eq $true -and $config.msi_release) { $payload.product_code = $config.msi_release.product_code }
    if ($launchReady -is [bool]) { $payload.launch_ready = $launchReady }
    if ($reason) { $payload.reason = $reason }
    $payload | ConvertTo-Json -Compress
}
function Test-InstalledVersion($package) {
    return ($package.InstalledVersion -ceq $config.version -or
        ($config.msi_release -and $package.InstalledVersion -ceq $config.msi_release.version))
}
function Test-InstalledScope($package) {
    $script:installedEntry = $null
    # Requested installer scope is not evidence of the existing installation's scope.
    try {
        $metadata = $package.GetPackageVersionInfo($config.version)
        if ($metadata.Id -cne $config.package_id) { return $false }
        $codes = @($metadata.ProductCodes)
        if ($codes.Count -gt 64) { return $false }
        $hive = if ($config.scope -eq 'machine') { 'HKEY_LOCAL_MACHINE' } else { 'HKEY_CURRENT_USER' }
        foreach ($code in $codes) {
            if (-not ($code -is [string]) -or -not $code -or $code.Length -gt 256 -or $code -match '[\\/:*?"<>|\x00-\x1f]' -or $code -in @('.', '..')) { return $false }
        }
        $inventoryVersion = $config.version
        if ($config.msi_release) {
            # WinGet lowercases MSI GUIDs; their letter case does not change product identity.
            if ($config.scope -cne $config.msi_release.scope -or $codes -notcontains $config.msi_release.product_code) { return $false }
            $codes = @($config.msi_release.product_code)
            $inventoryVersion = $config.msi_release.version
        }
        # These Inno installers omit ProductCode in WinGet; use their stable uninstall IDs.
        if ($codes.Count -eq 0) {
            if ($config.package_id -ceq 'Git.Git') { $codes = @('Git_is1') }
            if ($config.package_id -ceq 'Microsoft.VisualStudioCode') {
                $codes = if ($config.scope -eq 'machine') {
                    @('{EA457B21-F73E-494C-ACAB-524FDE069978}_is1', '{A5270FC5-65AD-483E-AC30-2C276B63D0AC}_is1')
                } else {
                    @('{771FD6B0-FA20-440A-A002-3B3BAC16DC50}_is1', '{D9E514E7-1A56-452D-9337-2990C0DC4310}_is1')
                }
            }
        }
        $portableCode = $config.package_id + '_Microsoft.Winget.Source_8wekyb3d8bbwe'
        $uninstallCodes = if ($config.msi_release) { $codes } else { @($codes) + @($portableCode) }
        foreach ($view in @('SOFTWARE', 'SOFTWARE\WOW6432Node')) {
            foreach ($code in $uninstallCodes) {
                $path = 'Registry::' + $hive + '\' + $view + '\Microsoft\Windows\CurrentVersion\Uninstall\' + $code
                $entry = Get-ItemProperty -LiteralPath $path -ErrorAction SilentlyContinue
                if ($entry -and $entry.DisplayVersion -ceq $inventoryVersion) {
                    if ($code -cne $portableCode -or ($entry.WinGetPackageIdentifier -ceq $config.package_id -and
                        $entry.WinGetSourceIdentifier -ceq 'Microsoft.Winget.Source_8wekyb3d8bbwe' -and
                        $entry.WinGetInstallerType -ceq 'portable')) { $script:installedEntry = $entry; return $true }
                }
            }
        }
    } catch { return $false }
    # Other packages without exact identity, version and hive evidence remain unverified.
    return $false
}
try {
    $actualUuid = (Get-CimInstance Win32_ComputerSystemProduct).UUID.ToLowerInvariant()
    if ($actualUuid -ne $config.device_uuid) { Send-Result 'identity_mismatch'; exit 0 }
    if (-not [Environment]::Is64BitOperatingSystem) { Send-Result 'unsupported_os'; exit 0 }
    if (-not (Get-Module -ListAvailable Microsoft.WinGet.Client)) { Send-Result 'package_manager_missing'; exit 0 }
    Import-Module Microsoft.WinGet.Client
    if ($config.action -eq 'search') {
        $agreements = Get-AgreementOptions 'Find-WinGetPackage'
        $packages = @(Find-WinGetPackage -Query $config.query -Source winget -Count 20 @agreements | ForEach-Object {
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
        $agreements = Get-AgreementOptions 'Find-WinGetPackage'
        Find-WinGetPackage -Id $config.package_id -MatchOption Equals -Source winget @agreements | Out-Null
        Send-Result 'ready'; exit 0
    }
    $getAgreements = Get-AgreementOptions 'Get-WinGetPackage'
    $installed = @(Get-WinGetPackage -Id $config.package_id -MatchOption Equals -Source winget @getAgreements)
    if ($installed.Count -gt 0) {
        if ($installed.Count -ne 1) { Send-Result 'invalid' '' $null 'inventory_ambiguous'; exit 0 }
        if (-not (Test-InstalledVersion $installed[0])) { Send-Result 'invalid' $installed[0].InstalledVersion $null 'version_mismatch'; exit 0 }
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
    $installAgreements = Get-AgreementOptions 'Install-WinGetPackage'
    $result = Install-WinGetPackage -Id $config.package_id -MatchOption Equals -Source winget -Version $config.version -Scope $scope -Mode Silent @installAgreements
    $installationReturned = $true
    if ($result.RebootRequired) {
        $installationReturned = $false
        Send-Result 'reboot_required'; exit 0
    }
    if ($result.Status.ToString() -ne 'Ok') { Send-Result 'install_failed'; exit 0 }
    $installed = @(Get-WinGetPackage -Id $config.package_id -MatchOption Equals -Source winget @getAgreements)
    if ($installed.Count -eq 0) { Send-Result 'verification_failed' '' $null 'inventory_missing'; exit 0 }
    if ($installed.Count -ne 1) { Send-Result 'verification_failed' '' $null 'inventory_ambiguous'; exit 0 }
    if (-not (Test-InstalledVersion $installed[0])) { Send-Result 'verification_failed' $installed[0].InstalledVersion $null 'version_mismatch'; exit 0 }
    Send-Result 'installed' $installed[0].InstalledVersion (Test-InstalledScope $installed[0])
} catch {
    # An exception may hide an installer still running; retain its marker and lock.
    Send-Result 'unknown'
} finally {
    if ($markerOwned -and $installationReturned) { Remove-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue }
    if ($held) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
}
