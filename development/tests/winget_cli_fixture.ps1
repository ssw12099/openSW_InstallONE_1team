param([string]$TaskPath,[string]$Root,[string]$Scenario)
$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$env:LOCALAPPDATA=$Root; $env:TEMP=$Root
$config=[pscustomobject]@{package_id='Git.Git';version='2.56.1';scope='machine';action='install';device_uuid='fixture'}
$script:installed=$Scenario -in @('reused','wrong-version','wrong-scope','duplicate')
$script:installs=0
if ($Scenario.StartsWith('generic-')) {
    $config.package_id='VideoLAN.VLC'; $config.version='3.0.24'
    $script:installed=$Scenario -ne 'generic-new'
    if ($Scenario -eq 'generic-user') { $config.scope='remote_user' }
}
$markerScenario=$Scenario.StartsWith('marker-')
if($markerScenario) {
    $config.action=if($Scenario -eq 'marker-readiness'){'readiness'}else{'probe'}
    $script:installed=$Scenario -ne 'marker-missing'
    $saved=@{started=[DateTime]::UtcNow.AddMinutes(-5).ToString('o');powershell_pid=123456;package='Git.Git';completed=$true;reboot_required=$false}
    if($Scenario -in @('marker-legacy','marker-after-reboot')){$saved.Remove('completed')}
    if($Scenario -in @('marker-reboot','marker-reboot-finished')){$saved.reboot_required=$true}
    if($Scenario -eq 'marker-other-package'){$saved.package='Other.Package'}
    if($Scenario -eq 'marker-invalid-receipt'){$saved.completed='true'}
    [IO.Directory]::CreateDirectory((Join-Path $Root 'InstallONE'))|Out-Null
    $saved|ConvertTo-Json|Set-Content (Join-Path $Root 'InstallONE\winget.active.json') -Encoding UTF8
}
function Get-CimInstance { param($ClassName,$ErrorAction)
    switch($ClassName) {
        'Win32_ComputerSystemProduct' {[pscustomobject]@{UUID='fixture'}}
        'Win32_OperatingSystem' {[pscustomobject]@{LastBootUpTime=$(if($Scenario -in @('marker-after-reboot','marker-reboot-finished')){[DateTime]::UtcNow.AddMinutes(-1)}else{[DateTime]::UtcNow.AddDays(-1)})}}
        'Win32_Process' {
            if($Scenario -eq 'marker-process-error'){throw 'Process query failed'}
            if($Scenario -eq 'marker-owner'){[pscustomobject]@{ProcessId=123456;ParentProcessId=0;Name='powershell.exe'}}
            if($Scenario -eq 'marker-child'){[pscustomobject]@{ProcessId=123457;ParentProcessId=123456;Name='unknown.exe'}}
            if($Scenario -eq 'marker-installer'){[pscustomobject]@{ProcessId=123458;ParentProcessId=0;Name='VSCodeSetup-x64.tmp'}}
            if($Scenario -eq 'marker-extracted'){[pscustomobject]@{ProcessId=123458;ParentProcessId=0;Name='setup.exe';ExecutablePath=(Join-Path $env:TEMP 'WinGet\Package\setup.exe')}}
            if($Scenario -eq 'marker-unrelated'){[pscustomobject]@{ProcessId=123458;ParentProcessId=0;Name='setup.exe';ExecutablePath='C:\Program Files (x86)\Microsoft\Edge\Installer\setup.exe'}}
        }
    }
}
function Import-Module { throw 'SSH tasks must not activate the COM server' }
function Get-ItemProperty { param($LiteralPath,$ErrorAction)
    if ($script:installed -and $Scenario -ne 'wrong-scope' -and $LiteralPath -ceq 'Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Git_is1') {
        [pscustomobject]@{DisplayVersion='2.56.1';InstallLocation='C:\fixture\Git'}
    }
}
function winget.exe {
    $arguments=@($args)
    if ($arguments -notcontains '--disable-interactivity' -or $arguments -notcontains '--accept-source-agreements') { throw 'Interactive command' }
    if ($arguments -contains '--force' -or $arguments -contains '--allow-reboot' -or $arguments -contains '--ignore-security-hash') { throw 'Unsafe command' }
    $global:LASTEXITCODE=0
    switch ($arguments[0]) {
        'export' {
            $file=$arguments[$arguments.IndexOf('--output')+1]
            if ($Scenario -in @('inventory-error','marker-inventory-error')) { $global:LASTEXITCODE=1;return }
            $packages=@()
            if ($script:installed) {
                $packages+=@{PackageIdentifier=$config.package_id;Version=$(if($Scenario -in @('wrong-version','marker-wrong-version','generic-wrong-version')) {'2.50.0'} else {$config.version})}
                if ($Scenario -eq 'duplicate') { $packages+=$packages[0] }
            }
            $source=if($Scenario -eq 'wrong-source') {'Other.Source'} else {'Microsoft.Winget.Source_8wekyb3d8bbwe'}
            $inventory=@{Sources=@(@{SourceDetails=@{Identifier=$source};Packages=$packages})}
            if ($Scenario -eq 'empty-sources' -and -not $script:installed) { $inventory.Sources=@() }
            if ($Scenario -eq 'missing-sources') { $inventory=@{} }
            if ($Scenario -eq 'malformed-packages') { $inventory.Sources[0].Packages=@{} }
            $inventory | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $file -Encoding UTF8
        }
        'install' {
            $script:installs++
            foreach($pair in @(@('--id',$config.package_id),@('--version',$config.version),@('--source','winget'),@('--scope','machine'))) {
                if ($arguments[$arguments.IndexOf($pair[0])+1] -cne $pair[1]) { throw 'Unpinned installation' }
            }
            foreach($flag in @('--exact','--silent','--no-upgrade','--accept-package-agreements')) { if($arguments -notcontains $flag){throw 'Missing install constraint'} }
            if($Scenario -eq 'restart') { $global:LASTEXITCODE=-1978334967; return }
            if($Scenario -eq 'install-error') { $global:LASTEXITCODE=1; return }
            $script:installed=$true
        }
        'list' {
            if ($Scenario -eq 'generic-wrong-version') { throw 'Scope checked before exact version' }
            $scope=if($config.scope -eq 'machine'){'machine'}else{'user'}
            foreach($pair in @(@('--id',$config.package_id),@('--source','winget'),@('--scope',$scope))) {
                if ($arguments[$arguments.IndexOf($pair[0])+1] -cne $pair[1]) { throw 'Wrong installed scope filter' }
            }
            if ($arguments -notcontains '--exact') { throw 'Must match exact package' }
            if ($Scenario -eq 'generic-wrong-scope') { $global:LASTEXITCODE=-1978335212 }
            if ($Scenario -eq 'generic-scope-error') { $global:LASTEXITCODE=1 }
        }
        default { throw 'Unexpected command' }
    }
}
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText($TaskPath),[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'Parse failure'}
foreach($statement in $ast.EndBlock.Statements) {
    if($statement -is [Management.Automation.Language.TryStatementAst]){break}
    . ([scriptblock]::Create($statement.Extent.Text))
}
function Set-ProgramAccess { }
$task=@($ast.EndBlock.Statements | Where-Object {$_ -is [Management.Automation.Language.TryStatementAst]})[0].Extent.Text
# The fixture exercises installation decisions without requiring the test runner to be an administrator.
$task=$task -replace '\$isAdmin = [^\r\n]+', '$isAdmin = $true'
try { & ([scriptblock]::Create($task)) } finally {
    @{installs=$script:installs;marker=(Test-Path -LiteralPath (Join-Path $Root 'InstallONE\winget.active.json'));inventoryFiles=@(Get-ChildItem -LiteralPath $Root -Filter 'installone-inventory-*.json').Count} | ConvertTo-Json -Compress
}
