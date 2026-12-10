"""Read the trading journal and deliver it through a separate Telegram process."""

import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import fcntl
import json
import logging
import math
import os
from pathlib import Path
import sqlite3
import time

import aiohttp
from deployment import config, reporter_settings
from accounting import wallet_metrics

log = logging.getLogger("sniper.reporter")
LAMPORTS_PER_SOL = 1_000_000_000
MARK_MAX_AGE_SECONDS = 120


def sol(value):
    """Format signed lamport values without rounding through floating point."""
    whole, fractional = divmod(abs(value), LAMPORTS_PER_SOL)
    sign = "-" if value < 0 else "+"
    return f"{sign}{whole}.{fractional:09d} SOL"


def journal(database):
    """Use a short-lived read-only connection with no write privileges."""
    return closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=1))


def read_batch(database, cursor):
    with journal(database) as db:
        return db.execute(
            "SELECT id, body FROM events WHERE id > ? ORDER BY id LIMIT 100",
            (cursor,),
        ).fetchall()


def decode(body):
    try:
        value = json.loads(body)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def fee_breakdown_lines(fees):
    if not isinstance(fees, dict):
        return []
    evidence = fees.get("evidence")
    evidence = evidence if isinstance(evidence, dict) else {}
    labels = {
        "network_fee_lamports": "Frais réseau totaux",
        "base_fee_lamports": "Part de base",
        "priority_fee_lamports": "Part de priorité",
        "tip_lamports": "Tip identifié",
        "rent_delta_lamports": "Variation de réserve des comptes token",
        "dex_fees_raw_by_mint": "Frais DEX par mint (unités brutes)",
    }
    lines = []
    for field, label in labels.items():
        value = fees.get(field)
        quality = {"verified": "vérifié", "inferred": "estimé"}.get(evidence.get(field))
        if quality is None or value is None:
            lines.append(f"{label} : indisponible")
        elif type(value) is int:
            lines.append(f"{label} : {sol(value)} ({quality})")
        elif isinstance(value, dict):
            units = ", ".join(f"{mint}={amount}" for mint, amount in list(value.items())[:4])
            if len(value) > 4:
                units += f", +{len(value) - 4} mint(s)"
            lines.append(f"{label} : {units} ({quality})")
    return lines


def fresh_valuation(position, now):
    mark_time = position.get("mark_at")
    value = position.get("unrealized_pnl_lamports")
    return value if type(value) is int and type(mark_time) in (float, int) and 0 <= now - mark_time <= MARK_MAX_AGE_SECONDS else None


def wallet_lines(events, positions=(), limit=5):
    rows = wallet_metrics(events, positions)
    ranked = sorted(rows.items(), key=lambda item: (-item[1]["realized_lamports"], item[0]))
    lines = []
    for source, row in ranked[:limit]:
        pnl = sol(row["realized_lamports"]) if row["realized_samples"] else "indisponible"
        win_rate = f'{100 * row["wins"] / row["known_closed"]:.1f} %' if row["known_closed"] else "indisponible"
        line = (
            f'{source}\nAchats {row["buys"]} · ventes {row["sales"]} · closes {row["closed"]} · '
            f'gagnantes {win_rate} · PnL journalisé {pnl}'
        )
        gross_profit = row["closed_gross_profit_lamports"]
        gross_loss = row["closed_gross_loss_lamports"]
        if gross_loss:
            line += f' · profit factor {Decimal(gross_profit)/Decimal(gross_loss):.2f}'
        elif gross_profit:
            line += ' · profit factor ∞'
        if row["hold_samples"]:
            line += f' · détention moyenne {row["hold_seconds"] / row["hold_samples"]:.0f} s'
        if row["realized_samples"]:
            line += f' · repli maximal réalisé {sol(row["max_realized_drawdown_lamports"])}'
        if row["open"]:
            mark = sol(row["unrealized_lamports"]) if row["marks"] else "indisponible"
            line += f' · PnL latent {mark} ({row["marks"]}/{row["open"]} cotées)'
        lines.append(line)
    if len(ranked) > limit:
        lines.append(f"{len(ranked) - limit} wallet(s) supplémentaire(s).")
    return lines


