import json
import unittest

from accounting import (
    COMPUTE_BUDGET,
    SYSTEM_PROGRAM,
    WRAPPED_SOL,
    allocation_lamports,
    mark_position,
    quote_fee_estimates,
    receipt_breakdown,
    wallet_metrics,
)
from telegram_reporter import format_event, fresh_valuation


def token(index, balance, mint="token", owner="owner"):
    return {"owner": owner, "mint": mint, "accountIndex": index, "uiTokenAmount": {"amount": str(balance)}}


class AccountingTests(unittest.TestCase):
    def setUp(self):
        self.result = {
            "transaction": {"message": {"instructions": [
                {"programId": COMPUTE_BUDGET, "data": "Fj2Eoy"},
                {"programId": COMPUTE_BUDGET, "data": "3i89pgQSHs6f"},
                {"programId": SYSTEM_PROGRAM, "parsed": {
                    "type": "transfer", "info": {
                        "source": "owner", "destination": "trusted-tip", "lamports": 15_000,
                    },
                }},
            ]}},
            "meta": {
                "err": None,
                "fee": 10_001,
                "preBalances": [1_000_000_000, 2_039_280, 4_039_280, 0],
                "postBalances": [995_000_000, 2_039_280, 3_039_280, 2_039_280],
                "preTokenBalances": [token(1, 150), token(2, 2_000_000, WRAPPED_SOL)],
                "postTokenBalances": [token(1, 150), token(2, 1_000_000, WRAPPED_SOL), token(3, 10)],
            },
        }

    def test_receipt_split_rounding_known_tip_and_owned_rent(self):
        split = receipt_breakdown(
            self.result, "owner", tip_accounts={"trusted-tip"}, quote_dex_fees={"token": 7},
        )
        self.assertEqual(split["network_fee_lamports"], 10_001)
        self.assertEqual(split["priority_fee_lamports"], 5_001)
        self.assertEqual(split["base_fee_lamports"], 5_000)
        self.assertEqual(split["tip_lamports"], 15_000)
        self.assertEqual(split["rent_delta_lamports"], 2_039_280)
        self.assertEqual(split["dex_fees_raw_by_mint"], {"token": 7})
        self.assertEqual(split["evidence"], {
            "network_fee_lamports": "verified",
            "base_fee_lamports": "inferred",
            "priority_fee_lamports": "inferred",
            "tip_lamports": "verified",
            "rent_delta_lamports": "inferred",
            "dex_fees_raw_by_mint": "inferred",
        })

    def test_implicit_cu_limit_and_unverified_transfer_are_unavailable(self):
        self.result["transaction"]["message"]["instructions"].pop(0)
        self.result["meta"]["postTokenBalances"][2].pop("owner")
        split = receipt_breakdown(self.result, "owner", tip_accounts={"unrelated"})
        for field in ("base_fee_lamports", "priority_fee_lamports", "tip_lamports",
                      "rent_delta_lamports", "dex_fees_raw_by_mint"):
            self.assertIsNone(split[field])
            self.assertEqual(split["evidence"][field], "unavailable")
        self.assertEqual(split["network_fee_lamports"], 10_001)

    def test_failed_execution_reports_network_fee_only_as_verified(self):
        self.result["meta"]["err"] = {"InstructionError": [2, "Custom"]}
        split = receipt_breakdown(
            self.result, "owner", tip_accounts={"trusted-tip"}, quote_dex_fees={"token": 50},
        )
        self.assertEqual(split["network_fee_lamports"], 10_001)
        self.assertEqual(split["priority_fee_lamports"], 5_001)
        self.assertIsNone(split["tip_lamports"])
        self.assertIsNone(split["rent_delta_lamports"])
        self.assertIsNone(split["dex_fees_raw_by_mint"])

    def test_quote_fee_estimates_do_not_sum_different_mints(self):
        quote = {"routePlan": [{"swapInfo": {"feeMint": mint, "feeAmount": amount}}
                               for mint, amount in [("A", "1"), ("B", "9"), ("A", "2")]]}
        self.assertEqual(quote_fee_estimates(quote), {"A": 3, "B": 9})
        quote["routePlan"][0]["swapInfo"].pop("feeAmount")
        self.assertIsNone(quote_fee_estimates(quote))

    def test_partial_cost_exhausts_integer_lamports_and_mark_freshness(self):
        first = allocation_lamports(10, 1, 3)
        second = allocation_lamports(10 - first, 1, 2)
        last = allocation_lamports(10 - first - second, 1, 1)
        self.assertEqual((first, second, last), (3, 3, 4))
        position = {"remaining": 1, "remaining_cost_lamports": last}
        position.update(mark_position(position, 3, 30))
        self.assertEqual(fresh_valuation(position, 30), -1)
        self.assertIsNone(fresh_valuation(position, 151))

    def test_wallet_metrics_separate_realized_and_estimated_result(self):
        events = [
            {"kind": "position", "source": "source", "side": "buy", "cash": -15},
            {"kind": "alert", "source": "source", "realized_delta_lamports": -1},
            {"kind": "position", "source": "source", "side": "sell", "remaining": 0, "cash": 4,
             "realized_delta_lamports": 5, "hold_seconds": 9},
        ]
        rows = wallet_metrics(events, [{"source": "source", "remaining": 3, "unrealized_pnl_lamports": -2}])
        row = rows["source"]
        self.assertEqual((row["buys"], row["closed"], row["wins"], row["open"]), (1, 1, 1, 1))
        self.assertEqual(row["realized_lamports"], 4)
        self.assertEqual(row["unrealized_lamports"], -2)
        self.assertEqual(row["max_realized_drawdown_lamports"], 1)

    def test_telegram_labels_unverified_inferred_and_verified_separately(self):
        split = receipt_breakdown(self.result, "owner", tip_accounts={"trusted-tip"})
        body = json.dumps({"kind": "receipt", "signature": "signature", "fee_breakdown": split})
        message = format_event("live", 1, body)
        self.assertIn("Frais réseau totaux : +0.000010001 SOL (vérifié)", message)
        self.assertIn("Part de priorité : +0.000005001 SOL (estimé)", message)
        self.assertIn("Frais DEX par mint (unités brutes) : indisponible", message)
        self.assertIn("https://solscan.io/tx/signature", message)
