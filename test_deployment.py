import fcntl
import json
import os
import sqlite3
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from deployment import Deployment, dated_snapshot, preserve_config, restore, snapshot, unpack_release
from healthcheck import backup_health, database_health


def initialize(path, value):
    with closing(sqlite3.connect(path)) as database:
        database.executescript(
            "CREATE TABLE position (v TEXT); CREATE TABLE pending (sig TEXT);"
            "CREATE TABLE runtime_health (id INTEGER PRIMARY KEY, updated_at REAL, connected INTEGER);"
        )
        database.execute("INSERT INTO position VALUES (?)", (value,))
        database.execute("INSERT INTO runtime_health VALUES (1, 100, 1)")
        database.commit()


def value_at(path):
    with closing(sqlite3.connect(path)) as database:
        return database.execute("SELECT v FROM position").fetchone()[0]


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.state = Deployment("paper", self.root / "paper.db", self.root / "backups",
                                self.root / "tg.cursor", self.root / "controls.db")
        initialize(self.state.database, "before")

    def test_backup_copies_committed_wal_and_never_overwrites_same_name(self):
        with closing(sqlite3.connect(self.state.database)) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute("UPDATE position SET v='in the WAL'")
            writer.commit()
            backup = dated_snapshot(self.state, self.state.backup_dir)
            self.assertEqual(value_at(backup), "in the WAL")
            self.assertEqual(0o600, backup.stat().st_mode & 0o777)
            with self.assertRaises(FileExistsError):
                snapshot(self.state.database, backup)
            self.assertEqual(value_at(backup), "in the WAL")

    def test_restore_refuses_active_motor(self):
        saved = self.root / "snapshot.db"
        initialize(saved, "replacement")
        path = self.state.database.with_suffix(".db.lock")
        with path.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(RuntimeError, "arrêtez"):
                restore(self.state, saved)
        self.assertEqual(value_at(self.state.database), "before")

    def test_invalid_backup_preserves_state_and_command_cursor(self):
        bad = self.root / "bad.db"
        bad.write_bytes(b"corrupted")
        self.state.cursor.write_text("37")
        with self.assertRaises(sqlite3.DatabaseError):
            restore(self.state, bad)
        self.assertEqual(value_at(self.state.database), "before")
        self.assertEqual(self.state.cursor.read_text(), "37")

    def test_restore_keeps_old_database_cursor_and_control_mailbox(self):
        saved = self.root / "snapshot.db"
        initialize(saved, "replacement")
        self.state.cursor.write_text("37")
        self.state.controls.write_bytes(b"old controls")
        archived = restore(self.state, saved)
        entries = json.loads((archived / "manifest.json").read_text())
        by_path = {Path(path): archived / name for name, path in entries.items()}
        self.assertEqual(value_at(self.state.database), "replacement")
        with closing(sqlite3.connect(self.state.database)) as database:
            self.assertEqual(database.execute("SELECT value FROM runtime_settings WHERE key='paused'").fetchone(), ("1",))
        self.assertEqual(value_at(by_path[self.state.database]), "before")
        self.assertEqual(by_path[self.state.cursor].read_text(), "37")
        self.assertEqual(by_path[self.state.controls].read_bytes(), b"old controls")
        self.assertFalse(self.state.cursor.exists())
        self.assertFalse(self.state.controls.exists())

    def test_publish_failure_leaves_original_database_and_restores_cursor(self):
        saved = self.root / "snapshot.db"
        initialize(saved, "replacement")
        self.state.cursor.write_text("37")
        with patch("deployment.os.replace", side_effect=OSError("failure before rename")):
            with self.assertRaises(OSError):
                restore(self.state, saved)
        self.assertEqual(value_at(self.state.database), "before")
        self.assertEqual(self.state.cursor.read_text(), "37")

    def test_health_distinguishes_stale_heartbeat_and_backup(self):
        self.assertTrue(database_health(self.state, now=115, max_age=25)["feed_connected"])
        self.assertFalse(database_health(self.state, now=130, max_age=25)["feed_connected"])
        self.assertFalse(backup_health(self.state, now=115, maximum=25))
        backup = dated_snapshot(self.state, self.state.backup_dir)
        mtime = backup.stat().st_mtime
        self.assertTrue(backup_health(self.state, now=mtime + 1, maximum=25))
        self.assertFalse(backup_health(self.state, now=mtime + 60, maximum=25))

    def test_update_rebases_separate_telegram_config_alongside_database(self):
        old = self.root / "old"
        old.mkdir()
        candidate = self.root / "new"
        candidate.mkdir()
        secret = old / "telegram.env"
        secret.touch(mode=0o600)
        dotenv = old / ".env"
        dotenv.touch(mode=0o600)
        dotenv.write_text("MODE=paper\nTG_ENV_PATH=telegram.env\nSNIPER_DB_PATH=state/paper.db\n")
        original = Path.cwd()
        try:
            os.chdir(old)
            with patch.dict(os.environ, {}, clear=True):
                preserve_config(candidate)
        finally:
            os.chdir(original)
        output = (candidate / ".env").read_text()
        self.assertIn(f"TG_ENV_PATH='{secret}'", output)
        self.assertIn(f"SNIPER_DB_PATH='{old / 'state/paper.db'}'", output)
        self.assertEqual((candidate / ".env").stat().st_mode & 0o777, 0o600)

    def test_restore_refuses_cross_mode_snapshot(self):
        saved = self.root / "snapshot.db"
        initialize(saved, "replacement")
        with closing(sqlite3.connect(saved)) as database:
            database.execute("CREATE TABLE runtime_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            database.execute("INSERT INTO runtime_settings VALUES ('mode', 'live')")
            database.commit()
        with self.assertRaisesRegex(ValueError, "mode de la sauvegarde incompatible"):
            restore(self.state, saved)
        self.assertEqual(value_at(self.state.database), "before")

    def test_update_unpack_keeps_fixtures_and_refuses_secrets_and_path_traversal(self):
        package = self.root / "candidate.zip"
        target = self.root / "expanded"
        target.mkdir()
        required = ("bot.py", "install.sh", "service-install.sh", ".env.example", "requirements.txt", "preflight.py")
        for extra in ("../escaped.py", ".env", "positions.db", "nested/module.py", "fixtures/secret.env"):
            with self.subTest(extra=extra):
                with zipfile.ZipFile(package, "w") as archive:
                    for member in (*required, extra):
                        archive.writestr(f"release/{member}", "fixture")
                with self.assertRaises(ValueError):
                    unpack_release(package, target)
                self.assertEqual(list(target.iterdir()), [])
        with zipfile.ZipFile(package, "w") as archive:
            for member in (*required, "geyser.proto", "LASERSTREAM_PROTO_LICENSE", "fixtures/mainnet.json"):
                archive.writestr(f"release/{member}", "fixture")
        unpack_release(package, target)
        self.assertEqual((target / "bot.py").read_text(), "fixture")
        self.assertEqual((target / "fixtures/mainnet.json").read_text(), "fixture")


if __name__ == "__main__":
    unittest.main()