def fee_period_lines(events):
    rows = [event["fee_breakdown"] for event in events
            if event.get("kind") in {"receipt", "alert"} and isinstance(event.get("fee_breakdown"), dict)]
    if not rows:
        return []
    labels = {
        "base_fee_lamports": "Frais de base estimés",
        "priority_fee_lamports": "Frais de priorité estimés",
        "tip_lamports": "Tips identifiés",
        "rent_delta_lamports": "Variation estimée des réserves token",
    }
    lines = []
    for field, label in labels.items():
        values = [row[field] for row in rows if type(row.get(field)) is int]
        if values:
            lines.append(f"{label} : {sol(sum(values))} ({len(values)}/{len(rows)} reçus ventilés)")
    dex = {}
    dex_count = 0
    for row in rows:
        estimates = row.get("dex_fees_raw_by_mint")
        if not isinstance(estimates, dict):
            continue
        dex_count += 1
        for mint, amount in estimates.items():
            if type(amount) is int:
                dex[mint] = dex.get(mint, 0) + amount
    if dex:
        listed = ", ".join(f"{mint}={value}" for mint, value in list(dex.items())[:3])
        suffix = f", +{len(dex) - 3} mint(s)" if len(dex) > 3 else ""
        lines.append(f"Frais DEX estimés en unités brutes : {listed}{suffix} ({dex_count}/{len(rows)})")
    return lines


def format_event(mode, event_id, body):
    data = decode(body)
    heading = f"SNIPER {mode.upper()} · #{event_id}"
    if data is None:
        return f"{heading}\nÉvénement illisible dans le journal."

    kind = data.get("kind", "événement")
    side = {"buy": "achat", "sell": "vente"}.get(str(data.get("side")), "")
    lines = [f"{heading} · {kind} {side}".rstrip()]
    fields = {
        "mint": "Mint",
        "source": "Wallet source",
        "status": "Statut",
        "command": "Commande",
        "mode": "Mode",
        "platform": "Plateforme",
        "transport": "Transport",
        "reason": "Motif",
        "error": "Incident",
        "blocked": "Trading bloqué",
        "wallet": "Wallet d'exécution",
        "delta": "Variation token brute",
        "initial": "Quantité initiale brute",
        "remaining": "Quantité restante brute",
        "stage": "Palier",
        "tier_target": "Quantité cible du palier",
        "tier_filled": "Quantité vendue du palier",
        "expected": "Quantité attendue",
        "actual": "Quantité observée",
        "exit_requested": "Sortie demandée",
        "signature": "Signature",
    }
    for key, label in fields.items():
        value = data.get(key)
        if value is not None:
            lines.append(f"{label} : {str(value)[:300]}")

    sol_fields = {
        "cash_lamports": "Variation SOL",
        "trade_cash_lamports": "Flux SOL du swap",
        "trade_fee_lamports": "Frais de réseau du swap",
        "cash": "Flux SOL cumulé",
        "fee_lamports": "Frais de réseau cumulés" if kind == "position" else "Frais de réseau",
        "balance_lamports": "Solde SOL",
        "realized_delta_lamports": "Variation du PnL réalisé",
        "realized_pnl_lamports": "PnL réalisé",
        "remaining_cost_lamports": "Coût résiduel",
    }
    for key, label in sol_fields.items():
        value = data.get(key)
        if type(value) is int and not (key == "fee_lamports" and kind == "receipt" and data.get("fee_breakdown")):
            lines.append(f"{label} : {sol(value)}")
    if kind != "position" or not data.get("signature"):
        lines.extend(fee_breakdown_lines(data.get("fee_breakdown")))
    amount = data.get("price_units")
    cash = data.get("price_lamports")
    if type(amount) is int and amount > 0 and type(cash) is int:
        precision = data.get('token_decimals')
        if type(precision) is int and 0 <= precision <= 255:
            unit_price = Decimal(cash).scaleb(precision-9) / Decimal(amount)
            lines.append(f'Prix net du swap : {unit_price:.10g} SOL par token')
        else:
            lines.append(f'Prix net du swap : {sol(cash)} / {amount} unités brutes')
    cost, pnl = data.get('cost_lamports'),data.get('realized_pnl_lamports')
    if type(cost) is int and cost > 0 and type(pnl) is int:
        lines.append(f'Rendement réalisé / capital initial : {Decimal(100*pnl)/Decimal(cost):.2f} %')
    if kind == 'position' and type(data.get('stop')) in (int,float):
        lines.append(f'Stop courant : {(data["stop"]-1)*100:.2f} %')
    signal_time = data.get('signal_received_at')
    if type(signal_time) in (float,int) and math.isfinite(signal_time) and 0 < signal_time < 4_102_444_800:
        lines.append(f"Signal reçu à {datetime.fromtimestamp(signal_time,timezone.utc).isoformat()}")

    if kind == "position" and data.get("remaining") == 0:
        if data.get("realized_pnl_lamports") is None and type(data.get("cash")) is int:
            lines.append(f"PnL clôturé : {sol(data['cash'])}")

    timings = {
        "decode_ms": "Décodage",
        "filter_ms": "Filtrage",
        "to_quote_ms": "Signal → cotation",
        "build_ms": "Construction",
        "sign_ms": "Signature locale",
        "submit_ms": "Soumission RPC",
        "ack_ms": "Acceptation RPC",
        "confirmed_ms": "Confirmation",
    }
    for key, label in timings.items():
        value = latency(data.get(key))
        if value is not None:
            lines.append(f"{label} : {value:.1f} ms")
    hold_seconds = latency(data.get("hold_seconds"))
    if hold_seconds is not None:
        lines.append(f"Durée de détention : {hold_seconds:.1f} s")

    if data.get("signature") and mode == "live":
        lines.append(f"https://solscan.io/tx/{str(data['signature'])[:128]}")
    return "\n".join(lines)[:2000]


