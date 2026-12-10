"""Read-only, fail-closed checks for an exact-input SOL/token trade."""
import base64
from dataclasses import dataclass
from decimal import Decimal
import struct

from solders.message import to_bytes_versioned
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.transaction import VersionedTransaction

TOKEN = 'TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA'
TOKEN_2022 = 'TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb'
ASSOCIATED = Pubkey.from_string('ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL')
SOL = 'So11111111111111111111111111111111111111112'
SYSTEM_PROGRAM = '11111111111111111111111111111111'


class TradeSafetyError(RuntimeError):
    """The trade cannot meet a required safety check."""


def associated(owner, mint, program):
    seeds = [bytes(Pubkey.from_string(address)) for address in (owner, program, mint)]
    return str(Pubkey.find_program_address(seeds, ASSOCIATED)[0])


async def mint_policy(rpc, mint, *, check_resale):
    result = await rpc('getAccountInfo', [mint, {'encoding': 'jsonParsed', 'commitment': 'confirmed'}])
    try:
        account = result['value']
        program = account['owner']
        parsed = account['data']['parsed']
        info = parsed['info']
        if program not in (TOKEN, TOKEN_2022) or parsed['type'] != 'mint' or info['isInitialized'] is not True:
            raise TradeSafetyError('Unsupported token mint')
        if check_resale:
            if info['freezeAuthority'] is not None:
                raise TradeSafetyError('Token freeze authority is active')
            if program == TOKEN_2022:
                # Extensions affecting transfers are excluded until their economic/security
                # semantics can be simulated for the actual wallet and route.
                extensions = {entry['extension'] for entry in info.get('extensions', [])}
                if extensions - {'metadataPointer', 'tokenMetadata', 'immutableOwner'}:
                    raise TradeSafetyError('Token-2022 transfer policy is unsupported')
        return program
    except (KeyError, TypeError, ValueError) as error:
        raise TradeSafetyError('Mint metadata unavailable') from error


async def verify_total_token_inventory(rpc, owner, mint, program, expected, *, allow_surplus=False):
    """Check the wallet's holdings of a mint before an order.

    Buys stay strict. For sells, ``allow_surplus`` tolerates tokens that a third
    party sent to the wallet (anyone can transfer to an associated account or
    create a token account owned by the wallet). Only a deficit in the associated
    account, which the sale spends, blocks the exit.
    """
    account = associated(owner,mint,program)
    result = await rpc('getTokenAccountsByOwner',[
        owner,{'mint':mint},{'encoding':'jsonParsed','commitment':'confirmed'},
    ])
    units = 0
    managed = 0
    try:
        for record in result['value']:
            raw = record['account']
            info = raw['data']['parsed']['info']
            amount = int(info['tokenAmount']['amount'])
            if info['mint'] != mint or info['owner'] != owner or amount < 0:
                raise TradeSafetyError('Token inventory response invalid')
            if record['pubkey'] == account:
                if raw['owner'] != program or (amount and info['state'] != 'initialized'):
                    raise TradeSafetyError('Managed token account is frozen or unexpected')
                managed = amount
            elif amount and not allow_surplus:
                raise TradeSafetyError('Personal or frozen token inventory detected')
            units += amount
    except (KeyError,TypeError,ValueError) as error:
        raise TradeSafetyError('Token inventory response invalid') from error
    if (managed < expected) if allow_surplus else (units != expected):
        raise TradeSafetyError('Managed and total token quantities differ')
    return managed


def check_resale_quote(quote, buy_amount, max_impact_bps, minimum_value_bps, fee_budget):
    if 'priceImpactBps' in quote:
        impact = Decimal(str(quote['priceImpactBps']))
    else:
        impact = Decimal(str(quote['priceImpactPct'])) * 10_000
    if not impact.is_finite() or not 0 <= impact <= max_impact_bps:
        raise TradeSafetyError('Excessive estimated resale price impact')
    proceeds = int(quote['otherAmountThreshold']) - fee_budget
    if proceeds * 10_000 < buy_amount * minimum_value_bps:
        raise TradeSafetyError('Insufficient estimated resale liquidity')


