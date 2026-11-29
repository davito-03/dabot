"""utils/economy/loans.py - Bank loans, debt repayment, delinquency handling, and fixed-term savings deposits."""

from __future__ import annotations

import sqlite3
import time
from typing import Any, Optional

from utils.economy.config import (
    get_guild_config,
    validate_guild_context,
)
from utils.economy.errors import (
    InsufficientFundsError,
    InvalidAmountError,
)
from utils.economy.ledger import (
    get_balance,
    modify_balance,
)

DEPOSIT_TERM_RATES = {
    3: 0.03,    # 3 days: 3% return
    7: 0.08,    # 7 days: 8% return
    14: 0.18,   # 14 days: 18% return
    30: 0.40,   # 30 days: 40% return
}


def take_loan(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    principal: int,
    term_days: int = 7,
) -> dict[str, Any]:
    """Request a bank loan with 10% interest. Disburses funds immediately to wallet."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)

    if principal < 50:
        raise InvalidAmountError("La cantidad mínima para solicitar un préstamo es de 50.")
    if principal > 50000:
        raise InvalidAmountError("La cantidad máxima por préstamo es de 50,000.")

    # Check for existing unpaid loans
    row = con.execute(
        "SELECT id FROM loans WHERE guild_id = ? AND user_id = ? AND status = 'active'",
        (gid, uid),
    ).fetchone()
    if row:
        raise ValueError("Ya tienes un préstamo activo pendiente de pago. Debes liquidarlo antes de solicitar otro.")

    interest_rate = 0.10  # 10%
    total_due = int(principal * (1.0 + interest_rate))
    now_ms = int(time.time() * 1000)
    due_date = now_ms + (term_days * 86400 * 1000)

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        cur = con.execute(
            """
            INSERT INTO loans (
                guild_id, user_id, principal, interest_rate, total_due, paid_amount, due_date, status, created_at,
                owed, rate, taken_at, due_at
            )
            VALUES (?, ?, ?, ?, ?, 0, ?, 'active', ?, ?, ?, ?, ?)
            """,
            (gid, uid, principal, interest_rate, total_due, due_date, now_ms, total_due, interest_rate, now_ms, due_date),
        )
        loan_id = cur.lastrowid
        modify_balance(
            con,
            gid,
            uid,
            cash_delta=principal,
            source="loan_disbursement",
            reference_id=str(loan_id),
            update_stats=False,
            auto_commit=False,
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "loan_id": loan_id,
        "guild_id": gid,
        "user_id": uid,
        "principal": principal,
        "interest_rate": interest_rate,
        "total_due": total_due,
        "due_date": due_date,
    }


def repay_loan(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    loan_id: int,
    amount: int,
) -> dict[str, Any]:
    """Repay part or all of a bank loan from wallet."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    cfg = get_guild_config(con, gid)

    if amount <= 0:
        raise InvalidAmountError("La cantidad a devolver debe ser mayor que cero.")

    con.row_factory = sqlite3.Row
    row = con.execute(
        "SELECT id, total_due, paid_amount, status FROM loans WHERE guild_id = ? AND id = ? AND user_id = ?",
        (gid, loan_id, uid),
    ).fetchone()

    if not row or row["status"] != "active":
        raise ValueError("El préstamo indicado no existe o ya está completamente pagado.")

    remaining = row["total_due"] - row["paid_amount"]
    actual_payment = min(amount, remaining)

    bal = get_balance(con, gid, uid)
    if bal["wallet"] < actual_payment:
        raise InsufficientFundsError(required=actual_payment, available=bal["wallet"], currency=cfg.currency_name)

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        new_paid = row["paid_amount"] + actual_payment
        is_fully_paid = new_paid >= row["total_due"]
        new_status = "paid" if is_fully_paid else "active"
        rem_due = max(0, row["total_due"] - new_paid)

        con.execute(
            "UPDATE loans SET paid_amount = ?, status = ?, owed = ? WHERE guild_id = ? AND id = ?",
            (new_paid, new_status, rem_due, gid, loan_id),
        )
        modify_balance(
            con,
            gid,
            uid,
            cash_delta=-actual_payment,
            source="loan_repayment",
            reference_id=str(loan_id),
            update_stats=False,
            auto_commit=False,
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "loan_id": loan_id,
        "paid_amount": actual_payment,
        "remaining_due": max(0, row["total_due"] - new_paid),
        "is_fully_paid": is_fully_paid,
        "is_fully_repaid": is_fully_paid,
    }


