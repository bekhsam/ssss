import sqlite3
import tempfile
import unittest
from contextlib import asynccontextmanager, closing
from pathlib import Path
from unittest.mock import patch

from solders.keypair import Keypair

from preflight import SOL, USDC, configuration_checks, database_check, main, number_is_valid, private_config, probe_network


class PreflightTests(unittest.TestCase):
    def settings(self, **overrides):
        return {
            "MODE": "observe",
            "HELIUS_API_KEY": "test-key-not-for-network",
            "WALLETS_TO_COPY": str(Keypair().pubkey()),
            **overrides,
        }

    def test_observe_needs_neither_private_key_nor_jupiter(self):
        checks, _ = configuration_checks(self.settings(), {})
        self.assertTrue(all(check.ok or not check.required for check in checks))

    def test_live_lock_and_copy_of_own_wallet_are_rejected(self):
        keypair = Keypair()
        settings = self.settings(
            MODE="live",
            JUP_API_KEY="test",
            WALLET_PRIVATE_KEY=str(keypair),
            WALLETS_TO_COPY=str(keypair.pubkey()),
        )
        checks, _ = configuration_checks(settings, {})
        failures = {check.name for check in checks if check.required and not check.ok}
        self.assertEqual(failures, {"LIVE_VALIDATION_ACK", "Portefeuille distinct des cibles"})

    def test_explicit_live_configuration_with_dedicated_wallet_passes(self):
        checks, _ = configuration_checks(self.settings(
            MODE="live",
            JUP_API_KEY="test",
            WALLET_PRIVATE_KEY=str(Keypair()),
            LIVE_VALIDATION_ACK="YES",
        ), {})
        self.assertTrue(all(check.ok or not check.required for check in checks))

    def test_unrepresentable_amount_and_unpaired_telegram_credential_fail(self):
        checks, _ = configuration_checks(self.settings(COPY_SOL="0.0000000011"), {"TG_BOT_TOKEN": "dummy"})
        failures = {check.name for check in checks if check.required and not check.ok}
        self.assertEqual(failures, {"COPY_SOL", "Configuration Telegram"})
        self.assertFalse(number_is_valid("NaN", 0, 100))

    def test_sender_and_laserstream_providers_validate_without_network(self):
        official = "https://beta.helius-rpc.com/fast?api-key=test&swqos_only=true"
        checks, _ = configuration_checks(self.settings(
            SENDER_URL=official,
            LASERSTREAM_ENDPOINT="laserstream-mainnet-fra.helius-rpc.com:443",
        ), {})
        self.assertTrue(all(check.ok or not check.required for check in checks))
        checks, _ = configuration_checks(self.settings(
            SENDER_URL=official,
            PRIORITY_LAMPORTS="0",
            LASERSTREAM_ENDPOINT="https://invalid.invalid",
        ), {})
        self.assertEqual({check.name for check in checks if check.required and not check.ok},
                         {"SENDER_URL", "LASERSTREAM_ENDPOINT"})

    def test_sqlite_readonly_check(self):
        with tempfile.TemporaryDirectory() as temporary:
            db_path = Path(temporary) / "data #.db"
            check = database_check(db_path)
            self.assertFalse(check.required)
            self.assertFalse(db_path.exists())
            with closing(sqlite3.connect(db_path)) as db:
                db.execute("CREATE TABLE totals (x INTEGER)")
                db.commit()
            self.assertTrue(database_check(db_path).ok)
            db_path.write_bytes(b"not a database")
            self.assertFalse(database_check(db_path).ok)

    def test_config_must_be_private_regular_file_owned_by_user(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / ".env"
            path.touch(mode=0o600)
            self.assertTrue(private_config(path))
            path.chmod(0o644)
            self.assertFalse(private_config(path))
            path.chmod(0o600)
            link = path.with_suffix(".symlink")
            link.symlink_to(path)
            self.assertFalse(private_config(link))

    def test_network_is_skipped_when_local_check_fails(self):
        with (
            patch("sys.argv", ["preflight.py", "--network"]),
            patch("preflight.private_config", return_value=False),
            patch("preflight.probe_network") as network,
            patch("builtins.print"),
        ):
            self.assertEqual(main(), 1)
        network.assert_not_called()


class PreflightNetworkTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_read_probes_are_issued(self):
        requests = []
        subscription = []

        class FakeSocket:
            async def send_json(self, payload):
                subscription.append(payload["method"])

            async def receive_json(self):
                return {"id": 1, "result": 123}

        class FakeSession:
            def __init__(self, *, timeout):
                self.timeout = timeout

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                pass

            @asynccontextmanager
            async def ws_connect(self, *_args, **_kwargs):
                yield FakeSocket()

        async def fake_json_request(_session, method, url, **kwargs):
            requests.append((method, url.rsplit("/", 1)[-1]))
            if url == "https://mainnet.helius-rpc.com/":
                self.assertEqual(kwargs["json"]["method"], "getVersion")
                return {"result": {"solana-core": "fake"}}
            if url.endswith("/quote"):
                return {"inputMint": SOL, "outputMint": USDC, "outAmount": "42"}
            return {"ok": True}

        with (
            patch("preflight.aiohttp.ClientSession", FakeSession),
            patch("preflight.json_request", side_effect=fake_json_request),
        ):
            results = await probe_network(
                {"HELIUS_API_KEY": "fake", "JUP_API_KEY": "fake"},
                {"TG_BOT_TOKEN": "100:fake", "TG_CHAT_ID": "7"},
                [str(Keypair().pubkey())],
            )
        self.assertTrue(all(result.ok for result in results))
        self.assertCountEqual(subscription, ["transactionSubscribe", "logsSubscribe"])
        self.assertCountEqual(requests, [("POST", ""), ("GET", "quote"), ("GET", "getMe"), ("GET", "getChat")])

    async def test_developer_plan_refusing_enhanced_websocket_still_passes(self):
        class FakeSocket:
            def __init__(self):
                self.method = None

            async def send_json(self, payload):
                self.method = payload["method"]

            async def receive_json(self):
                if self.method == "transactionSubscribe":
                    return {"id": 1, "error": {"code": -32601, "message": "plan"}}
                return {"id": 1, "result": 9}

        class FakeSession:
            def __init__(self, *, timeout):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                pass

            @asynccontextmanager
            async def ws_connect(self, *_args, **_kwargs):
                yield FakeSocket()

        async def fake_json_request(_session, method, url, **kwargs):
            return {"result": {"solana-core": "fake"}}

        wallets = [str(Keypair().pubkey())]
        with (
            patch("preflight.aiohttp.ClientSession", FakeSession),
            patch("preflight.json_request", side_effect=fake_json_request),
        ):
            auto = await probe_network({"HELIUS_API_KEY": "fake"}, {}, wallets)
            enhanced = await probe_network({"HELIUS_API_KEY": "fake", "SIGNAL_FEED": "enhanced"}, {}, wallets)
        by_name = {check.name: check for check in auto}
        self.assertFalse(by_name["Helius transactionSubscribe"].ok)
        self.assertFalse(by_name["Helius transactionSubscribe"].required)
        self.assertTrue(by_name["Helius logsSubscribe (flux standard)"].ok)
        self.assertTrue(all(check.ok or not check.required for check in auto))
        self.assertFalse(all(check.ok or not check.required for check in enhanced))


if __name__ == "__main__":
    unittest.main()