def is_absent(account):
    """RPC simulations report closed or never-created accounts as an empty system
    account with zero lamports instead of null."""
    return account is None or (account.get('lamports') == 0 and account.get('owner') == SYSTEM_PROGRAM
                               and not base64.b64decode((account.get('data') or [''])[0] or ''))


def token_units(account, mint, owner, program):
    if is_absent(account):
        return 0
    try:
        raw = base64.b64decode(account['data'][0], validate=True)
        if (account['owner'] != program or len(raw) < 165
                or raw[:32] != bytes(Pubkey.from_string(mint))
                or raw[32:64] != bytes(Pubkey.from_string(owner))
                or raw[108] != 1):
            raise TradeSafetyError('Token account is frozen or unexpected')
        return struct.unpack_from('<Q', raw, 64)[0]
    except (KeyError, TypeError, ValueError) as error:
        raise TradeSafetyError('Token account cannot be decoded') from error


@dataclass(frozen=True)
class TradeCheck:
    token_delta: int
    sol_delta: int
    slot: int
    fee_lamports: int


async def verify_trade_simulation(rpc, message, owner, mint, program, side, requested,
                                  minimum_out, expected_tokens, overhead, reserve):
    """Check wallet/ATA state and simulate with an empty signature.
    
    The simulation is a snapshot, while the transaction's encoded minimum
    remains the execution limit when state changes.
    """
    base = associated(owner, mint, program)
    wrapped = associated(owner, SOL, TOKEN)
    addresses = [owner, base, wrapped]
    account_options = {'encoding': 'base64', 'commitment': 'confirmed'}
    before = await rpc('getMultipleAccounts', [addresses, account_options])
    try:
        wallet, base_before, wrap_before = before['value']
        slot = before['context']['slot']
        balance = wallet['lamports']
        initial_tokens = token_units(base_before, mint, owner, program)
        initial_wrapped = token_units(wrap_before, SOL, owner, TOKEN)
        if initial_tokens < expected_tokens or (side == 'buy' and initial_tokens != expected_tokens):
            raise TradeSafetyError('Managed and wallet token quantities differ')
        fee_result = await rpc('getFeeForMessage', [
            base64.b64encode(to_bytes_versioned(message)).decode(),
            {'commitment': 'confirmed', 'minContextSlot': slot},
        ])
        fee = fee_result['value']
        if type(fee) is not int or not 0 < fee <= overhead or balance < fee:
            raise TradeSafetyError('Network fee unavailable, over cap, or balance insufficient')
        tx = VersionedTransaction.populate(message, [Signature.default()])
        simulated = await rpc('simulateTransaction', [base64.b64encode(bytes(tx)).decode(), {
            'encoding': 'base64',
            'commitment': 'confirmed',
            'minContextSlot': slot,
            'sigVerify': False,
            'accounts': {'encoding': 'base64', 'addresses': addresses},
        }])
        simulation_slot = simulated['context']['slot']
        result = simulated['value']
        if result['err'] is not None or simulation_slot < slot:
            raise TradeSafetyError('Unsigned transaction simulation rejected')
        wallet_after, base_after, wrap_after = result['accounts']
        token_delta = token_units(base_after, mint, owner, program) - initial_tokens
        sol_delta = wallet_after['lamports'] - balance + token_units(wrap_after, SOL, owner, TOKEN) - initial_wrapped
        if side == 'buy':
            if (token_delta < minimum_out or not 0 < -sol_delta <= requested + overhead
                    or wallet_after['lamports'] < reserve):
                raise TradeSafetyError('Simulated buy violates spend, reserve, or token limit')
        elif token_delta != -requested or sol_delta < max(1,minimum_out - overhead):
            raise TradeSafetyError('Simulated sell violates input or minimum proceeds')
        return TradeCheck(token_delta, sol_delta, simulation_slot, fee)
    except (KeyError, TypeError, ValueError) as error:
        raise TradeSafetyError('Invalid response from trade simulation') from error
