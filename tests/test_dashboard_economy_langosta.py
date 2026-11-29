import datetime
import os
import secrets
import sqlite3
import tempfile
import unittest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import utils.economy as eco
import dashboard_server
from dashboard_server import app

TEST_GUILD_A = 1001
TEST_GUILD_B = 2002
SUPER_ADMIN_ID = dashboard_server.SUPER_OWNER_ID
ADMIN_USER_ID = 99901
REGULAR_USER_ID = 55501
OTHER_USER_ID = 77701


def make_auth_session(db_path: str, user_id: int, username: str = "TestUser"):
    session_id = f"sess_{user_id}_{secrets.token_hex(8)}"
    csrf_token = f"csrf_{secrets.token_hex(8)}"
    expires_at = (datetime.datetime.now() + datetime.timedelta(days=1)).isoformat()
    with sqlite3.connect(db_path) as conn:
        conn.execute("""
            INSERT OR REPLACE INTO web_sessions (session_id, user_id, username, avatar, access_token, expires_at)
            VALUES (?, ?, ?, '', 'mock_token', ?);
        """, (session_id, user_id, username, expires_at))
        conn.commit()
    cookies = {"session_id": session_id, "csrf_token": csrf_token}
    headers = {"x-csrf-token": csrf_token}
    return cookies, headers


async def mock_require_guild_member(user, guild_id: int):
    uid = int(user["user_id"])
    gid = int(guild_id)
    if uid == SUPER_ADMIN_ID:
        return
    if uid == ADMIN_USER_ID and gid in (TEST_GUILD_A, TEST_GUILD_B):
        return
    if uid == REGULAR_USER_ID and gid == TEST_GUILD_A:
        return
    if uid == OTHER_USER_ID and gid == TEST_GUILD_B:
        return
    raise HTTPException(status_code=403, detail="No perteneces a este servidor.")


async def mock_get_user_permissions(user, guild_id: int, db: sqlite3.Connection):
    uid = int(user["user_id"])
    if uid in (SUPER_ADMIN_ID, ADMIN_USER_ID):
        return {
            "is_admin": True,
            "permissions": ["admin", "manage_config", "manage_economy"],
            "scopes": {}
        }
    return {
        "is_admin": False,
        "permissions": [],
        "scopes": {}
    }


