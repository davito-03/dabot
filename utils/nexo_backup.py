"""ZIP backup of a guild snapshot plus the Nexo rows that belong to it.

Discord objects are supplied by the caller. Restore is idempotent per backup
id: a second restore does not insert the cases again.
"""

from __future__ import annotations

import io
import json
import sqlite3
import time
import zipfile


def create_backup(con: sqlite3.Connection, guild_id: str, created_by: str, snapshot: dict) -> bytes:
    payload = {
        "version": 1,
        "guild_id": str(guild_id),
        "created_by": str(created_by),
        "created_at": int(time.time() * 1000),
        "snapshot": snapshot,
        "cases": _rows(con, "cases", guild_id) if _has(con, "cases") else [],
        "levels": _rows(con, "levels", guild_id) if _has(con, "levels") else [],
        "tickets": _rows(con, "nexo_tickets", guild_id) if _has(con, "nexo_tickets") else [],
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("backup.json", json.dumps(payload, ensure_ascii=False))
    con.execute(
        "INSERT INTO nexo_backup_files (guild_id, path, created_by, created_at) VALUES (?, ?, ?, ?)",
        (str(guild_id), "memory", str(created_by), payload["created_at"]),
    )
    con.commit()
    return buffer.getvalue()


def restore_backup(con: sqlite3.Connection, blob: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        payload = json.loads(archive.read("backup.json"))
    guild_id = str(payload["guild_id"])
    created_at = int(payload["created_at"])
    con.execute("BEGIN IMMEDIATE")
    try:
        already = con.execute(
            """SELECT restored_at FROM nexo_backup_files
               WHERE guild_id = ? AND created_at = ? AND restored_at IS NOT NULL""",
            (guild_id, created_at),
        ).fetchone()
        if already:
            con.execute("ROLLBACK")
            return {"restored": False, "cases": 0}
        inserted = 0
        for case in payload.get("cases") or []:
            con.execute(
                """INSERT INTO cases (guild_id, case_id, type, user_id, moderator_id, reason, created_at)
                   SELECT ?, ?, ?, ?, ?, ?, ?
                   WHERE NOT EXISTS (
                     SELECT 1 FROM cases WHERE guild_id = ? AND case_id = ?
                   )""",
                (
                    guild_id, case["case_id"], case["type"], case["user_id"], case["moderator_id"],
                    case.get("reason"), case["created_at"], guild_id, case["case_id"],
                ),
            )
            inserted += con.execute("SELECT changes()").fetchone()[0]
        for level in payload.get("levels") or []:
            con.execute(
                """INSERT OR IGNORE INTO levels (guild_id, user_id, xp, level, messages, voice_seconds)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (guild_id, level["user_id"], level["xp"], level["level"], level.get("messages", 0), level.get("voice_seconds", 0)),
            )
        con.execute(
            """UPDATE nexo_backup_files SET restored_at = ?
               WHERE guild_id = ? AND created_at = ?""",
            (int(time.time() * 1000), guild_id, created_at),
        )
        con.execute("COMMIT")
        return {"restored": True, "cases": inserted, "roles": len(payload["snapshot"].get("roles") or [])}
    except Exception:
        con.execute("ROLLBACK")
        raise


def _has(con: sqlite3.Connection, table: str) -> bool:
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _rows(con: sqlite3.Connection, table: str, guild_id: str) -> list[dict]:
    con.row_factory = sqlite3.Row
    rows = con.execute(f'SELECT * FROM "{table}" WHERE guild_id = ?', (str(guild_id),)).fetchall()
    return [{key: row[key] for key in row.keys()} for row in rows]
