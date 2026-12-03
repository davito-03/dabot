"""Async SQLite Database wrapper with WAL resilience, read cache, and schema delegation."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
import os
import re
import time

import aiosqlite


class Database:
    def __init__(self, db_name=None):
        self.db_name = db_name or os.environ.get("DATABASE_PATH", "dabot.db")
        self.logger = logging.getLogger("Dabot.Database")
        self._conn = None
        # Hot per-message reads (guild config, premium) are cached briefly. Writes made
        # through execute() invalidate the affected table at once; writes from the
        # dashboard process show up after the TTL.
        self._read_cache: dict[tuple, tuple[float, frozenset, object]] = {}
        self._premium_cache: dict[int, tuple[float, bool]] = {}

    async def _get_conn(self):
        """Get or create the persistent database connection."""
        if self._conn is None:
            self._conn = await aiosqlite.connect(self.db_name, timeout=30)
            await self._conn.execute("PRAGMA journal_mode=WAL")
            await self._conn.execute("PRAGMA busy_timeout=8000")
            await self._conn.execute("PRAGMA synchronous=NORMAL")
            await self._conn.execute("PRAGMA cache_size=-64000")
            await self._conn.execute("PRAGMA foreign_keys=ON")
        return self._conn

    async def _reset_conn(self):
        if self._conn:
            try:
                await self._conn.close()
            except Exception:
                pass
            self._conn = None

    async def close(self):
        """Close the persistent database connection."""
        await self._reset_conn()

    async def setup(self):
        self.logger.info("Setting up database...")
        db = await self._get_conn()
        from utils.db_schema import apply_core_schema

        await apply_core_schema(self, db)
        self.logger.info("Database setup complete.")

    _TRANSIENT = (
        "disk i/o error", "database is locked", "database is busy",
        "no active connection", "unable to open", "cannot start a transaction",
        "cannot operate on a closed database",
    )

    _FATAL_CONN = (
        "no active connection", "unable to open", "cannot operate on a closed database", "disk i/o error"
    )

    def _is_transient(self, err) -> bool:
        msg = str(err).lower()
        return any(token in msg for token in self._TRANSIENT)

    def _should_reset(self, err) -> bool:
        msg = str(err).lower()
        return any(token in msg for token in self._FATAL_CONN)

    def _normalize_args(self, args):
        if len(args) == 1 and isinstance(args[0], (tuple, list)):
            return args[0]
        return args

    _MAX_ATTEMPTS = 5
    _BACKOFF = (0.1, 0.25, 0.5, 1.0)

    async def _recover(self, err) -> None:
        """After a failed statement, drop any half-open transaction."""
        if self._should_reset(err):
            await self._reset_conn()
            return
        conn = self._conn
        if conn is not None:
            try:
                if conn.in_transaction:
                    await conn.rollback()
            except Exception:
                await self._reset_conn()

    async def _release(self) -> None:
        """Tras una escritura fallida que no se reintenta, cierra la transacción que dejó abierta.

        Si no, la base queda bloqueada para las demás conexiones (la web, la economía) hasta la
        próxima escritura del bot. Se confirma en vez de deshacer porque la conexión es compartida:
        lo que falló no dejó nada, y así no se pierde lo que otra corrutina tuviera a medias.
        """
        conn = self._conn
        try:
            if conn is not None and conn.in_transaction:
                await conn.commit()
        except Exception as e:
            self.logger.debug("db release: %s", e)

    _WRITE_TABLE = re.compile(r"^\s*(?:INSERT(?:\s+OR\s+\w+)?\s+INTO|REPLACE\s+INTO|UPDATE(?:\s+OR\s+\w+)?|DELETE\s+FROM)\s+[\"`\[]?(\w+)", re.I)
    _READ_TABLES = re.compile(r"\b(?:FROM|JOIN)\s+[\"`\[]?(\w+)", re.I)
    PREMIUM_TTL = 60.0

    def _invalidate_for_write(self, query: str) -> None:
        m = self._WRITE_TABLE.match(query or "")
        if not m:
            return
        table = m.group(1).lower()
        if table == "premium_guilds":
            self._premium_cache.clear()
        if self._read_cache:
            for key in [k for k, v in self._read_cache.items() if table in v[1]]:
                self._read_cache.pop(key, None)

    def invalidate_cache(self, table: str | None = None) -> None:
        """Drop cached reads for one table (or everything)."""
        if table is None:
            self._read_cache.clear()
            self._premium_cache.clear()
        else:
            self._invalidate_for_write(f"UPDATE {table}")

    async def _cached(self, kind: str, query: str, args, ttl: float):
        params = tuple(self._normalize_args(args))
        key = (kind, query, params)
        now = time.monotonic()
        hit = self._read_cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[2]
        result = await (self.fetch(query, *params) if kind == "one" else self.fetch_all(query, *params))
        tables = frozenset(t.lower() for t in self._READ_TABLES.findall(query))
        self._read_cache[key] = (now, tables, result)
        if len(self._read_cache) > 5000:
            cutoff = now - 600
            for k in [k for k, v in self._read_cache.items() if v[0] < cutoff]:
                self._read_cache.pop(k, None)
        return result

    async def fetch_cached(self, query, *args, ttl: float = 60.0):
        """fetch() cached for ttl seconds. Only for small, read-mostly config rows."""
        return await self._cached("one", query, args, ttl)

    async def fetch_all_cached(self, query, *args, ttl: float = 60.0):
        """fetch_all() cached for ttl seconds. Only for small, read-mostly config rows."""
        return await self._cached("all", query, args, ttl)

    async def execute(self, query, *args):
        params = self._normalize_args(args)
        self._invalidate_for_write(query)
        last_err = None
        for attempt in range(self._MAX_ATTEMPTS):
            try:
                db = await self._get_conn()
                cursor = await db.execute(query, params)
                last_id = cursor.lastrowid
                await db.commit()
                return last_id
            except Exception as e:
                last_err = e
                if not self._is_transient(e) or attempt == self._MAX_ATTEMPTS - 1:
                    await self._release()
                    raise
                self.logger.warning("db execute retry %s: %s", attempt + 1, e)
                await self._recover(e)
                await asyncio.sleep(self._BACKOFF[min(attempt, len(self._BACKOFF) - 1)])
        raise last_err

    async def execute_returning(self, query, *args):
        """Run a write with RETURNING, commit, and return the first row."""
        params = self._normalize_args(args)
        self._invalidate_for_write(query)
        last_err = None
        for attempt in range(self._MAX_ATTEMPTS):
            try:
                db = await self._get_conn()
                rows = await db.execute_fetchall(query, params)
                await db.commit()
                rows = list(rows)
                return rows[0] if rows else None
            except Exception as e:
                last_err = e
                if not self._is_transient(e) or attempt == self._MAX_ATTEMPTS - 1:
                    await self._recover(e)
                    raise
                self.logger.warning("db execute_returning retry %s: %s", attempt + 1, e)
                await self._recover(e)
                await asyncio.sleep(self._BACKOFF[min(attempt, len(self._BACKOFF) - 1)])
        raise last_err

    async def fetch(self, query, *args):
        params = self._normalize_args(args)
        last_err = None
        for attempt in range(self._MAX_ATTEMPTS):
            try:
                db = await self._get_conn()
                async with db.execute(query, params) as cursor:
                    return await cursor.fetchone()
            except Exception as e:
                last_err = e
                if not self._is_transient(e) or attempt == self._MAX_ATTEMPTS - 1:
                    raise
                self.logger.warning("db fetch retry %s: %s", attempt + 1, e)
                await self._recover(e)
                await asyncio.sleep(self._BACKOFF[min(attempt, len(self._BACKOFF) - 1)])
        raise last_err

    async def fetch_one(self, query, *args):
        return await self.fetch(query, *args)

    async def fetch_all(self, query, *args):
        params = self._normalize_args(args)
        last_err = None
        for attempt in range(self._MAX_ATTEMPTS):
            try:
                db = await self._get_conn()
                async with db.execute(query, params) as cursor:
                    return await cursor.fetchall()
            except Exception as e:
                last_err = e
                if not self._is_transient(e) or attempt == self._MAX_ATTEMPTS - 1:
                    raise
                self.logger.warning("db fetch_all retry %s: %s", attempt + 1, e)
                await self._recover(e)
                await asyncio.sleep(self._BACKOFF[min(attempt, len(self._BACKOFF) - 1)])
        raise last_err

    async def is_user_premium(self, user_id: int) -> bool:
        """User-level premium is retired. Keep the method so old calls don't crash."""
        return False

    async def is_guild_premium(self, guild, bot) -> bool:
        guild_id = guild if isinstance(guild, int) else getattr(guild, "id", None)
        if guild_id is None:
            return False
        hit = self._premium_cache.get(int(guild_id))
        now = time.monotonic()
        if hit and now - hit[0] < self.PREMIUM_TTL:
            return hit[1]
        result = await self._is_guild_premium_uncached(guild, guild_id, bot)
        self._premium_cache[int(guild_id)] = (now, result)
        return result

    async def _is_guild_premium_uncached(self, guild, guild_id, bot) -> bool:
        guild_obj = bot.get_guild(int(guild_id)) if isinstance(guild, int) else guild
        super_owner_id = int(os.getenv("SUPER_OWNER_ID") or "0")
        if bot and getattr(bot, "super_owner_id", 0):
            super_owner_id = int(bot.super_owner_id)

        row = await self.fetch(
            "SELECT expires_at, plan FROM premium_guilds WHERE guild_id = ?",
            int(guild_id),
        )
        plan = None
        exp = None
        if row:
            exp = row[0] if not hasattr(row, "keys") else row["expires_at"]
            try:
                plan = row[1] if not hasattr(row, "keys") else row["plan"]
            except Exception:
                plan = None
        if str(plan or "").lower() in ("disabled", "off", "none", "revoked"):
            return False
        from utils.premium import is_active
        if row and is_active(exp, plan):
            return True
        if guild_obj and getattr(guild_obj, "owner_id", None) == super_owner_id:
            return True
        return False

    async def get_user_lastfm(self, user_id: int) -> str | None:
        row = await self.fetch_one("SELECT lastfm_username FROM user_lastfm WHERE user_id = ?", user_id)
        if row:
            return row["lastfm_username"] if isinstance(row, dict) else row[0]
        return None

    async def set_user_lastfm(self, user_id: int, username: str):
        now = datetime.now(timezone.utc).isoformat()
        await self.execute(
            """INSERT INTO user_lastfm (user_id, lastfm_username, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET
                   lastfm_username = excluded.lastfm_username,
                   updated_at = excluded.updated_at""",
            user_id, username, now
        )

    async def delete_user_lastfm(self, user_id: int):
        await self.execute("DELETE FROM user_lastfm WHERE user_id = ?", user_id)
