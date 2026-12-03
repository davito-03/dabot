"""utils/economy/ledger.py - Atomic double-entry monetary core and transaction ledger."""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Optional

from utils.economy.config import (
    get_guild_config,
    validate_guild_context,
)
from utils.economy.errors import (
    InsufficientFundsError,
    InvalidAmountError,
    SelfTransactionError,
    UserJailedError,
)


def get_current_week_id(ts: Optional[float] = None) -> str:
    """Return ISO week identifier, e.g. '2026-W41'."""
    now = datetime.fromtimestamp(ts or time.time(), timezone.utc)
    iso_year, iso_week, _ = now.isocalendar()
    return f"{iso_year}-W{iso_week:02d}"


def ensure_account(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    now_ms: Optional[int] = None,
) -> None:
    """Ensure account row exists for (guild_id, user_id) with fresh week id."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    now_ms = now_ms or int(time.time() * 1000)
    current_week = get_current_week_id(now_ms / 1000.0)

    con.execute(
        """
        INSERT OR IGNORE INTO economy (guild_id, user_id, wallet, bank, week_id, created_at)
        VALUES (?, ?, 0, 0, ?, ?)
        """,
        (gid, uid, current_week, now_ms),
    )


def is_user_jailed(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> tuple[bool, float]:
    """Check if user is currently jailed. Returns (is_jailed, remaining_seconds)."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    now_ms = int(time.time() * 1000)

    row = con.execute(
        "SELECT jailed_until FROM economy WHERE guild_id = ? AND user_id = ?",
        (gid, uid),
    ).fetchone()

    if not row:
        return False, 0.0

    jailed_until = row[0]
    if jailed_until > now_ms:
        remaining_secs = (jailed_until - now_ms) / 1000.0
        return True, remaining_secs
    return False, 0.0


def jail_user(con: sqlite3.Connection, guild_id: Any, user_id: Any, duration_seconds: int) -> int:
    """Put a user in jail for duration_seconds. Returns jailed_until timestamp ms."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    ensure_account(con, gid, uid)
    now_ms = int(time.time() * 1000)
    jailed_until = now_ms + int(duration_seconds * 1000)

    con.execute(
        "UPDATE economy SET jailed_until = ? WHERE guild_id = ? AND user_id = ?",
        (jailed_until, gid, uid),
    )
    con.commit()
    return jailed_until


def unjail_user(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> None:
    """Release user from jail."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    con.execute(
        "UPDATE economy SET jailed_until = 0 WHERE guild_id = ? AND user_id = ?",
        (gid, uid),
    )
    con.commit()


