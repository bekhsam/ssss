import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from backtest import Pool, replay

WALLET = "11111111111111111111111111111112"
MINT = "11111111111111111111111111111113"
PUMP = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
PUMPSWAP = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"


def pool(ts, route=PUMP, sol=10_000_000_000, token=1_000_000_000, **fields):
    return dict(type="pool", ts=ts, route=route, mint=MINT, sol_reserve=sol,
                token_reserve=token, fee_bps=100, **fields)


def transaction(ts, buy=True, failed=False):
    pre_amount, post_amount = (0, 1000) if buy else (1000, 900)

    def balance(amount):
        return dict(accountIndex=1, owner=WALLET, mint=MINT,
                    uiTokenAmount=dict(amount=str(amount), decimals=6,
                                       uiAmountString=str(amount / 1_000_000)))

    parsed = {
        "transaction": {
            "message": {
                "accountKeys": [dict(pubkey=WALLET, signer=True, writable=True)],
                "instructions": [dict(programId=PUMP, accounts=[WALLET, MINT], data="5")],
            },
        },
        "meta": {
            "err": {"InstructionError": [0, "Custom"]} if failed else None,
            "fee": 5000,
            "preBalances": [1_000_000_000],
            "postBalances": [950_000_000 if buy else 1_020_000_000],
            "preTokenBalances": [balance(pre_amount)],
            "postTokenBalances": [balance(post_amount)],
        },
    }
    return dict(ts=ts, type="transaction", signature=f"fixture-{ts}", transaction=parsed)


class BacktestTests(unittest.TestCase):
    def setUp(self):
        self.config = dict(wallets=[WALLET], budget=1_000_000_000, amount=50_000_000,
                           network_fee=100_000, delay=1, slippage=300, max_hold=600)

    def test_constant_product_uses_fees_and_impact_and_real_reserves(self):
        market = Pool.from_event(pool(0))
        expected = 50_000_000 * 9900 * 1_000_000_000 // (10_000_000_000 * 10000 + 50_000_000 * 9900)
        self.assertEqual(market.quote("buy", 50_000_000), expected)
        market.token_reserve = expected - 1
        self.assertEqual(market.quote("buy", 50_000_000), 0)

    def test_partial_leader_sell_closes_position_after_migration(self):
        results = replay([pool(0), transaction(1), pool(5, PUMPSWAP, sol=11_000_000_000),
                          transaction(5, buy=False), dict(ts=7, type="clock")], self.config)
        buy, sale = results["fills"]
        self.assertEqual([buy["route"], sale["route"]], [PUMP, PUMPSWAP])
        self.assertEqual([buy["ts"], sale["ts"]], [2, 6])
        self.assertEqual(sale["input_units"], buy["output_units"])
        self.assertEqual(results["open_positions"], 0)
        self.assertEqual(results["realized_pnl_closed_lamports"],
                         sale["output_units"] - buy["input_units"] - 200_000)

    def test_slippage_prevents_delayed_buy_and_failed_source_is_excluded(self):
        results = replay([pool(0), transaction(1), pool(2, sol=15_000_000_000),
                          transaction(3, failed=True), dict(ts=5, type="clock")], self.config)
        self.assertEqual(results["failures"], {"slippage": 1})
        self.assertEqual(results["fills"], [])

    def test_reverted_sell_keeps_position_then_retries_on_restored_route(self):
        outage = dict(ts=4, type="outage", route=PUMP, until=8, reason="program_error")
        results = replay([pool(0), transaction(1), outage, transaction(4, buy=False),
                          dict(ts=8, type="clock"), dict(ts=10, type="clock")], self.config)
        self.assertEqual(results["failures"], {"program_error": 1})
        self.assertEqual(results["fills"][-1]["ts"], 9)
        self.assertEqual(results["cash_lamports"],
                         self.config["budget"] + results["realized_pnl_closed_lamports"])

    def test_signal_at_end_is_not_filled_beyond_history(self):
        results = replay([pool(0), transaction(1)], self.config)
        self.assertEqual(results["unexecuted_orders"], 1)
        self.assertEqual(results["fills"], [])
        self.assertIsNone(results["sharpe"])
        self.assertIsNone(results["profit_factor"])

    def test_out_of_sample_resets_positions_and_preserves_known_pool(self):
        events = [pool(0), transaction(1), dict(ts=3, type="clock"),
                  transaction(4), dict(ts=6, type="clock")]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.jsonl"
            path.write_text("".join(json.dumps(event) + "\n" for event in events))
            output = subprocess.check_output(
                [sys.executable, str(Path(__file__).with_name("backtest.py")), str(path),
                 "--wallet", WALLET, "--delay", "1", "--out-of-sample-at", "4"],
                text=True,
            )
        result = json.loads(output)
        self.assertEqual([fill["ts"] for fill in result["in_sample"]["fills"]], [2])
        self.assertEqual([fill["ts"] for fill in result["out_of_sample"]["fills"]], [5])

    def test_legacy_csv_still_available(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "price.csv"
            path.write_text("timestamp,price\n0,1\n9,0.5\n")
            output = subprocess.check_output(
                [sys.executable, str(Path(__file__).with_name("backtest.py")), str(path), "0.01"],
                text=True,
            )
        result = json.loads(output)
        self.assertEqual(result["remaining"], 0)
        self.assertGreater(result["drawdown"], .5)


if __name__ == "__main__":
    unittest.main()
