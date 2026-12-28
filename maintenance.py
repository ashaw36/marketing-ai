"""Offline CLI for consistent, verified SQLite and completed-video snapshots.

No imports from the application: running maintenance never starts its model,
initializes a database, imports .env credentials or dispatches a job.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

DATABASE = "flow.sqlite3"
MANIFEST = "manifest.json"
FORMAT = "jianwei-snapshot-v1"
import release
SCHEMA_VERSION = release.LEVEL
TABLES = frozenset("users sessions settings leads events tasks docs drafts videos accounts jobs receipts audit inbox messages".split())
EXTRA_TABLES = frozenset("""crm_profiles crm_identities crm_pool sales_agents sales_sources sales_clients
                           chat_topics kf_accounts kf_threads kf_messages kf_seen verified_contacts
                           map_history generations""".split())
MAX_ITEMS, MAX_MANIFEST, CHUNK = 100_002, 32 * 1024**2, 1024**2
VIDEO_NAME = re.compile(r"videos/[1-9][0-9]{0,18}\.mp4\Z")
ASSET_NAME = re.compile(r"assets/[a-f0-9]{32}\.(?:jpg|png|webp|mp4|mov|mkv|webm|m4v|avi|mp3|wav|m4a|aac|ogg)\Z")
UNCLOSED = ("pending", "queued", "manual", "sending", "accepted")


class BackupError(Exception):
    """An invalid source, archive or restore destination."""


def _require(condition, message):
    if not condition:
        raise BackupError(message)


def _linked(path):
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def _connect(path: Path, *, create=False, readonly=False):
    mode = "ro" if readonly else ("rwc" if create else "rw")
    db = sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=15)
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA foreign_keys=ON")
    return closing(db)


def _inspect(database: Path) -> dict[str, int | None]:
    with _connect(database, readonly=True) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        _require(1 <= version <= SCHEMA_VERSION,
                 "数据库版本不匹配，请使用相同版本的软件和备份工具。")
        schema = db.execute("SELECT type, name FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'").fetchall()
        expected = TABLES if version==1 else TABLES | EXTRA_TABLES | release.tables(version)
        # The shipped 0.6.4 schema predates presenter_registry (added in 0.6.5).
        if version==7 and ('table','presenter_registry') not in schema:
            expected=expected-{'presenter_registry'}
        _require({name for kind, name in schema if kind == "table"} == expected
                 and all(kind in {"table", "index"} for kind, _ in schema),
                 "数据表结构不匹配，请确认备份来自见微工作台。")
        _require(db.execute("PRAGMA integrity_check(1)").fetchone() == ("ok",), "SQLite 完整性校验未通过。")
        _require(db.execute("PRAGMA foreign_key_check").fetchone() is None, "数据库关联关系损坏。")
        videos = {}
        for (number,) in db.execute("SELECT id FROM videos WHERE status='done'"):
            _require(isinstance(number, int) and number > 0 and len(videos) < MAX_ITEMS - 2,
                     "成片编号异常或成片数量超过 10 万。")
            videos[f"videos/{number}.mp4"] = None
        if version >= 4:
            sources = 'SELECT filename,bytes FROM project_assets'
            if version>=7:
                sources += ' UNION ALL SELECT filename,bytes FROM presenter_files'
            for filename, size in db.execute(sources):
                name = f"assets/{filename}"
                _require(ASSET_NAME.fullmatch(name) and type(size) is int and size > 0
                         and name not in videos and len(videos)<MAX_ITEMS-2, "工程素材记录不正确。")
                videos[name] = size
        return videos


def _snapshot(src: Path, dest: Path) -> None:
    deadline = time.monotonic() + 600

    def progress(status, left, total):
        if time.monotonic() > deadline:
            raise BackupError("数据库持续繁忙，请在较低负载时重试。")

    _require(src.is_file() and not _linked(src) and src.stat().st_size > 0, "未找到有效的 flow.sqlite3。")
    with _connect(src, readonly=True) as origin, _connect(dest, create=True) as target:
        origin.backup(target, pages=256, progress=progress, sleep=.1)
        # Keep a single, self-contained database file even when the source uses WAL.
        _require(target.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete",
                 "无法独立保存 SQLite 快照。")


def _transfer(reader, writer=None):
    digest = hashlib.sha256()
    size = 0
    while data := reader.read(CHUNK):
        size += len(data)
        digest.update(data)
        if writer is not None:
            writer.write(data)
    return {"size": size, "sha256": digest.hexdigest()}


def _fsync(f):
    f.flush()
    os.fsync(f.fileno())


def _create(path):
    return open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600))


def _publish_file(source, target):
    """Link on the same volume, or make a verified exclusive copy on exFAT."""
    try:
        os.link(source, target)
        return
    except FileExistsError:
        raise BackupError("目标文件已存在，请更换新目录。") from None
    except OSError:
        pass
    output = _create(target)
    try:
        with output, source.open("rb") as original:
            expected = _transfer(original, output)
            _fsync(output)
        with target.open("rb") as copy:
            _require(_transfer(copy) == expected, "目标设备写入校验未通过。")
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def backup(data: str | Path, out: str | Path) -> Path:
    """Online backup, including only completed MP4 files in the SQLite snapshot."""
    src, folder = Path(data).resolve(), Path(out).resolve()
    _require(not folder.is_relative_to(src), "请把备份存放在工作台数据目录之外。")
    _require((src / DATABASE).is_file(), "数据目录中没有 flow.sqlite3，请明确指定使用中的数据目录。")
    _require(not _linked(src / "videos") and not _linked(src / "assets"), "不支持链接或目录联接形式的成片目录。")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.now(timezone.utc)
    final = folder / f"jianwei-{stamp:%Y%m%dT%H%M%SZ}-{secrets.token_hex(5)}.zip"
    with tempfile.TemporaryDirectory(dir=folder, prefix=".snapshot-") as tmp:
        work = Path(tmp)
        database = work / DATABASE
        _snapshot(src / DATABASE, database)
        videos = _inspect(database)
        entries = {}
        temporary = work / "snapshot.zip"
        with _create(temporary) as raw:
            with zipfile.ZipFile(raw, mode="w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
                for name in [DATABASE, *sorted(videos)]:
                    path = database if name == DATABASE else src / name
                    _require(path.is_file() and not _linked(path), f"缺少成片或文件是链接，备份未生成。请检查 {name}")
                    expected = path.stat().st_size
                    with path.open("rb") as stream, archive.open(name, "w", force_zip64=True) as dest:
                        entry = _transfer(stream, dest)
                    _require(entry["size"] == expected and expected > 0, f"文件为空或备份期间发生变化。请检查 {name}")
                    entries[name] = entry
                manifest = {"format": FORMAT, "created_utc": stamp.isoformat(), "files": entries}
                archive.writestr(MANIFEST, json.dumps(manifest, sort_keys=True).encode("utf-8"))
            _fsync(raw)
        # Re-read every byte, including the archived database, before publishing.
        verify(temporary, scratch=work)
        _publish_file(temporary, final)
    return final


def _unique(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "备份清单含重复键。")
        result[key] = value
    return result


def _validate_names(archive):
    members = archive.infolist()
    _require(2 <= len(members) <= MAX_ITEMS, "备份文件数量不正确。")
    names = set()
    for entry in members:
        name = entry.filename
        # A fixed ASCII allowlist also rejects alternate separators, drive letters,
        # absolute paths, NUL-truncated aliases and special files on Windows.
        _require(name == entry.orig_filename and (name in (MANIFEST, DATABASE) or VIDEO_NAME.fullmatch(name) or ASSET_NAME.fullmatch(name)),
                 "归档含非预期文件名或路径。")
        _require(name not in names, "归档含重复文件。")
        names.add(name)
        mode = entry.external_attr >> 16
        _require(stat.S_IFMT(mode) in (0, stat.S_IFREG) and not entry.external_attr & 0x410,
                 "归档含目录或符号链接。")
        _require(entry.compress_type == zipfile.ZIP_STORED and entry.file_size == entry.compress_size
                 and entry.file_size > 0 and not entry.flag_bits & 1,
                 "仅接受本工具创建的非空、未压缩、未加密归档成员。")
    _require({MANIFEST, DATABASE} <= names, "归档缺少清单或数据库。")
    _require(archive.getinfo(MANIFEST).file_size <= MAX_MANIFEST, "归档清单过大。")
    manifest = json.loads(archive.read(MANIFEST), object_pairs_hook=_unique)
    _require(isinstance(manifest, dict) and manifest.get("format") == FORMAT, "不支持该归档格式。")
    files = manifest.get("files")
    _require(isinstance(files, dict) and set(files) == names - {MANIFEST}, "清单和归档目录不一致。")
    for name, entry in files.items():
        _require(isinstance(entry, dict) and type(entry.get("size")) is int
                 and entry["size"] == archive.getinfo(name).file_size
                 and isinstance(entry.get("sha256"), str) and re.fullmatch("[a-f0-9]{64}", entry["sha256"]),
                 f"备份清单数据不正确，请检查 {name}")
    return manifest


def _read_archive(source: Path, workspace: Path, *, include_video: bool):
    with zipfile.ZipFile(source, "r") as archive:
        manifest = _validate_names(archive)
        entries = manifest["files"]
        required = sum(entry["size"] for name, entry in entries.items() if name == DATABASE or include_video)
        _require(shutil.disk_usage(workspace).free >= required, "工作目录可用空间不足。")
        if include_video:
            (workspace / "videos").mkdir(mode=0o700)
            if any(key.startswith('assets/') for key in entries):
                (workspace / "assets").mkdir(mode=0o700)
        for name, expected in entries.items():
            with archive.open(name) as reader:
                if include_video or name == DATABASE:
                    with _create(workspace / name) as file:
                        actual = _transfer(reader, file)
                        _fsync(file)
                else:
                    actual = _transfer(reader)
            _require(expected == actual, f"文件校验未通过，请检查 {name}")
    videos = _inspect(workspace / DATABASE)
    _require(set(videos) == set(entries) - {DATABASE}, "成片文件与数据库中的已完成记录不匹配。")
    assets = {k:n for k,n in videos.items() if n is not None}
    _require(all(entries[k]["size"]==n for k,n in assets.items()), "素材大小与数据库不一致。")
    return {"videos": len(videos)-len(assets), "assets":len(assets), "created_utc": manifest.get("created_utc"), "bytes": sum(
        item["size"] for item in entries.values())}


def verify(archive: str | Path, *, scratch=None) -> dict:
    """Check archive structure, file hashes, SQLite integrity and video references."""
    with tempfile.TemporaryDirectory(prefix="flow-verify-", dir=scratch) as tmp:
        return _read_archive(Path(archive), Path(tmp), include_video=False)


def _freeze(database: Path) -> tuple[int, int]:
    with _connect(database) as db, db:
        db.execute("DELETE FROM sessions")
        db.execute("UPDATE inbox SET visitor=hex(randomblob(32)), takeover=1")
        db.execute("DELETE FROM settings WHERE key='chat_enabled'")
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version >= 10:
            db.execute("UPDATE growth_marks SET writing='rules' WHERE writing='waiting'")
        if version >= 3:
            db.execute('UPDATE prospect_plans SET interval_min=0, running=0')
        if version >= 5:
            db.execute("UPDATE nurture_plans SET status='paused' WHERE status='active'")
        if version >= 8:
            db.execute("""UPDATE creative_days SET work='failed',error='从备份恢复，已暂停制作，请核实后重试',
                revision=revision+1
                WHERE work IN ('waiting','writing','matching','rendering')""")
        if version >= 7:
            db.execute("""UPDATE presenter_jobs SET state='review',message='恢复前的任务，请先核对原订单'
                          WHERE state IN ('queued','rendering','packing','submitting')""")
        if version >= 6:
            db.execute("UPDATE avatar_runs SET state='review' WHERE state IN ('submitting','queued','rendering','fetching')")
        if version >= 2:
            db.execute("UPDATE generations SET status='failed',error='从备份恢复，请核对后重试' WHERE status IN ('waiting','running')")
            db.execute("UPDATE kf_messages SET status='uncertain',detail='恢复后待核实' WHERE status='sending'")
            db.execute("UPDATE kf_accounts SET handled=requested")
        frozen = db.execute(
            "UPDATE jobs SET status='uncertain', result=? || status || '） ' || result WHERE status IN (?,?,?,?,?)",
            ("恢复后待人工核对，原状态（", *UNCLOSED),
        ).rowcount
        interrupted = db.execute(
            "UPDATE videos SET status='failed',error='备份时尚未完成，请重新提交素材' WHERE status IN ('waiting','running')"
        ).rowcount
        db.execute("INSERT INTO audit(actor, action, entity, created) VALUES(?,?,?,?)",
                   ("系统", "恢复备份并注销旧会话", f"待人工复核任务 {frozen}，中断合成 {interrupted}", int(time.time())))
        return frozen, interrupted


def _safe_destination(target: Path):
    _require(not _linked(target), "拒绝恢复到链接或目录联接。")
    _require(not target.exists() or (target.is_dir() and not any(target.iterdir())),
             "恢复目标必须为新目录或空目录，绝不会覆盖现有文件。")


def restore(archive: str | Path, to: str | Path) -> dict:
    """Fully stage and validate first. Never merge with a live data directory."""
    dest = Path(to).absolute()
    _safe_destination(dest)
    dest.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".flow-restore-", dir=dest.parent) as tmp:
        ready = Path(tmp) / "verified"
        ready.mkdir(mode=0o700)
        report = _read_archive(Path(archive), ready, include_video=True)
        report["frozen_jobs"], report["interrupted_videos"] = _freeze(ready / DATABASE)
        _inspect(ready / DATABASE)
        _safe_destination(dest)
        if dest.exists():
            # Keep existing directory permissions. Publish the DB last so an
            # interrupted run cannot start the app with a partial set of videos.
            published = []
            try:
                for folder in ('videos','assets'):
                    if (ready / folder).is_dir():
                        (ready / folder).rename(dest / folder)
                        published.append(folder)
                _publish_file(ready / DATABASE, dest / DATABASE)
            except BaseException:
                for folder in reversed(published):
                    (dest / folder).rename(ready / folder)
                raise
        else:
            ready.rename(dest)
        return report


def main(argv=None):
    cli = argparse.ArgumentParser(description="见微工作台备份与恢复")
    commands = cli.add_subparsers(dest="command", required=True)
    save = commands.add_parser("backup", help="在线备份到独立目录")
    save.add_argument("--data", required=True, help="包含 flow.sqlite3 的数据目录")
    save.add_argument("--out", required=True, help="归档存放目录")
    check = commands.add_parser("verify", help="只读校验备份")
    check.add_argument("archive", help="本工具生成的 ZIP 文件")
    recover = commands.add_parser("restore", help="恢复到新建或空白目录")
    recover.add_argument("archive")
    recover.add_argument("--to", required=True)
    args = cli.parse_args(argv)
    try:
        if args.command == "backup":
            print("备份及校验成功", backup(args.data, args.out))
        elif args.command == "verify":
            report = verify(args.archive)
            print(f"校验通过，含 {report['videos']} 个成片、{report['assets']} 个素材，共 {report['bytes']} 字节。")
        else:
            report = restore(args.archive, args.to)
            print(f"已恢复 {report['videos']} 个成片、{report['assets']} 个素材，旧会话已失效，"
                  f"{report['frozen_jobs']} 个渠道任务待人工核对，"
                  f"{report['interrupted_videos']} 个未完视频需重新提交。")
            print("请停机切换 FLOW_DATA，先以 FLOW_WORKER=0 启动并核对业务。")
    except (BackupError, OSError, sqlite3.Error, zipfile.BadZipFile, ValueError, RuntimeError, RecursionError) as exc:
        print("操作失败，", exc, file=sys.stderr, sep="")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
