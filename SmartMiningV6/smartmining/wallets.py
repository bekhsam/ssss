"""Validation des adresses publiques (aucune cle privee n'est jamais demandee ni stockee).

Checksums reellement verifies : Base58Check (BTC, RVN...), Bech32/Bech32m (BTC segwit),
EIP-55 Keccak-256 (ETC et reseaux EVM), Ergo (Blake2b-256), CashAddr (polymod BCH).
Les autres formats ne sont verifies que par motif : l'assistant exige alors une
confirmation explicite (champ "confirmed": true) apres verification manuelle.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
BECH32 = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def b58decode(s: str) -> bytes:
    n = 0
    for ch in s:
        i = B58.find(ch)
        if i < 0:
            raise ValueError("caractere base58 invalide")
        n = n * 58 + i
    full = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    pad = len(s) - len(s.lstrip("1"))
    return b"\x00" * pad + full


def b58check(s: str) -> bytes:
    raw = b58decode(s)
    if len(raw) < 5:
        raise ValueError("trop court")
    body, chk = raw[:-4], raw[-4:]
    if hashlib.sha256(hashlib.sha256(body).digest()).digest()[:4] != chk:
        raise ValueError("checksum base58 invalide")
    return body


# ------------------------------------------------------------- bech32 / bech32m (BIP-173/350)
def _bech32_polymod(values):
    gen = [0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3]
    chk = 1
    for v in values:
        b = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ v
        for i in range(5):
            chk ^= gen[i] if (b >> i) & 1 else 0
    return chk


def bech32_decode(addr: str):
    if addr.lower() != addr and addr.upper() != addr:
        raise ValueError("casse mixte")
    addr = addr.lower()
    pos = addr.rfind("1")
    if pos < 1 or pos + 7 > len(addr) or len(addr) > 90:
        raise ValueError("format bech32")
    hrp, data = addr[:pos], addr[pos + 1:]
    if any(c not in BECH32 for c in data):
        raise ValueError("caractere bech32 invalide")
    d = [BECH32.find(c) for c in data]
    const = _bech32_polymod([ord(x) >> 5 for x in hrp] + [0] + [ord(x) & 31 for x in hrp] + d)
    if const == 1:
        enc = "bech32"
    elif const == 0x2BC830A3:
        enc = "bech32m"
    else:
        raise ValueError("checksum bech32 invalide")
    return hrp, d[:-6], enc


def _convertbits(data, frm, to, pad=True):
    acc = bits = 0
    out = []
    maxv = (1 << to) - 1
    for v in data:
        acc = (acc << frm) | v
        bits += frm
        while bits >= to:
            bits -= to
            out.append((acc >> bits) & maxv)
    if pad and bits:
        out.append((acc << (to - bits)) & maxv)
    elif not pad and (bits >= frm or (acc << (to - bits)) & maxv):
        raise ValueError("padding invalide")
    return out


def segwit_check(addr: str, hrp: str) -> None:
    h, data, enc = bech32_decode(addr)
    if h != hrp or not data:
        raise ValueError(f"prefixe attendu {hrp}")
    ver, prog = data[0], bytes(_convertbits(data[1:], 5, 8, False))
    if ver > 16 or not 2 <= len(prog) <= 40:
        raise ValueError("programme segwit invalide")
    if ver == 0 and len(prog) not in (20, 32):
        raise ValueError("longueur v0 invalide")
    if (ver == 0) != (enc == "bech32"):
        raise ValueError("encodage bech32/bech32m incoherent")


# ------------------------------------------------------------- Keccak-256 (EIP-55)
_RC = [0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000, 0x000000000000808B,
       0x0000000080000001, 0x8000000080008081, 0x8000000000008009, 0x000000000000008A, 0x0000000000000088,
       0x0000000080008009, 0x000000008000000A, 0x000000008000808B, 0x800000000000008B, 0x8000000000008089,
       0x8000000000008003, 0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
       0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008]
_ROT = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61], [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]
_M = (1 << 64) - 1


def _rol(x, n):
    return ((x << n) | (x >> (64 - n))) & _M if n else x


def _keccak_f(a):
    for rc in _RC:
        c = [a[x][0] ^ a[x][1] ^ a[x][2] ^ a[x][3] ^ a[x][4] for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
        a = [[a[x][y] ^ d[x] for y in range(5)] for x in range(5)]
        b = [[0] * 5 for _ in range(5)]
        for x in range(5):
            for y in range(5):
                b[y][(2 * x + 3 * y) % 5] = _rol(a[x][y], _ROT[x][y])
        a = [[b[x][y] ^ ((~b[(x + 1) % 5][y]) & b[(x + 2) % 5][y]) for y in range(5)] for x in range(5)]
        a[0][0] ^= rc
    return a


def keccak256(data: bytes) -> bytes:
    rate = 136
    msg = bytearray(data) + b"\x01"
    while len(msg) % rate:
        msg += b"\x00"
    msg[-1] |= 0x80
    a = [[0] * 5 for _ in range(5)]
    for off in range(0, len(msg), rate):
        block = msg[off:off + rate]
        for i in range(rate // 8):
            x, y = i % 5, i // 5
            a[x][y] ^= int.from_bytes(block[8 * i:8 * i + 8], "little")
        a = _keccak_f(a)
    out = b""
    for i in range(4):
        out += a[i % 5][i // 5].to_bytes(8, "little")
    return out


def evm_check(addr: str) -> None:
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", addr):
        raise ValueError("adresse EVM : 0x + 40 hexadecimaux")
    body = addr[2:]
    if body.islower() or body.isupper():
        return  # pas de checksum EIP-55 : format accepte mais non verifiable
    h = keccak256(body.lower().encode()).hex()
    for c, hc in zip(body, h):
        if c.isalpha() and (c.isupper() != (int(hc, 16) >= 8)):
            raise ValueError("checksum EIP-55 invalide")


def ergo_check(addr: str) -> None:
    raw = b58decode(addr)
    if len(raw) < 5:
        raise ValueError("trop court")
    body, chk = raw[:-4], raw[-4:]
    if hashlib.blake2b(body, digest_size=32).digest()[:4] != chk:
        raise ValueError("checksum Ergo invalide")
    if body[0] & 0xF0 != 0x00:
        raise ValueError("adresse Ergo non mainnet")
    if body[0] & 0x0F not in (1, 2, 3):
        raise ValueError("type d'adresse Ergo inconnu")


def _cashaddr_polymod(values):
    gens = [0x98F2BC8E61, 0x79B76D99E2, 0xF33E5FB3C4, 0xAE2EABE2A8, 0x1E4F43E470]
    c = 1
    for d in values:
        c0 = c >> 35
        c = ((c & 0x07FFFFFFFF) << 5) ^ d
        for i in range(5):
            if (c0 >> i) & 1:
                c ^= gens[i]
    return c ^ 1


def cashaddr_check(addr: str, prefix: str) -> None:
    a = addr.lower()
    if ":" in a:
        p, payload = a.split(":", 1)
    else:
        p, payload = prefix, a
    if p != prefix or any(ch not in BECH32 for ch in payload) or len(payload) < 9:
        raise ValueError(f"format CashAddr '{prefix}:' attendu")
    vals = [ord(ch) & 31 for ch in p] + [0] + [BECH32.find(ch) for ch in payload]
    if _cashaddr_polymod(vals) != 0:
        raise ValueError("checksum CashAddr invalide")


# ------------------------------------------------------------- registre par crypto
@dataclass
class Spec:
    kind: str
    params: dict
    network: str
    checksum: bool


REGISTRY: dict[str, Spec] = {
    "BTC": Spec("btc", {}, "Bitcoin mainnet", True),
    "RVN": Spec("base58check", {"versions": [60, 122]}, "Ravencoin mainnet (adresses R...)", True),
    "ETC": Spec("evm", {}, "Ethereum Classic mainnet (chainId 61) - ne pas utiliser une adresse d'echange ETH", True),
    "ERG": Spec("ergo", {}, "Ergo mainnet (adresses 9...)", True),
    "BCH": Spec("cashaddr", {"prefix": "bitcoincash"}, "Bitcoin Cash", True),
    "XEL": Spec("regex", {"pattern": r"xel:[a-z0-9]{50,70}"}, "Xelis mainnet", False),
    "CFX": Spec("regex", {"pattern": r"cfx:[a-z0-9]{40,50}"}, "Conflux Core Space (CIP-37, pas eSpace)", False),
    "NEXA": Spec("regex", {"pattern": r"nexa:[a-z0-9]{40,100}"}, "Nexa mainnet", False),
}


@dataclass
class Result:
    ok: bool
    checksum_verified: bool
    message: str
    network: str = ""


def validate(tag: str, address: str, custom: dict | None = None) -> Result:
    """Valide une adresse publique pour la crypto `tag`.

    `custom` (optionnel) : {"kind": "regex", "pattern": "..."} ou {"kind": "base58check", "versions": [..]}
    pour une crypto absente du registre (ex. PRL), a verifier sur la documentation officielle du projet."""
    address = (address or "").strip()
    if not address:
        return Result(False, False, "adresse vide")
    if re.search(r"\s", address) or len(address) > 120:
        return Result(False, False, "espaces ou longueur invalide")
    words = address.split()
    if len(words) >= 12 or re.fullmatch(r"(0x)?[0-9a-fA-F]{64}", address):
        return Result(False, False, "CECI RESSEMBLE A UNE CLE PRIVEE / PHRASE DE RECUPERATION : ne jamais la saisir")
    spec = REGISTRY.get(tag.upper())
    if custom:
        spec = Spec(custom.get("kind", "regex"), custom, custom.get("network", tag), custom.get("kind") in ("base58check", "evm", "ergo", "cashaddr", "bech32"))
    if spec is None:
        return Result(False, False, f"aucun format connu pour {tag} : ajouter 'format' dans wallets.{tag} d'apres la documentation officielle")
    try:
        k, p = spec.kind, spec.params
        if k == "btc":
            if address.lower().startswith("bc1"):
                segwit_check(address, "bc")
            else:
                body = b58check(address)
                if len(body) != 21 or body[0] not in (0, 5):
                    raise ValueError("version BTC invalide")
        elif k == "base58check":
            body = b58check(address)
            if len(body) != 21 or body[0] not in p["versions"]:
                raise ValueError("prefixe de version incorrect pour ce reseau")
        elif k == "bech32":
            segwit_check(address, p["hrp"])
        elif k == "evm":
            evm_check(address)
        elif k == "ergo":
            ergo_check(address)
        elif k == "cashaddr":
            cashaddr_check(address, p["prefix"])
        elif k == "regex":
            if not re.fullmatch(p["pattern"], address):
                raise ValueError("format inattendu")
        else:
            raise ValueError(f"type de validation inconnu {k}")
    except (ValueError, KeyError) as e:
        return Result(False, False, str(e), spec.network)
    verified = spec.checksum and not (spec.kind == "evm" and (address[2:].islower() or address[2:].isupper()))
    msg = "adresse valide (checksum verifie)" if verified else "format plausible, CHECKSUM NON VERIFIE : verifier caractere par caractere"
    return Result(True, verified, msg, spec.network)


def usable_wallet(cfg: dict, tag: str) -> str | None:
    """Renvoie l'adresse utilisable pour `tag`, ou None (la crypto est alors exclue du minage)."""
    w = (cfg.get("wallets") or {}).get(tag)
    if not w:
        return None
    r = validate(tag, w.get("address", ""), w.get("format"))
    if not r.ok:
        return None
    if not r.checksum_verified and not w.get("confirmed"):
        return None
    return w["address"].strip()


EXCHANGE_NOTES = {
    "binance": "Adresse de depot d'echange : verifier que le reseau exact est supporte en depot et qu'aucun MEMO/TAG n'est requis. "
               "Les echanges peuvent refuser ou retarder les depots issus de coinbase de minage ; un wallet personnel est preferable.",
    "bybit": "Meme remarque que Binance : reseau exact, absence de memo, politique sur les depots de minage a verifier.",
    "ledger": "Verifier dans Ledger Live / la documentation Ledger que la crypto et le reseau sont pris en charge (sinon wallet tiers compatible).",
    "trustwallet": "Verifier dans Trust Wallet que la crypto native (pas un jeton wrappe sur un autre reseau) est prise en charge.",
}
