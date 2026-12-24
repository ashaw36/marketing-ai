"""No dependency on the running app or its actual database."""
import ast
import hashlib
import json
import sqlite3
import stat
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

if __package__:
    from . import maintenance as m
else:
    import maintenance as m


def _schema():
    """Use the checked-in schema without importing store or loading .env."""
    tree = ast.parse(Path(__file__).with_name("store.py").read_text(encoding="utf-8"))
    return next(ast.literal_eval(node.value) for node in tree.body
                if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "SCHEMA" for t in node.targets))


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory(prefix="见微-恢复演练-"))
        self.base = Path(tmp)
        self.data, self.copies, self.dest = self.base / "测试数据", self.base / "备份", self.base / "新数据"
        self.data.mkdir()
        self.video = self.data / "videos"
        self.video.mkdir()
        self.clip = self.video / "1.mp4"
        self.clip.write_bytes(b"synthetic mp4 data")
        (self.video / "2.mp4").write_bytes(b"work in progress")
        (self.video / "99.mp4").write_bytes(b"unreferenced")
        (self.data / ".env").write_text("not application data")
        self.db = self.enterContext(closing(sqlite3.connect(self.data / m.DATABASE)))
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA wal_autocheckpoint=0")
        self.db.executescript(_schema())
        self.db.execute('PRAGMA user_version=1')  # Legacy snapshot, before extension tables.
        with self.db:
            self.db.execute("INSERT INTO users VALUES(1,'管理员','sample-password-hash','admin',1)")
            self.db.execute("INSERT INTO sessions VALUES('test-session',1,2000000000)")
            self.db.execute("INSERT INTO settings VALUES('org','示例空间')")
            self.db.execute("INSERT INTO accounts(channel,name,remote_id) VALUES('视频号','示例','local-test')")
            self.db.executemany("INSERT INTO videos(id,title,script,status,created,author) VALUES(?, '题目','内容',?,1,1)",
                                enumerate(("done", "running", "waiting", "failed"), start=1))
            self.db.executemany(
                "INSERT INTO jobs(key,kind,account,title,body,status,creator,due,created)"
                " VALUES(?, 'publish', 1, '测试', '示例', ?, 1, 1, 1)",
                [(s, s) for s in (*m.UNCLOSED, "completed", "delivered", "failed", "cancelled", "uncertain")])
            self.db.execute("INSERT INTO receipts VALUES('received',1)")
        self.archive = m.backup(self.data, self.copies)

    def rewrite(self, *, change=None, extra=None):
        dest = self.base / "待校验.zip"
        with zipfile.ZipFile(self.archive) as original:
            parts = {name: original.read(name) for name in original.namelist()}
        if change:
            change(parts)
        with zipfile.ZipFile(dest, "w") as output:
            for name, value in parts.items():
                output.writestr(name, value)
            if extra is not None:
                output.writestr(extra, b"unexpected")
        return dest

    def test_live_wal_backup_and_recovery(self):
        with self.db:
            self.db.execute("UPDATE settings SET value='备份后修改'")
        self.assertTrue((self.data / "flow.sqlite3-wal").exists())
        self.assertEqual(m.verify(self.archive)["videos"], 1)
        with zipfile.ZipFile(self.archive) as data:
            self.assertEqual(set(data.namelist()), {"flow.sqlite3", "manifest.json", "videos/1.mp4"})
        report = m.restore(self.archive, self.dest)
        self.assertEqual((report["frozen_jobs"], report["interrupted_videos"]), (5, 2))
        self.assertEqual((self.dest / "videos/1.mp4").read_bytes(), self.clip.read_bytes())
        self.assertFalse((self.dest / "videos/2.mp4").exists())
        with closing(sqlite3.connect(self.dest / m.DATABASE)) as db:
            self.assertEqual(db.execute("SELECT value FROM settings WHERE key='org'").fetchone(), ("示例空间",))
            self.assertIsNone(db.execute("SELECT 1 FROM sessions").fetchone())
            self.assertEqual(db.execute("SELECT id FROM receipts").fetchone(), ("received",))
            self.assertEqual(db.execute("SELECT count(*) FROM videos WHERE status='failed'").fetchone(), (3,))
            self.assertIn("注销旧会话", db.execute("SELECT action FROM audit").fetchone()[0])
            for key, status in db.execute("SELECT key,status FROM jobs"):
                self.assertEqual(status, "uncertain" if key in m.UNCLOSED else key)
        self.assertEqual(self.db.execute("SELECT count(*) FROM sessions").fetchone(), (1,))
        self.assertEqual(self.db.execute("SELECT count(*) FROM jobs WHERE status='queued'").fetchone(), (1,))

    def test_empty_directory_no_overwrite(self):
        self.dest.mkdir()
        m.restore(self.archive, self.dest)
        with self.assertRaises(m.BackupError):
            m.restore(self.archive, self.dest)
        with self.assertRaises(m.BackupError):
            m.restore(self.archive, self.data)
        file = self.base / "不可覆盖"
        file.write_text("keep")
        with self.assertRaises(m.BackupError):
            m.restore(self.archive, file)
        self.assertEqual(file.read_text(), "keep")

    def test_missing_source_or_video_fails_closed(self):
        with self.assertRaises(m.BackupError):
            m.backup(self.data, self.data / "备份")
        with self.assertRaises(m.BackupError):
            m.backup(self.base / "未知", self.copies)
        self.assertFalse((self.base / "未知").exists())
        self.clip.unlink()
        with self.assertRaises(m.BackupError):
            m.backup(self.data, self.copies)
        self.assertEqual(list(self.copies.iterdir()), [self.archive])

    def test_verified_exclusive_copy_on_volumes_without_hard_links(self):
        self.dest.mkdir()
        with patch.object(m.os, "link", side_effect=OSError("hard links unsupported")):
            additional = m.backup(self.data, self.copies)
            self.assertNotEqual(additional, self.archive)
            self.assertEqual(m.restore(additional, self.dest)["videos"], 1)
            self.assertEqual((self.dest / "videos/1.mp4").read_bytes(), self.clip.read_bytes())

    def test_reject_malformed_members_before_writing(self):
        for name in ("../escape", "videos/../../escape", "videos/../escape.mp4", r"..\escape",
                     r"C:\escape.mp4", "videos/01.mp4", "/escape", ".env", "videos/1.mp4:alternate"):
            with self.subTest(member=name):
                with self.assertRaises(m.BackupError):
                    m.restore(self.rewrite(extra=name), self.dest)
                self.assertFalse(self.dest.exists())
                self.assertFalse((self.base / "escape").exists())
        symlink = zipfile.ZipInfo("videos/3.mp4")
        symlink.create_system = 3
        symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
        with self.assertRaises(m.BackupError):
            m.verify(self.rewrite(extra=symlink))

    def test_integrity_and_manifest_failures_are_atomic(self):
        self.dest.mkdir()

        def missing_clip(parts):
            parts.pop("videos/1.mp4")
            metadata = json.loads(parts[m.MANIFEST])
            metadata["files"].pop("videos/1.mp4")
            parts[m.MANIFEST] = json.dumps(metadata)

        def corrupt_sqlite(parts):
            contents = b"invalid SQLite"
            parts[m.DATABASE] = contents
            metadata = json.loads(parts[m.MANIFEST])
            metadata["files"][m.DATABASE] = {"size": len(contents), "sha256": hashlib.sha256(contents).hexdigest()}
            parts[m.MANIFEST] = json.dumps(metadata)

        for mutate in (missing_clip, corrupt_sqlite, lambda parts: parts.update({"videos/1.mp4": b"x" * len(self.clip.read_bytes())}),
                       lambda parts: parts.pop(m.MANIFEST)):
            with self.subTest(case=mutate.__name__):
                with self.assertRaises((m.BackupError, sqlite3.DatabaseError)):
                    m.restore(self.rewrite(change=mutate), self.dest)
                self.assertEqual(list(self.dest.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
