"""Marriages stored the way Nexo stores them: one row in each direction."""

from __future__ import annotations

import sqlite3
import time


class SocialError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def partner_of(con: sqlite3.Connection, guild_id: str, user_id: str) -> str | None:
    row = con.execute(
        "SELECT user2_id FROM marriages WHERE guild_id = ? AND user1_id = ?",
        (str(guild_id), str(user_id)),
    ).fetchone()
    return None if row is None else str(row[0])


def create_marriage(con: sqlite3.Connection, guild_id: str, user1: str, user2: str) -> None:
    if str(user1) == str(user2):
        raise SocialError("No puedes casarte contigo mismo.")
    con.execute("BEGIN IMMEDIATE")
    try:
        if partner_of(con, guild_id, user1) or partner_of(con, guild_id, user2):
            raise SocialError("Uno de los dos ya está casado.")
        now = int(time.time() * 1000)
        con.execute(
            "INSERT INTO marriages (guild_id, user1_id, user2_id, married_at) VALUES (?, ?, ?, ?)",
            (str(guild_id), str(user1), str(user2), now),
        )
        con.execute(
            "INSERT INTO marriages (guild_id, user1_id, user2_id, married_at) VALUES (?, ?, ?, ?)",
            (str(guild_id), str(user2), str(user1), now),
        )
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise


def delete_marriage(con: sqlite3.Connection, guild_id: str, user_id: str) -> bool:
    con.execute("BEGIN IMMEDIATE")
    try:
        partner = partner_of(con, guild_id, user_id)
        if not partner:
            con.execute("ROLLBACK")
            return False
        con.execute(
            "DELETE FROM marriages WHERE guild_id = ? AND user1_id = ? AND user2_id = ?",
            (str(guild_id), str(user_id), partner),
        )
        con.execute(
            "DELETE FROM marriages WHERE guild_id = ? AND user1_id = ? AND user2_id = ?",
            (str(guild_id), partner, str(user_id)),
        )
        con.execute("COMMIT")
        return True
    except Exception:
        con.execute("ROLLBACK")
        raise
