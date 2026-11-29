import unittest
import sqlite3
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from utils import alt_intel


class TestVerificationSecurity(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS verification_config (
                guild_id INTEGER PRIMARY KEY,
                enabled INTEGER DEFAULT 1,
                verification_channel_id INTEGER,
                unverified_role_id INTEGER,
                verified_role_id INTEGER,
                verification_type TEXT DEFAULT 'emoji',
                alts_channel_id INTEGER
            )
        """)
        alt_intel.ensure_schema_sync(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_schema_created(self):
        cur = self.conn.cursor()
        cols = [c[1] for c in cur.execute("PRAGMA table_info(verification_config)").fetchall()]
        self.assertIn("security_level", cols)
        self.assertIn("min_account_age_days", cols)
        self.assertIn("block_default_avatar", cols)
        self.assertIn("quarantine_alts", cols)
        self.assertIn("cross_server_check", cols)

    def test_known_bad_actors(self):
        cur = self.conn.cursor()
        cur.execute(
            "INSERT INTO known_bad_actors (user_id, reason, source, risk_level, added_at) VALUES (?, ?, ?, ?, ?)",
            (999888, "Known Discord Token Spammer", "global_blacklist", "critical", "2026-10-13T00:00:00"),
        )
        self.conn.commit()

        rep = alt_intel.check_threat_reputation(self.conn, 999888)
        self.assertTrue(rep.get("flagged"))
        self.assertEqual(rep.get("risk_level"), "critical")
        self.assertIn("Spammer", rep.get("reason"))

        clean_rep = alt_intel.check_threat_reputation(self.conn, 111222)
        self.assertFalse(clean_rep.get("flagged"))

    def test_compute_risk_signals(self):
        # 1. Old account with custom avatar and badge
        risk_good = alt_intel.compute_risk(
            matches=[],
            account_created="2020-01-01T00:00:00",
            user_id=1001,
            avatar_hash="custom_avatar_hash_123",
            public_flags=64, # HypeSquad badge
            reputation={"flagged": False},
            timezone_mismatch=False,
        )
        self.assertEqual(risk_good["score"], 0)
        self.assertEqual(risk_good["label"], "low")

        # 2. Brand new account without avatar, with timezone mismatch and bad reputation
        risk_bad = alt_intel.compute_risk(
            matches=[{"user_id": 1002, "score": 80}],
            account_created="2026-10-13T03:00:00", # fresh
            user_id=1003,
            avatar_hash="", # default avatar
            public_flags=0,
            reputation={"flagged": True, "reason": "Known raider"},
            timezone_mismatch=True,
        )
        self.assertGreaterEqual(risk_bad["score"], 85)
        self.assertEqual(risk_bad["label"], "critical")
        self.assertIn("Avatar por defecto", risk_bad["signals"])
        self.assertIn("Discrepancia horaria (Posible proxy/VPN)", risk_bad["signals"])


if __name__ == "__main__":
    unittest.main()