def latency(value):
    if type(value) in (float, int) and 0 <= value <= 86_400_000 and math.isfinite(value):
        return value
    return None


def percentile(values, proportion):
    """Nearest-rank percentile. The caller supplies sorted, nonempty data."""
    return values[math.ceil(proportion * len(values)) - 1]


def summary(database, mode, now, period=86400, period_label="24 h"):
    with journal(database) as db:
        db.execute("BEGIN")
        positions = [position for (body,) in db.execute("SELECT body FROM positions")
                     if (position := decode(body)) is not None
                     and type(position.get("remaining")) is int]
        events = [event for (body,) in db.execute(
            "SELECT body FROM events WHERE ts >= ? AND ts < ? ORDER BY id", (now - period, now)
        ) if (event := decode(body)) is not None]

    open_count = sum(position.get("remaining", 0) > 0 for position in positions)
    receipts = [event for event in events if event.get("kind") == "receipt"]
    lines = [
        f"BILAN {mode.upper()} · {period_label}",
        f"Positions ouvertes : {open_count} · clôturées : {len(positions) - open_count}",
    ]
    closed_pnl = 0
    partial_pnl = 0
    unknown_partial = 0
    snapshot_at = time.time()
    marks = [value for position in positions if position["remaining"] > 0
             if (value := fresh_valuation(position, snapshot_at)) is not None]
    for position in positions:
        realized = position.get("realized_pnl_lamports")
        if position.get("remaining", 0) > 0:
            if type(realized) is int:
                partial_pnl += realized
            elif position.get("remaining") != position.get("initial"):
                unknown_partial += 1
        else:
            value = realized if type(realized) is int else position.get("cash", 0)
            if type(value) is int:
                closed_pnl += value
    lines.append(f"PnL des positions clôturées : {sol(closed_pnl)}")
    lines.append(f"PnL réalisé des positions ouvertes : {sol(partial_pnl)}")
    if unknown_partial:
        lines.append(f"PnL partiel indisponible pour {unknown_partial} position(s).")
    if open_count:
        if marks:
            lines.append(f"PnL latent estimé sur {len(marks)}/{open_count} positions : {sol(sum(marks))}")
        else:
            lines.append("PnL latent indisponible. Une cotation récente est nécessaire.")

    deltas = [event["realized_delta_lamports"] for event in events
              if type(event.get("realized_delta_lamports")) is int]
    if deltas:
        lines.append(f"PnL réalisé documenté sur {period_label} : {sol(sum(deltas))}")
    fees = [event["fee_lamports"] for event in events if event.get("kind") in {"receipt", "alert"}
            and type(event.get("fee_lamports")) is int]
    if fees:
        lines.append(f"Frais de réseau enregistrés sur {period_label} : {sol(sum(fees))}")
    lines.extend(fee_period_lines(events))
    lines.extend(speed_lines(events, period_label))
    historical_swaps = sum(event.get("kind") == "position" for event in events)
    lines.append(f"Exécutions journalisées sur {period_label} : {max(len(receipts), historical_swaps)}")
    lines.extend(wallet_lines(events, limit=3))
    return "\n".join(lines)[:2000]


