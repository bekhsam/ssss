"""Assistant de configuration en francais (console). Peut etre relance a tout moment.

Etapes : materiel -> adresses publiques -> profils de minage -> Telegram -> diagnostic capteurs
-> autorisation locale du minage reel. Aucune cle privee ni phrase de recuperation n'est demandee."""
from __future__ import annotations

import copy
import getpass
import json
import pathlib
import time
import urllib.request

from . import config as cfgmod, util, wallets
from .diagnose import hardware
from .installer import registry_path
from .telemetry import Sensors

TEMPLATES = pathlib.Path(__file__).with_name("templates.json")


def ask(prompt, default="", inp=input):
    v = inp(f"{prompt}{f' [{default}]' if default else ''} : ").strip()
    return v or default


def yes(prompt, inp=input):
    return ask(prompt + " (o/N)", inp=inp).lower() in ("o", "oui", "y")


def step_wallets(cfg, inp=input, out=print):
    out("\n== Adresses publiques de reception ==")
    out("Uniquement l'ADRESSE PUBLIQUE. Ne saisissez JAMAIS une cle privee ni une phrase de recuperation.")
    tags = sorted({t["tag"] for t in json.loads(TEMPLATES.read_text(encoding="utf-8"))["templates"]} | set(cfg["wallets"]))
    for tag in tags:
        cur = cfg["wallets"].get(tag, {}).get("address", "")
        a = ask(f"Adresse {tag} (vide = ignorer)", cur, inp)
        if not a:
            cfg["wallets"].pop(tag, None)
            continue
        custom = cfg["wallets"].get(tag, {}).get("format")
        r = wallets.validate(tag, a, custom)
        out(f"  -> {r.message} ; reseau : {r.network}")
        if not r.ok:
            out("  Adresse rejetee : la crypto sera exclue du minage.")
            continue
        entry = {"address": a, "network": r.network, "label": ask("  Wallet (Ledger, Trust Wallet, natif, Binance...)", "", inp)}
        if custom:
            entry["format"] = custom
        lab = entry["label"].lower().replace(" ", "")
        for k, note in wallets.EXCHANGE_NOTES.items():
            if k in lab:
                out("  NOTE : " + note)
        if not r.checksum_verified:
            entry["confirmed"] = yes("  Checksum non verifiable : avez-vous verifie l'adresse caractere par caractere ?", inp)
        cfg["wallets"][tag] = entry


def step_profiles(cfg, inp=input, out=print):
    out("\n== Profils de minage ==")
    tpl = json.loads(TEMPLATES.read_text(encoding="utf-8"))["templates"]
    reg = util.read_json(registry_path(), default={}) or {}
    existing = {p["id"]: p for p in cfg["profiles"]}
    for t in tpl:
        if t["tag"] not in cfg["wallets"]:
            continue
        p = existing.get(t["id"]) or {k: copy.deepcopy(v) for k, v in t.items() if not k.startswith("_")}
        if t.get("_note"):
            out(f"  {t['id']} : {t['_note']}")
        if not yes(f"Configurer {t['id']} ({t['coin']} / {t['algorithm']} / {t['miner']}) ?", inp):
            continue
        exe_default = reg.get(t["miner"], {}).get("exe", p.get("exe", ""))
        p["exe"] = ask("  Chemin du mineur (python -m smartmining install-miner " + t["miner"] + ")", exe_default, inp)
        if not p.get("pools"):
            url = ask("  URL du pool (stratum+tcp://hote:port, voir le site du pool)", "", inp)
            p["pools"] = [{"url": url, "name": "principal"}] if url else []
        extra = ask("  Pool de secours (vide = aucun)", "", inp)
        if extra:
            p["pools"].append({"url": extra, "name": "secours"})
        p["worker"] = ask("  Nom du worker", p.get("worker", "rig1"), inp)
        p["enabled"] = float(p.get("hashrate") or 0) > 0
        if not p["enabled"]:
            out(f"  Profil cree DESACTIVE : lancer `python -m smartmining benchmark --profile {p['id']}` puis l'activer.")
        try:
            cfgmod.validate_profile(cfgmod._merge(cfgmod.PROFILE_DEFAULTS, p))
        except cfgmod.ConfigError as e:
            out(f"  Profil invalide : {e}")
            continue
        existing[p["id"]] = cfgmod._merge(cfgmod.PROFILE_DEFAULTS, p)
    cfg["profiles"] = list(existing.values())


def telegram_api(token, method, params=None, opener=urllib.request.urlopen):
    import urllib.parse
    data = urllib.parse.urlencode(params or {}).encode()
    with opener(f"https://api.telegram.org/bot{token}/{method}", data, timeout=20) as r:
        return json.loads(r.read())


