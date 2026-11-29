"""Limit orders and futures positions.

Rules follow `src/modules/economy/trading.ts` in Nexo. Margin is taken with
wallet-then-bank deduction. Fill, cancel, close and liquidation commit the
balance change and the order/position status in the same transaction.
"""

from __future__ import annotations

import math
import sqlite3
import time
from typing import Any

from utils.nexo_ledger import add_wallet, deduct_funds

LEVERAGES = (1, 2, 3, 5)
MIN_MARGIN = 500
MAX_OPEN_POSITIONS = 3
MAX_PENDING_ORDERS = 5


class MarketError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _asset(con: sqlite3.Connection, asset_id: str) -> sqlite3.Row | None:
    con.row_factory = sqlite3.Row
    return con.execute("SELECT * FROM asset_prices WHERE asset_id = ?", (asset_id,)).fetchone()


def _begin(con: sqlite3.Connection) -> None:
    # sqlite3 opens an implicit transaction after any statement. Commit it so
    # this operation can take its own immediate lock.
    if con.in_transaction:
        con.commit()
    con.execute("BEGIN IMMEDIATE")


def create_order(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    order_type: str,
    asset_id: str,
    target_price: float,
    qty: float,
) -> dict[str, Any]:
    if order_type not in {"buy_limit", "take_profit", "stop_loss"}:
        raise MarketError("Tipo de orden no válido.")
    if target_price <= 0 or qty <= 0:
        raise MarketError("Precio objetivo y cantidad deben ser mayores que cero.")
    asset = _asset(con, asset_id)
    if asset is None:
        raise MarketError("Activo no encontrado.")
    _begin(con)
    try:
        pending = con.execute(
            """SELECT COUNT(*) FROM trading_orders
               WHERE guild_id = ? AND user_id = ? AND status = 'pending'""",
            (str(guild_id), str(user_id)),
        ).fetchone()[0]
        if pending >= MAX_PENDING_ORDERS:
            raise MarketError("Ya tienes el límite máximo de 5 órdenes pendientes.")
        locked = 0
        price = float(asset["current_price"])
        if order_type == "buy_limit":
            if target_price >= price:
                raise MarketError("Una orden de compra límite debe estar por debajo del precio actual.")
            locked = int(math.ceil(qty * target_price))
            ok = deduct_funds(
                con,
                guild_id,
                user_id,
                locked,
                f"Bloqueo de fondos para Orden de Compra Límite ({asset['symbol']})",
            )
            if not ok:
                raise MarketError("Fondos insuficientes para garantizar la orden.")
        else:
            holding = con.execute(
                """SELECT amount FROM user_portfolio
                   WHERE guild_id = ? AND user_id = ? AND asset_id = ?""",
                (str(guild_id), str(user_id), asset["asset_id"]),
            ).fetchone()
            have = float(holding[0]) if holding else 0.0
            if have < qty:
                raise MarketError("No posees suficientes unidades de ese activo.")
            if order_type == "take_profit" and target_price <= price:
                raise MarketError("Una orden take-profit debe estar por encima del precio actual.")
            if order_type == "stop_loss" and target_price >= price:
                raise MarketError("Una orden stop-loss debe estar por debajo del precio actual.")
        now = int(time.time() * 1000)
        cur = con.execute(
            """INSERT INTO trading_orders
               (guild_id, user_id, order_type, asset_id, target_price, qty, locked_coins, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)""",
            (str(guild_id), str(user_id), order_type, asset["asset_id"], float(target_price), float(qty), locked, now),
        )
        con.execute("COMMIT")
        return {"id": int(cur.lastrowid), "locked_coins": locked, "asset_id": asset["asset_id"]}
    except Exception:
        con.execute("ROLLBACK")
        raise


def cancel_order(con: sqlite3.Connection, guild_id: str, user_id: str, order_id: int) -> dict[str, Any]:
    _begin(con)
    try:
        con.row_factory = sqlite3.Row
        order = con.execute(
            """SELECT * FROM trading_orders
               WHERE id = ? AND guild_id = ? AND user_id = ? AND status = 'pending'""",
            (int(order_id), str(guild_id), str(user_id)),
        ).fetchone()
        if order is None:
            raise MarketError("Orden no encontrada o ya finalizada.")
        claimed = con.execute(
            "UPDATE trading_orders SET status = 'cancelled' WHERE id = ? AND status = 'pending'",
            (int(order_id),),
        )
        if claimed.rowcount != 1:
            raise MarketError("Orden no encontrada o ya finalizada.")
        refunded = 0
        if int(order["locked_coins"] or 0) > 0:
            refunded = add_wallet(
                con,
                guild_id,
                user_id,
                int(order["locked_coins"]),
                "Reembolso por cancelación de Orden de Compra Límite",
            )
        con.execute("COMMIT")
        return {"refunded_coins": refunded}
    except Exception:
        con.execute("ROLLBACK")
        raise