def get_balance(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> dict[str, Any]:
    """Fetch user balance with automatic provisioning and weekly rollover."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    ensure_account(con, gid, uid)
    current_week = get_current_week_id()

    con.row_factory = sqlite3.Row
    row = con.execute(
        """
        SELECT wallet, bank, daily_streak, jailed_until, week_earned, week_id, earned, lost
        FROM economy WHERE guild_id = ? AND user_id = ?
        """,
        (gid, uid),
    ).fetchone()

    if row is None:
        return {
            "guild_id": gid,
            "user_id": uid,
            "wallet": 0,
            "bank": 0,
            "total": 0,
            "daily_streak": 0,
            "jailed_until": 0,
            "week_earned": 0,
            "week_id": current_week,
        }

    wallet = int(row["wallet"])
    bank = int(row["bank"])
    streak = int(row["daily_streak"])
    jailed = int(row["jailed_until"])
    week_earned = int(row["week_earned"])
    week_id = row["week_id"]

    if week_id != current_week:
        week_earned = 0
        week_id = current_week
        con.execute(
            "UPDATE economy SET week_earned = 0, week_id = ? WHERE guild_id = ? AND user_id = ?",
            (current_week, gid, uid),
        )
        con.commit()

    return {
        "guild_id": gid,
        "user_id": uid,
        "wallet": wallet,
        "bank": bank,
        "total": wallet + bank,
        "daily_streak": streak,
        "jailed_until": jailed,
        "week_earned": week_earned,
        "week_id": week_id,
        "earned": int(row["earned"]),
        "lost": int(row["lost"]),
    }


def modify_balance(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    cash_delta: int = 0,
    bank_delta: int = 0,
    source: str = "system",
    reference_id: str = "",
    allow_negative: bool = False,
    update_stats: bool = True,
    check_jail: bool = True,
    wallet_delta: Optional[int] = None,
    reason: Optional[str] = None,
    tx_type: Optional[str] = None,
    auto_commit: bool = True,
) -> dict[str, Any]:
    """
    Atomically adjust wallet and/or bank balance.
    Guarantees idempotency and consistency; updates audit log in same transaction.
    """
    if wallet_delta is not None:
        cash_delta = wallet_delta
    if reason is not None and source == "system":
        source = reason
    if tx_type is not None and not reference_id:
        reference_id = tx_type
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    now_ms = int(time.time() * 1000)

    if check_jail and source not in ("bail", "admin", "jail", "system", "lawyer"):
        jailed, rem = is_user_jailed(con, gid, uid)
        if jailed:
            raise UserJailedError(rem)

    ensure_account(con, gid, uid, now_ms=now_ms)

    earned_delta = max(0, cash_delta + bank_delta) if update_stats else 0
    lost_delta = (abs(min(0, cash_delta)) + abs(min(0, bank_delta))) if update_stats else 0

    where_clauses = ["guild_id = ?", "user_id = ?"]
    params: list[Any] = [cash_delta, bank_delta, earned_delta, lost_delta, earned_delta, gid, uid]

    if not allow_negative:
        if cash_delta < 0:
            where_clauses.append("wallet + ? >= 0")
            params.append(cash_delta)
        if bank_delta < 0:
            where_clauses.append("bank + ? >= 0")
            params.append(bank_delta)

    sql = f"""
        UPDATE economy
        SET wallet = wallet + ?,
            bank = bank + ?,
            earned = earned + ?,
            lost = lost + ?,
            week_earned = week_earned + ?
        WHERE {' AND '.join(where_clauses)}
    """

    cursor = con.execute(sql, params)
    if cursor.rowcount == 0:
        # Fetch current to inform user of exact shortage
        curr = get_balance(con, gid, uid)
        cfg = get_guild_config(con, gid)
        avail = curr["wallet"] if cash_delta < 0 else curr["bank"]
        req = abs(cash_delta if cash_delta < 0 else bank_delta)
        raise InsufficientFundsError(required=req, available=avail, currency=cfg.currency_name)

    # Read updated balances
    row = con.execute(
        "SELECT wallet, bank FROM economy WHERE guild_id = ? AND user_id = ?",
        (gid, uid),
    ).fetchone()
    new_wallet = row[0]
    new_bank = row[1]
    net_delta = cash_delta + bank_delta

    con.execute(
        """
        INSERT INTO economy_transactions (
            guild_id, user_id, delta_wallet, delta_bank, net_delta,
            new_wallet, new_bank, source, reference_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            gid,
            uid,
            cash_delta,
            bank_delta,
            net_delta,
            new_wallet,
            new_bank,
            source,
            str(reference_id),
            now_ms,
        ),
    )
    if auto_commit:
        con.commit()

    return {
        "guild_id": gid,
        "user_id": uid,
        "wallet": new_wallet,
        "bank": new_bank,
        "cash_delta": cash_delta,
        "bank_delta": bank_delta,
        "net_delta": net_delta,
        "new_wallet": new_wallet,
        "new_bank": new_bank,
        "total": new_wallet + new_bank,
    }


def deposit(con: sqlite3.Connection, guild_id: Any, user_id: Any, amount: int) -> dict[str, Any]:
    """
    Deposit funds from wallet into bank. If amount == -1, deposit all wallet funds.
    """
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    bal = get_balance(con, gid, uid)

    if amount == -1:
        amount = bal["wallet"]

    if amount <= 0:
        raise InvalidAmountError("La cantidad a depositar debe ser mayor que cero.")

    if bal["wallet"] < amount:
        cfg = get_guild_config(con, gid)
        raise InsufficientFundsError(required=amount, available=bal["wallet"], currency=cfg.currency_name)

    return modify_balance(
        con,
        gid,
        uid,
        cash_delta=-amount,
        bank_delta=amount,
        source="deposit",
        update_stats=False,
    )


def withdraw(con: sqlite3.Connection, guild_id: Any, user_id: Any, amount: int) -> dict[str, Any]:
    """
    Withdraw funds from bank into wallet. If amount == -1, withdraw all bank funds.
    """
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    bal = get_balance(con, gid, uid)

    if amount == -1:
        amount = bal["bank"]

    if amount <= 0:
        raise InvalidAmountError("La cantidad a retirar debe ser mayor que cero.")

    if bal["bank"] < amount:
        cfg = get_guild_config(con, gid)
        raise InsufficientFundsError(required=amount, available=bal["bank"], currency=cfg.currency_name)

    return modify_balance(
        con,
        gid,
        uid,
        cash_delta=amount,
        bank_delta=-amount,
        source="withdraw",
        update_stats=False,
    )