def speed_lines(events, period_label):
    lines = []
    for side, label in (("buy", "Achats"), ("sell", "Ventes")):
        for key, metric in (("ack_ms", "acceptation RPC"), ("confirmed_ms", "confirmation")):
            samples = {}
            for index, event in enumerate(events):
                if event.get("side") != side or event.get("kind") not in {"ack", "receipt"}:
                    continue
                value = latency(event.get(key))
                if value is not None:
                    samples[str(event["signature"]) if event.get("signature") else index] = value
            values = sorted(samples.values())
            if values:
                percentiles = " · ".join(f"P{p} {percentile(values, p / 100):.1f}"
                                        for p in (50, 95, 99))
                lines.append(f"{label}, {metric} {period_label} (n={len(values)}) : {percentiles} ms")
                if key == "ack_ms":
                    lines.append(f"Objectif < 200 ms : {sum(value < 200 for value in values)}/{len(values)}")
    return lines


def save_cursor(path, event_id):
    """Atomically replace a cursor after Telegram has acknowledged the message."""
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="ascii") as output:
        output.write(str(event_id))
        output.flush()
        os.fsync(output.fileno())
    temporary.replace(path)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


class DeliveryError(Exception):
    def __init__(self, status, retry_after=0):
        super().__init__(f"Telegram HTTP {status}")
        self.retry_after = retry_after


async def deliver(http, token, chat, message):
    async with http.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat, "text": message, "link_preview_options": {"is_disabled": True}},
    ) as response:
        payload = await response.json(content_type=None)
        if response.status != 200 or not payload.get("ok"):
            retry_after = payload.get("parameters", {}).get("retry_after", 0)
            raise DeliveryError(response.status, retry_after if type(retry_after) is int else 0)


def reporting_period(frequency, now):
    """Return the bounds of the previous completed UTC calendar period."""
    at = datetime.fromtimestamp(now, timezone.utc)
    if frequency == "monthly":
        end = at.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        start = (end - timedelta(days=1)).replace(day=1)
    else:
        end = at.replace(hour=0, minute=0, second=0, microsecond=0)
        if frequency == "weekly":
            end -= timedelta(days=end.weekday())
        start = end - timedelta(days=7 if frequency == "weekly" else 1)
    return start, end


