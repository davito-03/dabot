import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import discord

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if "/opt/dabot-dj" not in sys.path:
    sys.path.append("/opt/dabot-dj")

from cogs.asalto import Asalto
from cogs.banda import Banda
from cogs.cartas import Cartas
from cogs.casino import Casino
from cogs.crimen import Crimen
from cogs.eco import Eco
from cogs.galeria import Galeria
from cogs.logging import Logging
from cogs.mascotas import Mascotas
from cogs.mercado import Mercado
from cogs.mineria import Mineria
from cogs.misiones import Misiones
from cogs.oferta import Oferta
from cogs.onboarding import Onboarding
from cogs.policia import Policia
from cogs.propiedad import Propiedad
from cogs.pvp_duels import PvPDuels
from cogs.subasta import Subasta
from cogs.tienda import Tienda
from cogs.trabajo import Trabajo
from cogs.trading import Trading
from utils.economy.config import _CACHE, update_guild_config
from utils.economy.schema import ensure_economy_schema


class TestBotWideFixesSuite(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.gid = "1394312233810395146"
        _CACHE.invalidate(self.gid)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_dabot.db")
        self.con = sqlite3.connect(self.db_path)
        ensure_economy_schema(self.con)
        self.bot = MagicMock()
        self.bot.db = MagicMock()
        self.bot.db.db_name = self.db_path
        self.bot.config = MagicMock()

    def tearDown(self):
        self.con.close()
        self.temp_dir.cleanup()
        _CACHE.invalidate(self.gid)

    async def test_all_economy_cogs_block_when_disabled_slash_and_prefix(self):
        update_guild_config(self.con, self.gid, enabled=False)
        cog_classes = [
            Eco, Mascotas, Misiones, Propiedad, Tienda,
            Casino, Banda, Asalto, Policia, Mineria,
            Crimen, Trabajo, Mercado, Trading, Subasta,
            Cartas, Oferta, PvPDuels, Galeria,
        ]

        with patch("discord.ext.tasks.Loop.start", return_value=None):
            for cls in cog_classes:
                cog = cls(self.bot)

                # Slash invocation must be blocked cleanly
                interaction = MagicMock()
                interaction.guild_id = int(self.gid)
                interaction.command = MagicMock()
                interaction.command.name = "status"
                interaction.response.is_done.return_value = False
                interaction.response.send_message = AsyncMock()
                allowed = await cog.interaction_check(interaction)
                self.assertFalse(allowed, f"{cls.__name__} allowed disabled slash command")
                interaction.response.send_message.assert_awaited_once()

                # Prefix invocation must also be blocked cleanly
                ctx = MagicMock()
                ctx.guild = MagicMock()
                ctx.guild.id = int(self.gid)
                ctx.interaction = None
                ctx.command = MagicMock()
                ctx.command.name = "status"
                ctx.reply = AsyncMock()
                allowed_ctx = await cog.cog_check(ctx)
                self.assertFalse(allowed_ctx, f"{cls.__name__} allowed disabled prefix command")
                self.assertTrue(getattr(ctx, "_economy_disabled_replied", False))
                ctx.reply.assert_awaited_once()

        # Verify /eco config bypasses disablement so admins can re-enable economy
        eco_cog = Eco(self.bot)
        cfg_interaction = MagicMock()
        cfg_interaction.guild_id = int(self.gid)
        cfg_interaction.command = MagicMock()
        cfg_interaction.command.name = "config"
        cfg_interaction.response.send_message = AsyncMock()
        self.assertTrue(await eco_cog.interaction_check(cfg_interaction))
        cfg_interaction.response.send_message.assert_not_called()

    async def test_onboarding_leveling_enables_true(self):
        self.bot.config.get.return_value = {}
        cog = Onboarding(self.bot)
        interaction = MagicMock()
        interaction.guild = MagicMock()
        interaction.guild.id = int(self.gid)
        interaction.guild.name = "Nexo"
        interaction.response.send_message = AsyncMock()
        choice = MagicMock()
        choice.value = "leveling"

        await cog.start.callback(cog, interaction, modulo=choice)
        self.bot.config.set_config.assert_any_call(int(self.gid), "leveling.enabled", True)

    async def test_logging_asset_change_handles_cdn_404_on_old_icon(self):
        cog = Logging(self.bot)
        before_asset = MagicMock()
        before_asset.read = AsyncMock(side_effect=discord.NotFound(MagicMock(status=404), "asset not found"))
        after_asset = MagicMock()
        after_asset.read = AsyncMock(return_value=b"PNG_BYTES")
        after_asset.is_animated = MagicMock(return_value=False)

        result = await cog._build_guild_asset_change(before_asset, after_asset, "ICONO", "icon_change.png")
        self.assertIsNotNone(result)
        self.assertEqual(result.filename, "icon_change.png")

    def test_dj_working_cookie_file_isolates_from_source(self):
        try:
            from musicbot import util as dj_util
        except ImportError:
            self.skipTest("dabot-dj not mounted")

        src = os.path.join(self.temp_dir.name, "cookies.txt")
        with open(src, "w", encoding="utf-8") as f:
            f.write("# Netscape HTTP Cookie File\n" + ("youtube.com\tTRUE\t/\tTRUE\t0\ta\tb\n" * 10))

        work_copy = os.path.join(self.temp_dir.name, "dj_cookies.txt")
        old_work = dj_util._COOKIE_WORK_PATH
        old_seen = dj_util._cookie_source_seen
        try:
            dj_util._COOKIE_WORK_PATH = work_copy
            dj_util._cookie_source_seen = None
            out = dj_util.working_cookie_file(src)
            self.assertEqual(out, work_copy)
            self.assertTrue(os.path.exists(work_copy))
            orig_size = os.path.getsize(src)
            self.assertEqual(os.path.getsize(work_copy), orig_size)

            # Simulate yt-dlp shrinking working copy below 50%: helper must restore from source
            with open(work_copy, "w", encoding="utf-8") as wf:
                wf.write("# empty\n")
            out2 = dj_util.working_cookie_file(src)
            self.assertEqual(out2, work_copy)
            self.assertEqual(os.path.getsize(work_copy), orig_size)
        finally:
            dj_util._COOKIE_WORK_PATH = old_work
            dj_util._cookie_source_seen = old_seen


if __name__ == "__main__":
    unittest.main()
