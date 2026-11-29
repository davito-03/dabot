import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
import discord
from discord.ext import commands

from cogs.moderation import Moderation
import main


class TestTempbanAndWebhookResource(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = MagicMock(spec=commands.Bot)
        self.bot.super_owner_id = 999999
        self.bot.db = MagicMock()
        self.bot.db.execute = AsyncMock()
        self.bot.db.fetch_all = AsyncMock(return_value=[])
        self.bot.db.fetch = AsyncMock(return_value=None)
        self.bot.config = MagicMock()
        self.bot.config.get = MagicMock(return_value={})
        self.cog = Moderation(self.bot)

    async def asyncTearDown(self):
        if hasattr(self.cog, "tempban_checker") and self.cog.tempban_checker.is_running():
            self.cog.tempban_checker.cancel()

    def test_webhook_message_has_resource(self):
        """Verify WebhookMessage has .resource attribute to prevent AttributeError in discord.py Context.send."""
        main._install_interaction_localization()
        self.assertTrue(hasattr(discord.WebhookMessage, "resource"))
        wm = discord.WebhookMessage.__new__(discord.WebhookMessage)
        self.assertIsNone(wm.resource)

    async def test_tempban_bot_missing_permissions(self):
        """Verify tempban aborts cleanly when bot lacks ban_members permission."""
        ctx = MagicMock(spec=commands.Context)
        ctx.guild = MagicMock(spec=discord.Guild)
        ctx.author = MagicMock(spec=discord.Member)
        ctx.author.id = 111
        ctx.author.top_role = MagicMock()
        ctx.author.top_role.__ge__ = MagicMock(return_value=True)

        ctx.guild.me = MagicMock(spec=discord.Member)
        ctx.guild.me.top_role = MagicMock()
        # Bot lacks ban_members permission
        ctx.guild.me.guild_permissions.ban_members = False

        member = MagicMock(spec=discord.Member)
        member.id = 222
        member.top_role = MagicMock()
        # member role is lower than author and bot
        member.top_role.__ge__ = MagicMock(return_value=False)

        ctx.interaction = None
        ctx.send = AsyncMock()

        await self.cog.tempban.callback(self.cog, ctx, member, "1d", reason="test")

        # Bot should not have attempted to ban or write to DB
        member.ban.assert_not_called()
        self.bot.db.execute.assert_not_called()
        ctx.send.assert_called_once()
        sent_msg = ctx.send.call_args[0][0]
        self.assertIn("No tengo permisos para banear miembros", sent_msg)

    async def test_tempban_role_hierarchy(self):
        """Verify tempban aborts cleanly when member role is equal or higher than bot's."""
        ctx = MagicMock(spec=commands.Context)
        ctx.guild = MagicMock(spec=discord.Guild)
        ctx.author = MagicMock(spec=discord.Member)
        ctx.author.id = 111
        ctx.author.top_role = MagicMock()
        ctx.author.top_role.__ge__ = MagicMock(return_value=True)

        ctx.guild.me = MagicMock(spec=discord.Member)
        ctx.guild.me.top_role = MagicMock()
        ctx.guild.me.guild_permissions.ban_members = True

        member = MagicMock(spec=discord.Member)
        member.id = 222
        member.top_role = MagicMock()
        # Member role >= bot role: True
        ctx.guild.me.top_role.__le__ = MagicMock(return_value=True)
        member.top_role.__ge__ = MagicMock(side_effect=lambda other: other == ctx.guild.me.top_role)

        ctx.interaction = None
        ctx.send = AsyncMock()

        await self.cog.tempban.callback(self.cog, ctx, member, "1d", reason="test")

        member.ban.assert_not_called()
        self.bot.db.execute.assert_not_called()
        ctx.send.assert_called_once()
        sent_msg = ctx.send.call_args[0][0]
        self.assertIn("igual o superior al mío", sent_msg)

    async def test_tempban_forbidden_handling_without_orphan_db(self):
        """Verify if member.ban raises Forbidden, no orphaned db record is created."""
        ctx = MagicMock(spec=commands.Context)
        ctx.guild = MagicMock(spec=discord.Guild)
        ctx.guild.id = 12345
        ctx.author = MagicMock(spec=discord.Member)
        ctx.author.id = 111
        ctx.author.top_role = MagicMock()
        ctx.author.top_role.__ge__ = MagicMock(return_value=True)

        ctx.guild.me = MagicMock(spec=discord.Member)
        ctx.guild.me.top_role = MagicMock()
        ctx.guild.me.guild_permissions.ban_members = True

        member = MagicMock(spec=discord.Member)
        member.id = 222
        member.display_name = "TargetUser"
        member.top_role = MagicMock()
        member.top_role.__ge__ = MagicMock(return_value=False)

        # Discord API raises Forbidden
        resp_mock = MagicMock()
        resp_mock.status = 403
        member.ban = AsyncMock(side_effect=discord.Forbidden(resp_mock, "Missing Permissions"))

        ctx.interaction = None
        ctx.send = AsyncMock()

        self.cog.send_dm_notification = AsyncMock(return_value="sent")

        await self.cog.tempban.callback(self.cog, ctx, member, "1d", reason="test")

        # DB execute should not have been called because ban failed!
        self.bot.db.execute.assert_not_called()
        ctx.send.assert_called_once()
        sent_msg = ctx.send.call_args[0][0]
        self.assertIn("Error de permisos (403)", sent_msg)

    def test_bot_invite_permissions_is_administrator(self):
        """Verify default bot invite permissions request Administrator (8)."""
        from utils.helpers import BOT_INVITE_PERMISSIONS, invite_url
        self.assertEqual(BOT_INVITE_PERMISSIONS, 8)
        self.assertTrue(discord.Permissions(BOT_INVITE_PERMISSIONS).administrator)
        url = invite_url("1413169797759238244")
        self.assertIn("permissions=8", url)

    async def test_on_guild_join_notifies_owner_when_lacking_admin(self):
        """Verify on_guild_join alerts channel and owner if bot lacks Administrator."""
        guild = MagicMock(spec=discord.Guild)
        guild.id = 999123
        guild.name = "TestGuild"
        guild.owner_id = 888123
        guild.owner = MagicMock(spec=discord.Member)
        guild.owner.send = AsyncMock()

        guild.me = MagicMock(spec=discord.Member)
        guild.me.guild_permissions.administrator = False

        welcome_channel = MagicMock(spec=discord.TextChannel)
        welcome_channel.send = AsyncMock()
        welcome_channel.permissions_for = MagicMock(return_value=MagicMock(send_messages=True))
        guild.system_channel = welcome_channel
        guild.text_channels = [welcome_channel]

        with patch.object(main.bot.db, "fetch", AsyncMock(return_value=None)), \
             patch.object(main.bot.config, "load_config", MagicMock()):
            await main.on_guild_join(guild)

        # Welcome message in channel must include admin warning
        welcome_channel.send.assert_called_once()
        chan_embed = welcome_channel.send.call_args[1]["embed"]
        has_admin_field = any("Administrador" in f.name for f in chan_embed.fields)
        self.assertTrue(has_admin_field)

        # Owner must receive DM warning
        guild.owner.send.assert_called_once()
        owner_embed = guild.owner.send.call_args[1]["embed"]
        self.assertIn("no tiene permisos de Administrador", owner_embed.description)

    async def test_on_guild_join_notifies_owner_when_hierarchy_is_low(self):
        """Verify on_guild_join alerts if bot's role is lower than custom roles."""
        guild = MagicMock(spec=discord.Guild)
        guild.id = 999124
        guild.name = "TestGuildHierarchy"
        guild.owner_id = 888124
        guild.owner = MagicMock(spec=discord.Member)
        guild.owner.send = AsyncMock()

        # Bot has admin, but its role position is 1
        guild.me = MagicMock(spec=discord.Member)
        guild.me.guild_permissions.administrator = True
        bot_role = MagicMock(spec=discord.Role)
        bot_role.position = 1
        guild.me.top_role = bot_role

        # There is a custom member role at position 5
        custom_role = MagicMock(spec=discord.Role)
        custom_role.position = 5
        custom_role.managed = False
        custom_role.is_default = MagicMock(return_value=False)

        guild.roles = [custom_role, bot_role]

        welcome_channel = MagicMock(spec=discord.TextChannel)
        welcome_channel.send = AsyncMock()
        welcome_channel.permissions_for = MagicMock(return_value=MagicMock(send_messages=True))
        guild.system_channel = welcome_channel
        guild.text_channels = [welcome_channel]

        with patch.object(main.bot.db, "fetch", AsyncMock(return_value=None)), \
             patch.object(main.bot.config, "load_config", MagicMock()):
            await main.on_guild_join(guild)

        welcome_channel.send.assert_called_once()
        chan_embed = welcome_channel.send.call_args[1]["embed"]
        has_hierarchy_field = any("Jerarquía" in f.name for f in chan_embed.fields)
        self.assertTrue(has_hierarchy_field)

        guild.owner.send.assert_called_once()
        owner_embed = guild.owner.send.call_args[1]["embed"]
        self.assertIn("Jerarquía de Roles", owner_embed.description)


if __name__ == "__main__":
    unittest.main()
