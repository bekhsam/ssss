"""One controlled, journaled Mainnet BUY/SELL cycle, or unsigned validation."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import time

import aiohttp
from solders.pubkey import Pubkey

from bot import Bot, SOL
from trade_safety import mint_policy

LIVE_ACK = 'I ACCEPT A REAL MAINNET BUY AND SELL'


async def wait_for_settlement(bot, mint, seconds=100):
    deadline = time.monotonic() + seconds
    while bot.pending_mint(mint) and time.monotonic() < deadline:
        await bot.recover()
        if bot.pending_mint(mint):
            await asyncio.sleep(.8)
    if bot.pending_mint(mint):
        raise RuntimeError('Order still uncertain. Preserve the journal and rerun recovery before submitting another order.')


def require_confirmation(live, *, read=input):
    if live and read(f'Type exactly "{LIVE_ACK}" to proceed: ') != LIVE_ACK:
        raise RuntimeError('Confirmation declined. No order was submitted.')


async def run(args):
    # The disposable simulation journal is a separate SQLite file and never signs.
    os.environ['MODE'] = 'live' if args.live else 'observe'
    os.environ['WALLETS_TO_COPY'] = '11111111111111111111111111111111'
    os.environ['SNIPER_DB_PATH'] = str(args.journal.resolve())
    os.environ['MAX_SWAP_OVERHEAD_LAMPORTS'] = str(args.overhead)
    if args.live and os.getenv('LIVE_VALIDATION_ACK') != 'YES':
        raise RuntimeError('Set LIVE_VALIDATION_ACK=YES on the VPS before using --live.')
    bot = Bot()
    try:
        if not args.live:
            bot.me = args.wallet
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as bot.http:
            if bot.db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
                raise RuntimeError('Smoke test journal failed integrity check.')
            prior = bot.positions.get(args.mint)
            unresolved = bot.pending_mint(args.mint)
            if args.live and (prior or unresolved):
                await wait_for_settlement(bot,args.mint)
                prior = bot.positions.get(args.mint)
                if not prior:
                    raise RuntimeError('No verified purchase receipt. Check the journal before retrying.')
                if not prior['remaining']:
                    return report(bot,args.mint)

            base = (await bot.rpc('getBalance',[bot.me,{'commitment':'confirmed'}]))['value']
            ceiling = 2*args.overhead + (0 if prior else args.lamports)
            print(f'Wallet {bot.me}\nMint {args.mint}\nAvailable {base} lamports\nMaximum new exposure {ceiling} lamports', flush=True)
            if base < ceiling + bot.reserve:
                raise RuntimeError('Insufficient wallet SOL for the selected amount, expenses, and reserve.')

            if prior:
                quantity = prior['remaining']
                await bot.build_trade(args.mint,'sell',quantity,
                                      await mint_policy(bot.rpc,args.mint,check_resale=False),quantity)
            else:
                program = await mint_policy(bot.rpc,args.mint,check_resale=True)
                bot.prebuy_resale = True
                bot.native_live = os.getenv('NATIVE_LIVE','YES') == 'YES'
                quote, _, _ = await bot.build_trade(args.mint,'buy',args.lamports,program,0)
                print(f'Unsigned buy simulation passed via {quote.get("platform","Jupiter")}. Reverse liquidity checked.', flush=True)
                if not args.live:
                    print('A full sell simulation requires the token already held in the selected wallet.', flush=True)
                    return {'mode':'unsigned', 'maximum_lamports':ceiling, 'buy_platform':quote.get('platform','Jupiter')}
            require_confirmation(args.live)
            bot.connected = True
            if not prior:
                await bot.trade(args.mint,'buy',args.lamports,time.perf_counter(),source='mainnet_smoke')
                await wait_for_settlement(bot,args.mint)
                prior = bot.positions.get(args.mint)
                if not prior or not prior['remaining']:
                    raise RuntimeError('No verified purchase receipt. Check the journal before retrying.')
            if not bot.wants_exit('mainnet_smoke',args.mint):
                bot.request_exit('mainnet_smoke',args.mint)
            await bot.exit(args.mint,prior['remaining'],prior['stage'],time.perf_counter(),reason='smoke_full_exit')
            await wait_for_settlement(bot,args.mint)
            final = report(bot,args.mint)
            if final.get('remaining') != 0:
                raise RuntimeError('Exit is unverified. Keep the journal and rerun using the same parameters to recover.')
            return final
    finally:
        bot.close()


def report(bot,mint):
    position = bot.positions.get(mint,{})
    events = [json.loads(body) for body, in bot.db.execute('SELECT body FROM events ORDER BY id')]
    return {
        'mode':'live', 'mint':mint, 'remaining':position.get('remaining'),
        'net_lamports':position.get('cash'), 'trading_fees_lamports':position.get('fee_lamports'),
        'events':[event for event in events if event.get('mint') == mint],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mint', required=True)
    parser.add_argument('--wallet', help='public wallet address required for unsigned mode')
    parser.add_argument('--lamports', required=True, type=int)
    parser.add_argument('--overhead', default=3_000_000, type=int, help='maximum overhead per leg, in lamports')
    parser.add_argument('--journal', type=Path)
    parser.add_argument('--live', action='store_true')
    args = parser.parse_args()
    args.journal = args.journal or Path('v8_smoke_live.db' if args.live else 'v8_smoke_unsigned.db')
    try:
        Pubkey.from_string(args.mint)
        if args.mint == SOL or not 1 <= args.lamports <= 50_000_000 or not 5_000 <= args.overhead <= 10_000_000:
            raise ValueError('Smoke test requires a specific mint and a maximum trade of 0.05 SOL.')
        if not args.live:
            Pubkey.from_string(args.wallet or '')
        elif args.wallet:
            raise ValueError('--wallet is for unsigned mode. Live uses the dedicated .env wallet.')
        result = asyncio.run(run(args))
        print(json.dumps(result,indent=2))
    except (ValueError, KeyError, RuntimeError, aiohttp.ClientError, OSError, EOFError) as error:
        # Keep provider URLs and credentials out of the report.
        detail = str(error) if type(error) is RuntimeError and not str(error).startswith(('HTTP','API')) else type(error).__name__
        parser.exit(2, f'Smoke test stopped: {detail}\n')


if __name__ == '__main__':
    main()
