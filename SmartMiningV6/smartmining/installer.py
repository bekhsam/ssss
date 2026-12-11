"""Installation des mineurs depuis leurs depots GitHub officiels, avec verification d'integrite.

 * Source unique : API GitHub `repos/<depot>/releases/latest` des depots listes dans CATALOG.
 * Integrite : SHA-256 calcule localement et compare au condensat publie par GitHub pour l'asset
   (champ `digest`) et/ou a un SHA-256 cite dans les notes de version. Sans correspondance, le
   telechargement est REFUSE (option explicite --accept-unverified pour forcer, deconseillee).
 * Extraction protegee contre les chemins malveillants (zip-slip).
 * Aucune exclusion antivirus n'est creee : si Windows Defender met un mineur en quarantaine,
   c'est a l'utilisateur de decider (voir docs/DIAGNOSTIC.md).
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import re
import shutil
import urllib.request
import zipfile

from . import util
from .miners import CATALOG

UA = "SmartMiningV6-installer"


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def latest_release(repo: str, opener=urllib.request.urlopen) -> dict:
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/latest",
                                 headers={"User-Agent": UA, "Accept": "application/vnd.github+json"})
    with opener(req, timeout=30) as r:
        return json.loads(r.read())


def pick_asset(release: dict, pattern: str) -> dict:
    rx = re.compile(pattern, re.I)
    for a in release.get("assets", []):
        if rx.search(a["name"]):
            return a
    raise LookupError(f"Aucun fichier Windows correspondant a {pattern} dans {release.get('tag_name')}")


def expected_hashes(release: dict, asset: dict) -> set[str]:
    out = set()
    d = asset.get("digest") or ""
    if d.startswith("sha256:"):
        out.add(d.split(":", 1)[1].lower())
    body = release.get("body") or ""
    for line in body.splitlines():
        if asset["name"] in line or "sha256" in line.lower():
            out |= {h.lower() for h in re.findall(r"\b[0-9a-fA-F]{64}\b", line)}
    return out


def safe_extract(zpath: pathlib.Path, dest: pathlib.Path) -> None:
    dest = dest.resolve()
    with zipfile.ZipFile(zpath) as z:
        for m in z.infolist():
            target = (dest / m.filename).resolve()
            if dest not in target.parents and target != dest:
                raise ValueError(f"Chemin dangereux dans l'archive : {m.filename}")
        z.extractall(dest)


def registry_path() -> pathlib.Path:
    return util.data_dir() / "miners.json"


def install(name: str, *, accept_unverified=False, opener=urllib.request.urlopen, log=print) -> dict:
    if name not in CATALOG:
        raise KeyError(f"Mineur inconnu : {name} (disponibles : {', '.join(CATALOG)})")
    meta = CATALOG[name]
    rel = latest_release(meta["repo"], opener)
    asset = pick_asset(rel, meta["asset"])
    expected = expected_hashes(rel, asset)
    dl = util.data_dir() / "downloads"
    dl.mkdir(exist_ok=True)
    zpath = dl / asset["name"]
    log(f"Telechargement {asset['name']} ({rel['tag_name']}) depuis github.com/{meta['repo']} …")
    req = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": UA})
    with opener(req, timeout=300) as r, open(zpath, "wb") as f:
        shutil.copyfileobj(r, f)
    got = sha256_file(zpath)
    verified = got in expected
    log(f"SHA-256 : {got} -> {'VERIFIE' if verified else 'NON VERIFIABLE'}")
    if not verified:
        if not expected:
            msg = "aucun condensat publie pour cet asset"
        else:
            msg = "condensat DIFFERENT du condensat publie : fichier potentiellement altere"
        if expected or not accept_unverified:
            zpath.unlink(missing_ok=True)
            raise RuntimeError(f"Installation refusee : {msg}")
        log("ATTENTION : installation sans verification (option --accept-unverified).")
    dest = util.ROOT / "miners" / name / rel["tag_name"]
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    safe_extract(zpath, dest)
    exe = next((p for p in dest.rglob(meta["exe"])), None)
    if not exe:
        raise RuntimeError(f"{meta['exe']} introuvable apres extraction (antivirus ?)")
    reg = util.read_json(registry_path(), default={}) or {}
    reg[name] = {"version": rel["tag_name"], "exe": str(exe), "zip_sha256": got, "exe_sha256": sha256_file(exe),
                 "verified": verified, "repo": meta["repo"], "license": meta["license"]}
    util.atomic_write_json(registry_path(), reg)
    log(f"Installe : {exe}")
    return reg[name]


def check_exe(path: str) -> bool | None:
    """True = empreinte conforme a l'installation, False = MODIFIE, None = mineur installe manuellement."""
    reg = util.read_json(registry_path(), default={}) or {}
    for rec in reg.values():
        if pathlib.Path(rec["exe"]).resolve() == pathlib.Path(path).resolve():
            return sha256_file(pathlib.Path(path)) == rec["exe_sha256"]
    return None