def open_position(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    asset_id: str,
    side: str,
    margin: int,
    leverage: int,
) -> dict[str, Any]:
    if side not in {"long", "short"}:
        raise MarketError("Dirección no válida.")
    if leverage not in LEVERAGES:
        raise MarketError("Apalancamiento no válido. Opciones permitidas: 1x, 2x, 3x o 5x.")
    if margin < MIN_MARGIN:
        raise MarketError("El margen mínimo para operar futuros es de 500 nexocoins.")
    asset = _asset(con, asset_id)
    if asset is None:
        raise MarketError("Activo no encontrado.")
    _begin(con)
    try:
        open_count = con.execute(
            """SELECT COUNT(*) FROM trading_futures_positions
               WHERE guild_id = ? AND user_id = ? AND status = 'open'""",
            (str(guild_id), str(user_id)),
        ).fetchone()[0]
        if open_count >= MAX_OPEN_POSITIONS:
            raise MarketError("Ya tienes el máximo de 3 posiciones de futuros abiertas.")
        ok = deduct_funds(
            con,
            guild_id,
            user_id,
            int(margin),
            f"Apertura de futuros {side.upper()} {leverage}x en {asset['symbol']}",
        )
        if not ok:
            raise MarketError("Fondos insuficientes para el margen.")
        entry = float(asset["current_price"])
        liq_buffer = 0.85 / leverage
        if side == "long":
            liq = max(0.01, round(entry * (1 - liq_buffer) * 100) / 100)
        else:
            liq = round(entry * (1 + liq_buffer) * 100) / 100
        now = int(time.time() * 1000)
        cur = con.execute(
            """INSERT INTO trading_futures_positions
               (guild_id, user_id, asset_id, side, margin, leverage, entry_price, liquidation_price, status, pnl, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', 0, ?)""",
            (str(guild_id), str(user_id), asset["asset_id"], side, int(margin), int(leverage), entry, liq, now),
        )
        con.execute("COMMIT")
        return {
            "id": int(cur.lastrowid),
            "entry_price": entry,
            "liquidation_price": liq,
            "margin": int(margin),
        }
    except Exception:
        con.execute("ROLLBACK")
        raise


def _pnl(side: str, margin: int, leverage: int, entry: float, price: float) -> int:
    if entry == 0:
        return 0
    size = margin * leverage
    if side == "long":
        ratio = (price - entry) / entry
    else:
        ratio = (entry - price) / entry
    return math.floor(size * ratio)


def close_position(con: sqlite3.Connection, guild_id: str, user_id: str, position_id: int) -> dict[str, Any]:
    _begin(con)
    try:
        con.row_factory = sqlite3.Row
        pos = con.execute(
            """SELECT * FROM trading_futures_positions
               WHERE id = ? AND guild_id = ? AND user_id = ? AND status = 'open'""",
            (int(position_id), str(guild_id), str(user_id)),
        ).fetchone()
        if pos is None:
            raise MarketError("Posición no encontrada o ya cerrada.")
        asset = _asset(con, pos["asset_id"])
        if asset is None:
            raise MarketError("Activo no disponible.")
        claimed = con.execute(
            """UPDATE trading_futures_positions
               SET status = 'closed' WHERE id = ? AND status = 'open'""",
            (int(position_id),),
        )
        if claimed.rowcount != 1:
            raise MarketError("Posición no encontrada o ya cerrada.")
        pnl = _pnl(pos["side"], int(pos["margin"]), int(pos["leverage"]), float(pos["entry_price"]), float(asset["current_price"]))
        returned = max(0, int(pos["margin"]) + pnl)
        if returned > 0:
            add_wallet(
                con,
                guild_id,
                user_id,
                returned,
                f"Cierre de futuros {str(pos['side']).upper()} {pos['leverage']}x en {asset['symbol']}",
            )
        now = int(time.time() * 1000)
        con.execute(
            "UPDATE trading_futures_positions SET pnl = ?, closed_at = ? WHERE id = ?",
            (pnl, now, int(position_id)),
        )
        con.execute("COMMIT")
        return {"pnl": pnl, "returned_coins": returned}
    except Exception:
        con.execute("ROLLBACK")
        raise


