"""Check the deployment without starting the bot or submitting transactions."""

import argparse
import asyncio
import os
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
import grpc
from dotenv import dotenv_values
from solders.keypair import Keypair
from solders.pubkey import Pubkey

import execution
from deployment import reporter_settings, state_paths
from laserstream import normalize_target, stream_transactions
from sender import SenderConfig

SOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str = ""
    required: bool = True


def number_is_valid(value, minimum, maximum, integer=False):
    try:
        number = Decimal(value)
        return (
            number.is_finite()
            and minimum <= number <= maximum
            and (not integer or number == number.to_integral_value())
        )
    except (InvalidOperation, TypeError, ValueError):
        return False


def wallet_address(value, parser):
    try:
        return parser(value)
    except (TypeError, ValueError):
        return None


def configuration_checks(settings, telegram):
    mode = settings.get("MODE", "observe")
    checks = [
        Check("MODE", mode in {"observe", "paper", "live"}, "observe, paper ou live"),
        Check("HELIUS_API_KEY", bool(settings.get("HELIUS_API_KEY", "").strip())),
        Check("JUP_API_KEY", bool(settings.get("JUP_API_KEY", "").strip()), required=mode != "observe"),
    ]
    wallets = [value.strip() for value in settings.get("WALLETS_TO_COPY", "").split(",")]
    parsed = [wallet_address(value, Pubkey.from_string) for value in wallets]
    checks.append(Check("WALLETS_TO_COPY", all(parsed) and len(set(wallets)) == len(wallets),
                        "adresses Solana uniques"))

    if mode == "live":
        checks.append(Check("Autorisation live de la distribution", getattr(execution, "LIVE_BUILD_ENABLED", False),
                            "cette distribution reste verrouillée sans validation de bout en bout"))
        keypair = wallet_address(settings.get("WALLET_PRIVATE_KEY"), Keypair.from_base58_string)
        checks.extend((
            Check("LIVE_VALIDATION_ACK", settings.get("LIVE_VALIDATION_ACK") == "YES",
                  "le moteur live reste verrouillé avant validation explicite"),
            Check("WALLET_PRIVATE_KEY", keypair is not None, "paire de clés base58"),
            Check("Portefeuille distinct des cibles", keypair is not None and keypair.pubkey() not in parsed),
        ))

    if settings.get("SENDER_URL"):
        try:
            SenderConfig.from_url(settings["SENDER_URL"], int(settings.get("SENDER_TIP_LAMPORTS", "5000")))
            sender_ok = int(settings.get("PRIORITY_LAMPORTS", "100000")) > 0
        except (ValueError, TypeError):
            sender_ok = False
        checks.append(Check("SENDER_URL", sender_ok, "URL officielle Helius Sender, tip du palier et frais de priorité non nuls"))

    if settings.get("LASERSTREAM_ENDPOINT"):
        try:
            normalize_target(settings["LASERSTREAM_ENDPOINT"])
            laser_token = settings.get("LASERSTREAM_API_KEY") or settings.get("HELIUS_API_KEY") or ""
            laser_ok = bool(laser_token and all(33 <= ord(char) <= 126 for char in laser_token))
        except (ValueError, TypeError):
            laser_ok = False
        checks.append(Check("LASERSTREAM_ENDPOINT", laser_ok, "adresse TLS Helius et clé valides"))

    if "SETTLEMENT_COMMITMENT" in settings:
        checks.append(Check("SETTLEMENT_COMMITMENT", settings["SETTLEMENT_COMMITMENT"] in {"confirmed", "finalized"},
                            "confirmed ou finalized"))
    if "SIGNAL_FEED" in settings:
        checks.append(Check("SIGNAL_FEED", settings["SIGNAL_FEED"] in {"auto", "enhanced", "standard"},
                            "auto, enhanced ou standard"))
    for name in ("NATIVE_PAPER_QUOTES", "NATIVE_LIVE", "PREBUY_RESALE_CHECK", "PAPER_NETWORK_COSTS"):
        if name in settings:
            checks.append(Check(name, settings[name] in {"YES", "NO"}, "YES ou NO"))

    for key, default, minimum, maximum, integer in (
        ("COPY_SOL", "0.05", Decimal("0.000000001"), Decimal("18446744073.709551615"), False),
        ("RESERVE_SOL", "0.03", 0, Decimal("18446744073.709551615"), False),
        ("SLIPPAGE_BPS", "300", 1, 2000, True),
        ("PRIORITY_LAMPORTS", "100000", 0, 1000000, True),
        ("SENDER_TIP_LAMPORTS", "5000", 0, 10000000, True),
        ("MAX_RESALE_IMPACT_BPS", "1500", 0, 10000, True),
        ("MIN_RESALE_VALUE_BPS", "5000", 0, 10000, True),
        ("MAX_SWAP_OVERHEAD_LAMPORTS", "3000000", 5000, 10000000, True),
        ("MAX_POSITIONS", "2", 1, 2**63 - 1, True),
        ("MAX_HOLD_SECONDS", "600", Decimal("0.000000001"), Decimal("1e308"), False),
    ):
        value = settings.get(key, default)
        valid = number_is_valid(value, minimum, maximum, integer)
        if valid and key.endswith("_SOL"):
            lamports = Decimal(value) * 10**9
            valid = lamports == lamports.to_integral_value()
        if valid and integer:
            try:
                int(value)
            except ValueError:
                valid = False
        checks.append(Check(key, valid, "valeur hors limites" if not valid else ""))

    token = telegram.get("TG_BOT_TOKEN")
    chat = telegram.get("TG_CHAT_ID")
    if token or chat:
        checks.append(Check("Configuration Telegram", bool(token and chat), "token et chat requis ensemble"))
    user = telegram.get("TG_USER_ID")
    if user:
        checks.append(Check("Commandes privées Telegram", bool(token and chat and chat.isascii() and chat.isdigit()
                                                                and user.isascii() and user.isdigit()),
                            "TG_CHAT_ID et TG_USER_ID numériques pour les commandes privées"))
    return checks, wallets


