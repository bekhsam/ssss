"""Verify spend limits with decoded account data and unsigned, mocked RPC simulations."""
import base64
import struct
import unittest
from unittest.mock import AsyncMock

from solders.hash import Hash
from solders.message import Message
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.transaction import VersionedTransaction

from trade_safety import (
    SOL, TOKEN, TOKEN_2022, TradeSafetyError, associated, check_resale_quote,
    mint_policy, verify_total_token_inventory, verify_trade_simulation,
)

WALLET = str(Pubkey.new_unique())
MINT = str(Pubkey.new_unique())


def token_account(amount, mint=MINT, *, owner=WALLET, program=TOKEN, state=1):
    raw = bytearray(165)
    raw[:32] = bytes(Pubkey.from_string(mint))
    raw[32:64] = bytes(Pubkey.from_string(owner))
    struct.pack_into("<Q", raw, 64, amount)
    raw[108] = state
    return {"owner": program, "data": [base64.b64encode(raw).decode(), "base64"]}


def simulation_rpc(*, before_tokens=0, after_tokens=1000, before_cash=100_000_000,
                   after_cash=49_995_000, before_wrap=0, after_wrap=0, fee=5000,
                   after_slot=100, error=None, after_state=1, after_overrides=None):
    after = [
        {"lamports": after_cash},
        None if after_tokens == 0 else token_account(after_tokens, state=after_state),
        None if after_wrap == 0 else token_account(after_wrap, SOL),
    ]
    for index, value in (after_overrides or {}).items():
        after[index] = value
    return AsyncMock(side_effect=[
        {"context": {"slot": 100}, "value": [
            {"lamports": before_cash},
            None if before_tokens == 0 else token_account(before_tokens),
            None if before_wrap == 0 else token_account(before_wrap, SOL),
        ]},
        {"value": fee},
        {"context": {"slot": after_slot}, "value": {
            "err": error,
            "accounts": after,
        }},
    ])


class VerifyTradeSimulationTests(unittest.IsolatedAsyncioTestCase):
    async def verify(self, rpc, *, side="buy", requested=50_000_000, minimum=970,
                     expected=0, overhead=120_000, reserve=30_000_000):
        message = Message.new_with_blockhash([], Pubkey.from_string(WALLET), Hash.new_unique())
        return await verify_trade_simulation(
            rpc, message, WALLET, MINT, TOKEN, side, requested, minimum,
            expected, overhead, reserve,
        )

    async def test_success_only_requests_snapshot_fee_and_unsigned_simulation(self):
        rpc = simulation_rpc()
        check = await self.verify(rpc)
        self.assertEqual((check.token_delta, check.sol_delta, check.slot, check.fee_lamports),
                         (1000, -50_005_000, 100, 5000))
        self.assertEqual([call.args[0] for call in rpc.await_args_list],
                         ["getMultipleAccounts", "getFeeForMessage", "simulateTransaction"])
        encoded, options = rpc.await_args.args[1]
        unsigned = VersionedTransaction.from_bytes(base64.b64decode(encoded))
        self.assertEqual(unsigned.signatures, [Signature.default()])
        self.assertFalse(options["sigVerify"])
        self.assertEqual(options["minContextSlot"], 100)
        self.assertEqual(options["accounts"]["addresses"], [
            WALLET, associated(WALLET, MINT, TOKEN), associated(WALLET, SOL, TOKEN),
        ])

    async def test_mainnet_reports_closed_accounts_as_empty_system_accounts(self):
        # Observed on Mainnet: simulateTransaction returns a closed or never-created
        # account as {"lamports": 0, "owner": System, "data": ["", "base64"]}, not null.
        empty = {"lamports": 0, "owner": "11111111111111111111111111111111",
                 "data": ["", "base64"], "executable": False, "space": 0}
        rpc = simulation_rpc(after_overrides={2: empty})
        check = await self.verify(rpc)
        self.assertEqual(check.token_delta, 1000)
        rpc = simulation_rpc(
            before_tokens=1000, after_tokens=0, after_cash=100_200_000, after_overrides={1: empty})
        check = await self.verify(rpc, side="sell", requested=1000, minimum=100_000, expected=1000)
        self.assertEqual(check.token_delta, -1000)

    async def test_funded_or_foreign_empty_account_is_not_treated_as_absent(self):
        for account in ({"lamports": 1, "owner": "11111111111111111111111111111111", "data": ["", "base64"]},
                        {"lamports": 0, "owner": TOKEN, "data": ["", "base64"]}):
            with self.subTest(account=account):
                rpc = simulation_rpc(after_overrides={1: account})
                with self.assertRaises(TradeSafetyError):
                    await self.verify(rpc)

    async def test_sell_tolerates_surplus_but_buy_stays_strict(self):
        rpc = simulation_rpc(before_tokens=1500, after_tokens=500, after_cash=100_200_000)
        check = await self.verify(rpc, side="sell", requested=1000, minimum=100_000, expected=1000)
        self.assertEqual(check.token_delta, -1000)
        rpc = simulation_rpc(before_tokens=900, after_tokens=0, after_cash=100_200_000)
        with self.assertRaisesRegex(TradeSafetyError, "quantities differ"):
            await self.verify(rpc, side="sell", requested=1000, minimum=100_000, expected=1000)
        rpc = simulation_rpc(before_tokens=1, after_tokens=1001)
        with self.assertRaisesRegex(TradeSafetyError, "quantities differ"):
            await self.verify(rpc)

    async def test_mismatched_tracked_balance_stops_before_fee_or_simulation(self):
        rpc = simulation_rpc(before_tokens=1)
        with self.assertRaisesRegex(TradeSafetyError, "quantities differ"):
            await self.verify(rpc)
        rpc.assert_awaited_once()

    async def test_fee_guard_rejects_excess_cap_or_missing_blockhash(self):
        for fee in (120_001, None):
            with self.subTest(fee=fee):
                rpc = simulation_rpc(fee=fee)
                with self.assertRaisesRegex(TradeSafetyError, "Network fee"):
                    await self.verify(rpc)
                self.assertEqual(rpc.await_count, 2)

    async def test_buy_rejects_outside_amount_output_or_reserve(self):
        cases = [
            (dict(after_cash=49_000_000), {}),
            (dict(after_tokens=969), {}),
            (dict(after_cash=49_995_000), {"reserve": 50_000_000}),
            (dict(before_wrap=1_000_000, after_wrap=0), {}),
        ]
        for response, policy in cases:
            with self.subTest(response=response, policy=policy):
                with self.assertRaisesRegex(TradeSafetyError, "Simulated buy violates"):
                    await self.verify(simulation_rpc(**response), **policy)

    async def test_sell_rejects_underfill_and_unacceptable_proceeds(self):
        common = dict(before_tokens=1000, before_cash=50_000_000)
        for response in (
            dict(after_tokens=801, after_cash=63_000_000),
            dict(after_tokens=800, after_cash=59_000_000),
        ):
            with self.subTest(response=response):
                with self.assertRaisesRegex(TradeSafetyError, "Simulated sell violates"):
                    await self.verify(
                        simulation_rpc(**common, **response), side="sell", minimum=10_000_000,
                        requested=200, expected=1000,
                    )

    async def test_simulation_rejects_stale_slot_chain_error_and_frozen_account(self):
        cases = [
            (dict(after_slot=99), "simulation rejected"),
            (dict(error={"InstructionError": [0, {"Custom": 6001}]}), "simulation rejected"),
            (dict(after_state=2), "frozen or unexpected"),
        ]
        for response, reason in cases:
            with self.subTest(response=response):
                with self.assertRaisesRegex(TradeSafetyError, reason):
                    await self.verify(simulation_rpc(**response))


class ResalePolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_open_freeze_authority_and_transfer_hooks_block_buys(self):
        cases = [
            ({"freezeAuthority": WALLET}, TOKEN, "freeze authority"),
            ({"extensions": [{"extension": "transferHook"}]}, TOKEN_2022, "transfer policy"),
        ]
        for overrides, program, reason in cases:
            with self.subTest(program=program):
                info = {"isInitialized": True, "freezeAuthority": None, **overrides}
                rpc = AsyncMock(return_value={"value": {
                    "owner": program, "data": {"parsed": {"type": "mint", "info": info}},
                }})
                with self.assertRaisesRegex(TradeSafetyError, reason):
                    await mint_policy(rpc, MINT, check_resale=True)
                self.assertEqual(await mint_policy(rpc, MINT, check_resale=False), program)

    async def test_resale_impact_and_minimum_after_fee_fail_closed(self):
        check_resale_quote({"priceImpactBps": 99, "otherAmountThreshold": 905}, 1000, 100, 9000, 5)
        for reply, reason in (
            ({"priceImpactBps": 101, "otherAmountThreshold": 905}, "price impact"),
            ({"priceImpactPct": "NaN", "otherAmountThreshold": 905}, "price impact"),
            ({"priceImpactBps": 99, "otherAmountThreshold": 904}, "resale liquidity"),
        ):
            with self.subTest(reply=reply):
                with self.assertRaisesRegex(TradeSafetyError, reason):
                    check_resale_quote(reply, 1000, 100, 9000, 5)


class ManagedInventoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_third_party_surplus_does_not_block_exit(self):
        def record(address, amount, state='initialized'):
            return {'pubkey':address, 'account':{'owner':TOKEN,'data':{'parsed':{'info':{
                'mint':MINT,'owner':WALLET,'state':state,'tokenAmount':{'amount':str(amount)},
            }}}}}

        ata = associated(WALLET,MINT,TOKEN)
        rpc = AsyncMock(return_value={'value':[record(ata,150), record(str(Pubkey.new_unique()),7)]})
        self.assertEqual(await verify_total_token_inventory(rpc,WALLET,MINT,TOKEN,100,allow_surplus=True),150)
        with self.assertRaisesRegex(TradeSafetyError,'Personal or frozen'):
            await verify_total_token_inventory(rpc,WALLET,MINT,TOKEN,100)
        rpc.return_value = {'value':[record(ata,99), record(str(Pubkey.new_unique()),50)]}
        with self.assertRaisesRegex(TradeSafetyError,'quantities differ'):
            await verify_total_token_inventory(rpc,WALLET,MINT,TOKEN,100,allow_surplus=True)
        rpc.return_value = {'value':[record(ata,100,'frozen')]}
        with self.assertRaisesRegex(TradeSafetyError,'frozen'):
            await verify_total_token_inventory(rpc,WALLET,MINT,TOKEN,100,allow_surplus=True)

    async def test_unmanaged_account_of_same_mint_blocks_trade(self):
        def record(address, amount):
            return {'pubkey':address, 'account':{'owner':TOKEN,'data':{'parsed':{'info':{
                'mint':MINT,'owner':WALLET,'state':'initialized','tokenAmount':{'amount':str(amount)},
            }}}}}

        managed = record(associated(WALLET,MINT,TOKEN),100)
        personal = record(str(Pubkey.new_unique()),1)
        rpc = AsyncMock(return_value={'value':[managed,personal]})
        with self.assertRaisesRegex(TradeSafetyError,'Personal or frozen'):
            await verify_total_token_inventory(rpc,WALLET,MINT,TOKEN,100)
        rpc.return_value = {'value':[managed]}
        await verify_total_token_inventory(rpc,WALLET,MINT,TOKEN,100)
