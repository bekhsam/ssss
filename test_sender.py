import asyncio
import base64
import struct
import unittest

from solders.address_lookup_table_account import AddressLookupTableAccount
from solders.compute_budget import set_compute_unit_limit, set_compute_unit_price
from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.message import MessageV0
from solders.pubkey import Pubkey
from solders.system_program import TransferParams, transfer

from pump_markets import TOKEN, WSOL, associated_account
from sender import (
    ALT_PROGRAM, JUPITER, JUPITER_EVENT, ROUTE, TIP_ACCOUNTS, SenderConfig,
    UnsafeMessage, compile_jupiter_message, compile_native_message, submit_transaction,
)

URL = 'https://beta.helius-rpc.com/fast?api-key=test-secret&swqos_only=true'


def make_quote(in_mint, out_mint):
    return {'inputMint': str(in_mint), 'outputMint': str(out_mint), 'inAmount': '100000',
            'outAmount': '2000000', 'otherAmountThreshold': '1940000', 'slippageBps': 300,
            'swapMode': 'ExactIn', 'routePlan': [{}]}


def route(owner, in_mint, out_mint, destination=None, amount=100000):
    output = destination or associated_account(owner, out_mint, TOKEN)
    addresses = [
        (TOKEN, False, False),
        (owner, True, True),
        (associated_account(owner, in_mint, TOKEN), False, True),
        (output, False, True),
        (JUPITER, False, False),
        (out_mint, False, False),
        (JUPITER, False, False),
        (JUPITER_EVENT, False, False),
        (JUPITER, False, False),
    ]
    return Instruction(JUPITER, ROUTE + struct.pack('<I4BQQHB', 1, 0, 100, 0, 1, amount, 2_000_000, 300, 0),
                       [AccountMeta(*values) for values in addresses])


def program_ids(message):
    return [message.account_keys[ix.program_id_index] for ix in message.instructions]


class SenderTest(unittest.IsolatedAsyncioTestCase):
    def test_official_https_endpoint_only_and_secret_redacted(self):
        config = SenderConfig.from_url(URL, 5000)
        self.assertNotIn('test-secret', repr(config))
        for url in (URL.replace('https://', 'http://'), URL.replace('beta.helius-rpc.com', 'other.com'),
                    URL + '&api-key=other', URL.replace('swqos_only=true', 'swqos_only=false'),
                    URL.replace('/fast', '/other'), URL + '#x'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                SenderConfig.from_url(url, 5000)
        with self.assertRaises(ValueError):
            SenderConfig.from_url(URL, 4999)

    async def test_races_identical_bytes_returns_matching_transport(self):
        sender = SenderConfig.from_url(URL, 5000)
        submissions = []

        async def rpc(method, params):
            submissions.append(('rpc', params[0]))
            return 'wrong-signature'

        async def request(url, body):
            submissions.append(('sender', body['params'][0]))
            await asyncio.sleep(0)
            return {'result': 'signature'}

        reply = await submit_transaction(rpc, request, 'same-bytes', 'signature', sender)
        self.assertEqual((reply.signature, reply.transport), ('signature', 'sender'))
        self.assertCountEqual(submissions, [('rpc', 'same-bytes'), ('sender', 'same-bytes')])
        with self.assertRaises(RuntimeError):
            await submit_transaction(rpc, request, 'same-bytes', 'signature')

    def test_official_sdk_endpoint_and_sender_max_tier(self):
        official = URL.replace('beta.helius-rpc.com', 'mainnet.helius-rpc.com')
        self.assertTrue(SenderConfig(official, 5000).swqos_only)
        sender_max = official.replace('&swqos_only=true', '')
        with self.assertRaises(ValueError):
            SenderConfig(sender_max, 5000)
        self.assertFalse(SenderConfig(sender_max, 1_000_000).swqos_only)
        with self.assertRaises(ValueError):
            SenderConfig(official, 10_000_001)

    def test_native_includes_fee_budget_and_official_tip(self):
        owner = Pubkey.new_unique()
        base = Instruction(TOKEN, b'\x11', [])
        config = SenderConfig.from_url(URL, 5000)
        message = compile_native_message(str(owner), [base], str(Hash.default()), 260, config)
        last = message.instructions[-1]
        receiver = message.account_keys[last.accounts[1]]
        self.assertIn(receiver, TIP_ACCOUNTS)
        self.assertEqual(struct.unpack('<IQ', last.data), (2, 5000))
        with self.assertRaises(UnsafeMessage):
            compile_native_message(str(owner), [base], str(Hash.default()), 0, config)

    async def test_jupiter_recompiles_lookup_and_adds_tip(self):
        owner, mint, table_key = (Pubkey.new_unique() for _ in range(3))
        ix = route(owner, WSOL, mint)
        addresses = [ix.accounts[2].pubkey, ix.accounts[3].pubkey, mint]
        table = AddressLookupTableAccount(table_key, addresses)
        raw = MessageV0.try_compile(owner, [set_compute_unit_limit(350000),
                                           set_compute_unit_price(1000), ix], [table], Hash.default())
        data = (struct.pack('<IQQBB', 1, 2**64 - 1, 4, 0, 0).ljust(56, b'\x00')
                + b''.join(map(bytes, addresses)))
        calls = []

        async def rpc(method, params):
            calls.append((method, params))
            return {'context': {'slot': 5}, 'value': [
                {'owner': str(ALT_PROGRAM), 'data': [base64.b64encode(data).decode(), 'base64']},
            ]}

        config = SenderConfig.from_url(URL, 5000)
        result = await compile_jupiter_message(rpc, raw, str(owner), make_quote(WSOL, mint), 350, config)
        self.assertEqual(len(result.address_table_lookups), 1)
        self.assertEqual(calls[0][1][0], [str(table_key)])
        last = result.instructions[-1]
        self.assertIn(result.account_keys[last.accounts[1]], TIP_ACCOUNTS)
        self.assertEqual(struct.unpack('<IQ', last.data), (2, 5000))
        self.assertIn(JUPITER, program_ids(result))
        with self.assertRaisesRegex(UnsafeMessage, 'exceeds cap'):
            await compile_jupiter_message(rpc, raw, str(owner), make_quote(WSOL, mint), 349, config)

    async def test_jupiter_refuses_redirected_ata_input_increase_and_external_transfer(self):
        owner, mint, thief = (Pubkey.new_unique() for _ in range(3))
        forged = route(owner, WSOL, mint, amount=999999)
        forged = Instruction(JUPITER, forged.data + struct.pack('<QQHB', 100000, 2_000_000, 300, 0),
                             forged.accounts)
        cases = [
            [forged],
            [route(owner, WSOL, mint, destination=thief)],
            [route(owner, WSOL, mint, amount=100001)],
            [transfer(TransferParams(from_pubkey=owner, to_pubkey=thief, lamports=50000)),
             route(owner, WSOL, mint)],
            [Instruction(TOKEN, b'\x06', []), route(owner, WSOL, mint)],
        ]

        async def rpc(method, params):
            self.fail(f'Unexpected network use: {method}')

        for instructions in cases:
            raw = MessageV0.try_compile(owner, instructions, [], Hash.default())
            with self.subTest(instructions=instructions), self.assertRaises(UnsafeMessage):
                await compile_jupiter_message(rpc, raw, str(owner), make_quote(WSOL, mint), 10_000)


if __name__ == '__main__':
    unittest.main()
