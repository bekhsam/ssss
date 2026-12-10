"""Constrained Solana message assembly and Helius Sender SWQOS transport."""

import asyncio
import base64
import binascii
import struct
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlsplit

from solders.address_lookup_table_account import AddressLookupTable, AddressLookupTableAccount
from solders.compute_budget import ID as COMPUTE_BUDGET, set_compute_unit_limit, set_compute_unit_price
from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.message import MessageV0, to_bytes_versioned
from solders.pubkey import Pubkey
from solders.system_program import TransferParams, transfer

from pump_markets import ASSOCIATED_TOKEN, TOKEN, TOKEN_2022, WSOL, ZERO, associated_account

JUPITER = Pubkey.from_string('JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4')
JUPITER_EVENT = Pubkey.from_string('D8cy77BBepLMngZx6ZukaTff5hCt1HrWyKk3Hnd9oitf')
ALT_PROGRAM = Pubkey.from_string('AddressLookupTab1e1111111111111111111111111')
ROUTE = bytes([229, 23, 203, 151, 122, 227, 173, 42])
SHARED_ROUTE = bytes([193, 32, 155, 51, 65, 214, 156, 129])
# Jupiter official V6 IDL Swap enum: tags with fixed non-empty payloads.
SINGLE_BINARY_SWAP_FIELDS = frozenset((8, 12, 15, 16, 17, 18, 21, 23, 24, 27, 28,
                                       39, 58, 60, 61, 64, 85))
FIXED_SWAP_FIELD_SIZE = {29: 16, 33: 4, 41: 4, 42: 3, 43: 10, 44: 5, 45: 5,
                         71: 2, 81: 8, 82: 8}
U64_MAX = (1 << 64) - 1
MAX_CU = 1_400_000
SOLANA_PACKET_BYTES = 1232
NATIVE_CU_LIMIT = 400_000

# Helius Sender designated tip accounts (mainnet-beta, official documentation).
TIP_ACCOUNTS = tuple(map(Pubkey.from_string, [
    '4ACfpUFoaSD9bfPdeu6DBt89gB6ENTeHBXCAi87NhDEE',
    'D2L6yPZ2FmmmTKPgzaMKdhu6EWZcTpLy1Vhx8uvZe7NZ',
    '9bnz4RShgq1hAnLnZbP8kbgBg1kEmcJBYQq3gQbmnSta',
    '5VY91ws6B2hMmBFRsXkoAAdsPHBJwRfBht4DXox3xkwn',
    '2nyhqdwKcJZR2vcqCyrYsaPVdAnFoJjiksCXJ7hfEYgD',
    '2q5pghRs6arqVjRvT5gfgWfWcHWmw1ZuCzphgd5KfWGJ',
    'wyvPkWjVZz1M8fHQnMMCDTQDbkManefNNhweYk5WkcF',
    '3KCKozbAaF75qEU33jtzozcJ29yJuaLJTy2jFdzUY8bT',
    '4vieeGHPYPG2MmyPRcYjdiDmmhN3ww7hsFNap8pVN3Ey',
    '4TQLFNWK8AovT1gFvda5jfw2oJeRMKEmw7aH6MGBJ3or',
]))


# mainnet.helius-rpc.com/fast is the endpoint of the official Helius SDK.
# beta.helius-rpc.com remains accepted for existing configurations.
SENDER_HOSTS = frozenset(('mainnet.helius-rpc.com', 'beta.helius-rpc.com'))
SWQOS_MIN_TIP = 5_000
SENDER_MAX_MIN_TIP = 1_000_000
MAX_TIP = 10_000_000


class UnsafeMessage(ValueError):
    """Swap message could not be verified before signing."""


