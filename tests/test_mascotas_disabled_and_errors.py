import os
import tempfile
import unittest
from unittest.mock import MagicMock, AsyncMock
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils.economy.schema import ensure_economy_schema
from utils.economy.config import _CACHE, get_guild_config, update_guild_config
from utils.economy.errors import EconomyDisabledError, EconomyError, InsufficientFundsError
from utils.economy.ledger import modify_balance, get_balance
from utils.economy.pets import (
    go_safari,
    get_user_pets,
    set_active_pet,
    feed_pet,
    get_pokedex,
    get_active_pet_buffs,
)
from cogs.mascotas import Mascotas


class TestMascotasDisabledAndErrors(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.gid = "1394312233810395146"  # Nexo guild ID
        self.uid = "977181936739053619"   # User ID from log
        _CACHE.invalidate(self.gid)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_dabot.db")
        self.con = sqlite3.connect(self.db_path)
        ensure_economy_schema(self.con)

    def tearDown(self):
        self.con.close()
        self.temp_dir.cleanup()
        _CACHE.invalidate(self.gid)

    def test_insufficient_funds_error_with_string_does_not_crash(self):
        """InsufficientFundsError must handle custom string message without TypeError."""
        custom_msg = "El billete de safari submarino cuesta 300 langostitas."
        err = InsufficientFundsError(custom_msg)
        self.assertEqual(str(err), custom_msg)
        self.assertEqual(err.message, custom_msg)

        # Standard keyword arguments must also work properly
        err2 = InsufficientFundsError(required=300, available=50, currency="langostitas")
        self.assertIn("300", str(err2))
        self.assertIn("50", str(err2))
        self.assertIn("250", str(err2))

    def test_safari_raises_economy_disabled_when_guild_disabled(self):
        """go_safari must raise EconomyDisabledError if economy is disabled in guild."""
        update_guild_config(self.con, self.gid, enabled=False)
        cfg = get_guild_config(self.con, self.gid)
        self.assertFalse(cfg.enabled)

        with self.assertRaises(EconomyDisabledError):
            go_safari(self.con, self.gid, self.uid)

    def test_all_pets_functions_raise_economy_disabled(self):
        """get_user_pets, set_active_pet, feed_pet, get_pokedex must honor disabled status."""
        update_guild_config(self.con, self.gid, enabled=False)

        with self.assertRaises(EconomyDisabledError):
            get_user_pets(self.con, self.gid, self.uid)

        with self.assertRaises(EconomyDisabledError):
            set_active_pet(self.con, self.gid, self.uid, 1)

        with self.assertRaises(EconomyDisabledError):
            feed_pet(self.con, self.gid, self.uid, 1)

        with self.assertRaises(EconomyDisabledError):
            get_pokedex(self.con, self.gid, self.uid)

        # Buffs return empty dict without raising error
        buffs = get_active_pet_buffs(self.con, self.gid, self.uid)
        self.assertEqual(buffs, {})

    def test_safari_insufficient_funds_when_enabled(self):
        """When enabled but wallet has < 300, raise InsufficientFundsError cleanly."""
        update_guild_config(self.con, self.gid, enabled=True)
        bal = get_balance(self.con, self.gid, self.uid)
        self.assertEqual(bal["wallet"], 0)

        with self.assertRaises(InsufficientFundsError) as ctx:
            go_safari(self.con, self.gid, self.uid)

        self.assertIn("300", str(ctx.exception))

    def test_safari_succeeds_when_enabled_and_funded(self):
        """When enabled and wallet >= 300, go_safari succeeds and deducts 300."""
        update_guild_config(self.con, self.gid, enabled=True)
        modify_balance(self.con, self.gid, self.uid, cash_delta=1000, source="test_deposit")

        res = go_safari(self.con, self.gid, self.uid)
        self.assertIn("species_name", res)
        self.assertIn("captured", res)

        bal = get_balance(self.con, self.gid, self.uid)
        self.assertEqual(bal["wallet"], 700)

    async def test_mascotas_cog_interaction_check_blocks_when_disabled(self):
        """Mascotas Cog interaction_check must reply with disabled embed and return False."""
        update_guild_config(self.con, self.gid, enabled=False)

        bot_mock = MagicMock()
        bot_mock.db.db_name = self.db_path

        cog = Mascotas(bot_mock)

        interaction = MagicMock()
        interaction.guild_id = int(self.gid)
        interaction.response.is_done.return_value = False
        interaction.response.send_message = AsyncMock()

        allowed = await cog.interaction_check(interaction)
        self.assertFalse(allowed)
        interaction.response.send_message.assert_awaited_once()
        args, kwargs = interaction.response.send_message.call_args
        embed = kwargs.get("embed")
        self.assertIsNotNone(embed)
        self.assertIn("Desactivado", embed.title)


if __name__ == "__main__":
    unittest.main()
