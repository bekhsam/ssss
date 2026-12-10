"""Shared state paths and crash-tolerant offline deployment operations."""

import fcntl
import json
import os
import shutil
import sqlite3
import stat
import tempfile
import time
import zipfile
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from dotenv import dotenv_values


@dataclass(frozen=True)
class Deployment:
    mode: str
    database: Path
    backup_dir: Path
    cursor: Path
    controls: Path


def config():
    values = dotenv_values(".env")
    return {key: value for key, value in values.items() if value is not None} | dict(os.environ)


def reporter_settings(settings):
    separate = settings.get("TG_ENV_PATH")
    if separate:
        for_reporter = {
            key: value for key, value in dotenv_values(separate).items() if value is not None
        }
        merged = settings | for_reporter
        for key in ("MODE", "SNIPER_DB_PATH", "SNIPER_CONTROLS_PATH", "WALLETS_TO_COPY", "TG_CURSOR_PATH"):
            if settings.get(key):
                merged[key] = settings[key]
        return merged | dict(os.environ)
    return settings


def state_paths(settings):
    mode = settings.get("MODE", "observe")
    if mode not in {"observe", "paper", "live"}:
        raise ValueError("MODE invalide")
    path = lambda key, default: Path(settings.get(key) or default).resolve()
    return Deployment(
        mode,
        path("SNIPER_DB_PATH", f"v7_{mode}.db"),
        path("BACKUP_DIR", "backups"),
        Path(reporter_settings(settings).get("TG_CURSOR_PATH") or f"reporter_{mode}.cursor").resolve(),
        path("SNIPER_CONTROLS_PATH", f"controls_{mode}.db"),
    )


def sync_file(path):
    with path.open("rb") as handle:
        os.fsync(handle.fileno())


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def quick_check(database):
    if database.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("contrôle d’intégrité SQLite en échec")


def read_only(path):
    return sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=1)


def snapshot(database, destination):
    """Read the entire WAL-consistent state and publish without replacing a file."""
    database = database.resolve(strict=True)
    destination = destination.resolve()
    if destination.exists() or destination == database:
        raise FileExistsError("le fichier de sauvegarde existe déjà")
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".snapshot-", delete=False) as handle:
        staged = Path(handle.name)
    try:
        deadline = time.monotonic() + 30

        def progress(_status, _remaining, _total):
            if time.monotonic() >= deadline:
                raise TimeoutError("délai de sauvegarde SQLite dépassé")

        with closing(read_only(database)) as source, closing(sqlite3.connect(staged)) as target:
            source.backup(target, pages=128, progress=progress, sleep=0.1)
            target.execute("PRAGMA journal_mode=DELETE")
            quick_check(target)
        sync_file(staged)
        os.link(staged, destination)
        sync_directory(destination.parent)
    finally:
        staged.unlink(missing_ok=True)
    return destination


def dated_snapshot(state, parent):
    parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    return snapshot(state.database, parent / f"{state.mode}-{stamp}.db")


