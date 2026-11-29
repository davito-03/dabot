import unittest
from unittest.mock import MagicMock
from cogs.bump import Promo, COOLDOWN_SECONDS, REWARD_XP, REWARD_COINS

class TestPromoCog(unittest.TestCase):
    def test_promo_initialization(self):
        bot = MagicMock()
        cog = Promo(bot)
        self.assertEqual(cog.bot, bot)
        self.assertEqual(COOLDOWN_SECONDS, 7200)
        self.assertEqual(REWARD_XP, 50)
        self.assertEqual(REWARD_COINS, 100)

    def test_promo_commands_registered(self):
        bot = MagicMock()
        cog = Promo(bot)
        # Check command names
        self.assertEqual(cog.promo_group.name, "promo")
        # /promo and /promo setup live in the group (the top-level aliases were
        # removed to stay under Discord's 100 global slash commands).
        sub = {c.name for c in cog.promo_group.commands}
        self.assertIn("setup", sub)
        self.assertTrue(hasattr(cog, "slash_promo"))
        self.assertTrue(hasattr(cog, "slash_promo_setup"))
        self.assertTrue(hasattr(cog, "prefix_promo"))

if __name__ == "__main__":
    unittest.main()
