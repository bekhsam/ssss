"""Integration tests with real SQLite and simulated quotes/RPC only."""
import asyncio
from types import SimpleNamespace
import base64
import json
import os
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

import aiohttp

from solders.hash import Hash
from solders.keypair import Keypair
from solders.message import Message
from solders.signature import Signature
from solders.transaction import VersionedTransaction

from bot import Bot, SOL, SubscriptionRejected, candidate_logs, decision, signals

SOURCE = "cqakon1K22iRvSAnzyNGE44KRk52p7ucRoJtvR6UFem"
MINT = "6YCQcp4SfJbwkz8rrENYy26FAtCR2jqkTxZKTymeC7tC"
WALLET = "11111111111111111111111111111111"


def receipt(signature, *, before_tokens, after_tokens, before_cash, after_cash, wallet=WALLET, mint=MINT):
    def balances(quantity):
        return [{
            "accountIndex": 1,
            "owner": wallet,
            "mint": mint,
            "uiTokenAmount": {"amount": str(quantity)},
        }]

    return {
        "blockTime": int(time.time()),
        "transaction": {
            "signatures": [signature],
            "message": {"accountKeys": [
                {"pubkey": wallet, "signer": True},
                {"pubkey": mint, "signer": False},
            ]},
        },
        "meta": {
            "err": None,
            "fee": 5000,
            "preTokenBalances": balances(before_tokens),
            "postTokenBalances": balances(after_tokens),
            "preBalances": [before_cash, 2_039_280],
            "postBalances": [after_cash, 2_039_280],
        },
    }


def configure_fake_build(bot, cleanup):
    """Replace network and strict guard boundaries for signing/SQLite tests."""
    from trade_safety import TOKEN, TradeCheck

    bot.mode = "live"
    bot.connected = True
    bot.kp = Keypair()
    bot.me = str(bot.kp.pubkey())
    message = Message.new_with_blockhash([], bot.kp.pubkey(), Hash.new_unique())
    unsigned = VersionedTransaction.populate(message, [Signature.default()])
    bot.quote = AsyncMock(return_value={
        "inputMint": SOL, "outputMint": MINT, "swapMode": "ExactIn", "slippageBps": 300,
        "inAmount": str(bot.amount), "outAmount": "1000", "otherAmountThreshold": "970",
        "routePlan": [{"swapInfo": {"label": "Simulated"}}],
    })
    bot.req = AsyncMock(return_value={
        "swapTransaction": base64.b64encode(bytes(unsigned)).decode(),
        "lastValidBlockHeight": 100,
        "simulationError": None, "prioritizationFeeLamports": 100_000,
    })
    for name, result in {
        "compile_jupiter_message": message,
        "mint_policy": TOKEN,
        "verify_trade_simulation": TradeCheck(1000, -50_005_000, 99, 5000),
    }.items():
        guard = patch(f"bot.{name}", AsyncMock(return_value=result))
        guard.start()
        cleanup(guard.stop)