@dataclass(frozen=True)
class SenderConfig:
    endpoint: str = field(repr=False)
    tip_lamports: int

    def __post_init__(self):
        try:
            url = urlsplit(self.endpoint)
            query = parse_qsl(url.query, strict_parsing=True)
            params = dict(query)
        except (ValueError, TypeError):
            raise ValueError('Invalid Helius Sender URL') from None
        if (
            url.scheme != 'https' or url.netloc not in SENDER_HOSTS
            or url.path != '/fast' or url.fragment or len(params) != len(query)
            or not params.get('api-key', '').strip()
            or params.get('swqos_only', 'true') != 'true'
            or set(params) - {'api-key', 'swqos_only', 'mev-protect'}
            or ('mev-protect' in params and params['mev-protect'] != 'true')
        ):
            raise ValueError('Use the official HTTPS Helius Sender URL')
        # Official Helius SDK: SWQOS-only (swqos_only=true) requires 0.000005 SOL,
        # Sender Max (no swqos_only) requires 0.001 SOL.
        minimum = SWQOS_MIN_TIP if self.swqos_only else SENDER_MAX_MIN_TIP
        if type(self.tip_lamports) is not int or not minimum <= self.tip_lamports <= MAX_TIP:
            raise ValueError(f'Helius Sender tip must be {minimum}-{MAX_TIP} lamports for this tier')

    @property
    def swqos_only(self):
        return dict(parse_qsl(urlsplit(self.endpoint).query)).get('swqos_only') == 'true'

    @classmethod
    def from_url(cls, url, tip_lamports):
        return cls(url, tip_lamports) if url else None


@dataclass(frozen=True)
class SubmissionAck:
    signature: str
    transport: str


async def submit_transaction(rpc, request, encoded, signature, sender=None):
    """Race the same signed bytes. Any uncertain ACK requires reconciliation."""
    async def standard_rpc():
        result = await rpc('sendTransaction', [encoded, {
            'encoding': 'base64', 'skipPreflight': False,
            'preflightCommitment': 'confirmed', 'maxRetries': 2,
        }])
        return SubmissionAck(result, 'rpc')

    async def helius_sender():
        result = await request(sender.endpoint, {
            'jsonrpc': '2.0', 'id': 1, 'method': 'sendTransaction',
            'params': [encoded, {'encoding': 'base64', 'skipPreflight': True, 'maxRetries': 0}],
        })
        return SubmissionAck(result['result'], 'sender')

    tasks = [asyncio.create_task(standard_rpc())]
    if sender is not None:
        tasks.append(asyncio.create_task(helius_sender()))
    try:
        for response in asyncio.as_completed(tasks):
            try:
                ack = await response
            except Exception:
                continue
            if ack.signature == signature:
                return ack
        raise RuntimeError('No matching transaction ACK; reconcile signature')
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _tip_instruction(owner, sender):
    recipient = TIP_ACCOUNTS[int.from_bytes(bytes(owner)[:2], 'little') % len(TIP_ACCOUNTS)]
    return transfer(TransferParams(from_pubkey=owner, to_pubkey=recipient,
                                   lamports=sender.tip_lamports))


def compile_native_message(user, instructions, blockhash, priority_lamports, sender=None):
    """Compile the unsigned locally-built route inside its priority fee limit."""
    owner = Pubkey.from_string(user)
    if type(priority_lamports) is not int or not 0 <= priority_lamports <= U64_MAX:
        raise UnsafeMessage('Invalid native priority fee')
    price = priority_lamports * 1_000_000 // NATIVE_CU_LIMIT
    if price > U64_MAX or (sender is not None and price == 0):
        raise UnsafeMessage('Sender requires a nonzero compute-unit price')
    operations = [set_compute_unit_limit(NATIVE_CU_LIMIT)]
    if price:
        operations.append(set_compute_unit_price(price))
    operations.extend(instructions)
    if sender is not None:
        operations.append(_tip_instruction(owner, sender))
    message = MessageV0.try_compile(owner, operations, [], Hash.from_string(blockhash))
    _assert_single_payer(message, owner)
    _check_packet(message)
    return message


def _check_packet(message):
    # The single payer adds a compact length byte and a 64-byte signature.
    if len(to_bytes_versioned(message)) + 65 > SOLANA_PACKET_BYTES:
        raise UnsafeMessage('Swap exceeds the Solana packet size')


