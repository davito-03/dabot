import os
import json
import sqlite3
import unittest
from unittest.mock import patch, AsyncMock
from fastapi.testclient import TestClient

import utils.premium as premium_lib
import dashboard_server
from dashboard_server import app

SUPER_ADMIN_ID = 600041740124160011
TEST_GUILD = 8881001
TEST_USER = 7772002


def setup_test_auth(db_path: str, user_id: int):
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """INSERT OR REPLACE INTO web_sessions (session_id, user_id, username, avatar, access_token, expires_at)
               VALUES ('test_sess_expanded', ?, 'TestUser', '', 'mock_token', '2099-01-01T00:00:00');""",
            (user_id,)
        )
        conn.commit()
    return {"session_id": "test_sess_expanded", "csrf_token": "mock_csrf"}


class TestExpandedFeaturesSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db_path = "/tmp/test_expanded_features.db"
        if os.path.exists(cls.db_path):
            os.remove(cls.db_path)
        dashboard_server.DB_PATH = cls.db_path
        dashboard_server.SUPER_OWNER_ID = SUPER_ADMIN_ID
        dashboard_server.init_db()

        with sqlite3.connect(cls.db_path) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS economy (
                    guild_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    wallet INTEGER DEFAULT 5000,  -- columna real (antes el test usaba "balance", que no existe)
                    bank INTEGER DEFAULT 10000,
                    inventory TEXT DEFAULT '{}',
                    PRIMARY KEY (guild_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS lottery (
                    guild_id TEXT PRIMARY KEY,
                    pot INTEGER DEFAULT 0,
                    last_draw INTEGER DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS infractions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    guild_id INTEGER,
                    moderator_id INTEGER,
                    type TEXT,
                    reason TEXT,
                    timestamp TEXT,
                    status TEXT DEFAULT 'active',
                    staff_note TEXT
                );
                CREATE TABLE IF NOT EXISTS infraction_appeals (
                    infraction_id INTEGER PRIMARY KEY,
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    appeal_reason TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    mod_response TEXT,
                    timestamp TEXT NOT NULL
                );
            """)
            conn.commit()

        cls.client = TestClient(app)

    def setUp(self):
        self.cookies = setup_test_auth(self.db_path, SUPER_ADMIN_ID)
        self.headers = {"x-csrf-token": "mock_csrf"}
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO economy (guild_id, user_id, wallet, bank, inventory) VALUES (?, ?, 5000, 10000, '{}');",
                (str(TEST_GUILD), str(SUPER_ADMIN_ID))
            )
            conn.commit()

    def test_01_premium_feature_limits_helper(self):
        self.assertTrue(premium_lib.is_feature_allowed("embed_builder_max_embeds", is_premium=False))
        self.assertFalse(premium_lib.is_feature_allowed("security_audit_autofix", is_premium=False))
        self.assertTrue(premium_lib.is_feature_allowed("security_audit_autofix", is_premium=True))
        self.assertFalse(premium_lib.is_feature_allowed("appeal_live_chat", is_premium=False))
        self.assertTrue(premium_lib.is_feature_allowed("appeal_live_chat", is_premium=True))

    @patch("dashboard_server.require_guild_member", new_callable=AsyncMock)
    def test_02_cloud_playlists_endpoints(self, mock_guild_member):
        mock_guild_member.return_value = None

        # 1. Fetch playlists (initially empty)
        res = self.client.get(f"/api/guilds/{TEST_GUILD}/music/playlists", cookies=self.cookies)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("playlists", data)
        self.assertTrue(data["is_premium"])

        # 2. Save a playlist
        payload = {
            "name": "Chill Lo-Fi Session",
            "tracks": [{"title": "Lofi Beat 1", "uri": "https://youtu.be/test1"}]
        }
        res2 = self.client.post(f"/api/guilds/{TEST_GUILD}/music/playlists", json=payload, cookies=self.cookies, headers=self.headers)
        self.assertEqual(res2.status_code, 200)
        self.assertTrue(res2.json()["ok"])

        # 3. Check playlist exists
        res3 = self.client.get(f"/api/guilds/{TEST_GUILD}/music/playlists", cookies=self.cookies)
        data3 = res3.json()
        self.assertEqual(len(data3["playlists"]), 1)
        playlist_id = data3["playlists"][0]["id"]

        # 4. Load playlist
        res4 = self.client.post(f"/api/guilds/{TEST_GUILD}/music/playlists/{playlist_id}/load", cookies=self.cookies, headers=self.headers)
        self.assertEqual(res4.status_code, 200)
        self.assertTrue(res4.json()["ok"])

        # 5. Delete playlist
        res5 = self.client.delete(f"/api/guilds/{TEST_GUILD}/music/playlists/{playlist_id}", cookies=self.cookies, headers=self.headers)
        self.assertEqual(res5.status_code, 200)
        self.assertTrue(res5.json()["ok"])

    @patch("dashboard_server.require_guild_member", new_callable=AsyncMock)
    def test_02b_music_player_shows_only_the_bot_in_my_voice_channel(self, mock_guild_member):
        """Con dos bots sonando en el servidor, la web enseña (y manda las órdenes) al del canal del usuario."""
        import json
        import time
        from utils.music_reco import BOT_STATE_UPSERT

        mock_guild_member.return_value = None

        def put(bot_id, name, voice, listeners, title):
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(BOT_STATE_UPSERT, (
                    TEST_GUILD, bot_id, name, 1, voice, 1, 0, json.dumps({"id": "a" * 11, "title": title, "duration": 200}),
                    "[]", 80, "off", 1, 10.0, 0, None, json.dumps(listeners), time.time(),
                ))
                conn.commit()

        url = f"/api/guilds/{TEST_GUILD}/music/player"
        put("111", "Dabot", 500, ["1"], "Canción de Dabot")
        put("222", "Dabot's DJ 2 (Lucy)", 600, [str(SUPER_ADMIN_ID)], "Canción del DJ 2")
        data = self.client.get(url, cookies=self.cookies).json()
        self.assertEqual(data["bot"]["id"], "222")
        self.assertEqual(data["current_track"]["title"], "Canción del DJ 2")
        self.assertTrue(data["in_channel"])
        self.assertEqual(data["active_bots"], 2)

        # La orden va marcada para ese bot y solo para ese.
        self.client.post(f"/api/guilds/{TEST_GUILD}/music/command", json={"command": "pause", "payload": {"target_bot_id": "111"}},
                         cookies=self.cookies, headers=self.headers)
        with sqlite3.connect(self.db_path) as conn:
            raw = conn.execute("SELECT payload FROM music_commands WHERE command = 'pause' ORDER BY id DESC LIMIT 1").fetchone()[0]
        self.assertEqual(json.loads(raw)["target_bot_id"], "222")

        # Fuera de los dos canales: no se le enseña ninguno y no puede mandar sobre ellos.
        put("222", "Dabot's DJ 2 (Lucy)", 600, ["3"], "Canción del DJ 2")
        data = self.client.get(url, cookies=self.cookies).json()
        self.assertIsNone(data["bot"])
        self.assertIsNone(data["current_track"])
        self.assertIn("2 bots", data["hint"])
        res = self.client.post(f"/api/guilds/{TEST_GUILD}/music/command", json={"command": "skip", "payload": {}},
                               cookies=self.cookies, headers=self.headers)
        self.assertEqual(res.status_code, 409)

        # Un bot que lleva rato sin dar señales no cuenta: queda uno solo y ese sí se enseña.
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE music_bot_state SET updated_at = ? WHERE bot_id = '111'", (time.time() - 600,))
            conn.commit()
        data = self.client.get(url, cookies=self.cookies).json()
        self.assertEqual(data["bot"]["id"], "222")
        self.assertFalse(data["in_channel"])
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM music_bot_state WHERE guild_id = ?", (TEST_GUILD,))
            conn.commit()

    @patch("dashboard_server.require_guild_member", new_callable=AsyncMock)
    def test_03_lottery_endpoints(self, mock_guild_member):
        mock_guild_member.return_value = None

        # 1. Get lottery status
        res = self.client.get(f"/api/guilds/{TEST_GUILD}/economy/lottery", cookies=self.cookies)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("pot", data)
        self.assertIn("ticket_price", data)
        self.assertEqual(data["ticket_price"], 200)

        # 2. Buy 3 tickets
        res2 = self.client.post(
            f"/api/guilds/{TEST_GUILD}/economy/lottery/buy",
            json={"amount": 3},
            cookies=self.cookies,
            headers=self.headers
        )
        self.assertEqual(res2.status_code, 200)
        data2 = res2.json()
        self.assertTrue(data2["ok"])
        self.assertEqual(data2["bought"], 3)
        self.assertEqual(data2["total_tickets"], 3)

        # 3. Check updated lottery pot
        res3 = self.client.get(f"/api/guilds/{TEST_GUILD}/economy/lottery", cookies=self.cookies)
        data3 = res3.json()
        self.assertEqual(data3["pot"], 600)
        self.assertEqual(data3["user_tickets"], 3)

    @patch("dashboard_server.fetch_guild_roles", new_callable=AsyncMock)
    @patch("dashboard_server.get_user_permissions", new_callable=AsyncMock)
    def test_04_security_audit_endpoint(self, mock_perms, mock_roles):
        mock_perms.return_value = {"is_admin": True, "permissions": ["admin"]}
        mock_roles.return_value = [
            {"id": str(TEST_GUILD), "name": "@everyone", "permissions": 0},
            {"id": "1002", "name": "Admin", "permissions": 8}
        ]

        res = self.client.get(f"/api/guilds/{TEST_GUILD}/security/audit", cookies=self.cookies)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("score", data)
        self.assertIn("level", data)
        self.assertIn("findings", data)
        self.assertTrue(data["is_premium"])

    @patch("dashboard_server.require_guild_staff", new_callable=AsyncMock)
    def test_05_appeals_messages_flow(self, mock_staff):
        mock_staff.return_value = None

        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """INSERT OR REPLACE INTO infractions (id, guild_id, user_id, moderator_id, type, reason, timestamp, status)
                   VALUES (9001, ?, ?, 1234, 'warn', 'Spam test', '2026-11-01', 'active');""",
                (TEST_GUILD, TEST_USER)
            )
            conn.execute(
                """INSERT OR REPLACE INTO infraction_appeals (infraction_id, guild_id, user_id, appeal_reason, status, timestamp)
                   VALUES (9001, ?, ?, 'Disculpas, fue un error', 'pending', '2026-11-01');""",
                (TEST_GUILD, TEST_USER)
            )
            conn.commit()

        # Staff posts message to appeal
        res = self.client.post(
            f"/api/guilds/{TEST_GUILD}/appeals/9001/messages",
            json={"message": "¿Podrías dar más contexto sobre lo sucedido?"},
            cookies=self.cookies,
            headers=self.headers
        )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["ok"])

        # Staff reads messages
        res2 = self.client.get(f"/api/guilds/{TEST_GUILD}/appeals/9001/messages", cookies=self.cookies)
        self.assertEqual(res2.status_code, 200)
        data2 = res2.json()
        self.assertEqual(len(data2["messages"]), 1)
        self.assertEqual(data2["messages"][0]["sender_role"], "moderator")


if __name__ == "__main__":
    unittest.main()
