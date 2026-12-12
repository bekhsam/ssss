import pathlib, asyncio, os, time, json, sqlite3, base64, logging, fcntl, math
from decimal import Decimal
from collections import defaultdict
from fractions import Fraction
from weakref import WeakValueDictionary

import aiohttp
import orjson
from dotenv import load_dotenv
from solders.keypair import Keypair
from solders.transaction import VersionedTransaction
from solders.message import to_bytes_versioned
from solders.pubkey import Pubkey
from execution import LIVE_BUILD_ENABLED, MAX_TRANSACTION_VERSION, parse_receipt, transaction_params, TransactionFailed, validate_quote
from sender import TIP_ACCOUNTS, SenderConfig, compile_jupiter_message, compile_native_message, submit_transaction
from trade_safety import check_resale_quote, mint_policy, verify_total_token_inventory, verify_trade_simulation
from accounting import mark_position, quote_fee_estimates, receipt_breakdown
load_dotenv()
SOL='So11111111111111111111111111111111111111112'
logging.basicConfig(level=logging.INFO,format='%(asctime)s %(message)s')
log=logging.getLogger('sniper')
SETTLEMENT_COMMITMENT = os.getenv('SETTLEMENT_COMMITMENT', 'confirmed')
if SETTLEMENT_COMMITMENT not in ('confirmed', 'finalized'):
    raise ValueError('SETTLEMENT_COMMITMENT must be confirmed or finalized')
STABLE_QUOTE_MINTS = {
    'EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v',  # USDC
    'USD1ttGY1N17NEEHLmELoaybftRBUSErhqYiQzvEmuB',  # USD1
}

SWAP_PROGRAMS = {
    '6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P',  # Pump
    'pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA',  # PumpSwap
    'JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4',  # Jupiter v6
}

def signals(result, wallets):
    try:
        return swap_signals(result, wallets)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return []

def swap_signals(result, wallets):
    tx=result.get('transaction',{}); meta=tx.get('meta') or {}
    if meta.get('err') is not None: return []
    msg=tx.get('transaction',{}).get('message',{})
    instructions = list(msg.get('instructions', []))
    for group in meta.get('innerInstructions') or []:
        instructions.extend(group.get('instructions', []))
    if not any(instruction.get('programId') in SWAP_PROGRAMS for instruction in instructions):
        return []
    keys=msg.get('accountKeys',[]); out=[]
    for i,k in enumerate(keys):
        if not isinstance(k,dict) or not k.get('signer') or k.get('pubkey') not in wallets: continue
        w=k['pubkey']; delta=defaultdict(int)
        for field,sign in [('preTokenBalances',-1),('postTokenBalances',1)]:
            for b in meta.get(field,[]):
                if b.get('owner')==w: delta[b['mint']]+=sign*int(b['uiTokenAmount']['amount'])
        try: cash=meta['postBalances'][i]-meta['preBalances'][i]+(meta.get('fee',0) if i==0 else 0)+delta.pop(SOL,0)
        except (KeyError,IndexError): continue
        stable_deltas = [delta.pop(mint,0) for mint in STABLE_QUOTE_MINTS]
        stable_deltas = [balance for balance in stable_deltas if balance]
        if len(stable_deltas) > 1:
            continue
        if stable_deltas:
            cash = stable_deltas[0]
        changes=[(m,d) for m,d in delta.items() if d]
        if len(changes)!=1: continue
        m,d=changes[0]
        if d>0 and cash<0: out.append((w,m,'buy'))
        elif d<0 and cash>0: out.append((w,m,'sell'))
    return out