def database_check(path):
    if not path.exists():
        return Check("Intégrité SQLite", False, "base absente, créée au premier démarrage", required=False)
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as database:
            result = database.execute("PRAGMA quick_check").fetchall()
        return Check("Intégrité SQLite", result == [("ok",)], "lecture seule")
    except sqlite3.Error:
        return Check("Intégrité SQLite", False, "lecture impossible")


def dependency_check():
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "pip", "check"], capture_output=True, timeout=10, check=False,
        )
        return Check("Dépendances Python", completed.returncode == 0, "pip check")
    except (OSError, subprocess.TimeoutExpired):
        return Check("Dépendances Python", False, "pip check indisponible")


def clock_check(required):
    try:
        completed = subprocess.run(
            ["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
            capture_output=True, text=True, timeout=3, check=False,
        )
        synced = completed.returncode == 0 and completed.stdout.strip() == "yes"
    except (OSError, subprocess.TimeoutExpired):
        synced = False
    return Check("Horloge synchronisée", synced, "timedatectl NTPSynchronized", required)


async def json_request(session, method, url, **kwargs):
    async with session.request(method, url, allow_redirects=False, **kwargs) as result:
        if result.status != 200:
            raise RuntimeError(f"HTTP {result.status}")
        return await result.json()


async def probe_network(settings, telegram, wallets):
    helius = {"api-key": settings["HELIUS_API_KEY"]}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
        async def rpc():
            payload = await json_request(
                session, "POST", "https://mainnet.helius-rpc.com/", params=helius,
                json={"jsonrpc": "2.0", "id": 1, "method": "getVersion"},
            )
            return bool(payload.get("result", {}).get("solana-core"))

        async def subscription():
            async with session.ws_connect("wss://mainnet.helius-rpc.com/", params=helius) as websocket:
                await websocket.send_json({"jsonrpc": "2.0", "id": 1, "method": "transactionSubscribe",
                                           "params": [{"accountInclude": wallets, "vote": False, "failed": False},
                                                      {"commitment": "processed", "encoding": "jsonParsed",
                                                       "transactionDetails": "full",
                                                       "maxSupportedTransactionVersion": execution.MAX_TRANSACTION_VERSION}]})
                reply = await websocket.receive_json()
                return reply.get("id") == 1 and type(reply.get("result")) is int

        async def logs_subscription():
            async with session.ws_connect("wss://mainnet.helius-rpc.com/", params=helius) as websocket:
                await websocket.send_json({"jsonrpc": "2.0", "id": 1, "method": "logsSubscribe",
                                           "params": [{"mentions": [wallets[0]]}, {"commitment": "processed"}]})
                reply = await websocket.receive_json()
                return reply.get("id") == 1 and type(reply.get("result")) is int

        async def jupiter():
            payload = await json_request(
                session, "GET", "https://api.jup.ag/swap/v1/quote",
                params={"inputMint": SOL, "outputMint": USDC, "amount": "10000000", "slippageBps": "100"},
                headers={"x-api-key": settings["JUP_API_KEY"]},
            )
            return payload.get("inputMint") == SOL and payload.get("outputMint") == USDC and int(payload["outAmount"]) > 0

        async def telegram_chat():
            token = telegram["TG_BOT_TOKEN"]
            base = f"https://api.telegram.org/bot{token}/"
            if urlsplit(base).hostname != "api.telegram.org" or "/" in token or "?" in token or "#" in token:
                return False
            bot = await json_request(session, "GET", base + "getMe")
            chat = await json_request(session, "GET", base + "getChat", params={"chat_id": telegram["TG_CHAT_ID"]})
            return bot.get("ok") is True and chat.get("ok") is True

        async def laserstream():
            class SubscriptionReady(Exception):
                pass

            async def ready():
                raise SubscriptionReady

            try:
                async for _ in stream_transactions(
                    settings["LASERSTREAM_ENDPOINT"], settings.get("LASERSTREAM_API_KEY") or settings["HELIUS_API_KEY"],
                    wallets, on_ready=ready,
                ):
                    pass
            except SubscriptionReady:
                return True
            return False

        async def run(name, check, timeout=10, required=True, detail=""):
            try:
                ok = await asyncio.wait_for(check(), timeout=timeout)
                return Check(name, ok, "" if ok else detail, required)
            except (aiohttp.ClientError, grpc.RpcError, TimeoutError, ValueError, KeyError, TypeError, RuntimeError, ConnectionError) as error:
                # Exception messages from HTTP clients can include API credentials.
                return Check(name, False, f"{type(error).__name__} {detail}".strip(), required)

        feed = settings.get("SIGNAL_FEED", "auto")
        checks = [run("Helius RPC getVersion", rpc)]
        if feed != "standard":
            checks.append(run("Helius transactionSubscribe", subscription, required=feed == "enhanced",
                              detail="forfait Business requis ; le flux standard sera utilisé"))
        if feed != "enhanced":
            checks.append(run("Helius logsSubscribe (flux standard)", logs_subscription))
        if settings.get("LASERSTREAM_ENDPOINT"):
            checks.append(run("Helius LaserStream Subscribe", laserstream, timeout=25))
        if settings.get("JUP_API_KEY"):
            checks.append(run("Jupiter cotation SOL/USDC", jupiter))
        if telegram.get("TG_BOT_TOKEN"):
            checks.append(run("Telegram getMe et getChat", telegram_chat))
        return await asyncio.gather(*checks)


def private_config(path):
    try:
        info = path.lstat()
        return stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o600
    except OSError:
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--network", action="store_true", help="effectuer des sondes externes sans ordre")
    args = parser.parse_args()
    checks = [Check("Fichier .env", private_config(Path(".env")), "fichier privé du compte, mode 0600")]
    settings = {key: value for key, value in dotenv_values(".env").items() if value is not None} | dict(os.environ)
    telegram_path = Path(settings.get("TG_ENV_PATH") or ".env")
    telegram = reporter_settings(settings)
    if telegram_path != Path(".env"):
        checks.append(Check("Configuration Telegram privée", private_config(telegram_path), "mode 0600"))
    mode = settings.get("MODE", "observe")
    config_checks, wallets = configuration_checks(settings, telegram)
    checks.extend(config_checks)
    checks.append(dependency_check())
    if mode in {"observe", "paper", "live"}:
        state = state_paths(settings)
        checks.append(Check("Chemins d’état distincts", len({state.database, state.cursor, state.controls,
                                                              state.backup_dir / f"{mode}.db"}) == 4))
        checks.append(database_check(state.database))
    checks.append(clock_check(required=mode == "live"))
    if args.network and all(check.ok or not check.required for check in checks):
        checks.extend(asyncio.run(probe_network(settings, telegram, wallets)))
    elif args.network:
        checks.append(Check("Sondes réseau", False, "corrigez les prérequis locaux"))
    else:
        checks.append(Check("Sondes réseau", False, "option --network", required=False))
    for check in checks:
        status = "OK" if check.ok else "ÉCHEC" if check.required else "INFO"
        print(f"[{status}] {check.name}" + (f" — {check.detail}" if check.detail else ""))
    return 0 if all(check.ok or not check.required for check in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