def _assert_single_payer(message, owner):
    if (message.header.num_required_signatures != 1
            or message.header.num_readonly_signed_accounts != 0
            or not message.account_keys or message.account_keys[0] != owner):
        raise UnsafeMessage('Unexpected message fee payer or signer')


async def _lookup_tables(rpc, message):
    lookups = list(getattr(message, 'address_table_lookups', ()))
    if not lookups:
        return [], [], []
    if len(lookups) > 32 or len({lookup.account_key for lookup in lookups}) != len(lookups):
        raise UnsafeMessage('Invalid address lookup list')
    response = await rpc('getMultipleAccounts', [[str(item.account_key) for item in lookups],
                                               {'encoding': 'base64', 'commitment': 'confirmed'}])
    accounts = response['value']
    slot = response['context']['slot']
    if len(accounts) != len(lookups) or type(slot) is not int:
        raise UnsafeMessage('Invalid address lookup response')
    tables, writable, readonly = [], [], []
    for lookup, account in zip(lookups, accounts):
        if not account or account.get('owner') != str(ALT_PROGRAM) or account.get('executable'):
            raise UnsafeMessage('Unexpected address lookup table owner')
        try:
            value, encoding = account['data']
            if encoding != 'base64':
                raise UnsafeMessage('Invalid table encoding')
            table = AddressLookupTable.deserialize(base64.b64decode(value, validate=True))
        except (ValueError, TypeError, binascii.Error) as error:
            raise UnsafeMessage('Malformed address lookup table') from error
        meta = table.meta
        if meta.deactivation_slot != U64_MAX or meta.last_extended_slot > slot:
            raise UnsafeMessage('Inactive or future address lookup table')
        addresses = list(table.addresses)
        active = (len(addresses) if meta.last_extended_slot < slot
                  else meta.last_extended_slot_start_index)
        if not 0 <= active <= len(addresses):
            raise UnsafeMessage('Invalid ALT active address count')
        for indices, result in [(lookup.writable_indexes, writable),
                                (lookup.readonly_indexes, readonly)]:
            if any(index >= active for index in indices):
                raise UnsafeMessage('Inactive lookup index')
            result.extend(addresses[index] for index in indices)
        tables.append(AddressLookupTableAccount(lookup.account_key, addresses[:active]))
    return tables, writable, readonly


def _decompile(message, writable, readonly):
    static = list(message.account_keys)
    all_keys = static + writable + readonly
    header = message.header
    unsigned_writable_end = len(static) - header.num_readonly_unsigned_accounts
    is_writable = ([True] + [index < unsigned_writable_end for index in range(1, len(static))]
                   + [True] * len(writable) + [False] * len(readonly))
    if len(all_keys) != len(set(all_keys)) or len(all_keys) > 256 or unsigned_writable_end < 1:
        raise UnsafeMessage('Invalid message account list')
    instructions = []
    for raw in message.instructions:
        indices = list(raw.accounts)
        if not 0 < raw.program_id_index < len(static) or any(i >= len(all_keys) for i in indices):
            raise UnsafeMessage('Invalid message instruction index')
        accounts = [AccountMeta(all_keys[i], i == 0, is_writable[i]) for i in indices]
        instructions.append(Instruction(static[raw.program_id_index], raw.data, accounts))
    return instructions


def _atas(owner, mint):
    programs = (TOKEN,) if mint == WSOL else (TOKEN, TOKEN_2022)
    return {associated_account(owner, mint, program) for program in programs}


