@echo off
setlocal DisableDelayedExpansion
set "JIANWEI_FILE=%~f0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -Command "$ErrorActionPreference='Stop'; $src=[IO.File]::ReadAllText($env:JIANWEI_FILE,[Text.Encoding]::UTF8); & ([scriptblock]::Create(($src -split '###POWERSHELL###',3)[2]))"
set "result=%errorlevel%"
if /i not "%~1"=="--no-pause" pause
exit /b %result%
###POWERSHELL###
$ErrorActionPreference = 'Stop'
$dir = [IO.Path]::GetFullPath([IO.Path]::GetDirectoryName($env:JIANWEI_FILE))
$base = 'https://github.com/ashaw36/marketing-ai/releases/download/v0.6.0'
$update = 'https://github.com/ashaw36/marketing-ai/releases/download/v0.6.4'
$zipName = 'Jianwei-0.6.0-Windows-x64.zip'
$zipHash = 'b3af0f9fc3050123b41bd7d5ab0f413fe07e0d6fa6047eab008e8c7002368096'
$patchName = 'Jianwei-0.6.4-patch.zip'
$patchHash = '1370b04e4b2fb19fbdb2fbe777f95769af898ec28cee842fe43391c878573170'
$orderHash = '4568adf2a6d48ef4795b6dc41cd103d51821c2672a639476d46482ac2ba0ffec'
$fileCount = 4499
$parts = @(
    '5a3576d9df09015b1e5b2923a4f1554eb6a017340a8cdd910ca6ef171b9852a2'
    '0f64c67876a540c362bdb979b9374027902da307eaf990bf200fe2bc99755df8'
    'ce0aa7fc8684dedd27301207ef9a8fb894bd3042814a946145d371ab59ad0a73'
    'f69ec84be9a265406b91930425a0857459d32552908656ebfeb1af5ae98c0194'
    '1ab6bb3618a64980f240515aca635b2c57bba05fbe54c6a5d3ee2ef7e8436599'
    '1c812477610c947a0a88a97decc89458cee7068344115205f022da539b1f5e91'
    'b5f4ee593cbacc7eb02716a8cd475e91c8448fad2a3b3d0dfdd1d6b41cddb646'
    'dcaeae3ec08ddd1413bd1dba77337394c4e782757fa642264e3ceb7bf0b43929'
    'ac763eb3da0ae4c452e7b178c3e635e1523c90d42cb5d5e4eb881e948a714166'
    '6edd047795d3106d8b12a89ffec0983b9854d4c80295720667be239fa0e16cac'
    '9763ad3e73c95c378777cba9e954ca897fe854dcc60988108bef40b77711ea9b'
    '122b1d213258bc60a8339a179529f9feabb8c0a5d885a651ef5f9178454b3905'
    'f725c34cc3445dc385308f8a61de2353fcdc5c34b892d1323127e9b946d9b6c3'
    'a38b6220999640e44bcf59af99edf11cfdb6906152555f868102ac68cee74211'
    '61e2a6e24bdae8aae90d3be4947b6d16ca96fab1f47a0003cd615dae980c7fcc'
)
$destination = [IO.Path]::Combine($dir, 'Jianwei-v0.6.4')
if (Test-Path -LiteralPath $destination) {
    throw "目标目录已存在，已停止以保护原有文件。请将下载器放到新的空目录中运行。$destination"
}

function Test-JianweiFile([string]$path, [string]$expected) {
    if (-not [IO.File]::Exists($path)) { return $false }
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $file = [IO.File]::OpenRead($path)
        try { return [BitConverter]::ToString($sha.ComputeHash($file)).Replace('-', '') -eq $expected }
        finally { $file.Dispose() }
    } finally { $sha.Dispose() }
}

