"""Supervision Telegram : commandes restreintes aux chat_id autorises, alertes avec anti-spam.

Le token est lu depuis secrets.dat (chiffre DPAPI sous Windows), enregistre comme secret pour
etre masque dans tous les journaux, et n'apparait jamais dans un message d'erreur."""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.parse
import urllib.request

from . import util

log = logging.getLogger("smartmining.telegram")

COMMANDS = {
    "/status": "etat general", "/profit": "classement et estimations", "/wallet": "adresses, soldes, versements",
    "/gpu": "temperatures, puissance, hashrate", "/network": "latence pools, incidents",
    "/pause": "suspendre le minage", "/resume": "reprendre le minage", "/restart": "redemarrer le mineur",
    "/unblock": "debloquer les profils bloques apres pannes repetees",
    "/report": "statistiques 24 h / 7 j / 30 j", "/help": "aide",
}


class TelegramBot:
    def __init__(self, token: str, allowed_chat_ids: list, handler, *, cooldown_s=900, opener=urllib.request.urlopen, store=None):
        self.token = token
        util.register_secret(token)
        self.allowed = {str(c) for c in allowed_chat_ids}
        self.handler = handler        # callable(commande) -> texte
        self.cooldown_s = cooldown_s
        self._open = opener
        self.store = store
        self._last_alert: dict[str, float] = {}
        self._stop = threading.Event()
        self.offset = (store.get("telegram_offset", 0) if store else 0) or 0
        self.thread = None

    def _api(self, method: str, params: dict, timeout=35):
        url = f"https://api.telegram.org/bot{self.token}/{method}"
        data = urllib.parse.urlencode(params).encode()
        try:
            with self._open(url, data, timeout=timeout) as r:
                out = json.loads(r.read(1_000_000))
        except Exception as e:
            raise RuntimeError(util.redact(f"Telegram {method}: {e}")) from None
        if not out.get("ok"):
            raise RuntimeError(util.redact(f"Telegram {method}: {out.get('description')}"))
        return out["result"]

    def send(self, text: str, chat_id=None) -> bool:
        ok = True
        for cid in ([chat_id] if chat_id else sorted(self.allowed)):
            try:
                self._api("sendMessage", {"chat_id": cid, "text": util.redact(text)[:4000]}, timeout=10)
            except RuntimeError as e:
                log.warning("%s", e)
                ok = False
        return ok

    def alert(self, key: str, text: str) -> bool:
        now = time.time()
        if now - self._last_alert.get(key, 0) < self.cooldown_s:
            return False
        self._last_alert[key] = now
        return self.send("⚠️ " + text)

    def handle_update(self, upd: dict) -> str | None:
        msg = upd.get("message") or upd.get("edited_message") or {}
        chat = str((msg.get("chat") or {}).get("id", ""))
        text = (msg.get("text") or "").strip()
        if not text.startswith("/"):
            return None
        if chat not in self.allowed:
            log.warning("Commande Telegram refusee depuis un chat non autorise")
            return None
        cmd = text.split()[0].split("@")[0].lower()
        if cmd not in COMMANDS:
            return "Commande inconnue. /help"
        if cmd == "/help":
            return "\n".join(f"{c} - {d}" for c, d in COMMANDS.items())
        try:
            return self.handler(cmd)
        except Exception as e:
            log.exception("commande %s", cmd)
            return f"Erreur : {util.redact(str(e))[:200]}"

    def poll_once(self, timeout=25) -> int:
        updates = self._api("getUpdates", {"offset": self.offset, "timeout": timeout, "allowed_updates": '["message"]'},
                            timeout=timeout + 10)
        for upd in updates:
            self.offset = max(self.offset, int(upd["update_id"]) + 1)
            reply = self.handle_update(upd)
            if reply:
                chat = upd["message"]["chat"]["id"]
                self.send(reply, chat_id=chat)
        if updates and self.store:
            self.store.set("telegram_offset", self.offset)
        return len(updates)

    def _loop(self):
        backoff = 5
        while not self._stop.is_set():
            try:
                self.poll_once()
                backoff = 5
            except Exception as e:
                log.warning("%s", util.redact(str(e)))
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 300)

    def start(self):
        self.thread = threading.Thread(target=self._loop, daemon=True, name="telegram")
        self.thread.start()

    def stop(self):
        self._stop.set()