def transfer(
    con: sqlite3.Connection,
    guild_id: Any,
    from_user_id: Any,
    to_user_id: Any,
    amount: int,
    source: str = "transfer",
) -> dict[str, Any]:
    """
    Atomically transfer funds between two users in the same guild.
    """
    gid = validate_guild_context(guild_id)
    sender_id = str(from_user_id)
    receiver_id = str(to_user_id)

    if sender_id == receiver_id:
        raise SelfTransactionError("No puedes transferirte dinero a ti mismo.")

    if amount <= 0:
        raise InvalidAmountError("La cantidad de transferencia debe ser mayor que cero.")

    # Upfront jail validation so neither sender nor receiver is locked without funds
    jailed, rem = is_user_jailed(con, gid, sender_id)
    if jailed:
        raise UserJailedError(rem)
    jailed, rem = is_user_jailed(con, gid, receiver_id)
    if jailed:
        raise UserJailedError(rem)

    cfg = get_guild_config(con, gid)
    tax_amount = int(amount * cfg.transfer_tax_rate)
    net_received = amount - tax_amount

    # Wrap in transaction
    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        sender_res = modify_balance(
            con,
            gid,
            sender_id,
            cash_delta=-amount,
            source=f"{source}_sent",
            reference_id=receiver_id,
            update_stats=False,
            auto_commit=False,
        )
        receiver_res = modify_balance(
            con,
            gid,
            receiver_id,
            cash_delta=net_received,
            source=f"{source}_received",
            reference_id=sender_id,
            update_stats=True,
            auto_commit=False,
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "guild_id": gid,
        "from_user_id": sender_id,
        "to_user_id": receiver_id,
        "gross_amount": amount,
        "tax_amount": tax_amount,
        "net_amount": net_received,
        "sender_new_wallet": sender_res["new_wallet"],
        "receiver_new_wallet": receiver_res["new_wallet"],
    }


def get_leaderboard(
    con: sqlite3.Connection,
    guild_id: Any,
    sort_by: str = "net",
    limit: int = 10,
) -> list[dict[str, Any]]:
    """
    Retrieve top users for a specific guild, isolated from all other communities.
    sort_by: 'net' (wallet+bank), 'wallet', 'bank', 'week' (week_earned).
    """
    gid = validate_guild_context(guild_id)
    limit = max(1, min(100, int(limit)))

    order_map = {
        "net": "(wallet + bank) DESC",
        "wallet": "wallet DESC",
        "bank": "bank DESC",
        "week": "week_earned DESC",
    }
    order_clause = order_map.get(sort_by, "(wallet + bank) DESC")

    con.row_factory = sqlite3.Row
    rows = con.execute(
        f"""
        SELECT user_id, wallet, bank, (wallet + bank) AS total, week_earned, daily_streak
        FROM economy
        WHERE guild_id = ?
        ORDER BY {order_clause}
        LIMIT ?
        """,
        (gid, limit),
    ).fetchall()

    return [
        {
            "rank": idx + 1,
            "user_id": str(r["user_id"]),
            "wallet": int(r["wallet"]),
            "bank": int(r["bank"]),
            "total": int(r["total"]),
            "week_earned": int(r["week_earned"]),
            "daily_streak": int(r["daily_streak"]),
        }
        for idx, r in enumerate(rows)
    ]


def get_transaction_history(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Retrieve audit log of transactions for a user."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    limit = max(1, min(100, int(limit)))

    con.row_factory = sqlite3.Row
    rows = con.execute(
        """
        SELECT id, delta_wallet, delta_bank, net_delta, new_wallet, new_bank,
               source, reference_id, created_at
        FROM economy_transactions
        WHERE guild_id = ? AND user_id = ?
        ORDER BY created_at DESC, id DESC
        LIMIT ?
        """,
        (gid, uid, limit),
    ).fetchall()

    return [
        {
            "id": r["id"],
            "delta_wallet": r["delta_wallet"],
            "delta_bank": r["delta_bank"],
            "net_delta": r["net_delta"],
            "new_wallet": r["new_wallet"],
            "new_bank": r["new_bank"],
            "source": r["source"],
            "reference_id": r["reference_id"],
            "created_at": r["created_at"],
        }
        for r in rows
    ]


def pay_bail(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    bail_amount: int = 500
) -> dict[str, Any]:
    """Pay bail to get out of jail early."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    jailed, rem = is_user_jailed(con, gid, uid)
    if not jailed:
        raise ValueError("No estás en prisión actualmente.")

    cfg = get_guild_config(con, gid)
    bal = get_balance(con, gid, uid)
    if bal["wallet"] < bail_amount:
        raise InsufficientFundsError(bail_amount, bal["wallet"], cfg.currency_name)

    modify_balance(
        con, gid, uid,
        cash_delta=-bail_amount,
        source="bail",
        reference_id="fianza_carcel",
        check_jail=False
    )
    unjail_user(con, gid, uid)
    return {"user_id": uid, "bail_paid": bail_amount, "unjailed": True}


deposit_bank = deposit
withdraw_bank = withdraw
transfer_money = transfer
release_jail = unjail_user

