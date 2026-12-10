import base64
import struct
import unittest

from solders.pubkey import Pubkey

from pump_markets import (
    ASSOCIATED_TOKEN, DISC, FEES_DISC, FEES_PROGRAM, GLOBAL_DISC, POOL_DISC, PUMP, PUMP_SWAP,
    SWAP_GLOBAL_DISC, TOKEN, TOKEN_2022, WSOL, ZERO, Fees, NativeMarketError,
    associated_account, canonical_pool_address, decode_curve, decode_pool, fee_tier,
    pool_authority_address, prepare_native_swap, quote_curve, quote_native, quote_pool,
)

MINT = Pubkey.from_string('7LSsEoJGhLeZzGvDofTdNg7M3JttxQqGWNLo6vWMpump')


def curve_data(completed=False):
    base = DISC + struct.pack('<5Q?', 1000, 1000, 500, 500, 1000, completed)
    return base


def pool_data(offset=0, accrued=0):
    address = canonical_pool_address(MINT)
    data = bytearray(287)
    data[:8] = POOL_DISC
    data[8] = 254
    data[11:43] = bytes(pool_authority_address(MINT))
    data[43:75] = bytes(MINT)
    data[75:107] = bytes(WSOL)
    data[139:171] = bytes(associated_account(address, MINT, TOKEN))
    data[171:203] = bytes(associated_account(address, WSOL, TOKEN))
    data[245:261] = offset.to_bytes(16, 'little', signed=True)
    struct.pack_into('<Q', data, 271, accrued)
    return bytes(data)


def fee_data(*tiers):
    return FEES_DISC + bytes(57) + struct.pack('<I', len(tiers)) + b''.join(
        threshold.to_bytes(16, 'little') + struct.pack('<3Q', *fees)
        for threshold, fees in tiers
    )


def account(owner, data):
    return {'owner': str(owner), 'data': [base64.b64encode(data).decode(), 'base64']}


def mint_data():
    mint = bytearray(82)
    struct.pack_into('<Q', mint, 36, 1_000_000_000_000_000)
    mint[45] = 1
    return bytes(mint)


def vault_data(mint, owner, quantity):
    data = bytearray(165)
    data[:32] = bytes(mint)
    data[32:64] = bytes(owner)
    struct.pack_into('<Q', data, 64, quantity)
    data[108] = 1
    return bytes(data)


