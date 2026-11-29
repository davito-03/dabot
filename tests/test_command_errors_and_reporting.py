import unittest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch
import discord
from discord.ext import commands
from discord import app_commands

from main import (
    _diagnose_command_error,
    _build_user_error_embed,
    dispatch_command_error_report,
    on_app_command_error,
    on_command_error,
    ERROR_REPORT_GUILD_ID,
    ERROR_REPORT_CHANNEL_ID
)


class TestCommandErrorsAndReporting(unittest.IsolatedAsyncioTestCase):

    def test_01_diagnose_cooldown(self):
        cooldown = MagicMock()
        err = app_commands.CommandOnCooldown(cooldown, retry_after=12.5)
        what, why, how = _diagnose_command_error(err, "play")
        self.assertIn("enfriamiento", what.lower())
        self.assertIn("12.5", how)

    def test_02_diagnose_forbidden(self):
        resp = MagicMock()
        resp.status = 403
        resp.reason = "Forbidden"
        err = discord.Forbidden(resp, "Missing Permissions")
        what, why, how = _diagnose_command_error(err, "ban")
        self.assertIn("403 forbidden", what.lower())
        self.assertIn("roles", how.lower())
        self.assertIn("dabot", how.lower())

    def test_03_diagnose_missing_required_argument(self):
        param = MagicMock()
        param.name = "usuario"
        err = commands.MissingRequiredArgument(param)
        what, why, how = _diagnose_command_error(err, "warn")
        self.assertIn("faltan argumentos", what.lower())
        self.assertIn("usuario", why.lower())

    def test_04_diagnose_bot_missing_permissions(self):
        err = app_commands.BotMissingPermissions(["manage_messages", "ban_members"])
        what, why, how = _diagnose_command_error(err, "clear")
        self.assertIn("permisos insuficientes en dabot", what.lower())
        self.assertIn("manage_messages", why.lower())

    def test_05_build_user_error_embed(self):
        embed = _build_user_error_embed("kick", "Qué pasó", "Por qué falló", "Cómo arreglarlo")
        self.assertEqual(embed.title, "⚠️ Incidencia en el comando: `/kick`")
        self.assertEqual(len(embed.fields), 3)
        self.assertEqual(embed.fields[0].name, "📌 ¿Qué ha sucedido?")
        self.assertEqual(embed.fields[0].value, "Qué pasó")
        self.assertEqual(embed.fields[1].name, "❓ ¿Por qué ha fallado?")
        self.assertEqual(embed.fields[1].value, "Por qué falló")
        self.assertEqual(embed.fields[2].name, "💡 ¿Cómo solucionarlo?")
        self.assertEqual(embed.fields[2].value, "Cómo arreglarlo")

    async def test_06_dispatch_command_error_report(self):
        mock_guild = MagicMock()
        mock_guild.id = ERROR_REPORT_GUILD_ID
        mock_guild.name = "pruebas dabot"

        mock_channel = MagicMock()
        mock_channel.id = ERROR_REPORT_CHANNEL_ID
        mock_channel.send = AsyncMock()

        mock_bot = MagicMock()
        mock_bot.get_guild.return_value = mock_guild
        mock_guild.get_channel.return_value = mock_channel

        author = MagicMock()
        author.id = 600041740124160011
        author.name = "davito_03"

        guild_src = MagicMock()
        guild_src.id = 10001
        guild_src.name = "Servidor Origen"

        channel_src = MagicMock()
        channel_src.id = 20002
        channel_src.name = "general"

        err = ValueError("Error de prueba para reporte central")

        with patch("main.bot", mock_bot):
            dispatch_command_error_report("test_cmd", guild_src, channel_src, author, err)
            await asyncio.sleep(0.05)

        mock_channel.send.assert_called_once()
        sent_embed = mock_channel.send.call_args[1]["embed"]
        self.assertIn("Error de Comando Registrado", sent_embed.title)
        self.assertTrue(any(f.name == "🛠️ Comando" and "/test_cmd" in f.value for f in sent_embed.fields))
        self.assertTrue(any(f.name == "🏠 Servidor" and "Servidor Origen" in f.value for f in sent_embed.fields))
        self.assertTrue(any(f.name == "👤 Usuario" and "davito_03" in f.value for f in sent_embed.fields))

    async def test_07_on_app_command_error_ephemeral(self):
        interaction = MagicMock()
        interaction.command = MagicMock()
        interaction.command.qualified_name = "musica play"
        interaction.response = MagicMock()
        interaction.response.is_done.return_value = False
        interaction.response.send_message = AsyncMock()
        interaction.followup = MagicMock()
        interaction.followup.send = AsyncMock()
        interaction.guild = MagicMock()
        interaction.channel = MagicMock()
        interaction.user = MagicMock()

        err = app_commands.AppCommandError("Fallo simulado en slash")

        with patch("main.dispatch_command_error_report") as mock_dispatch:
            await on_app_command_error(interaction, err)

        interaction.response.send_message.assert_called_once()
        kwargs = interaction.response.send_message.call_args[1]
        self.assertTrue(kwargs.get("ephemeral"))
        self.assertIsInstance(kwargs.get("embed"), discord.Embed)
        mock_dispatch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
