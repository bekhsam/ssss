"""Read-only public Mainnet captures, with no live RPC dependency in tests."""
import base64
import json
from pathlib import Path
import unittest

from accounting import receipt_breakdown
from bot import signals
from execution import parse_receipt, transaction_params
from pump_markets import decode_pool

FIXTURES = Path(__file__).with_name('fixtures')


class MainnetFixtureTests(unittest.TestCase):
    def test_decodes_canonical_pumpswap_pool(self):
        captured = json.loads((FIXTURES/'pumpswap_pool_mainnet.json').read_text())['result']
        self.assertEqual(captured['context']['slot'],479916996)
        payload = base64.b64decode(captured['value']['data'][0])
        pool = decode_pool(payload)
        self.assertEqual(len(payload),300)
        self.assertEqual(pool.virtual_quote,-1399752)

    def test_detects_actual_alts_and_token_sell_quoted_in_usdc(self):
        transaction = json.loads((FIXTURES/'pumpswap_transaction_mainnet.json').read_text())
        owner = transaction['transaction']['message']['accountKeys'][0]['pubkey']
        mint = '7LSsEoJGhLeZzGvDofTdNg7M3JttxQqGWNLo6vWMpump'
        self.assertEqual(transaction['version'],0)
        self.assertEqual(signals({'transaction':transaction},{owner}),[(owner,mint,'sell')])
        breakdown = receipt_breakdown(transaction,owner)
        self.assertEqual(breakdown['network_fee_lamports'],125000)
        self.assertEqual(breakdown['priority_fee_lamports'],120000)
        self.assertEqual(breakdown['base_fee_lamports'],5000)


class VersionOneMainnetTests(unittest.TestCase):
    """Public SIMD-0385 captures: most Pump.fun traffic now uses version 1."""

    def load(self, side):
        return json.loads((FIXTURES/f'pump_v1_{side}_mainnet.json').read_text())

    def test_detects_real_version_one_buy_and_sell(self):
        for side in ('buy', 'sell'):
            with self.subTest(side=side):
                capture = self.load(side)
                transaction = capture['result']
                wallet, mint, expected = capture['expected_signal']
                self.assertEqual(transaction['version'], 1)
                self.assertEqual(expected, side)
                self.assertEqual(signals({'transaction':transaction},{wallet}),[(wallet,mint,side)])
                self.assertEqual(signals({'transaction':transaction},{'11111111111111111111111111111111'}),[])

    def test_version_one_fee_breakdown_uses_inline_budget(self):
        for side, fee, priority in (('buy', 105000, 100000), ('sell', 8372, 3372)):
            with self.subTest(side=side):
                transaction = self.load(side)['result']
                owner = transaction['transaction']['message']['accountKeys'][0]['pubkey']
                breakdown = receipt_breakdown(transaction, owner)
                self.assertEqual(breakdown['network_fee_lamports'], fee)
                self.assertEqual(breakdown['priority_fee_lamports'], priority)
                self.assertEqual(breakdown['base_fee_lamports'], fee - priority)

    def test_version_one_buy_receipt_is_parsed(self):
        capture = self.load('buy')
        transaction = capture['result']
        wallet, mint, _ = capture['expected_signal']
        self.assertEqual(transaction['transaction']['message']['accountKeys'][0]['pubkey'], wallet)
        receipt = parse_receipt(transaction, wallet, mint, 'buy', 1, signature=capture['signature'])
        self.assertGreater(receipt.token_units, 0)
        self.assertLess(receipt.cash_lamports, 0)
        self.assertEqual(receipt.fee_lamports, 105000)

    def test_rpc_requests_accept_version_one(self):
        self.assertEqual(transaction_params('sig')[1]['maxSupportedTransactionVersion'], 1)