class TestDashboardEconomyLangosta(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Create temporary isolated database
        fd, cls.temp_db_path = tempfile.mkstemp(suffix=".db", prefix="test_langosta_dash_")
        os.close(fd)

        cls.old_db_path = dashboard_server.DB_PATH
        dashboard_server.DB_PATH = cls.temp_db_path

        cls.old_require_guild_member = dashboard_server.require_guild_member
        dashboard_server.require_guild_member = mock_require_guild_member

        cls.old_get_user_permissions = dashboard_server.get_user_permissions
        dashboard_server.get_user_permissions = mock_get_user_permissions

        # Initialize tables
        from utils.economy.schema import ensure_economy_schema
        ensure_economy_schema(cls.temp_db_path)

        # Initialize core tables needed by dashboard (users, configs, roles_cache, web_sessions)
        with sqlite3.connect(cls.temp_db_path) as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS server_configs (
                    guild_id INTEGER PRIMARY KEY,
                    config_json TEXT NOT NULL DEFAULT '{}'
                );
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS roles_cache (
                    guild_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    roles_json TEXT NOT NULL DEFAULT '[]',
                    PRIMARY KEY (guild_id, user_id)
                );
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY,
                    username TEXT,
                    discriminator TEXT,
                    avatar TEXT
                );
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS web_sessions (
                    session_id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    username TEXT NOT NULL,
                    avatar TEXT,
                    access_token TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
            """)

            # Seed test users
            conn.execute("INSERT OR REPLACE INTO users (id, username, discriminator) VALUES (?, ?, ?);",
                         (ADMIN_USER_ID, "AdminTester", "0001"))
            conn.execute("INSERT OR REPLACE INTO users (id, username, discriminator) VALUES (?, ?, ?);",
                         (REGULAR_USER_ID, "RegularUser", "0002"))
            conn.execute("INSERT OR REPLACE INTO users (id, username, discriminator) VALUES (?, ?, ?);",
                         (OTHER_USER_ID, "OtherUser", "0003"))

            # Configure guild configs (admin roles)
            conn.execute("INSERT OR REPLACE INTO server_configs (guild_id, config_json) VALUES (?, ?);",
                         (TEST_GUILD_A, '{"admin_roles": [100]}'))
            conn.execute("INSERT OR REPLACE INTO server_configs (guild_id, config_json) VALUES (?, ?);",
                         (TEST_GUILD_B, '{"admin_roles": [100]}'))

            # Roles cache: ADMIN_USER_ID has role 100 in GUILD_A
            conn.execute("INSERT OR REPLACE INTO roles_cache (guild_id, user_id, roles_json) VALUES (?, ?, ?);",
                         (TEST_GUILD_A, ADMIN_USER_ID, '[100]'))
            conn.execute("INSERT OR REPLACE INTO roles_cache (guild_id, user_id, roles_json) VALUES (?, ?, ?);",
                         (TEST_GUILD_A, REGULAR_USER_ID, '[200]'))
            conn.execute("INSERT OR REPLACE INTO roles_cache (guild_id, user_id, roles_json) VALUES (?, ?, ?);",
                         (TEST_GUILD_B, OTHER_USER_ID, '[200]'))

            # Seed Langosta Economy config for Guild A and B
            conn.execute("""
                INSERT OR REPLACE INTO economy_configs (guild_id, currency_name, currency_symbol, daily_reward, enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, 1, strftime('%s','now'), strftime('%s','now'));
            """, (str(TEST_GUILD_A), "Langostas", "🦞", 250))
            conn.execute("""
                INSERT OR REPLACE INTO economy_configs (guild_id, currency_name, currency_symbol, daily_reward, enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, 1, strftime('%s','now'), strftime('%s','now'));
            """, (str(TEST_GUILD_B), "Crabs", "🦀", 100))

            # Seed balances
            eco.modify_balance(conn, TEST_GUILD_A, REGULAR_USER_ID, cash_delta=1000, bank_delta=5000, source="test_seed", reason="initial")
            eco.modify_balance(conn, TEST_GUILD_A, ADMIN_USER_ID, cash_delta=2500, bank_delta=10000, source="test_seed", reason="initial")
            eco.modify_balance(conn, TEST_GUILD_B, OTHER_USER_ID, cash_delta=300, bank_delta=700, source="test_seed", reason="initial")

            # Seed shop items
            conn.execute("""
                INSERT OR REPLACE INTO shop_items (guild_id, item_id, name, price, description, category, role_id, stock, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, strftime('%s','now'));
            """, (str(TEST_GUILD_A), "rod_1", "Caña de Pescar", 150, "Atrapa langostas raras", "Herramientas", None, 10))
            conn.execute("""
                INSERT OR REPLACE INTO shop_items (guild_id, item_id, name, price, description, category, role_id, stock, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, strftime('%s','now'));
            """, (str(TEST_GUILD_B), "net_1", "Red de Cangrejos", 200, "Solo para Guild B", "Herramientas", None, 5))

            # Seed gang
            conn.execute("""
                INSERT OR REPLACE INTO gangs (guild_id, gang_id, id, name, tag, leader_id, level, bank, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 2, 50000, strftime('%s','now'));
            """, (str(TEST_GUILD_A), "gang_hl", 1, "Hermandad Langostera", "HL", str(ADMIN_USER_ID)))

            # Seed properties
            conn.execute("""
                INSERT OR REPLACE INTO properties (guild_id, user_id, property_type, property_id, level, purchased_at)
                VALUES (?, ?, 'residence', 'prop_mansion', 1, strftime('%s','now'));
            """, (str(TEST_GUILD_A), str(REGULAR_USER_ID)))

            # Seed loans
            conn.execute("""
                INSERT OR REPLACE INTO loans (guild_id, user_id, principal, owed, interest_rate, due_date, status, created_at)
                VALUES (?, ?, 1000, 1100, 0.10, strftime('%s','now') + 86400, 'active', strftime('%s','now'));
            """, (str(TEST_GUILD_A), str(REGULAR_USER_ID)))

            # Seed fixed deposit
            conn.execute("""
                INSERT OR REPLACE INTO bank_fixed_deposits (guild_id, user_id, principal, amount, interest_rate, term_days, mature_at, status, created_at)
                VALUES (?, ?, 2000, 2000, 0.05, 30, strftime('%s','now') + 86400, 'active', strftime('%s','now'));
            """, (str(TEST_GUILD_A), str(REGULAR_USER_ID)))

            # Seed miner
            conn.execute("""
                INSERT OR REPLACE INTO crypto_miners (guild_id, user_id, miner_type, hashrate, rig_tier, purchased_at)
                VALUES (?, ?, 'basic', 120, 1, strftime('%s','now'));
            """, (str(TEST_GUILD_A), str(REGULAR_USER_ID)))

            # Seed casino jackpot
            conn.execute("""
                INSERT OR REPLACE INTO casino_jackpot (guild_id, pool, updated_at)
                VALUES (?, 77777, strftime('%s','now'));
            """, (str(TEST_GUILD_A),))

            # Seed market listing
            conn.execute("""
                INSERT OR REPLACE INTO market_listings (guild_id, seller_id, item_id, quantity, qty, price_per_unit, price, status, created_at)
                VALUES (?, ?, 'rod_1', 1, 1, 120, 120, 'active', strftime('%s','now'));
            """, (str(TEST_GUILD_A), str(REGULAR_USER_ID)))

            # Seed pet
            conn.execute("""
                INSERT OR REPLACE INTO user_pets (guild_id, user_id, species_id, species_name, nickname, level, created_at)
                VALUES (?, ?, 'lobster', 'lobster', 'Pincitas', 3, strftime('%s','now'));
            """, (str(TEST_GUILD_A), str(REGULAR_USER_ID)))

            conn.commit()

        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        dashboard_server.DB_PATH = cls.old_db_path
        dashboard_server.require_guild_member = cls.old_require_guild_member
        dashboard_server.get_user_permissions = cls.old_get_user_permissions
        if os.path.exists(cls.temp_db_path):
            os.remove(cls.temp_db_path)

    def test_01_unauthenticated_requests_blocked(self):
        """Ensure endpoints require authentication and valid CSRF."""
        res = self.client.get(f"/api/guilds/{TEST_GUILD_A}/economy")
        self.assertEqual(res.status_code, 401)

        res_post = self.client.post(f"/api/guilds/{TEST_GUILD_A}/economy/settings", json={"enabled": True})
        self.assertIn(res_post.status_code, [401, 403])

        res_adjust = self.client.post(f"/api/guilds/{TEST_GUILD_A}/economy/users/{REGULAR_USER_ID}/balance", json={"cash_delta": 10})
        self.assertIn(res_adjust.status_code, [401, 403])

    def test_02_economy_overview_reads_langosta(self):
        """Test GET /api/guilds/{guild_id}/economy returns real Langosta data."""
        cookies, _ = make_auth_session(self.temp_db_path, ADMIN_USER_ID, "AdminTester")
        res = self.client.get(f"/api/guilds/{TEST_GUILD_A}/economy", cookies=cookies)
        self.assertEqual(res.status_code, 200)
        data = res.json()

        self.assertEqual(int(data["guild_id"]), TEST_GUILD_A)
        self.assertEqual(data["currency_symbol"], "🦞")
        self.assertEqual(data["currency_name"], "Langostas")

        ranking = data["ranking"]
        self.assertGreaterEqual(len(ranking), 2)

        admin_entry = next((u for u in ranking if int(u["user_id"]) == ADMIN_USER_ID), None)
        reg_entry = next((u for u in ranking if int(u["user_id"]) == REGULAR_USER_ID), None)

        self.assertIsNotNone(admin_entry)
        self.assertEqual(admin_entry["wallet"], 2500)
        self.assertEqual(admin_entry["balance"], 2500)
        self.assertEqual(admin_entry["bank"], 10000)
        self.assertEqual(admin_entry["total"], 12500)

        self.assertIsNotNone(reg_entry)
        self.assertEqual(reg_entry["wallet"], 1000)
        self.assertEqual(reg_entry["bank"], 5000)
        self.assertEqual(reg_entry["total"], 6000)

        shop = data["shop"]
        self.assertGreaterEqual(len(shop), 1)
        rod = next((i for i in shop if i["name"] == "Caña de Pescar"), None)
        self.assertIsNotNone(rod)
        self.assertEqual(rod["price"], 150)

    def test_03_guild_isolation_economy(self):
        """Ensure data from Guild A does not leak into Guild B."""
        cookies, _ = make_auth_session(self.temp_db_path, ADMIN_USER_ID, "AdminTester")
        res_b = self.client.get(f"/api/guilds/{TEST_GUILD_B}/economy", cookies=cookies)
        self.assertEqual(res_b.status_code, 200)
        data_b = res_b.json()

        self.assertEqual(int(data_b["guild_id"]), TEST_GUILD_B)
        self.assertEqual(data_b["currency_symbol"], "🦀")
        self.assertEqual(data_b["currency_name"], "Crabs")

        ranking_b = data_b["ranking"]
        self.assertEqual(len(ranking_b), 1)
        self.assertEqual(int(ranking_b[0]["user_id"]), OTHER_USER_ID)
        self.assertEqual(ranking_b[0]["wallet"], 300)

        shop_b = data_b["shop"]
        self.assertGreaterEqual(len(shop_b), 1)
        net = next((i for i in shop_b if i["name"] == "Red de Cangrejos"), None)
        self.assertIsNotNone(net)
        self.assertEqual(net["price"], 200)
        self.assertFalse(any(i["name"] == "Caña de Pescar" for i in shop_b))

    def test_04_economy_settings_update_authorized(self):
        """Test updating economy settings as admin updates economy_configs table."""
        cookies, headers = make_auth_session(self.temp_db_path, ADMIN_USER_ID, "AdminTester")

        res = self.client.get(f"/api/guilds/{TEST_GUILD_A}/economy/settings", cookies=cookies)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["currency_name"], "Langostas")
        self.assertEqual(res.json()["daily_reward"], 250)

        update_payload = {
            "currency_name": "Langostas Doradas",
            "currency_symbol": "🦐",
            "daily_reward": 500,
            "work_min": 75,
            "work_max": 200,
            "transfer_tax": 0.08,
            "bank_max": 100000
        }
        res_post = self.client.post(f"/api/guilds/{TEST_GUILD_A}/economy/settings", json=update_payload, cookies=cookies, headers=headers)
        self.assertEqual(res_post.status_code, 200)
        self.assertEqual(res_post.json()["status"], "ok")

        with sqlite3.connect(self.temp_db_path) as conn:
            cfg = eco.get_guild_config(conn, TEST_GUILD_A)
            self.assertEqual(cfg.currency_name, "Langostas Doradas")
            self.assertEqual(cfg.currency_symbol, "🦐")
            self.assertEqual(cfg.daily_reward, 500)
            self.assertEqual(cfg.bank_initial_capacity, 100000)

    def test_05_regular_user_cannot_update_settings(self):
        """Regular member without manage_config cannot modify economy settings."""
        cookies, headers = make_auth_session(self.temp_db_path, REGULAR_USER_ID, "RegularUser")
        res = self.client.post(f"/api/guilds/{TEST_GUILD_A}/economy/settings", json={"daily_reward": 9999}, cookies=cookies, headers=headers)
        self.assertEqual(res.status_code, 403)

    def test_06_staff_balance_adjust_records_ledger(self):
        """Test modifying user balance via staff endpoint modifies balance and records into ledger."""
        cookies, headers = make_auth_session(self.temp_db_path, ADMIN_USER_ID, "AdminTester")

        payload = {
            "cash_delta": 300,
            "bank_delta": -500,
            "reason": "Reembolso por bug verificado"
        }
        res = self.client.post(f"/api/guilds/{TEST_GUILD_A}/economy/users/{REGULAR_USER_ID}/balance", json=payload, cookies=cookies, headers=headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["wallet"], 1300)
        self.assertEqual(data["bank"], 4500)

        with sqlite3.connect(self.temp_db_path) as conn:
            cursor = conn.execute("""
                SELECT user_id, delta_wallet, delta_bank, new_wallet, source
                FROM economy_transactions
                WHERE guild_id = ? AND user_id = ?
                ORDER BY id DESC LIMIT 1;
            """, (str(TEST_GUILD_A), str(REGULAR_USER_ID)))
            row = cursor.fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(int(row[0]), REGULAR_USER_ID)
            self.assertEqual(row[1], 300)
            self.assertEqual(row[2], -500)
            self.assertEqual(row[3], 1300)
            self.assertIn("web_admin", row[4])

    def test_07_advanced_module_endpoints(self):
        """Verify all 9 advanced module endpoints return valid Langosta data."""
        cookies, _ = make_auth_session(self.temp_db_path, ADMIN_USER_ID, "AdminTester")

        # 1. Ledger
        res = self.client.get(f"/api/guilds/{TEST_GUILD_A}/economy/ledger", cookies=cookies)
        self.assertEqual(res.status_code, 200)
        ledger = res.json()["ledger"]
        self.assertGreaterEqual(len(ledger), 1)

        # 2. Market
        res = self.client.get(f"/api/guilds/{TEST_GUILD_A}/economy/market", cookies=cookies)
        self.assertEqual(res.status_code, 200)
        market = res.json()["market"]
        self.assertEqual(len(market), 1)
        self.assertEqual(market[0]["item_name"], "Caña de Pescar")
        self.assertEqual(market[0]["total_price"], 120)

        # 3. Gangs
        res = self.client.get(f"/api/guilds/{TEST_GUILD_A}/economy/gangs", cookies=cookies)
        self.assertEqual(res.status_code, 200)
        gangs = res.json()["gangs"]
        self.assertEqual(len(gangs), 1)
        self.assertEqual(gangs[0]["name"], "Hermandad Langostera")
        self.assertEqual(gangs[0]["tag"], "HL")

        # 4. Properties
        res = self.client.get(f"/api/guilds/{TEST_GUILD_A}/economy/properties", cookies=cookies)
        self.assertEqual(res.status_code, 200)
        props = res.json()["properties"]
        self.assertGreaterEqual(len(props), 1)
        prop = next(p for p in props if p["property_type"] in ("residence", "prop_mansion"))
        self.assertEqual(int(prop["owner_id"]), REGULAR_USER_ID)

        # 5. Loans
        res = self.client.get(f"/api/guilds/{TEST_GUILD_A}/economy/loans", cookies=cookies)
        self.assertEqual(res.status_code, 200)
        loans_data = res.json()
        self.assertEqual(len(loans_data["loans"]), 1)
        self.assertEqual(loans_data["loans"][0]["owed"], 1100)
        self.assertEqual(len(loans_data["fixed_deposits"]), 1)
        self.assertEqual(loans_data["fixed_deposits"][0]["amount"], 2000)

        # 6. Trading
        res = self.client.get(f"/api/guilds/{TEST_GUILD_A}/economy/trading", cookies=cookies)
        self.assertEqual(res.status_code, 200)
        trading = res.json()
        self.assertGreater(len(trading["assets"]), 0)
        self.assertEqual(len(trading["miners"]), 1)
        self.assertEqual(trading["miners"][0]["miner_model"], "basic")

        # 7. Casino
        res = self.client.get(f"/api/guilds/{TEST_GUILD_A}/economy/casino", cookies=cookies)
        self.assertEqual(res.status_code, 200)
        casino = res.json()
        self.assertEqual(casino["jackpot"], 77777)

        # 8. Pets
        res = self.client.get(f"/api/guilds/{TEST_GUILD_A}/economy/pets", cookies=cookies)
        self.assertEqual(res.status_code, 200)
        pets = res.json()["pets"]
        self.assertEqual(len(pets), 1)
        self.assertEqual(pets[0]["name"], "Pincitas")
        self.assertEqual(pets[0]["species"], "lobster")

        # 9. Missions
        res = self.client.get(f"/api/guilds/{TEST_GUILD_A}/economy/missions", cookies=cookies)
        self.assertEqual(res.status_code, 200)
        missions = res.json()
        self.assertGreater(len(missions["achievements"]), 0)


if __name__ == "__main__":
    unittest.main()
