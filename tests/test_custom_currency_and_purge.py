"""tests/test_custom_currency_and_purge.py - Test suite for custom currency resolution and mod purge."""

import inspect
import sqlite3
import tempfile
import typing
import unittest
from unittest.mock import AsyncMock, MagicMock

import discord
from discord.ext import commands

from utils.economy.config import (
    DEFAULT_CURRENCY_NAME,
    DEFAULT_CURRENCY_SINGULAR,
    DEFAULT_CURRENCY_SYMBOL,
    GuildEconomyConfig,
    format_coin,
    format_currency,
    get_currency_name,
    get_currency_singular,
    get_currency_symbol,
    get_guild_config,
    update_guild_config,
)
from utils.economy.schema import ensure_economy_schema


class TestCustomCurrency(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db")
        self.db_path = self.tmp.name
        self.conn = sqlite3.connect(self.db_path)
        ensure_economy_schema(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.close()

    def test_default_currency(self):
        """Default server currency is langostitas / 🦞."""
        cfg = get_guild_config(self.conn, "111122223333")
        self.assertEqual(cfg.currency_name, DEFAULT_CURRENCY_NAME)
        self.assertEqual(cfg.currency_singular, DEFAULT_CURRENCY_SINGULAR)
        self.assertEqual(cfg.currency_symbol, DEFAULT_CURRENCY_SYMBOL)

        self.assertEqual(cfg.format_amount(1), "1 🦞 langostita")
        self.assertEqual(cfg.format_amount(500), "500 🦞 langostitas")
        self.assertEqual(cfg.format_n(500), "🦞 **500** langostitas")
        self.assertEqual(get_currency_name("111122223333", self.conn), "langostitas")
        self.assertEqual(get_currency_symbol("111122223333", self.conn), "🦞")

    def test_custom_currency_for_premium_server(self):
        """When a server customizes its currency, all formatters use the custom name and symbol."""
        gid = "999988887777"
        update_guild_config(
            self.conn,
            gid,
            currency_name="Estrellas",
            currency_singular="Estrella",
            currency_symbol="⭐",
        )

        cfg = get_guild_config(self.conn, gid)
        self.assertEqual(cfg.currency_name, "Estrellas")
        self.assertEqual(cfg.currency_singular, "Estrella")
        self.assertEqual(cfg.currency_symbol, "⭐")

        self.assertEqual(cfg.format_amount(1), "1 ⭐ Estrella")
        self.assertEqual(cfg.format_amount(2500), "2,500 ⭐ Estrellas")
        self.assertEqual(cfg.format_n(2500), "⭐ **2,500** Estrellas")

        self.assertEqual(get_currency_name(gid, self.conn), "Estrellas")
        self.assertEqual(get_currency_singular(gid, self.conn), "Estrella")
        self.assertEqual(get_currency_symbol(gid, self.conn), "⭐")
        self.assertEqual(format_coin(1000, guild_id=gid, config=cfg), "⭐ **1,000** Estrellas")
        self.assertEqual(format_currency(500, config=cfg), "500 ⭐ Estrellas")


class TestModPurge(unittest.TestCase):
    def test_purge_command_signature_accepts_user(self):
        """Purge command must accept typing.Union[discord.Member, discord.User] to prevent TransformerError on external bots/users."""
        from cogs.moderation import Moderation

        # Inspect the command callback parameter signature
        purge_cmd = Moderation.purge
        callback = getattr(purge_cmd, "callback", purge_cmd)
        sig = inspect.signature(callback)
        self.assertIn("member", sig.parameters)
        member_param = sig.parameters["member"]

        # Verify annotation is Union[Member, User] or Optional[Union[Member, User]]
        annotation = member_param.annotation
        args = typing.get_args(annotation)
        # Should contain both discord.Member and discord.User
        types_in_param = set()
        for a in args:
            if typing.get_origin(a) is typing.Union:
                types_in_param.update(typing.get_args(a))
            else:
                types_in_param.add(a)

        self.assertIn(discord.Member, types_in_param, "Should accept discord.Member")
        self.assertIn(discord.User, types_in_param, "Should accept discord.User")


if __name__ == "__main__":
    unittest.main()
