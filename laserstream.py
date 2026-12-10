"""Helius LaserStream transport via the upstream Yellowstone Subscribe RPC."""

import asyncio
import time
from urllib.parse import urlsplit

import grpc
from solders.pubkey import Pubkey
from solders.signature import Signature

import geyser_pb2 as geyser

_REGIONS = ("ewr", "pitt", "slc", "lax", "lon", "ams", "fra", "tyo", "sgp")
_HOSTS = frozenset(f"laserstream-mainnet-{region}.helius-rpc.com" for region in _REGIONS)
_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def normalize_target(value):
    """Allow official mainnet TLS endpoints only, without credentials or URL query."""
    value = value.strip()
    url = urlsplit(value if "://" in value else "https://" + value)
    if (url.scheme != "https" or url.hostname not in _HOSTS or url.port not in (443, None)
            or url.username is not None or url.password is not None or url.path not in ("", "/")
            or url.query or url.fragment):
        raise ValueError("LASERSTREAM_ENDPOINT must be an official Helius mainnet TLS endpoint")
    return f"{url.hostname}:443"


def _base58(data):
    number = int.from_bytes(data, "big")
    digits = []
    while number:
        number, remainder = divmod(number, 58)
        digits.append(_ALPHABET[remainder])
    leading_zeroes = len(data) - len(data.lstrip(b"\0"))
    return "1" * leading_zeroes + "".join(reversed(digits))


def _instruction(keys, item):
    return {
        "programId": keys[item.program_id_index],
        "accounts": [keys[index] for index in item.accounts],
        "data": _base58(item.data),
    }


def _token_balance(item):
    return {
        "accountIndex": item.account_index,
        "owner": item.owner,
        "mint": item.mint,
        "programId": item.program_id,
        "uiTokenAmount": {
            "amount": item.ui_token_amount.amount,
            "decimals": item.ui_token_amount.decimals,
        },
    }


def transaction_result(update):
    """Build the jsonParsed subset required by the bot's common signal decoder."""
    if update.WhichOneof("update_oneof") != "transaction":
        return None
    envelope = update.transaction
    info = envelope.transaction
    if info.is_vote or not info.HasField("meta") or not info.HasField("transaction"):
        return None
    if not info.transaction.HasField("message") or info.meta.HasField("err"):
        return None
    if not info.transaction.signatures or info.transaction.signatures[0] != info.signature:
        return None
    meta, message = info.meta, info.transaction.message
    static_count = len(message.account_keys)
    writable_count = len(meta.loaded_writable_addresses)
    required = message.header.num_required_signatures
    readonly_signers = message.header.num_readonly_signed_accounts
    readonly_non_signers = message.header.num_readonly_unsigned_accounts
    if not 0 < required <= static_count or readonly_signers > required or readonly_non_signers > static_count - required:
        return None
    if (len(info.transaction.signatures) != required
            or len(meta.loaded_writable_addresses) != sum(len(row.writable_indexes) for row in message.address_table_lookups)
            or len(meta.loaded_readonly_addresses) != sum(len(row.readonly_indexes) for row in message.address_table_lookups)):
        return None
    key_bytes = [*message.account_keys, *meta.loaded_writable_addresses, *meta.loaded_readonly_addresses]
    if len(meta.pre_balances) != len(key_bytes) or len(meta.post_balances) != len(key_bytes):
        return None
    try:
        keys = [str(Pubkey.from_bytes(key)) for key in key_bytes]
        signature = str(Signature.from_bytes(info.signature))
        account_keys = []
        for index, key in enumerate(keys):
            if index < required:
                writable = index < required - readonly_signers
            elif index < static_count:
                writable = index < static_count - readonly_non_signers
            else:
                writable = index < static_count + writable_count
            account_keys.append({
                "pubkey": key, "signer": index < required, "writable": writable,
                "source": "transaction" if index < static_count else "lookupTable",
            })
        parsed_message = {"accountKeys": account_keys,
                          "instructions": [_instruction(keys, row) for row in message.instructions]}
        metadata = {
            "err": None, "fee": meta.fee,
            "preBalances": list(meta.pre_balances), "postBalances": list(meta.post_balances),
            "preTokenBalances": [_token_balance(row) for row in meta.pre_token_balances],
            "postTokenBalances": [_token_balance(row) for row in meta.post_token_balances],
            "innerInstructions": [
                {"index": row.index, "instructions": [_instruction(keys, instruction) for instruction in row.instructions]}
                for row in meta.inner_instructions
            ],
        }
    except (ValueError, IndexError):
        return None
    result = {
        "signature": signature, "slot": envelope.slot,
        "transaction": {
            "slot": envelope.slot, "version": (1 if message.HasField("config") else 0) if message.versioned else "legacy",
            "transaction": {"signatures": [signature], "message": parsed_message},
            "meta": metadata,
        },
    }
    if update.HasField("created_at"):
        result["stream_created_at"] = update.created_at.seconds + update.created_at.nanos / 1e9
    return result


def _subscription(wallets, from_slot):
    keys = sorted({str(Pubkey.from_string(wallet)) for wallet in wallets})
    if not keys:
        raise ValueError("LaserStream requires at least one monitored wallet")
    request = geyser.SubscribeRequest(commitment=geyser.PROCESSED)
    request.transactions["leaders"].account_include.extend(keys)
    request.transactions["leaders"].vote = False
    request.transactions["leaders"].failed = False
    request.slots["health"].filter_by_commitment = True
    if from_slot is not None:
        request.from_slot = from_slot
    return request


async def stream_transactions(target, api_key, wallets, *, from_slot=None, on_ready=None):
    """Yield normalized transactions. Exiting this iterator cancels its open gRPC call."""
    if not api_key or not api_key.isascii() or any(not 33 <= ord(c) <= 126 for c in api_key):
        raise ValueError("Invalid LaserStream key")
    request = _subscription(wallets, from_slot)
    target = normalize_target(target)
    options = (("grpc.max_receive_message_length", 16 * 1024 * 1024),)
    async with grpc.aio.secure_channel(target, grpc.ssl_channel_credentials(), options=options) as channel:
        subscribe = channel.stream_stream(
            "/geyser.Geyser/Subscribe",
            request_serializer=geyser.SubscribeRequest.SerializeToString,
            response_deserializer=geyser.SubscribeUpdate.FromString,
        )
        call = subscribe(metadata=(("x-token", api_key),))
        try:
            await asyncio.wait_for(call.write(request), timeout=12)
            ready = False
            ping_id = 0
            while True:
                update = await asyncio.wait_for(call.read(), timeout=20)
                received_at = time.perf_counter()
                if update is grpc.aio.EOF:
                    raise ConnectionError("LaserStream closed")
                kind = update.WhichOneof("update_oneof")
                if kind == "ping":
                    ping_id = ping_id % (2**31 - 1) + 1
                    await asyncio.wait_for(
                        call.write(geyser.SubscribeRequest(ping=geyser.SubscribeRequestPing(id=ping_id))),
                        timeout=5,
                    )
                    continue
                if kind not in ("slot", "transaction"):
                    continue
                initial = not ready
                if initial:
                    ready = True
                    if on_ready is not None:
                        await on_ready()
                if kind != "transaction":
                    continue
                decoded = transaction_result(update)
                if decoded is not None:
                    decoded["signal_received_at_monotonic"] = received_at
                    # from_slot cannot provide an authenticated replay/live boundary.
                    decoded["is_replay"] = from_slot is not None or initial
                    yield decoded
        finally:
            call.cancel()