class BotIntegration(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        cwd = os.getcwd()
        os.chdir(directory.name)
        self.addCleanup(os.chdir, cwd)
        environment = patch.dict(os.environ, {
            "MODE": "paper",
            "PAPER_NETWORK_COSTS": "NO",
            "HELIUS_API_KEY": "test-key-not-a-secret",
            "WALLETS_TO_COPY": SOURCE,
            "COPY_SOL": "0.05",
            "MAX_POSITIONS": "2",
        }, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.open_bot()

    def open_bot(self):
        self.bot = Bot()
        self.bot.connected = True
        self.addCleanup(self.bot.lockfile.close)
        self.addCleanup(self.bot.db.close)

    def restart(self):
        self.bot.db.close()
        self.bot.lockfile.close()
        self.open_bot()

    def pending(self, signature, **fields):
        operation = {
            "mint": MINT,
            "side": "buy",
            "source": SOURCE,
            "amount": self.bot.amount,
            "stage": None,
            "last_valid_height": 100,
            **fields,
        }
        with self.bot.db:
            self.bot.db.execute(
                "INSERT INTO pending VALUES (?, ?)", (signature, json.dumps(operation)),
            )
        self.bot.blocked = True

    async def open_paper_position(self):
        self.bot.quote = AsyncMock(return_value={"outAmount": "1000"})
        await self.bot.handle(SOURCE, MINT, "buy", time.perf_counter())
        self.bot.quote.assert_awaited_once_with(SOL, MINT, 50_000_000)

    async def test_receipts_settle_at_confirmed_commitment(self):
        self.pending("confirmed-buy")
        self.bot.me = WALLET
        self.bot.rpc = AsyncMock(return_value=receipt(
            "confirmed-buy", before_tokens=0, after_tokens=1000,
            before_cash=100_000_000, after_cash=49_990_000))
        await self.bot.recover()
        method, params = self.bot.rpc.await_args_list[0].args
        self.assertEqual((method, params[1]["commitment"]), ("getTransaction", "confirmed"))
        self.assertEqual(params[1]["maxSupportedTransactionVersion"], 1)
        self.assertEqual(self.bot.positions[MINT]["remaining"], 1000)

    async def test_paper_fills_pay_live_network_costs(self):
        self.bot.paper_costs = True
        self.bot.fee = 100_000
        await self.open_paper_position()
        position = self.bot.positions[MINT]
        self.assertEqual((position["cash"], position["fee_lamports"]), (-50_105_000, 105_000))
        self.bot.quote = AsyncMock(return_value={"outAmount": "60000000"})
        await self.bot.exit(MINT, 1000, 0, time.perf_counter())
        position = self.bot.positions[MINT]
        self.assertEqual(position["remaining"], 0)
        self.assertEqual(position["realized_pnl_lamports"], 60_000_000 - 105_000 - 50_105_000)
        self.assertEqual(position["fee_lamports"], 210_000)

    async def test_paper_buy_partial_sell_restart_and_close(self):
        await self.open_paper_position()
        self.bot.quote = AsyncMock(return_value={"outAmount": "15000000"})
        await self.bot.exit(MINT, 200, 1, time.perf_counter())
        self.bot.quote.assert_awaited_once_with(MINT, SOL, 200)
        position = self.bot.positions[MINT]
        self.assertEqual((position["remaining"], position["stage"], position["cash"]),
                         (800, 1, -35_000_000))

        self.restart()
        self.assertEqual(self.bot.positions[MINT], position)
        self.bot.quote = AsyncMock()
        await self.bot.handle(SOURCE, MINT, "buy", time.perf_counter())
        self.bot.quote.assert_not_awaited()
        self.bot.quote = AsyncMock(return_value={"outAmount": "45000000"})
        await self.bot.handle(SOURCE, MINT, "sell", time.perf_counter())
        self.bot.quote.assert_awaited_once_with(MINT, SOL, 800)
        position = self.bot.positions[MINT]
        self.assertEqual((position["remaining"], position["cash"]), (0, 10_000_000))

    async def test_concurrent_duplicate_buy_has_one_fill(self):
        self.bot.quote = AsyncMock(return_value={"outAmount": "1000"})
        signal = (SOURCE, MINT, "buy", time.perf_counter())
        await asyncio.gather(self.bot.handle(*signal), self.bot.handle(*signal))
        self.bot.quote.assert_awaited_once()
        self.assertEqual(self.bot.positions[MINT]["remaining"], 1000)

    async def test_recover_buy_after_connection_failure_and_restart(self):
        self.pending("pending-buy")
        self.bot.me = WALLET
        self.bot.rpc = AsyncMock(side_effect=TimeoutError)
        await self.bot.recover()
        self.assertTrue(self.bot.pending_mint(MINT))
        self.assertNotIn(MINT, self.bot.positions)

        self.restart()
        self.bot.me = WALLET
        recovered = receipt(
            "pending-buy", before_tokens=0, after_tokens=1000,
            before_cash=100_000_000, after_cash=50_000_000,
        )
        self.bot.rpc = AsyncMock(return_value=recovered)
        await self.bot.recover()
        self.assertFalse(self.bot.pending_mint(MINT))
        self.assertEqual(self.bot.positions[MINT]["remaining"], 1000)
        self.assertEqual(self.bot.positions[MINT]["cash"], -50_000_000)
        await self.bot.recover()
        self.bot.rpc.assert_awaited_once()

    async def test_recover_partial_sell_only_once(self):
        await self.open_paper_position()
        self.pending("pending-sell", side="sell", amount=200, stage=1)
        self.restart()
        self.bot.me = WALLET
        recovered = receipt(
            "pending-sell", before_tokens=1000, after_tokens=800,
            before_cash=50_000_000, after_cash=65_000_000,
        )
        self.bot.rpc = AsyncMock(return_value=recovered)
        await self.bot.recover()
        self.assertEqual(self.bot.positions[MINT]["remaining"], 800)
        self.assertEqual(self.bot.positions[MINT]["stage"], 1)
        self.assertEqual(self.bot.positions[MINT]["cash"], -35_000_000)
        self.restart()
        await self.bot.recover()
        self.assertEqual(self.bot.positions[MINT]["remaining"], 800)
        self.assertEqual(self.bot.positions[MINT]["cash"], -35_000_000)

    async def test_unexpired_missing_receipt_preserves_pending(self):
        self.pending("unseen")
        self.bot.rpc = AsyncMock(side_effect=[None, 99])
        await self.bot.recover()
        self.assertTrue(self.bot.pending_mint(MINT))
        self.assertTrue(self.bot.blocked)
        self.assertFalse(self.bot.positions)

    async def test_expired_missing_receipt_releases_pending(self):
        self.pending("unseen")
        self.bot.rpc = AsyncMock(side_effect=[None, 101, {"value": [None]}])
        await self.bot.recover()
        self.assertFalse(self.bot.pending_mint(MINT))
        self.assertFalse(self.bot.blocked)
        self.assertFalse(self.bot.positions)

    async def test_leader_exit_survives_restart_before_buy_confirmation(self):
        self.pending("pending-buy")
        await self.bot.handle(SOURCE, MINT, "sell", time.perf_counter())
        self.restart()
        self.bot.me = WALLET
        self.bot.rpc = AsyncMock(return_value=receipt(
            "pending-buy", before_tokens=0, after_tokens=1000,
            before_cash=100_000_000, after_cash=50_000_000,
        ))
        await self.bot.recover()
        self.assertTrue(self.bot.positions[MINT]["exit_requested"])

    async def test_sale_is_allowed_when_another_mint_has_pending_buy(self):
        await self.open_paper_position()
        unrelated = "So11111111111111111111111111111111111111111"
        self.pending("pending-other-buy", mint=unrelated)
        self.bot.quote = AsyncMock(return_value={"outAmount": "60000000"})
        await self.bot.handle(SOURCE, MINT, "sell", time.perf_counter())
        self.bot.quote.assert_awaited_once_with(MINT, SOL, 1000)
        self.assertEqual(self.bot.positions[MINT]["cash"], 10_000_000)
        self.assertTrue(self.bot.pending_mint(unrelated))
        self.assertTrue(self.bot.blocked)

    async def test_expired_but_known_signature_waits_for_receipt(self):
        self.pending("known")
        self.bot.rpc = AsyncMock(side_effect=[
            None, 101, {"value": [{"err": None, "confirmationStatus": "finalized"}]},
        ])
        await self.bot.recover()
        self.assertTrue(self.bot.pending_mint(MINT))
        self.assertTrue(self.bot.blocked)
        self.assertFalse(self.bot.positions)

    async def test_database_write_failure_does_not_apply_partial_sell_twice(self):
        await self.open_paper_position()
        self.pending("pending-sell", side="sell", amount=200, stage=1)
        self.bot.me = WALLET
        self.bot.rpc = AsyncMock(return_value=receipt(
            "pending-sell", before_tokens=1000, after_tokens=800,
            before_cash=50_000_000, after_cash=65_000_000,
        ))
        self.bot.db.executescript("""
            CREATE TRIGGER reject_position_inserts BEFORE INSERT ON positions
            BEGIN SELECT RAISE(ABORT, 'simulated database failure'); END;
            CREATE TRIGGER reject_position_updates BEFORE UPDATE ON positions
            BEGIN SELECT RAISE(ABORT, 'simulated database failure'); END;
        """)
        await self.bot.recover()
        self.assertTrue(self.bot.pending_mint(MINT))
        self.assertEqual(self.bot.positions[MINT]["remaining"], 1000)
        self.assertEqual(self.bot.positions[MINT]["cash"], -50_000_000)

        self.bot.db.executescript("""
            DROP TRIGGER reject_position_inserts;
            DROP TRIGGER reject_position_updates;
        """)
        await self.bot.recover()
        self.assertFalse(self.bot.pending_mint(MINT))
        self.assertEqual(self.bot.positions[MINT]["remaining"], 800)
        self.assertEqual(self.bot.positions[MINT]["cash"], -35_000_000)

    async def test_unavailable_signature_does_not_block_unrelated_recovery(self):
        unrelated = "So11111111111111111111111111111111111111111"
        self.pending("unavailable", mint=unrelated)
        self.pending("pending-buy")
        self.bot.me = WALLET
        recovered = receipt(
            "pending-buy", before_tokens=0, after_tokens=1000,
            before_cash=100_000_000, after_cash=50_000_000,
        )

        async def rpc(method, args):
            self.assertEqual(method, "getTransaction")
            if args[0] == "unavailable":
                raise TimeoutError("simulated upstream error")
            self.assertEqual(args[0], "pending-buy")
            return recovered

        self.bot.rpc = AsyncMock(side_effect=rpc)
        await self.bot.recover()
        self.assertTrue(self.bot.pending_mint(unrelated))
        self.assertFalse(self.bot.pending_mint(MINT))
        self.assertTrue(self.bot.blocked)
        self.assertEqual(self.bot.positions[MINT]["remaining"], 1000)
        self.assertEqual(self.bot.rpc.await_count, 2)

    async def test_three_take_profit_stages_then_trailing_exit(self):
        await self.open_paper_position()
        self.bot.quote = AsyncMock(side_effect=[
            {"outAmount": "12000000"}, {"outAmount": "20250000"},
            {"outAmount": "24000000"}, {"outAmount": "17500000"},
        ])
        for price, expected in ((60_000, (200, 1)), (67_500, (300, 2)), (80_000, (300, 3))):
            position = self.bot.positions[MINT]
            order = decision(position, price, position["opened"] + 1, self.bot.hold)
            self.assertEqual(order, expected)
            await self.bot.exit(MINT, *order, time.perf_counter())
        position = self.bot.positions[MINT]
        now = position["opened"] + 2
        self.assertEqual(decision(position, 100_000, now, self.bot.hold), (0, 3))
        order = decision(position, 87_500, now, self.bot.hold)
        self.assertEqual(order, (200, 3))
        await self.bot.exit(MINT, *order, time.perf_counter())
        self.restart()
        self.assertEqual(self.bot.positions[MINT]["remaining"], 0)
        self.assertEqual(self.bot.positions[MINT]["cash"], 23_750_000)
        self.assertEqual(self.bot.db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])

    async def test_quote_failure_does_not_change_position_or_block_next_sale(self):
        await self.open_paper_position()
        before = self.bot.positions[MINT].copy()
        self.bot.quote = AsyncMock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            await self.bot.exit(MINT, 200, 1, time.perf_counter())
        self.assertEqual(self.bot.positions[MINT], before)
        self.assertFalse(self.bot.pending_mint(MINT))

        self.bot.quote = AsyncMock(return_value={"outAmount": "15000000"})
        await self.bot.exit(MINT, 200, 1, time.perf_counter())
        self.assertEqual(self.bot.positions[MINT]["remaining"], 800)

    async def test_inventory_surplus_alerts_without_blocking_but_deficit_blocks(self):
        await self.open_paper_position()
        self.bot.me = WALLET
        balance = {"amount": "1500"}

        async def rpc(method, params):
            self.assertEqual(method, "getTokenAccountsByOwner")
            if params[1]["programId"] != "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA":
                return {"value": []}
            return {"value": [{"account": {"data": {"parsed": {"info": {
                "mint": MINT, "tokenAmount": balance}}}}}]}

        self.bot.rpc = rpc
        await self.bot.inventory()
        await self.bot.inventory()
        self.assertEqual(self.bot.inventory_mismatches, set())
        alerts = [json.loads(body) for body, in self.bot.db.execute("SELECT body FROM events")
                  if json.loads(body).get("error") == "Inventory surplus"]
        self.assertEqual(len(alerts), 1)
        self.assertFalse(alerts[0]["blocked"])
        balance["amount"] = "999"
        await self.bot.inventory()
        self.assertEqual(self.bot.inventory_mismatches, {MINT})

    async def test_low_wallet_balance_skips_buy(self):
        self.bot.kp = object()
        self.bot.me = WALLET
        self.bot.inventory = AsyncMock()
        self.bot.rpc = AsyncMock(return_value={"value": 1})
        self.bot.quote = AsyncMock()
        await self.bot.handle(SOURCE, MINT, "buy", time.perf_counter())
        self.bot.quote.assert_not_awaited()
        self.assertFalse(self.bot.positions)
        self.assertFalse(self.bot.pending_mint(MINT))

    def test_excessive_priority_fee_configuration_is_rejected(self):
        with patch.dict(os.environ, {"PRIORITY_LAMPORTS": "1000001"}):
            with self.assertRaises(ValueError):
                Bot()

    async def test_next_take_profit_uses_only_unfilled_tier_quantity(self):
        await self.open_paper_position()
        self.pending("short-fill", side="sell", amount=200, stage=1)
        self.bot.me = WALLET
        self.bot.rpc = AsyncMock(return_value=receipt(
            "short-fill", before_tokens=1000, after_tokens=925,
            before_cash=50_000_000, after_cash=55_000_000,
        ))
        await self.bot.recover()
        self.restart()
        position = self.bot.positions[MINT]
        self.assertEqual((position["remaining"], position["stage"]), (925, 0))
        order = decision(position, 61_000, position["opened"] + 1, self.bot.hold)
        self.assertEqual(order, (125, 1))
        self.bot.quote = AsyncMock(return_value={"outAmount": "8000000"})
        await self.bot.exit(MINT, *order, time.perf_counter())
        self.assertEqual(self.bot.positions[MINT]["remaining"], 800)
        self.assertEqual(self.bot.positions[MINT]["stage"], 1)
        self.assertEqual(self.bot.positions[MINT]["realized_pnl_lamports"], 3_000_000)

    async def test_monitor_reads_position_after_waiting_for_sell_lock(self):
        await self.open_paper_position()
        observed = asyncio.Event()
        requested = []

        async def quote(source, destination, amount):
            requested.append(amount)
            if amount == 200:
                return {"outAmount": "10000000"}
            observed.set()
            return {"otherAmountThreshold": str(amount * 55_000), "outAmount": str(amount * 55_000)}

        self.bot.quote = quote
        async with self.bot.mint_locks[MINT]:
            monitor = asyncio.create_task(self.bot.monitor())
            self.addAsyncCleanup(self.stop_task, monitor)
            await asyncio.sleep(0)
            await self.bot.exit(MINT, 200, 1, time.perf_counter())
        await asyncio.wait_for(observed.wait(), timeout=1)
        self.assertEqual(requested, [200, 800])
        self.assertEqual(self.bot.positions[MINT]["remaining"], 800)

    @staticmethod
    async def stop_task(task):
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    def simulated_live_trade(self, *, lose_ack):
        configure_fake_build(self.bot, self.addCleanup)
        key = patch.dict(os.environ, {"JUP_API_KEY": "simulated"})
        key.start()
        self.addCleanup(key.stop)

        accepted = []

        async def rpc(method, args):
            if method == "sendTransaction":
                submitted = VersionedTransaction.from_bytes(base64.b64decode(args[0]))
                submitted.verify_and_hash_message()
                signature = str(submitted.signatures[0])
                self.assertTrue(self.bot.pending_mint(MINT))
                self.assertEqual(len(accepted), 0)
                accepted.append(signature)
                if lose_ack:
                    raise TimeoutError("simulated lost ACK after RPC acceptance")
                return signature
            self.assertEqual(method, "getTransaction")
            self.assertEqual(args[0], accepted[0])
            return receipt(
                args[0], before_tokens=0, after_tokens=1000,
                before_cash=100_000_000, after_cash=49_995_000,
                wallet=self.bot.me,
            )

        self.bot.rpc = AsyncMock(side_effect=rpc)
        return accepted

    async def test_signed_submission_records_simulated_ack_and_finalizes(self):
        accepted = self.simulated_live_trade(lose_ack=False)
        await self.bot.trade(MINT, "buy", self.bot.amount, time.perf_counter(), source=SOURCE)
        self.assertEqual(len(accepted), 1)
        self.assertTrue(self.bot.pending_mint(MINT))
        self.assertFalse(self.bot.positions)
        events = [json.loads(body) for body, in self.bot.db.execute("SELECT body FROM events")]
        acknowledgements = [event for event in events if event["kind"] == "ack"]
        self.assertEqual(len(acknowledgements), 1)
        self.assertEqual(acknowledgements[0]["signature"], accepted[0])
        self.assertGreaterEqual(acknowledgements[0]["ack_ms"], 0)

        await self.bot.recover()
        self.assertFalse(self.bot.pending_mint(MINT))
        self.assertEqual(self.bot.positions[MINT]["cash"], -50_005_000)
        self.assertEqual(self.bot.positions[MINT]["fee_lamports"], 5_000)

    async def test_simulated_lost_ack_reconciles_without_resubmitting(self):
        accepted = self.simulated_live_trade(lose_ack=True)
        await self.bot.trade(MINT, "buy", self.bot.amount, time.perf_counter(), source=SOURCE)
        self.assertTrue(self.bot.pending_mint(MINT))
        self.assertFalse(self.bot.positions)
        await self.bot.recover()
        await self.bot.recover()
        self.assertEqual(len(accepted), 1)
        self.assertFalse(self.bot.pending_mint(MINT))
        self.assertEqual(self.bot.positions[MINT]["remaining"], 1000)

    async def test_finalized_failure_preserves_tokens_and_reports_charged_fee(self):
        await self.open_paper_position()
        self.pending("failed-sell", side="sell", amount=200, stage=1)
        self.bot.me = WALLET
        failed = receipt(
            "failed-sell", before_tokens=1000, after_tokens=1000,
            before_cash=50_000_000, after_cash=49_995_000,
        )
        failed["meta"]["err"] = {"InstructionError": [2, {"Custom": 6001}]}
        self.bot.rpc = AsyncMock(return_value=failed)
        await self.bot.recover()
        self.assertFalse(self.bot.pending_mint(MINT))
        self.assertEqual(self.bot.positions[MINT]["remaining"], 1000)
        self.assertEqual(self.bot.positions[MINT]["stage"], 0)
        self.assertEqual(self.bot.positions[MINT]["cash"], -50_005_000)
        self.assertEqual(self.bot.positions[MINT]["realized_pnl_lamports"], -5_000)
        self.assertEqual(self.bot.positions[MINT]["fee_lamports"], 5_000)
        events = [json.loads(body) for body, in self.bot.db.execute("SELECT body FROM events")]
        failures = [event for event in events if event.get("signature") == "failed-sell"]
        self.assertTrue(any(event.get("fee_lamports") == 5000 for event in failures))

    async def test_mismatched_onchain_signature_does_not_consume_pending(self):
        self.pending("expected-buy")
        self.bot.me = WALLET
        self.bot.rpc = AsyncMock(return_value=receipt(
            "different-buy", before_tokens=0, after_tokens=1000,
            before_cash=100_000_000, after_cash=50_000_000,
        ))
        await self.bot.recover()
        self.assertTrue(self.bot.pending_mint(MINT))
        self.assertTrue(self.bot.blocked)
        self.assertFalse(self.bot.positions)


    async def test_pause_during_live_builder_aborts_before_submission(self):
        accepted = self.simulated_live_trade(lose_ack=False)
        response = self.bot.req.return_value
        started = asyncio.Event()
        release = asyncio.Event()

        async def build(*args, **kwargs):
            started.set()
            await release.wait()
            return response

        self.bot.req = build
        trade = asyncio.create_task(
            self.bot.trade(MINT, "buy", self.bot.amount, time.perf_counter(), source=SOURCE),
        )
        self.addAsyncCleanup(self.stop_task, trade)
        await asyncio.wait_for(started.wait(), timeout=1)
        self.assertEqual(self.bot.apply_command(1, "pause", time.time()), "applied")
        release.set()
        await asyncio.wait_for(trade, timeout=1)
        self.assertFalse(accepted)
        self.assertFalse(self.bot.pending_mint(MINT))

        self.restart()
        self.assertTrue(self.bot.buy_paused())
        self.assertEqual(self.bot.apply_command(2, "resume", time.time()), "applied")
        self.assertFalse(self.bot.buy_paused())
        self.assertEqual(self.bot.apply_command(1, "pause", time.time()), "applied")
        self.assertFalse(self.bot.buy_paused())

    async def test_sellall_marks_pending_buy_for_liquidation_after_restart(self):
        self.pending("pending-buy")
        self.assertEqual(self.bot.apply_command(3, "sellall", time.time()), "applied")
        self.restart()
        self.bot.me = WALLET
        self.bot.rpc = AsyncMock(return_value=receipt(
            "pending-buy", before_tokens=0, after_tokens=1000,
            before_cash=100_000_000, after_cash=50_000_000,
        ))
        await self.bot.recover()
        self.assertTrue(self.bot.positions[MINT]["exit_requested"])
        self.bot.quote = AsyncMock(return_value={"outAmount": "55000000"})
        await self.bot.monitor_position(MINT)
        self.bot.quote.assert_awaited_once_with(MINT, SOL, 1000)
        self.assertEqual(self.bot.positions[MINT]["remaining"], 0)
        self.assertEqual(self.bot.positions[MINT]["cash"], 5_000_000)


    async def test_pause_arriving_during_paper_quote_skips_buy(self):
        started = asyncio.Event()
        release = asyncio.Event()

        async def quote(*args):
            started.set()
            await release.wait()
            return {"outAmount": "1000"}

        self.bot.quote = quote
        buy = asyncio.create_task(self.bot.handle(SOURCE, MINT, "buy", time.perf_counter()))
        self.addAsyncCleanup(self.stop_task, buy)
        await asyncio.wait_for(started.wait(), timeout=1)
        self.assertEqual(self.bot.apply_command(4, "pause", time.time()), "applied")
        release.set()
        await asyncio.wait_for(buy, timeout=1)
        self.assertFalse(self.bot.positions)

    async def test_sellall_arriving_during_live_build_skips_buy(self):
        accepted = self.simulated_live_trade(lose_ack=False)
        response = self.bot.req.return_value
        started = asyncio.Event()
        release = asyncio.Event()

        async def build(*args, **kwargs):
            started.set()
            await release.wait()
            return response

        self.bot.req = build
        buy = asyncio.create_task(
            self.bot.trade(MINT, "buy", self.bot.amount, time.perf_counter(), source=SOURCE),
        )
        self.addAsyncCleanup(self.stop_task, buy)
        await asyncio.wait_for(started.wait(), timeout=1)
        self.assertEqual(self.bot.apply_command(5, "sellall", time.time()), "applied")
        release.set()
        await asyncio.wait_for(buy, timeout=1)
        self.assertFalse(accepted)
        self.assertFalse(self.bot.pending_mint(MINT))
        self.assertTrue(self.bot.buy_paused())


    async def test_sqlite_snapshot_restores_pending_sale_and_exit_request(self):
        await self.open_paper_position()
        self.pending("unsettled-sale", side="sell", amount=200, stage=1)
        self.bot.request_exit(SOURCE, MINT)
        database = self.bot.db.execute("PRAGMA database_list").fetchone()[2]
        self.bot.backup(database)

        with patch.dict(os.environ, {"SNIPER_DB_PATH": "backups/paper.db"}):
            self.open_bot()
        self.assertEqual(self.bot.db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.assertEqual(self.bot.positions[MINT]["remaining"], 1000)
        self.assertTrue(self.bot.wants_exit(SOURCE, MINT))
        self.assertTrue(self.bot.pending_mint(MINT))

        self.bot.me = WALLET
        self.bot.rpc = AsyncMock(return_value=receipt(
            "unsettled-sale", before_tokens=1000, after_tokens=800,
            before_cash=50_000_000, after_cash=65_000_000,
        ))
        await self.bot.recover()
        self.assertFalse(self.bot.pending_mint(MINT))
        self.assertEqual(self.bot.positions[MINT]["remaining"], 800)
        self.assertTrue(self.bot.wants_exit(SOURCE, MINT))

    async def test_catchup_paginates_and_only_replays_held_mint_exits(self):
        await self.open_paper_position()
        self.bot.db.execute("INSERT INTO cursors VALUES (?, ?)", (SOURCE, "anchor"))
        self.bot.db.commit()
        first_page = [{"signature": "source-sell"}, {"signature": "page-one-end", "err": "failed"}]
        second_page = [{"signature": "anchor"}]
        sale = receipt("source-sell", before_tokens=1000, after_tokens=900,
                       before_cash=30_000_000, after_cash=40_000_000, wallet=SOURCE)
        sale["transaction"]["message"]["instructions"] = [
            {"programId": "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"},
        ]

        async def rpc(method, args):
            if method == "getSignaturesForAddress":
                return second_page if args[1].get("before") == "page-one-end" else first_page
            self.assertEqual((method, args[0]), ("getTransaction", "source-sell"))
            return sale

        self.bot.rpc = rpc
        await self.bot.catchup()
        self.assertTrue(self.bot.wants_exit(SOURCE, MINT))
        self.assertEqual(self.bot.positions[MINT]["remaining"], 1000)
        self.assertEqual(self.bot.db.execute("SELECT sig FROM cursors").fetchone(), ("source-sell",))

    async def test_missing_catchup_anchor_does_not_replace_cursor(self):
        await self.open_paper_position()
        self.bot.db.execute("INSERT INTO cursors VALUES (?, ?)", (SOURCE, "unavailable"))
        self.bot.db.commit()
        self.bot.rpc = AsyncMock(side_effect=[[{"signature": "newest", "err": "failed"}], []])
        with self.assertRaisesRegex(RuntimeError, "History gap"):
            await self.bot.catchup()
        self.assertEqual(self.bot.db.execute("SELECT sig FROM cursors").fetchone(), ("unavailable",))

    async def test_catchup_without_tracked_position_only_advances_cursor(self):
        self.bot.db.execute("INSERT INTO cursors VALUES (?, ?)", (SOURCE, "old"))
        self.bot.db.commit()
        self.bot.rpc = AsyncMock(return_value=[{"signature": "newest"}, {"signature": "older"}])
        await self.bot.catchup()
        self.assertEqual(self.bot.rpc.await_count, 1)
        self.assertEqual(self.bot.db.execute("SELECT sig FROM cursors").fetchone(), ("newest",))

    async def test_reconnect_backoff_resets_after_a_healthy_session(self):
        delays = []
        clock = iter([0, 0, 0, 0, 100, 200, 200, 200])
        sessions = iter(["fail", "fail", "long", "fail"])

        async def websocket(duration=None):
            raise ConnectionError(next(sessions))

        async def sleep(seconds):
            delays.append(seconds)
            if len(delays) == 4:
                raise asyncio.CancelledError

        self.bot.listen_feed = websocket
        with patch("bot.time", SimpleNamespace(monotonic=lambda: next(clock))), patch("bot.asyncio.sleep", sleep):
            with self.assertRaises(asyncio.CancelledError):
                await self.bot.listen()
        self.assertEqual(delays, [1, 2, 1, 2])


class FakeSocket:
    def __init__(self, replies, notifications):
        self.sent, self.replies, self.notifications = [], list(replies), list(notifications)

    async def send_json(self, payload):
        self.sent.append(payload)

    async def receive_json(self):
        return self.replies.pop(0)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.notifications:
            raise StopAsyncIteration
        return SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=json.dumps(self.notifications.pop(0)))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class StandardFeedTests(unittest.IsolatedAsyncioTestCase):
    setUp = BotIntegration.setUp
    open_bot = BotIntegration.open_bot
    def socket_http(self, *sockets):
        queue = list(sockets)
        return SimpleNamespace(ws_connect=lambda *args, **kwargs: queue.pop(0))

    @staticmethod
    def notification(subscription, signature, logs, err=None):
        return {"method": "logsNotification", "params": {"subscription": subscription, "result": {
            "context": {"slot": 200}, "value": {"signature": signature, "err": err, "logs": logs}}}}

    async def test_logs_feed_fetches_swaps_only_and_decodes_them(self):
        swap_log = ["Program 6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P invoke [2]"]
        socket = FakeSocket([{"id": 1, "result": 77}], [
            self.notification(77, "swap-sig", swap_log),
            self.notification(77, "transfer-sig", ["Program 11111111111111111111111111111111 invoke [1]"]),
            self.notification(77, "failed-sig", swap_log, err={"InstructionError": [0, "x"]}),
            self.notification(99, "other-sub", swap_log),
        ])
        self.bot.http = self.socket_http(socket)
        trade = receipt("swap-sig", before_tokens=0, after_tokens=1000,
                        before_cash=100_000_000, after_cash=50_000_000, wallet=SOURCE)
        trade["transaction"]["message"]["instructions"] = [{"programId": "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"}]
        trade["slot"] = 200
        fetched = []

        async def rpc(method, params):
            if method == "getTransaction":
                fetched.append(params[0])
                self.assertEqual(params[1]["commitment"], "confirmed")
                return trade
            if method == "getSignaturesForAddress":
                return []
            if method == "getSlot":
                return 100
            raise AssertionError(method)

        self.bot.rpc = rpc
        self.bot.ingest = Mock(return_value=1)
        await self.bot.listen_standard()
        await asyncio.gather(*self.bot.fetches)
        self.assertEqual(socket.sent[0]["method"], "logsSubscribe")
        self.assertEqual(socket.sent[0]["params"][0], {"mentions": [SOURCE]})
        self.assertEqual(fetched, ["swap-sig"])
        result, watermark = self.bot.ingest.call_args.args[:2]
        self.assertEqual((result["signature"], result["slot"], watermark), ("swap-sig", 200, 100))
        self.assertEqual(signals(result, {SOURCE}), [(SOURCE, MINT, "buy")])

    async def test_auto_feed_switches_to_standard_when_enhanced_is_refused(self):
        enhanced = FakeSocket([{"jsonrpc": "2.0", "error": {"code": -32601, "message": "plan"}, "id": 1}], [])
        standard = FakeSocket([{"id": 1, "result": 5}], [])
        self.bot.http = self.socket_http(enhanced, standard)
        self.bot.rpc = AsyncMock(side_effect=lambda method, params: [] if method == "getSignaturesForAddress" else 100)
        self.assertEqual(self.bot.feed, "auto")
        await self.bot.listen_feed()
        self.assertEqual(self.bot.feed, "standard")
        self.assertEqual(standard.sent[0]["method"], "logsSubscribe")
        statuses = [json.loads(body).get("status") for body, in self.bot.db.execute("SELECT body FROM events")]
        self.assertIn("standard_feed", statuses)

    async def test_enhanced_only_feed_does_not_fall_back(self):
        self.bot.feed = "enhanced"
        self.bot.http = self.socket_http(FakeSocket([{"error": {"code": 1}, "id": 1}], []))
        with self.assertRaises(SubscriptionRejected):
            await self.bot.listen_feed()

    async def test_unconfirmed_notification_gives_up_without_ingest(self):
        self.bot.rpc = AsyncMock(return_value=None)
        self.bot.ingest = Mock()
        await self.bot.fetch_signal("never", 1, time.perf_counter(), time.time(), attempts=3, interval=0)
        self.assertEqual(self.bot.rpc.await_count, 3)
        self.bot.ingest.assert_not_called()

    def test_invalid_feed_setting_is_rejected(self):
        self.bot.close()
        with patch.dict(os.environ, {"SIGNAL_FEED": "fast"}):
            with self.assertRaises(ValueError):
                Bot()
        self.bot = Bot()
        self.addCleanup(self.bot.close)

    def test_log_prefilter(self):
        self.assertTrue(candidate_logs(["Program JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4 invoke [1]"]))
        self.assertTrue(candidate_logs(["Log truncated"]))
        self.assertFalse(candidate_logs(["Program 11111111111111111111111111111111 invoke [1]"]))
        self.assertFalse(candidate_logs(None))


class SwapSignalTests(unittest.TestCase):
    def test_jupiter_buy_detected_and_rent_paying_transfer_ignored(self):
        trade = receipt(
            "source-buy", before_tokens=0, after_tokens=1000,
            before_cash=100_000_000, after_cash=50_000_000, wallet=SOURCE,
        )
        message = trade["transaction"]["message"]
        message["instructions"] = [{"programId": "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4"}]
        wallets = {SOURCE}
        self.assertEqual(signals({"transaction": trade}, wallets), [(SOURCE, MINT, "buy")])

        message["instructions"] = [{"programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"}]
        trade["meta"]["postBalances"][0] = 97_955_720  # ATA creation plus fee.
        self.assertEqual(signals({"transaction": trade}, wallets), [])

    def test_pumpswap_partial_sale_detected_in_inner_instruction(self):
        trade = receipt(
            "source-sell", before_tokens=1000, after_tokens=999,
            before_cash=50_000_000, after_cash=50_005_000, wallet=SOURCE,
        )
        trade["meta"]["innerInstructions"] = [{
            "index": 0,
            "instructions": [{"programId": "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"}],
        }]
        self.assertEqual(signals({"transaction": trade}, {SOURCE}), [(SOURCE, MINT, "sell")])
        trade["meta"]["err"] = {"InstructionError": [0, {"Custom": 6001}]}
        self.assertEqual(signals({"transaction": trade}, {SOURCE}), [])
