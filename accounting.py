"""Integer accounting for RPC receipts and separately labeled estimates."""

COMPUTE_BUDGET = "ComputeBudget111111111111111111111111111111"
SYSTEM_PROGRAM = "11111111111111111111111111111111"
WRAPPED_SOL = "So11111111111111111111111111111111111111112"
BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def unsigned(value):
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 20:
        value = int(value)
    return value if type(value) is int and 0 <= value < 2**64 else None


def quote_fee_estimates(quote):
    """Gather per-mint estimates when every quoted route leg exposes its fee."""
    if not isinstance(quote, dict):
        return None
    route = quote.get("routePlan")
    if not isinstance(route, list) or not route:
        return None
    fees = {}
    for leg in route:
        swap = leg.get("swapInfo") if isinstance(leg, dict) else None
        if not isinstance(swap, dict):
            return None
        mint = swap.get("feeMint")
        amount = unsigned(swap.get("feeAmount"))
        if not isinstance(mint, str) or not mint or amount is None:
            return None
        fees[mint] = fees.get(mint, 0) + amount
    return fees


def decode_budget(data):
    if not isinstance(data, str) or not 1 <= len(data) <= 16:
        return None
    result = 0
    for char in data:
        digit = BASE58.find(char)
        if digit < 0:
            return None
        result = result * 58 + digit
    zeros = len(data) - len(data.lstrip("1"))
    return bytes(zeros) + result.to_bytes((result.bit_length() + 7) // 8, "big")


def budget_value(instruction):
    parsed = instruction.get("parsed")
    if isinstance(parsed, dict):
        value = parsed.get("info")
        if not isinstance(value, dict):
            return None
        name = parsed.get("type")
        if name == "setComputeUnitLimit":
            return "limit", unsigned(value.get("units"))
        if name == "setComputeUnitPrice":
            return "price", unsigned(value.get("microLamports"))
        if name in {"requestHeapFrame", "setLoadedAccountsDataSizeLimit"}:
            return "other", 0
        return None
    data = decode_budget(instruction.get("data"))
    if not data:
        return None
    opcode, raw = data[0], data[1:]
    if opcode == 2 and len(raw) == 4:
        return "limit", int.from_bytes(raw, "little")
    if opcode == 3 and len(raw) == 8:
        return "price", int.from_bytes(raw, "little")
    if opcode in (1, 4) and len(raw) == 4:
        return "other", 0
    return None


def priority_estimate(message):
    """Use the requested CU limit and price, excluding implicit runtime defaults."""
    instructions = message.get("instructions")
    if not isinstance(instructions, list):
        return None
    config = message.get("transactionConfig")
    if config is not None:
        # SIMD-0385 version 1 messages carry the budget inline. priorityFee is the
        # total priority fee in lamports, and ComputeBudget instructions are not used.
        if not isinstance(config, dict):
            return None
        if any(isinstance(item, dict) and item.get("programId") == COMPUTE_BUDGET for item in instructions):
            return None
        fee = config.get("priorityFee")
        return 0 if fee is None else unsigned(fee)
    values = {}
    for instruction in instructions:
        if not isinstance(instruction, dict) or not instruction.get("programId"):
            return None
        if instruction["programId"] != COMPUTE_BUDGET:
            continue
        setting = budget_value(instruction)
        if setting is None:
            return None
        name, value = setting
        if name == "other":
            continue
        if value is None or name in values:
            return None
        values[name] = value
    price = values.get("price", 0)
    if not price:
        return 0
    limit = values.get("limit")
    if not limit or limit > 1_400_000:
        return None
    return (limit * price + 999_999) // 1_000_000


def verified_tip(meta, message, owner, tip_accounts):
    """Count only explicit parsed wallet transfers to trusted tip accounts."""
    if not tip_accounts:
        return None
    top = message.get("instructions")
    if not isinstance(top, list):
        return None
    instructions = list(top)
    inner = meta.get("innerInstructions")
    if inner is not None and not isinstance(inner, list):
        return None
    for group in inner or ():
        if not isinstance(group, dict) or not isinstance(group.get("instructions"), list):
            return None
        instructions.extend(group["instructions"])

    total = None
    for instruction in instructions:
        if not isinstance(instruction, dict) or instruction.get("programId") != SYSTEM_PROGRAM:
            continue
        parsed = instruction.get("parsed")
        if not isinstance(parsed, dict) or parsed.get("type") != "transfer":
            continue
        transfer = parsed.get("info")
        if not isinstance(transfer, dict) or transfer.get("source") != owner:
            continue
        destination = transfer.get("destination")
        if not isinstance(destination, str) or destination not in tip_accounts:
            continue
        value = unsigned(transfer.get("lamports"))
        if value is None:
            return None
        total = (total or 0) + value
    return total


def token_account_reserves(meta, owner, prefix):
    """Track apparent reserves of owned accounts, excluding native SOL backing."""
    entries = meta.get(f"{prefix}TokenBalances")
    balances = meta.get(f"{prefix}Balances")
    if not isinstance(entries, list) or not isinstance(balances, list):
        return None
    reserve = 0
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("owner"):
            return None
        if entry["owner"] != owner:
            continue
        index = unsigned(entry.get("accountIndex"))
        if index is None or index >= len(balances) or index in seen:
            return None
        seen.add(index)
        balance = unsigned(balances[index])
        if balance is None:
            return None
        if entry.get("mint") == WRAPPED_SOL:
            token = entry.get("uiTokenAmount")
            wrapped = unsigned(token.get("amount")) if isinstance(token, dict) else None
            if wrapped is None or balance < wrapped:
                return None
            balance -= wrapped
        reserve += balance
    return reserve


def receipt_breakdown(result, owner, *, tip_accounts=(), quote_dex_fees=None):
    """Decompose a receipt while keeping fees embedded in wallet cash out of PnL adjustments."""
    result = result if isinstance(result, dict) else {}
    meta = result.get("meta")
    meta = meta if isinstance(meta, dict) else {}
    transaction = result.get("transaction")
    message = transaction.get("message") if isinstance(transaction, dict) else {}
    message = message if isinstance(message, dict) else {}
    fee = unsigned(meta.get("fee"))
    priority = priority_estimate(message) if fee is not None else None
    if priority is not None and priority > fee:
        priority = None

    failed = meta.get("err") is not None
    tip = verified_tip(meta, message, owner, tip_accounts) if not failed else None
    before = token_account_reserves(meta, owner, "pre") if not failed else None
    after = token_account_reserves(meta, owner, "post") if before is not None else None
    reserves = after - before if after is not None else None
    dex = quote_dex_fees if not failed and isinstance(quote_dex_fees, dict) else None
    if dex is not None and (not dex or any(not isinstance(mint, str) or unsigned(amount) is None
                                           for mint, amount in dex.items())):
        dex = None

    breakdown = {
        "network_fee_lamports": fee,
        "base_fee_lamports": fee - priority if priority is not None else None,
        "priority_fee_lamports": priority,
        "tip_lamports": tip,
        "rent_delta_lamports": reserves,
        "dex_fees_raw_by_mint": {mint: unsigned(amount) for mint, amount in dex.items()} if dex else None,
    }
    known_evidence = {"network_fee_lamports": "verified", "tip_lamports": "verified"}
    breakdown["evidence"] = {
        field: known_evidence.get(field, "inferred") if value is not None else "unavailable"
        for field, value in breakdown.items()
    }
    return breakdown


def allocation_lamports(cost, sold, prior_units):
    """Allocate remaining cost in integer lamports and exhaust it on a full exit."""
    if any(type(value) is not int for value in (cost, sold, prior_units)):
        raise ValueError("Cost and quantities must be integer values")
    if cost < 0 or not 0 < sold <= prior_units:
        raise ValueError("Invalid sale allocation")
    return cost * sold // prior_units


def mark_position(position, liquidation_lamports, marked_at):
    cost = unsigned(position.get("remaining_cost_lamports"))
    if type(liquidation_lamports) is not int or not position.get("remaining"):
        raise ValueError("An open position and an integer liquidation estimate are required")
    return {
        "mark_lamports": liquidation_lamports,
        "mark_at": marked_at,
        "unrealized_pnl_lamports": liquidation_lamports - cost if cost is not None else None,
        "valuation_evidence": "inferred",
    }


def wallet_metrics(events, positions=()):
    """Report known trade results by source wallet without imputing missing receipts."""
    wallets = {}

    def metrics(source):
        if not isinstance(source, str) or not source:
            return None
        return wallets.setdefault(source, {
            "buys": 0, "sales": 0, "closed": 0, "known_closed": 0, "wins": 0,
            "losses": 0, "flat": 0, "realized_lamports": 0, "realized_samples": 0,
            "closed_gross_profit_lamports": 0, "closed_gross_loss_lamports": 0,
            "hold_seconds": 0, "hold_samples": 0, "spent_lamports": 0,
            "max_realized_drawdown_lamports": 0, "_peak": 0, "open": 0,
            "marks": 0, "unrealized_lamports": 0,
        })

    for event in events:
        kind = event.get("kind")
        if kind not in {"position", "alert"}:
            continue
        row = metrics(event.get("source"))
        if row is None:
            continue
        realized = event.get("realized_delta_lamports")
        if type(realized) is int:
            row["realized_lamports"] += realized
            row["realized_samples"] += 1
            row["_peak"] = max(row["_peak"], row["realized_lamports"])
            drawdown = row["_peak"] - row["realized_lamports"]
            row["max_realized_drawdown_lamports"] = max(row["max_realized_drawdown_lamports"], drawdown)
        if kind != "position":
            continue
        side = event.get("side")
        if side == "buy":
            row["buys"] += 1
            cash = event.get("trade_cash_lamports", event.get("cash"))
            if type(cash) is int and cash < 0:
                row["spent_lamports"] -= cash
        elif side == "sell":
            row["sales"] += 1
            if event.get("remaining") != 0:
                continue
            row["closed"] += 1
            pnl = event.get("realized_pnl_lamports", event.get("cash"))
            if type(pnl) is int:
                row["known_closed"] += 1
                outcome = "wins" if pnl > 0 else "losses" if pnl < 0 else "flat"
                row[outcome] += 1
                row["closed_gross_profit_lamports"] += max(0,pnl)
                row["closed_gross_loss_lamports"] += max(0,-pnl)
            held = event.get("hold_seconds")
            if type(held) in (int, float) and 0 <= held <= 315_576_000:
                row["hold_seconds"] += held
                row["hold_samples"] += 1
    for position in positions:
        remaining = position.get("remaining")
        if type(remaining) is not int or remaining <= 0:
            continue
        row = metrics(position.get("source"))
        if row is None:
            continue
        row["open"] += 1
        pnl = position.get("unrealized_pnl_lamports")
        if type(pnl) is int:
            row["unrealized_lamports"] += pnl
            row["marks"] += 1
    for row in wallets.values():
        del row["_peak"]
    return wallets
