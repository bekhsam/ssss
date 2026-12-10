"""Authenticated Telegram commands and a durable mailbox for the trading engine."""

import asyncio
from contextlib import closing
import logging
from pathlib import Path
import secrets
import sqlite3
import time

import aiohttp

from telegram_reporter import DeliveryError, decode, fresh_valuation, journal, sol, speed_lines, summary, wallet_lines

log = logging.getLogger("sniper.reporter.commands")
PERIODS = {
    "/daily": (86_400, "24 h"),
    "/weekly": (604_800, "7 jours"),
    "/monthly": (2_592_000, "30 jours"),
}
CONTROLS_SCHEMA = """
CREATE TABLE IF NOT EXISTS commands (
    id INTEGER PRIMARY KEY,
    update_id INTEGER NOT NULL UNIQUE,
    command TEXT NOT NULL CHECK(command IN ('pause', 'resume', 'sellall')),
    requested_at REAL NOT NULL,
    handled_at REAL,
    result TEXT
);
CREATE TABLE IF NOT EXISTS telegram_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS telegram_replies (
    update_id INTEGER PRIMARY KEY,
    text TEXT NOT NULL
);
"""


class Mailbox:
    def __init__(self, path):
        self.path = Path(path)
        # A first launch creates the mailbox private even outside systemd.
        self.path.touch(mode=0o600, exist_ok=True)
        with self.open() as db:
            db.executescript(CONTROLS_SCHEMA)

    def open(self):
        return closing(sqlite3.connect(self.path, timeout=1))

    @staticmethod
    def state(db, key):
        row = db.execute("SELECT value FROM telegram_state WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    @staticmethod
    def set_state(db, key, value):
        db.execute(
            "INSERT INTO telegram_state VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    def offset(self):
        with self.open() as db:
            return int(self.state(db, "offset") or 0)

    def persist(self, update_id, args, read_command, now):
        """Persist the mailbox command, any reply and the polling offset together."""
        with self.open() as db, db:
            db.execute("BEGIN IMMEDIATE")
            if update_id < int(self.state(db, "offset") or 0):
                return
            if args:
                command, *params = args
                if command in {"/pause", "/resume", "/sellall"}:
                    text = self.mutate(db, update_id, command, params, now)
                else:
                    text = read_command(command)
                db.execute("INSERT INTO telegram_replies VALUES (?, ?)", (update_id, text[:2000]))
            self.set_state(db, "offset", str(update_id + 1))

    def mutate(self, db, update_id, command, params, now):
        if command == "/sellall":
            if not params:
                code = secrets.token_hex(4)
                self.set_state(db, "sellall_code", code)
                self.set_state(db, "sellall_expires", str(now + 90))
                return (
                    "Cette commande demande la vente de toutes les positions suivies dans ce mode. "
                    "Les achats restent en pause jusqu’à /resume. "
                    "Confirmez sous 90 secondes avec /sellall " + code
                )
            code = self.state(db, "sellall_code") or ""
            expires = float(self.state(db, "sellall_expires") or 0)
            if (len(params) != 1 or len(params[0]) != 8 or not params[0].isascii()
                    or not code or now >= expires or not secrets.compare_digest(params[0], code)):
                return "Confirmation invalide. Demandez un nouveau code avec /sellall."
            db.execute("DELETE FROM telegram_state WHERE key IN ('sellall_code', 'sellall_expires')")
        elif params:
            return f"Usage : {command}"
        db.execute(
            "INSERT INTO commands(update_id, command, requested_at) VALUES (?, ?, ?)",
            (update_id, command[1:], now),
        )
        return f"Demande {command} enregistrée (#{update_id}). Attendez le résultat du moteur."

    def reply(self):
        with self.open() as db:
            return db.execute(
                "SELECT update_id, text FROM telegram_replies ORDER BY update_id LIMIT 1"
            ).fetchone()

    def delivered(self, update_id):
        with self.open() as db, db:
            db.execute("DELETE FROM telegram_replies WHERE update_id=?", (update_id,))


def authenticated_args(update, chat_id, user_id, now):
    message = update.get("message", {})
    sender = message.get("from", {})
    chat = message.get("chat", {})
    date = message.get("date")
    body = message.get("text")
    if (chat.get("type") != "private" or str(chat.get("id")) != chat_id
            or str(sender.get("id")) != user_id or sender.get("is_bot")
            or type(date) is not int or not now - 120 <= date <= now + 15
            or not isinstance(body, str) or not body.startswith("/")):
        return None
    command, *params = body.split()
    if "@" in command:
        return None
    return [command.lower(), *params]


def read_command(database, mode, wallets, command):
    try:
        if command in PERIODS:
            period, label = PERIODS[command]
            return summary(database, mode, time.time(), period, label)
        if command == "/profit":
            return summary(database, mode, time.time())
        if command == "/wallets":
            with journal(database) as db:
                for (body,) in db.execute("SELECT body FROM events ORDER BY id DESC"):
                    event = decode(body) or {}
                    if event.get("kind") == "status" and isinstance(event.get("wallets"), list):
                        wallets = [str(wallet) for wallet in event["wallets"]]
                        break
                now = time.time()
                events = [
                    event for (body,) in db.execute("SELECT body FROM events WHERE ts >= ? ORDER BY id", (now - 2_592_000,))
                    if (event := decode(body)) is not None
                ]
                positions = [
                    dict(position, unrealized_pnl_lamports=fresh_valuation(position, now))
                    for (body,) in db.execute("SELECT body FROM positions")
                    if (position := decode(body)) is not None
                ]
            tracked = ", ".join(wallets) or "Liste non configurée pour le reporter."
            details = wallet_lines(events, positions)
            return "\n".join([f"Wallets suivis\n{tracked}", "Résultats copiés sur 30 jours", *details])
        if command == "/speed":
            with journal(database) as db:
                rows = db.execute("SELECT body FROM events WHERE ts > ?", (time.time() - 86_400,))
                events = [event for (body,) in rows if (event := decode(body)) is not None]
            return "\n".join(speed_lines(events, "24 h")) or "Aucune mesure de latence sur 24 h."
        if command == "/balance":
            with journal(database) as db:
                for timestamp, body in db.execute("SELECT ts, body FROM events ORDER BY id DESC"):
                    event = decode(body)
                    if event and event.get("kind") == "balance" and type(event.get("balance_lamports")) is int:
                        stamp = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(timestamp))
                        return f"Solde publié : {sol(event['balance_lamports'])}\n{event.get('wallet', '')}\n{stamp}"
            return "Aucun solde publié dans le journal."
        if command in {"/status", "/positions"}:
            with journal(database) as db:
                rows = db.execute("SELECT mint, body FROM positions ORDER BY mint")
                positions = [(mint, position) for mint, body in rows
                             if (position := decode(body)) is not None and position.get("remaining", 0) > 0]
                if command == "/status":
                    pending = db.execute("SELECT count(*) FROM pending").fetchone()[0]
                    supports_pause = db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='runtime_settings'"
                    ).fetchone()
                    state = "inconnu"
                    if supports_pause:
                        pause = db.execute(
                            "SELECT value FROM runtime_settings WHERE key='paused'"
                        ).fetchone()
                        state = "en pause" if pause == ("1",) else "actifs"
                    return (
                        f"Mode {mode} · positions ouvertes : {len(positions)} · opérations en attente : {pending}\n"
                        f"Achats : {state}"
                    )
            lines = [f"Positions ouvertes : {len(positions)}"]
            now = time.time()
            for mint, position in positions[:10]:
                pnl = position.get("realized_pnl_lamports")
                pnl_text = sol(pnl) if type(pnl) is int else "indisponible"
                latent = fresh_valuation(position, now)
                latent_text = f"{sol(latent)} (estimé)" if latent is not None else "indisponible"
                lines.append(
                    f"{mint}\nQuantité brute {position['remaining']} · palier {position.get('stage', '—')}\n"
                    f"Source {position.get('source', '—')} · PnL réalisé {pnl_text} · PnL latent {latent_text}"
                )
            return "\n".join(lines)
        if command == "/history":
            with journal(database) as db:
                rows = db.execute("SELECT id, body FROM events ORDER BY id DESC LIMIT 100").fetchall()
            lines = ["Derniers événements"]
            for event_id, body in rows:
                event = decode(body) or {}
                if event.get("kind") not in {"position", "receipt", "control", "alert", "ack"}:
                    continue
                lines.append(f"#{event_id} {event.get('kind', '—')} {event.get('side', '')} {event.get('mint', '')}")
                if event.get("signature") and mode == "live":
                    lines.append(f"https://solscan.io/tx/{event['signature']}")
                if len(lines) >= 10:
                    break
            return "\n".join(lines)
    except sqlite3.Error:
        return "Journal du moteur indisponible."
    return (
        "/status /balance /positions /profit /wallets /speed /history "
        "/daily /weekly /monthly /pause /resume /sellall"
    )


