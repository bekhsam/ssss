"""Solana execution primitives shared by the submission and recovery paths."""

import asyncio
import struct
from dataclasses import dataclass

LIVE_BUILD_ENABLED = True

DISC = bytes([23, 183, 248, 55, 96, 216, 172, 96])
SOL = 'So11111111111111111111111111111111111111112'
MAX_TRANSACTION_VERSION = 1


def curve_sell(data, amount, fee_bps=200):
    # This estimate supports the legacy layout only and cannot authorize a trade.
    if len(data) != 49 or data[:8] != DISC or data[48] != 0:
        return None
    virtual_tokens, virtual_sol, _, real_sol, _ = struct.unpack_from('<5Q', data, 8)
    if min(virtual_tokens, virtual_sol, amount) <= 0 or not 0 <= fee_bps < 10000:
        return None
    gross = amount * virtual_sol // (virtual_tokens + amount)
    if gross > real_sol:
        return None
    return gross * (10000 - fee_bps) // 10000


class ReceiptError(RuntimeError):
    """Receipt cannot safely be applied to tracked positions."""


class TransactionFailed(ReceiptError):
    """Execution failed on-chain. The network fee was still charged."""

    def __init__(self, fee_lamports):
        self.fee_lamports = fee_lamports
        super().__init__('Transaction failed on-chain')


@dataclass(frozen=True)
class Receipt:
    token_units: int
    cash_lamports: int
    fee_lamports: int
    token_decimals: int | None = None


def _unsigned(value, *, strings=False):
    if strings and isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int or value < 0:
        raise ReceiptError('Expected unsigned chain amount')
    return value


def transaction_params(signature, commitment='finalized'):
    return [signature, {
        'encoding': 'jsonParsed',
        'commitment': commitment,
        # Mainnet carries SIMD-0385 version 1 transactions; their jsonParsed
        # shape matches v0. A lower ceiling makes the RPC reject the request.
        'maxSupportedTransactionVersion': MAX_TRANSACTION_VERSION,
    }]


def parse_receipt(result, owner, mint, side, requested_amount, signature=None):
    """Read actual integer token and SOL deltas from a confirmed RPC transaction.

    Cash includes network fees, tips and changes to account rent. Changes in owned
    wrapped SOL counts are also included, so spending existing wrapped SOL does
    not understate the wallet's cost. Fee is supplied separately for reporting.
    """
    if side not in ('buy', 'sell') or mint == SOL or _unsigned(requested_amount) == 0:
        raise ReceiptError('Invalid receipt expectation')
    try:
        meta = result['meta']
        transaction = result['transaction']
        keys = transaction['message']['accountKeys']
        if not keys or keys[0]['pubkey'] != owner or not keys[0]['signer']:
            raise ReceiptError('Unexpected fee payer')
        if signature is not None and transaction['signatures'][0] != signature:
            raise ReceiptError('Unexpected transaction signature')
        fee = _unsigned(meta['fee'])
        if meta['err'] is not None:
            raise TransactionFailed(fee)
        cash = _unsigned(meta['postBalances'][0]) - _unsigned(meta['preBalances'][0])
        delta = 0
        decimals = None
        for field, sign in [('preTokenBalances', -1), ('postTokenBalances', 1)]:
            indices = set()
            for item in meta[field]:
                index = _unsigned(item['accountIndex'])
                if index in indices or index >= len(keys):
                    raise ReceiptError('Invalid token balance account index')
                indices.add(index)
                if item['mint'] not in (mint, SOL):
                    continue
                if not item.get('owner'):
                    raise ReceiptError('Token balance owner missing')
                if item['owner'] != owner:
                    continue
                amount = sign * _unsigned(item['uiTokenAmount']['amount'], strings=True)
                if item['mint'] == SOL:
                    cash += amount
                else:
                    precision = item['uiTokenAmount'].get('decimals')
                    if precision is not None:
                        if type(precision) is not int or not 0 <= precision <= 255 or decimals not in (None,precision):
                            raise ReceiptError('Inconsistent token precision')
                        decimals = precision
                    delta += amount
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
        raise ReceiptError('Malformed chain receipt') from error
    if side == 'buy' and delta > 0 and cash < 0:
        return Receipt(delta, cash, fee, decimals)
    # A sale can have negative net cash after paying network fees.
    if side == 'sell' and 0 < -delta <= requested_amount:
        return Receipt(-delta, cash, fee, decimals)
    raise ReceiptError('Chain receipt does not match trade')


def validate_quote(quote, input_mint, output_mint, amount, slippage_bps):
    """Reject inconsistent exact-input routes before using or building a swap."""
    try:
        output = _unsigned(quote['outAmount'], strings=True)
        minimum = _unsigned(quote['otherAmountThreshold'], strings=True)
        if (
            quote['inputMint'] != input_mint
            or quote['outputMint'] != output_mint
            or _unsigned(quote['inAmount'], strings=True) != amount
            or quote['swapMode'] != 'ExactIn'
            or _unsigned(quote['slippageBps']) != slippage_bps
            or not quote['routePlan']
            or not 0 < minimum <= output
            or minimum < output * (10000 - slippage_bps) // 10000
        ):
            raise ReceiptError('Jupiter quote does not match requested route')
    except (KeyError, TypeError, ValueError) as error:
        raise ReceiptError('Malformed Jupiter quote') from error
    return quote


async def first_ack(calls, signature):
    tasks = [asyncio.create_task(call) for call in calls]
    try:
        for completed in asyncio.as_completed(tasks):
            try:
                reply = await completed
            except Exception:
                continue
            if reply == signature:
                return signature
        raise RuntimeError('No matching ACK; reconcile signature')
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
