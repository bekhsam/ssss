"""Offline replay of Solana leader transactions and historical pool snapshots."""

import argparse
import csv
import heapq
import json
import math
import statistics
from dataclasses import dataclass
from pathlib import Path

from bot import decision, signals

BPS = 10_000


@dataclass
class Pool:
    route: str
    token_reserve: int
    sol_reserve: int
    fee_bps: int
    virtual_token: int
    virtual_sol: int
    buy_enabled: bool
    sell_enabled: bool

    @classmethod
    def from_event(cls, event):
        token, sol = event["token_reserve"], event["sol_reserve"]
        virtual_token = event.get("virtual_token", token)
        virtual_sol = event.get("virtual_sol", sol)
        fee = event["fee_bps"]
        if any(type(n) is not int or n < 0 for n in (token, sol, virtual_token, virtual_sol, fee)):
            raise ValueError("Pool reserves and fees must be nonnegative integers")
        if not event["route"] or not virtual_token or not virtual_sol or fee >= BPS:
            raise ValueError("Invalid pool route, virtual reserves or fee")
        return cls(event["route"], token, sol, fee, virtual_token, virtual_sol,
                   event.get("buy_enabled", True), event.get("sell_enabled", True))

    def quote(self, side, amount):
        buy = side == "buy"
        enabled = self.buy_enabled if buy else self.sell_enabled
        if not enabled or amount <= 0:
            return 0
        reserve_in, reserve_out = ((self.virtual_sol, self.virtual_token) if buy
                                   else (self.virtual_token, self.virtual_sol))
        real_out = self.token_reserve if buy else self.sol_reserve
        effective_in = amount * (BPS - self.fee_bps)
        output = effective_in * reserve_out // (reserve_in * BPS + effective_in)
        return output if output <= real_out else 0

    def fill(self, side, amount, output):
        token_delta, sol_delta = (-output, amount) if side == "buy" else (amount, -output)
        self.token_reserve += token_delta
        self.sol_reserve += sol_delta
        self.virtual_token += token_delta
        self.virtual_sol += sol_delta