def _parse_route_args(data, vector_offset, route):
    """Parse the Borsh prefix before interpreting amount and slippage fields."""
    count = struct.unpack_from('<I', data, vector_offset)[0]
    offset = vector_offset + 4
    if not 0 < count == len(route) or count > (len(data) - offset - 19) // 4:
        raise UnsafeMessage('Invalid Jupiter route vector')
    for expected in route:
        tag = data[offset]
        offset += 1
        if tag > 85:
            raise UnsafeMessage('Unknown Jupiter swap type')
        if tag in SINGLE_BINARY_SWAP_FIELDS:
            if data[offset] not in (0, 1):
                raise UnsafeMessage('Invalid Jupiter swap direction')
            offset += 1
        elif tag in (47, 75):
            if tag == 47:
                if data[offset] not in (0, 1) or data[offset + 1] not in (0, 1):
                    raise UnsafeMessage('Invalid Jupiter remaining accounts option')
                present = data[offset + 1]
                offset += 2
            else:
                present = True
            if present:
                slices = struct.unpack_from('<I', data, offset)[0]
                offset += 4
                if slices > (len(data) - offset - 22) // 2:
                    raise UnsafeMessage('Invalid Jupiter remaining accounts list')
                for _ in range(slices):
                    if data[offset] not in (6, 7, 8):
                        raise UnsafeMessage('Unverified Jupiter transfer-hook route')
                    offset += 2
        else:
            if tag == 42 and (data[offset + 1] not in (0, 1) or data[offset + 2] not in (0, 1)):
                raise UnsafeMessage('Invalid Clone route flags')
            offset += FIXED_SWAP_FIELD_SIZE.get(tag, 0)
        percent, source_index, dest_index = struct.unpack_from('<BBB', data, offset)
        offset += 3
        if not 0 < percent <= 100 or source_index == dest_index:
            raise UnsafeMessage('Invalid Jupiter route step')
        if 'percent' in expected and expected['percent'] != percent:
            raise UnsafeMessage('Jupiter route percentage differs from quote')
    if len(data) - offset != 19:
        raise UnsafeMessage('Unexpected extra bytes in Jupiter route')
    return struct.unpack_from('<QQHB', data, offset)


def _verify_route(instruction, owner, input_mint, output_mint, quote):
    data = instruction.data
    accounts = instruction.accounts
    discriminator = data[:8]
    if discriminator == ROUTE and len(data) >= 35 and len(accounts) >= 9:
        signer, source, destination, optional_destination, mint, fee, event, program = (
            accounts[i].pubkey for i in range(1, 9)
        )
        vector_offset = 8
        if optional_destination not in (destination, JUPITER):
            raise UnsafeMessage('Jupiter route uses a third-party destination')
    elif discriminator == SHARED_ROUTE and len(data) >= 36 and len(accounts) >= 13:
        signer, source, destination, src_mint, mint, fee, event, program = (
            accounts[i].pubkey for i in (2, 3, 6, 7, 8, 9, 11, 12)
        )
        vector_offset = 9
        if src_mint != input_mint or accounts[10].pubkey not in (TOKEN_2022, JUPITER):
            raise UnsafeMessage('Jupiter route uses an unexpected source mint or token program')
    else:
        raise UnsafeMessage('Unsupported Jupiter instruction layout')
    input_amount, output_amount, slippage, fee_bps = _parse_route_args(data, vector_offset, quote['routePlan'])
    if (
        signer != owner or source not in _atas(owner, input_mint)
        or destination not in _atas(owner, output_mint) or mint != output_mint
        or accounts[0].pubkey != TOKEN or program != JUPITER or event != JUPITER_EVENT
        or fee != JUPITER or fee_bps
        or input_amount != int(quote['inAmount']) or output_amount != int(quote['outAmount'])
        or slippage != quote['slippageBps']
    ):
        raise UnsafeMessage('Jupiter swap does not match the trader, ATAs, quote or fee')


def _verify_ata_create(ix, owner, input_mint, output_mint):
    if len(ix.accounts) != 6 or ix.data not in (b'', b'\x00', b'\x01'):
        raise UnsafeMessage('Unsupported ATA operation')
    payer, ata, holder, mint, system, token = (meta.pubkey for meta in ix.accounts)
    if (payer != owner or holder != owner or mint not in (input_mint, output_mint)
            or system != ZERO or token not in (TOKEN, TOKEN_2022)
            or (mint == WSOL and token != TOKEN)
            or ata != associated_account(owner, mint, token)):
        raise UnsafeMessage('Unexpected ATA funding or destination')
    return ata


