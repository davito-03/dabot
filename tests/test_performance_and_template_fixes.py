import unittest
import asyncio
import time
from unittest.mock import MagicMock, AsyncMock, patch
import discord
from discord import app_commands

from cogs.server_templates import apply_template, ServerTemplates
import dashboard_server


class TestPerformanceAndTemplateFixes(unittest.IsolatedAsyncioTestCase):

    async def test_01_template_apply_does_not_delete_interaction_channel(self):
        """Verifica que si el canal residual es donde se ejecutó la interacción, no se elimine."""
        mock_guild = MagicMock()
        ch1 = MagicMock()
        ch1.id = 111
        ch1.name = "general"
        ch1.category = None
        ch1.delete = AsyncMock()

        ch2 = MagicMock()
        ch2.id = 222
        ch2.name = "general"
        ch2.category = None
        ch2.delete = AsyncMock()

        mock_guild.text_channels = [ch1, ch2]
        mock_guild.roles = []
        mock_guild.categories = []
        mock_guild.default_role = MagicMock()
        mock_guild.me = MagicMock()
        mock_guild.id = 12345

        tpl = {
            "id": "gaming",
            "name": "Gaming",
            "roles": [],
            "categories": []
        }
        mock_logger = MagicMock()

        # ch1 is the interaction channel
        with patch("cogs.server_templates.save_template_config"), \
             patch("cogs.server_templates._post_starter_messages", new=AsyncMock()):
            await apply_template(mock_guild, tpl, mock_logger, bot=None, interaction_channel_id=111)

        # ch1 (111) must NOT be deleted, ch2 (222) can be deleted
        ch1.delete.assert_not_called()
        ch2.delete.assert_called_once()

    async def test_02_template_apply_handles_404_not_found_followup(self):
        """Verifica que si interaction.followup.send da 404 (código 10008), se envíe por DM sin crashear."""
        mock_bot = MagicMock()
        cog = ServerTemplates(mock_bot)

        mock_interaction = MagicMock()
        mock_interaction.channel_id = 111
        mock_interaction.response.defer = AsyncMock()
        mock_interaction.user.id = 999
        mock_interaction.user.send = AsyncMock()

        resp = MagicMock()
        resp.status = 404
        mock_interaction.followup.send = AsyncMock(side_effect=discord.NotFound(resp, "Unknown Message"))

        plantilla_choice = MagicMock()
        plantilla_choice.value = "gaming"

        with patch("cogs.server_templates.resolve_template", return_value={"id": "gaming", "name": "Gaming"}), \
             patch("cogs.server_templates.apply_template", new=AsyncMock(return_value={"roles": 5, "channels": 8})):
            # Should not raise exception
            await cog.template_apply.callback(cog, mock_interaction, plantilla_choice, idioma="es")

        # Fallback to DM must be invoked
        mock_interaction.user.send.assert_called_once()
        sent_text = mock_interaction.user.send.call_args[0][0]
        self.assertIn("Gaming", sent_text)
        self.assertIn("5 roles", sent_text)

    async def test_03_cache_headers_for_static_and_html(self):
        """Verifica que los assets estáticos se sirvan con cache público y las páginas con no-cache."""
        from starlette.testclient import TestClient
        client = TestClient(dashboard_server.app)

        # Static asset with ?v=
        res_static = client.get("/static/js/dashboard/core.js?v=9.0")
        self.assertEqual(res_static.status_code, 200)
        self.assertIn("public", res_static.headers.get("Cache-Control", ""))
        self.assertIn("604800", res_static.headers.get("Cache-Control", ""))
        self.assertIn("public", res_static.headers.get("CDN-Cache-Control", ""))

        # Static asset without ?v=
        res_static_nov = client.get("/static/js/dashboard/core.js")
        self.assertEqual(res_static_nov.status_code, 200)
        self.assertIn("public", res_static_nov.headers.get("Cache-Control", ""))
        self.assertIn("86400", res_static_nov.headers.get("Cache-Control", ""))

        # HTML page
        res_html = client.get("/dashboard", follow_redirects=False)
        self.assertIn("no-cache", res_html.headers.get("Cache-Control", ""))
        self.assertIn("must-revalidate", res_html.headers.get("Cache-Control", ""))

    async def test_04_roles_micro_cache(self):
        """Verifica que fetch_guild_roles use la caché en memoria y no llame a Discord dos veces."""
        dashboard_server._roles_cache.clear()
        mock_roles = [{"id": "1", "name": "Admin"}]

        with patch.object(dashboard_server, "discord_request", new=AsyncMock(return_value=mock_roles)) as mock_req:
            res1 = await dashboard_server.fetch_guild_roles(123)
            self.assertEqual(res1, mock_roles)
            self.assertEqual(mock_req.call_count, 1)

            # Second call within TTL
            res2 = await dashboard_server.fetch_guild_roles(123)
            self.assertEqual(res2, mock_roles)
            # Must NOT call discord_request again
            self.assertEqual(mock_req.call_count, 1)


if __name__ == "__main__":
    unittest.main()
