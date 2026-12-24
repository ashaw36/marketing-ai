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
$base = 'https://github.com/ashaw36/marketing-ai/releases/download/v0.6.0'
$zipName = 'Jianwei-0.6.0-Windows-x64.zip'
$zipHash = 'b3af0f9fc3050123b41bd7d5ab0f413fe07e0d6fa6047eab008e8c7002368096'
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
