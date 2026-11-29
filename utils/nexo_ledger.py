"""Nexocoin ledger helpers.

Mirrors the wallet-then-bank deduction and the transaction log used by Nexo
(`deductFunds` / `addWallet` / `saveEco` / `logTransaction`). Updates are
conditional so a concurrent writer cannot apply a stale balance.

This module does not open the production database by itself. Callers pass a
sqlite3 connection that they already own.
"""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone

# Same exemption Nexo applies in getEco/saveEco and several Dabot cogs.
JAIL_EXEMPT_USER_ID = "600041740124160011"

_ECO_COLS = (
    "wallet",
    "bank",
    "earned",
    "lost",
    "week_earned",
    "week_id",
    "jailed_until",
)


def week_id_now(ts_ms: int | None = None) -> str:
    ts = (ts_ms or int(time.time() * 1000)) / 1000
    dt = datetime.fromtimestamp(ts, timezone.utc)
    iso_year, iso_week, _ = dt.isocalendar()
    return f"{iso_year}-W{iso_week:02d}"


def ensure_account(con: sqlite3.Connection, guild_id: str, user_id: str, now_ms: int | None = None) -> None:
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    con.execute(
        "INSERT OR IGNORE INTO economy (guild_id, user_id, created_at, week_id) VALUES (?, ?, ?, ?)",
        (str(guild_id), str(user_id), now_ms, week_id_now(now_ms)),
    )


def _load(con: sqlite3.Connection, guild_id: str, user_id: str) -> sqlite3.Row:
    con.row_factory = sqlite3.Row
    ensure_account(con, guild_id, user_id)
    row = con.execute(
        f"SELECT {', '.join(_ECO_COLS)} FROM economy WHERE guild_id = ? AND user_id = ?",
        (str(guild_id), str(user_id)),
    ).fetchone()
    if row is None:
        raise sqlite3.IntegrityError(f"economy row missing for {guild_id}/{user_id}")
    week = week_id_now()
    if row["week_id"] != week:
        con.execute(
            "UPDATE economy SET week_earned = 0, week_id = ? WHERE guild_id = ? AND user_id = ?",
            (week, str(guild_id), str(user_id)),
        )
        row = con.execute(
            f"SELECT {', '.join(_ECO_COLS)} FROM economy WHERE guild_id = ? AND user_id = ?",
            (str(guild_id), str(user_id)),
        ).fetchone()
    return row


def _log(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    delta_wallet: int,
    delta_bank: int,
    new_wallet: int,
    new_bank: int,
    source: str,
    now_ms: int,
) -> None:
    if delta_wallet == 0 and delta_bank == 0:
        return
    con.execute(
        """INSERT INTO economy_transactions
           (guild_id, user_id, delta_wallet, delta_bank, net_delta, new_wallet, new_bank, source, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            str(guild_id),
            str(user_id),
            int(delta_wallet),
            int(delta_bank),
            int(delta_wallet) + int(delta_bank),
            int(new_wallet),
            int(new_bank),
            source,
            int(now_ms),
        ),
    )


def deduct_funds(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    amount: int,
    source: str,
    *,
    stats: bool = True,
    now_ms: int | None = None,
) -> bool:
    """Take `amount` from the wallet first, then the bank. One conditional update."""
    amount = int(amount)
    if amount <= 0:
        return True
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    row = _load(con, guild_id, user_id)
    wallet = int(row["wallet"])
    bank = int(row["bank"])
    if wallet + bank < amount:
        return False
    from_wallet = min(wallet, amount)
    from_bank = amount - from_wallet
    lost_delta = amount if stats else 0
    cur = con.execute(
        """UPDATE economy
           SET wallet = wallet - ?, bank = bank - ?, lost = lost + ?
           WHERE guild_id = ? AND user_id = ? AND wallet >= ? AND bank >= ?""",
        (from_wallet, from_bank, lost_delta, str(guild_id), str(user_id), from_wallet, from_bank),
    )
    if cur.rowcount != 1:
        return False
    new = con.execute(
        "SELECT wallet, bank FROM economy WHERE guild_id = ? AND user_id = ?",
        (str(guild_id), str(user_id)),
    ).fetchone()
    _log(con, guild_id, user_id, -from_wallet, -from_bank, int(new[0]), int(new[1]), source, now_ms)
    return True


def add_wallet(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    amount: int,
    source: str,
    *,
    stats: bool = True,
    now_ms: int | None = None,
) -> int:
    """Credit or debit the wallet. The balance never goes below zero."""
    amount = int(amount)
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    row = _load(con, guild_id, user_id)
    wallet = int(row["wallet"])
    applied = amount
    if wallet + amount < 0:
        applied = -wallet
    earned_delta = applied if stats and applied > 0 else 0
    lost_delta = -applied if stats and applied < 0 else 0
    week_delta = applied if stats and applied > 0 else 0
    cur = con.execute(
        """UPDATE economy
           SET wallet = wallet + ?,
               earned = earned + ?,
               lost = lost + ?,
               week_earned = week_earned + ?
           WHERE guild_id = ? AND user_id = ? AND wallet + ? >= 0""",
        (applied, earned_delta, lost_delta, week_delta, str(guild_id), str(user_id), applied),
    )
    if cur.rowcount != 1:
        raise sqlite3.IntegrityError("wallet update lost a race")
    new = con.execute(
        "SELECT wallet, bank FROM economy WHERE guild_id = ? AND user_id = ?",
        (str(guild_id), str(user_id)),
    ).fetchone()
    _log(con, guild_id, user_id, applied, 0, int(new[0]), int(new[1]), source, now_ms)
    return applied


def is_jailed(con: sqlite3.Connection, guild_id: str, user_id: str, now_ms: int | None = None) -> bool:
    if str(user_id) == JAIL_EXEMPT_USER_ID:
        return False
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    row = con.execute(
        "SELECT jailed_until FROM economy WHERE guild_id = ? AND user_id = ?",
        (str(guild_id), str(user_id)),
    ).fetchone()
    if not row:
        return False
    return int(row[0] or 0) > now_ms
