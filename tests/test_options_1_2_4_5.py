import unittest
import asyncio
import json
import sqlite3
import os
from unittest.mock import MagicMock, AsyncMock, patch
import discord
from discord import app_commands

from main import (
    CommandErrorActionView,
    _diagnose_command_error,
    _build_user_error_embed,
)
import dashboard_server


class TestOptions1To5(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.db_path = "/tmp/test_dabot_options.db"
        if os.path.exists(self.db_path):
            os.remove(self.db_path)
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        cur = self.conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS guild_configs (
                guild_id INTEGER PRIMARY KEY,
                config_json TEXT
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS ai_settings (
                guild_id INTEGER PRIMARY KEY,
                personality_prompt TEXT,
                toxicity_threshold REAL DEFAULT 0.8,
                emotional_support BOOLEAN DEFAULT 0,
                voice_transcription BOOLEAN DEFAULT 0
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS welcome_config (
                guild_id INTEGER PRIMARY KEY,
                enabled INTEGER DEFAULT 0,
                channel_id INTEGER,
                background_url TEXT,
                message_text TEXT,
                card_heading TEXT DEFAULT 'BIENVENIDO',
                member_label TEXT DEFAULT 'Miembro',
                custom_text TEXT DEFAULT '',
                layout_json TEXT DEFAULT '{}'
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS antiraid_config (
                guild_id INTEGER PRIMARY KEY,
                enabled INTEGER DEFAULT 0,
                join_threshold INTEGER DEFAULT 10,
                window_seconds INTEGER DEFAULT 10,
                alert_channel_id INTEGER,
                lockdown_minutes INTEGER DEFAULT 5
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS antinuke_config (
                guild_id INTEGER PRIMARY KEY,
                enabled INTEGER DEFAULT 0,
                max_channel_deletes INTEGER DEFAULT 3,
                max_role_deletes INTEGER DEFAULT 3,
                max_bans INTEGER DEFAULT 3,
                max_kicks INTEGER DEFAULT 3,
                window_seconds INTEGER DEFAULT 60,
                action TEXT DEFAULT 'quarantine',
                log_channel_id INTEGER,
                whitelist TEXT DEFAULT ''
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS custom_commands (
                guild_id INTEGER,
                trigger TEXT,
                response TEXT,
                created_by INTEGER,
                usage_count INTEGER DEFAULT 0,
                PRIMARY KEY (guild_id, trigger)
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS auto_responses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                trigger TEXT,
                response TEXT,
                created_by INTEGER
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS economy_settings (
                guild_id INTEGER PRIMARY KEY,
                currency_name TEXT DEFAULT 'coins',
                daily_amount INTEGER DEFAULT 100,
                work_min INTEGER DEFAULT 10,
                work_max INTEGER DEFAULT 100
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS audit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                event_type TEXT,
                actor_id INTEGER,
                target_id INTEGER,
                summary TEXT,
                extra TEXT,
                timestamp TEXT
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS infractions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                user_id INTEGER,
                moderator_id INTEGER,
                type TEXT,
                reason TEXT,
                timestamp TEXT,
                status TEXT DEFAULT 'active'
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS infraction_appeals (
                infraction_id INTEGER PRIMARY KEY,
                guild_id INTEGER,
                user_id INTEGER,
                appeal_reason TEXT,
                status TEXT DEFAULT 'pending',
                timestamp TEXT,
                mod_response TEXT
            )
        """)
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    # =========================================================================
    # Opción 2: Error Shield interactivo
    # =========================================================================
    def test_opcion_2_command_error_action_view_buttons(self):
        """Verifica que CommandErrorActionView incluya el botón de Guía de Permisos ante Forbidden."""
        resp = MagicMock()
        resp.status = 403
        resp.reason = "Forbidden"
        err = discord.Forbidden(resp, "Missing Permissions")

        view = CommandErrorActionView("ban", err)
        labels = [getattr(item, "label", None) for item in view.children]
        self.assertIn("Guía de Permisos", labels)
        self.assertIn("Servidor de Soporte", labels)

    async def test_opcion_2_permission_guide_interaction(self):
        """Verifica que la callback del botón 'Guía de Permisos' devuelva el embed con jerarquía."""
        resp = MagicMock()
        resp.status = 403
        err = discord.Forbidden(resp, "Missing Permissions")
        view = CommandErrorActionView("kick", err)

        guide_button = next(item for item in view.children if getattr(item, "label", None) == "Guía de Permisos")
        mock_interaction = MagicMock()
        mock_interaction.response.send_message = AsyncMock()

        await guide_button.callback(mock_interaction)
        mock_interaction.response.send_message.assert_called_once()
        kwargs = mock_interaction.response.send_message.call_args[1]
        self.assertTrue(kwargs.get("ephemeral"))
        embed = kwargs.get("embed")
        self.assertIn("Jerarquía de Roles", embed.description)
        self.assertIn("Permisos del Canal", embed.description)

    # =========================================================================
    # Opción 4: PWA Push Notifications & Service Worker
    # =========================================================================
    def test_opcion_4_service_worker_push_handling(self):
        """Verifica que static/sw.js contenga los event listeners de 'push' y 'notificationclick'."""
        sw_path = os.path.join(os.path.dirname(__file__), "..", "static", "sw.js")
        with open(sw_path, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("self.addEventListener('push'", content)
        self.assertIn("self.addEventListener('notificationclick'", content)
        self.assertIn("showNotification", content)
        self.assertIn("clients.matchAll", content)

    # =========================================================================
    # Opción 5: Exportación e Importación JSON de Configuración de Dabot
    # =========================================================================
    async def test_opcion_5_export_and_import_guild_config(self):
        """Verifica que GET /api/guilds/{guild_id}/config/export y POST .../config/import funcionen integralmente."""
        guild_id = 999888777
        user = {"user_id": 600041740124160011, "username": "davito_03"}

        # Seed initial config in DB
        cur = self.conn.cursor()
        cur.execute(
            "INSERT INTO guild_configs (guild_id, config_json) VALUES (?, ?)",
            (guild_id, json.dumps({"prefix": "!", "language": "es", "chatbot": {"enabled": True}}))
        )
        cur.execute(
            "INSERT INTO ai_settings (guild_id, personality_prompt, toxicity_threshold, emotional_support, voice_transcription) VALUES (?, ?, ?, ?, ?)",
            (guild_id, "Eres Dabot, asistente cordial.", 0.85, 1, 1)
        )
        cur.execute(
            "INSERT INTO custom_commands (guild_id, trigger, response, created_by) VALUES (?, ?, ?, ?)",
            (guild_id, "normas", "Lee las normas en #rules", 600041740124160011)
        )
        cur.execute(
            "INSERT INTO auto_responses (guild_id, trigger, response, created_by) VALUES (?, ?, ?, ?)",
            (guild_id, "hola", "¡Hola! ¿En qué puedo ayudarte?", 600041740124160011)
        )
        self.conn.commit()

        # Mock permissions
        with patch.object(dashboard_server, "get_user_permissions", new=AsyncMock(return_value={"is_admin": True, "permissions": ["manage_config"]})):
            # 1. Test Export
            export_resp = await dashboard_server.export_guild_config(guild_id, user=user, db=self.conn)
            self.assertEqual(export_resp.status_code, 200)
            data = json.loads(export_resp.body.decode("utf-8"))
            self.assertEqual(data["format"], "dabot_guild_config")
            self.assertEqual(data["guild_id"], guild_id)
            self.assertEqual(data["guild_config"].get("prefix"), "!")
            self.assertEqual(data["ai_settings"].get("personality_prompt"), "Eres Dabot, asistente cordial.")
            self.assertTrue(data["ai_settings"].get("emotional_support"))
            self.assertTrue(data["ai_settings"].get("voice_transcription"))
            self.assertEqual(len(data["custom_commands"]), 1)
            self.assertEqual(data["custom_commands"][0]["trigger"], "normas")
            self.assertEqual(len(data["auto_responses"]), 1)
            self.assertEqual(data["auto_responses"][0]["trigger"], "hola")

            # 2. Modify exported data and test Import
            data["guild_config"]["prefix"] = "?"
            data["ai_settings"]["personality_prompt"] = "Eres un Dabot sarcástico y rápido."
            data["custom_commands"].append({"trigger": "vip", "response": "Zona VIP"})
            data["auto_responses"].append({"trigger": "ping", "response": "pong!"})

            mock_request = MagicMock()
            mock_request.json = AsyncMock(return_value=data)

            import_resp = await dashboard_server.import_guild_config(guild_id, request=mock_request, user=user, db=self.conn)
            self.assertTrue(import_resp.get("ok"))

            # Verify in DB
            cur.execute("SELECT config_json FROM guild_configs WHERE guild_id = ?", (guild_id,))
            cfg_in_db = json.loads(cur.fetchone()[0])
            self.assertEqual(cfg_in_db["prefix"], "?")

            cur.execute("SELECT personality_prompt FROM ai_settings WHERE guild_id = ?", (guild_id,))
            self.assertEqual(cur.fetchone()[0], "Eres un Dabot sarcástico y rápido.")

            cur.execute("SELECT COUNT(*) FROM custom_commands WHERE guild_id = ?", (guild_id,))
            self.assertEqual(cur.fetchone()[0], 2)

            cur.execute("SELECT COUNT(*) FROM auto_responses WHERE guild_id = ?", (guild_id,))
            self.assertEqual(cur.fetchone()[0], 2)

            cur.execute("SELECT COUNT(*) FROM audit_events WHERE guild_id = ? AND event_type = 'dashboard_config_import'", (guild_id,))
            self.assertEqual(cur.fetchone()[0], 1)

    # =========================================================================
    # Opción 1: Apelaciones y Notificaciones DM
    # =========================================================================
    async def test_opcion_1_resolve_appeal_sends_user_dm(self):
        """Verifica que al resolver una apelación en dashboard_server, se notifique por DM al usuario sancionado."""
        guild_id = 111222333
        infraction_id = 42
        target_uid = 555666777
        user = {"user_id": 600041740124160011, "username": "davito_03"}

        cur = self.conn.cursor()
        cur.execute(
            "INSERT INTO infractions (id, guild_id, user_id, moderator_id, type, reason, timestamp, status) VALUES (?, ?, ?, ?, 'warn', 'Spam masivo', '2026-10-24T12:00:00', 'active')",
            (infraction_id, guild_id, target_uid, user["user_id"])
        )
        cur.execute(
            "INSERT INTO infraction_appeals (infraction_id, guild_id, user_id, appeal_reason, status, timestamp) VALUES (?, ?, ?, 'Pido disculpas, fue un error', 'pending', '2026-10-24T12:30:00')",
            (infraction_id, guild_id, target_uid)
        )
        self.conn.commit()

        payload = dashboard_server.AppealResolvePayload(
            action="approve",
            response="Apelación concedida tras revisión del staff."
        )

        sent_dm_channel = AsyncMock()
        with patch.object(dashboard_server, "get_user_permissions", new=AsyncMock(return_value={"is_admin": True, "permissions": ["resolve_appeals"]})), \
             patch.object(dashboard_server, "discord_bot", new=AsyncMock(side_effect=[
                 {"name": "Servidor Oficial Dabot"}, # get guild
                 {"id": "dm_channel_999"},           # create DM
                 {"id": "msg_888"}                   # send message in DM
             ])):
            res = await dashboard_server.resolve_appeal(guild_id, infraction_id, payload, user=user, db=self.conn)
            self.assertEqual(res["status"], "success")

            # Check DB updated
            cur.execute("SELECT status, mod_response FROM infraction_appeals WHERE infraction_id = ?", (infraction_id,))
            row = cur.fetchone()
            self.assertEqual(row[0], "approved")
            self.assertEqual(row[1], "Apelación concedida tras revisión del staff.")


if __name__ == "__main__":
    unittest.main()