class PumpTest(unittest.IsolatedAsyncioTestCase):
    def test_legacy_and_current_curve(self):
        old = decode_curve(curve_data())
        self.assertEqual((old.virtual_base, old.quote_mint, old.creator), (1000, ZERO, ZERO))
        data = bytearray(curve_data().ljust(206, b'\x00'))
        data[83:115] = bytes(MINT)
        struct.pack_into('<Q', data, 166, 42)
        current = decode_curve(bytes(data))
        self.assertEqual((current.quote_mint, current.created_slot), (MINT, 42))
        with self.assertRaises(NativeMarketError):
            decode_curve(data[:-1])
        with self.assertRaises(NativeMarketError):
            decode_curve(data + b'\x01')

    def test_curve_quotes_use_separate_fee_rounding(self):
        curve = decode_curve(curve_data())
        fees = Fees(0, 100, 25)
        sell = quote_curve(curve, 'sell', 100, 100, fees)
        self.assertEqual((sell.amount_out, sell.minimum_out, sell.fee_quote_units), (88, 87, 2))
        buy = quote_curve(curve, 'buy', 100, 100, fees)
        self.assertEqual((buy.amount_out, buy.fee_quote_units), (88, 2))
        with self.assertRaises(NativeMarketError):
            quote_curve(curve, 'buy', 5000, 100, fees)
        with self.assertRaises(NativeMarketError):
            quote_curve(curve, 'sell', 5000, 100, fees)

    def test_fee_selection_uses_highest_eligible_threshold(self):
        data = fee_data((10, (0, 20, 30)), (100, (0, 15, 25)))
        self.assertEqual(fee_tier(data, 0), Fees(0, 20, 30))
        self.assertEqual(fee_tier(data, 99), Fees(0, 20, 30))
        self.assertEqual(fee_tier(data, 100), Fees(0, 15, 25))
        with self.assertRaises(NativeMarketError):
            fee_tier(fee_data((10, (0, 0, 0)), (9, (0, 0, 0))), 100)

    def test_pump_swap_golden_pda_and_price(self):
        self.assertEqual(str(canonical_pool_address(MINT)), 'GseMAnNDvntR5uFePZ51yZBXzNSn7GdFPkfHwfr6d77J')
        pool = decode_pool(pool_data())
        quote = quote_pool(pool, 'sell', 50_000, 100, 1_000_000, 2_000_000, Fees(30, 20, 0))
        self.assertEqual((quote.amount_out, quote.minimum_out), (94_761, 93_813))
        # Fees held in the quote vault do not increase effective reserves.
        v2_pool = decode_pool(pool_data(offset=-1000, accrued=1000))
        v2 = quote_pool(v2_pool, 'sell', 50_000, 100, 1_000_000, 2_001_000, Fees(30, 20, 0))
        self.assertEqual(quote, v2)
        boosted = decode_pool(pool_data(offset=1500, accrued=500))
        with self.assertRaises(NativeMarketError):
            quote_pool(boosted, 'sell', 1000, 0, 5, 550, Fees(0, 0, 0))

    async def test_complete_curve_resolves_canonical_pool_with_verified_vaults(self):
        pool = canonical_pool_address(MINT)
        fees = account(FEES_PROGRAM, fee_data((0, (30, 20, 40))))
        mint = account(TOKEN, mint_data())
        called = []

        async def rpc(method, params):
            self.assertEqual(method, 'getMultipleAccounts')
            called.append(params[1])
            if len(called) == 1:
                return {'context': {'slot': 1}, 'value': [
                    account(PUMP, curve_data(True)), mint, fees,
                    account(PUMP, GLOBAL_DISC + bytes(1096)),
                ]}
            return {'context': {'slot': 2}, 'value': [
                account(PUMP_SWAP, pool_data()),
                account(TOKEN, vault_data(MINT, pool, 1_000_000)),
                account(TOKEN, vault_data(WSOL, pool, 2_000_000)),
                fees, account(PUMP_SWAP, SWAP_GLOBAL_DISC + bytes(941)), mint,
            ]}

        quote = await quote_native(rpc, str(MINT), 'sell', 50_000, 100)
        self.assertEqual((quote.market, quote.amount_out, quote.slot), ('PumpSwap', 94_761, 2))
        self.assertEqual(called[1]['minContextSlot'], 1)

    async def test_unknown_token_2022_extensions_fall_back(self):
        mint = mint_data().ljust(165, b'\x00') + b'\x01' + struct.pack('<HH', 1, 0)

        async def rpc(method, params):
            return {'context': {'slot': 1}, 'value': [
                account(PUMP, curve_data()), account(TOKEN_2022, mint), None, None,
            ]}

        self.assertIsNone(await quote_native(rpc, str(MINT), 'sell', 100, 100))


    async def test_native_pump_v3_preserves_sell_quantity_and_minimum(self):
        payer = Pubkey.new_unique()
        recipient = Pubkey.new_unique()
        fees = account(FEES_PROGRAM, fee_data((0, (0, 100, 0))))
        global_data = bytearray(GLOBAL_DISC.ljust(1104, b'\x00'))
        global_data[741:773] = bytes(recipient)
        state = [(1, [account(PUMP, curve_data()), account(TOKEN, mint_data()),
                      fees, account(PUMP, global_data)]),
                 (2, [account(TOKEN, vault_data(MINT, payer, 100)),
                      account(ZERO, b'')])]

        async def rpc(method, params):
            slot, values = state.pop(0)
            return {'context': {'slot': slot}, 'value': values}

        build = await prepare_native_swap(rpc, str(MINT), str(payer), 'sell', 100, 100)
        self.assertIsNotNone(build)
        trade, close = build.instructions
        # Selling the whole balance closes the token account and returns its rent.
        self.assertEqual((close.program_id, close.data), (TOKEN, bytes([9])))
        self.assertEqual([(meta.pubkey, meta.is_signer, meta.is_writable) for meta in close.accounts],
                         [(associated_account(payer, MINT, TOKEN), False, True),
                          (payer, False, True), (payer, True, False)])
        self.assertEqual(trade.program_id, PUMP)
        self.assertEqual(len(trade.accounts), 17)
        self.assertEqual(trade.accounts[8].pubkey, payer)
        self.assertTrue(trade.accounts[8].is_signer)
        self.assertEqual(trade.accounts[13].pubkey, recipient)
        self.assertEqual(trade.data, bytes([28, 146, 222, 119, 38, 196, 105, 213]) +
                         struct.pack('<QQ', 100, 88))

    async def test_pump_buyback_recipient_owned_by_fee_program_is_accepted(self):
        # Observed on Mainnet: Global.buyback_fee_recipients are pfee-owned accounts.
        payer = Pubkey.new_unique()
        recipient = Pubkey.new_unique()
        global_data = bytearray(GLOBAL_DISC.ljust(1104, b'\x00'))
        global_data[741:773] = bytes(recipient)
        for owner, accepted in ((FEES_PROGRAM, True), (ZERO, True), (TOKEN, False)):
            with self.subTest(owner=owner):
                state = [(1, [account(PUMP, curve_data()), account(TOKEN, mint_data()),
                              account(FEES_PROGRAM, fee_data((0, (0, 100, 0)))), account(PUMP, global_data)]),
                         (2, [None, account(owner, b'\x00' * 208)])]

                async def rpc(method, params):
                    slot, values = state.pop(0)
                    return {'context': {'slot': slot}, 'value': values}

                build = await prepare_native_swap(rpc, str(MINT), str(payer), 'buy', 1_000, 100)
                self.assertEqual(build is not None, accepted)
                if build:
                    self.assertEqual(build.instructions[-1].accounts[13].pubkey, recipient)

    async def test_partial_sale_keeps_token_account_open(self):
        payer = Pubkey.new_unique()
        recipient = Pubkey.new_unique()
        global_data = bytearray(GLOBAL_DISC.ljust(1104, b'\x00'))
        global_data[741:773] = bytes(recipient)
        for held, close_empty, closes in ((101, True, False), (100, False, False), (100, True, True)):
            with self.subTest(held=held, close_empty=close_empty):
                state = [(1, [account(PUMP, curve_data()), account(TOKEN, mint_data()),
                              account(FEES_PROGRAM, fee_data((0, (0, 100, 0)))), account(PUMP, global_data)]),
                         (2, [account(TOKEN, vault_data(MINT, payer, held)), account(ZERO, b'')])]

                async def rpc(method, params):
                    slot, values = state.pop(0)
                    return {'context': {'slot': slot}, 'value': values}

                build = await prepare_native_swap(rpc, str(MINT), str(payer), 'sell', 100, 100,
                                                  close_empty=close_empty)
                self.assertEqual(len(build.instructions), 2 if closes else 1)

    async def test_native_pool_wraps_and_closes_only_new_wsol_account(self):
        payer = Pubkey.new_unique()
        recipient = Pubkey.new_unique()
        pool = canonical_pool_address(MINT)
        fees = account(FEES_PROGRAM, fee_data((0, (30, 20, 0))))
        mint = account(TOKEN, mint_data())
        global_data = bytearray(SWAP_GLOBAL_DISC.ljust(949, b'\x00'))
        global_data[643:675] = bytes(recipient)

        for existing in (False, True):
            with self.subTest(existing_wsol=existing):
                user_quote = account(TOKEN, vault_data(WSOL, payer, 456)) if existing else None
                state = [(1, [account(PUMP, curve_data(True)), mint, fees,
                              account(PUMP, GLOBAL_DISC + bytes(1096))]),
                         (2, [account(PUMP_SWAP, pool_data()),
                              account(TOKEN, vault_data(MINT, pool, 1_000_000)),
                              account(TOKEN, vault_data(WSOL, pool, 2_000_000)),
                              fees, account(PUMP_SWAP, global_data), mint]),
                         (3, [None, user_quote, account(TOKEN, vault_data(WSOL, recipient, 0))])]

                async def rpc(method, params):
                    slot, values = state.pop(0)
                    return {'context': {'slot': slot}, 'value': values}

                build = await prepare_native_swap(rpc, str(MINT), str(payer), 'buy', 50_000, 100)
                self.assertIsNotNone(build)
                expected = ([ASSOCIATED_TOKEN, ZERO, TOKEN, PUMP_SWAP] if existing else
                            [ASSOCIATED_TOKEN, ASSOCIATED_TOKEN, ZERO, TOKEN, PUMP_SWAP, TOKEN])
                self.assertEqual([ix.program_id for ix in build.instructions], expected)
                trade = next(ix for ix in build.instructions if ix.program_id == PUMP_SWAP)
                self.assertEqual(len(trade.accounts), 17)
                self.assertEqual(trade.accounts[14].pubkey, associated_account(recipient, WSOL, TOKEN))
                self.assertEqual(trade.data, bytes([194, 171, 28, 70, 104, 77, 91, 47]) +
                                 struct.pack('<QQ', 50_000, build.quote.minimum_out))
                if not existing:
                    self.assertEqual(build.instructions[1].data, b'\x00')
                    self.assertEqual(build.instructions[-1].data, b'\x09')
