"""Read-only Mainnet check of the native Pump.fun and PumpSwap routes.

The script finds tokens traded in recent public transactions, builds BUY and
full-balance SELL transactions with the bot's own code, and runs them through
the bot's pre-signature safety check (``verify_trade_simulation``) against the
live chain. It never loads a private key, never signs and never broadcasts:
simulateTransaction runs with ``sigVerify`` disabled for public wallets that
already traded the token.

    .venv/bin/python mainnet_simulation_check.py               # public RPC
    .venv/bin/python mainnet_simulation_check.py --helius      # HELIUS_API_KEY from .env

Exit status 0 means every market had at least one successful BUY and SELL.
"""
import argparse
import asyncio
import json
import os
import sys
import time

import aiohttp
from dotenv import load_dotenv

from bot import signals
from execution import transaction_params
from pump_markets import PUMP, PUMP_SWAP, prepare_native_swap
from sender import compile_native_message
from trade_safety import TradeSafetyError, associated, mint_policy, token_units, verify_trade_simulation

PUBLIC_RPC = 'https://api.mainnet-beta.solana.com'
MARKETS = {'Pump.fun': PUMP, 'PumpSwap': PUMP_SWAP}
FEE_BUDGET = 3_000_000
PRIORITY = 100_000


def make_rpc(http, url):
    async def rpc(method, params):
        for attempt in range(8):
            async with http.post(url, json={'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}) as reply:
                if reply.status == 429:
                    await asyncio.sleep(1.5 * (attempt + 1))
                    continue
                if reply.status != 200:
                    raise RuntimeError(f'{method} HTTP {reply.status}')
                payload = await reply.json(content_type=None)
                if 'error' in payload:
                    raise RuntimeError(f"{method} error {payload['error'].get('code')}")
                return payload['result']
        raise RuntimeError(f'{method} rate limited')
    return rpc


async def recent_trades(rpc, program, limit):
    """Return direct wallet trades (wallet, mint, side) from recent transactions."""
    trades = []
    for item in await rpc('getSignaturesForAddress', [str(program), {'limit': limit, 'commitment': 'confirmed'}]):
        if item.get('err'):
            continue
        result = await rpc('getTransaction', transaction_params(item['signature'], 'confirmed'))
        if not result:
            continue
        signers = {key['pubkey'] for key in result['transaction']['message']['accountKeys'] if key.get('signer')}
        trades.extend(signals({'transaction': result}, signers))
    return trades


async def holding(rpc, wallet, mint, program):
    account = associated(wallet, mint, program)
    value = (await rpc('getMultipleAccounts', [[account], {'encoding': 'base64', 'commitment': 'confirmed'}]))['value'][0]
    try:
        return token_units(value, mint, wallet, program)
    except TradeSafetyError:
        return 0


async def simulate(rpc, market, wallet, mint, side, amount, expected):
    program = await mint_policy(rpc, mint, check_resale=False)
    prepared = await prepare_native_swap(rpc, mint, wallet, side, amount, 300)
    if prepared is None or prepared.quote.market != market:
        return None
    blockhash = (await rpc('getLatestBlockhash', [{'commitment': 'confirmed'}]))['value']['blockhash']
    message = compile_native_message(wallet, prepared.instructions, blockhash, PRIORITY)
    row = {'market': market, 'side': side, 'mint': mint, 'wallet': wallet, 'amount': amount,
           'quoted_out': prepared.quote.amount_out, 'minimum_out': prepared.quote.minimum_out,
           'closes_token_account': side == 'sell' and len(prepared.instructions) > 1
           and prepared.instructions[-1].data == bytes([9])}
    try:
        check = await verify_trade_simulation(rpc, message, wallet, mint, program, side, amount,
                                              prepared.quote.minimum_out, expected, FEE_BUDGET, 0)
    except TradeSafetyError as error:
        return row | {'ok': False, 'error': str(error)}
    simulated_out = check.token_delta if side == 'buy' else check.sol_delta
    return row | {'ok': True, 'simulated_out': simulated_out, 'network_fee': check.fee_lamports}


async def run(args):
    url = PUBLIC_RPC
    if args.helius:
        load_dotenv()
        url = f"https://mainnet.helius-rpc.com/?api-key={os.environ['HELIUS_API_KEY']}"
    results = []
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20), trust_env=True) as http:
        rpc = make_rpc(http, url)
        for market, program in MARKETS.items():
            trades = await recent_trades(rpc, program, args.scan)
            buyers = list(dict.fromkeys((wallet, mint) for wallet, mint, side in trades if side == 'buy'))
            done = {'buy': 0, 'sell': 0}
            for index, (wallet, mint) in enumerate(buyers):
                if min(done.values()) >= args.samples:
                    break
                token_program = await mint_policy(rpc, mint, check_resale=False)
                held = await holding(rpc, wallet, mint, token_program)
                if held and done['sell'] < args.samples:
                    row = await simulate(rpc, market, wallet, mint, 'sell', held, held)
                    if row:
                        results.append(row)
                        done['sell'] += 1
                # A wallet that holds none of this mint buys it.
                other = next((w for w, m in buyers[index + 1:] + buyers[:index] if m != mint), None)
                if other and done['buy'] < args.samples and not await holding(rpc, other, mint, token_program):
                    balance = (await rpc('getBalance', [other, {'commitment': 'confirmed'}]))['value']
                    if balance > args.lamports + FEE_BUDGET + 3_000_000:
                        row = await simulate(rpc, market, other, mint, 'buy', args.lamports, 0)
                        if row:
                            results.append(row)
                            done['buy'] += 1
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--helius', action='store_true', help='use HELIUS_API_KEY instead of the public RPC')
    parser.add_argument('--samples', type=int, default=2, help='BUY and SELL cases per market')
    parser.add_argument('--scan', type=int, default=60, help='recent transactions read per program')
    parser.add_argument('--lamports', type=int, default=10_000_000, help='simulated BUY size')
    args = parser.parse_args()
    started = time.monotonic()
    results = asyncio.run(run(args))
    for row in results:
        print(json.dumps(row, sort_keys=True))
    passed = {(row['market'], row['side']) for row in results if row['ok']}
    complete = all((market, side) in passed for market in MARKETS for side in ('buy', 'sell'))
    failed = [row for row in results if not row['ok']]
    print(f'{len(results) - len(failed)}/{len(results)} simulations accepted in {time.monotonic() - started:.0f} s; '
          f'coverage {"complete" if complete else "incomplete"}: {sorted(passed)}', file=sys.stderr)
    return 0 if complete and not failed else 1


if __name__ == '__main__':
    raise SystemExit(main())
