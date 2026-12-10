"""Read-only, integer-priced Pump and canonical PumpSwap market discovery.

Dialect and offsets: pump-fun/pump-public-docs at e244b35ba70864c029411e81ed1bbd4dee4d2926.
Quote reference: official @pump-fun/pump-sdk 4.3.1 and pump-swap-sdk 2.2.0.
"""

import base64
import binascii
import struct
from dataclasses import dataclass, replace

from solders.instruction import AccountMeta, Instruction
from solders.pubkey import Pubkey
from solders.system_program import TransferParams, transfer

from execution import DISC, SOL

PUMP = Pubkey.from_string('6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P')
PUMP_SWAP = Pubkey.from_string('pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA')
FEES_PROGRAM = Pubkey.from_string('pfeeUxB6jkeY1Hxd7CsFCAjcbHA9rWtchMGdZ6VojVZ')
TOKEN = Pubkey.from_string('TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA')
TOKEN_2022 = Pubkey.from_string('TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb')
ASSOCIATED_TOKEN = Pubkey.from_string('ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL')
WSOL = Pubkey.from_string(SOL)
ZERO = Pubkey.default()
POOL_DISC = bytes([241, 154, 109, 4, 17, 177, 109, 188])
FEES_DISC = bytes([143, 52, 146, 187, 219, 123, 76, 155])
GLOBAL_DISC = bytes([167, 232, 232, 177, 200, 108, 114, 127])
SWAP_GLOBAL_DISC = bytes([149, 8, 156, 202, 160, 252, 176, 217])
BPS = 10_000
U64_MAX = (1 << 64) - 1
FIXED_PUMP_SUPPLY = 1_000_000_000_000_000
CURVE_LAYOUTS = (49, 81, 82, 83, 115, 123, 124, 125, 133, 141, 142, 150,
                 158, 166, 174, 206)
POOL_LAYOUTS = (211, 243, 244, 245, 261, 269, 270, 271, 279, 287)


class NativeMarketError(ValueError):
    """The native route could not be verified against a supported market."""


def pda(program, *seeds):
    return Pubkey.find_program_address(list(seeds), program)[0]


def bonding_curve_address(mint):
    return pda(PUMP, b'bonding-curve', bytes(mint))


def pool_authority_address(mint):
    return pda(PUMP, b'pool-authority', bytes(mint))


def canonical_pool_address(mint, quote_mint=WSOL):
    return pda(PUMP_SWAP, b'pool', b'\x00\x00', bytes(pool_authority_address(mint)),
               bytes(mint), bytes(quote_mint))


def associated_account(owner, mint, token_program):
    return pda(ASSOCIATED_TOKEN, bytes(owner), bytes(token_program), bytes(mint))


def fee_address(program):
    return pda(FEES_PROGRAM, b'fee_config', bytes(program))


def _known_layout(data, discriminator, sizes):
    if data[:8] != discriminator:
        raise NativeMarketError('Incorrect account discriminator')
    if len(data) in sizes:
        return data.ljust(sizes[-1], b'\x00')
    if len(data) > sizes[-1] and not any(data[sizes[-1]:]):
        return data[:sizes[-1]]
    raise NativeMarketError('Unknown or truncated account layout')


def _bool(data, offset):
    if data[offset] not in (0, 1):
        raise NativeMarketError('Invalid account flag')
    return bool(data[offset])


def _u64(data, offset):
    return struct.unpack_from('<Q', data, offset)[0]


def _key(data, offset):
    return Pubkey.from_bytes(data[offset:offset + 32])


@dataclass(frozen=True)
class Curve:
    virtual_base: int
    virtual_quote: int
    real_base: int
    real_quote: int
    complete: bool
    creator: Pubkey
    mayhem: bool
    quote_mint: Pubkey
    creator_bps: int
    created_slot: int
    cashback: bool

    @property
    def migrated(self):
        return self.complete and not any(
            (self.virtual_base, self.virtual_quote, self.real_base, self.real_quote)
        )


@dataclass(frozen=True)
class Pool:
    bump: int
    index: int
    creator: Pubkey
    base_mint: Pubkey
    quote_mint: Pubkey
    base_vault: Pubkey
    quote_vault: Pubkey
    coin_creator: Pubkey
    mayhem: bool
    virtual_quote: int
    creator_bps: int
    accrued_fees: int
    cashback: bool