def liquidate_due(con: sqlite3.Connection) -> list[int]:
    """Mark open positions that crossed their liquidation price. Margin stays taken."""
    _begin(con)
    try:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT * FROM trading_futures_positions WHERE status = 'open'"
        ).fetchall()
        hit: list[int] = []
        now = int(time.time() * 1000)
        for pos in rows:
            asset = _asset(con, pos["asset_id"])
            if asset is None:
                continue
            price = float(asset["current_price"])
            liquidated = (
                price <= float(pos["liquidation_price"])
                if pos["side"] == "long"
                else price >= float(pos["liquidation_price"])
            )
            if not liquidated:
                continue
            cur = con.execute(
                """UPDATE trading_futures_positions
                   SET status = 'liquidated', pnl = ?, closed_at = ?
                   WHERE id = ? AND status = 'open'""",
                (-int(pos["margin"]), now, int(pos["id"])),
            )
            if cur.rowcount == 1:
                hit.append(int(pos["id"]))
        con.execute("COMMIT")
        return hit
    except Exception:
        con.execute("ROLLBACK")
        raise


def fill_due_orders(con: sqlite3.Connection) -> list[int]:
    """Execute pending orders whose target has been reached. Each order is one transaction."""
    con.row_factory = sqlite3.Row
    pending = con.execute("SELECT id FROM trading_orders WHERE status = 'pending' ORDER BY id").fetchall()
    filled: list[int] = []
    for (order_id,) in pending:
        if _fill_one(con, int(order_id)):
            filled.append(int(order_id))
    return filled


def _fill_one(con: sqlite3.Connection, order_id: int) -> bool:
    _begin(con)
    try:
        con.row_factory = sqlite3.Row
        order = con.execute("SELECT * FROM trading_orders WHERE id = ? AND status = 'pending'", (order_id,)).fetchone()
        if order is None:
            con.execute("ROLLBACK")
            return False
        asset = _asset(con, order["asset_id"])
        if asset is None:
            con.execute("ROLLBACK")
            return False
        price = float(asset["current_price"])
        kind = order["order_type"]
        should = (
            (kind == "buy_limit" and price <= float(order["target_price"]))
            or (kind == "take_profit" and price >= float(order["target_price"]))
            or (kind == "stop_loss" and price <= float(order["target_price"]))
        )
        if not should:
            con.execute("ROLLBACK")
            return False
        claimed = con.execute(
            "UPDATE trading_orders SET status = 'filled', filled_at = ? WHERE id = ? AND status = 'pending'",
            (int(time.time() * 1000), order_id),
        )
        if claimed.rowcount != 1:
            con.execute("ROLLBACK")
            return False
        if kind == "buy_limit":
            con.execute(
                """INSERT INTO user_portfolio (guild_id, user_id, asset_id, amount, invested)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(guild_id, user_id, asset_id) DO UPDATE SET
                     amount = amount + excluded.amount,
                     invested = invested + excluded.invested""",
                (order["guild_id"], order["user_id"], order["asset_id"], float(order["qty"]), int(order["locked_coins"])),
            )
        else:
            holding = con.execute(
                """SELECT amount, invested FROM user_portfolio
                   WHERE guild_id = ? AND user_id = ? AND asset_id = ?""",
                (order["guild_id"], order["user_id"], order["asset_id"]),
            ).fetchone()
            if holding is None or float(holding["amount"]) < float(order["qty"]):
                con.execute(
                    "UPDATE trading_orders SET status = 'cancelled', filled_at = NULL WHERE id = ?",
                    (order_id,),
                )
                con.execute("COMMIT")
                return False
            revenue = math.floor(float(order["qty"]) * price)
            cost_portion = float(holding["invested"]) * (float(order["qty"]) / float(holding["amount"]))
            rem = float(holding["amount"]) - float(order["qty"])
            rem_inv = max(0.0, float(holding["invested"]) - cost_portion)
            if rem <= 0.000001:
                con.execute(
                    "DELETE FROM user_portfolio WHERE guild_id = ? AND user_id = ? AND asset_id = ?",
                    (order["guild_id"], order["user_id"], order["asset_id"]),
                )
            else:
                con.execute(
                    """UPDATE user_portfolio SET amount = ?, invested = ?
                       WHERE guild_id = ? AND user_id = ? AND asset_id = ?""",
                    (rem, rem_inv, order["guild_id"], order["user_id"], order["asset_id"]),
                )
            label = "Take-Profit" if kind == "take_profit" else "Stop-Loss"
            add_wallet(
                con,
                order["guild_id"],
                order["user_id"],
                revenue,
                f"Ejecución automática orden {label} ({asset['symbol']})",
            )
        con.execute("COMMIT")
        return True
    except Exception:
        con.execute("ROLLBACK")
        raise
