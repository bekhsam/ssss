"""Simulate locally constructed Pump/PumpSwap instructions without signing."""
import argparse
import asyncio
import base64
import json
import os

import aiohttp
from dotenv import load_dotenv
from solders.hash import Hash
from solders.message import MessageV0
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.transaction import VersionedTransaction

from pump_markets import prepare_native_swap


def unsigned_message(user, instructions, blockhash):
    message = MessageV0.try_compile(Pubkey.from_string(user), list(instructions), [],
                                    Hash.from_string(blockhash))
    if message.header.num_required_signatures != 1:
        raise ValueError('Native instructions require an unexpected signer')
    unsigned = VersionedTransaction.populate(message, [Signature.default()])
    return base64.b64encode(bytes(unsigned)).decode('ascii')


async def preview(rpc, user, mint, side, amount, slippage):
    swap = await prepare_native_swap(rpc, mint, user, side, amount, slippage)
    if swap is None:
        raise ValueError('Native route or account layout not supported')
    blockhash = (await rpc('getLatestBlockhash', [{'commitment': 'confirmed'}]))['value']['blockhash']
    payload = unsigned_message(user, swap.instructions, blockhash)
    simulation = (await rpc('simulateTransaction', [payload, {
        'commitment': 'confirmed',
        'encoding': 'base64',
        'sigVerify': False,
    }]))['value']
    return {
        'market': swap.quote.market,
        'input_atomic_units': swap.quote.amount_in,
        'quoted_output_atomic_units': swap.quote.amount_out,
        'minimum_output_atomic_units': swap.quote.minimum_out,
        'price_impact_bps': swap.quote.price_impact_bps,
        'error': simulation.get('err'),
        'units_consumed': simulation.get('unitsConsumed'),
    }


async def run(args):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as client:
        async def rpc(method, params):
            async with client.post('https://mainnet.helius-rpc.com/',
                                   params={'api-key': os.environ['HELIUS_API_KEY']},
                                   json={'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}) as response:
                if response.status != 200:
                    raise RuntimeError(f'RPC HTTP {response.status}')
                result = await response.json()
                if 'error' in result:
                    raise RuntimeError('RPC did not accept simulation request')
                return result['result']

        return await preview(rpc, args.wallet, args.mint, args.side, args.amount, args.slippage_bps)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('wallet', help='public wallet address')
    parser.add_argument('mint')
    parser.add_argument('side', choices=('buy', 'sell'))
    parser.add_argument('amount', type=int, help='integer lamports for BUY or token units for SELL')
    parser.add_argument('--slippage-bps', type=int, default=300)
    args = parser.parse_args()
    load_dotenv()
    try:
        for address in (args.wallet, args.mint):
            Pubkey.from_string(address)
        if not 0 < args.amount < 2**64 or not 0 < args.slippage_bps <= 2000:
            raise ValueError('Invalid amount or slippage')
        result = asyncio.run(run(args))
    except (ValueError, KeyError, RuntimeError, aiohttp.ClientError, TimeoutError) as error:
        parser.exit(2, f'Simulation unavailable ({type(error).__name__})\n')
    print(json.dumps(result, indent=2))
    return int(result['error'] is not None)


if __name__ == '__main__':
    raise SystemExit(main())
