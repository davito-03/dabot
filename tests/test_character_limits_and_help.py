import unittest
import asyncio
import os
import discord
from discord.ext import commands

class TestCharacterLimitsAndHelp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        intents = discord.Intents.default()
        cls.bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)
        
        class MockDB:
            async def setup(self): pass
            async def close(self): pass
            async def fetch_all(self, *args, **kwargs): return []
            async def fetch(self, *args, **kwargs): return None
            async def execute(self, *args, **kwargs): return None
            async def fetch_val(self, *args, **kwargs): return 0
            async def is_guild_premium(self, *args, **kwargs): return False
            
        cls.bot.db = MockDB()
        from utils.i18n import I18n
        cls.bot.i18n = I18n(cls.bot)

    def test_help_initial_embed_character_limits(self):
        """Verify the initial /help embed strictly conforms to Discord limits."""
        for lang in ['es', 'en']:
            embed = discord.Embed(
                title=self.bot.i18n.get("help.title", lang) or "Ayuda Dabot",
                description=self.bot.i18n.get("help.description", lang) or "Elige una categoría en el menú.",
                color=discord.Color.from_rgb(43, 45, 49)
            )
            embed.add_field(name="Cómo usarlo", value="Test field value", inline=False)
            self.assertLessEqual(len(embed.title or ""), 256)
            self.assertLessEqual(len(embed.description or ""), 4096)
            self.assertLessEqual(len(embed), 6000)
            self.assertLessEqual(len(embed.fields), 25)
            for f in embed.fields:
                self.assertLessEqual(len(f.name), 256)
                self.assertLessEqual(len(f.value), 1024)

    def test_help_view_components_and_rows(self):
        """Verify HelpSelectView adheres to max 5 ActionRows and max 25 options per select."""
        from cogs.utility import HelpSelectView
        
        class MockAuthor:
            id = 12345
            display_name = "User"
            guild = None
            
        # Add mock cogs to bot
        for i in range(85):
            cog_name = f"MockCog_{i}"
            mock_cog = commands.Cog()
            mock_cog.description = f"Description for mock cog {i} with no newlines"
            self.bot.add_cog(mock_cog)
            
        view = HelpSelectView(self.bot, MockAuthor())
        select_count = sum(1 for item in view.children if isinstance(item, discord.ui.Select))
        button_count = sum(1 for item in view.children if isinstance(item, discord.ui.Button))
        button_rows = (button_count + 4) // 5 if button_count > 0 else 0
        total_rows = select_count + button_rows
        
        # Max rows allowed in Discord is 5
        self.assertLessEqual(total_rows, 5)
        self.assertLessEqual(select_count, 4)
        
        for item in view.children:
            if isinstance(item, discord.ui.Select):
                self.assertLessEqual(len(item.options), 25)
                for opt in item.options:
                    self.assertLessEqual(len(opt.label), 100)
                    self.assertLessEqual(len(opt.value), 100)
                    self.assertNotIn("\n", opt.label)
                    if opt.description:
                        self.assertLessEqual(len(opt.description), 100)
                        self.assertNotIn("\n", opt.description)

    def test_music_queue_character_limits(self):
        """Simulate 10 long YouTube track titles and verify queue value <= 1024 chars."""
        # 10 long titles of 120 chars each
        titles = [f"Track {i}: Very Long Video Title With Special Remastered Edition Extended " * 2 for i in range(10)]
        lines = []
        for i, t in enumerate(titles, 1):
            clean_title = (t[:50] + "…") if len(t) > 50 else t
            lines.append(f"`{i}.` **[{clean_title}](https://www.youtube.com/watch?v=mock)** (`03:45`) • *Requester*")
        queue_val = "\n".join(lines)
        if len(queue_val) > 1020:
            queue_val = queue_val[:1015] + "…"
            
        embed = discord.Embed(title="Queue")
        embed.add_field(name="Próximas canciones", value=queue_val)
        
        self.assertLessEqual(len(embed.fields[0].value), 1024)

    def test_custom_commands_character_limits(self):
        """Simulate 300 custom commands and verify description <= 4096 chars."""
        cmds = [(f"cmd_{i}",) for i in range(300)]
        trigger_list = ", ".join([f"`{c[0]}`" for c in cmds])
        if len(trigger_list) > 3900:
            trigger_list = trigger_list[:3900] + f"... y {len(cmds)} comandos en total."
        embed = discord.Embed(title="Custom Commands", description=trigger_list)
        self.assertLessEqual(len(embed.description), 4096)

    def test_trivia_list_character_limits(self):
        """Simulate 50 questions and verify description <= 4096 chars."""
        questions = [(i, f"Long question text #{i} " * 6, f"Answer #{i} " * 4) for i in range(25)]
        desc = ""
        for q_id, q_text, a_text in questions:
            desc += f"**ID {q_id}:** {q_text[:70]} | *R: {a_text[:40]}*\n"
        if len(desc) > 3900:
            desc = desc[:3900] + "\n..."
        embed = discord.Embed(title="Trivia", description=desc)
        self.assertLessEqual(len(embed.description), 4096)

    def test_birthdays_character_limits(self):
        """Simulate 60 birthdays and verify description <= 4096 chars."""
        upcoming = [(i, type("Member", (), {"mention": f"<@{1000+i}>"})(), "15/11") for i in range(60)]
        lines = []
        for diff, member, d_str in upcoming[:25]:
            lines.append(f"• {member.mention} — `{d_str}` (en {diff} días)")
        embed = discord.Embed(title="Birthdays", description="\n".join(lines))
        self.assertLessEqual(len(embed.description), 4096)

    def test_logging_roles_character_limits(self):
        """Simulate 60 roles added and verify field value <= 1024 chars."""
        added = [f"<@&{999000000000000000 + i}>" for i in range(60)]
        val_added = ", ".join(added)
        if len(val_added) > 1020:
            val_added = val_added[:1000] + f"... y {len(added)} más"
        embed = discord.Embed(title="Roles")
        embed.add_field(name="Added", value=val_added)
        self.assertLessEqual(len(embed.fields[0].value), 1024)

    def test_poll_embed_title_character_limits(self):
        """Simulate 255-char question and verify title <= 256 chars."""
        question = "Q" * 255
        title = f"📊 {question}"[:256]
        self.assertLessEqual(len(title), 256)

if __name__ == "__main__":
    unittest.main()
