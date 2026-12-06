param([string]$TaskPath)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseInput([IO.File]::ReadAllText($TaskPath),[ref]$tokens,[ref]$errors)
foreach($name in @('Get-WinGetRows','Find-ProgramPackages')) {
    $fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true)
    . ([scriptblock]::Create($fn.Extent.Text))
}
$config=[pscustomobject]@{query='VLC & $(exit) "quoted"'}
function winget.exe {
    $arguments=@($args)
    foreach($flag in @('--source','--disable-interactivity','--accept-source-agreements')) {
        if($arguments -notcontains $flag){throw 'Missing search constraint'}
    }
    if($arguments[$arguments.IndexOf('--source')+1] -cne 'winget'){throw 'Wrong source'}
    $global:LASTEXITCODE=0
    switch($arguments[0]) {
        'search' {
            if($config.package_id) {
                if($arguments -notcontains '--exact' -or $arguments[$arguments.IndexOf('--id')+1] -cne $config.package_id){throw 'Wrong exact search'}
            } elseif($arguments[$arguments.IndexOf('--query')+1] -cne $config.query){throw 'Query was not a single argument'}
            if($arguments[$arguments.IndexOf('--count')+1] -ne '20'){throw 'Unbounded search'}
            if($script:scenario -eq 'empty'){$global:LASTEXITCODE=-1978335212;return}
            if($script:scenario -eq 'network-error'){$global:LASTEXITCODE=1;return}
            if($script:scenario -eq 'no-table'){'Unexpected output';return}
            '  - '; '이름 ID 버전 일치'; '--------------------------------------------'
            switch($script:scenario) {
                'truncated' {'Name Publisher.Trunca… 1.0'}
                'bad-id' {'Name Package;&calc 1.0'}
                'limit' {1..20 | ForEach-Object {"Package $_ Publisher.App$_ 1.0"};'Additional results omitted.'}
                default {
                    'VLC media player VideoLAN.VLC 3.0.24 별칭: vlc'
                    if(-not $config.package_id){'한글  프로그램 VideoLAN.Korean 1.2';'VLC media player VideoLAN.VLC 3.0.24'}
                }
            }
        }
        'show' {
            if(-not $config.package_id){throw 'Broad search fetched version history'}
            if($arguments -notcontains '--exact' -or $arguments -notcontains '--versions'){throw 'Unpinned catalog request'}
            if($script:scenario -eq 'versions-error'){$global:LASTEXITCODE=1;return}
            'Found package'; 'Version'; '--------'
            if($script:scenario -eq 'bad-versions'){'Unknown';'latest';'1.0;calc';return}
            '3.0.24'; '3.0.23'; 'Unknown'; '1.0;calc'; '1.2-beta+3'
            1..25 | ForEach-Object {"0.0.$_"}
        }
        default {throw 'Search must not install or change a PC'}
    }
}
foreach($scenario in @('normal','empty','limit','network-error','no-table','truncated','bad-id','versions','versions-error','bad-versions','wrong-exact-id')) {
    $script:scenario=$scenario
    $config | Add-Member NoteProperty package_id $(if($scenario -in @('versions','versions-error','bad-versions')){'VideoLAN.VLC'}elseif($scenario -eq 'wrong-exact-id'){'Other.App'}else{$null}) -Force
    $failed=$false; $items=@()
    try {$items=@(Find-ProgramPackages)}catch{$failed=$true}
    $expected=$scenario -notin @('normal','empty','limit','versions')
    if($failed -ne $expected){throw "Wrong outcome: $scenario"}
    if($scenario -eq 'normal') {
        if($items.Count -ne 2 -or $items[0].package_id -cne 'VideoLAN.VLC' -or $items[0].name -cne 'VLC media player' -or $items[1].name -cne '한글  프로그램'){throw 'Identity, Unicode name or deduplication failed'}
        if($items[0].versions.Count -ne 1 -or $items[0].versions[0] -cne '3.0.24'){throw 'Latest pinned version lost'}
    }
    if($scenario -eq 'versions' -and ($items.Count -ne 1 -or $items[0].versions.Count -ne 20 -or $items[0].versions[2] -cne '1.2-beta+3')){throw 'Version validation failed'}
    if($scenario -eq 'empty' -and $items.Count){throw 'Empty result invented'}
    if($scenario -eq 'limit' -and $items.Count -ne 20){throw 'Result cap failed'}
}
'search scenarios passed: 11'
