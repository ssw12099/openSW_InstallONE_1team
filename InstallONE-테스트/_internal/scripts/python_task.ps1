# Only registered Windows VMs run this fixed procedure; $config is server-owned JSON.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$mutex = $null
$held = $false
$installer = $null
$process = $null
$markerOwned = $false
$rebootRequired = $false
$stage = 'verification_failed'
$launchReady = $false
$failureReason = ''
function Send-Result($status, $version = '', $example = '', $pip = '') {
    @{status=$status; version=$version; example=$example; pip=$pip; device_uuid=$actualUuid;
      scope=$config.scope; student_verified=$false; launch_ready=$launchReady; reason=$failureReason;
      installer_exit_code=$(if ($process -and $process.HasExited) { $process.ExitCode } else { $null })} | ConvertTo-Json -Compress
}
try {
    $actualUuid = (Get-CimInstance Win32_ComputerSystemProduct).UUID.ToLowerInvariant()
    if ($actualUuid -ne $config.device_uuid) { Send-Result 'identity_mismatch'; exit 0 }
    if (-not [Environment]::Is64BitOperatingSystem -or $PSVersionTable.PSVersion.Major -lt 5) { Send-Result 'unsupported_os'; exit 0 }
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if ($config.scope -eq 'machine' -and -not $isAdmin) { Send-Result 'permission_failed'; exit 0 }
    $root = if ($config.scope -eq 'machine') { $env:ProgramFiles } else { $env:LOCALAPPDATA }
    if (-not $root -or -not (Test-Path -LiteralPath $root)) { Send-Result 'permission_failed'; exit 0 }
    $target = Join-Path $root $config.target
    $python = Join-Path $target 'python.exe'
    $marker = Join-Path (Split-Path $target -Parent) 'install-python.active.json'
    $mutex = New-Object Threading.Mutex($false, 'Global\InstallONE.Python')
    try { $held = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $held = $true }
    if (-not $held -or (Test-Path -LiteralPath $marker)) { Send-Result 'busy'; exit 0 }
    if ($config.action -eq 'readiness') {
        $stage = 'permission_failed'
        $parent = Split-Path $target -Parent
        $writeRoot = if (Test-Path -LiteralPath $parent) { $parent } else { $root }
        $probeFile = Join-Path $writeRoot ('installone-check-' + [guid]::NewGuid().ToString() + '.tmp')
        $probeOwned = $false
        try {
            $stream = [IO.File]::Open($probeFile, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
            $probeOwned = $true
            $stream.Dispose()
        } finally {
            if ($probeOwned) { Remove-Item -LiteralPath $probeFile -Force }
        }
        Send-Result 'ready'; exit 0
    }
    $reused = Test-Path -LiteralPath $python
    if (-not $reused) {
        if (Test-Path -LiteralPath $target) { Send-Result 'invalid'; exit 0 }
        if ($config.action -eq 'probe') { Send-Result 'missing'; exit 0 }
        if ($config.action -ne 'install') { throw 'Invalid action' }
        $stage = 'install_failed'
        [IO.Directory]::CreateDirectory((Split-Path $target -Parent)) | Out-Null
        @{started=[DateTime]::UtcNow.ToString('o'); powershell_pid=$PID} | ConvertTo-Json | Set-Content -LiteralPath $marker -Encoding UTF8
        $markerOwned = $true
        $installer = Join-Path $env:TEMP ('installone-' + [guid]::NewGuid().ToString() + '.exe')
        Invoke-WebRequest -UseBasicParsing -Uri $config.source -OutFile $installer
        $signature = Get-AuthenticodeSignature -LiteralPath $installer
        if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'O=Python Software Foundation(?:,|$)') { throw 'Invalid signature' }
        $allUsers = if ($config.scope -eq 'machine') { 1 } else { 0 }
        $arguments = '/quiet /norestart InstallAllUsers=' + $allUsers + ' Include_launcher=0 Include_test=0 PrependPath=0 AssociateFiles=0 Shortcuts=0 Include_pip=1 Include_tcltk=1 TargetDir="' + $target + '"'
        $process = Start-Process -FilePath $installer -ArgumentList $arguments -PassThru -WindowStyle Hidden
        @{started=[DateTime]::UtcNow.ToString('o'); powershell_pid=$PID; installer_pid=$process.Id} | ConvertTo-Json | Set-Content -LiteralPath $marker -Encoding UTF8
        $process.WaitForExit()
        $rebootRequired = $process.ExitCode -eq 3010
        if ($rebootRequired) { Send-Result 'reboot_required'; exit 0 }
        if ($process.ExitCode -ne 0) { throw 'Installer failed' }
    }
    $stage = 'verification_failed'
    $version = & $python -I -c 'import platform; print(platform.python_version())'
    if ($LASTEXITCODE -ne 0 -or $version -ne $config.version) { throw 'Version mismatch' }
    $example = & $python -I -c 'print(sum([20,22]))'
    if ($LASTEXITCODE -ne 0 -or $example -ne '42') { throw 'Example mismatch' }
    $pip = & $python -I -m pip --version
    if ($LASTEXITCODE -ne 0 -or $pip -notmatch '^pip [0-9]') { throw 'pip missing' }
    try {
        if (-not (Test-Path -LiteralPath (Join-Path $target 'Lib\idlelib\__main__.py') -PathType Leaf)) { throw 'IDLE missing.' }
        Set-ApplicationAccess @(
            @{name=('Python ' + $config.version + ' (InstallONE)');target=$python;arguments=''},
            @{name=('IDLE ' + $config.version + ' (InstallONE)');target=(Join-Path $target 'pythonw.exe');arguments='-m idlelib'}
        ) @($target, (Join-Path $target 'Scripts'))
        $launchReady = $true
    } catch {
        if ($config.action -eq 'install') { $failureReason = 'launch_failed'; throw }
    }
    $status = if ($config.action -eq 'probe') { 'verified' } elseif ($reused) { 'reused' } else { 'installed' }
    $pipVersion = ($pip -split ' ')[1]
    Send-Result $status $version $example $pipVersion
} catch {
    if ($process -and -not $process.HasExited) { Send-Result 'busy' } else { Send-Result $stage }
} finally {
    # Remove only this invocation's files, never while its installer is running.
    if (-not $process -or $process.HasExited) {
        if ($markerOwned -and -not $rebootRequired -and (Test-Path -LiteralPath $marker)) { Remove-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue }
        if ($installer -and (Test-Path -LiteralPath $installer)) { Remove-Item -LiteralPath $installer -Force -ErrorAction SilentlyContinue }
    }
    if ($held) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
}
