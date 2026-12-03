"""utils/economy/async_bridge.py - Thread-safe async SQLite runner for synchronous economy modules."""

from __future__ import annotations

import asyncio
import sqlite3
import weakref
from typing import Any, Callable, TypeVar

from utils.economy.config import resolve_db_path

T = TypeVar("T")

_LOOP_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]] = weakref.WeakKeyDictionary()


def resolve_db_target(db_or_path: Any = None) -> str:
    """Resolve SQLite file path from a `Database`, path string, or environment."""
    if isinstance(db_or_path, str) and db_or_path:
        return db_or_path
    db_name = getattr(db_or_path, "db_name", None)
    if db_name:
        return str(db_name)
    return resolve_db_path()


def _lock_for(db_path: str) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    locks = _LOOP_LOCKS.get(loop)
    if locks is None:
        locks = {}
        _LOOP_LOCKS[loop] = locks
    lock = locks.get(db_path)
    if lock is None:
        lock = asyncio.Lock()
        locks[db_path] = lock
    return lock


def open_economy_connection(db_path: str) -> sqlite3.Connection:
    """Open a WAL-configured synchronous connection suitable for economy transactions."""
    con = sqlite3.connect(db_path, timeout=15.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=8000")
    con.execute("PRAGMA synchronous=NORMAL")
    return con


async def run_economy(
    db_or_path: Any,
    fn: Callable[[sqlite3.Connection], T],
    *,
    write: bool = True,
) -> T:
    """Execute a synchronous `utils.economy` repository function without blocking the loop."""
    db_path = resolve_db_target(db_or_path)

    def _worker() -> T:
        con = open_economy_connection(db_path)
        try:
            return fn(con)
        finally:
            con.close()

    if write:
        async with _lock_for(db_path):
            res = await asyncio.to_thread(_worker)
    else:
        res = await asyncio.to_thread(_worker)

    if write and hasattr(db_or_path, "invalidate_cache"):
        try:
            db_or_path.invalidate_cache()
        except Exception:
            pass
    return res
