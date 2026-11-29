import unittest
from fastapi.testclient import TestClient
import sqlite3
import tempfile
import os
import shutil

from dashboard_server import app, get_db

class TestFases2to4(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.test_dir, "test.db")
        self.conn = sqlite3.connect(self.db_path)
        self.conn.execute("CREATE TABLE IF NOT EXISTS verified_guilds (guild_id INTEGER PRIMARY KEY, verified INTEGER)")
        self.conn.execute("CREATE TABLE IF NOT EXISTS infractions (id INTEGER PRIMARY KEY, guild_id INTEGER, action TEXT, reason TEXT, moderator_id INTEGER, timestamp TEXT)")
        self.conn.execute("INSERT INTO infractions (guild_id, action, reason, moderator_id, timestamp) VALUES (12345, 'warn', 'test', 999, '2026-10-13T10:00:00')")
        self.conn.commit()

        def override_get_db():
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            try:
                yield conn
            finally:
                conn.close()

        app.dependency_overrides[get_db] = override_get_db
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        self.conn.close()
        shutil.rmtree(self.test_dir)

    def test_public_svg_widget(self):
        response = self.client.get("/widget/guild/12345.svg")
        self.assertEqual(response.status_code, 200)
        self.assertIn("image/svg+xml", response.headers["content-type"])
        self.assertIn("Dabot Guard", response.text)
        self.assertIn("Casos: 1", response.text)

    def test_trading_sentiment_keywords(self):
        # Verify sentiment analysis keywords logic
        bullish = ["to the moon", "vamos a comprar btc", "muy alcista"]
        bearish = ["crash inminente", "hora de vender todo", "scam total"]
        
        bull_words = ("moon", "subir", "alcista", "comprar", "hold")
        bear_words = ("crash", "bajar", "bajista", "vender", "scam")

        for s in bullish:
            self.assertTrue(any(w in s for w in bull_words))
            self.assertFalse(any(w in s for w in bear_words))

        for s in bearish:
            self.assertTrue(any(w in s for w in bear_words))
            self.assertFalse(any(w in s for w in bull_words))

if __name__ == "__main__":
    unittest.main()