def _validate_instructions(instructions, owner, quote, max_priority_lamports, sender):
    if type(max_priority_lamports) is not int or not 0 <= max_priority_lamports <= U64_MAX:
        raise UnsafeMessage('Invalid priority fee cap')
    input_mint = Pubkey.from_string(quote['inputMint'])
    output_mint = Pubkey.from_string(quote['outputMint'])
    if (input_mint == output_mint or WSOL not in (input_mint, output_mint)
            or quote['swapMode'] != 'ExactIn'):
        raise UnsafeMessage('Unsupported Jupiter swap pair')
    wrap_ata = associated_account(owner, WSOL, TOKEN)
    allocated_atas = set()
    seen_route = seen_wrap = seen_sync = seen_close = False
    unit_limit = unit_price = None
    for ix in instructions:
        data, program = ix.data, ix.program_id
        if program == COMPUTE_BUDGET:
            if ix.accounts:
                raise UnsafeMessage('Invalid compute budget accounts')
            if len(data) == 5 and data[0] == 2 and unit_limit is None:
                unit_limit = struct.unpack('<I', data[1:])[0]
            elif len(data) == 9 and data[0] == 3 and unit_price is None:
                unit_price = struct.unpack('<Q', data[1:])[0]
            else:
                raise UnsafeMessage('Unsupported compute budget instruction')
        elif program == ASSOCIATED_TOKEN and not seen_route:
            ata = _verify_ata_create(ix, owner, input_mint, output_mint)
            if ata in allocated_atas:
                raise UnsafeMessage('Duplicate ATA instruction')
            allocated_atas.add(ata)
        elif program == ZERO and not seen_route and not seen_wrap and input_mint == WSOL:
            if (len(data) != 12 or data[:4] != b'\x02\x00\x00\x00'
                    or [meta.pubkey for meta in ix.accounts] != [owner, wrap_ata]
                    or struct.unpack('<Q', data[4:])[0] > int(quote['inAmount'])):
                raise UnsafeMessage('Unexpected system transfer')
            seen_wrap = True
        elif program == TOKEN and data == b'\x11' and seen_wrap and not seen_sync and not seen_route:
            if [meta.pubkey for meta in ix.accounts] != [wrap_ata]:
                raise UnsafeMessage('Unexpected SyncNative account')
            seen_sync = True
        elif program == TOKEN and data == b'\x09' and seen_route and not seen_close:
            if [meta.pubkey for meta in ix.accounts] != [wrap_ata, owner, owner]:
                raise UnsafeMessage('Unexpected WSOL close destination')
            seen_close = True
        elif program == JUPITER and not seen_route:
            _verify_route(ix, owner, input_mint, output_mint, quote)
            seen_route = True
        else:
            raise UnsafeMessage('Unapproved swap instruction or operation order')
    if not seen_route or seen_wrap != seen_sync:
        raise UnsafeMessage('Missing Jupiter route or incomplete SOL wrapping')
    if unit_limit is not None and not 0 < unit_limit <= MAX_CU:
        raise UnsafeMessage('Invalid compute-unit limit')
    fee = ((unit_limit or MAX_CU) * (unit_price or 0) + 999_999) // 1_000_000
    if fee > max_priority_lamports:
        raise UnsafeMessage('Swap priority fee exceeds cap')
    if sender is not None and not unit_price:
        raise UnsafeMessage('Sender requires a nonzero compute-unit price')


async def compile_jupiter_message(rpc, raw_message, user, quote, max_priority_lamports, sender=None):
    """Validate a supported Jupiter V6 route and optionally append a Sender tip."""
    owner = Pubkey.from_string(user)
    try:
        _assert_single_payer(raw_message, owner)
        tables, writable, readonly = await _lookup_tables(rpc, raw_message)
        operations = _decompile(raw_message, writable, readonly)
        _validate_instructions(operations, owner, quote, max_priority_lamports, sender)
        if sender is not None:
            operations.append(_tip_instruction(owner, sender))
        message = MessageV0.try_compile(owner, operations, tables, raw_message.recent_blockhash)
        _assert_single_payer(message, owner)
        _check_packet(message)
        return message
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, struct.error) as error:
        if isinstance(error, UnsafeMessage):
            raise
        raise UnsafeMessage('Cannot verify Jupiter message') from error
