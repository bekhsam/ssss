import base64
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from solders.hash import Hash
from solders.keypair import Keypair
from solders.signature import Signature
from solders.system_program import TransferParams, transfer
from solders.transaction import VersionedTransaction

from native_preview import preview


class NativePreviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_unsigned_simulation_is_sent(self):
        payer = Keypair().pubkey()
        recipient = Keypair().pubkey()
        instructions = [transfer(TransferParams(from_pubkey=payer, to_pubkey=recipient, lamports=1))]
        swap = SimpleNamespace(quote=SimpleNamespace(market='Pump.fun', amount_in=10,
                               amount_out=20, minimum_out=19, price_impact_bps=1),
                               instructions=instructions)
        rpc = AsyncMock(side_effect=[
            {'value': {'blockhash': str(Hash.default())}},
            {'value': {'err': None, 'unitsConsumed': 25}},
        ])
        with patch('native_preview.prepare_native_swap', new=AsyncMock(return_value=swap)):
            result = await preview(rpc, str(payer), str(recipient), 'buy', 10, 300)
        self.assertEqual([call.args[0] for call in rpc.await_args_list],
                         ['getLatestBlockhash', 'simulateTransaction'])
        payload, options = rpc.await_args.args[1]
        unsigned = VersionedTransaction.from_bytes(base64.b64decode(payload))
        self.assertEqual(unsigned.signatures, [Signature.default()])
        self.assertFalse(options['sigVerify'])
        self.assertEqual(result['minimum_output_atomic_units'], 19)
        self.assertIsNone(result['error'])
