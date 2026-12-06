# Shared by the fixed Python and WinGet adapters; no application is launched here.
function Assert-PlainPath($path) {
    for ($part = $path; $part; $part = Split-Path -Path $part -Parent) {
        if ((Test-Path -LiteralPath $part) -and ((Get-Item -LiteralPath $part -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'Launch paths must not contain links or junctions.'
        }
    }
}
function Set-StartMenuShortcut($target, $shortcut, [string]$Arguments='', [bool]$Apply=$true) {
    Assert-PlainPath $target
    Assert-PlainPath $shortcut
    if (-not (Test-Path -LiteralPath $target -PathType Leaf)) { throw 'Program executable missing.' }
    $target = (Get-Item -LiteralPath $target).FullName
    $shell = New-Object -ComObject WScript.Shell
    $link = $null
    try {
        $exists = Test-Path -LiteralPath $shortcut
        if (-not $exists -and -not $Apply) { throw 'Start menu shortcut missing.' }
        if (-not $exists) { [IO.Directory]::CreateDirectory((Split-Path -Path $shortcut -Parent)) | Out-Null }
        $link = $shell.CreateShortcut($shortcut)
        if ($exists) {
            if ($link.TargetPath -ine $target -or $link.Arguments -cne $Arguments -or $link.WorkingDirectory -ine (Split-Path $target -Parent)) { throw 'Existing shortcut belongs to another command.' }
            return
        }
        $link.TargetPath = $target
        $link.Arguments = $Arguments
        $link.WorkingDirectory = Split-Path -Path $target -Parent
        $link.IconLocation = $target + ',0'
        $link.Save()
        $saved = $shell.CreateShortcut($shortcut)
        try {
            if ($saved.TargetPath -ine $target -or $saved.Arguments -cne $Arguments) { throw 'Shortcut could not be verified.' }
        } finally { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($saved) }
    } finally {
        if ($link) { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($link) }
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($shell)
    }
}
function Merge-LaunchPath([string]$Current, [string[]]$Directories) {
    $wanted = @($Directories | ForEach-Object { [IO.Path]::GetFullPath($_).TrimEnd('\') } | Select-Object -Unique)
    $remaining = @(if ($Current) { $Current -split ';' | Where-Object {
        [Environment]::ExpandEnvironmentVariables($_.Trim().Trim('"')).TrimEnd('\') -notin $wanted
    } })
    return (@($wanted) + $remaining) -join ';'
}
function Set-ApplicationAccess([array]$Links, [string[]]$Paths) {
    $apply = $config.action -eq 'install'
    $menu = [Environment]::GetFolderPath($(if ($config.scope -eq 'machine') { 'CommonPrograms' } else { 'Programs' }))
    if (-not $menu) { throw 'Start menu location unavailable.' }
    foreach ($entry in $Links) {
        Set-StartMenuShortcut $entry.target (Join-Path $menu ('InstallONE\' + $entry.name + '.lnk')) $entry.arguments $apply
    }
    foreach ($directory in $Paths) {
        Assert-PlainPath $directory
        if (-not (Test-Path -LiteralPath $directory -PathType Container)) { throw 'Command directory missing.' }
    }
    $base = if ($config.scope -eq 'machine') { [Microsoft.Win32.Registry]::LocalMachine } else { [Microsoft.Win32.Registry]::CurrentUser }
    $key = $null; $held = $false
    $mutex = [Threading.Mutex]::new($false, 'Global\InstallONE.EnvironmentPath')
    try {
        try { $held = $mutex.WaitOne(10000) } catch [Threading.AbandonedMutexException] { $held = $true }
        if (-not $held) { throw 'Environment update busy.' }
        $location = if ($config.scope -eq 'machine') { 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment' } else { 'Environment' }
        $key = if ($apply) { $base.CreateSubKey($location) } else { $base.OpenSubKey($location) }
        if (-not $key) { throw 'Environment key missing.' }
        $current = [string]$key.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        $updated = Merge-LaunchPath $current $Paths
        if ($updated.Length -gt 32760) { throw 'PATH is too long; existing entries were preserved.' }
        if ($apply -and $updated -cne $current) {
            $key.SetValue('Path', $updated, [Microsoft.Win32.RegistryValueKind]::ExpandString)
            if ([string]$key.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames) -cne $updated) { throw 'PATH write verification failed.' }
            # Explorer receives the change; already-open terminals still need to be reopened.
            if (-not ('InstallONE.EnvironmentNotice' -as [type])) {
                Add-Type -TypeDefinition 'namespace InstallONE { public static class EnvironmentNotice { [System.Runtime.InteropServices.DllImport("user32.dll", CharSet=System.Runtime.InteropServices.CharSet.Unicode)] public static extern System.IntPtr SendMessageTimeout(System.IntPtr h, uint m, System.IntPtr w, string l, uint f, uint t, out System.IntPtr r); } }'
            }
            $result = [IntPtr]::Zero
            [void][InstallONE.EnvironmentNotice]::SendMessageTimeout([IntPtr]0xffff, 0x1a, [IntPtr]::Zero, 'Environment', 2, 1000, [ref]$result)
        } elseif (-not $apply) {
            $present = @($current -split ';' | ForEach-Object { [Environment]::ExpandEnvironmentVariables($_.Trim().Trim('"')).TrimEnd('\') })
            if (@($Paths | Where-Object { $_.TrimEnd('\') -notin $present }).Count) { throw 'Command PATH entries missing.' }
        }
    } finally {
        if ($key) { $key.Dispose() }
        if ($held) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}
