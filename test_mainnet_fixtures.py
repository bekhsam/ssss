"""Read-only public Mainnet captures, with no live RPC dependency in tests."""
import base64
import json
from pathlib import Path
import unittest

from accounting import receipt_breakdown
from bot import signals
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
