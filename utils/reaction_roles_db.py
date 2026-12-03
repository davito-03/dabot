"""Database schema and CRUD helpers for Reaction Roles and Giveaways (Bot + Dashboard)."""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Optional

REACTION_ROLES_AND_GIVEAWAYS_STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS reaction_roles (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      message_id INTEGER NOT NULL,
      channel_id INTEGER NOT NULL,
      guild_id INTEGER NOT NULL,
      emoji TEXT NOT NULL,
      role_id INTEGER NOT NULL,
      created_at INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
      UNIQUE (message_id, emoji)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_reaction_roles_lookup ON reaction_roles (message_id, emoji, role_id);",
    "CREATE INDEX IF NOT EXISTS idx_reaction_roles_guild ON reaction_roles (guild_id, id DESC);",
    "CREATE INDEX IF NOT EXISTS idx_reaction_roles_role ON reaction_roles (role_id);",
    """
    CREATE TABLE IF NOT EXISTS giveaways (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER,
        channel_id INTEGER,
        message_id INTEGER,
        prize TEXT,
        winners_count INTEGER,
        end_time TEXT,
        host_id INTEGER,
        requirements TEXT,
        participants TEXT,
        ended BOOLEAN DEFAULT 0
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_giveaways_active ON giveaways (ended, end_time);",
    "CREATE INDEX IF NOT EXISTS idx_giveaways_message ON giveaways (message_id);",
    "CREATE INDEX IF NOT EXISTS idx_giveaways_guild_ended ON giveaways (guild_id, ended, id DESC);",
]


async def ensure_reaction_roles_and_giveaways_schema(db: Any) -> None:
    """Create reaction_roles and giveaways tables and indexes idempotently."""
    for stmt in REACTION_ROLES_AND_GIVEAWAYS_STATEMENTS:
        await db.execute(stmt)


# ---------------------------------------------------------------------------
# Asynchronous Helpers (bot Database wrapper)
# ---------------------------------------------------------------------------

async def get_reaction_role(db: Any, message_id: int, emoji: str) -> Optional[int]:
    """O(1) lookup returning role_id for (message_id, normalized emoji)."""
    row = await db.fetch(
        "SELECT role_id FROM reaction_roles WHERE message_id = ? AND emoji = ? LIMIT 1",
        int(message_id), str(emoji),
    )
    return row[0] if row else None


async def add_reaction_role(
    db: Any, guild_id: int, channel_id: int, message_id: int, emoji: str, role_id: int
) -> int:
    """Add or update a reaction role mapping."""
    return await db.execute(
        """INSERT INTO reaction_roles (guild_id, channel_id, message_id, emoji, role_id)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(message_id, emoji) DO UPDATE SET
               role_id = excluded.role_id,
               channel_id = excluded.channel_id,
               guild_id = excluded.guild_id""",
        int(guild_id), int(channel_id), int(message_id), str(emoji), int(role_id),
    )


async def delete_reaction_role_by_id(db: Any, guild_id: int, rr_id: int) -> bool:
    """Delete reaction role by primary key scoped to guild_id."""
    await db.execute(
        "DELETE FROM reaction_roles WHERE id = ? AND guild_id = ?",
        int(rr_id), int(guild_id),
    )
    return True


async def delete_reaction_role_by_emoji(db: Any, guild_id: int, message_id: int, emoji: str) -> bool:
    """Delete a specific emoji mapping for a message."""
    await db.execute(
        "DELETE FROM reaction_roles WHERE guild_id = ? AND message_id = ? AND emoji = ?",
        int(guild_id), int(message_id), str(emoji),
    )
    return True


async def get_guild_reaction_roles(db: Any, guild_id: int) -> list[dict]:
    """Fetch all reaction roles for a guild."""
    rows = await db.fetch_all(
        """SELECT id, message_id, channel_id, guild_id, emoji, role_id, created_at
           FROM reaction_roles
           WHERE guild_id = ?
           ORDER BY id DESC""",
        int(guild_id),
    )
    return [
        {
            "id": r[0],
            "message_id": r[1],
            "channel_id": r[2],
            "guild_id": r[3],
            "emoji": r[4],
            "role_id": r[5],
            "created_at": r[6],
        }
        for r in rows
    ]


async def delete_reaction_roles_for_message(db: Any, message_id: int) -> int:
    """Purge all reaction roles for a deleted message."""
    cursor = await db.execute("DELETE FROM reaction_roles WHERE message_id = ?", int(message_id))
    return cursor or 0


async def delete_reaction_roles_for_role(db: Any, role_id: int) -> int:
    """Purge all mappings pointing to a deleted role."""
    cursor = await db.execute("DELETE FROM reaction_roles WHERE role_id = ?", int(role_id))
    return cursor or 0


async def get_all_monitored_messages(db: Any) -> set[int]:
    """Return distinct message_ids with reaction roles to hydrate L1 cache."""
    rows = await db.fetch_all("SELECT DISTINCT message_id FROM reaction_roles")
    return {r[0] for r in rows}


async def get_active_giveaways_due(db: Any, now_iso: str) -> list[tuple]:
    """Fetch active giveaways whose deadline has passed."""
    return await db.fetch_all(
        "SELECT * FROM giveaways WHERE ended = 0 AND end_time <= ?",
        now_iso,
    )


async def get_guild_giveaways_summary(
    db: Any, guild_id: int, limit: int = 50, offset: int = 0
) -> list[dict]:
    """Fetch giveaways for dashboard display with lightweight participant count."""
    rows = await db.fetch_all(
        """SELECT id, guild_id, channel_id, message_id, prize, winners_count,
                  end_time, host_id, requirements, ended,
                  CASE WHEN participants IS NOT NULL AND participants != ''
                       THEN json_array_length(participants)
                       ELSE 0 END AS entry_count
           FROM giveaways
           WHERE guild_id = ?
           ORDER BY id DESC
           LIMIT ? OFFSET ?""",
        int(guild_id), limit, offset,
    )
    res = []
    for r in rows:
        try:
            reqs = json.loads(r[8]) if r[8] else {}
        except Exception:
            reqs = {}
        res.append({
            "id": r[0],
            "guild_id": r[1],
            "channel_id": r[2],
            "message_id": r[3],
            "prize": r[4],
            "winners_count": r[5],
            "end_time": r[6],
            "host_id": r[7],
            "requirements": reqs,
            "ended": bool(r[9]),
            "status": "ended" if r[9] else "active",
            "entry_count": r[10] or 0,
        })
    return res


async def end_giveaway_db(db: Any, giveaway_id: int) -> bool:
    """Mark a giveaway as ended in the database."""
    await db.execute("UPDATE giveaways SET ended = 1 WHERE id = ?", int(giveaway_id))
    return True


# ---------------------------------------------------------------------------
# Synchronous Helpers (FastAPI / run_in_threadpool)
# ---------------------------------------------------------------------------

def get_reaction_roles_sync(conn: sqlite3.Connection, guild_id: int | str) -> list[dict]:
    cur = conn.cursor()
    cur.execute(
        """SELECT id, message_id, channel_id, guild_id, emoji, role_id, created_at
           FROM reaction_roles WHERE guild_id = ? ORDER BY id DESC""",
        (int(guild_id),),
    )
    return [
        {
            "id": r[0],
            "message_id": r[1],
            "channel_id": r[2],
            "guild_id": r[3],
            "emoji": r[4],
            "role_id": r[5],
            "created_at": r[6],
        }
        for r in cur.fetchall()
    ]


def create_reaction_role_sync(
    conn: sqlite3.Connection, guild_id: int, channel_id: int, message_id: int, emoji: str, role_id: int
) -> int:
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO reaction_roles (guild_id, channel_id, message_id, emoji, role_id)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(message_id, emoji) DO UPDATE SET
               role_id = excluded.role_id, channel_id = excluded.channel_id, guild_id = excluded.guild_id""",
        (int(guild_id), int(channel_id), int(message_id), str(emoji), int(role_id)),
    )
    conn.commit()
    return cur.lastrowid


