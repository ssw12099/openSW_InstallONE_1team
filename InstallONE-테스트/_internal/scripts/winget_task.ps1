# Fixed WinGet adapter. The caller supplies data, never executable PowerShell.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$WarningPreference = 'SilentlyContinue'
$InformationPreference = 'SilentlyContinue'
$held = $false
$mutex = $null
$markerOwned = $false
$installationReturned = $false
$recoverMarker = $false
# SSH runs in session 0, where WinGet's out-of-process COM server can fail to activate.
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
function Invoke-WinGetCli([string[]]$Arguments) {
    & winget.exe @Arguments --disable-interactivity --accept-source-agreements 2>&1 | Out-Null
    return $LASTEXITCODE
}
function Get-MarkerBlock {
    try {
        $saved = Get-Content -LiteralPath $marker -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($saved.package -cne $config.package_id -or $saved.powershell_pid -isnot [int] -or $saved.powershell_pid -le 0) { return 'marker_unverified' }
        $started = [DateTime]::Parse($saved.started).ToUniversalTime()
        if ($started -gt [DateTime]::UtcNow) { return 'marker_unverified' }
        $rebooted = (Get-CimInstance Win32_OperatingSystem -ErrorAction Stop).LastBootUpTime.ToUniversalTime() -gt $started
        $processes = @(Get-CimInstance Win32_Process -ErrorAction Stop)
        $installerFolder = (Join-Path $env:TEMP 'WinGet') + '\'
        if (@($processes | Where-Object {
            (-not $rebooted -and ($_.ProcessId -eq $saved.powershell_pid -or $_.ParentProcessId -eq $saved.powershell_pid)) -or
            $_.Name -match '^(winget|msiexec|VSCodeSetup.*|CodeSetup.*|Git-.*|arduino-ide_.*|Arduino.*Setup.*|eclipse-inst.*)\.(exe|tmp)$' -or
            ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($installerFolder, [StringComparison]::OrdinalIgnoreCase))
        }).Count) { return 'installer_running' }
        if (-not $rebooted) {
            if ($saved.reboot_required -eq $true) { return 'reboot_required' }
            # A legacy/lost response has no terminal receipt; a reboot proves its old processes ended.
            if ($saved.completed -isnot [bool] -or $saved.completed -ne $true -or $saved.reboot_required -isnot [bool] -or $saved.reboot_required -ne $false) { return 'marker_unverified' }
        }
        if ($config.action -ne 'probe') { return 'recheck_required' }
        return ''
    } catch { return 'marker_unverified' }
}
function Get-InstalledPackages {
    $file = Join-Path $env:TEMP ('installone-inventory-' + [guid]::NewGuid().ToString('N') + '.json')
    try {
        $code = Invoke-WinGetCli @('export','--output',$file,'--include-versions','--source','winget')
        if ($code -ne 0) { throw 'WinGet inventory unavailable' }
        $inventory = Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($inventory.Sources -isnot [array]) { throw 'WinGet inventory sources invalid' }
        foreach ($source in $inventory.Sources) {
            if ($source.SourceDetails.Identifier -cne 'Microsoft.Winget.Source_8wekyb3d8bbwe') { throw 'Unexpected inventory source' }
            if ($source.Packages -isnot [array]) { throw 'WinGet inventory packages invalid' }
            foreach ($package in $source.Packages) {
                if ($package.PackageIdentifier -ceq $config.package_id) {
                    if (-not $package.Version) { throw 'Installed version missing' }
                    [pscustomobject]@{InstalledVersion=$package.Version}
                }
            }
        }
    } finally { Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue }
}
function Get-WinGetRows([string[]]$Lines) {
    # Column headings are localized; the table divider and pinned identifiers are not.
    $table = $false
    foreach ($line in $Lines) {
        if ($line.Trim() -match '^-{3,}$') { $table = $true; continue }
        if ($table -and $line.Trim()) { $line.Trim() }
    }
    if (-not $table) { throw 'WinGet table missing' }
}
function Find-ProgramPackages {
    $packages = [ordered]@{}
    # shortcut: WinGet has no JSON search output; reject changed/truncated rows until a structured API works over SSH.
    $filter = if ($config.package_id) { @('--id',$config.package_id,'--exact') } else { @('--query',$config.query) }
    $lines = @(& winget.exe search @filter --source winget --count 20 --disable-interactivity --accept-source-agreements 2>&1)
    if ($LASTEXITCODE -eq -1978335212) { return } # No applications found.
    if ($LASTEXITCODE -ne 0) { throw 'WinGet search failed' }
    foreach ($row in (Get-WinGetRows $lines)) {
        if ($row -notmatch '^(?<name>.+?)\s+(?<id>[A-Za-z0-9][A-Za-z0-9._+-]{1,100})\s+(?<version>[A-Za-z0-9][A-Za-z0-9._+-]{0,63})(?:\s+[^\s:]+:.*)?$') { throw 'WinGet search row invalid' }
        $id = $Matches.id; $name = $Matches.name.Trim()
        if ($packages.Contains($id)) { continue }
        $versions = @($Matches.version)
        # Fetch history only for the selected result; broad searches must not download 20 histories.
        if ($config.package_id) {
            if ($id -cne $config.package_id) { throw 'Exact search identity mismatch' }
            $versionsOutput = @(& winget.exe show --id $id --exact --versions --source winget --disable-interactivity --accept-source-agreements 2>&1)
            if ($LASTEXITCODE -ne 0) { throw 'WinGet versions failed' }
            $versions = @(Get-WinGetRows $versionsOutput | Where-Object { $_ -cmatch '^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$' -and $_ -notin @('Unknown','Latest') } | Select-Object -First 20)
        }
        $versions = @($versions | Where-Object { $_ -notin @('Unknown','Latest') })
        if (-not $versions.Count) { throw 'No pinned versions available' }
        $packages[$id] = @{name=$name; package_id=$id; versions=$versions}
        if ($packages.Count -eq 20) { return $packages.Values }
    }
    return $packages.Values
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
        if (-not $config.msi_release -and $config.package_id -notin @('Git.Git','Microsoft.VisualStudioCode','EclipseFoundation.Eclipse.Java','ArduinoSA.IDE.stable')) {
            # Exact inventory/version was checked above; ask WinGet for the installed scope, not installer scope.
            $scope = if ($config.scope -eq 'machine') { 'machine' } else { 'user' }
            return (Invoke-WinGetCli @('list','--id',$config.package_id,'--exact','--scope',$scope,'--source','winget')) -eq 0
        }
        $codes = @()
        if ($config.msi_release) { $codes = @($config.msi_release.product_code) }
        # Official Arduino 2.3.11 manifest: NSIS and MSI uninstall identities, not display names.
        elseif ($config.package_id -ceq 'ArduinoSA.IDE.stable' -and $config.version -ceq '2.3.11') {
            $codes = @('459fc68c-eb53-59f8-8957-9913bc627af3','{D1F2C8BA-8149-43F6-8500-4CDAD83C2E51}')
        }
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
    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) { Send-Result 'package_manager_missing'; exit 0 }
    if ($config.action -eq 'search') {
        [Console]::Error.WriteLine('INSTALLONE_WINGET_CHECK')
        $packages = @(Find-ProgramPackages)
        @{status='found'; device_uuid=$actualUuid; packages=$packages} | ConvertTo-Json -Depth 5 -Compress
        exit 0
    }
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if ($config.scope -eq 'machine' -and -not $isAdmin) { Send-Result 'permission_failed'; exit 0 }
    $root = Join-Path $env:LOCALAPPDATA 'InstallONE'
    $marker = Join-Path $root 'winget.active.json'
    $mutex = New-Object Threading.Mutex($false, 'Global\InstallONE.WinGet')
    try { $held = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $held = $true }
    if (-not $held) { Send-Result 'busy' '' $null 'installer_running'; exit 0 }
    if (Test-Path -LiteralPath $marker) {
        $block = Get-MarkerBlock
        if ($block) { Send-Result 'busy' '' $null $block; exit 0 }
        $recoverMarker = $true
    }
    [Console]::Error.WriteLine('INSTALLONE_WINGET_CHECK')
    if ($config.action -eq 'readiness') {
        $code = Invoke-WinGetCli @('show','--id',$config.package_id,'--exact','--version',$config.version,'--source','winget')
        if ($code -ne 0) { Send-Result 'unknown' '' $null 'package_manager_error'; exit 0 }
        Send-Result 'ready'; exit 0
    }
    $installed = @(Get-InstalledPackages)
    # Only a successful inventory query after process/receipt checks clears an ended operation.
    if ($recoverMarker) { Remove-Item -LiteralPath $marker -Force }
    if ($installed.Count -gt 0) {
        if ($installed.Count -ne 1) { Send-Result 'invalid' '' $null 'inventory_ambiguous'; exit 0 }
        if (-not (Test-InstalledVersion $installed[0])) { Send-Result 'invalid' $installed[0].InstalledVersion $null 'version_mismatch'; exit 0 }
        $status = if ($config.action -eq 'probe') { 'verified' } else { 'reused' }
        Send-Result $status $installed[0].InstalledVersion (Test-InstalledScope $installed[0]); exit 0
    }
    if ($config.action -eq 'probe') { Send-Result 'missing'; exit 0 }
    if ($config.action -ne 'install') { throw 'Invalid action' }
    [IO.Directory]::CreateDirectory($root) | Out-Null
    $operation = @{started=[DateTime]::UtcNow.ToString('o'); powershell_pid=$PID; package=$config.package_id; completed=$false; reboot_required=$false}
    $operation | ConvertTo-Json | Set-Content -LiteralPath $marker -Encoding UTF8
    $markerOwned = $true
    # No Force, overrides, hash bypass, update or reboot flags are accepted.
    $cliScope = if ($config.scope -eq 'machine') { 'machine' } else { 'user' }
    $code = Invoke-WinGetCli @('install','--id',$config.package_id,'--exact','--version',$config.version,'--source','winget','--scope',$cliScope,'--silent','--accept-package-agreements','--no-upgrade')
    $result = [pscustomobject]@{Status=$(if ($code -eq 0) {'Ok'} else {'Error'});RebootRequired=($code -in @(-1978334967,-1978334966,-1978334965))}
    $operation.completed = $true
    $operation.reboot_required = [bool]$result.RebootRequired
    $operation.exit_code = $code
    $operation | ConvertTo-Json | Set-Content -LiteralPath $marker -Encoding UTF8
    if ($code -ne 0 -and -not $result.RebootRequired) {
        # A failed CLI process does not prove that its installer has exited.
        Send-Result 'unknown' '' $null 'package_manager_error'; exit 0
    }
    $installationReturned = $true
    if ($result.RebootRequired) {
        $installationReturned = $false
        Send-Result 'reboot_required'; exit 0
    }
    if ($result.Status.ToString() -ne 'Ok') { Send-Result 'install_failed'; exit 0 }
    $installed = @(Get-InstalledPackages)
    if ($installed.Count -eq 0) { Send-Result 'verification_failed' '' $null 'inventory_missing'; exit 0 }
    if ($installed.Count -ne 1) { Send-Result 'verification_failed' '' $null 'inventory_ambiguous'; exit 0 }
    if (-not (Test-InstalledVersion $installed[0])) { Send-Result 'verification_failed' $installed[0].InstalledVersion $null 'version_mismatch'; exit 0 }
    Send-Result 'installed' $installed[0].InstalledVersion (Test-InstalledScope $installed[0])
} catch {
    # An exception may hide an installer still running; retain its marker and lock.
    Send-Result 'unknown' '' $null 'package_manager_error'
} finally {
    if ($markerOwned -and $installationReturned) { Remove-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue }
    if ($held) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
}
