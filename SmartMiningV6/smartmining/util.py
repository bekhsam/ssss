"""Outils communs : chemins, ecriture atomique, journalisation expurgee, verrou d'instance."""
from __future__ import annotations

import json
import logging
import logging.handlers
import os
import pathlib
import re
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
IS_WINDOWS = sys.platform == "win32"


def data_dir() -> pathlib.Path:
    """Dossier des donnees variables (config, base, journaux).

    SMARTMINING_HOME permet aux tests d'isoler leurs fichiers."""
    d = pathlib.Path(os.environ.get("SMARTMINING_HOME", ROOT / "data"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def atomic_write_text(path: pathlib.Path, text: str) -> None:
    """Ecrit un fichier sans jamais laisser de version tronquee (coupure de courant)."""
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_json(path: pathlib.Path, obj) -> None:
    atomic_write_text(path, json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=False) + "\n")


def read_json(path: pathlib.Path, default=None):
    path = pathlib.Path(path)
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8-sig"))


# ---------------------------------------------------------------- secrets / logs
_SECRET_PATTERNS = [
    re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b"),          # token Telegram BotFather
    re.compile(r"(bot)\d{6,12}:[A-Za-z0-9_-]{30,}"),         # dans une URL api.telegram.org/bot<token>
    re.compile(r"(?i)(api[_-]?key|token|secret|password)=([^&\s\"']+)"),
]
_extra_secrets: set[str] = set()


def register_secret(value: str | None) -> None:
    """Toute valeur enregistree ici sera masquee dans les journaux et messages."""
    if value and len(value) >= 6:
        _extra_secrets.add(value)


def redact(text: str) -> str:
    text = str(text)
    for s in sorted(_extra_secrets, key=len, reverse=True):
        text = text.replace(s, "***")
    text = _SECRET_PATTERNS[0].sub("***", text)
    text = _SECRET_PATTERNS[1].sub(r"\1***", text)
    text = _SECRET_PATTERNS[2].sub(r"\1=***", text)
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # message mal forme : on le garde tel quel mais expurge
            msg = str(record.msg)
        record.msg = redact(msg)
        record.args = ()
        if record.exc_info and record.exc_info[1] is not None:
            record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        return True


def setup_logging(name: str = "engine", level=logging.INFO) -> logging.Logger:
    logdir = data_dir() / "logs"
    logdir.mkdir(exist_ok=True)
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
        h.close()            # sinon le fichier de log precedent reste ouvert
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = logging.handlers.RotatingFileHandler(logdir / f"{name}.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    fh.addFilter(RedactingFilter())
    root.addHandler(fh)
    if sys.stderr is not None:
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        sh.addFilter(RedactingFilter())
        root.addHandler(sh)
    root.setLevel(level)
    return logging.getLogger("smartmining")


# ---------------------------------------------------------------- instance unique
class InstanceLock:
    """Verrou exclusif sur fichier : libere automatiquement par l'OS si le processus meurt."""

    def __init__(self, name: str):
        self.path = data_dir() / f"{name}.lock"
        self._f = None

    def acquire(self) -> bool:
        f = open(self.path, "a+")
        try:
            if IS_WINDOWS:
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        f.seek(0)
        f.truncate()
        f.write(str(os.getpid()))
        f.flush()
        self._f = f
        return True

    def release(self) -> None:
        if self._f:
            try:
                if IS_WINDOWS:
                    import msvcrt
                    self._f.seek(0)
                    msvcrt.locking(self._f.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self._f.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            self._f.close()
            self._f = None

    def __enter__(self):
        if not self.acquire():
            raise RuntimeError(f"Une autre instance est deja active ({self.path.name})")
        return self

    def __exit__(self, *a):
        self.release()


def fmt_duration(seconds: float) -> str:
    seconds = int(max(0, seconds))
    d, r = divmod(seconds, 86400)
    h, r = divmod(r, 3600)
    m, _ = divmod(r, 60)
    return (f"{d}j " if d else "") + f"{h:02d}h{m:02d}"


def monotonic() -> float:
    return time.monotonic()


HASH_UNITS = {"H": 1.0, "KH": 1e3, "MH": 1e6, "GH": 1e9, "TH": 1e12, "PH": 1e15, "EH": 1e18,
              "SOL": 1.0, "G": 1.0}


def to_hs(value: float, unit: str) -> float:
    """Convertit un hashrate exprime dans `unit` (H, KH, MH, GH, TH, suffixe /s accepte) en H/s."""
    u = unit.upper().replace("/S", "").replace(" ", "")
    if u not in HASH_UNITS:
        raise ValueError(f"Unite de hashrate inconnue : {unit}")
    return float(value) * HASH_UNITS[u]


def human_hs(hs: float) -> str:
    for u, f in (("EH", 1e18), ("PH", 1e15), ("TH", 1e12), ("GH", 1e9), ("MH", 1e6), ("KH", 1e3)):
        if hs >= f:
            return f"{hs / f:.2f} {u}/s"
    return f"{hs:.2f} H/s"