@contextmanager
def file_lock(path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("arrêtez d’abord le moteur et le reporter") from error
        yield
    finally:
        os.close(fd)


def sidecars(path):
    return [path, Path(f"{path}-wal"), Path(f"{path}-shm"), Path(f"{path}-journal")]


def restore(state, source):
    """Replace the legacy base only after validation and preservation of old files."""
    source = source.resolve(strict=True)
    old_paths = sidecars(state.database) + sidecars(state.controls) + [state.cursor]
    if len(set(old_paths)) != len(old_paths) or source in old_paths:
        raise ValueError("les chemins source, base, commandes et curseur doivent être distincts")
    state.database.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with ExitStack() as locks:
        locks.enter_context(file_lock(state.database.with_suffix(state.database.suffix + ".lock")))
        locks.enter_context(file_lock(state.cursor.with_suffix(".lock")))
        with tempfile.TemporaryDirectory(dir=state.database.parent, prefix=".restauration-") as work:
            candidate = snapshot(source, Path(work) / "database")
            with closing(sqlite3.connect(candidate)) as restored:
                with restored:
                    restored.execute("CREATE TABLE IF NOT EXISTS runtime_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                    mode = restored.execute("SELECT value FROM runtime_settings WHERE key='mode'").fetchone()
                    if (mode is None and state.mode == "live") or (mode is not None and mode != (state.mode,)):
                        raise ValueError("mode de la sauvegarde incompatible")
                    restored.execute("INSERT OR REPLACE INTO runtime_settings VALUES ('paused', '1')")
            sync_file(candidate)
            archive = Path(tempfile.mkdtemp(dir=state.database.parent, prefix="avant-restauration-"))
            moved = []
            replaced = False
            database_companions = set(sidecars(state.database)[1:])
            try:
                for index, old in enumerate(old_paths):
                    if old.is_file():
                        parked = archive / str(index)
                        shutil.copy2(old, parked)
                        sync_file(parked)
                        moved.append((old, parked))
                manifest = archive / "manifest.json"
                manifest.write_text(json.dumps({entry.name: str(original) for original, entry in moved}, indent=2))
                sync_file(manifest)
                sync_directory(archive)
                sync_directory(archive.parent)

                if any(old in database_companions for old, _ in moved):
                    with closing(sqlite3.connect(state.database, timeout=1)) as current:
                        busy, *_ = current.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                        if busy or current.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                            raise RuntimeError("SQLite utilise encore le journal de l’ancienne base")
                        quick_check(current)
                    sync_file(state.database)
                for old, _ in moved:
                    if old != state.database:
                        old.unlink(missing_ok=True)
                        sync_directory(old.parent)
                os.replace(candidate, state.database)
                replaced = True
                sync_directory(state.database.parent)
            except BaseException:
                if not replaced:
                    for old, parked in moved:
                        if old not in database_companions and not old.exists():
                            shutil.copy2(parked, old)
                            sync_directory(old.parent)
                raise
            return archive


def unpack_release(path, directory):
    """Extract one size-bounded release without trusting ZIP member paths."""
    with zipfile.ZipFile(path) as archive:
        members = [member for member in archive.infolist() if not member.is_dir()]
        if not members or len(members) > 256 or sum(member.file_size for member in members) > 64 * 1024 * 1024:
            raise ValueError("taille de l’archive de mise à jour inattendue")
        paths = [PurePosixPath(member.filename) for member in members]
        roots = [member.parts[:-1] for member in paths if member.name == "install.sh"]
        if len(roots) != 1 or len(roots[0]) > 1:
            raise ValueError("l’archive doit contenir un projet au niveau racine")
        prefix = roots[0]
        if any(path.parts[:len(prefix)] != prefix for path in paths):
            raise ValueError("fichier de mise à jour en dehors du projet")
        relatives = [PurePosixPath(*path.parts[len(prefix):]) for path in paths]
        required = {"bot.py", "install.sh", "service-install.sh", ".env.example", "requirements.txt", "preflight.py"}
        if len(set(relatives)) != len(paths) or not required <= {str(path) for path in relatives}:
            raise ValueError("l’archive contient des doublons ou ne contient pas le projet complet")
        for member, path, relative in zip(members, paths, relatives, strict=True):
            kind = stat.S_IFMT(member.external_attr >> 16)
            approved_root = len(relative.parts) == 1 and (
                relative.name in {".env.example", "LASERSTREAM_PROTO_LICENSE"}
                or (not relative.name.startswith(".") and relative.suffix in {".py", ".sh", ".md", ".txt", ".proto"})
            )
            approved_fixture = (
                len(relative.parts) == 2 and relative.parts[0] == "fixtures"
                and (relative.name == "README.md" or (not relative.name.startswith(".") and relative.suffix == ".json"))
            )
            if (
                path.is_absolute()
                or ".." in path.parts
                or "\\" in member.filename
                or kind not in {0, stat.S_IFREG}
                or not (approved_root or approved_fixture)
            ):
                raise ValueError("fichier de mise à jour non autorisé")
        for member, relative in zip(members, relatives, strict=True):
            target = directory / relative
            target.parent.mkdir(exist_ok=True, mode=0o700)
            with archive.open(member) as source, target.open("xb") as destination:
                shutil.copyfileobj(source, destination)


def preserve_config(directory):
    from dotenv import set_key

    source = Path(".env")
    if (not source.is_file() or source.is_symlink() or source.stat().st_uid != os.geteuid()
            or stat.S_IMODE(source.stat().st_mode) != 0o600):
        raise ValueError("un fichier .env privé est nécessaire pour la mise à jour")
    settings = config()
    state = state_paths(settings)
    target = directory / ".env"
    target.touch(mode=0o600, exist_ok=False)
    shutil.copyfile(source, target)
    paths = {
        "SNIPER_DB_PATH": state.database,
        "BACKUP_DIR": state.backup_dir,
        "TG_CURSOR_PATH": state.cursor,
        "SNIPER_CONTROLS_PATH": state.controls,
    }
    if settings.get("TG_ENV_PATH"):
        paths["TG_ENV_PATH"] = Path(settings["TG_ENV_PATH"]).resolve(strict=True)
    for key, value in paths.items():
        set_key(target, key, str(value))
    target.chmod(0o600)
    sync_file(target)
    return state