def decision(p, price, now, max_hold):
    from fractions import Fraction

    entry = (Fraction(p['cost_lamports'], p['initial'])
             if p.get('cost_lamports') else Fraction(str(p['entry'])))
    ratio = Fraction(str(price)) / entry
    peak = max(Fraction(p.get('peak_exact',str(p.get('peak',1)))),ratio)
    stage = p['stage']
    floor = (Fraction(4, 5), Fraction(1), Fraction(11, 10),
             max(Fraction(11, 10), peak * Fraction(22, 25)))[stage]
    stop = max(Fraction(p.get('stop_exact',str(p.get('stop',.8)))),floor)
    p['peak_exact'],p['stop_exact'] = str(peak),str(stop)
    p['peak'],p['stop'] = float(peak),float(stop)
    if ratio <= stop or now-p['opened'] >= max_hold:
        return p['remaining'],stage
    outstanding = p.get('tier_target', 0) - p.get('tier_filled', 0)
    if outstanding > 0:
        return min(p['remaining'], outstanding), stage + 1
    if stage < 3 and ratio >= (Fraction(6,5), Fraction(27,20), Fraction(8,5))[stage]:
        return min(p['remaining'],max(1,p['initial']*(20,30,30)[stage]//100)),stage+1
    return 0,stage


class SubscriptionRejected(RuntimeError):
    """The provider refused the subscription, e.g. a plan without Enhanced WebSockets."""


def candidate_logs(logs):
    """Cheap pre-filter for logsSubscribe notifications before fetching a transaction.

    A truncated log can hide the swap program, so it is still fetched.
    """
    if not isinstance(logs, list):
        return False
    for line in logs:
        if not isinstance(line, str):
            continue
        if line.startswith('Log truncated') or any(f'Program {program} invoke' in line for program in SWAP_PROGRAMS):
            return True
    return False


class MintLocks(WeakValueDictionary):
    def __getitem__(self, mint):
        lock = self.get(mint)
        if lock is None:
            lock = self[mint] = asyncio.Lock()
        return lock


class Bot:
    def __init__(self):
        self.mode=os.getenv('MODE','observe')
        if self.mode not in ('observe','paper','live'): raise ValueError('Invalid MODE')
        if self.mode == 'live' and (not LIVE_BUILD_ENABLED or os.getenv('LIVE_VALIDATION_ACK') != 'YES'):
            raise RuntimeError('Live locked: complete integration validation first')
        self.key=os.environ['HELIUS_API_KEY']; self.rpcurl=f'https://mainnet.helius-rpc.com/?api-key={self.key}'; self.wsurl=self.rpcurl.replace('https:','wss:')
        self.wallets=set(os.environ['WALLETS_TO_COPY'].split(',')); self.wallets={str(Pubkey.from_string(w.strip())) for w in self.wallets}
        self.kp=Keypair.from_base58_string(os.environ['WALLET_PRIVATE_KEY']) if self.mode=='live' else None
        self.me=str(self.kp.pubkey()) if self.kp else None
        if self.me in self.wallets: raise ValueError('Trading wallet cannot copy itself')
        self.tip = int(os.getenv('SENDER_TIP_LAMPORTS','5000'))
        self.sender = SenderConfig.from_url(os.getenv('SENDER_URL',''), self.tip) if os.getenv('SENDER_URL') else None
        self.amount = self.sol_setting('COPY_SOL', '0.05')
        self.reserve = self.sol_setting('RESERVE_SOL', '0.03')
        self.native_quotes = os.getenv('NATIVE_PAPER_QUOTES') == 'YES'
        # Paper fills pay the same per-transaction network costs as live orders:
        # base signature fee, configured priority fee and the Sender tip.
        self.paper_costs = os.getenv('PAPER_NETWORK_COSTS', 'YES') == 'YES'
        self.native_live = self.mode == 'live' and os.getenv('NATIVE_LIVE', 'YES') == 'YES'
        self.verify_full_inventory = self.mode == 'live'
        self.prebuy_resale = self.mode == 'live' and os.getenv('PREBUY_RESALE_CHECK','YES') == 'YES'
        self.max_resale_impact = int(os.getenv('MAX_RESALE_IMPACT_BPS','1500'))
        self.min_resale_value = int(os.getenv('MIN_RESALE_VALUE_BPS','5000'))
        self.overhead = int(os.getenv('MAX_SWAP_OVERHEAD_LAMPORTS','3000000'))
        self.laser_endpoint = os.getenv('LASERSTREAM_ENDPOINT', '')
        # enhanced: Helius transactionSubscribe (Business plan and above).
        # standard: one logsSubscribe per wallet, then getTransaction (all plans).
        # auto: enhanced, switching to standard when the provider refuses it.
        self.feed = os.getenv('SIGNAL_FEED', 'auto')
        if self.feed not in ('auto', 'enhanced', 'standard'):
            raise ValueError('SIGNAL_FEED must be auto, enhanced or standard')
        self.fetches = set()
        self.slippage = int(os.getenv('SLIPPAGE_BPS','300'))
        self.fee = int(os.getenv('PRIORITY_LAMPORTS','100000'))
        self.maxpos = int(os.getenv('MAX_POSITIONS','2'))
        self.hold = float(os.getenv('MAX_HOLD_SECONDS','600'))
        if not (self.amount>0 and 0<self.slippage<=2000 and 0<=self.fee<=1000000
                and 0<=self.tip<=10_000_000 and self.maxpos>0 and math.isfinite(self.hold) and self.hold>0
                and 5000 <= self.overhead <= 10_000_000 and 0 <= self.max_resale_impact <= 10_000
                and 0 <= self.min_resale_value <= 10_000):
            raise ValueError('Invalid trading limits')
        database = pathlib.Path(os.getenv('SNIPER_DB_PATH') or f'v7_{self.mode}.db').resolve()
        self.lockfile = open(database.with_suffix(database.suffix + '.lock'), 'a')
        try:
            fcntl.flock(self.lockfile,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BaseException:
            self.lockfile.close()
            raise
        self.db=sqlite3.connect(database, timeout=.2); self.db.execute('PRAGMA journal_mode=WAL'); self.db.execute('PRAGMA synchronous=FULL'); self.db.execute('CREATE TABLE IF NOT EXISTS positions(mint TEXT PRIMARY KEY, body TEXT)'); self.db.execute('CREATE TABLE IF NOT EXISTS seen(id TEXT PRIMARY KEY)'); self.db.execute('CREATE TABLE IF NOT EXISTS pending(sig TEXT PRIMARY KEY, body TEXT)'); self.db.commit()
        self.positions={m:json.loads(p) for m,p in self.db.execute('SELECT * FROM positions')}; self.lock=asyncio.Lock(); self.mint_locks=MintLocks(); self.tasks=set(); self.connected=False; self.inventory_mismatches=set(); self.monotonic_starts={}
        self.sell_backoff = {}
        self.signal_timings = {}
        self.buy_candidates = {}
        self.inventory_healthy = True
        self.inventory_surplus = set()
        self.blockhash_snapshot = None
        self.wallet_lockfile = None
        if self.me:
            state = pathlib.Path(os.getenv('XDG_STATE_HOME') or pathlib.Path.home()/'.local/state')/'sniper-v8'
            state.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.wallet_lockfile = open(state/f'{self.me}.lock','a')
            try:
                fcntl.flock(self.wallet_lockfile,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BaseException:
                self.wallet_lockfile.close()
                self.db.close()
                self.lockfile.close()
                raise
        self.db.execute('CREATE TABLE IF NOT EXISTS runtime_health(id INTEGER PRIMARY KEY CHECK(id=1), updated_at REAL NOT NULL, connected INTEGER NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS purchased(mint TEXT PRIMARY KEY)')
        self.db.execute('INSERT OR IGNORE INTO purchased SELECT mint FROM positions')
        self.db.execute('CREATE TABLE IF NOT EXISTS excluded(mint TEXT PRIMARY KEY)'); self.db.execute('CREATE TABLE IF NOT EXISTS cursors(wallet TEXT PRIMARY KEY, sig TEXT)'); self.db.commit()
        self.blocked=bool(self.db.execute('SELECT 1 FROM pending LIMIT 1').fetchone())
        self.db.execute('CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL, body TEXT)'); self.db.commit()
        self.db.execute('CREATE TABLE IF NOT EXISTS exit_intents(wallet TEXT, mint TEXT, PRIMARY KEY(wallet,mint))')
        self.db.execute('CREATE TABLE IF NOT EXISTS runtime_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS applied_controls(update_id INTEGER PRIMARY KEY, result TEXT NOT NULL)')
        original_mode = self.db.execute("SELECT value FROM runtime_settings WHERE key='mode'").fetchone()
        if original_mode and original_mode[0] != self.mode:
            raise ValueError('Database belongs to another mode')
        self.db.execute("INSERT OR IGNORE INTO runtime_settings VALUES ('mode', ?)", (self.mode,))
        if self.me:
            owner = self.db.execute("SELECT value FROM runtime_settings WHERE key='owner'").fetchone()
            if owner and owner[0] != self.me:
                raise ValueError('Database belongs to another wallet')
            self.db.execute("INSERT OR IGNORE INTO runtime_settings VALUES ('owner', ?)", (self.me,))
        self.db.commit()

    @staticmethod
    def sol_setting(name, default):
        lamports = Decimal(os.getenv(name, default)) * 10**9
        if not lamports.is_finite() or not 0 <= lamports < 2**64 or lamports != lamports.to_integral_value():
            raise ValueError(f'Invalid lamport value for {name}')
        return int(lamports)

    def close(self):
        self.db.close()
        if self.wallet_lockfile:
            self.wallet_lockfile.close()
        self.lockfile.close()

    def insert_event(self, **data):
        self.db.execute('INSERT INTO events(ts,body) VALUES (?,?)',(time.time(),json.dumps(data)))

    def event(self, **data):
        with self.db:
            self.insert_event(**data)

    def save(self, m, p):
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO positions VALUES (?,?)',(m,json.dumps(p)))
        self.positions[m] = p

    def wants_exit(self, wallet, mint):
        return bool(self.db.execute('SELECT 1 FROM exit_intents WHERE wallet=? AND mint=?', (wallet, mint)).fetchone())

    def request_exit(self, wallet, mint):
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO exit_intents VALUES (?,?)', (wallet, mint))

    def apply_fill(self, op, units, cash, fee=0, signature=None, opened=None, ack_ms=None, confirmed_ms=None, fee_breakdown=None, token_decimals=None):
        mint, side = op['mint'], op['side']
        realized_delta = None
        current = self.positions.get(mint)
        if side == 'buy':
            if units <= 0 or cash >= 0 or not op.get('source') or current:
                raise ValueError('Invalid buy settlement')
            position = dict(source=op['source'], initial=units, remaining=units, entry=-cash/units,
                            peak=1, stop=.8, stage=0, opened=opened or time.time(), cash=cash,
                            cost_lamports=-cash, remaining_cost_lamports=-cash, realized_pnl_lamports=0,
                            fee_lamports=fee, exit_requested=self.wants_exit(op['source'], mint))
        else:
            if not current or op.get('stage') is None or not 0 < units <= min(current['remaining'], op['amount']):
                raise ValueError('Invalid sell settlement')
            position = current.copy()
            for field in ('mark_lamports','mark_at','unrealized_pnl_lamports','liquidation_estimated'):
                position.pop(field, None)
            position['sold_units'] = position.get('sold_units', 0) + units
            position['sale_proceeds_lamports'] = position.get('sale_proceeds_lamports', 0) + cash
            prior_units = position['remaining']
            cost = position.get('remaining_cost_lamports')
            if cost is None and prior_units == position['initial']:
                cost = -position['cash']
                position['realized_pnl_lamports'] = 0
            position['remaining'] -= units
            position['cash'] += cash
            position['fee_lamports'] = position.get('fee_lamports', 0) + fee
            if cost is not None:
                allocated = cost * units // prior_units
                position['remaining_cost_lamports'] = cost - allocated
                realized_delta = cash - allocated
                position['realized_pnl_lamports'] += realized_delta
            if not position['remaining']:
                position['remaining_cost_lamports'] = 0
                position['realized_pnl_lamports'] = position['cash']
            stage = op['stage']
            if stage > position['stage']:
                position['tier_target'] = position.get('tier_target') or op['amount']
                position['tier_filled'] = position.get('tier_filled', 0) + units
                if position['tier_filled'] >= position['tier_target']:
                    position['stage'] = stage
                    position.pop('tier_target')
                    position.pop('tier_filled')
                    peak = Fraction(position.get('peak_exact',str(position['peak'])))
                    floor = (Fraction(4,5),Fraction(1),Fraction(11,10),max(Fraction(11,10),peak*Fraction(22,25)))[stage]
                    actual_stop = max(Fraction(position.get('stop_exact',str(position['stop']))),floor)
                    position['stop_exact'],position['stop'] = str(actual_stop),float(actual_stop)
        if token_decimals is not None:
            position['token_decimals'] = token_decimals
        with self.db:
            if signature:
                deleted = self.db.execute('DELETE FROM pending WHERE sig=?', (signature,))
                if not deleted.rowcount:
                    raise RuntimeError('Pending operation already settled')
            if side == 'buy':
                self.db.execute('INSERT INTO purchased VALUES (?)', (mint,))
            self.db.execute('INSERT OR REPLACE INTO positions VALUES (?,?)', (mint, json.dumps(position)))
            if signature:
                self.insert_event(kind='receipt', side=side, mint=mint, source=position['source'],
                                  signature=signature, fee_lamports=fee, delta=units if side=='buy' else -units,
                                  cash_lamports=cash, ack_ms=ack_ms, confirmed_ms=confirmed_ms, fee_breakdown=fee_breakdown, transport=op.get('transport','rpc'))
            self.insert_event(kind='position', side=side, mint=mint, signature=signature,
                              platform=op.get('platform', 'Jupiter'), reason=op.get('reason'), delta=units if side=='buy' else -units,
                              trade_cash_lamports=cash, trade_fee_lamports=fee, fee_breakdown=fee_breakdown,
                              price_units=units, price_lamports=abs(cash),
                              realized_delta_lamports=realized_delta, hold_seconds=max(0, time.time()-position['opened']),
                              **position)
        self.positions[mint] = position
        self.refresh_pending()

    def refresh_pending(self):
        self.blocked = bool(self.db.execute('SELECT 1 FROM pending LIMIT 1').fetchone())

    def pending_mint(self,m):
        return any(json.loads(b)['mint']==m for b, in self.db.execute('SELECT body FROM pending'))
    async def req(self,url,body=None,params=None,headers=None):
        async with self.http.request('POST' if body is not None else 'GET',url,json=body,params=params,headers=headers,allow_redirects=False) as r:
            if r.status!=200: raise RuntimeError(f'HTTP {r.status}')
            d=await r.json(loads=orjson.loads);
            if d.get('error'): raise RuntimeError('API error')
            return d
    async def rpc(self,m,p): return (await self.req(self.rpcurl,{'jsonrpc':'2.0','id':1,'method':m,'params':p}))['result']
    async def quote(self,a,b,n):
        if self.native_quotes and self.mode == 'paper':
            from pump_markets import quote_native
            side = 'buy' if a == SOL else 'sell'
            mint = b if side == 'buy' else a
            try:
                native = await quote_native(self.rpc, mint, side, n, self.slippage)
                if native and native.minimum_out > 0:
                    return {'outAmount':str(native.amount_out), 'otherAmountThreshold':str(native.minimum_out),
                            'platform':native.market}
            except Exception:
                log.warning('Native quote unavailable; using Jupiter')
        result = await self.req('https://api.jup.ag/swap/v1/quote',
                                params={'inputMint':a,'outputMint':b,'amount':str(n),'slippageBps':str(self.slippage),'instructionVersion':'V1'},
                                headers={'x-api-key':os.environ['JUP_API_KEY']})
        return validate_quote(result, a, b, n, self.slippage)
    async def submit(self,encoded,sig):
        return await submit_transaction(self.rpc,self.req,encoded,sig,self.sender)

    async def recent_blockhash(self):
        cached = self.blockhash_snapshot
        if cached and time.perf_counter()-cached[0] < 2:
            return cached[1]
        response = await self.rpc('getLatestBlockhash',[{'commitment':'confirmed'}])
        self.blockhash_snapshot = (time.perf_counter(), response['value'])
        return response['value']

    @staticmethod
    def native_quote(prepared):
        q = prepared.quote
        return {'outAmount':str(q.amount_out), 'otherAmountThreshold':str(q.minimum_out),
                'platform':q.market, 'priceImpactBps':q.price_impact_bps,
                'native_fee_estimate':{q.quote_mint:q.fee_quote_units}}

    async def build_trade(self, mint, side, amount, program, expected):
        quote_input, quote_output = (SOL,mint) if side == 'buy' else (mint,SOL)
        if self.native_live:
            from pump_markets import prepare_native_swap
            try:
                prepared = await prepare_native_swap(self.rpc,mint,self.me,side,amount,self.slippage)
                if prepared:
                    q = self.native_quote(prepared)
                    await self.check_reverse(mint, side, amount, q)
                    recent = await self.recent_blockhash()
                    message = compile_native_message(self.me, prepared.instructions, recent['blockhash'], self.fee, self.sender)
                    await verify_trade_simulation(self.rpc,message,self.me,mint,program,side,amount,
                                                  int(q['otherAmountThreshold']),expected,self.overhead,self.reserve)
                    return q, message, recent['lastValidBlockHeight']
            except (RuntimeError, ValueError, TimeoutError, aiohttp.ClientError) as error:
                log.info('Native route unavailable before signing error=%s',type(error).__name__)
        q = await self.quote(quote_input,quote_output,amount)
        await self.check_reverse(mint, side, amount, q)
        data = await self.req('https://api.jup.ag/swap/v1/swap', {
            'quoteResponse':q, 'userPublicKey':self.me, 'dynamicComputeUnitLimit':True,
            'prioritizationFeeLamports':self.fee}, headers={'x-api-key':os.environ['JUP_API_KEY']})
        expiry = data.get('lastValidBlockHeight')
        if type(expiry) is not int or expiry <= 0 or data.get('simulationError'):
            raise RuntimeError('Invalid swap response')
        raw = VersionedTransaction.from_bytes(base64.b64decode(data['swapTransaction'], validate=True))
        message = await compile_jupiter_message(self.rpc,raw.message,self.me,q,self.fee,self.sender)
        await verify_trade_simulation(self.rpc,message,self.me,mint,program,side,amount,
                                      int(q['otherAmountThreshold']),expected,self.overhead,self.reserve)
        return q,message,expiry

    async def check_reverse(self, mint, side, amount, quote):
        if side != 'buy' or not self.prebuy_resale:
            return
        from pump_markets import quote_native

        quantity = int(quote['otherAmountThreshold'])
        reverse = None
        if self.native_live:
            native = await quote_native(self.rpc,mint,'sell',quantity,self.slippage)
            if native:
                reverse = {'otherAmountThreshold':native.minimum_out,'priceImpactBps':native.price_impact_bps}
        if reverse is None:
            reverse = await self.quote(mint,SOL,quantity)
        check_resale_quote(reverse,amount,self.max_resale_impact,self.min_resale_value,
                           self.fee+(self.tip if self.sender else 0)+5000)

    def can_buy(self, source, mint, received):
        return (time.perf_counter()-received <= 5 and self.connected
                and self.inventory_healthy and not self.inventory_mismatches
                and not self.buy_paused() and not self.wants_exit(source,mint))

    async def trade(self, m, side, n, t, source=None, stage=None, reason=None):
        if side not in ('buy','sell') or self.mode == 'observe' or n <= 0 or self.pending_mint(m):
            return
        op = dict(mint=m, side=side, amount=n, source=source, stage=stage, reason=reason)
        if self.mode == 'paper':
            q = await self.quote(SOL if side=='buy' else m, m if side=='buy' else SOL, n)
            op['platform'] = q.get('platform','Jupiter')
            if side == 'buy' and not self.can_buy(source,m,t):
                return
            proceeds = int(q['outAmount'])
            costs = self.network_costs() if self.paper_costs else 0
            self.apply_fill(op, proceeds if side == 'buy' else n,
                            -n - costs if side == 'buy' else proceeds - costs, fee=costs)
            return
        if side == 'buy' and (not self.can_buy(source,m,t) or self.blocked
                              or self.db.execute('SELECT 1 FROM purchased WHERE mint=?',(m,)).fetchone()):
            return
        expected = 0 if side == 'buy' else self.positions[m]['remaining']
        program = await mint_policy(self.rpc,m,check_resale=side=='buy' and self.prebuy_resale)
        if self.verify_full_inventory:
            await verify_total_token_inventory(self.rpc,self.me,m,program,expected,allow_surplus=side=='sell')
        q,msg,expiry = await self.build_trade(m,side,n,program,expected)
        op['platform'] = q.get('platform','Jupiter')
        op['quote_dex_fees'] = q.get('native_fee_estimate') or quote_fee_estimates(q)
        if side == 'buy' and not self.can_buy(source,m,t):
            return
        build_ready = time.perf_counter()
        signed = VersionedTransaction.populate(msg,[self.kp.sign_message(to_bytes_versioned(msg))])
        if not all(signed.verify_with_results()):
            raise RuntimeError('Invalid local signature')
        signed_at = time.perf_counter()
        sig = str(signed.signatures[0])
        encoded = base64.b64encode(bytes(signed)).decode()
        op.update(last_valid_height=expiry, signed_transaction=encoded, requested_at=time.time())
        with self.db:
            self.db.execute('INSERT INTO pending VALUES (?,?)', (sig, json.dumps(op)))
            self.insert_event(kind='submit_intent',mint=m,side=side,signature=sig,source=source,platform=op['platform'],
                              transport='sender_or_rpc' if self.sender else 'rpc')
        self.monotonic_starts[sig] = t
        self.refresh_pending()
        sending_at = time.perf_counter()
        try:
            ack = await self.submit(encoded, sig)
        except Exception as error:
            self.event(kind='alert', mint=m, side=side, signature=sig, error=type(error).__name__, status='ack_uncertain')
            return
        accepted_at = time.perf_counter()
        ms = (accepted_at-t)*1000
        op['ack_ms'] = ms
        op['transport'] = ack.transport
        timing = {
            'build_ms': (build_ready-t)*1000,
            'sign_ms': (signed_at-build_ready)*1000,
            'submit_ms': (accepted_at-sending_at)*1000,
        }
        with self.db:
            self.db.execute('UPDATE pending SET body=? WHERE sig=?', (json.dumps(op), sig))
            self.insert_event(kind='ack', mint=m, side=side, source=source, signature=sig, ack_ms=ms, transport=ack.transport, platform=op['platform'], **self.signal_timings.get(t,{}), **timing)
        log.info('ACK %.1f ms signature=%s', ms, sig)

    def network_costs(self):
        """Per-transaction lamports beyond the swap: base fee, priority and tip."""
        return 5000 + self.fee + (self.tip if self.sender else 0)

    def buy_paused(self):
        return bool(self.db.execute("SELECT 1 FROM runtime_settings WHERE key='paused' AND value='1'").fetchone())

    async def handle(self, w, m, side, t):
        if side=='sell':
            self.request_exit(w, m)
        async with self.mint_locks[m]:
            if self.pending_mint(m):
                return
            if side=='sell':
                p = self.positions.get(m)
                if p and p['remaining'] and p['source']==w:
                    await self.exit(m,p['remaining'],p['stage'],t,reason='source_exit')
                return
            async with self.lock:
                if self.blocked or not self.can_buy(w,m,t):
                    return
                if (m in self.positions or self.db.execute('SELECT 1 FROM purchased WHERE mint=?',(m,)).fetchone()
                        or self.db.execute('SELECT 1 FROM excluded WHERE mint=?',(m,)).fetchone()):
                    return
                if sum(bool(p['remaining']) for p in self.positions.values())>=self.maxpos:
                    return
                if self.mode=='observe':
                    self.event(kind='signal', side=side, source=w, mint=m)
                    return
                if self.kp:
                    balance = (await self.rpc('getBalance',[self.me,{'commitment':'confirmed'}]))['value']
                    self.event(kind='balance', balance_lamports=balance, wallet=self.me)
                    if balance < self.amount+self.reserve+self.overhead:
                        return
                if self.blocked or not self.can_buy(w,m,t):
                    return
                await self.trade(m,'buy',self.amount,t,source=w)

    async def exit(self,m,n,stage,t,reason=None):
        if self.mode == 'observe' or not n or self.pending_mint(m) or m in self.inventory_mismatches:
            return
        p = self.positions[m]
        await self.trade(m,'sell',n,t,source=p['source'],stage=stage,reason=reason)
        self.sell_backoff.pop(m,None)

    async def monitor_position(self, mint):
        if self.mint_locks[mint].locked():
            return
        try:
            async with self.mint_locks[mint]:
                p = self.positions[mint]
                if (not p['remaining'] or self.pending_mint(mint) or mint in self.inventory_mismatches
                        or self.sell_backoff.get(mint,(0,0))[0] > time.monotonic()):
                    return
                now = time.time()
                if p.get('exit_requested') or self.wants_exit(p['source'], mint):
                    await self.exit(mint,p['remaining'],p['stage'],time.perf_counter(),reason='requested_exit')
                    return
                if now-p['opened'] >= self.hold:
                    await self.exit(mint,p['remaining'],p['stage'],time.perf_counter(),reason='timeout')
                    return
                if self.native_live:
                    from pump_markets import quote_native
                    try:
                        native = await quote_native(self.rpc,mint,'sell',p['remaining'],self.slippage)
                        q = {'otherAmountThreshold':native.minimum_out} if native else None
                    except (RuntimeError, ValueError, TimeoutError, aiohttp.ClientError):
                        q = None
                else:
                    q = None
                if q is None:
                    q = await self.quote(mint,SOL,p['remaining'])
                liquidation = max(0,int(q['otherAmountThreshold'])-self.network_costs())
                price = Fraction(liquidation,p['remaining'])
                updated = p.copy()
                units, stage = decision(updated,price,now,self.hold)
                if now-updated.get('mark_at',0) >= 30:
                    updated.update(mark_position(updated,liquidation,now))
                if updated != p:
                    self.save(mint,updated)
                if units:
                    reason = f'tp{stage}' if stage > p['stage'] else 'stop'
                    await self.exit(mint,units,stage,time.perf_counter(),reason=reason)
        except Exception as error:
            self.defer_sell(mint,error)

    def defer_sell(self, mint, error):
        _, old_count = self.sell_backoff.get(mint,(0,0))
        count = min(old_count+1, 6)
        retry = min(60,2**count)
        self.sell_backoff[mint] = (time.monotonic()+retry,count)
        self.event(kind='alert', mint=mint, side='sell', error=type(error).__name__,
                   status='urgent_exit_retry', retry_seconds=retry, blocked=self.blocked)

    async def monitor(self):
        active = {}
        try:
            while True:
                for mint, task in tuple(active.items()):
                    if task.done():
                        task.result()
                        del active[mint]
                for mint, position in self.positions.items():
                    if position['remaining'] and mint not in active:
                        active[mint] = asyncio.create_task(self.monitor_position(mint))
                await asyncio.sleep(1)
        finally:
            for task in active.values():
                task.cancel()
            await asyncio.gather(*active.values(),return_exceptions=True)

    async def safe_handle(self, wallet, mint, side, received):
        try:
            await self.handle(wallet,mint,side,received)
        except Exception as error:
            if side == 'sell':
                self.defer_sell(mint,error)
            else:
                self.event(kind='alert', source=wallet, mint=mint, side=side,
                           error=type(error).__name__, blocked=self.blocked)

    def ingest(self, result, watermark, received_perf, received_wall):
        signature = result.get('signature')
        if not isinstance(signature,str) or not signature or len(signature) > 128:
            return 0
        start = time.perf_counter()
        decoded = signals(result,self.wallets)
        decode_ms = (time.perf_counter()-start)*1000
        accepted = 0
        for wallet,mint,side in decoded:
            slot = result.get('slot')
            if side == 'buy' and (not self.connected or result.get('is_replay')
                                  or type(slot) is not int or slot <= watermark):
                continue
            if side == 'sell':
                position = self.positions.get(mint)
                # Record exits for open, pending, or presently building buys only.
                # A sale before following a mint should not veto future unrelated buys.
                tracked = (position and position['remaining'] and position['source'] == wallet)
                if tracked or self.pending_mint(mint) or (wallet,mint) in self.buy_candidates:
                    self.request_exit(wallet,mint)
                else:
                    continue
            if len(self.tasks) >= 100:
                continue
            key=f'{signature}:{wallet}:{mint}:{side}'
            with self.db:
                inserted = self.db.execute('INSERT OR IGNORE INTO seen VALUES (?)',(key,)).rowcount
            if not inserted:
                continue
            self.signal_timings[received_perf] = {
                'signal_received_at':received_wall, 'decode_ms':decode_ms,
                'filter_ms':(time.perf_counter()-start)*1000-decode_ms,
            }
            candidate = (wallet,mint) if side == 'buy' else None
            if candidate:
                self.buy_candidates[candidate] = self.buy_candidates.get(candidate,0)+1
            task = asyncio.create_task(self.safe_handle(wallet,mint,side,received_perf))
            self.tasks.add(task)
            def done(finished, received=received_perf, marker=candidate):
                self.tasks.discard(finished)
                self.signal_timings.pop(received,None)
                if marker is not None:
                    self.buy_candidates[marker] -= 1
                    if not self.buy_candidates[marker]:
                        del self.buy_candidates[marker]
                if not finished.cancelled() and finished.exception():
                    log.error('Signal worker failed: %s',type(finished.exception()).__name__)
            task.add_done_callback(done)
            accepted += 1
        return accepted

    async def establish_stream(self):
        await self.catchup()
        watermark = await self.rpc('getSlot',[{'commitment':'processed'}])
        if type(watermark) is not int:
            raise RuntimeError('Invalid startup slot')
        self.connected=True
        return watermark

    async def listen_websocket(self, duration=None):
        async with asyncio.timeout(duration):
            async with self.http.ws_connect(self.wsurl,heartbeat=30,max_msg_size=16*1024*1024) as ws:
                await ws.send_json({'jsonrpc':'2.0','id':1,'method':'transactionSubscribe','params':[
                    {'vote':False,'failed':False,'accountInclude':list(self.wallets)},
                    {'commitment':'processed','encoding':'jsonParsed','transactionDetails':'full','maxSupportedTransactionVersion':MAX_TRANSACTION_VERSION}]})
                ack=await asyncio.wait_for(ws.receive_json(),15)
                if 'result' not in ack:
                    raise SubscriptionRejected('Subscription rejected')
                watermark = await self.establish_stream()
                async for msg in ws:
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        continue
                    observed, wall = time.perf_counter(), time.time()
                    try:
                        result = orjson.loads(msg.data).get('params',{}).get('result',{})
                        if isinstance(result,dict):
                            self.ingest(result,watermark,observed,wall)
                    except (ValueError,TypeError,AttributeError):
                        log.warning('Malformed WebSocket signal')

    async def listen_standard(self, duration=None):
        """Standard Solana WebSocket feed available on every Helius plan.

        logsSubscribe accepts one address per subscription. Each notification at
        processed commitment carries the signature; the transaction is then read at
        confirmed commitment and goes through the same decoder as other feeds. The
        buy freshness limit still counts from the first notification.
        """
        async with asyncio.timeout(duration):
            async with self.http.ws_connect(self.wsurl,heartbeat=30,max_msg_size=16*1024*1024) as ws:
                wallets = sorted(self.wallets)
                for index, wallet in enumerate(wallets, 1):
                    await ws.send_json({'jsonrpc':'2.0','id':index,'method':'logsSubscribe',
                                        'params':[{'mentions':[wallet]},{'commitment':'processed'}]})
                subscriptions = {}
                while len(subscriptions) < len(wallets):
                    ack = await asyncio.wait_for(ws.receive_json(),15)
                    if type(ack.get('id')) is not int or not 1 <= ack['id'] <= len(wallets):
                        continue
                    if type(ack.get('result')) is not int:
                        raise SubscriptionRejected('logsSubscribe rejected')
                    subscriptions[ack['result']] = wallets[ack['id']-1]
                watermark = await self.establish_stream()
                async for msg in ws:
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        continue
                    observed, wall = time.perf_counter(), time.time()
                    try:
                        params = orjson.loads(msg.data).get('params',{})
                        if params.get('subscription') not in subscriptions:
                            continue
                        result = params.get('result',{})
                        value = result.get('value',{})
                        signature = value.get('signature')
                        if (value.get('err') is not None or not isinstance(signature,str)
                                or not candidate_logs(value.get('logs'))):
                            continue
                    except (ValueError,TypeError,AttributeError):
                        log.warning('Malformed WebSocket signal')
                        continue
                    if len(self.fetches) >= 200:
                        continue
                    task = asyncio.create_task(self.fetch_signal(signature, watermark, observed, wall))
                    self.fetches.add(task)
                    task.add_done_callback(self.fetches.discard)

    async def fetch_signal(self, signature, watermark, observed, wall, attempts=40, interval=.25):
        """Read a notified transaction once it is confirmed, then decode it."""
        try:
            for _ in range(attempts):
                transaction = await self.rpc('getTransaction',transaction_params(signature,'confirmed'))
                if transaction:
                    self.ingest({'signature':signature,'slot':transaction.get('slot'),'transaction':transaction},
                                watermark,observed,wall)
                    return
                await asyncio.sleep(interval)
            log.warning('Notified transaction not confirmed signature=%s', signature)
        except Exception as error:
            log.warning('Signal fetch failed signature=%s error=%s', signature, type(error).__name__)

    async def listen_feed(self, duration=None):
        if self.feed == 'standard':
            return await self.listen_standard(duration=duration)
        try:
            return await self.listen_websocket(duration=duration)
        except SubscriptionRejected:
            if self.feed != 'auto':
                raise
            # Plans below Business refuse transactionSubscribe. Switch for good.
            self.feed = 'standard'
            self.event(kind='status', status='standard_feed',
                       detail='transactionSubscribe refused; using logsSubscribe and getTransaction')
            log.warning('Enhanced WebSocket refused; switching to the standard feed')
            return await self.listen_standard(duration=duration)

    async def listen_laser(self):
        from laserstream import stream_transactions

        watermark = None
        async def ready():
            nonlocal watermark
            watermark = await self.establish_stream()

        async for result in stream_transactions(self.laser_endpoint,os.getenv('LASERSTREAM_API_KEY') or self.key,self.wallets,on_ready=ready):
            if watermark is not None:
                received = result.get('signal_received_at_monotonic',time.perf_counter())
                wall = time.time()-(time.perf_counter()-received)
                created = result.get('stream_created_at')
                if type(created) in (float,int) and wall-created > 5:
                    result['is_replay'] = True
                self.ingest(result,watermark,received,wall)

    async def listen(self):
        delay=1
        try:
            while True:
                started = time.monotonic()
                if self.laser_endpoint:
                    try:
                        await self.listen_laser()
                    except Exception as error:
                        self.event(kind='alert', error=type(error).__name__, status='laserstream_fallback')
                    finally:
                        self.connected=False
                try:
                    await self.listen_feed(duration=90 if self.laser_endpoint else None)
                except Exception as error:
                    log.warning('WebSocket interrupted: %s',type(error).__name__)
                finally:
                    self.connected=False
                # A connection that stayed healthy for a minute resets the backoff, so a
                # brief drop after a long session reconnects at once.
                if time.monotonic()-started >= 60:
                    delay = 1
                await asyncio.sleep(delay)
                delay=min(30,delay*2)
        finally:
            tasks = tuple(self.tasks) + tuple(self.fetches)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)

    async def inventory(self):
        if not self.me: return
        balances = defaultdict(int)
        for program in ('TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA','TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb'):
            r=await self.rpc('getTokenAccountsByOwner',[self.me,{'programId':program},{'encoding':'jsonParsed','commitment':'confirmed'}])
            for a in r['value']:
                info=a['account']['data']['parsed']['info']
                balances[info['mint']] += int(info['tokenAmount']['amount'])
        expected = {mint: position['remaining'] for mint, position in self.positions.items()}
        prior_mismatches = self.inventory_mismatches
        # Only missing tokens block trading. Anyone can send extra units of a held
        # mint to the wallet; treating that surplus as a mismatch would let a third
        # party freeze the exit of a position.
        self.inventory_mismatches = {
            mint for mint, units in expected.items() if not self.pending_mint(mint) and balances[mint] < units
        }
        surplus = {mint for mint, units in expected.items()
                   if not self.pending_mint(mint) and balances[mint] > units}
        prior_surplus = self.inventory_surplus
        self.inventory_surplus = surplus
        with self.db:
            for mint in surplus - prior_surplus:
                self.insert_event(kind='alert', mint=mint, error='Inventory surplus',
                                  expected=expected[mint], actual=balances[mint], blocked=False)
            for mint, units in balances.items():
                if units and mint not in expected and not self.pending_mint(mint):
                    self.db.execute('INSERT OR IGNORE INTO excluded VALUES (?)', (mint,))
            for mint in self.inventory_mismatches - prior_mismatches:
                self.insert_event(kind='alert', mint=mint, error='Inventory mismatch',
                                  expected=expected[mint], actual=balances[mint], blocked=True)
    def backup(self, database):
        root = pathlib.Path(os.getenv('BACKUP_DIR','backups'))
        root.mkdir(mode=0o700,parents=True,exist_ok=True)
        dest = root/f'{self.mode}.db'
        if dest.resolve() == pathlib.Path(database).resolve():
            raise ValueError('Backup destination overlaps trading database')
        import tempfile
        with tempfile.NamedTemporaryFile(dir=root, prefix=f'{self.mode}.', delete=False) as handle:
            tmp = pathlib.Path(handle.name)
        try:
            import contextlib
            with contextlib.closing(sqlite3.connect(database)) as source, contextlib.closing(sqlite3.connect(tmp)) as target:
                source.backup(target)
                if target.execute('PRAGMA quick_check').fetchone() != ('ok',):
                    raise RuntimeError('Backup integrity check failed')
            os.replace(tmp,dest)
        finally:
            tmp.unlink(missing_ok=True)

    async def backup_loop(self):
        database = self.db.execute('PRAGMA database_list').fetchone()[2]
        while True:
            try:
                await asyncio.to_thread(self.backup, database)
            except Exception:
                self.event(kind='alert', error='Backup failed')
            await asyncio.sleep(300)

    def discard_pending(self, signature, op, reason, fee=None, fee_breakdown=None):
        mint = op['mint']
        position = None
        current = self.positions.get(mint)
        if fee and op['side'] == 'sell' and current:
            position = current.copy()
            position['cash'] -= fee
            position['fee_lamports'] = position.get('fee_lamports', 0) + fee
            if 'realized_pnl_lamports' in position:
                position['realized_pnl_lamports'] -= fee
        with self.db:
            self.db.execute('DELETE FROM pending WHERE sig=?', (signature,))
            if position:
                self.db.execute('UPDATE positions SET body=? WHERE mint=?', (json.dumps(position),mint))
            self.insert_event(kind='alert', mint=mint, side=op['side'], source=op.get('source'),
                              signature=signature, error=reason, fee_lamports=fee, fee_breakdown=fee_breakdown,
                              realized_delta_lamports=-fee if fee else None)
        if position:
            self.positions[mint] = position
        self.refresh_pending()
        self.monotonic_starts.pop(signature, None)

    async def recover(self):
        for sig, body in self.db.execute('SELECT * FROM pending').fetchall():
            op = json.loads(body)
            mint = op['mint']
            if self.mint_locks[mint].locked():
                continue
            async with self.mint_locks[mint]:
                if not self.db.execute('SELECT 1 FROM pending WHERE sig=?',(sig,)).fetchone():
                    continue
                try:
                    # Confirmed (supermajority-voted) receipts settle about 13 s before
                    # finalization, so exits and stops apply while the move is happening.
                    # A rolled-back fill would surface as an inventory deficit, which
                    # blocks further trading on that mint.
                    r = await self.rpc('getTransaction',transaction_params(sig,SETTLEMENT_COMMITMENT))
                    if r is None:
                        height = op.get('last_valid_height')
                        if height is not None and await self.rpc('getBlockHeight',[{'commitment':'finalized'}])>height:
                            status=(await self.rpc('getSignatureStatuses',[[sig],{'searchTransactionHistory':True}]))['value'][0]
                            if status is None:
                                self.discard_pending(sig, op, 'Expired transaction without status')
                        continue
                    receipt = parse_receipt(r, self.me, mint, op['side'], op['amount'], signature=sig)
                    started = self.monotonic_starts.get(sig)
                    self.apply_fill(op, receipt.token_units, receipt.cash_lamports, receipt.fee_lamports,
                                    sig, r.get('blockTime'), op.get('ack_ms'),
                                    (time.perf_counter()-started)*1000 if started is not None else None,
                                    receipt_breakdown(r,self.me,tip_accounts=tuple(map(str,TIP_ACCOUNTS)),
                                                      quote_dex_fees=op.get('quote_dex_fees')),receipt.token_decimals)
                    self.monotonic_starts.pop(sig, None)
                except TransactionFailed as error:
                    self.discard_pending(sig, op, 'Finalized transaction failed', error.fee_lamports,
                                         receipt_breakdown(r,self.me,tip_accounts=tuple(map(str,TIP_ACCOUNTS))))
                except Exception as error:
                    log.warning('Recovery pending signature=%s error=%s', sig, type(error).__name__)

    async def recovery_loop(self):
        while True:
            if self.blocked:
                try:
                    await self.recover()
                except Exception: log.warning('Recovery pending')
            await asyncio.sleep(1 if self.blocked else 5)
    async def inventory_loop(self):
        while True:
            try:
                await self.inventory()
                self.inventory_healthy = True
            except Exception:
                self.inventory_healthy = False
                self.event(kind='alert', error='Inventory RPC unavailable')
            await asyncio.sleep(30)

    async def catchup(self):
        # Only exits are replayed. A cursor advances after all pages are processed.
        for wallet in self.wallets:
            cursor = self.db.execute('SELECT sig FROM cursors WHERE wallet=?',(wallet,)).fetchone()
            positions = {mint: position['opened'] for mint, position in self.positions.items()
                         if position['remaining'] and position['source'] == wallet}
            for body, in self.db.execute('SELECT body FROM pending'):
                operation = json.loads(body)
                if operation.get('source') == wallet and operation['side'] == 'buy':
                    opened = operation.get('requested_at')
                    if not cursor and opened is None:
                        raise RuntimeError('Missing source cursor and pending timestamp')
                    positions[operation['mint']] = opened or 0
            earliest = min(positions.values(), default=None)
            options = {'limit':1000, 'commitment':'confirmed'}
            newest = None
            found = False
            while True:
                history = await self.rpc('getSignaturesForAddress',[wallet,options.copy()])
                if not history:
                    break
                newest = newest or history[0]['signature']
                if earliest is None:
                    # No open or pending position from this wallet: no exit can be
                    # missed, so the cursor jumps to the newest signature.
                    found = True
                    break
                for item in history:
                    if cursor and item['signature'] == cursor[0]:
                        found = True
                        break
                    block_time = item.get('blockTime')
                    if not cursor and block_time is not None and block_time < int(earliest):
                        found = True
                        break
                    if item.get('err') or not positions:
                        continue
                    receipt = await self.rpc('getTransaction',transaction_params(item['signature'],'confirmed'))
                    if receipt is None:
                        raise RuntimeError('Missing historical transaction')
                    for owner,mint,side in signals({'transaction':receipt},{wallet}):
                        if side=='sell' and mint in positions and (block_time is None or block_time >= int(positions[mint])):
                            self.request_exit(owner,mint)
                if found:
                    break
                previous = options.get('before')
                options['before'] = history[-1]['signature']
                if previous == options['before']:
                    raise RuntimeError('Historical pagination stalled')
            if cursor and not found:
                raise RuntimeError('History gap: manual reconciliation required')
            if newest:
                with self.db:
                    self.db.execute('INSERT OR REPLACE INTO cursors VALUES (?,?)',(wallet,newest))

    def apply_command(self, update_id, command, requested_at):
        prior = self.db.execute('SELECT result FROM applied_controls WHERE update_id=?',(update_id,)).fetchone()
        if prior:
            return prior[0]
        with self.db:
            if command == 'sellall':
                if self.mode == 'observe' or not 0 <= time.time()-requested_at <= 120:
                    result = 'rejected'
                else:
                    self.db.execute("INSERT OR REPLACE INTO runtime_settings VALUES ('paused','1')")
                    for mint, position in self.positions.items():
                        if position['remaining']:
                            self.db.execute('INSERT OR IGNORE INTO exit_intents VALUES (?,?)',(position['source'],mint))
                    for body, in self.db.execute('SELECT body FROM pending'):
                        op = json.loads(body)
                        if op['side'] == 'buy' and op.get('source'):
                            self.db.execute('INSERT OR IGNORE INTO exit_intents VALUES (?,?)',(op['source'],op['mint']))
                    result = 'applied'
            else:
                self.db.execute("INSERT OR REPLACE INTO runtime_settings VALUES ('paused',?)",('1' if command == 'pause' else '0',))
                result = 'applied'
            self.db.execute('INSERT INTO applied_controls VALUES (?,?)',(update_id,result))
            self.insert_event(kind='control', command=command, status=result)
        return result

    async def controls_loop(self):
        path = pathlib.Path(os.getenv('SNIPER_CONTROLS_PATH') or f'controls_{self.mode}.db')
        while True:
            if path.is_file():
                try:
                    import contextlib
                    with contextlib.closing(sqlite3.connect(path,timeout=.1)) as controls:
                        for row, update_id, command, requested_at in controls.execute(
                            'SELECT id, update_id, command, requested_at FROM commands WHERE handled_at IS NULL ORDER BY id LIMIT 50'
                        ).fetchall():
                            if command not in ('pause','resume','sellall'):
                                continue
                            result = self.apply_command(update_id,command,requested_at)
                            with controls:
                                controls.execute('UPDATE commands SET handled_at=?, result=? WHERE id=?',(time.time(),result,row))
                except sqlite3.Error:
                    log.warning('Controls database unavailable')
            await asyncio.sleep(1)

    async def heartbeat(self):
        while True:
            with self.db:
                self.db.execute('INSERT OR REPLACE INTO runtime_health VALUES (1,?,?)',
                                (time.time(),int(self.connected)))
            await asyncio.sleep(10)

    async def keepalive(self):
        from urllib.parse import urlsplit, urlunsplit

        while True:
            try:
                if self.sender:
                    endpoint = urlsplit(self.sender.endpoint)
                    ping = urlunsplit((endpoint.scheme,endpoint.netloc,'/ping','',''))
                    async with self.http.get(ping) as response:
                        await response.read()
                if self.native_live:
                    await self.recent_blockhash()
            except (aiohttp.ClientError, OSError, RuntimeError, TimeoutError) as error:
                log.warning('Connection warmup unavailable: %s',type(error).__name__)
            await asyncio.sleep(2 if self.native_live else 30)

    async def run(self):
        if self.db.execute('PRAGMA quick_check').fetchone() != ('ok',):
            raise RuntimeError('Trading database integrity check failed')
        self.event(kind='status', mode=self.mode, wallets=sorted(self.wallets), blocked=self.blocked)
        log.info('MODE=%s wallets=%s blocked=%s',self.mode,len(self.wallets),self.blocked)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10),connector=aiohttp.TCPConnector(limit=32,ttl_dns_cache=300)) as self.http:
            await self.recover()
            try:
                await self.inventory()
            except Exception as error:
                self.inventory_healthy = False
                self.event(kind='alert',error=type(error).__name__,status='startup_inventory_unavailable')
            async with asyncio.TaskGroup() as group:
                for task in (self.listen, self.monitor, self.backup_loop, self.recovery_loop,
                             self.controls_loop, self.inventory_loop, self.heartbeat, self.keepalive):
                    group.create_task(task(),name=task.__name__)


async def main():
    bot = Bot()
    try:
        await bot.run()
    finally:
        bot.close()


if __name__=='__main__':
    try:
        import uvloop
        uvloop.run(main())
    except ImportError:
        asyncio.run(main())
