import unittest
import asyncio
import datetime
import os
import json
import sqlite3
from unittest.mock import MagicMock, AsyncMock, patch
import discord
from discord import app_commands

from cogs.music import QueuePaginatorView
from utils.music_core import MusicTrack
from cogs.eco import Eco
import dashboard_server


class TestNewImplementations(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.db_path = "/tmp/test_new_features.db"
        if os.path.exists(self.db_path):
            os.remove(self.db_path)
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        cur = self.conn.cursor()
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
            CREATE TABLE IF NOT EXISTS user_staff_permissions (
                user_id INTEGER,
                guild_id INTEGER,
                permission TEXT,
                PRIMARY KEY (user_id, guild_id, permission)
            )
        """)
        cur.execute("""
            INSERT INTO audit_events (guild_id, event_type, actor_id, target_id, summary, extra, timestamp)
            VALUES (12345, 'ban', 999, 888, 'Banned spammer', '{}', '2026-10-25T01:00:00Z')
        """)
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        dashboard_server.app.dependency_overrides.clear()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    # 1. Test QueuePaginatorView
    def test_queue_paginator_view_multi_page(self):
        """Test queue pagination buttons and page chunks."""
        mock_cog = MagicMock()
        mock_player = MagicMock()
        mock_player.guild = MagicMock(name="Test Guild")
        mock_player.current = MusicTrack(
            id="1",
            title="Now Playing Song",
            url="https://youtube.com/watch?v=1",
            webpage_url="https://youtube.com/watch?v=1",
            duration=180,
            thumbnail="https://example.com/thumb.jpg",
            uploader="Channel",
            requester_id=1,
            requester_name="User1"
        )
        # Create 25 tracks
        mock_player.queue = [
            MusicTrack(
                id=str(i),
                title=f"Song #{i}",
                url=f"https://youtube.com/watch?v={i}",
                webpage_url=f"https://youtube.com/watch?v={i}",
                duration=200,
                thumbnail="https://example.com/thumb.jpg",
                uploader="Channel",
                requester_id=1,
                requester_name="User1"
            )
            for i in range(1, 26)
        ]
        mock_player.autoplay = False

        mock_author = MagicMock(id=12345)
        view = QueuePaginatorView(mock_cog, mock_player, mock_author)

        # 25 tracks with 10 per page = 3 pages
        self.assertEqual(view._total_pages(), 3)
        self.assertEqual(view.page, 0)
        self.assertTrue(view.btn_prev.disabled)
        self.assertFalse(view.btn_next.disabled)
        self.assertEqual(view.btn_counter.label, "1/3")

        # Test embed generation
        embed = view.build_embed()
        self.assertEqual(len(embed.fields), 2)
        self.assertIn("Pág 1/3", embed.fields[1].name)
        self.assertIn("Song #1", embed.fields[1].value)
        self.assertIn("Song #10", embed.fields[1].value)
        self.assertNotIn("Song #11", embed.fields[1].value)

    # 2. Test Langosta Financial Watchdog
    def test_langosta_watchdog_cooldown_and_alt_protection(self):
        """Test Langosta Watchdog anti-race cooldown and alt account limits."""
        mock_bot = MagicMock()
        eco_cog = Eco(mock_bot)

        # Mock interaction user
        mock_user = MagicMock()
        mock_user.id = 99999
        # Created 1 day ago (young alt)
        mock_user.created_at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
        mock_user.joined_at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=5)

        mock_interaction = MagicMock(user=mock_user)
        mock_target = MagicMock(id=88888)

        # Attempt to transfer 100,000 coins with a 1-day old account
        err = eco_cog._check_langosta_watchdog(mock_interaction, mock_target, 100000)
        self.assertIsNotNone(err)
        self.assertIn("menos de 3 días", err)

        # Attempt to transfer 30,000 coins (under 50k limit for young alt)
        err_ok = eco_cog._check_langosta_watchdog(mock_interaction, mock_target, 30000)
        self.assertIsNone(err_ok)

        # Immediate second transfer (trigger cooldown)
        err_cooldown = eco_cog._check_langosta_watchdog(mock_interaction, mock_target, 30000)
        self.assertIsNotNone(err_cooldown)
        self.assertIn("anti-carrera", err_cooldown)

    # 3. Test API /api/djs/status
    async def test_api_djs_status(self):
        """Test /api/djs/status returns all 4 Dabot's DJs."""
        from fastapi.testclient import TestClient
        client = TestClient(dashboard_server.app)

        res = client.get("/api/djs/status")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["total"], 4)
        self.assertEqual(len(data["djs"]), 4)
        dj_names = [d["name"] for d in data["djs"]]
        self.assertIn("Dabot's DJ 1", dj_names)
        self.assertIn("Dabot's DJ 2", dj_names)
        self.assertIn("Dabot's DJ 3", dj_names)
        self.assertIn("Dabot's DJ 4", dj_names)

    # 4. Test API /api/guilds/{guild_id}/export/audit
    async def test_api_export_audit_csv_and_json(self):
        """Test /api/guilds/{guild_id}/export/audit CSV and JSON formats."""
        from fastapi.testclient import TestClient

        user_payload = {"id": "123", "username": "admin", "discriminator": "0001"}
        dashboard_server.app.dependency_overrides[dashboard_server.get_current_user] = lambda: user_payload
        dashboard_server.app.dependency_overrides[dashboard_server.get_db] = lambda: self.conn
        dashboard_server.require_guild_staff = AsyncMock(return_value=True)

        client = TestClient(dashboard_server.app)

        # Test CSV export
        res_csv = client.get("/api/guilds/12345/export/audit?format=csv")
        self.assertEqual(res_csv.status_code, 200)
        self.assertIn("text/csv", res_csv.headers["content-type"])
        self.assertIn("auditoria_12345.csv", res_csv.headers["content-disposition"])
        self.assertIn("Banned spammer", res_csv.text)

        # Test JSON export
        res_json = client.get("/api/guilds/12345/export/audit?format=json")
        self.assertEqual(res_json.status_code, 200)
        self.assertIn("application/json", res_json.headers["content-type"])
        data = res_json.json()
        self.assertEqual(data["guild_id"], "12345")
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["audit_events"][0]["summary"], "Banned spammer")

    # 5. Test SQLite Online Backup and Integrity Verification
    async def test_sqlite_online_backup_and_integrity(self):
        """Test SQLite live backup and PRAGMA integrity_check."""
        dest_db = "/tmp/test_backup_dest.db"
        if os.path.exists(dest_db):
            os.remove(dest_db)

        # Backup live DB to dest
        sconn = sqlite3.connect(self.db_path)
        dconn = sqlite3.connect(dest_db)
        with dconn:
            sconn.backup(dconn)
        dconn.close()
        sconn.close()

        # Check integrity
        conn = sqlite3.connect(dest_db)
        cur = conn.cursor()
        res = cur.execute("PRAGMA integrity_check;").fetchone()
        conn.close()
        self.assertEqual(res[0], "ok")
        if os.path.exists(dest_db):
            os.remove(dest_db)


if __name__ == "__main__":
    unittest.main()
