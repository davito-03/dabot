"""Tests verifying Discord global slash tree budget, subgroup consolidation, and permissions."""

import asyncio
import os
import tempfile
import types
import unittest

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

os.environ.setdefault("DISCORD_TOKEN", "dummy")
os.environ.setdefault("SUPER_OWNER_ID", "1")

from utils.config import ConfigManager
from utils.database import Database
from utils.i18n import I18n
from utils.permissions import patch_permissions


class TestSlashTreeBudget(unittest.TestCase):
    def test_global_slash_tree_budget_and_consolidations(self):
        async def _run():
            fd, db_path = tempfile.mkstemp(suffix=".db", prefix="test_slash_budget_")
            os.close(fd)
            old_db_env = os.environ.get("DATABASE_PATH")
            os.environ["DATABASE_PATH"] = db_path

            try:
                patch_permissions(1)
                bot = commands.Bot(command_prefix="!", intents=discord.Intents.default(), help_command=None)
                bot.super_owner_id = 1
                bot.session = aiohttp.ClientSession()
                bot.db = Database()
                bot.db.db_name = db_path
                await bot.db.setup()
                bot.config = ConfigManager(bot)
                bot.i18n = I18n(bot)

                self.assertFalse(os.path.exists("cogs/roles.py"), "cogs/roles.py should remain removed in favor of utils/roles_ui.py")

                failed = []
                for filename in sorted(os.listdir("./cogs")):
                    if not filename.endswith(".py"):
                        continue
                    try:
                        await bot.load_extension(f"cogs.{filename[:-3]}")
                    except Exception as exc:
                        failed.append((filename, repr(exc)))

                self.assertEqual(failed, [], f"Failed extensions: {failed}")

                roots = bot.tree.get_commands()
                self.assertLessEqual(len(roots), 85, f"Slash budget exceeded target ceiling: {len(roots)}/100")

                root_names = {c.name for c in roots}
                for retired in (
                    "np", "resumen", "analyze", "backup", "minigame",
                    "achievements", "logros", "duelo", "galeria", "playnext",
                    "antilinks", "antinuke", "antiraid", "aimod",
                    "nativemod", "quarantine", "radar", "autoroles", "roleshop", "roles"  # roles must be present!
                ):
                    if retired == "roles":
                        self.assertIn("roles", root_names)
                    else:
                        self.assertNotIn(retired, root_names, f"Retired slash root still registered: /{retired}")

                for kept in ("play", "security", "roles", "game", "misiones", "musica", "fm", "ai"):
                    self.assertIn(kept, root_names)

                sec = bot.tree.get_command("security")
                self.assertIsInstance(sec, app_commands.Group)
                sec_children = {c.name for c in sec.commands}
                self.assertEqual(
                    sec_children,
                    {"aimod", "antilinks", "antinuke", "antiraid", "nativemod", "quarantine", "radar"},
                )

                roles = bot.tree.get_command("roles")
                self.assertIsInstance(roles, app_commands.Group)
                self.assertEqual({c.name for c in roles.commands}, {"autoroles", "tienda"})

                game = bot.tree.get_command("game")
                self.assertIsInstance(game, app_commands.Group)
                for sub in ("wordle", "hangman", "battle", "duelo"):
                    self.assertIn(sub, {c.name for c in game.commands})

                misiones = bot.tree.get_command("misiones")
                self.assertIsInstance(misiones, app_commands.Group)
                for sub in ("diarias", "reclamar", "logros", "titulo", "galeria", "vitrina"):
                    self.assertIn(sub, {c.name for c in misiones.commands})

                for cmd in roots:
                    payload = cmd.to_dict(bot.tree)
                    self.assertIsInstance(payload, dict)
                    if isinstance(cmd, app_commands.Group):
                        self.assertLessEqual(len(cmd.commands), 25, f"/{cmd.name} exceeds 25 children")
                        for sub in cmd.commands:
                            if isinstance(sub, app_commands.Group):
                                self.assertLessEqual(
                                    len(sub.commands),
                                    25,
                                    f"/{cmd.name} {sub.name} exceeds 25 children",
                                )

                # Verify PermissionGroup enforcement inside /security
                antiraid_status = sec.get_command("antiraid").get_command("status")
                non_admin_user = types.SimpleNamespace(id=222222, roles=[])
                non_admin_inter = types.SimpleNamespace(
                    client=bot,
                    user=non_admin_user,
                    guild=None,
                    guild_id=None,
                    channel=None,
                    permissions=discord.Permissions.none(),
                )
                with self.assertRaises(app_commands.MissingPermissions):
                    await antiraid_status._check_can_run(non_admin_inter)

                admin_inter = types.SimpleNamespace(
                    client=bot,
                    user=non_admin_user,
                    guild=None,
                    guild_id=None,
                    channel=None,
                    permissions=discord.Permissions(manage_guild=True),
                )
                self.assertTrue(await antiraid_status._check_can_run(admin_inter))

                # Nadie sin permisos puede usar los comandos de seguridad ni los de gestión de roles.
                def walk(group):
                    for item in group.commands:
                        if isinstance(item, app_commands.Group):
                            yield from walk(item)
                        else:
                            yield item

                guarded = list(walk(sec)) + [
                    c for c in walk(roles) if c.qualified_name not in ("roles tienda buy", "roles tienda list")
                ]
                self.assertGreater(len(guarded), 30)
                for command in guarded:
                    with self.assertRaises(app_commands.CheckFailure, msg=command.qualified_name):
                        if await command._check_can_run(non_admin_inter) is False:
                            raise app_commands.CheckFailure(command.qualified_name)

                for ext in list(bot.extensions):
                    try:
                        await bot.unload_extension(ext)
                    except Exception:
                        pass
                await bot.session.close()
                await bot.db.close()
            finally:
                if old_db_env is None:
                    os.environ.pop("DATABASE_PATH", None)
                else:
                    os.environ["DATABASE_PATH"] = old_db_env
                for suffix in ("", "-wal", "-shm"):
                    if os.path.exists(db_path + suffix):
                        os.remove(db_path + suffix)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