function Receive-JianweiFile([string]$url, [string]$path, [string]$expected) {
    if (Test-JianweiFile $path $expected) { return }
    if (Test-Path -LiteralPath $path) { throw "本地文件与发行版不一致，请将它移到其他目录后重试。$path" }
    $tmp = "$path.partial"
    if (-not (Test-JianweiFile $tmp $expected)) {
        if ((Test-Path -LiteralPath $tmp) -and (([IO.File]::GetAttributes($tmp) -band [IO.FileAttributes]::ReparsePoint) -ne 0)) {
            throw "不能写入重定向的临时文件。$tmp"
        }
        if (-not $env:HTTPS_PROXY) {
            $remote = [uri]$url
            $proxy = [Net.WebRequest]::GetSystemWebProxy().GetProxy($remote)
            if ($proxy -and $proxy -ne $remote) { $env:HTTPS_PROXY = $proxy.GetLeftPart('Authority') }
        }
        & "$env:SystemRoot\System32\curl.exe" --disable --fail --location --proto '=https' --proto-redir '=https' --retry 3 --connect-timeout 25 --speed-time 90 --speed-limit 1024 --continue-at - --output $tmp $url
        if ($LASTEXITCODE -ne 0) { throw "下载失败。可稍后再次运行，从中断处继续。$url" }
        if (-not (Test-JianweiFile $tmp $expected)) { throw "文件校验失败，请移走 $tmp 后重试。" }
    }
    [IO.File]::Move($tmp, $path)
}

