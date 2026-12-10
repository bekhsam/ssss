"""Fault scenarios use real SQLite, local child processes and fake chain endpoints."""
import asyncio
import base64
from collections import Counter
from contextlib import ExitStack
import json
import os
from pathlib import Path
import select
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.transaction import VersionedTransaction

from bot import Bot, SOL
from sender import SubmissionAck
from trade_safety import TradeSafetyError
from test_bot_integration import MINT, SOURCE, configure_fake_build, receipt


async def hold_submission_open():
    """Child signals the parent after the production code commits a signed pending row."""
    bot = Bot()

    async def simulated_submit(encoded, signature):
        submitted = VersionedTransaction.from_bytes(base64.b64decode(encoded))
        submitted.verify_and_hash_message()
        if not bot.pending_mint(MINT):
            raise AssertionError("Submission started before pending commit")
        print(json.dumps({"signature": signature, "wallet": bot.me}), flush=True)
        await asyncio.Event().wait()

    bot.submit = simulated_submit
    with ExitStack() as stack:
        configure_fake_build(bot, stack.callback)
        await bot.trade(MINT, "buy", bot.amount, time.perf_counter(), source=SOURCE)


class FaultScenarios(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.database = Path(temporary.name) / "trading.db"
        settings = patch.dict(os.environ, {
            "MODE": "paper",
            "PAPER_NETWORK_COSTS": "NO",
            "HELIUS_API_KEY": "simulated",
            "JUP_API_KEY": "simulated",
            "WALLETS_TO_COPY": SOURCE,
            "SNIPER_DB_PATH": str(self.database),
            "MAX_POSITIONS": "4",
        }, clear=True)
        settings.start()
        self.addCleanup(settings.stop)

    def open_bot(self):
        bot = Bot()
        bot.connected = True
        self.addCleanup(bot.close)
        return bot

    def sqlite_full_on_insert(self, bot, table):
        """Exhaust an actual SQLite page budget without filling the machine's disk."""
        bot.db.execute("CREATE TABLE pressure(payload BLOB)")
        limit = bot.db.execute("PRAGMA page_count").fetchone()[0]
        bot.db.execute(f"PRAGMA max_page_count={limit}")
        bot.db.executescript(f"""
            CREATE TRIGGER simulate_full BEFORE INSERT ON {table}
            BEGIN INSERT INTO pressure VALUES (zeroblob(4 * 1024 * 1024)); END;
        """)
        bot.db.commit()

    def clear_sqlite_full(self, bot):
        bot.db.executescript("DROP TRIGGER simulate_full; DROP TABLE pressure;")
        bot.db.execute("PRAGMA max_page_count=65536")

    @staticmethod
    def close_process(child):
        if child.poll() is None:
            child.kill()
        child.communicate(timeout=5)

    async def test_real_process_kill_while_pending_and_exclusive_lock_across_processes(self):
        child = subprocess.Popen(
            [sys.executable, "-c",
             "import asyncio; from test_fault_stress import hold_submission_open; "
             "asyncio.run(hold_submission_open())"],
            cwd=Path(__file__).resolve().parent,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.close_process, child)
        readable, _, _ = select.select([child.stdout], [], [], 5)
        self.assertTrue(readable, "child did not reach mocked submit within five seconds")
        line = child.stdout.readline()
        if not line:
            _, error = child.communicate(timeout=5)
            self.fail(f"child exited before pending commit: {error}")
        pending = json.loads(line)

        with self.assertRaises(BlockingIOError):
            competitor = self.open_bot()
            competitor.db.close()
            competitor.lockfile.close()
        child.kill()
        self.assertEqual(child.wait(timeout=5), -signal.SIGKILL)

        bot = self.open_bot()
        self.assertTrue(bot.pending_mint(MINT))
        self.assertFalse(bot.positions)
        bot.me = pending["wallet"]
        bot.rpc = AsyncMock(return_value=receipt(
            pending["signature"], before_tokens=0, after_tokens=1000,
            before_cash=100_000_000, after_cash=49_995_000,
            wallet=pending["wallet"],
        ))
        await bot.recover()
        await bot.recover()
        self.assertFalse(bot.pending_mint(MINT))
        self.assertEqual(bot.positions[MINT]["remaining"], 1000)
        self.assertEqual(bot.positions[MINT]["cash"], -50_005_000)
        bot.rpc.assert_awaited_once()
        self.assertEqual(bot.db.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    async def test_sqlite_full_before_persisting_signature_cannot_send(self):
        bot = self.open_bot()
        configure_fake_build(bot, self.addCleanup)
        bot.submit = AsyncMock(side_effect=AssertionError("unexpected submission"))
        self.sqlite_full_on_insert(bot, "pending")

        with self.assertRaises(sqlite3.OperationalError) as raised:
            await bot.trade(MINT, "buy", bot.amount, time.perf_counter(), source=SOURCE)
        self.assertEqual(raised.exception.sqlite_errorcode, sqlite3.SQLITE_FULL)
        bot.submit.assert_not_awaited()
        self.assertFalse(bot.pending_mint(MINT))
        self.assertFalse(bot.positions)
        self.assertEqual(bot.db.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    async def test_sqlite_full_during_settlement_preserves_pending_and_applies_once_on_retry(self):
        bot = self.open_bot()
        configure_fake_build(bot, self.addCleanup)

        async def submit(encoded, signature):
            return SubmissionAck(signature, "rpc")

        bot.submit = submit
        await bot.trade(MINT, "buy", bot.amount, time.perf_counter(), source=SOURCE)
        signature = bot.db.execute("SELECT sig FROM pending").fetchone()[0]
        bot.rpc = AsyncMock(return_value=receipt(
            signature, before_tokens=0, after_tokens=1000,
            before_cash=100_000_000, after_cash=49_995_000, wallet=bot.me,
        ))
        self.sqlite_full_on_insert(bot, "positions")
        await bot.recover()
        self.assertTrue(bot.pending_mint(MINT))
        self.assertFalse(bot.positions)

        self.clear_sqlite_full(bot)
        await bot.recover()
        await bot.recover()
        self.assertFalse(bot.pending_mint(MINT))
        self.assertEqual(bot.positions[MINT]["remaining"], 1000)
        self.assertEqual(bot.positions[MINT]["cash"], -50_005_000)
        self.assertEqual(bot.rpc.await_count, 2)
        self.assertEqual(bot.db.execute("PRAGMA integrity_check").fetchone(), ("ok",))


    async def test_simulation_rejection_never_persists_or_submits_transaction(self):
        bot = self.open_bot()
        configure_fake_build(bot, self.addCleanup)
        bot.submit = AsyncMock(side_effect=AssertionError("unexpected submission"))
        rejected = AsyncMock(side_effect=TradeSafetyError("simulation rejected"))
        with patch("bot.verify_trade_simulation", rejected):
            with self.assertRaises(TradeSafetyError):
                await bot.trade(MINT, "buy", bot.amount, time.perf_counter(), source=SOURCE)
        rejected.assert_awaited_once()
        bot.submit.assert_not_awaited()
        self.assertFalse(bot.pending_mint(MINT))
        self.assertFalse(bot.positions)

    async def test_wrong_rpc_ack_is_uncertain_then_expiration_clears_pending(self):
        bot = self.open_bot()
        configure_fake_build(bot, self.addCleanup)
        bot.rpc = AsyncMock(side_effect=[
            "bad-signature", None, 100, None, 101, {"value": [None]},
        ])
        await bot.trade(MINT, "buy", bot.amount, time.perf_counter(), source=SOURCE)
        self.assertTrue(bot.pending_mint(MINT))
        await bot.recover()
        self.assertTrue(bot.pending_mint(MINT))
        await bot.recover()
        self.assertFalse(bot.pending_mint(MINT))
        self.assertFalse(bot.positions)

        methods = [call.args[0] for call in bot.rpc.await_args_list]
        self.assertEqual(methods, [
            "sendTransaction", "getTransaction", "getBlockHeight",
            "getTransaction", "getBlockHeight", "getSignatureStatuses",
        ])
        events = [json.loads(body) for body, in bot.db.execute("SELECT body FROM events")]
        self.assertTrue(any(event.get("status") == "ack_uncertain" for event in events))
        self.assertFalse(any(event["kind"] == "ack" for event in events))

    async def test_thousand_signals_deduplicate_fills_and_four_sales_progress_independently(self):
        bot = self.open_bot()
        mints = [str(Pubkey.new_unique()) for _ in range(4)]
        buys = Counter()
        sells = Counter()
        all_selling = asyncio.Event()
        release_sales = asyncio.Event()

        async def quote(source, destination, amount):
            if source == SOL:
                buys[destination] += 1
                self.assertEqual(amount, 50_000_000)
                return {"outAmount": "1000"}
            self.assertEqual(destination, SOL)
            self.assertEqual(amount, 1000)
            sells[source] += 1
            if len(sells) == len(mints):
                all_selling.set()
            await release_sales.wait()
            return {"outAmount": "55000000"}

        bot.quote = quote
        await asyncio.wait_for(asyncio.gather(*[
            bot.handle(SOURCE, mints[index % len(mints)], "buy", time.perf_counter())
            for index in range(500)
        ]), timeout=5)
        self.assertEqual(buys, Counter(dict.fromkeys(mints, 1)))
        self.assertEqual(len(bot.positions), 4)

        sales = asyncio.gather(*[
            bot.handle(SOURCE, mints[index % len(mints)], "sell", time.perf_counter())
            for index in range(500)
        ])
        try:
            await asyncio.wait_for(all_selling.wait(), timeout=5)
        finally:
            release_sales.set()
            await asyncio.wait_for(sales, timeout=5)
        self.assertEqual(sells, Counter(dict.fromkeys(mints, 1)))
        self.assertTrue(all(
            position["remaining"] == 0 and position["realized_pnl_lamports"] == 5_000_000
            for position in bot.positions.values()
        ))
        self.assertEqual(bot.db.execute("SELECT COUNT(*) FROM positions").fetchone()[0], 4)
        self.assertEqual(bot.db.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    @staticmethod
    def notification(signature, mint, side, *, slot=11, replay=False):
        buy = side == "buy"
        trade = receipt(
            signature, before_tokens=0 if buy else 1000, after_tokens=1000 if buy else 0,
            before_cash=100_000_000, after_cash=50_000_000 if buy else 150_000_000,
            wallet=SOURCE, mint=mint,
        )
        trade["transaction"]["message"]["instructions"] = [
            {"programId": "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4"},
        ]
        return {"signature": signature, "transaction": trade, "slot": slot, "is_replay": replay}

    def ingest(self, bot, signature, mint, side, **kwargs):
        return bot.ingest(
            self.notification(signature, mint, side, **kwargs),
            10, time.perf_counter(), time.time(),
        )

    async def test_ingress_caps_workers_and_preserves_held_mint_exit_during_flood(self):
        bot = self.open_bot()
        unheld = str(Pubkey.new_unique())
        bot.quote = AsyncMock(return_value={"outAmount": "1000"})
        await bot.handle(SOURCE, MINT, "buy", time.perf_counter())
        self.assertIn(MINT, bot.positions)

        for index in range(999):
            self.ingest(bot, f"source-buy-{index}", unheld, "buy")
        workers = set(bot.tasks)
        self.assertEqual(len(workers), 100)
        self.assertEqual(self.ingest(bot, "urgent-sale", MINT, "sell"), 0)
        self.assertTrue(bot.wants_exit(SOURCE, MINT))
        self.assertEqual(set(bot.tasks), workers)
        await asyncio.wait_for(asyncio.gather(*workers), timeout=5)
        self.assertFalse(bot.tasks)
        self.assertFalse(bot.buy_candidates)

        bot.db.close()
        bot.lockfile.close()
        recovered = self.open_bot()
        self.assertTrue(recovered.wants_exit(SOURCE, MINT))
        recovered.quote = AsyncMock(return_value={"outAmount": "55000000"})
        await recovered.monitor_position(MINT)
        recovered.quote.assert_awaited_once_with(MINT, SOL, 1000)
        self.assertEqual(recovered.positions[MINT]["remaining"], 0)

    async def test_ingress_deduplicates_transports_and_ignores_replay_buys(self):
        bot = self.open_bot()
        bot.quote = AsyncMock(return_value={"outAmount": "1000"})
        self.assertEqual(self.ingest(bot, "replay-buy", MINT, "buy", replay=True), 0)
        self.assertEqual(self.ingest(bot, "watermarked-buy", MINT, "buy", slot=10), 0)
        self.assertEqual(self.ingest(bot, "unheld-sell", MINT, "sell"), 0)
        self.assertFalse(bot.wants_exit(SOURCE, MINT))

        self.assertEqual(self.ingest(bot, "valid-buy", MINT, "buy"), 1)
        self.assertEqual(self.ingest(bot, "valid-buy", MINT, "buy"), 0)
        await asyncio.wait_for(asyncio.gather(*bot.tasks), timeout=5)
        bot.quote.assert_awaited_once_with(SOL, MINT, 50_000_000)
        self.assertEqual(bot.positions[MINT]["remaining"], 1000)
        self.assertEqual(bot.db.execute("SELECT COUNT(*) FROM seen").fetchone()[0], 1)


    def test_wallet_lock_blocks_second_live_instance_with_different_database(self):
        # Both processes instantiate only; neither opens a session or executes a trade.
        wallet = Keypair()
        settings = {
            "MODE": "live",
            "LIVE_VALIDATION_ACK": "YES",
            "WALLET_PRIVATE_KEY": str(wallet),
            "XDG_STATE_HOME": str(self.database.parent / "state"),
        }
        code = """
from bot import Bot
try:
    engine = Bot()
except BlockingIOError:
    print("wallet already locked", flush=True)
else:
    engine.close()
"""
        with patch.dict(os.environ, settings):
            first = self.open_bot()
            alternate = {**os.environ, "SNIPER_DB_PATH": str(self.database.parent / "other.db")}
            result = subprocess.run(
                [sys.executable, "-c", code], cwd=Path(__file__).resolve().parent,
                env=alternate, capture_output=True, text=True, timeout=5, check=True,
            )
            self.assertEqual(result.stdout.strip(), "wallet already locked")
            first.close()
            result = subprocess.run(
                [sys.executable, "-c", code], cwd=Path(__file__).resolve().parent,
                env=alternate, capture_output=True, text=True, timeout=5, check=True,
            )
            self.assertEqual(result.stdout.strip(), "")
