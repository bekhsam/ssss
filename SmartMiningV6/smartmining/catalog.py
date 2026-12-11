"""Cryptos detectees, profils operationnels, profils incomplets (aucune estimation inventee).

Trois categories, toujours affichees separement :

1. **Detectees** : cryptos presentes dans la source de cotation dont l'algorithme est minable sur GPU
   NVIDIA par un mineur du catalogue. Detectee ne veut PAS dire rentable ni configuree.
2. **Operationnelles** : profil active + adresse publique valide + hashrate MESURE (benchmark) +
   executable du mineur present + pool + cotation exploitable + non bloque.
3. **Incompletes** : profil (ou modele fourni) auquel il manque au moins un element ; la liste
   ``manque`` dit lequel : wallet, benchmark, mineur, pool, cotation, active, bloque, profil.

Correspondance algorithme -> mineurs etablie a partir des README officiels (consultes le 11/12/2026) :
- Rigel 1.23.x  : github.com/rigelminer/rigel (tableau "Supported algorithms") ;
- SRBMiner-Multi 3.9.x : github.com/doktor83/SRBMiner-Multi (liste des algorithmes, colonne N = NVIDIA) ;
- lolMiner 1.98 : github.com/Lolliedieb/lolMiner-releases (tableau "Supported Algorithm").
Un algorithme absent de cette table n'est pas declare compatible (pas de supposition).
"""
from __future__ import annotations

import json
import pathlib
import re

from .profit import norm_algo

# Noms d'algorithme cote MINEUR (normalises) pour chaque mineur, restreints au GPU NVIDIA.
MINER_ALGOS: dict[str, set[str]] = {
    "rigel": {"abelian", "alephium", "autolykos2", "etchash", "ethash", "fishhash", "karlsenhashv2", "kawpow",
              "nexapow", "octopus", "progpowz", "sha256ton", "sha3x", "sha512256d", "xelishashv3", "zil"},
    "srbminer": {"evrprogpow", "firopow", "fishhash", "heavyhash", "kawpow", "meowpow", "neb", "noid", "oggpow",
                 "pearlhash", "phihash", "progpowepic", "progpowzano", "qhash", "quantus", "sha256dcsd", "verthash",
                 "xelishashv3", "xhash", "yescrypt", "yescryptr16", "yescryptr32", "yescryptr8", "yespower",
                 "lyra2v2webchain"},
    "lolminer": {"alephium", "autolykos2", "beamhashiii", "cuckoo29", "cuckarood29", "cuckaroom29", "cuckaroo30ctxc",
                 "cuckatoo31", "cuckatoo32", "equihash1445", "equihash1927", "equihash2109", "etchash", "ethash",
                 "ironfish", "kheavyhash", "karlsenhash", "karlsenhashv2", "nexapow", "octopus", "pyrinhash",
                 "pyrinhashv2", "sha512256d", "sha3x", "sha256ton", "zelhash"},
}

# Noms d'algorithme de la SOURCE (WhatToMine) ou des mineurs -> nom canonique. Liste explicite et courte :
# un nom inconnu reste "non reconnu" plutot que d'etre rapproche au hasard.
ALIASES = {
    "autolykos": "autolykos2", "autolykosv2": "autolykos2",
    "blake3": "alephium",
    "progpowzano": "progpowz", "progpowz": "progpowz",
    "radiant": "sha512256d",
    "karlsen": "karlsenhash", "karlsenv2": "karlsenhashv2",
    "nexa": "nexapow",
    "pyrin": "pyrinhash", "pyrinv2": "pyrinhashv2",
    "kaspa": "kheavyhash",
    "beamhash3": "beamhashiii",
    "equihash1445": "equihash1445", "equihash14455": "equihash1445",
    "equihash1927": "equihash1927", "equihash2109": "equihash2109",
    "tongram": "sha256ton", "ton": "sha256ton",
    "flux": "zelhash",
    "xelishash3": "xelishashv3",
    "progpowepic": "progpowepic",
}


def is_marketplace(coin: dict) -> bool:
    """Entrees de la source qui ne sont PAS des cryptos : tarifs de la place de marche NiceHash
    (« Nicehash-Autolykos », tag NICEHASH) publies par WhatToMine a cote des vraies cryptos."""
    return str(coin.get("tag", "")).upper() == "NICEHASH" or str(coin.get("name", "")).lower().startswith("nicehash")


def canon(algorithm: str) -> str:
    a = norm_algo(re.sub(r"\(.*?\)", lambda m: m.group(0) if re.search(r"\d", m.group(0)) else "", algorithm))
    return ALIASES.get(a, a)


def compatible_miners(algorithm: str) -> list[str]:
    c = canon(algorithm)
    out = []
    for miner, algos in MINER_ALGOS.items():
        if c in {ALIASES.get(x, x) for x in algos}:
            out.append(miner)
    return out


def load_templates() -> list[dict]:
    path = pathlib.Path(__file__).with_name("templates.json")
    return json.loads(path.read_text(encoding="utf-8"))["templates"]


SOURCE_REASONS = ("absente de la source", "algorithme different", "lagging", "en retard", "perimee", "liquidite",
                  "unite incoherente", "revenu nul", "incoherent", "resultat", "aucune cotation")


