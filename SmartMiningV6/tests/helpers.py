import os
import pathlib
import socket
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FAKE_MINER = str(pathlib.Path(__file__).with_name("fake_miner.py"))

# Adresse Ravencoin de test construite localement (Base58Check, version 60) : aucune valeur reelle.
from smartmining import wallets as _w  # noqa: E402
import hashlib  # noqa: E402


def b58encode(b: bytes) -> str:
    n = int.from_bytes(b, "big")
    s = ""
    while n:
        n, r = divmod(n, 58)
        s = _w.B58[r] + s
    return "1" * (len(b) - len(b.lstrip(b"\0"))) + s


def make_b58check(version: int, payload: bytes) -> str:
    body = bytes([version]) + payload
    return b58encode(body + hashlib.sha256(hashlib.sha256(body).digest()).digest()[:4])


RVN_ADDR = make_b58check(60, bytes(range(20)))
ERG_ADDR = "9fRAWhdxEsTcdb8PhGNrZfwqa65zfkuYHAMmkQLcic1gdLSV5vA"


# Delai maximal accorde au demarrage d'un vrai sous-processus (bac a sable lent, antivirus, CI chargee).
# On attend une CONDITION observable avec cette echeance, jamais une duree fixe : les assertions restent
# identiques, seule la synchronisation change.
STARTUP_TIMEOUT = float(os.environ.get("SMARTMINING_TEST_TIMEOUT", "30"))


def wait_until(cond, timeout=STARTUP_TIMEOUT, step=0.1):
    """Evalue `cond()` jusqu'a ce qu'elle soit vraie ou que l'echeance soit atteinte ; renvoie sa derniere valeur."""
    deadline = time.monotonic() + timeout
    while True:
        v = cond()
        if v or time.monotonic() >= deadline:
            return v
        time.sleep(step)


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def open_files_under(root: pathlib.Path) -> list[str]:
    """Fichiers de `root` encore ouverts par CE processus (Linux : /proc/self/fd). Sous Windows, un fichier
    ouvert ne peut pas etre supprime (WinError 32) : on detecte la meme faute sous Linux pour qu'elle ne
    passe plus inapercue."""
    fd_dir = pathlib.Path("/proc/self/fd")
    if not fd_dir.is_dir():
        return []
    root_s = os.path.realpath(root)
    out = []
    for fd in fd_dir.iterdir():
        try:
            target = os.readlink(fd)
        except OSError:
            continue
        if target.startswith(root_s + os.sep):
            out.append(target)
    return sorted(set(out))


def _close_log_handlers_under(root: pathlib.Path):
    """Les commandes qui appellent util.setup_logging (watchdog...) laissent un fichier de log ouvert."""
    import logging
    root_s = os.path.realpath(root)
    lg = logging.getLogger()
    for h in list(lg.handlers):
        name = getattr(h, "baseFilename", None)
        if name and os.path.realpath(name).startswith(root_s + os.sep):
            lg.removeHandler(h)
            h.close()


class TmpHome(unittest.TestCase):
    """Isole data/ dans un dossier temporaire pour chaque test.

    Le dossier est supprime par un `addCleanup` enregistre EN PREMIER : unittest execute les nettoyages en
    ordre inverse, donc APRES ceux des tests (fermeture de la base SQLite, arret du moteur et des mineurs).
    Avec un `tearDown`, la suppression avait lieu AVANT ces fermetures : sans effet sous Linux, mais refusee
    sous Windows (fichier ouvert, WinError 32), d'ou 62 erreurs lors de la premiere installation reelle."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self._tmp.name)
        self._old = os.environ.get("SMARTMINING_HOME")
        os.environ["SMARTMINING_HOME"] = str(self.home)
        self.addCleanup(self._cleanup_home)

    def _cleanup_home(self):
        if self._old is None:
            os.environ.pop("SMARTMINING_HOME", None)
        else:
            os.environ["SMARTMINING_HOME"] = self._old
        _close_log_handlers_under(self.home)
        # Un thread de lecture peut terminer de fermer son fichier juste apres l'arret d'un processus.
        leaked = wait_until(lambda: not open_files_under(self.home), timeout=5) or open_files_under(self.home)
        if leaked is not True and leaked:
            self._tmp.cleanup()
            raise AssertionError(f"Fichiers encore ouverts en fin de test (refuses par Windows) : {leaked}")
        last = None
        for _ in range(25):          # Windows : un antivirus peut verrouiller un fichier quelques instants
            try:
                self._tmp.cleanup()
                return
            except PermissionError as e:
                last = e
                time.sleep(0.2)
        raise last


def pid_alive(pid: int) -> bool:
    """Processus vivant ? (multiplateforme, sans dependance ; un zombie Linux compte comme termine)."""
    if sys.platform == "win32":
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == 259                    # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        with open(f"/proc/{pid}/stat") as f:
            if f.read().rsplit(")", 1)[1].split()[0] == "Z":
                return False
    except OSError:
        pass
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def wtm_payload(now=None, **over):
    """Structure de coins.json (champs utilises par le moteur) avec valeurs de TEST."""
    now = now or time.time()
    coins = {
        "Ravencoin": {"id": 234, "tag": "RVN", "algorithm": "KawPow", "block_time": "60.0", "block_reward": 1250.0,
                      "block_reward24": 1250.0, "nethash": 5.0e12, "exchange_rate": 2.0e-7, "exchange_rate24": 2.1e-7,
                      "exchange_rate_vol": 3.5, "lagging": False, "timestamp": now},
        "Ergo": {"id": 340, "tag": "ERG", "algorithm": "Autolykos", "block_time": 120, "block_reward": 6.0, "block_reward24": 6.0,
                 "nethash": 1.5e13, "exchange_rate": 1.5e-5, "exchange_rate24": 1.5e-5, "exchange_rate_vol": 2.0,
                 "lagging": False, "timestamp": now},
    }
    for k, v in over.items():
        coins[k] = v
    return {"coins": coins}


FIAT = {"data": {"currency": "BTC", "rates": {"USD": "100000.0", "EUR": "92000.0"}}}
