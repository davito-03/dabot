import unittest
import sqlite3
import os
import json
from unittest.mock import patch, MagicMock, AsyncMock

# Setup environment before importing dashboard_server
os.environ.setdefault("DATABASE_PATH", "/tmp/test_appeals.db")
os.environ.setdefault("DISCORD_TOKEN", "mock_token")
os.environ.setdefault("SUPER_OWNER_ID", "600041740124160011")
os.environ.setdefault("DISCORD_CLIENT_ID", "mock_client")
os.environ.setdefault("DISCORD_CLIENT_SECRET", "mock_secret")
os.environ.setdefault("SESSION_SECRET", "mock_secret_key_12345678901234567890")

from fastapi.testclient import TestClient
import dashboard_server
from dashboard_server import app


class TestAppealsAndAccount(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db_path = "/tmp/test_appeals.db"
        if os.path.exists(cls.db_path):
            os.remove(cls.db_path)

        conn = sqlite3.connect(cls.db_path)
        cur = conn.cursor()

        # Create schema
        cur.executescript("""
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
                timestamp TEXT NOT NULL,
                FOREIGN KEY(infraction_id) REFERENCES infractions(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                balance INTEGER DEFAULT 0,
                bank INTEGER DEFAULT 0,
                xp INTEGER DEFAULT 0,
                weekly_xp INTEGER DEFAULT 0,
                level INTEGER DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS guild_levels (
                user_id INTEGER,
                guild_id INTEGER,
                xp INTEGER DEFAULT 0,
                level INTEGER DEFAULT 1,
                weekly_xp INTEGER DEFAULT 0,
                PRIMARY KEY (user_id, guild_id)
            );

            CREATE TABLE IF NOT EXISTS economy (
                guild_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                wallet INTEGER NOT NULL DEFAULT 0,
                bank INTEGER NOT NULL DEFAULT 0,
                last_work INTEGER NOT NULL DEFAULT 0,
                last_daily INTEGER NOT NULL DEFAULT 0,
                last_crime INTEGER NOT NULL DEFAULT 0,
                last_rob INTEGER NOT NULL DEFAULT 0,
                last_hack INTEGER NOT NULL DEFAULT 0,
                last_weekly INTEGER NOT NULL DEFAULT 0,
                last_fish INTEGER NOT NULL DEFAULT 0,
                last_hunt INTEGER NOT NULL DEFAULT 0,
                last_beg INTEGER NOT NULL DEFAULT 0,
                daily_streak INTEGER NOT NULL DEFAULT 0,
                earned INTEGER NOT NULL DEFAULT 0,
                lost INTEGER NOT NULL DEFAULT 0,
                work_boost_until INTEGER NOT NULL DEFAULT 0,
                inventory TEXT NOT NULL DEFAULT '{}',
                jailed_until INTEGER NOT NULL DEFAULT 0,
                week_earned INTEGER NOT NULL DEFAULT 0,
                week_id TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id)
            );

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
            );

            CREATE TABLE IF NOT EXISTS cached_guilds (
                guild_id INTEGER PRIMARY KEY,
                name TEXT,
                icon TEXT,
                member_count INTEGER,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS web_sessions (
                session_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                username TEXT NOT NULL,
                avatar TEXT,
                access_token TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS guild_configs (
                guild_id INTEGER PRIMARY KEY,
                config_json TEXT
            );

            CREATE TABLE IF NOT EXISTS user_lastfm (
                user_id INTEGER PRIMARY KEY,
                lastfm_username TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS premium_guilds (
                guild_id INTEGER PRIMARY KEY
            );

            CREATE TABLE IF NOT EXISTS staff_permissions (
                guild_id INTEGER,
                user_id INTEGER,
                PRIMARY KEY(guild_id, user_id)
            );

            CREATE TABLE IF NOT EXISTS invite_tracker (
                guild_id INTEGER,
                code TEXT,
                uses INTEGER
            );

            CREATE TABLE IF NOT EXISTS audit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                actor_id INTEGER,
                target_id INTEGER,
                channel_id INTEGER,
                summary TEXT,
                extra TEXT,
                timestamp TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS guild_shop (
                guild_id INTEGER NOT NULL,
                item_name TEXT NOT NULL,
                price INTEGER NOT NULL DEFAULT 0,
                description TEXT DEFAULT '',
                PRIMARY KEY (guild_id, item_name)
            );
        """)

        # Insert test data
        # Test user: 600041740124160011 (davito_03)
        cur.execute("INSERT INTO web_sessions VALUES ('test_sess_1', 600041740124160011, 'davito_03', 'avatar1', 'token1', '2099-01-01T00:00:00')")
        cur.execute("INSERT INTO users VALUES (600041740124160011, 500, 1000, 3500, 200, 8)")
        cur.execute("INSERT INTO users VALUES (999999999999999999, 100, 200, 1200, 50, 4)")

        # Infractions for davito_03
        cur.execute("INSERT INTO infractions (id, user_id, guild_id, moderator_id, type, reason, timestamp, status) VALUES (101, 600041740124160011, 1340567121419173958, 888, 'warn', 'Spam de mensajes', '2026-10-20T10:00:00', 'active')")
        cur.execute("INSERT INTO infractions (id, user_id, guild_id, moderator_id, type, reason, timestamp, status) VALUES (102, 600041740124160011, 1037206801558552596, 888, 'ban', 'Uso de mayusculas repetitivo', '2026-10-21T12:00:00', 'active')")
        
        # Infraction for another user
        cur.execute("INSERT INTO infractions (id, user_id, guild_id, moderator_id, type, reason, timestamp, status) VALUES (103, 111222333, 1037206801558552596, 888, 'warn', 'Otro motivo', '2026-10-22T12:00:00', 'active')")

        # Servers
        cur.execute("INSERT INTO cached_guilds VALUES (1340567121419173958, 'langostas gang', 'icon_langosta', 47, '2026-10-24T00:00:00')")
        cur.execute("INSERT INTO cached_guilds VALUES (1037206801558552596, 'SOLDIERS', 'icon_soldiers', 1503, '2026-10-24T00:00:00')")
        cur.execute("INSERT INTO server_discovery VALUES (1037206801558552596, 'SOLDIERS', 'Servidor de gaming y soldados', 'icon_soldiers', 'https://discord.gg/soldiers', NULL, 'gaming,comunidad', 'Gaming', 1503, 5, '2026-10-24T10:00:00', 600041740124160011, 1, '2026-10-01', '2026-10-24')")

        conn.commit()
        conn.close()

        dashboard_server.DB_PATH = cls.db_path
        cls.client = TestClient(app)

    def test_01_redirects_for_obsolete_pages(self):
        """Verifica que /comunidad, /niveles y /normas redirigen limpiamente con 307."""
        r_com = self.client.get("/comunidad", follow_redirects=False)
        self.assertEqual(r_com.status_code, 307)
        self.assertEqual(r_com.headers["location"], "/servers")

        r_niv = self.client.get("/niveles", follow_redirects=False)
        self.assertEqual(r_niv.status_code, 307)
        self.assertEqual(r_niv.headers["location"], "/cuenta")

        r_nor = self.client.get("/normas", follow_redirects=False)
        self.assertEqual(r_nor.status_code, 307)
        self.assertEqual(r_nor.headers["location"], "/terms")

    def test_02_public_rankings(self):
        """Verifica que /api/public/rankings devuelve top_users y top_servers."""
        res = self.client.get("/api/public/rankings")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data.get("status"), "ok")
        self.assertIn("top_users", data)
        self.assertIn("top_servers", data)
        
        # Debe haber al menos 1 usuario en el ranking
        top_u = data["top_users"]
        self.assertTrue(len(top_u) >= 1)
        self.assertEqual(top_u[0]["username"], "davito_03")
        self.assertEqual(top_u[0]["xp"], 3500)

        # Debe haber servidores en el ranking
        top_s = data["top_servers"]
        self.assertTrue(len(top_s) >= 1)
        self.assertEqual(top_s[0]["name"], "SOLDIERS")
        self.assertEqual(top_s[0]["member_count"], 1503)

    def test_03_me_infractions_requires_auth(self):
        """Verifica que /api/me/infractions exige autenticacion."""
        res = self.client.get("/api/me/infractions")
        self.assertEqual(res.status_code, 401)

    def test_04_me_infractions_authenticated(self):
        """Verifica que /api/me/infractions devuelve la lista detallada del usuario."""
        # Authenticate via test_sess_1 cookie
        res = self.client.get("/api/me/infractions", cookies={"session_id": "test_sess_1"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data.get("status"), "ok")
        self.assertEqual(data.get("total"), 2)
        
        infs = data.get("infractions", [])
        ids = [i["id"] for i in infs]
        self.assertIn(101, ids)
        self.assertIn(102, ids)
        self.assertNotIn(103, ids) # Case 103 belongs to another user

        # Verify enrichment
        case_101 = next(i for i in infs if i["id"] == 101)
        self.assertEqual(case_101["guild_name"], "langostas gang")
        self.assertEqual(case_101["type"], "warn")
        self.assertTrue(case_101["can_appeal"])
        self.assertIsNone(case_101["appeal"])

    def test_05_submit_appeal_validations(self):
        """Verifica las validaciones de /api/me/appeals (longitud, propiedad, estado)."""
        # 1. CSRF and reason length < 10
        csrf = "test_csrf_token_123"
        cookies = {"session_id": "test_sess_1", "csrf_token": csrf}
        headers = {"X-CSRF-Token": csrf}

        res_short = self.client.post(
            "/api/me/appeals",
            json={"infraction_id": 101, "appeal_reason": "corto"},
            cookies=cookies,
            headers=headers
        )
        self.assertEqual(res_short.status_code, 400)
        self.assertIn("al menos 10 caracteres", res_short.json().get("detail", ""))

        # 2. Cannot appeal another user's case (103)
        res_forbidden = self.client.post(
            "/api/me/appeals",
            json={"infraction_id": 103, "appeal_reason": "Este caso no es mio pero intento apelarlo"},
            cookies=cookies,
            headers=headers
        )
        self.assertEqual(res_forbidden.status_code, 403)

        # 3. Successful appeal submission for case 101
        res_ok = self.client.post(
            "/api/me/appeals",
            json={
                "infraction_id": 101,
                "appeal_reason": "Pido disculpas sinceras, cometi un error y no volvera a ocurrir bajo ninguna circunstancia."
            },
            cookies=cookies,
            headers=headers
        )
        self.assertEqual(res_ok.status_code, 200)
        self.assertEqual(res_ok.json().get("status"), "success")

        # 4. Cannot submit duplicate pending appeal for case 101
        res_dup = self.client.post(
            "/api/me/appeals",
            json={
                "infraction_id": 101,
                "appeal_reason": "Segunda solicitud de apelacion mientras la primera sigue pendiente."
            },
            cookies=cookies,
            headers=headers
        )
        self.assertEqual(res_dup.status_code, 400)
        self.assertIn("pendiente", res_dup.json().get("detail", ""))

        # 5. Check /api/me/infractions again to verify appeal state is now pending
        res_after = self.client.get("/api/me/infractions", cookies={"session_id": "test_sess_1"})
        case_101_after = next(i for i in res_after.json()["infractions"] if i["id"] == 101)
        self.assertFalse(case_101_after["can_appeal"])
        self.assertIsNotNone(case_101_after["appeal"])
        self.assertEqual(case_101_after["appeal"]["status"], "pending")

    def test_06_manifest_and_sw(self):
        """Verifica que /manifest.json y /sw.js se entregan con las cabeceras y contenido correctos."""
        r_m = self.client.get("/manifest.json")
        self.assertEqual(r_m.status_code, 200)
        self.assertEqual(r_m.headers["content-type"], "application/manifest+json")
        data_m = r_m.json()
        self.assertEqual(data_m.get("short_name"), "Dabot")
        self.assertEqual(data_m.get("display"), "standalone")

        r_sw = self.client.get("/sw.js")
        self.assertEqual(r_sw.status_code, 200)
        self.assertIn("javascript", r_sw.headers["content-type"])
        self.assertEqual(r_sw.headers.get("service-worker-allowed"), "/")

    def test_07_sessions_management(self):
        """Verifica la consulta y revocacion de sesiones activas en /api/me/sessions."""
        # Insert extra session for the test user
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()
        cur.execute("INSERT OR REPLACE INTO web_sessions VALUES ('test_sess_2', 600041740124160011, 'davito_03', 'avatar1', 'token2', '2099-01-01T00:00:00')")
        conn.commit()
        conn.close()

        # Query sessions
        res = self.client.get("/api/me/sessions", cookies={"session_id": "test_sess_1"})
        self.assertEqual(res.status_code, 200)
        sessions = res.json().get("sessions", [])
        self.assertTrue(len(sessions) >= 2)
        
        current_sess = next((s for s in sessions if s["is_current"]), None)
        self.assertIsNotNone(current_sess)
        self.assertTrue(current_sess["session_id"].startswith("test_s"))

        # Revoke all other sessions
        csrf = "test_csrf_token_sessions"
        cookies = {"session_id": "test_sess_1", "csrf_token": csrf}
        headers = {"X-CSRF-Token": csrf}
        res_revoke = self.client.post("/api/me/sessions/revoke-all", cookies=cookies, headers=headers)
        self.assertEqual(res_revoke.status_code, 200)
        self.assertEqual(res_revoke.json().get("status"), "success")

        # Verify only test_sess_1 remains
        res_after = self.client.get("/api/me/sessions", cookies={"session_id": "test_sess_1"})
        self.assertEqual(len(res_after.json().get("sessions", [])), 1)

    @patch.object(dashboard_server, "SUPER_OWNER_ID", 600041740124160011)
    def test_08_shop_endpoints(self):
        """Verifica la gestion de articulos de la tienda del servidor."""
        csrf = "test_csrf_shop"
        cookies = {"session_id": "test_sess_1", "csrf_token": csrf}
        headers = {"X-CSRF-Token": csrf}
        guild_id = 1037206801558552596

        # Add item
        item_payload = {
            "name": "Rol VIP",
            "price": 1500,
            "description": "Acceso al salon exclusivo VIP",
            "role_id": 999888777
        }
        res_add = self.client.post(f"/api/guilds/{guild_id}/shop/items", json=item_payload, cookies=cookies, headers=headers)
        self.assertEqual(res_add.status_code, 200)

        # Get shop items
        res_get = self.client.get(f"/api/guilds/{guild_id}/shop", cookies=cookies)
        self.assertEqual(res_get.status_code, 200)
        shop_data = res_get.json()
        items = shop_data.get("shop", [])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["name"], "Rol VIP")
        self.assertEqual(items[0]["price"], 1500)

        # Delete item
        res_del = self.client.delete(f"/api/guilds/{guild_id}/shop/items/Rol%20VIP", cookies=cookies, headers=headers)
        self.assertEqual(res_del.status_code, 200)

        # Get shop items after delete
        res_empty = self.client.get(f"/api/guilds/{guild_id}/shop", cookies=cookies)
        items_after = res_empty.json().get("shop", [])
        self.assertNotIn("Rol VIP", [it["name"] for it in items_after])


if __name__ == "__main__":
    unittest.main()
