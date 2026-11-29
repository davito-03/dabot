import unittest
from unittest.mock import MagicMock
import discord

from utils.config import DEFAULT_CONFIG
from cogs.tickets import is_ticket_staff_member


class TestTicketPermissions(unittest.TestCase):
    def setUp(self):
        self.bot = MagicMock()
        self.guild = MagicMock()
        self.guild.id = 12345
        self.guild.owner_id = 99999

    def test_default_config_includes_close_permission(self):
        self.assertIn("close_permission", DEFAULT_CONFIG["tickets"])
        self.assertEqual(DEFAULT_CONFIG["tickets"]["close_permission"], "everyone")

    def test_guild_owner_is_always_staff(self):
        member = MagicMock(spec=discord.Member)
        member.id = 99999
        member.guild = self.guild
        member.guild_permissions.administrator = False
        member.guild_permissions.manage_guild = False
        member.guild_permissions.manage_channels = False
        member.roles = []
        self.bot.config.get_config.return_value = {"staff_roles": ["Staff"]}

        self.assertTrue(is_ticket_staff_member(member, self.bot, self.guild.id))

    def test_administrator_is_always_staff(self):
        member = MagicMock(spec=discord.Member)
        member.id = 11111
        member.guild = self.guild
        member.guild_permissions.administrator = True
        member.guild_permissions.manage_guild = False
        member.guild_permissions.manage_channels = False
        member.roles = []
        self.bot.config.get_config.return_value = {"staff_roles": ["Staff"]}

        self.assertTrue(is_ticket_staff_member(member, self.bot, self.guild.id))

    def test_staff_role_name_matches(self):
        member = MagicMock(spec=discord.Member)
        member.id = 22222
        member.guild = self.guild
        member.guild_permissions.administrator = False
        member.guild_permissions.manage_guild = False
        member.guild_permissions.manage_channels = False
        
        role = MagicMock()
        role.id = 555
        role.name = "Moderator"
        member.roles = [role]

        self.bot.config.get_config.return_value = {"staff_roles": ["Moderator"]}
        self.assertTrue(is_ticket_staff_member(member, self.bot, self.guild.id))

    def test_staff_role_id_matches(self):
        member = MagicMock(spec=discord.Member)
        member.id = 33333
        member.guild = self.guild
        member.guild_permissions.administrator = False
        member.guild_permissions.manage_guild = False
        member.guild_permissions.manage_channels = False
        
        role = MagicMock()
        role.id = 777
        role.name = "CustomRole"
        member.roles = [role]

        self.bot.config.get_config.return_value = {"staff_role_ids": ["777"]}
        self.assertTrue(is_ticket_staff_member(member, self.bot, self.guild.id))

    def test_regular_member_is_not_staff(self):
        member = MagicMock(spec=discord.Member)
        member.id = 44444
        member.guild = self.guild
        member.guild_permissions.administrator = False
        member.guild_permissions.manage_guild = False
        member.guild_permissions.manage_channels = False
        
        role = MagicMock()
        role.id = 888
        role.name = "Member"
        member.roles = [role]

        self.bot.config.get_config.return_value = {
            "staff_roles": ["Staff", "Moderator"],
            "staff_role_ids": ["999"]
        }
        self.assertFalse(is_ticket_staff_member(member, self.bot, self.guild.id))


if __name__ == "__main__":
    unittest.main()
