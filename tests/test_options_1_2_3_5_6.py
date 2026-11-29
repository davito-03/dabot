import unittest
import asyncio
import datetime
import os
import json
import sqlite3
from unittest.mock import MagicMock, AsyncMock, patch
import discord

from utils.cloud_backup import verify_sqlite_integrity, create_backup_snapshot, list_local_backups
from utils import hijack as H
from cogs.stats import Stats
from cogs.streams import Streams
import dashboard_server


class TestOptions12356(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.test_dir = "/tmp/test_dabot_options"
        os.makedirs(self.test_dir, exist_ok=True)
        self.db_path = os.path.join(self.test_dir, "test.db")
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        cur = self.conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS stats_channels (
                channel_id INTEGER PRIMARY KEY,
                guild_id INTEGER,
                type TEXT,
                format TEXT,
                timezone TEXT
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS stream_alerts (
                guild_id INTEGER,
                channel_id INTEGER,
                platform TEXT,
                username TEXT,
                last_notified TEXT,
                PRIMARY KEY (guild_id, platform, username)
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS verified_guilds (
                guild_id INTEGER PRIMARY KEY
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS infractions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS cached_guilds (
                guild_id INTEGER PRIMARY KEY,
                name TEXT,
                icon TEXT,
                member_count INTEGER,
                updated_at TEXT
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS server_discovery (
                guild_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT DEFAULT '',
                icon TEXT,
                invite_url TEXT,
                invite_channel_id INTEGER,
                tags TEXT DEFAULT '',
                category TEXT DEFAULT 'General',
                member_count INTEGER DEFAULT 0,
                bump_count INTEGER DEFAULT 0,
                last_bump_at TEXT,
                last_bump_user_id INTEGER,
                is_public INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        # Seed test data
        cur.execute("INSERT INTO verified_guilds (guild_id) VALUES (999001)")
        cur.execute("INSERT INTO infractions (guild_id) VALUES (999001)")
        cur.execute("INSERT INTO infractions (guild_id) VALUES (999001)")
        cur.execute("INSERT INTO cached_guilds (guild_id, name, icon, member_count, updated_at) VALUES (999001, 'Comunidad Dabot Test', 'icon123', 1542, '2026-11-01')")
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        dashboard_server.app.dependency_overrides.clear()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    # ==========================================
    # OPCIÓN 1: Backups & SQLite Integrity
    # ==========================================
    async def test_opcion_1_cloud_backup_integrity_and_snapshot(self):
        """Opción 1: Snapshot SQLite con API online y verificación PRAGMA."""
        self.assertTrue(verify_sqlite_integrity(self.db_path))

        with patch.dict(os.environ, {"DATABASE_PATH": self.db_path, "BACKUP_DIR": f"{self.test_dir}/backups"}):
            res = await create_backup_snapshot(self.db_path, reason="test_run")
            self.assertTrue(res["success"])
            self.assertTrue(res["integrity"])
            self.assertGreater(res["size_mb"], 0.0)

            backups = list_local_backups()
            self.assertGreaterEqual(len(backups), 1)
            self.assertEqual(backups[0]["filename"], res["filename"])

    # ==========================================
    # OPCIÓN 2: Server Stats Channels & Autoconfig
    # ==========================================
    async def test_opcion_2_stats_get_stat_value_and_autoconfig(self):
        """Opción 2: Canales en vivo (online, voice, boosts, roles, channels) y autoconfig."""
        mock_bot = MagicMock()
        mock_bot.db = AsyncMock()
        stats_cog = Stats(mock_bot)
        stats_cog.update_stats_loop.cancel()
        stats_cog.daily_newsletter_loop.cancel()
        stats_cog.flush_stats_buffer_loop.cancel()

        # Mock guild with members and voice
        mock_guild = MagicMock()
        mock_m1 = MagicMock(status=discord.Status.online, bot=False)
        mock_m2 = MagicMock(status=discord.Status.idle, bot=False)
        mock_m3 = MagicMock(status=discord.Status.offline, bot=False)
        mock_b1 = MagicMock(status=discord.Status.online, bot=True)
        mock_guild.members = [mock_m1, mock_m2, mock_m3, mock_b1]

        mock_vc1 = MagicMock(members=[mock_m1, mock_m2])
        mock_vc2 = MagicMock(members=[mock_b1])
        mock_guild.voice_channels = [mock_vc1, mock_vc2]

        mock_guild.premium_subscription_count = 14
        mock_guild.premium_tier = 2
        mock_guild.roles = [MagicMock(), MagicMock(), MagicMock()]
        mock_guild.channels = [mock_vc1, mock_vc2, MagicMock()]

        # Test stat calculations
        val_online = stats_cog.get_stat_value(mock_guild, "online", "🟢 En Línea: {count}")
        self.assertEqual(val_online, "🟢 En Línea: 3")

        val_voice = stats_cog.get_stat_value(mock_guild, "voice", "🎙️ En Voz: {count}")
        self.assertEqual(val_voice, "🎙️ En Voz: 3")

        val_boosts = stats_cog.get_stat_value(mock_guild, "boosts", "💎 Boosts: {count}")
        self.assertEqual(val_boosts, "💎 Boosts: 14")

        val_roles = stats_cog.get_stat_value(mock_guild, "roles", "🏷️ Roles: {count}")
        self.assertEqual(val_roles, "🏷️ Roles: 3")

        val_channels = stats_cog.get_stat_value(mock_guild, "channels", "📁 Canales: {count}")
        self.assertEqual(val_channels, "📁 Canales: 3")

        # Test autoconfig command callback
        mock_ctx = MagicMock()
        mock_ctx.defer = AsyncMock()
        mock_ctx.guild = mock_guild
        mock_ctx.guild.me.guild_permissions.manage_channels = True
        mock_ctx.guild.categories = []
        mock_category = MagicMock(name="📊 ESTADÍSTICAS")
        mock_category.name = "📊 ESTADÍSTICAS"
        mock_guild.create_category = AsyncMock(return_value=mock_category)
        mock_channel = MagicMock()
        mock_channel.id = 777001
        mock_channel.name = "👥 Miembros: 4"
        mock_channel.mention = "<#777001>"
        mock_guild.create_voice_channel = AsyncMock(return_value=mock_channel)
        mock_ctx.send = AsyncMock()

        # Invoke callback directly
        await stats_cog.autoconfig.callback(stats_cog, mock_ctx)
        self.assertTrue(mock_guild.create_category.called)
        self.assertEqual(mock_guild.create_voice_channel.call_count, 4)
        self.assertTrue(mock_ctx.send.called)

    # ==========================================
    # OPCIÓN 3: Anti-Phishing & Hijack Guard
    # ==========================================
    def test_opcion_3_anti_phishing_scoring(self):
        """Opción 3: Detección estricta de dominios phishing Steam / Nitro sin requerir imagen."""
        # 1. Phishing URLs must be flagged with >= 75 points
        scam_urls = [
            "https://dlscord-nitro.gift/claim",
            "https://steamcommunitiy.com/gift/free-skin",
            "https://steancommunity.com/tradeoffer/new",
            "https://nitro-drop.discord-nitro.com/free",
            "https://discorde-airdrop.com/gift",
        ]
        for url in scam_urls:
            pts, why = H.url_is_phishy(url)
            self.assertGreaterEqual(pts, 75, f"URL {url} score {pts} was below 75")
            self.assertIn(why, ("url_phishing", "url_homoglyph", "url_known_scam"))

        # 2. combine_score for text-only phishing link should yield high/critical verdict without an image
        url_score, reasons = H.score_urls(["https://dlscord-nitro.gift/claim"])
        self.assertGreaterEqual(url_score, 75)
        final_score, extra = H.combine_score(
            text_score=0,
            url_score=url_score,
            image=False,
            known_hash=False,
            silent_member=False,
            everyone=False,
            staff=False
        )
        self.assertGreaterEqual(final_score, 75)
        self.assertIn(H.verdict(final_score), ("high", "critical"))

        # 3. Safe URLs must not be penalized
        safe_urls = [
            "https://youtube.com/watch?v=dQw4w9WgXcQ",
            "https://twitch.tv/ibai",
            "https://steamcommunity.com/id/gaben",
            "https://discord.com/channels/123/456",
        ]
        for url in safe_urls:
            pts, why = H.url_is_phishy(url)
            self.assertEqual(pts, 0, f"Safe URL {url} got non-zero points: {pts}")

    # ==========================================
    # OPCIÓN 5: Alertas Kick & Background Loop
    # ==========================================
    async def test_opcion_5_kick_stream_alerts(self):
        """Opción 5: Alerta de Kick e integración con bucle check_external_streams."""
        mock_bot = MagicMock()
        mock_bot.db = AsyncMock()
        streams_cog = Streams(mock_bot)
        streams_cog.check_external_streams.cancel()

        # Test /stream kick command callback
        mock_interaction = MagicMock()
        mock_interaction.guild.id = 999001
        mock_channel = MagicMock(id=888001)
        mock_interaction.response.send_message = AsyncMock()

        await streams_cog.stream_kick.callback(streams_cog, mock_interaction, "westcol", mock_channel)
        self.assertTrue(mock_bot.db.execute.called)
        self.assertTrue(mock_interaction.response.send_message.called)
        call_args = mock_interaction.response.send_message.call_args
        embed = call_args[1]["embed"]
        self.assertIn("Kick", embed.title)
        self.assertIn("westcol", embed.description)

        # Test check_external_streams loop with simulated Kick API response
        mock_bot.db.fetch_all = AsyncMock(return_value=[
            (999001, 888001, "kick", "westcol", None)
        ])
        fake_kick_json = {
            "id": 1234,
            "user": {"username": "westcol", "profile_pic": "https://kick.com/pfp.jpg"},
            "livestream": {
                "id": 5678,
                "session_title": "STREAMING GTA V CON AMIGOS",
                "categories": [{"name": "Grand Theft Auto V"}],
                "viewer_count": 45000,
                "thumbnail": {"url": "https://kick.com/thumb.jpg"}
            }
        }

        mock_guild = MagicMock()
        mock_send_channel = MagicMock()
        mock_send_channel.send = AsyncMock()
        mock_guild.get_channel = MagicMock(return_value=mock_send_channel)
        mock_bot.get_guild = MagicMock(return_value=mock_guild)

        class MockResponse:
            status = 200
            async def json(self):
                return fake_kick_json
            async def __aenter__(self):
                return self
            async def __aexit__(self, exc_type, exc, tb):
                pass

        mock_session = MagicMock()
        mock_session.closed = False
        mock_session.get = MagicMock(return_value=MockResponse())
        streams_cog._http_session = mock_session

        # Run loop iteration
        await streams_cog.check_external_streams()
        self.assertTrue(mock_send_channel.send.called)
        send_call = mock_send_channel.send.call_args
        self.assertIn("westcol está en directo en Kick", send_call[0][0])

    # ==========================================
    # OPCIÓN 6: Widgets Web Embebibles (HTML & JSON API)
    # ==========================================
    async def test_opcion_6_web_widgets_html_and_api(self):
        """Opción 6: Endpoints HTML embed y JSON API en dashboard_server."""
        from fastapi.testclient import TestClient
        # Provide thread-safe connection generator for FastAPI dependencies
        dashboard_server.app.dependency_overrides[dashboard_server.get_db] = lambda: sqlite3.connect(self.db_path, check_same_thread=False)
        client = TestClient(dashboard_server.app)

        # 1. Test HTML widget iframe endpoint
        res_html = client.get("/widget/guild/999001")
        self.assertEqual(res_html.status_code, 200)
        self.assertIn("text/html", res_html.headers["content-type"])
        self.assertEqual(res_html.headers.get("access-control-allow-origin"), "*")
        self.assertIn("frame-ancestors *", res_html.headers.get("content-security-policy"))
        self.assertNotIn("x-frame-options", res_html.headers)
        self.assertIn("Comunidad Dabot Test", res_html.text)
        self.assertIn("1542</span> miembros", res_html.text)
        self.assertIn("2</span> casos", res_html.text)
        self.assertIn("Verificado", res_html.text)

        # 2. Test JSON API widget endpoint
        res_json = client.get("/api/widget/guild/999001")
        self.assertEqual(res_json.status_code, 200)
        self.assertIn("application/json", res_json.headers["content-type"])
        self.assertEqual(res_json.headers.get("access-control-allow-origin"), "*")
        data = res_json.json()
        self.assertEqual(data["guild_id"], 999001)
        self.assertEqual(data["name"], "Comunidad Dabot Test")
        self.assertEqual(data["member_count"], 1542)
        self.assertEqual(data["is_verified"], True)
        self.assertEqual(data["infractions_count"], 2)
        self.assertEqual(data["bot_status"], "online")

        # 3. Test SVG widget
        res_svg = client.get("/widget/guild/999001.svg")
        self.assertEqual(res_svg.status_code, 200)
        self.assertIn("image/svg+xml", res_svg.headers["content-type"])
        self.assertIn("Comunidad Dabot Test", res_svg.text)


if __name__ == "__main__":
    unittest.main()
