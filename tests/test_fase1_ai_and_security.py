import unittest
import sqlite3
import tempfile
import os
import shutil
from datetime import datetime, timezone

from utils.ai_quota import (
    ensure_schema_sync,
    check_and_consume_quota,
    get_guild_quota_status,
    current_period,
    QUOTA_LIMITS,
)


class MockDatabase:
    def __init__(self, db_path: str):
        self.db_path = db_path

    async def fetch(self, query: str, *args):
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()
        cur.execute(query, args)
        row = cur.fetchone()
        conn.close()
        return row

    async def execute(self, query: str, *args):
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()
        cur.execute(query, args)
        conn.commit()
        conn.close()


class MockBot:
    def __init__(self, db_path: str):
        self.db = MockDatabase(db_path)


class TestAIQuotaAndSecurity(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.test_dir, "test_dabot.db")
        conn = sqlite3.connect(self.db_path)
        # Create premium_guilds table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS premium_guilds (
                guild_id INTEGER PRIMARY KEY,
                plan TEXT,
                expires_at TEXT
            )
        """)
        ensure_schema_sync(conn)
        conn.close()
        self.bot = MockBot(self.db_path)

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    async def test_quota_initial_state(self):
        status = await get_guild_quota_status(self.bot, 123456789, "tickets")
        self.assertFalse(status["is_premium"])
        self.assertEqual(status["used"], 0)
        self.assertEqual(status["max"], QUOTA_LIMITS["tickets"]["free_limit"])
        self.assertEqual(status["remaining"], QUOTA_LIMITS["tickets"]["free_limit"])

    async def test_free_quota_consumption_and_exhaustion(self):
        guild_id = 111222333
        limit = QUOTA_LIMITS["tickets"]["free_limit"]

        # Consume up to limit
        for i in range(1, limit + 1):
            allowed, used, max_q, msg = await check_and_consume_quota(self.bot, guild_id, "tickets")
            self.assertTrue(allowed)
            self.assertEqual(used, i)
            self.assertEqual(max_q, limit)

        # Next one should be blocked
        allowed, used, max_q, msg = await check_and_consume_quota(self.bot, guild_id, "tickets")
        self.assertFalse(allowed)
        self.assertEqual(used, limit)
        self.assertEqual(max_q, limit)
        self.assertIn("alcanzado el límite", msg)

    async def test_premium_quota_expansion(self):
        guild_id = 999888777
        # Insert active premium record (future date)
        future_date = "2099-12-31T23:59:59"
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO premium_guilds (guild_id, plan, expires_at) VALUES (?, ?, ?)",
            (guild_id, "monthly", future_date)
        )
        conn.commit()
        conn.close()

        status = await get_guild_quota_status(self.bot, guild_id, "recap")
        self.assertTrue(status["is_premium"])
        self.assertEqual(status["max"], QUOTA_LIMITS["recap"]["premium_limit"])

        # Check consumption under premium
        allowed, used, max_q, msg = await check_and_consume_quota(self.bot, guild_id, "recap")
        self.assertTrue(allowed)
        self.assertEqual(used, 1)
        self.assertEqual(max_q, QUOTA_LIMITS["recap"]["premium_limit"])

    def test_daily_vs_monthly_period_formatting(self):
        daily_period = current_period("daily")
        monthly_period = current_period("monthly")
        now = datetime.now(timezone.utc)
        self.assertEqual(daily_period, now.strftime("%Y-%m-%d"))
        self.assertEqual(monthly_period, now.strftime("%Y-%m"))


if __name__ == "__main__":
    unittest.main()
