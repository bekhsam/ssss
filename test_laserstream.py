import os
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

import grpc
from solders.pubkey import Pubkey
from solders.signature import Signature

from bot import signals
import geyser_pb2 as geyser
from laserstream import normalize_target, stream_transactions, transaction_result

WALLET = bytes([1]) * 32
WALLET_2 = bytes([2]) * 32
MINT = str(Pubkey.from_bytes(bytes([3]) * 32))
PUMPSWAP = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"
TARGET = "laserstream-mainnet-fra.helius-rpc.com:443"


def transaction_update():
    update = geyser.SubscribeUpdate()
    update.created_at.seconds = 1_800_000_000
    update.transaction.slot = 100
    info = update.transaction.transaction
    info.signature = bytes([4]) * 64
    info.transaction.signatures.append(info.signature)
    message = info.transaction.message
    message.versioned = True
    message.header.num_required_signatures = 1
    message.account_keys.append(WALLET)
    table = message.address_table_lookups.add(account_key=bytes([7]) * 32)
    table.writable_indexes = bytes([11])
    table.readonly_indexes = bytes([12])
    # Fixture resembles an aggregator invocation of PumpSwap via CPI, with program
    # and token accounts resolved through an address lookup table.
    message.instructions.add(program_id_index=0, accounts=b"\x00\x01", data=b"\xff")
    meta = info.meta
    meta.loaded_writable_addresses.append(bytes([6]) * 32)
    meta.loaded_readonly_addresses.append(bytes(Pubkey.from_string(PUMPSWAP)))
    meta.fee = 5000
    meta.pre_balances.extend([100_000_000, 2_000_000, 0])
    meta.post_balances.extend([50_000_000, 2_000_000, 0])
    dex = meta.inner_instructions.add(index=0)
    dex.instructions.add(program_id_index=2, accounts=b"\x00\x01", data=b"\0\1")
    wallet_address = str(Pubkey.from_bytes(WALLET))
    token = meta.post_token_balances.add(account_index=1, mint=MINT, owner=wallet_address)
    token.ui_token_amount.amount = "200000"
    token.ui_token_amount.decimals = 6
    return update


