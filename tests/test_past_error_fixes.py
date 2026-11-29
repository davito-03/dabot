import unittest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch

from utils.helpers import tr
from cogs.moderation import Moderation
from cogs.translator import FLAG_TO_LANG, LANG_NAMES, Translator
from cogs.admin import Admin


class TestPastErrorFixes(unittest.IsolatedAsyncioTestCase):

    async def test_01_tr_and_moderation_t_handles_guild_id_kwarg(self):
        bot = MagicMock()
        bot.i18n = MagicMock()
        bot.i18n.get.return_value = "Mensaje en guild 12345"

        # Calling tr with guild_id in kwargs must NOT raise TypeError
        res = tr(bot, 12345, "moderation.footer", "Fallback", guild_id=12345, server_id=12345)
        self.assertEqual(res, "Mensaje en guild 12345")

        mod = Moderation(bot)
        mod.tempban_checker.cancel()
        # Calling mod._t with guild_id in kwargs must NOT raise TypeError
        res_mod = mod._t(12345, "moderation.footer", "Fallback", guild_id=12345, server_id=12345)
        self.assertEqual(res_mod, "Mensaje en guild 12345")

    def test_02_translator_hebrew_mapping(self):
        self.assertEqual(FLAG_TO_LANG.get("🇮🇱"), "iw")
        self.assertEqual(LANG_NAMES.get("iw"), "Hebrew")

    async def test_03_admin_tracked_users_performance_and_closed_db(self):
        bot = MagicMock()
        bot.is_closed.return_value = False
        bot.db = MagicMock()
        bot.db.fetch_all = AsyncMock(return_value=[(999001,)])

        admin = Admin(bot)
        await admin.cog_load()
        self.assertIn(999001, admin._tracked_users)
        self.assertNotIn(123456, admin._tracked_users)

        before = MagicMock()
        after = MagicMock()
        after.id = 123456  # Not tracked

        # Should return immediately without touching db
        await admin.on_presence_update(before, after)
        bot.db.fetch.assert_not_called()

        # If bot is closed, should return immediately even if tracked
        bot.is_closed.return_value = True
        after.id = 999001
        await admin.on_presence_update(before, after)
        bot.db.fetch.assert_not_called()

    async def test_04_translator_resilience_to_errors(self):
        bot = MagicMock()
        bot.loop = asyncio.get_running_loop()
        tr_cog = Translator(bot)

        # Mocking get_translator to return a dummy that raises an exception
        mock_cls = MagicMock()
        mock_inst = MagicMock()
        mock_inst.translate.side_effect = ValueError("Unsupported language code")
        mock_cls.return_value = mock_inst

        with patch.object(tr_cog, "get_translator", return_value=mock_cls):
            res = await tr_cog._translate("hello", "unknown_lang")
            self.assertIsNone(res)


if __name__ == "__main__":
    unittest.main()