@dataclass(frozen=True)
class Fees:
    lp: int
    protocol: int
    creator: int

    def __post_init__(self):
        if any(type(n) is not int or n < 0 for n in self.rates) or sum(self.rates) >= BPS:
            raise NativeMarketError('Invalid fee rates')

    @property
    def rates(self):
        return (self.lp, self.protocol, self.creator)

    def amounts(self, quantity):
        return tuple((quantity * rate + BPS - 1) // BPS for rate in self.rates)


@dataclass(frozen=True)
class NativeQuote:
    market: str
    amount_in: int
    amount_out: int
    minimum_out: int
    fee_quote_units: int
    price_impact_bps: int
    quote_mint: str
    slot: int = 0
    base_token_program: Pubkey | None = None
    buyback_wallet: Pubkey | None = None
    cashback: bool = False


def decode_curve(data):
    data = _known_layout(data, DISC, CURVE_LAYOUTS)
    virtual_base, virtual_quote, real_base, real_quote = struct.unpack_from('<4Q', data, 8)
    if real_base > virtual_base or real_quote > virtual_quote:
        raise NativeMarketError('Invalid curve reserves')
    _bool(data, 82)
    _bool(data, 123)
    _bool(data, 124)
    return Curve(virtual_base, virtual_quote, real_base, real_quote, _bool(data, 48),
                 _key(data, 49), _bool(data, 81), _key(data, 83), _u64(data, 115),
                 _u64(data, 166), _bool(data, 82))


def decode_pool(data):
    data = _known_layout(data, POOL_DISC, POOL_LAYOUTS)
    _bool(data, 244)
    _bool(data, 269)
    _bool(data, 270)
    return Pool(data[8], struct.unpack_from('<H', data, 9)[0], _key(data, 11),
                _key(data, 43), _key(data, 75), _key(data, 139), _key(data, 171),
                _key(data, 211), _bool(data, 243),
                int.from_bytes(data[245:261], 'little', signed=True), _u64(data, 261),
                _u64(data, 271) + _u64(data, 279), _bool(data, 244))


def fee_tier(data, market_cap):
    # FeeConfig: discriminator, bump, admin, flat Fees, vector length, FeeTier[].
    if len(data) < 69 or data[:8] != FEES_DISC:
        raise NativeMarketError('Invalid fee account')
    count = struct.unpack_from('<I', data, 65)[0]
    if not 0 < count <= (len(data) - 69) // 40:
        raise NativeMarketError('Invalid fee tiers')
    chosen = None
    previous = -1
    for offset in range(69, 69 + count * 40, 40):
        threshold = int.from_bytes(data[offset:offset + 16], 'little')
        if threshold <= previous:
            raise NativeMarketError('Unsorted fee tiers')
        previous = threshold
        rates = Fees(*struct.unpack_from('<3Q', data, offset + 16))
        if chosen is None or market_cap >= threshold:
            chosen = rates
    return chosen


def _validate_amounts(amount, slippage):
    if type(amount) is not int or not 0 < amount <= U64_MAX:
        raise NativeMarketError('Invalid swap amount')
    if type(slippage) is not int or not 0 <= slippage < BPS:
        raise NativeMarketError('Invalid slippage')


def _new_quote(market, amount, output, fees, curve_input, reserve_in, slippage, mint, slot):
    minimum = output * (BPS - slippage) // BPS
    if not 0 < minimum <= output <= U64_MAX:
        raise NativeMarketError('Swap has no positive executable minimum')
    # Constant-product price impact from the gross curve, excluding fees.
    impact = curve_input * BPS // (reserve_in + curve_input)
    return NativeQuote(market, amount, output, minimum, fees, impact, str(mint), slot)


def _cost_parts(amount, fees):
    estimate = amount * BPS // (BPS + sum(fees.rates))
    fee = sum(fees.amounts(estimate))
    net_amount = min(estimate, amount - fee) - 1
    if net_amount <= 0:
        raise NativeMarketError('Amount does not cover fees and rounding')
    return net_amount, fee


def quote_curve(curve, side, amount, slippage, fees, slot=0):
    _validate_amounts(amount, slippage)
    if curve.complete or min(curve.virtual_base, curve.virtual_quote) <= 0 or fees.lp != 0:
        raise NativeMarketError('Curve is unavailable')
    mint = WSOL if curve.quote_mint == ZERO else curve.quote_mint
    if side == 'buy':
        net, fee = _cost_parts(amount, fees)
        output = net * curve.virtual_base // (curve.virtual_quote + net)
        if output > curve.real_base:
            raise NativeMarketError('Quote crosses the migration boundary')
        return _new_quote('Pump.fun', amount, output, fee, net, curve.virtual_quote,
                          slippage, mint, slot)
    if side == 'sell':
        gross = amount * curve.virtual_quote // (curve.virtual_base + amount)
        if gross > curve.real_quote:
            raise NativeMarketError('Insufficient real curve reserves')
        fee = sum(fees.amounts(gross))
        return _new_quote('Pump.fun', amount, gross - fee, fee, amount, curve.virtual_base,
                          slippage, mint, slot)
    raise NativeMarketError('Unsupported side')


def quote_pool(pool, side, amount, slippage, base_reserves, quote_reserves, fees, slot=0):
    _validate_amounts(amount, slippage)
    effective = quote_reserves + pool.virtual_quote
    real = quote_reserves - pool.accrued_fees
    if min(base_reserves, effective, real) <= 0:
        raise NativeMarketError('Pool has no available liquidity')
    if side == 'buy':
        net, fee = _cost_parts(amount, fees)
        output = net * base_reserves // (effective + net)
        return _new_quote('PumpSwap', amount, output, fee, net, effective,
                          slippage, pool.quote_mint, slot)
    if side == 'sell':
        gross = amount * effective // (base_reserves + amount)
        lp, protocol, creator = fees.amounts(gross)
        if gross - lp > real:
            raise NativeMarketError('Insufficient real pool reserves')
        fee = lp + protocol + creator
        return _new_quote('PumpSwap', amount, gross - fee, fee, amount, base_reserves,
                          slippage, pool.quote_mint, slot)
    raise NativeMarketError('Unsupported side')


def _bytes_for(account, owner):
    if account is None or account.get('owner') != str(owner) or account.get('executable'):
        raise NativeMarketError('Unexpected account owner or missing account')
    try:
        blob, encoding = account['data']
        if encoding != 'base64':
            raise NativeMarketError('Unexpected RPC account encoding')
        return base64.b64decode(blob, validate=True)
    except (binascii.Error, KeyError, TypeError) as error:
        raise NativeMarketError('Invalid RPC account bytes') from error


def _get_mint(account):
    program = Pubkey.from_string(account['owner'])
    if program not in (TOKEN, TOKEN_2022):
        raise NativeMarketError('Unsupported mint program')
    data = _bytes_for(account, program)
    if len(data) < 82 or data[45] != 1:
        raise NativeMarketError('Uninitialized mint')
    if len(data) != 82:
        if program != TOKEN_2022 or len(data) < 166 or data[165] != 1:
            raise NativeMarketError('Unsupported token layout')
        # The metadata extensions do not alter balance transfers.
        cursor = 166
        seen = set()
        while any(data[cursor:]):
            if len(data) - cursor < 4:
                raise NativeMarketError('Truncated mint extension')
            kind, length = struct.unpack_from('<HH', data, cursor)
            if kind not in (18, 19) or kind in seen or cursor + 4 + length > len(data):
                raise NativeMarketError('Unsupported mint extension')
            seen.add(kind)
            cursor += 4 + length
    return program, _u64(data, 36)


def _vault_amount(account, token_program, mint, pool):
    data = _bytes_for(account, token_program)
    if len(data) < 165 or _key(data, 0) != mint or _key(data, 32) != pool or data[108] != 1:
        raise NativeMarketError('Unexpected token vault')
    return _u64(data, 64)


async def _get_accounts(rpc, addresses, min_slot=None):
    config = {'encoding': 'base64', 'commitment': 'confirmed'}
    if min_slot is not None:
        config['minContextSlot'] = min_slot
    response = await rpc('getMultipleAccounts', [[str(address) for address in addresses], config])
    values = response['value']
    slot = response['context']['slot']
    if (len(values) != len(addresses) or type(slot) is not int or slot < 0 or
            min_slot is not None and slot < min_slot):
        raise NativeMarketError('Inconsistent RPC account response')
    return slot, values


def _global_flag(account, program, discriminator, offset):
    data = _bytes_for(account, program)
    if data[:8] != discriminator:
        raise NativeMarketError('Invalid global configuration')
    return data[offset] if len(data) > offset else 0


def _buyback_wallet(account, program, offset):
    data = _bytes_for(account, program)
    if len(data) >= offset + 8 * 32:
        for index in range(offset, offset + 8 * 32, 32):
            wallet = _key(data, index)
            if wallet != ZERO:
                return wallet
    return None


async def quote_native(rpc, mint, side, amount, slippage_bps):
    """Return a read-only SOL/WSOL quote or None for an unsupported route.

    A caller may use Jupiter when the canonical venue is unavailable.
    """
    try:
        mint = Pubkey.from_string(mint)
        curve_address = bonding_curve_address(mint)
        curve_global = pda(PUMP, b'global')
        slot, (curve_acc, mint_acc, fee_acc, global_acc) = await _get_accounts(
            rpc, (curve_address, mint, fee_address(PUMP), curve_global))
        if curve_acc is None or mint_acc is None:
            return None
        token_program, mint_supply = _get_mint(mint_acc)
        curve = decode_curve(_bytes_for(curve_acc, PUMP))
        if curve.quote_mint not in (ZERO, WSOL) or curve.created_slot >= slot:
            return None
        if not curve.complete:
            if curve.virtual_base == 0:
                return None
            supply = mint_supply if curve.mayhem else FIXED_PUMP_SUPPLY
            tier = fee_tier(_bytes_for(fee_acc, FEES_PROGRAM),
                            supply * curve.virtual_quote // curve.virtual_base)
            creator_gate = _global_flag(global_acc, PUMP, GLOBAL_DISC, 1045)
            if creator_gate not in (0, 1):
                return None
            creator = (curve.creator_bps if creator_gate and curve.creator_bps else tier.creator)
            result = quote_curve(curve, side, amount, slippage_bps,
                                 Fees(0, tier.protocol, creator if curve.creator != ZERO else 0), slot)
            return replace(result, base_token_program=token_program,
                           buyback_wallet=_buyback_wallet(global_acc, PUMP, 741),
                           cashback=curve.cashback)

        pool_address = canonical_pool_address(mint)
        base_vault = associated_account(pool_address, mint, token_program)
        quote_vault = associated_account(pool_address, WSOL, TOKEN)
        swap_global = pda(PUMP_SWAP, b'global_config')
        slot, (pool_acc, base_acc, quote_acc, fee_acc, global_acc, mint_acc) = await _get_accounts(
            rpc, (pool_address, base_vault, quote_vault, fee_address(PUMP_SWAP),
                  swap_global, mint), slot)
        pool = decode_pool(_bytes_for(pool_acc, PUMP_SWAP))
        if (pool.index != 0 or pool.creator != pool_authority_address(mint)
                or pool.base_mint != mint or pool.quote_mint != WSOL
                or pool.base_vault != base_vault or pool.quote_vault != quote_vault):
            return None
        current_program, mint_supply = _get_mint(mint_acc)
        if current_program != token_program:
            return None
        base = _vault_amount(base_acc, token_program, mint, pool_address)
        quote = _vault_amount(quote_acc, TOKEN, WSOL, pool_address)
        if min(base, quote + pool.virtual_quote) <= 0:
            return None
        # GlobalConfig uses bit 3 for buys and bit 4 for sells.
        disable_flags = _global_flag(global_acc, PUMP_SWAP, SWAP_GLOBAL_DISC, 56)
        if disable_flags & (8 if side == 'buy' else 16):
            return None
        supply = FIXED_PUMP_SUPPLY if pool.mayhem else mint_supply
        tier = fee_tier(_bytes_for(fee_acc, FEES_PROGRAM),
                        supply * (quote + pool.virtual_quote) // base)
        creator_gate = _global_flag(global_acc, PUMP_SWAP, SWAP_GLOBAL_DISC, 940)
        if creator_gate not in (0, 1):
            return None
        creator = pool.creator_bps if creator_gate and pool.creator_bps else tier.creator
        result = quote_pool(pool, side, amount, slippage_bps, base, quote,
                            Fees(tier.lp, tier.protocol, creator if pool.coin_creator != ZERO else 0), slot)
        return replace(result, base_token_program=token_program,
                       buyback_wallet=_buyback_wallet(global_acc, PUMP_SWAP, 643),
                       cashback=pool.cashback)
    except (NativeMarketError, KeyError, TypeError, ValueError, struct.error):
        return None


@dataclass(frozen=True)
class NativeSwap:
    quote: NativeQuote
    instructions: tuple[Instruction, ...]


def _create_ata(payer, mint, program, *, idempotent=True):
    return Instruction(ASSOCIATED_TOKEN, b'\x01' if idempotent else b'\x00', [
        AccountMeta(payer, True, True),
        AccountMeta(associated_account(payer, mint, program), False, True),
        AccountMeta(payer, False, False),
        AccountMeta(mint, False, False),
        AccountMeta(ZERO, False, False),
        AccountMeta(program, False, False),
    ])


def _close_account(account, owner, program):
    """CloseAccount (opcode 9) returns the account rent to the owner. Valid only
    for an empty account; the caller adds it when the sale spends the balance."""
    return Instruction(program, bytes([9]), [AccountMeta(account, False, True),
                                             AccountMeta(owner, False, True),
                                             AccountMeta(owner, True, False)])


def _token_instruction(opcode, accounts):
    return Instruction(TOKEN, bytes([opcode]),
                       [AccountMeta(address, signer, writable)
                        for address, signer, writable in accounts])


def _curve_instruction(quote, mint, user, side):
    base_program = quote.base_token_program
    curve = bonding_curve_address(mint)
    discriminator = (bytes([225, 247, 80, 30, 213, 179, 132, 136]) if side == 'buy'
                     else bytes([28, 146, 222, 119, 38, 196, 105, 213]))
    data = discriminator + struct.pack('<QQ', quote.amount_in, quote.minimum_out)
    if side == 'buy':
        # OptionBool false: the min output must not be bypassed.
        data += b'\x00'
    return Instruction(PUMP, data, [
        AccountMeta(pda(PUMP, b'global'), False, False),
        AccountMeta(mint, False, False),
        AccountMeta(WSOL, False, False),
        AccountMeta(base_program, False, False),
        AccountMeta(TOKEN, False, False),
        AccountMeta(curve, False, True),
        AccountMeta(associated_account(curve, mint, base_program), False, True),
        AccountMeta(associated_account(curve, WSOL, TOKEN), False, True),
        AccountMeta(user, True, True),
        AccountMeta(associated_account(user, mint, base_program), False, True),
        AccountMeta(associated_account(user, WSOL, TOKEN), False, True),
        AccountMeta(pda(PUMP, b'user_volume_accumulator', bytes(user)), False, True),
        AccountMeta(fee_address(PUMP), False, False),
        AccountMeta(quote.buyback_wallet, False, True),
        AccountMeta(ZERO, False, False),
        AccountMeta(pda(PUMP, b'__event_authority'), False, False),
        AccountMeta(PUMP, False, False),
    ])


def _pool_instruction(quote, mint, user, side):
    base_program = quote.base_token_program
    pool = canonical_pool_address(mint)
    discriminator = (bytes([194, 171, 28, 70, 104, 77, 91, 47]) if side == 'buy'
                     else bytes([93, 246, 130, 60, 231, 233, 64, 178]))
    return Instruction(PUMP_SWAP, discriminator + struct.pack('<QQ', quote.amount_in, quote.minimum_out), [
        AccountMeta(pool, False, True),
        AccountMeta(user, True, True),
        AccountMeta(pda(PUMP_SWAP, b'global_config'), False, False),
        AccountMeta(mint, False, False),
        AccountMeta(WSOL, False, False),
        AccountMeta(associated_account(user, mint, base_program), False, True),
        AccountMeta(associated_account(user, WSOL, TOKEN), False, True),
        AccountMeta(associated_account(pool, mint, base_program), False, True),
        AccountMeta(associated_account(pool, WSOL, TOKEN), False, True),
        AccountMeta(base_program, False, False),
        AccountMeta(TOKEN, False, False),
        AccountMeta(ZERO, False, False),
        AccountMeta(pda(PUMP_SWAP, b'user_volume_accumulator', bytes(user)), False, True),
        AccountMeta(fee_address(PUMP_SWAP), False, False),
        AccountMeta(associated_account(quote.buyback_wallet, WSOL, TOKEN), False, True),
        AccountMeta(pda(PUMP_SWAP, b'__event_authority'), False, False),
        AccountMeta(PUMP_SWAP, False, False),
    ])


async def prepare_native_swap(rpc, mint, user, side, amount, slippage_bps, *, close_empty=True):
    """Build unsigned exact-input instructions after verifying market and user accounts.

    With ``close_empty``, a sale of the entire token balance also closes the
    associated token account and returns its rent (about 0.002 SOL) to the user.

    This routine does not sign, simulate, or transmit a transaction. The caller
    owns reserve checks, transaction simulation and persistence-before-submit.
    """
    quote = await quote_native(rpc, mint, side, amount, slippage_bps)
    if quote is None or quote.cashback or quote.buyback_wallet is None:
        return None
    mint = Pubkey.from_string(mint)
    user = Pubkey.from_string(user)
    base_program = quote.base_token_program
    base_ata = associated_account(user, mint, base_program)
    try:
        if quote.market == 'Pump.fun':
            _, (base_account, recipient) = await _get_accounts(
                rpc, (base_ata, quote.buyback_wallet), quote.slot)
            # Global lists the buyback recipients. They are system wallets or
            # accounts of the Pump fees program, depending on the deployment.
            if (not recipient or recipient.get('executable')
                    or recipient.get('owner') not in (str(ZERO), str(FEES_PROGRAM))):
                return None
            instructions = []
            held = 0
            if base_account is None and side == 'buy':
                instructions.append(_create_ata(user, mint, base_program))
            elif (held := _vault_amount(base_account, base_program, mint, user)) < (amount if side == 'sell' else 0):
                return None
            instructions.append(_curve_instruction(quote, mint, user, side))
            if close_empty and side == 'sell' and held == amount:
                instructions.append(_close_account(base_ata, user, base_program))
            return NativeSwap(quote, tuple(instructions))

        quote_ata = associated_account(user, WSOL, TOKEN)
        buyback_ata = associated_account(quote.buyback_wallet, WSOL, TOKEN)
        _, (base_account, quote_account, recipient) = await _get_accounts(
            rpc, (base_ata, quote_ata, buyback_ata), quote.slot)
        _vault_amount(recipient, TOKEN, WSOL, quote.buyback_wallet)
        instructions = []
        held = 0
        if base_account is None and side == 'buy':
            instructions.append(_create_ata(user, mint, base_program))
        elif (held := _vault_amount(base_account, base_program, mint, user)) < (amount if side == 'sell' else 0):
            return None
        if quote_account is None:
            # Fails atomically if another actor creates this ATA after discovery.
            instructions.append(_create_ata(user, WSOL, TOKEN, idempotent=False))
        else:
            _vault_amount(quote_account, TOKEN, WSOL, user)
        if side == 'buy':
            instructions.append(transfer(TransferParams(from_pubkey=user, to_pubkey=quote_ata,
                                                        lamports=amount)))
            instructions.append(_token_instruction(17, [(quote_ata, False, True)]))
        instructions.append(_pool_instruction(quote, mint, user, side))
        if quote_account is None:
            instructions.append(_token_instruction(9, [(quote_ata, False, True),
                                                       (user, False, True),
                                                       (user, True, False)]))
        if close_empty and side == 'sell' and held == amount:
            instructions.append(_close_account(base_ata, user, base_program))
        return NativeSwap(quote, tuple(instructions))
    except (NativeMarketError, KeyError, TypeError, ValueError, struct.error):
        return None
