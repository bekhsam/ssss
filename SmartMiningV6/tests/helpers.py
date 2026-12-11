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


class TmpHome(unittest.TestCase):
    """Isole data/ dans un dossier temporaire pour chaque test."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self._tmp.name)
        self._old = os.environ.get("SMARTMINING_HOME")
        os.environ["SMARTMINING_HOME"] = str(self.home)

    def tearDown(self):
        if self._old is None:
            os.environ.pop("SMARTMINING_HOME", None)
        else:
            os.environ["SMARTMINING_HOME"] = self._old
        self._tmp.cleanup()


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