class LaserStreamTests(unittest.IsolatedAsyncioTestCase):
    def test_tls_targets_are_restricted_to_official_mainnet(self):
        self.assertEqual(normalize_target("https://" + TARGET + "/"), TARGET)
        for value in ("http://" + TARGET, "https://evil.example/", TARGET + "?api-key=x",
                      TARGET.replace(":443", ":8000"), "x@" + TARGET, "https://" + TARGET + "/internal"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_target(value)

    def test_real_wire_round_trip_preserves_alt_and_cpi_signal(self):
        update = geyser.SubscribeUpdate.FromString(transaction_update().SerializeToString())
        result = transaction_result(update)
        self.assertEqual(result["slot"], 100)
        self.assertEqual(result["signature"], str(Signature.from_bytes(bytes([4]) * 64)))
        parsed = result["transaction"]
        loaded = parsed["transaction"]["message"]["accountKeys"][-1]
        self.assertEqual(loaded, dict(pubkey=PUMPSWAP, signer=False, writable=False, source="lookupTable"))
        inner = parsed["meta"]["innerInstructions"][0]["instructions"][0]
        self.assertEqual(inner["programId"], PUMPSWAP)
        self.assertEqual(inner["data"], "12")
        wallet = str(Pubkey.from_bytes(WALLET))
        self.assertEqual(signals(result, {wallet}), [(wallet, MINT, "buy")])

    def test_failed_malformed_or_wrong_signature_is_ignored(self):
        failures = [
            lambda info: info.meta.err.SetInParent(),
            lambda info: info.meta.loaded_readonly_addresses.pop(),
            lambda info: setattr(info, "signature", bytes([5]) * 64),
            lambda info: setattr(info.meta.inner_instructions[0].instructions[0], "program_id_index", 70),
        ]
        for change in failures:
            update = transaction_update()
            change(update.transaction.transaction)
            self.assertIsNone(transaction_result(update))

    async def test_subscription_filters_pings_converts_and_cancels(self):
        ping, slot = geyser.SubscribeUpdate(), geyser.SubscribeUpdate()
        ping.ping.SetInParent()
        slot.slot.slot = 99
        call = Mock(write=AsyncMock(), read=AsyncMock(side_effect=[ping, slot, transaction_update(), grpc.aio.EOF]))
        channel = AsyncMock()
        channel.__aenter__.return_value = channel
        channel.stream_stream = Mock(return_value=Mock(return_value=call))
        on_ready = AsyncMock()
        wallets = [str(Pubkey.from_bytes(key)) for key in (WALLET, WALLET_2, WALLET)]
        with patch("laserstream.grpc.aio.secure_channel", return_value=channel) as open_channel:
            stream = stream_transactions(TARGET, "fake-key", wallets, on_ready=on_ready)
            result = await anext(stream)
            self.assertFalse(result["is_replay"])
            self.assertGreater(result["signal_received_at_monotonic"], 0)
            with self.assertRaisesRegex(ConnectionError, "closed"):
                await anext(stream)
        on_ready.assert_awaited_once()
        subscription, pong = [row.args[0] for row in call.write.await_args_list]
        self.assertEqual(list(subscription.transactions["leaders"].account_include), sorted(set(wallets)))
        self.assertTrue(subscription.transactions["leaders"].HasField("failed"))
        self.assertFalse(subscription.transactions["leaders"].failed)
        self.assertGreater(pong.ping.id, 0)
        self.assertEqual(open_channel.call_args.args[0], TARGET)
        self.assertEqual(channel.stream_stream.call_args.args[0], "/geyser.Geyser/Subscribe")
        self.assertEqual(channel.stream_stream.return_value.call_args.kwargs["metadata"], (("x-token", "fake-key"),))
        call.cancel.assert_called_once()

    async def test_first_and_replay_transactions_are_exit_only(self):
        call = Mock(write=AsyncMock(), read=AsyncMock(side_effect=[transaction_update(), transaction_update()]))
        channel = AsyncMock()
        channel.__aenter__.return_value = channel
        channel.stream_stream = Mock(return_value=Mock(return_value=call))
        wallet = str(Pubkey.from_bytes(WALLET))
        with patch("laserstream.grpc.aio.secure_channel", return_value=channel):
            stream = stream_transactions(TARGET, "fake-key", [wallet], from_slot=99)
            try:
                self.assertTrue((await anext(stream))["is_replay"])
                self.assertTrue((await anext(stream))["is_replay"])
            finally:
                await stream.aclose()
        self.assertEqual(call.write.await_args.args[0].from_slot, 99)
        call.cancel.assert_called_once()

    @unittest.skipUnless(os.getenv("LASERSTREAM_LOCAL_GRPC_TEST") == "1", "requires local Unix sockets")
    async def test_real_grpc_transport_over_local_socket(self):
        async def handler(requests, context):
            subscription = await anext(requests)
            self.assertEqual(len(subscription.transactions["leaders"].account_include), 1)
            self.assertEqual(dict(context.invocation_metadata())["x-token"], "fixture-key")
            update = geyser.SubscribeUpdate()
            update.slot.slot = 100
            yield update
            yield transaction_update()
            await context.abort(grpc.StatusCode.UNAVAILABLE, "fixture disconnect")

        with tempfile.TemporaryDirectory() as directory:
            address = f"unix:{directory}/grpc.sock"
            server = grpc.aio.server()
            subscription = grpc.stream_stream_rpc_method_handler(
                handler,
                request_deserializer=geyser.SubscribeRequest.FromString,
                response_serializer=geyser.SubscribeUpdate.SerializeToString,
            )
            server.add_generic_rpc_handlers((
                grpc.method_handlers_generic_handler("geyser.Geyser", {"Subscribe": subscription}),
            ))
            server.add_insecure_port(address)
            await server.start()
            try:
                local_channel = grpc.aio.insecure_channel(address)
                wallet = str(Pubkey.from_bytes(WALLET))
                with patch("laserstream.grpc.aio.secure_channel", return_value=local_channel):
                    stream = stream_transactions(TARGET, "fixture-key", [wallet])
                    try:
                        self.assertEqual((await anext(stream))["slot"], 100)
                        with self.assertRaises(grpc.aio.AioRpcError) as disconnected:
                            await anext(stream)
                        self.assertEqual(disconnected.exception.code(), grpc.StatusCode.UNAVAILABLE)
                    finally:
                        await stream.aclose()
            finally:
                await server.stop(0)


if __name__ == "__main__":
    unittest.main()