async def poll_commands(http, token, chat_id, user_id, mailbox, read, send):
    delay = 1
    while True:
        try:
            while reply := mailbox.reply():
                await send(reply[1])
                mailbox.delivered(reply[0])
            async with http.post(
                f"https://api.telegram.org/bot{token}/getUpdates",
                json={"offset": mailbox.offset(), "timeout": 20, "allowed_updates": ["message"]},
            ) as response:
                payload = await response.json(content_type=None)
                if response.status != 200 or not payload.get("ok"):
                    retry_after = payload.get("parameters", {}).get("retry_after", 0)
                    raise DeliveryError(response.status, retry_after if type(retry_after) is int else 0)
            for update in sorted(payload.get("result", []), key=lambda item: item["update_id"]):
                now = time.time()
                args = authenticated_args(update, chat_id, user_id, now)
                mailbox.persist(update["update_id"], args, read, now)
            delay = 1
        except (aiohttp.ClientError, TimeoutError, sqlite3.Error, OSError, ValueError) as error:
            log.warning("Nouvelle tentative Telegram des commandes (%s)", type(error).__name__)
        except DeliveryError as error:
            log.warning("%s", error)
            delay = max(delay, error.retry_after)
        else:
            continue
        await asyncio.sleep(delay)
        delay = min(delay * 2, 60)