def delete_reaction_role_sync(conn: sqlite3.Connection, guild_id: int, rr_id: int) -> bool:
    cur = conn.cursor()
    cur.execute("DELETE FROM reaction_roles WHERE id = ? AND guild_id = ?", (int(rr_id), int(guild_id)))
    conn.commit()
    return cur.rowcount > 0


def get_giveaways_sync(
    conn: sqlite3.Connection, guild_id: int | str, limit: int = 50, offset: int = 0
) -> list[dict]:
    cur = conn.cursor()
    cur.execute(
        """SELECT id, guild_id, channel_id, message_id, prize, winners_count,
                  end_time, host_id, requirements, ended,
                  CASE WHEN participants IS NOT NULL AND participants != ''
                       THEN json_array_length(participants)
                       ELSE 0 END AS entry_count
           FROM giveaways WHERE guild_id = ? ORDER BY id DESC LIMIT ? OFFSET ?""",
        (int(guild_id), limit, offset),
    )
    res = []
    for r in cur.fetchall():
        try:
            reqs = json.loads(r[8]) if r[8] else {}
        except Exception:
            reqs = {}
        res.append({
            "id": r[0],
            "guild_id": r[1],
            "channel_id": r[2],
            "message_id": r[3],
            "prize": r[4],
            "winners_count": r[5],
            "end_time": r[6],
            "host_id": r[7],
            "requirements": reqs,
            "ended": bool(r[9]),
            "status": "ended" if r[9] else "active",
            "entry_count": r[10] or 0,
        })
    return res


def create_giveaway_sync(
    conn: sqlite3.Connection,
    guild_id: int,
    channel_id: int,
    message_id: int,
    prize: str,
    winners_count: int,
    end_time: str,
    host_id: int = 0,
    requirements: str = "{}",
) -> int:
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO giveaways
           (guild_id, channel_id, message_id, prize, winners_count, end_time, host_id, requirements, participants, ended)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, '[]', 0)""",
        (int(guild_id), int(channel_id), int(message_id), prize, int(winners_count), end_time, int(host_id), requirements),
    )
    conn.commit()
    return cur.lastrowid


def end_giveaway_sync(conn: sqlite3.Connection, giveaway_id: int) -> bool:
    cur = conn.cursor()
    cur.execute("UPDATE giveaways SET ended = 1 WHERE id = ?", (int(giveaway_id),))
    conn.commit()
    return cur.rowcount > 0