def classify(cfg: dict, estimates: list, catalog: list[dict], *, blocked: dict | None = None,
             exe_exists=lambda p: pathlib.Path(p).is_file(), usable_wallet=None, templates: list[dict] | None = None,
             indicative: dict | None = None) -> dict:
    """Vue structuree pour le tableau de bord, Telegram /profit, le diagnostic et `smartmining catalog`."""
    from . import wallets
    usable_wallet = usable_wallet or (lambda tag: wallets.usable_wallet(cfg, tag))
    blocked = blocked or {}
    ests = {e.profile: e for e in estimates}
    profiles_out = []
    configured_tags = set()
    configured_algos = {}
    for p in cfg.get("profiles", []):
        configured_tags.add(p["tag"].upper())
        missing = []
        if not p.get("enabled"):
            missing.append("active")
        if not usable_wallet(p["tag"]):
            missing.append("wallet")
        if float(p.get("hashrate") or 0) <= 0:
            missing.append("benchmark")
        if not exe_exists(p.get("exe", "")):
            missing.append("mineur")
        if not p.get("pools"):
            missing.append("pool")
        e = ests.get(p["id"])
        reason = e.excluded if e else "aucune cotation"
        if reason and any(k in reason for k in SOURCE_REASONS):
            missing.append("cotation")
        if p["id"] in blocked:
            missing.append("bloque")
        ok = not missing and e is not None and not e.excluded
        if not ok and not missing:
            missing.append("cotation")
        if float(p.get("hashrate") or 0) > 0:
            configured_algos.setdefault(canon(p["algorithm"]), p["id"])
        profiles_out.append({
            "id": p["id"], "coin": p["coin"], "tag": p["tag"], "algorithm": p["algorithm"], "miner": p.get("miner"),
            "status": "operationnel" if ok else "incomplet", "manque": missing, "raison": reason or "",
            "usd_day": e.usd_day if ok else None, "eur_day": e.eur_day if ok else None,
        })
    ids = {p["id"] for p in cfg.get("profiles", [])}
    for t in templates if templates is not None else load_templates():
        if t["id"] in ids or t["tag"].upper() in configured_tags:
            continue
        missing = ["profil"]
        if not usable_wallet(t["tag"]):
            missing.append("wallet")
        missing.append("benchmark")
        if not t.get("pools"):
            missing.append("pool")
        profiles_out.append({"id": t["id"], "coin": t["coin"], "tag": t["tag"], "algorithm": t["algorithm"],
                             "miner": t.get("miner"), "status": "modele", "manque": missing,
                             "raison": "modele fourni, non configure (python -m smartmining setup)",
                             "usd_day": None, "eur_day": None})
    detected = []
    seen = set()
    for c in catalog:
        key = (c["tag"], canon(c["algorithm"]))
        if key in seen or c.get("testing") or is_marketplace(c):
            continue
        seen.add(key)
        miners = compatible_miners(c["algorithm"])
        if not miners:
            continue
        ind = (indicative or {}).get(c["tag"])
        detected.append({"name": c["name"], "tag": c["tag"], "algorithm": c["algorithm"], "miners": miners,
                         "profile": next((p["id"] for p in cfg.get("profiles", []) if p["tag"].upper() == c["tag"]), None),
                         "lagging": bool(c.get("lagging")),
                         "same_algo_benchmark": configured_algos.get(canon(c["algorithm"])),
                         "indicative_usd_day": ind})
    detected.sort(key=lambda d: (d["profile"] is None, -(d["indicative_usd_day"] or 0), d["tag"]))
    return {
        "detected": detected, "detected_total": len({c["tag"] for c in catalog if not is_marketplace(c)}),
        "operational": [p for p in profiles_out if p["status"] == "operationnel"],
        "incomplete": [p for p in profiles_out if p["status"] != "operationnel"],
    }


def text(view: dict, limit=15) -> str:
    lines = [f"OPERATIONNELS ({len(view['operational'])}) - estimations brutes, hors electricite :"]
    for p in view["operational"]:
        lines.append(f"  ✓ {p['tag']} {p['algorithm']} ({p['miner']}) : {p['usd_day']:.3f} $/j | {p['eur_day']:.3f} €/j")
    lines.append(f"INCOMPLETS ({len(view['incomplete'])}) :")
    for p in view["incomplete"]:
        lines.append(f"  ✗ {p['tag']} {p['algorithm']} [{p['status']}] manque : {', '.join(p['manque'])}"
                     + (f" ({p['raison']})" if p["raison"] and p["status"] != "modele" else ""))
    lines.append(f"DETECTEES compatibles GPU NVIDIA ({len(view['detected'])} sur {view['detected_total']} cryptos de la source) :")
    for d in view["detected"][:limit]:
        extra = "profil " + d["profile"] if d["profile"] else "aucun profil"
        if d["indicative_usd_day"]:
            extra += f", INDICATIF {d['indicative_usd_day']:.3f} $/j (benchmark {d['same_algo_benchmark']}, non verifie)"
        lines.append(f"  · {d['tag']} {d['algorithm']} -> {', '.join(d['miners'])} ({extra})")
    if len(view["detected"]) > limit:
        lines.append(f"  … {len(view['detected']) - limit} autres (python -m smartmining catalog)")
    return "\n".join(lines)
