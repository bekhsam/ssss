import unittest
from unittest.mock import AsyncMock, Mock

from mainnet_smoke_test import LIVE_ACK, require_confirmation, wait_for_settlement


class SmokeTests(unittest.IsolatedAsyncioTestCase):
    def test_default_does_not_prompt(self):
        reader = Mock(side_effect=AssertionError)
        require_confirmation(False, read=reader)
        reader.assert_not_called()

    def test_exact_authorization_required(self):
        with self.assertRaisesRegex(RuntimeError,'declined'):
            require_confirmation(True, read=lambda _: 'yes')
        require_confirmation(True, read=lambda _: LIVE_ACK)

    async def test_unresolved_signature_prevents_second_order(self):
        bot = Mock()
        bot.pending_mint.return_value = True
        bot.recover = AsyncMock()
        with self.assertRaisesRegex(RuntimeError,'still uncertain'):
            await wait_for_settlement(bot,'mint',seconds=0)

    async def test_finalized_signature_leaves_pending_loop(self):
        bot = Mock()
        bot.pending_mint.side_effect = [True, False, False, False]
        bot.recover = AsyncMock()
        await wait_for_settlement(bot,'mint')
        bot.recover.assert_awaited_once()
