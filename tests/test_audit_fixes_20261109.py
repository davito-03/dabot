"""Regresiones de la auditoría del 2026-11-09."""
import asyncio
import datetime
import os
import sqlite3
import tempfile
from unittest.mock import MagicMock

os.environ.setdefault("DATABASE_PATH", "/tmp/test_audit_fixes.db")
os.environ.setdefault("DISCORD_TOKEN", "mock_token")
os.environ.setdefault("SUPER_OWNER_ID", "1")
os.environ.setdefault("DISCORD_CLIENT_ID", "mock_client")
os.environ.setdefault("DISCORD_CLIENT_SECRET", "mock_secret")

import pytest
from fastapi.testclient import TestClient

import dashboard_server
from dashboard_server import app


client = TestClient(app)


@pytest.mark.parametrize("value", ["/\\evil.com", "/\\/evil.com", "//evil.com", "https://evil.com", "/ok\r\nSet-Cookie: x=1"])
def test_safe_next_rejects_offsite(value):
    assert dashboard_server._safe_next(value) == "/dashboard"


def test_safe_next_keeps_local_paths():
    assert dashboard_server._safe_next("/verify/123") == "/verify/123"


def test_internal_playlist_requires_token(monkeypatch):
    monkeypatch.setattr(dashboard_server, "INTERNAL_API_TOKEN", "s3cret")
    url = "/api/internal/generate-ai-playlist"
    body = {"prompt": "techno para programar"}
    # Sin token (aunque venga de una IP 172.x como el túnel de Cloudflare)
    assert client.post(url, json=body).status_code == 403
    # Token correcto pero llegando por Cloudflare
    assert client.post(url, json=body, headers={"X-Internal-Token": "s3cret", "CF-Ray": "abc"}).status_code == 403
    # Token incorrecto
    assert client.post(url, json=body, headers={"X-Internal-Token": "nope"}).status_code == 403


def test_internal_playlist_accepts_token(monkeypatch):
    monkeypatch.setattr(dashboard_server, "INTERNAL_API_TOKEN", "s3cret")

    async def fake_generate(prompt):
        return {"title": "ok", "tracks": []}

    import utils.ai_music
    monkeypatch.setattr(utils.ai_music, "generate_ai_playlist", fake_generate)
    res = client.post(
        "/api/internal/generate-ai-playlist",
        json={"prompt": "techno para programar"},
        headers={"X-Internal-Token": "s3cret"},
    )
    assert res.status_code == 200
    assert res.json()["title"] == "ok"


def test_internal_playlist_disabled_without_configured_token(monkeypatch):
    monkeypatch.setattr(dashboard_server, "INTERNAL_API_TOKEN", "")
    res = client.post("/api/internal/generate-ai-playlist", json={"prompt": "hola"}, headers={"X-Internal-Token": ""})
    assert res.status_code == 403


def test_purge_expired_sessions(monkeypatch, tmp_path):
    db_path = str(tmp_path / "s.db")
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE web_sessions (session_id TEXT PRIMARY KEY, user_id INTEGER, username TEXT, avatar TEXT, access_token TEXT, expires_at TEXT)")
    conn.execute("CREATE TABLE web_oauth_states (state TEXT PRIMARY KEY, code_verifier TEXT, next_path TEXT, created_at TEXT)")
    now = datetime.datetime.now()
    conn.execute("INSERT INTO web_sessions VALUES ('old', 1, 'a', NULL, 't', ?)", ((now - datetime.timedelta(days=1)).isoformat(),))
    conn.execute("INSERT INTO web_sessions VALUES ('new', 1, 'a', NULL, 't', ?)", ((now + datetime.timedelta(days=1)).isoformat(),))
    conn.execute("INSERT INTO web_oauth_states VALUES ('s', 'v', '/', ?)", ((now - datetime.timedelta(hours=1)).isoformat(),))
    conn.commit()
    conn.close()
    monkeypatch.setattr(dashboard_server, "DB_PATH", db_path)
    assert dashboard_server._purge_expired_web_rows() == 1
    conn = sqlite3.connect(db_path)
    assert [r[0] for r in conn.execute("SELECT session_id FROM web_sessions")] == ["new"]
    assert conn.execute("SELECT COUNT(*) FROM web_oauth_states").fetchone()[0] == 0
    conn.close()


def test_widget_escapes_guild_name(monkeypatch, tmp_path):
    db_path = str(tmp_path / "w.db")
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE verified_guilds (guild_id INTEGER)")
    conn.execute("CREATE TABLE infractions (guild_id INTEGER)")
    conn.execute("CREATE TABLE cached_guilds (guild_id INTEGER PRIMARY KEY, name TEXT, icon TEXT, member_count INTEGER, updated_at TEXT)")
    conn.execute("CREATE TABLE server_discovery (guild_id INTEGER, invite_url TEXT, member_count INTEGER, name TEXT)")
    conn.execute("INSERT INTO cached_guilds VALUES (5, '<script>x</script>', NULL, 3, '')")
    conn.execute("INSERT INTO server_discovery VALUES (5, 'javascript:alert(1)', 3, 'n')")
    conn.commit()
    conn.close()

    def _db():
        c = sqlite3.connect(db_path)
        c.row_factory = sqlite3.Row
        try:
            yield c
        finally:
            c.close()

    app.dependency_overrides[dashboard_server.get_db] = _db
    try:
        svg = client.get("/widget/guild/5.svg").text
        page = client.get("/widget/guild/5").text
    finally:
        app.dependency_overrides.pop(dashboard_server.get_db, None)
    assert "<script>x" not in svg and "&lt;script&gt;" in svg
    assert "<script>x" not in page
    assert "javascript:alert" not in page


def test_db_execute_recovers_from_locked(tmp_path):
    from utils.database import Database

    async def run():
        db = Database(str(tmp_path / "d.db"))
        await db.execute("CREATE TABLE t (x INTEGER)")
        calls = {"n": 0}
        real_conn = await db._get_conn()
        real_execute = real_conn.execute

        async def flaky(query, params=()):
            if query.startswith("INSERT") and calls["n"] < 2:
                calls["n"] += 1
                raise sqlite3.OperationalError("database is locked")
            return await real_execute(query, params)

        real_conn.execute = flaky
        db._BACKOFF = (0, 0, 0, 0)
        await db.execute("INSERT INTO t VALUES (?)", 1)
        real_conn.execute = real_execute
        row = await db.fetch("SELECT COUNT(*) FROM t")
        await db.close()
        return calls["n"], row[0]

    tries, count = asyncio.run(run())
    assert tries == 2 and count == 1


def test_can_view_audit_handles_missing_me():
    from cogs.logging import _can_view_audit

    assert _can_view_audit(MagicMock(me=None)) is False
    me = MagicMock()
    me.guild_permissions.view_audit_log = True
    assert _can_view_audit(MagicMock(me=me)) is True
