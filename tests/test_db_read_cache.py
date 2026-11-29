"""Caché de lecturas calientes en utils.database.Database."""
import asyncio

from utils.database import Database


def _run(coro):
    return asyncio.run(coro)


def test_cached_read_and_invalidation_on_write(tmp_path):
    async def go():
        db = Database(str(tmp_path / "c.db"))
        await db.execute("CREATE TABLE auto_responses (guild_id INTEGER, trigger TEXT, response TEXT)")
        await db.execute("INSERT INTO auto_responses VALUES (1, 'hola', 'adiós')")
        q = "SELECT trigger, response FROM auto_responses WHERE guild_id = ?"
        first = await db.fetch_all_cached(q, 1)
        # Cambio por detrás (otro proceso): la caché sigue sirviendo lo anterior
        conn = await db._get_conn()
        await conn.execute("INSERT INTO auto_responses VALUES (1, 'x', 'y')")
        await conn.commit()
        stale = await db.fetch_all_cached(q, 1)
        # Escritura a través de execute(): invalida esa tabla al momento
        await db.execute("INSERT INTO auto_responses VALUES (1, 'z', 'w')")
        fresh = await db.fetch_all_cached(q, 1)
        await db.close()
        return first, stale, fresh

    first, stale, fresh = _run(go())
    assert len(first) == 1 and len(stale) == 1
    assert len(fresh) == 3


def test_cache_expires_after_ttl(tmp_path):
    async def go():
        db = Database(str(tmp_path / "t.db"))
        await db.execute("CREATE TABLE ai_settings (guild_id INTEGER, moderation_channel_id INTEGER)")
        q = "SELECT moderation_channel_id FROM ai_settings WHERE guild_id = ?"
        a = await db.fetch_cached(q, 5, ttl=0)
        conn = await db._get_conn()
        await conn.execute("INSERT INTO ai_settings VALUES (5, 99)")
        await conn.commit()
        b = await db.fetch_cached(q, 5, ttl=0)
        await db.close()
        return a, b

    a, b = _run(go())
    assert a is None and b[0] == 99


def test_premium_cache_invalidated_by_premium_write(tmp_path):
    class Bot:
        super_owner_id = 0

        def get_guild(self, gid):
            return None

    async def go():
        db = Database(str(tmp_path / "p.db"))
        await db.execute("CREATE TABLE premium_guilds (guild_id INTEGER PRIMARY KEY, activated_at TEXT, expires_at TEXT, plan TEXT)")
        before = await db.is_guild_premium(7, Bot())
        await db.execute("INSERT INTO premium_guilds VALUES (7, '', NULL, 'lifetime')")
        after = await db.is_guild_premium(7, Bot())
        await db.close()
        return before, after

    before, after = _run(go())
    assert before is False and after is True


def test_message_count_upsert(tmp_path):
    async def go():
        db = Database(str(tmp_path / "m.db"))
        await db.execute("CREATE TABLE message_count (user_id INTEGER, guild_id INTEGER, count INTEGER DEFAULT 0, PRIMARY KEY (user_id, guild_id))")
        q = """INSERT INTO message_count (user_id, guild_id, count) VALUES (?, ?, 1)
               ON CONFLICT(user_id, guild_id) DO UPDATE SET count = count + 1 RETURNING count"""
        counts = [(await db.execute_returning(q, 1, 2))[0] for _ in range(3)]
        await db.close()
        return counts

    assert _run(go()) == [1, 2, 3]
