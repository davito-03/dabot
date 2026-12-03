"""utils/economy/jobs.py - Career profiles, XP progression, shifts, and shift cooldowns."""

from __future__ import annotations

import sqlite3
import time
from typing import Any, Optional

from utils.economy.activities import set_cooldown
from utils.economy.config import validate_guild_context
from utils.economy.errors import EconomyError
from utils.economy.ledger import modify_balance


def get_user_job(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> Optional[dict[str, Any]]:
    """Fetch user career profile, job level, XP, and shifts worked."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    row = con.execute(
        """SELECT job_id, level, xp, shifts_worked, assigned_at
           FROM user_jobs WHERE guild_id = ? AND user_id = ?""",
        (gid, uid),
    ).fetchone()
    if not row:
        return None
    return {
        "guild_id": gid,
        "user_id": uid,
        "job_id": row[0],
        "level": row[1],
        "xp": row[2],
        "shifts_worked": row[3],
        "assigned_at": row[4],
    }


def assign_user_job(con: sqlite3.Connection, guild_id: Any, user_id: Any, job_id: str) -> tuple[bool, str]:
    """Assign or change user career."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    now_ms = int(time.time() * 1000)

    con.execute(
        """INSERT INTO user_jobs (guild_id, user_id, job_id, level, xp, shifts_worked, assigned_at)
           VALUES (?, ?, ?, 1, 0, 0, ?)
           ON CONFLICT(guild_id, user_id) DO UPDATE SET
               job_id = excluded.job_id,
               assigned_at = excluded.assigned_at""",
        (gid, uid, job_id, now_ms),
    )
    con.commit()
    return True, f"Successfully assigned to {job_id}"


def add_job_xp(con: sqlite3.Connection, guild_id: Any, user_id: Any, xp_amount: int) -> dict[str, Any]:
    """Add career XP with leveling progression (level * 200 XP threshold, max level 10)."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    job = get_user_job(con, gid, uid)
    if not job:
        raise EconomyError("User does not have an active career")

    current_level = int(job["level"])
    new_xp = int(job["xp"]) + int(xp_amount)
    needed_xp = current_level * 200
    leveled_up = False

    if new_xp >= needed_xp and current_level < 10:
        current_level += 1
        new_xp -= needed_xp
        leveled_up = True

    con.execute(
        "UPDATE user_jobs SET level = ?, xp = ? WHERE guild_id = ? AND user_id = ?",
        (current_level, new_xp, gid, uid),
    )
    con.commit()

    return {
        "leveled_up": leveled_up,
        "new_level": current_level,
        "current_xp": new_xp,
        "needed_xp": current_level * 200,
    }


def record_job_shift(con: sqlite3.Connection, guild_id: Any, user_id: Any, salary: int) -> dict[str, Any]:
    """Record completed work shift, credit salary, and update shift cooldown."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    now_ms = int(time.time() * 1000)

    if not getattr(con, "in_transaction", False):
        con.execute("BEGIN IMMEDIATE")
    try:
        con.execute(
            "UPDATE user_jobs SET shifts_worked = shifts_worked + 1 WHERE guild_id = ? AND user_id = ?",
            (gid, uid),
        )
        modify_balance(
            con,
            gid,
            uid,
            cash_delta=salary,
            bank_delta=0,
            source="career_shift",
            allow_negative=False,
            check_jail=False,
            auto_commit=False,
        )
        con.execute(
            """INSERT INTO user_job_cooldowns (guild_id, user_id, last_shift)
               VALUES (?, ?, ?)
               ON CONFLICT(guild_id, user_id) DO UPDATE SET last_shift = excluded.last_shift""",
            (gid, uid, now_ms),
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    set_cooldown(con, gid, uid, "work", custom_timestamp_ms=now_ms)
    return {"salary": salary, "timestamp": now_ms}


def get_job_cooldown(
    con: sqlite3.Connection, guild_id: Any, user_id: Any, cooldown_seconds: float = 3600.0
) -> tuple[bool, float]:
    """Check remaining seconds before user can take another career shift."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    row = con.execute(
        "SELECT last_shift FROM user_job_cooldowns WHERE guild_id = ? AND user_id = ?",
        (gid, uid),
    ).fetchone()
    if not row or not row[0]:
        return True, 0.0
    elapsed = (int(time.time() * 1000) - int(row[0])) / 1000.0
    if elapsed < cooldown_seconds:
        return False, cooldown_seconds - elapsed
    return True, 0.0
