"""Build the Windows 0.6.0 -> 0.6.4 delta and its self-contained PowerShell downloader.

Run py -3 -X utf8 qa/patch_presenter.py after both standalone archives have
passed packaging checks. Use --self-test for an isolated, network-free dry run.
Original distribution archives are always opened read-only.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'qa'/'dist-v064'
OLD = '0.6.0'
NEW = '0.6.4'
PATCH = f'Jianwei-{NEW}-patch.zip'
INSTALLER = 'Download-Jianwei.cmd'
ENGLISH = f'Jianwei-{OLD}-Windows-x64.zip'
GITHUB = 'https://github.com/ashaw36/marketing-ai/releases/download'
BLOCK = 1024 ** 2
HEX = re.compile('[0-9a-f]{64}')
DEVICE = re.compile(r'(?i)(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?')
REQUIRED = {'启动见微.cmd', 'runtime/python.exe', 'launch.py'}


def chinese(version):
    return f'见微营销工作台-v{version}-Windows-x64.zip'


def digest(stream, copy=None):
    state = sha256()
    while chunk := stream.read(BLOCK):
        state.update(chunk)
        if copy is not None:
            copy.write(chunk)
    return state.hexdigest()


def checksum(path):
    with path.open('rb') as stream:
        return digest(stream)


def verified(path, wanted):
    if not HEX.fullmatch(wanted) or checksum(path) != wanted:
        raise ValueError(f'Archive digest mismatch: {path.name}')


def safe_name(info):
    name = info.filename
    parts = name.split('/')
    if parts[0] != 'Jianwei' or len(parts) < 2 or info.orig_filename != name:
        raise ValueError(f'Unexpected archive path {name!r}')
    if (info.flag_bits & 1 or stat.S_ISLNK(info.external_attr >> 16) or
        any(not part or part.endswith((' ','.')) or DEVICE.fullmatch(part)
            or re.search(r'[\x00-\x1f<>:"\\|?*]', part) for part in parts)):
        raise ValueError(f'Unsafe Windows archive entry {name!r}')
    relative = '/'.join(parts[1:])
    # Certifi ships Mozilla's public CA bundle in this exact location.
    if (parts[1].casefold() in {'.env','.git','data','preview-data','backups','.venv'} or
            relative.casefold().endswith(('.sqlite3','.db','.key','.log')) or
            (relative.casefold().endswith('.pem') and relative!='runtime/packages/certifi/cacert.pem')):
        raise ValueError(f'Unexpected private data entry {name!r}')
    return relative


@dataclass(frozen=True)
class Entry:
    name: str
    size: int
    sha: str


def inventory(archive):
    indexed = {}
    for info in archive.infolist():
        if info.is_dir():
            continue
        name = safe_name(info)
        key = name.casefold()
        if key in indexed:
            raise ValueError(f'Duplicate Windows filename {name!r}')
        with archive.open(info) as src:
            indexed[key] = Entry(name, info.file_size, digest(src))
    if missing := REQUIRED.difference(r.name for r in indexed.values()):
        raise ValueError('Missing required launcher files: '+repr(missing))
    return indexed


def write_member(out, name, contents):
    # Fixed timestamps make the delta reproducible across independent builds.
    info = ZipInfo(name, date_time=(2026,1,1,0,0,0))
    info.compress_type = ZIP_DEFLATED
    info.external_attr = 0o100644 << 16
    out.writestr(info, contents.encode('utf-8'), compresslevel=6)


def delta(base, full, target, base_hash, full_hash):
    with ZipFile(base,'r') as src:
        old = inventory(src)
    with ZipFile(full,'r') as src, ZipFile(target,'x',compression=ZIP_DEFLATED,compresslevel=6) as out:
        new = inventory(src)
        removed = sorted(row.name for key,row in old.items() if key not in new)
        manifest = []
        changed = []
        for index, (key, row) in enumerate(new.items(),1):
            origin = 'base' if old.get(key)==row else 'patch'
            manifest.append(f'{index}\t{row.sha}\t{row.size}\t{origin}\t{row.name}\n')
            if origin == 'base':
                continue
            changed.append(row.name)
            with src.open('Jianwei/'+row.name) as raw, out.open('Jianwei/'+row.name,'w',
                    force_zip64=row.size>=2**31-1) as dst:
                if digest(raw,dst)!=row.sha:
                    raise ValueError('Target archive changed during build')
        ordered = ''.join(manifest)
        metadata = dict(schema=1,base=OLD,target=NEW,base_archive_sha256=base_hash,
                        target_archive_sha256=full_hash,manifest_sha256=sha256(ordered.encode()).hexdigest(),
                        files=len(new),unpacked_bytes=sum(row.size for row in new.values()),
                        changed_or_added=changed,not_copied_from_base=removed,
                        manifest_columns=['order','sha256','bytes','origin','relative_path'])
        write_member(out,'files.tsv',ordered)
        write_member(out,'patch.json',json.dumps(metadata,ensure_ascii=False,indent=2)+'\n')
    with ZipFile(target) as out:
        if out.testzip() is not None:
            raise ValueError('Delta failed ZIP verification')
        for name in changed:
            with out.open('Jianwei/'+name) as stream:
                if digest(stream)!=new[name.casefold()].sha:
                    raise ValueError(f'Changed file failed verification: {name}')
    return metadata


def base_parts():
    # Keep v0.6.0 release checksums in one tracked source of truth.
    original = (ROOT/'Download-v060.cmd').read_text(encoding='utf-8-sig')
    full = re.search(r"\$zipHash\s*=\s*'([0-9a-f]{64})'",original)
    group = re.search(r'\$parts\s*=\s*@\((.*?)\)',original,re.S)
    if not full or not group:
        raise ValueError('Missing base distribution digests in Download-v060.cmd')
    parts = re.findall(r"'([0-9a-f]{64})'",group[1])
    if len(parts)!=15:
        raise ValueError('Expected all 15 original release volumes')
    return full[1],parts


DOWNLOADER = r'''@echo off
setlocal DisableDelayedExpansion
set "JIANWEI_FILE=%~f0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -Command "$ErrorActionPreference='Stop'; $src=[IO.File]::ReadAllText($env:JIANWEI_FILE,[Text.Encoding]::UTF8); & ([scriptblock]::Create(($src -split '###POWERSHELL###',3)[2]))"
set "result=%errorlevel%"
if /i not "%~1"=="--no-pause" pause
exit /b %result%
###POWERSHELL###
$ErrorActionPreference = 'Stop'
$dir = [IO.Path]::GetFullPath([IO.Path]::GetDirectoryName($env:JIANWEI_FILE))
$base = '@GITHUB@/v@OLD@'
$update = '@GITHUB@/v@NEW@'
$zipName = '@BASE_NAME@'
$zipHash = '@BASE_SHA@'
$patchName = '@PATCH_NAME@'
$patchHash = '@PATCH_SHA@'
$orderHash = '@MANIFEST_SHA@'
$fileCount = @COUNT@
$parts = @(
@PARTS@
)
$destination = [IO.Path]::Combine($dir, 'Jianwei-v@NEW@')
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
$local = [IO.Path]::Combine($dir,'@LOCAL_NAME@')
Write-Host "正在查找已校验的 v@OLD@ 完整安装包…"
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
Write-Host "正在核对 v@NEW@ 增量包…"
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
Write-Host "见微 v@NEW@ 校验完成。请打开 $destination，双击「启动见微.cmd」。" -ForegroundColor Green
Write-Host '已有工作台和客户数据均未修改。新目录首次启动将创建新的工作空间。'
'''


def downloader(meta,patch_hash,parts):
    values=dict(GITHUB=GITHUB,OLD=OLD,NEW=NEW,BASE_NAME=ENGLISH,LOCAL_NAME=chinese(OLD),
                BASE_SHA=meta['base_archive_sha256'],PATCH_NAME=PATCH,PATCH_SHA=patch_hash,
                MANIFEST_SHA=meta['manifest_sha256'],COUNT=str(meta['files']),
                PARTS='\n'.join("    '"+h+"'" for h in parts))
    return re.sub(r'@([A-Z_]+)@',lambda m:values[m[1]],DOWNLOADER)


def build(base,full,base_hash,full_hash,parts,out):
    if not parts or any(not HEX.fullmatch(part) for part in parts):
        raise ValueError('Invalid release part digests')
    print('Verifying both complete archives...',flush=True)
    verified(base,base_hash)
    verified(full,full_hash)
    out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out,prefix='.building-') as d:
        stage=Path(d)
        meta=delta(base,full,stage/PATCH,base_hash,full_hash)
        patch_hash=checksum(stage/PATCH)
        (stage/INSTALLER).write_text(downloader(meta,patch_hash,parts),encoding='utf-8',newline='\r\n')
        sums=''.join(f'{checksum(stage/name)}  {name}\n' for name in (PATCH,INSTALLER))
        (stage/'SHA256SUMS.txt').write_text(sums,encoding='ascii',newline='\n')
        for name in (PATCH,INSTALLER,'SHA256SUMS.txt'):
            os.replace(stage/name,out/name)
    print(f'{len(meta["changed_or_added"])} changed/new files, {len(meta["not_copied_from_base"])} obsolete, '
          f'{meta["files"]} verified target entries, {(out/PATCH).stat().st_size:,} patch bytes',flush=True)
    print(sums,flush=True)
    return meta


def self_test():
    """Exercise real Windows PowerShell, synthetic archives and pre-staged volumes only."""
    if os.name!='nt':
        raise RuntimeError('Downloader smoke test requires Windows PowerShell 5.1.')
    with tempfile.TemporaryDirectory(dir=ROOT/'qa',prefix='patch smoke-') as tmp:
        folder=Path(tmp)
        before={'启动见微.cmd':b'original', 'runtime/python.exe':b'fake runtime', 'launch.py':b'old',
                'obsolete.txt':b'not in target','static/图标.png':b'unchanged','empty':b'',
                'runtime/packages/certifi/cacert.pem':b'public certificate bundle','.env.example':b'EXAMPLE=1'}
        after={k:v for k,v in before.items() if k!='obsolete.txt'}
        after.update({'launch.py':b'new','docs/新增 说明.md':'新版本'.encode(),'新脚本.cmd':b'fake'})
        base,full=folder/chinese(OLD),folder/chinese(NEW)
        for path,files in ((base,before),(full,after)):
            with ZipFile(path,'x',compression=ZIP_DEFLATED) as archive:
                for name,content in files.items():
                    archive.writestr('Jianwei/'+name,content)
        src=base.read_bytes()
        parts=[src[i*len(src)//15:(i+1)*len(src)//15] for i in range(15)]
        out=folder/'trial'
        meta=build(base,full,checksum(base),checksum(full),[sha256(b).hexdigest() for b in parts],out)
        assert set(meta['changed_or_added'])=={'launch.py','docs/新增 说明.md','新脚本.cmd'}
        assert meta['not_copied_from_base']==['obsolete.txt']
        for i,part in enumerate(parts,1):
            (out/f'{ENGLISH}.{i:03}').write_bytes(part)
        def run(cwd,success):
            cmd=[os.environ['COMSPEC'],'/d','/c',INSTALLER,'--no-pause']
            proc=subprocess.run(cmd,cwd=cwd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT,timeout=120,creationflags=subprocess.CREATE_NO_WINDOW)
            if (proc.returncode==0)!=success:
                raise RuntimeError(proc.stdout.decode('gb18030','replace'))
        target=out/('Jianwei-v'+NEW)
        run(out,True)
        assert (out/ENGLISH).read_bytes()==src
        assert {p.relative_to(target).as_posix():p.read_bytes() for p in target.rglob('*') if p.is_file()}==after
        (target/'data').mkdir()
        (target/'data'/'untouched').write_bytes(b'preserve')
        run(out,False)
        assert (target/'data'/'untouched').read_bytes()==b'preserve'
        for name in (chinese(OLD),ENGLISH):
            local=folder/('local-'+name[:2])
            local.mkdir()
            shutil.copyfile(base,local/name)
            for file in (INSTALLER,PATCH):
                shutil.copyfile(out/file,local/file)
            run(local,True)
            assert (local/target.name/'launch.py').read_bytes()==b'new'
            assert not list(local.glob('*.001'))
        tampered=folder/'bad'
        tampered.mkdir()
        shutil.copyfile(base,tampered/ENGLISH)
        shutil.copyfile(out/INSTALLER,tampered/INSTALLER)
        (tampered/PATCH).write_bytes(b'wrong digest')
        run(tampered,False)
        assert not (tampered/target.name).exists()
        print('PASS synthetic 15-part merge, both ZIP names, SHA checks, removal and no overwrite')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--self-test',action='store_true')
    if parser.parse_args().self_test:
        self_test()
        return
    base_hash,parts=base_parts()
    def recorded(version):
        return (ROOT/f'v{version}.sha256').read_text(encoding='utf-8-sig').split()[0].lower()
    if recorded(OLD)!=base_hash:
        raise ValueError('Published v0.6.0 and local checksum do not match')
    build(ROOT/chinese(OLD),ROOT/chinese(NEW),base_hash,recorded(NEW),parts,OUT)


if __name__=='__main__':
    main()
