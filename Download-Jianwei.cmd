@echo off
setlocal
set "JIANWEI_FILE=%~f0"
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $src=[IO.File]::ReadAllText($env:JIANWEI_FILE,[Text.Encoding]::UTF8); & ([scriptblock]::Create(($src -split '###POWERSHELL###',3)[2]))"
set "result=%errorlevel%"
if /i not "%~1"=="--no-pause" pause
exit /b %result%
###POWERSHELL###
$ErrorActionPreference = 'Stop'
$dir = [IO.Path]::GetDirectoryName($env:JIANWEI_FILE)
$base = 'https://github.com/ashaw36/marketing-ai/releases/download/v0.1.0'
$zipName = 'Jianwei-Windows-x64.zip'
$zipHash = '7b8bf712b8699ad879b6a8981366dd58f427eb966423771624f224b797c8d398'
$parts = @(
    '00980f080ca220d744ff99ff5fe9e1e6180764e847d902a489290a5e468e62f1'
    '8bed3cd61b2bc5480503fba3d897425219476b501a781f87a4a8a6f6339b5a20'
    'd1026c1da264e8b34a762e23dc7c3f6950982d5717c41760810c8e91fc3abce0'
    'af9c97ae3cdec04b3752c0ceec637da649c7816ceb2fa57241cb751bf1c2fc36'
    '296bbe1e46fe221f1e2b291f6651b2bee9e549efae2ce8066e941505b7c99dce'
    'd4fa07305fa70edcf2f67ae30bb217d579c61a221e011d9631a0dede67b4b555'
    'beb5969afa594e766a18d7e18e7718500b0248481d0910a0c992e2b727de4467'
    '6f859bde787b09baea444744bebb5c4cada30320d22d7ea81d15cb1ad7d61ce4'
    'b597095737cdff5d3a5583f23623b9b84dea0ebec62f7c31718709e8cc162160'
    '330671f5b69ea65eb61478523fd00e6f6bada1e6479c073a5293eba59bb80656'
    'a985b49b4807978c42bfe25d5c80b494473965d4ff86be50077d6aa3d4f520b3'
    '4e0e00884b980fb54f5a1b447444a1ef6cc17494af8e03e4f7fdf23cab6f5fcf'
    'b232be33cc00ee563cc7a0bf09786bc2839617da2c754a3903be8c9738a5578e'
)
function Test-JianweiFile($path, $expected) {
    if (-not [IO.File]::Exists($path)) { return $false }
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $file = [IO.File]::OpenRead($path)
        try {
            return [BitConverter]::ToString($sha.ComputeHash($file)).Replace('-', '') -eq $expected
        } finally { $file.Dispose() }
    } finally { $sha.Dispose() }
}
$zip = Join-Path $dir $zipName
if (Test-JianweiFile $zip $zipHash) {
    Write-Host "已有校验通过的安装包，可直接解压 $zip" -ForegroundColor Green
    exit 0
}
if ([IO.File]::Exists($zip)) { throw "同名 ZIP 文件的校验值不符。请先将它移到其他位置，再重试。$zip" }
if (-not $env:HTTPS_PROXY) {
    $url = [uri]$base
    $proxy = [Net.WebRequest]::GetSystemWebProxy().GetProxy($url)
    if ($proxy -and $proxy -ne $url) { $env:HTTPS_PROXY = $proxy.GetLeftPart('Authority') }
}
$files = @()
for ($i=0; $i -lt $parts.Count; $i++) {
    $name = '{0}.{1:000}' -f $zipName, ($i+1)
    $part = Join-Path $dir $name
    $files += $part
    Write-Host "[$($i+1)/$($parts.Count)] $name"
    if (Test-JianweiFile $part $parts[$i]) { continue }
    if ([IO.File]::Exists($part)) { throw "$name 校验失败，请移走该分卷后重试。" }
    $tmp = "$part.partial"
    if (!(Test-JianweiFile $tmp $parts[$i])) {
        Write-Host '正在从 GitHub 下载分卷，中断后可再次运行以继续。'
        & "$env:SystemRoot\System32\curl.exe" --disable --fail --location --proto '=https' --retry 3 --connect-timeout 25 --speed-time 90 --speed-limit 1024 --continue-at - --output $tmp "$base/$name"
        if ($LASTEXITCODE -ne 0) { throw "$name 下载失败，可稍后重试或手动下载缺失的分卷。" }
        if (!(Test-JianweiFile $tmp $parts[$i])) { throw "校验失败，请移走 $tmp 再重试。" }
    }
    [IO.File]::Move($tmp, $part)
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
    if (!(Test-JianweiFile $joining $zipHash)) { throw '整包校验失败，请检查磁盘后重试。' }
    [IO.File]::Move($joining, $zip)
} finally {
    if ([IO.File]::Exists($joining)) { [IO.File]::Delete($joining) }
}
Write-Host "完成。请将 $zip 完整解压到新目录，双击 Jianwei 文件夹内的「启动见微.cmd」。" -ForegroundColor Green
Write-Host "SHA-256  $zipHash"
