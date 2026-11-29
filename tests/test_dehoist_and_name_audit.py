import unittest
from unittest.mock import MagicMock, AsyncMock
from cogs.antiraid import AntiRaid

class TestDehoistAndNameAudit(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = MagicMock()
        self.bot.db = MagicMock()
        self.cog = AntiRaid(self.bot)

    async def test_audit_name_disabled_by_default_antiraid_off(self):
        """Si antiraid está deshabilitado (enabled=0), nunca renombra al miembro."""
        member = MagicMock()
        member.bot = False
        member.guild.id = 1394312233810395146
        member.guild_permissions.administrator = False
        member.guild_permissions.manage_guild = False
        member.display_name = "!mr.eskeleto"
        member.edit = AsyncMock()

        # En la BD está con enabled=0, dehoist_enabled=0
        self.bot.db.fetch = AsyncMock(return_value=(0, 0))

        result = await self.cog._audit_member_name(member)
        self.assertFalse(result)
        member.edit.assert_not_called()

    async def test_audit_name_disabled_when_dehoist_off_even_if_antiraid_on(self):
        """Incluso si antiraid está activado (enabled=1), si dehoist_enabled=0 nunca renombra."""
        member = MagicMock()
        member.bot = False
        member.guild.id = 999999
        member.guild_permissions.administrator = False
        member.guild_permissions.manage_guild = False
        member.display_name = "!troll_name"
        member.edit = AsyncMock()

        # antiraid enabled=1, pero dehoist_enabled=0
        self.bot.db.fetch = AsyncMock(return_value=(1, 0))

        result = await self.cog._audit_member_name(member)
        self.assertFalse(result)
        member.edit.assert_not_called()

    async def test_audit_name_allows_dots_and_dashes_as_regular_characters(self):
        """Los caracteres '.' y '-' o '_' no deben ser considerados dehoist abusivo."""
        member = MagicMock()
        member.bot = False
        member.guild.id = 999999
        member.guild_permissions.administrator = False
        member.guild_permissions.manage_guild = False
        member.display_name = ".alex"
        member.edit = AsyncMock()

        # Ambos activados
        self.bot.db.fetch = AsyncMock(return_value=(1, 1))

        result = await self.cog._audit_member_name(member)
        self.assertFalse(result)
        member.edit.assert_not_called()

    async def test_antiraid_dehoist_toggle_command(self):
        """Verifica que el comando /antiraid dehoist inserte/actualice dehoist_enabled."""
        interaction = MagicMock()
        interaction.guild.id = 1394312233810395146
        interaction.response.send_message = AsyncMock()
        self.bot.db.execute = AsyncMock()

        await self.cog.antiraid_dehoist.callback(self.cog, interaction, activar=True)
        self.bot.db.execute.assert_called_once()
        query = self.bot.db.execute.call_args[0][0]
        args = self.bot.db.execute.call_args[0][1:]
        self.assertIn("dehoist_enabled", query)
        self.assertEqual(args[0], 1394312233810395146)
        self.assertEqual(args[1], 1)
        interaction.response.send_message.assert_called_once()

if __name__ == "__main__":
    unittest.main()