def get_user_loans(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> list[dict[str, Any]]:
    """Retrieve all loans for a user."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)

    con.row_factory = sqlite3.Row
    rows = con.execute(
        """
        SELECT id, principal, interest_rate, total_due, paid_amount, due_date, status, created_at
        FROM loans
        WHERE guild_id = ? AND user_id = ?
        ORDER BY created_at DESC
        """,
        (gid, uid),
    ).fetchall()

    return [
        {
            "id": r["id"],
            "principal": r["principal"],
            "total_due": r["total_due"],
            "paid_amount": r["paid_amount"],
            "remaining": r["total_due"] - r["paid_amount"],
            "due_date": r["due_date"],
            "status": r["status"],
            "is_overdue": time.time() * 1000 > r["due_date"] and r["status"] == "active",
        }
        for r in rows
    ]


def create_fixed_deposit(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    principal: int,
    term_days: int,
) -> dict[str, Any]:
    """Lock funds in a high-yield certificate of deposit from bank balance."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    cfg = get_guild_config(con, gid)

    if principal < 500:
        raise InvalidAmountError("El depósito a plazo fijo mínimo es de 500.")

    if term_days not in DEPOSIT_TERM_RATES:
        raise ValueError("Plazos válidos: 3, 7, 14 o 30 días.")

    interest_rate = DEPOSIT_TERM_RATES[term_days]
    now_ms = int(time.time() * 1000)
    mature_at = now_ms + (term_days * 86400 * 1000)

    bal = get_balance(con, gid, uid)
    if bal["bank"] < principal:
        raise InsufficientFundsError(required=principal, available=bal["bank"], currency=cfg.currency_name)

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        reward_amount = int(principal * interest_rate)
        cur = con.execute(
            """
            INSERT INTO bank_fixed_deposits (
                guild_id, user_id, principal, amount, interest_rate, term_days, plan_days,
                reward_amount, mature_at, ends_at, status, claimed, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', 0, ?)
            """,
            (gid, uid, principal, principal, interest_rate, term_days, term_days, reward_amount, mature_at, mature_at, now_ms),
        )
        dep_id = cur.lastrowid
        modify_balance(con, gid, uid, bank_delta=-principal, source="fixed_deposit_lock", reference_id=str(dep_id), update_stats=False)
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "deposit_id": dep_id,
        "guild_id": gid,
        "user_id": uid,
        "principal": principal,
        "term_days": term_days,
        "interest_rate": interest_rate,
        "mature_at": mature_at,
        "expected_payout": int(principal * (1.0 + interest_rate)),
    }


def withdraw_fixed_deposit(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    deposit_id: int,
) -> dict[str, Any]:
    """Redeem matured fixed deposit and pay principal + yield into bank."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    now_ms = int(time.time() * 1000)

    con.row_factory = sqlite3.Row
    row = con.execute(
        """
        SELECT id, COALESCE(principal, amount, 0) AS principal, interest_rate,
               COALESCE(mature_at, ends_at, 0) AS mature_at,
               COALESCE(status, CASE WHEN claimed = 1 THEN 'withdrawn' ELSE 'active' END) AS status
        FROM bank_fixed_deposits WHERE guild_id = ? AND id = ? AND user_id = ?
        """,
        (gid, deposit_id, uid),
    ).fetchone()

    if not row or row["status"] != "active":
        raise ValueError("El depósito no existe o ya ha sido retirado.")

    if now_ms < row["mature_at"]:
        remaining_secs = int((row["mature_at"] - now_ms) / 1000)
        hours = remaining_secs // 3600
        mins = (remaining_secs % 3600) // 60
        raise ValueError(f"El plazo fijo aún no ha madurado. Faltan {hours}h {mins}m para su vencimiento.")

    payout = int(row["principal"] * (1.0 + row["interest_rate"]))

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        con.execute(
            "UPDATE bank_fixed_deposits SET status = 'withdrawn', claimed = 1 WHERE guild_id = ? AND id = ?",
            (gid, deposit_id),
        )
        modify_balance(con, gid, uid, bank_delta=payout, source="fixed_deposit_payout", reference_id=str(deposit_id), update_stats=True)
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "deposit_id": deposit_id,
        "principal": row["principal"],
        "payout": payout,
        "profit": payout - row["principal"],
    }


def get_user_fixed_deposits(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> list[dict[str, Any]]:
    """Retrieve all fixed-term certificates of deposit for user."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT id, principal, interest_rate, term_days, mature_at, status, created_at FROM bank_fixed_deposits WHERE guild_id = ? AND user_id = ? ORDER BY id DESC",
        (gid, uid),
    ).fetchall()
    return [dict(r) for r in rows]


def get_active_loan(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> Optional[dict[str, Any]]:
    """Retrieve the currently active loan for user, if any."""
    loans = get_user_loans(con, guild_id, user_id)
    for l in loans:
        if l["status"] == "active":
            return l
    return None