$zip = [IO.Path]::Combine($dir,$zipName)
$local = [IO.Path]::Combine($dir,'见微营销工作台-v0.6.0-Windows-x64.zip')
Write-Host "正在查找已校验的 v0.6.0 完整安装包…"
if (Test-JianweiFile $zip $zipHash) {
    Write-Host "已找到 $zip，跳过分卷下载。"
} elseif (Test-JianweiFile $local $zipHash) {
    $zip = $local
    Write-Host "已找到 $zip，跳过分卷下载。"
} elseif ((Test-Path -LiteralPath $zip) -or (Test-Path -LiteralPath $local)) {
    throw '已有同名 ZIP 校验失败。请移到其他位置后再试。'
} else {
    $files = @()
    for ($i=0; $i -lt $parts.Count; $i++) {
        $name = '{0}.{1:000}' -f $zipName, ($i+1)
        $part = [IO.Path]::Combine($dir,$name)
        Write-Host "[$($i+1)/$($parts.Count)] $name"
        Receive-JianweiFile "$base/$name" $part $parts[$i]
        $files += $part
    }
    Write-Host '分卷校验通过，正在合并并核对整包 SHA-256…'
    $joining = "$zip.$([guid]::NewGuid().ToString('N')).partial"
    $stream = [IO.File]::Open($joining, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try {
        try {
            foreach ($part in $files) {
                $inputFile = [IO.File]::OpenRead($part)
                try { $inputFile.CopyTo($stream, 1048576) } finally { $inputFile.Dispose() }
            }
        } finally { $stream.Dispose() }
        if (-not (Test-JianweiFile $joining $zipHash)) { throw '整包校验失败，请检查下载分卷后重试。' }
        [IO.File]::Move($joining,$zip)
    } finally {
        if ([IO.File]::Exists($joining)) { [IO.File]::Delete($joining) }
    }
}
Write-Host "正在核对 v0.6.4 增量包…"
$patch = [IO.Path]::Combine($dir,$patchName)
Receive-JianweiFile "$update/$patchName" $patch $patchHash
Add-Type -AssemblyName System.IO.Compression.FileSystem
$tempName = '.jw-' + [guid]::NewGuid().ToString('N').Substring(0,12)
$stage = [IO.Path]::GetFullPath([IO.Path]::Combine($dir,$tempName))
if ((Test-Path -LiteralPath $stage) -or [IO.Path]::GetDirectoryName($stage) -ne $dir) { throw '无法创建独立的安装目录。' }
[void][IO.Directory]::CreateDirectory($stage)
$oldArchive = $null
$newArchive = $null
try {
    try {
        $oldArchive = [IO.Compression.ZipFile]::OpenRead($zip)
        $newArchive = [IO.Compression.ZipFile]::OpenRead($patch)
        $manifest = $newArchive.GetEntry('files.tsv')
        if (-not $manifest -or $manifest.Length -gt 33554432) { throw '增量文件清单无效。' }
        $sha = [Security.Cryptography.SHA256]::Create()
        $raw = $manifest.Open()
        try {
            if ([BitConverter]::ToString($sha.ComputeHash($raw)).Replace('-','') -ne $orderHash) { throw '清单校验失败。' }
        } finally { $raw.Dispose(); $sha.Dispose() }
        $reader = [IO.StreamReader]::new($manifest.Open(), [Text.UTF8Encoding]::new($false,$true))
        $count = 0
        $prefix = $stage + [IO.Path]::DirectorySeparatorChar
        Write-Host "正按清单组装并核对 $fileCount 个文件…"
        try {
            while ($null -ne ($line=$reader.ReadLine())) {
                $count++
                $fields = $line.Split([char]9)
                if ($fields.Count -ne 5 -or $fields[0] -ne "$count" -or $fields[1] -notmatch '^[0-9a-f]{64}$' -or $fields[2] -notmatch '^\d+$') {
                    throw "文件清单格式异常，序号 $count。"
                }
                $relative = $fields[4]
                if ($relative -match '[\\:\x00-\x1F<>|"?*]' -or $relative -match '(^|/)(\.{1,2}|[^/]*[ .]|)(/|$)' -or $relative -match '^(\.env|\.git|data|preview-data|backups)(/|$)') {
                    throw "不安全的文件名。$relative"
                }
                $dest = [IO.Path]::GetFullPath([IO.Path]::Combine($stage,$relative))
                if (-not $dest.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase)) { throw '文件超出安装目录。' }
                if ($fields[3] -ceq 'base') { $archive=$oldArchive }
                elseif ($fields[3] -ceq 'patch') { $archive=$newArchive }
                else { throw '清单包含未知来源。' }
                $entry = $archive.GetEntry('Jianwei/'+$relative)
                if (-not $entry -or $entry.Length -ne [long]$fields[2]) { throw "安装文件不完整。$relative" }
                [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dest))
                $from = $entry.Open()
                try {
                    $to = [IO.File]::Open($dest,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
                    try { $from.CopyTo($to,1048576) } finally { $to.Dispose() }
                } finally { $from.Dispose() }
                if (-not (Test-JianweiFile $dest $fields[1])) { throw "安装后 SHA-256 校验失败。$relative" }
                if ($count % 250 -eq 0 -or $count -eq $fileCount) { Write-Host "已校验 $count / $fileCount" }
            }
        } finally { $reader.Dispose() }
        if ($count -ne $fileCount) { throw '安装文件数量不符合完整包清单。' }
    } finally {
        if ($oldArchive) { $oldArchive.Dispose() }
        if ($newArchive) { $newArchive.Dispose() }
    }
    if ((Resolve-Path -LiteralPath $stage).ProviderPath -ne $stage -or [IO.Path]::GetDirectoryName($destination) -ne $dir) {
        throw '安装路径异常，已停止。'
    }
    [IO.Directory]::Move($stage,$destination)
} finally {
    if ([IO.Directory]::Exists($stage) -and [IO.Path]::GetDirectoryName($stage) -eq $dir -and
        [IO.Path]::GetFileName($stage) -eq $tempName -and (Resolve-Path -LiteralPath $stage).ProviderPath -eq $stage -and
        (([IO.File]::GetAttributes($stage) -band [IO.FileAttributes]::ReparsePoint) -eq 0)) {
        [IO.Directory]::Delete($stage,$true)
    }
}
Write-Host "见微 v0.6.4 校验完成。请打开 $destination，双击「启动见微.cmd」。" -ForegroundColor Green
Write-Host '已有工作台和客户数据均未修改。新目录首次启动将创建新的工作空间。'