class Replay:
    def __init__(self, wallets, budget, amount, network_fee, delay, slippage, max_hold):
        if not wallets or min(budget, amount, max_hold) <= 0 or network_fee < 0 or delay < 0:
            raise ValueError("Wallets, budget, trade size and holding time are required")
        if not math.isfinite(delay) or not math.isfinite(max_hold) or not 0 <= slippage < BPS:
            raise ValueError("Slippage must be in [0, 10000)")
        self.wallets = set(wallets)
        self.cash = budget
        self.budget = budget
        self.amount = amount
        self.fee = network_fee
        self.delay = delay
        self.slippage = slippage
        self.max_hold = max_hold
        self.pools = {}
        self.positions = {}
        self.pending = {}
        self.jobs = []
        self.sequence = 0
        self.exits = set()
        self.seen = set()
        self.failures = {}
        self.outages = {}
        self.fills = []
        self.closed = []
        self.unallocated_fees = 0
        self.equity = {}

    def enqueue(self, ts, mint, side, wallet, amount, stage):
        if mint in self.pending:
            return
        pool = self.pools.get(mint)
        quote = pool.quote(side, amount) if pool else 0
        self.sequence += 1
        self.pending[mint] = self.sequence
        heapq.heappush(self.jobs, (ts + self.delay, side != "sell", self.sequence, mint, side,
                                  wallet, amount, stage, quote))

    def record_failure(self, reason):
        self.failures[reason] = self.failures.get(reason, 0) + 1

    def execute(self, ts, mint, side, wallet, amount, stage, quote):
        position = self.positions.get(mint)
        buying = side == "buy"
        if buying and (position or (wallet, mint) in self.exits):
            return
        if not buying and (not position or not position["remaining"]):
            return
        pool = self.pools.get(mint)
        if self.cash < self.fee + (amount if buying else 0):
            self.record_failure("insufficient_sol")
            return
        if not pool:
            self.record_failure("missing_route")
            return
        output = pool.quote(side, amount)
        if not output:
            self.record_failure("illiquid_or_disabled_route")
            return
        if quote and output * BPS < quote * (BPS - self.slippage):
            self.record_failure("slippage")
            return
        outage = self.outages.get(pool.route)
        if outage and ts < outage["until"]:
            reason = outage["reason"]
            if reason == "program_error":
                self.cash -= self.fee
                if buying:
                    self.unallocated_fees += self.fee
                else:
                    position["cash"] -= self.fee
            self.record_failure(reason)
            return
        pool.fill(side, amount, output)
        if buying:
            spent = amount + self.fee
            self.cash -= spent
            self.positions[mint] = dict(source=wallet, entry=spent / output, initial=output,
                                        remaining=output, stage=0, stop=.8, peak=1, opened=ts,
                                        cash=-spent)
        else:
            proceeds = output - self.fee
            self.cash += proceeds
            position["remaining"] -= amount
            position["stage"] = stage
            position["cash"] += proceeds
            if position["remaining"] == 0:
                self.closed.append(position["cash"])
        self.fills.append(dict(ts=ts, mint=mint, side=side, route=pool.route, source=wallet,
                               input_units=amount, output_units=output, network_fee=self.fee,
                               pool_fee_bps=pool.fee_bps))

    def mark(self, ts):
        value = self.cash
        for mint, position in self.positions.items():
            if position["remaining"] and mint in self.pools:
                value += max(0, self.pools[mint].quote("sell", position["remaining"]) - self.fee)
        self.equity[ts] = value

    def drain(self, horizon, inclusive=True):
        while self.jobs and (self.jobs[0][0] < horizon or inclusive and self.jobs[0][0] == horizon):
            ts, _, sequence, mint, side, wallet, amount, stage, quote = heapq.heappop(self.jobs)
            if self.pending.get(mint) != sequence:
                continue
            del self.pending[mint]
            self.execute(ts, mint, side, wallet, amount, stage, quote)
            self.mark(ts)

    def evaluate_exits(self, ts):
        for mint, position in self.positions.items():
            remaining = position["remaining"]
            if not remaining or mint in self.pending:
                continue
            wallet = position["source"]
            pool = self.pools.get(mint)
            if (wallet, mint) in self.exits or ts - position["opened"] >= self.max_hold:
                amount, stage = remaining, position["stage"]
            elif pool:
                price = max(0, pool.quote("sell", remaining) - self.fee) / remaining
                amount, stage = decision(position, price, ts, self.max_hold)
            else:
                continue
            if amount:
                self.enqueue(ts, mint, "sell", wallet, amount, stage)

    def process(self, ts, group):
        self.drain(ts, inclusive=False)
        for event in group:
            if event["type"] == "pool":
                self.pools[event["mint"]] = Pool.from_event(event)
            elif event["type"] == "outage":
                if event["reason"] not in ("program_error", "network_error", "expired"):
                    raise ValueError("Invalid outage reason")
                if not math.isfinite(event["until"]) or event["until"] <= ts:
                    raise ValueError("Outage end must be finite and after its start")
                self.outages[event["route"]] = event
        buys = []
        for event in group:
            if event["type"] == "transaction":
                signature = event["signature"]
                if signature in self.seen:
                    continue
                self.seen.add(signature)
                for wallet, mint, side in signals({"transaction": event["transaction"]}, self.wallets):
                    if side == "sell":
                        self.exits.add((wallet, mint))
                        if mint in self.positions:
                            self.pending.pop(mint, None)
                    else:
                        buys.append((wallet, mint))
            elif event["type"] not in ("pool", "clock", "outage"):
                raise ValueError(f"Unknown event type {event['type']!r}")
        self.evaluate_exits(ts)
        for wallet, mint in buys:
            if mint not in self.positions and (wallet, mint) not in self.exits:
                self.enqueue(ts, mint, "buy", wallet, self.amount, 0)
        self.drain(ts)
        self.mark(ts)

    def summary(self):
        values = [self.budget, *self.equity.values()]
        peak = self.budget
        drawdown = 0
        for value in values:
            peak = max(peak, value)
            drawdown = max(drawdown, (peak - value) / peak)
        day_end = {}
        for ts, value in self.equity.items():
            day_end[int(ts // 86400)] = value
        daily = []
        if day_end:
            prior = self.budget
            for day in range(min(day_end), max(day_end) + 1):
                value = day_end.get(day, prior)
                if prior > 0:
                    daily.append(value / prior - 1)
                prior = value
        deviation = statistics.stdev(daily) if len(daily) > 1 else 0
        downside = math.sqrt(statistics.mean(min(0, r) ** 2 for r in daily)) if len(daily) > 1 else 0
        wins = sum(r > 0 for r in self.closed)
        losses = -sum(min(0, r) for r in self.closed)
        return dict(equity_lamports=values[-1], cash_lamports=self.cash,
                    realized_pnl_closed_lamports=sum(self.closed),
                    unallocated_failed_buy_fees_lamports=self.unallocated_fees, drawdown=drawdown,
                    sharpe=math.sqrt(365) * statistics.mean(daily) / deviation if deviation else None,
                    sortino=math.sqrt(365) * statistics.mean(daily) / downside if downside else None,
                    win_rate=wins / len(self.closed) if self.closed else None,
                    profit_factor=sum(max(0, r) for r in self.closed) / losses if losses else None,
                    open_positions=sum(bool(p["remaining"]) for p in self.positions.values()),
                    failures=self.failures, unexecuted_orders=len(self.pending), fills=self.fills)


def replay(events, config):
    from itertools import groupby

    runner = Replay(**config)
    if any(not math.isfinite(event["ts"]) or event["ts"] < 0 for event in events):
        raise ValueError("Event timestamps must be nonnegative and finite")
    for ts, group in groupby(sorted(events, key=lambda event: event["ts"]), key=lambda event: event["ts"]):
        runner.process(ts, list(group))
    return runner.summary()


def legacy(path, fee):
    if not 0 <= fee < 1:
        raise ValueError("CSV fee must be in [0, 1)")
    with path.open() as stream:
        rows = [(float(row["timestamp"]), float(row["price"])) for row in csv.DictReader(stream)]
    if not rows or any(not math.isfinite(t) or not math.isfinite(p) or p <= 0 for t, p in rows):
        raise ValueError("CSV must contain finite timestamps and positive prices")
    rows.sort()
    opened, entry = rows[0]
    cost = 100000 * entry * (1 + fee)
    p = dict(entry=entry * (1 + fee), initial=100000, remaining=100000,
             stage=0, peak=1, stop=.8, opened=opened)
    cash = 0
    peak = cost
    drawdown = 0
    for timestamp, price in rows:
        net = price * (1 - fee)
        quantity, stage = decision(p, net, timestamp, 600)
        if quantity:
            cash += quantity * net
            p["remaining"] -= quantity
            p["stage"] = stage
        equity = cash + p["remaining"] * net
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
        if not p["remaining"]:
            break
    return dict(return_ratio=equity / cost - 1, drawdown=drawdown, remaining=p["remaining"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("fee", type=float, nargs="?", default=.01, help="legacy CSV fee rate")
    parser.add_argument("--wallet", action="append", default=[])
    parser.add_argument("--budget", type=int, default=1_000_000_000)
    parser.add_argument("--amount", type=int, default=50_000_000)
    parser.add_argument("--network-fee", type=int, default=105_000)
    parser.add_argument("--delay", type=float, default=.2)
    parser.add_argument("--slippage", type=int, default=300)
    parser.add_argument("--max-hold", type=float, default=600)
    parser.add_argument("--out-of-sample-at", type=float)
    args = parser.parse_args()
    if args.data.suffix.lower() == ".csv":
        result = legacy(args.data, args.fee)
    else:
        with args.data.open() as stream:
            events = [json.loads(line) for line in stream if line.strip()]
        config = dict(wallets=args.wallet, budget=args.budget, amount=args.amount,
                      network_fee=args.network_fee, delay=args.delay, slippage=args.slippage,
                      max_hold=args.max_hold)
        cutoff = args.out_of_sample_at
        if cutoff is None:
            result = replay(events, config)
        else:
            before = [e for e in events if e["ts"] < cutoff]
            after = [e for e in events if e["ts"] >= cutoff]
            if not before or not after:
                parser.error("out-of-sample cutoff must leave events in both windows")
            snapshots = {}
            outages = {}
            for event in sorted(before, key=lambda event: event["ts"]):
                if event["type"] == "pool":
                    snapshots[event["mint"]] = {**event, "ts": cutoff}
                elif event["type"] == "outage":
                    outages[event["route"]] = event
            active_outages = [{**event, "ts": cutoff} for event in outages.values() if event["until"] > cutoff]
            result = dict(in_sample=replay(before, config),
                          out_of_sample=replay([*snapshots.values(), *active_outages, *after], config))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
