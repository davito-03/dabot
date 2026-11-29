"""Caché de consultas a Discord de la dashboard (servidores del usuario y miembros)."""
import asyncio
import os
import time

os.environ.setdefault("DATABASE_PATH", "/tmp/test_discord_cache.db")
os.environ.setdefault("DISCORD_TOKEN", "mock_token")
os.environ.setdefault("SUPER_OWNER_ID", "1")
os.environ.setdefault("DISCORD_CLIENT_ID", "mock_client")
os.environ.setdefault("DISCORD_CLIENT_SECRET", "mock_secret")

import pytest
from fastapi import HTTPException

import dashboard_server as ds


USER = {"user_id": 42, "access_token": "tok"}


@pytest.fixture(autouse=True)
def _clean_caches():
    ds._user_guilds_cache.clear()
    ds._member_cache.clear()
    ds._discord_inflight.clear()
    yield
    ds._user_guilds_cache.clear()
    ds._member_cache.clear()
    ds._discord_inflight.clear()


def test_concurrent_calls_hit_discord_once(monkeypatch):
    calls = {"n": 0}

    async def fake_raw(token):
        calls["n"] += 1
        await asyncio.sleep(0.05)
        return [{"id": "7", "permissions": "8"}]

    monkeypatch.setattr(ds, "_get_user_guilds_raw", fake_raw)

    async def run():
        results = await asyncio.gather(*(ds.fetch_user_guilds(USER) for _ in range(20)))
        again = await ds.fetch_user_guilds(USER)  # dentro del TTL: de caché
        return results, again

    results, again = asyncio.run(run())
    assert calls["n"] == 1
    assert all(r == [{"id": "7", "permissions": "8"}] for r in results)
    assert again == results[0]


def test_expired_session_raises_401_and_clears_cache(monkeypatch):
    async def fake_raw(token):
        raise ds.DiscordUserGuildsError(401)

    monkeypatch.setattr(ds, "_get_user_guilds_raw", fake_raw)
    ds._user_guilds_cache["42"] = (time.time() - 3600, [{"id": "1"}])
    with pytest.raises(HTTPException) as exc:
        asyncio.run(ds.fetch_user_guilds(USER, strict=True))
    assert exc.value.status_code == 401
    assert "42" not in ds._user_guilds_cache
    assert asyncio.run(ds.fetch_user_guilds(USER, strict=False)) is None


def test_discord_outage_serves_recent_copy(monkeypatch):
    async def fake_raw(token):
        raise ds.DiscordUserGuildsError(502)

    monkeypatch.setattr(ds, "_get_user_guilds_raw", fake_raw)
    ds._user_guilds_cache["42"] = (time.time() - 120, [{"id": "9"}])  # caducada pero reciente
    assert asyncio.run(ds.fetch_user_guilds(USER)) == [{"id": "9"}]


def test_discord_outage_without_copy_is_502(monkeypatch):
    async def fake_raw(token):
        raise ds.DiscordUserGuildsError(500)

    monkeypatch.setattr(ds, "_get_user_guilds_raw", fake_raw)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(ds.fetch_user_guilds(USER))
    assert exc.value.status_code == 502


def test_member_lookup_is_cached_including_not_member(monkeypatch):
    calls = {"n": 0}

    async def fake_member(guild_id, user_id):
        calls["n"] += 1
        return None if user_id == 2 else {"roles": ["5"]}

    monkeypatch.setattr(ds, "_get_member_raw", fake_member)

    async def run():
        a = await ds.fetch_guild_member(10, 1)
        b = await ds.fetch_guild_member(10, 1)
        c = await ds.fetch_guild_member(10, 2)
        d = await ds.fetch_guild_member(10, 2)
        return a, b, c, d

    a, b, c, d = asyncio.run(run())
    assert a == b == {"roles": ["5"]}
    assert c is None and d is None
    assert calls["n"] == 2


def test_permissions_use_cached_lookups(monkeypatch, tmp_path):
    import sqlite3

    db = sqlite3.connect(str(tmp_path / "p.db"), check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE staff_permissions (guild_id INTEGER, role_id INTEGER, permissions TEXT, scope_type TEXT, scoped_channels TEXT)")
    db.execute("INSERT INTO staff_permissions VALUES (10, 5, '[\"tickets\"]', 'global', NULL)")
    db.commit()
    counts = {"guilds": 0, "member": 0}

    async def fake_guilds(token):
        counts["guilds"] += 1
        return [{"id": "10", "permissions": "0"}]

    async def fake_member(guild_id, user_id):
        counts["member"] += 1
        return {"roles": ["5"]}

    monkeypatch.setattr(ds, "_get_user_guilds_raw", fake_guilds)
    monkeypatch.setattr(ds, "_get_member_raw", fake_member)

    async def run():
        out = []
        for _ in range(5):
            out.append(await ds.get_user_permissions(USER, 10, db))
        return out

    perms = asyncio.run(run())
    assert all("tickets" in p["permissions"] and not p["is_admin"] for p in perms)
    assert counts == {"guilds": 1, "member": 1}


def test_music_routes_require_membership(monkeypatch):
    from fastapi.testclient import TestClient

    async def fake_guilds(token):
        return [{"id": "999", "permissions": "0"}]  # el usuario NO está en el servidor 10

    monkeypatch.setattr(ds, "_get_user_guilds_raw", fake_guilds)

    def fake_user():
        return {"user_id": 42, "username": "x", "avatar": None, "access_token": "tok"}

    ds.app.dependency_overrides[ds.get_current_user] = fake_user
    try:
        client = TestClient(ds.app)
        csrf = {"csrf_token": "c"}
        h = {"X-CSRF-Token": "c"}
        assert client.get("/api/guilds/10/music/player").status_code == 403
        assert client.get("/api/guilds/10/music/lyrics").status_code == 403
        r = client.post("/api/guilds/10/music/command", json={"command": "skip", "payload": {}}, cookies=csrf, headers=h)
        assert r.status_code == 403
        r = client.post("/api/guilds/10/music/ai-session", json={"prompt": "rock"}, cookies=csrf, headers=h)
        assert r.status_code == 403
    finally:
        ds.app.dependency_overrides.pop(ds.get_current_user, None)