async def periodic_reports(database, cursor_path, mode, send, interval=60):
    frequencies = {"daily": "Journalier", "weekly": "Hebdomadaire", "monthly": "Mensuel"}
    while True:
        retry = interval
        try:
            now = time.time()
            for frequency, name in frequencies.items():
                start, end = reporting_period(frequency, now)
                marker = cursor_path.with_name(f"{cursor_path.stem}-{frequency}.cursor")
                if marker.exists() and int(marker.read_text(encoding="ascii")) >= end.timestamp():
                    continue
                label = f"{name} UTC, {start.date()} au {end.date()} exclu"
                await send(summary(database, mode, end.timestamp(), (end - start).total_seconds(), label))
                save_cursor(marker, int(end.timestamp()))
        except (aiohttp.ClientError, TimeoutError, sqlite3.Error, OSError, ValueError) as error:
            log.warning("Nouvelle tentative des bilans Telegram (%s)", type(error).__name__)
        except DeliveryError as error:
            log.warning("%s", error)
            retry = max(retry, error.retry_after)
        await asyncio.sleep(retry)


async def report(database, cursor_path, mode, send, interval=5, summary_interval=3600):
    cursor = int(cursor_path.read_text(encoding="ascii")) if cursor_path.exists() else 0
    summary_due = 0
    delay = interval
    while True:
        try:
            rows = read_batch(database, cursor)
            for event_id, body in rows:
                if (decode(body) or {}).get("kind") != "mark":
                    await send(format_event(mode, event_id, body))
                save_cursor(cursor_path, event_id)
                cursor = event_id
            if time.monotonic() >= summary_due:
                await send(summary(database, mode, time.time()))
                summary_due = time.monotonic() + summary_interval
        except (aiohttp.ClientError, TimeoutError, sqlite3.Error, OSError, ValueError) as error:
            log.warning("Nouvelle tentative du reporter (%s)", type(error).__name__)
        except DeliveryError as error:
            log.warning("%s", error)
            delay = max(delay, error.retry_after)
        else:
            delay = interval
            await asyncio.sleep(0 if len(rows) == 100 else interval)
            continue
        await asyncio.sleep(delay)
        delay = min(max(interval, delay * 2), 300)


async def main():
    from telegram_commands import Mailbox, poll_commands, read_command

    settings = reporter_settings(config())
    token = os.environ.get("TG_BOT_TOKEN") or settings.get("TG_BOT_TOKEN")
    chat = os.environ.get("TG_CHAT_ID") or settings.get("TG_CHAT_ID")
    if not token or not chat:
        raise ValueError("TG_BOT_TOKEN et TG_CHAT_ID sont requis")
    mode = os.getenv("MODE") or settings.get("MODE") or "observe"
    if mode not in {"observe", "paper", "live"}:
        raise ValueError("MODE invalide")
    database = Path(os.getenv("SNIPER_DB_PATH") or settings.get("SNIPER_DB_PATH") or f"v7_{mode}.db")
    cursor_path = Path(os.getenv("TG_CURSOR_PATH") or settings.get("TG_CURSOR_PATH") or f"reporter_{mode}.cursor")
    user_id = os.getenv("TG_USER_ID") or settings.get("TG_USER_ID")
    if user_id and (not user_id.isascii() or not user_id.isdigit() or not chat.isascii() or not chat.isdigit()):
        raise ValueError("TG_USER_ID et TG_CHAT_ID doivent identifier un accès privé")
    with cursor_path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as http:
            async def send(message):
                await deliver(http, token, chat, message)

            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(report(database, cursor_path, mode, send))
                tasks.create_task(periodic_reports(database, cursor_path, mode, send))
                if user_id:
                    path = os.getenv("SNIPER_CONTROLS_PATH") or settings.get("SNIPER_CONTROLS_PATH") or f"controls_{mode}.db"
                    wallets = (os.getenv("WALLETS_TO_COPY") or settings.get("WALLETS_TO_COPY") or "").split(",")

                    async def commands():
                        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as poll_http:
                            await poll_commands(
                                poll_http, token, chat, user_id, Mailbox(path),
                                lambda command: read_command(database, mode, [w.strip() for w in wallets if w.strip()], command),
                                send,
                            )

                    tasks.create_task(commands())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    asyncio.run(main())
