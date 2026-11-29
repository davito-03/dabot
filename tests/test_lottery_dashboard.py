import os
import sqlite3

os.environ.setdefault("DATABASE_PATH", "/tmp/test_lottery.db")
os.environ.setdefault("DISCORD_TOKEN", "mock_token")
os.environ.setdefault("SUPER_OWNER_ID", "1")
os.environ.setdefault("DISCORD_CLIENT_ID", "mock_client")
os.environ.setdefault("DISCORD_CLIENT_SECRET", "mock_secret")

import pytest
from fastapi.testclient import TestClient

import dashboard_server as ds

GID = 555


@pytest.fixture
def client(tmp_path, monkeypatch):
    path = str(tmp_path / "eco.db")
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE economy (guild_id TEXT NOT NULL, user_id TEXT NOT NULL, wallet INTEGER NOT NULL DEFAULT 0,
                    bank INTEGER NOT NULL DEFAULT 0, inventory TEXT, PRIMARY KEY (guild_id, user_id))""")
    conn.execute("CREATE TABLE lottery (guild_id TEXT PRIMARY KEY, pot INTEGER NOT NULL DEFAULT 0, last_draw INTEGER NOT NULL DEFAULT 0)")
    conn.execute("INSERT INTO economy (guild_id, user_id, wallet, inventory) VALUES (?, ?, 1000, '{}')", (str(GID), "42"))
    conn.commit()
    conn.close()

    def _db():
        c = sqlite3.connect(path, check_same_thread=False)
        c.row_factory = sqlite3.Row
        try:
            yield c
        finally:
            c.close()

    async def _member(user, guild_id):
        return None

    monkeypatch.setattr(ds, "require_guild_member", _member)
    ds.app.dependency_overrides[ds.get_db] = _db
    ds.app.dependency_overrides[ds.get_current_user] = lambda: {"user_id": 42, "username": "x", "avatar": None, "access_token": "t"}
    yield TestClient(ds.app), path
    ds.app.dependency_overrides.clear()


def _buy(c, amount):
    return c.post(f"/api/guilds/{GID}/economy/lottery/buy", json={"amount": amount},
                  cookies={"csrf_token": "x"}, headers={"X-CSRF-Token": "x"})


def test_lottery_info_and_purchase(client):
    c, path = client
    info = c.get(f"/api/guilds/{GID}/economy/lottery")
    assert info.status_code == 200, info.text
    assert info.json()["pot"] == 0
    r = _buy(c, 3)
    assert r.status_code == 200, r.text
    assert r.json()["new_balance"] == 400 and r.json()["total_tickets"] == 3
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT wallet FROM economy").fetchone()[0] == 400
    assert conn.execute("SELECT pot FROM lottery").fetchone()[0] == 600


def test_lottery_limits(client):
    c, path = client
    assert _buy(c, 5).status_code == 200          # 5 × 200 = 1000: justo el saldo
    r = _buy(c, 1)
    assert r.status_code == 400 and "Saldo insuficiente" in r.json()["detail"]
    conn = sqlite3.connect(path)
    conn.execute("UPDATE economy SET wallet = 100000")
    conn.commit()
    assert _buy(c, 5).status_code == 200          # 10 boletos en total
    r = _buy(c, 1)
    assert r.status_code == 400 and "10 boletos" in r.json()["detail"]
    assert conn.execute("SELECT pot FROM lottery").fetchone()[0] == 2000