def step_telegram(cfg, secrets, inp=input, out=print, getpw=getpass.getpass):
    out("\n== Telegram ==")
    if not yes("Configurer la supervision Telegram ?", inp):
        return
    out("1) Dans Telegram, ouvrez @BotFather, /newbot, copiez le token.")
    token = getpw("Token (saisie masquee) : ").strip()
    util.register_secret(token)
    try:
        me = telegram_api(token, "getMe")
        out(f"  Bot : @{me['result']['username']}")
    except Exception as e:
        out("  Token refuse : " + util.redact(str(e)))
        return
    out("2) Envoyez maintenant /start a votre bot depuis VOTRE compte, puis appuyez sur Entree.")
    inp("")
    try:
        ups = telegram_api(token, "getUpdates")["result"]
        chats = {str(u["message"]["chat"]["id"]): u["message"]["chat"].get("first_name", "") for u in ups if "message" in u}
    except Exception as e:
        out("  Lecture impossible : " + util.redact(str(e)))
        chats = {}
    if not chats:
        cid = ask("  Aucun message recu. Chat ID manuel", "", inp)
        chats = {cid: ""} if cid else {}
    for cid, name in chats.items():
        if yes(f"  Autoriser le chat {cid} ({name}) ?", inp):
            cfg["telegram"]["allowed_chat_ids"] = sorted(set(map(str, cfg["telegram"]["allowed_chat_ids"])) | {cid})
    secrets["telegram_token"] = token
    cfg["telegram"]["enabled"] = bool(cfg["telegram"]["allowed_chat_ids"])
    out("  Token stocke chiffre (DPAPI Windows) dans data/secrets.dat.")


def step_whattomine(cfg, secrets, inp=input, out=print, getpw=getpass.getpass, opener=None):
    """Jeton optionnel de l'API WhatToMine v1 (offre payante probable ; sans jeton : coins.json public)."""
    out("\n== Cotations WhatToMine ==")
    out("Sans jeton : interface publique historique coins.json. Avec jeton : API v1 documentee "
        "(https://whattomine.com/api-docs), soumise a quotas.")
    if not yes("Configurer un jeton de l'API WhatToMine v1 ?", inp):
        return
    token = getpw("Jeton API WhatToMine (saisie masquee) : ").strip()
    if not token:
        return
    util.register_secret(token)
    from .quotes import AuthError, QuotaError, V1Client
    try:
        kw = {"opener": opener} if opener else {}
        coins = V1Client(token, cfg["quotes"]["user_agent"], **kw).request("coins")
        out(f"  Jeton accepte : {len(coins)} cryptos via l'API v1.")
    except (AuthError, QuotaError) as e:
        out("  Jeton refuse : " + util.redact(str(e)))
        return
    except Exception as e:
        out("  Verification impossible (" + util.redact(str(e))[:120] + ") : jeton enregistre quand meme.")
    secrets["whattomine_token"] = token
    cfg["quotes"]["source"] = "auto"
    out("  Jeton stocke chiffre (DPAPI Windows) dans data/secrets.dat. Source : auto (v1, repli coins.json).")


def authorization_checks(cfg) -> list[tuple[bool, str]]:
    checks = []
    enabled = [p for p in cfg["profiles"] if p.get("enabled")]
    checks.append((bool(enabled), f"{len(enabled)} profil(s) active(s) avec hashrate mesure"))
    for p in enabled:
        checks.append((wallets.usable_wallet(cfg, p["tag"]) is not None, f"{p['id']} : adresse {p['tag']} valide"))
        checks.append((pathlib.Path(p["exe"]).is_file(), f"{p['id']} : mineur present"))
    s, info = Sensors(cfg["thermal"], cfg.get("gpu_index", 0)).read()
    checks.append((s is not None and s.core is not None, "temperature GPU lisible (nvidia-smi)"))
    mem_ok = s is not None and s.mem is not None
    via_miner = "miner" in cfg["thermal"]["vram_sources"]
    checks.append((mem_ok or via_miner, "temperature VRAM lisible" + ("" if mem_ok else " - uniquement via le mineur (probation 45 s)")))
    return checks


def step_authorize(cfg, inp=input, out=print):
    out("\n== Autorisation du minage reel ==")
    checks = authorization_checks(cfg)
    for ok, msg in checks:
        out(f"  [{'OK' if ok else 'ECHEC'}] {msg}")
    if not all(ok for ok, _ in checks):
        cfg["mining_authorized"] = False
        out("  Conditions non remplies : le moteur restera en MODE OBSERVATION.")
        return
    out("  Le minage consomme de l'electricite et sollicite le GPU 24 h/24. Verifiez la legalite et le contrat d'energie.")
    if ask("  Pour autoriser le minage reel sur ce PC, tapez J'AUTORISE", "", inp) == "J'AUTORISE":
        cfg["mining_authorized"] = True
        cfg["authorization"] = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "checks": [m for _, m in checks]}
        out("  Minage reel AUTORISE.")
    else:
        cfg["mining_authorized"] = False


def wizard(inp=input, out=print, getpw=getpass.getpass) -> int:
    out("=== Smart Mining V6 - assistant ===")
    for k, v in hardware().items():
        out(f"  {k} : {v}")
    path = cfgmod.config_path()
    try:
        cfg = cfgmod.load()
    except cfgmod.ConfigError as e:
        out(f"config.json invalide ({e}) : repartir des valeurs par defaut ? ")
        if not yes("Confirmer", inp):
            return 1
        cfg = cfgmod._merge(cfgmod.DEFAULTS, {})
    secrets = cfgmod.load_secrets()
    step_wallets(cfg, inp, out)
    step_profiles(cfg, inp, out)
    step_whattomine(cfg, secrets, inp, out, getpw)
    step_telegram(cfg, secrets, inp, out, getpw)
    step_authorize(cfg, inp, out)
    cfgmod.save(cfg, path)
    if secrets:
        cfgmod.save_secrets(secrets)
    out(f"\nConfiguration enregistree : {path}")
    return 0
