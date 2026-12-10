import unittest,struct,asyncio
from execution import (DISC, SOL, ReceiptError, TransactionFailed, curve_sell,
                       first_ack, parse_receipt, validate_quote)
class Tests(unittest.IsolatedAsyncioTestCase):
    def test_curve(self):
        d=DISC+struct.pack('<5Q',1000,1000,500,500,1000)+b'\0'
        self.assertEqual(curve_sell(d,100,0),90)
        self.assertIsNone(curve_sell(d[:-1]+b'\1',100))
        self.assertIsNone(curve_sell(d+b'\0'*32+b'\0'*32,100))
    async def test_race(self):
        async def bad():return 'wrong'
        async def good():return 'sig'
        self.assertEqual(await first_ack([bad(),good()],'sig'),'sig')
    async def test_no_ack(self):
        async def bad():raise ValueError()
        with self.assertRaises(RuntimeError):await first_ack([bad()],'sig')
class ReceiptTests(unittest.TestCase):
    def make_receipt(self):
        def token(index, mint, amount):
            return {'accountIndex': index, 'mint': mint, 'owner': 'wallet',
                    'uiTokenAmount': {'amount': str(amount)}}
        return {
            'transaction': {'message': {'accountKeys': [
                {'pubkey': 'wallet', 'signer': True}, {'pubkey': 'token-account'},
                {'pubkey': 'wrapped-sol-account'},
            ]}, 'signatures': ['signature']},
            'meta': {
                'err': None, 'fee': 5000,
                'preBalances': [50000], 'postBalances': [45000],
                'preTokenBalances': [token(1, 'mint', 100), token(2, SOL, 10)],
                'postTokenBalances': [token(1, 'mint', 75), token(2, SOL, 2010)],
            },
        }

    def test_partial_sale_with_wrapped_sol_and_negative_net_cash(self):
        result = parse_receipt(self.make_receipt(), 'wallet', 'mint', 'sell', 30, 'signature')
        self.assertEqual((result.token_units, result.cash_lamports, result.fee_lamports),
                         (25, -3000, 5000))

    def test_rejects_receipt_for_wrong_signature_or_larger_sale(self):
        for amount, signature in [(25, 'different-signature'), (24, 'signature')]:
            with self.subTest(amount=amount, signature=signature), self.assertRaises(ReceiptError):
                parse_receipt(self.make_receipt(), 'wallet', 'mint', 'sell', amount, signature)

    def test_failed_trade_charges_chain_fee_and_no_tokens(self):
        receipt = self.make_receipt()
        receipt['meta']['err'] = {'InstructionError': [0, {'Custom': 123}]}
        with self.assertRaises(TransactionFailed) as ctx:
            parse_receipt(receipt, 'wallet', 'mint', 'sell', 30, 'signature')
        self.assertEqual(ctx.exception.fee_lamports, 5000)

    def test_rejects_quote_with_weaker_than_requested_slippage(self):
        quote = {'inputMint': 'mint', 'outputMint': SOL, 'inAmount': '123',
                 'outAmount': '10000', 'otherAmountThreshold': '9700',
                 'swapMode': 'ExactIn', 'slippageBps': 300, 'routePlan': [{}]}
        self.assertEqual(validate_quote(quote, 'mint', SOL, 123, 300), quote)
        quote['otherAmountThreshold'] = '9699'
        with self.assertRaises(ReceiptError):
            validate_quote(quote, 'mint', SOL, 123, 300)


if __name__ == '__main__':
    unittest.main()
