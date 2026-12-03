"""utils/economy/trading.py - Financial market, equities, limit orders, futures, and dividends."""

from __future__ import annotations

import random
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any

from utils.economy.config import (
    get_guild_config,
    validate_guild_context,
)
from utils.economy.errors import (
    InsufficientFundsError,
    InvalidAmountError,
    OrderNotFoundError,
    PositionNotFoundError,
)
from utils.economy.ledger import (
    get_balance,
    modify_balance,
)

DEFAULT_ASSETS = [
    {"symbol": "LOBSTER", "name": "Langosta Holding Corp", "type": "stock", "price": 150.0, "vol": 0.035},
    {"symbol": "REEF", "name": "Arrecife Coralino ETF", "type": "stock", "price": 320.0, "vol": 0.020},
    {"symbol": "DABOT", "name": "Dabot Systems Inc", "type": "stock", "price": 540.0, "vol": 0.055},
    {"symbol": "PEARL", "name": "Perla Marina Coin", "type": "crypto", "price": 85.0, "vol": 0.090},
    {"symbol": "SHELL", "name": "Concha Abisal Token", "type": "crypto", "price": 14.5, "vol": 0.140},
]


def ensure_default_assets(con: sqlite3.Connection, guild_id: str) -> None:
    now_ms = int(time.time() * 1000)
    for a in DEFAULT_ASSETS:
        con.execute(
            """
            INSERT OR IGNORE INTO asset_prices (
                guild_id, symbol, asset_id, name, asset_type, type,
                current_price, previous_price, open_24h_price,
                low_24h, low_24h_price, high_24h, high_24h_price,
                volatility, last_updated_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                guild_id,
                a["symbol"],
                a["symbol"],
                a["name"],
                a["type"],
                a["type"],
                a["price"],
                a["price"],
                a["price"],
                a["price"] * 0.95,
                a["price"] * 0.95,
                a["price"] * 1.05,
                a["price"] * 1.05,
                a["vol"],
                now_ms,
                now_ms,
            ),
        )
    con.commit()


def get_market_assets(con: sqlite3.Connection, guild_id: Any) -> list[dict[str, Any]]:
    """Return all traded assets with current quotes and statistics."""
    gid = validate_guild_context(guild_id)
    ensure_default_assets(con, gid)

    con.row_factory = sqlite3.Row
    rows = con.execute(
        """
        SELECT symbol, name, asset_type, current_price, previous_price, low_24h, high_24h, volatility, last_updated_at
        FROM asset_prices
        WHERE guild_id = ?
        ORDER BY current_price DESC
        """,
        (gid,),
    ).fetchall()

    res = []
    for r in rows:
        prev = r["previous_price"]
        curr = r["current_price"]
        change_pct = ((curr - prev) / prev * 100.0) if prev > 0 else 0.0
        res.append({
            "symbol": r["symbol"],
            "name": r["name"],
            "type": r["asset_type"],
            "price": round(curr, 2),
            "prev_price": round(prev, 2),
            "change_pct": round(change_pct, 2),
            "low_24h": round(r["low_24h"], 2),
            "high_24h": round(r["high_24h"], 2),
            "volatility": r["volatility"],
        })
    return res


def update_asset_prices(con: sqlite3.Connection, guild_id: Any) -> list[dict[str, Any]]:
    """
    Tick asset prices using bounded geometric brownian motion.
    Triggers limit order execution and futures liquidation checks.
    """
    gid = validate_guild_context(guild_id)
    ensure_default_assets(con, gid)
    now_ms = int(time.time() * 1000)

    assets = get_market_assets(con, gid)
    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        for a in assets:
            sym = a["symbol"]
            curr = a["price"]
            vol = a["volatility"]
            # Random gaussian fluctuation with slight mean reversion
            drift = 0.001
            shock = random.gauss(0, vol)
            delta = curr * (drift + shock)
            new_price = max(1.0, round(curr + delta, 2))

            new_low = min(a["low_24h"], new_price)
            new_high = max(a["high_24h"], new_price)

            con.execute(
                """
                UPDATE asset_prices
                SET previous_price = current_price,
                    current_price = ?,
                    low_24h = ?,
                    high_24h = ?,
                    last_updated_at = ?
                WHERE guild_id = ? AND symbol = ?
                """,
                (new_price, new_low, new_high, now_ms, gid, sym),
            )
        con.commit()
    except Exception:
        con.rollback()
        raise

    # Trigger limit orders and liquidations
    process_limit_orders(con, gid)
    check_futures_liquidations(con, gid)

    return get_market_assets(con, gid)


def get_user_portfolio(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> list[dict[str, Any]]:
    """Return user asset portfolio with live valuation and PnL."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    ensure_default_assets(con, gid)

    con.row_factory = sqlite3.Row
    rows = con.execute(
        """
        SELECT up.symbol, up.shares, up.avg_buy_price, ap.name, ap.current_price
        FROM user_portfolio up
        JOIN asset_prices ap ON up.guild_id = ap.guild_id AND up.symbol = ap.symbol
        WHERE up.guild_id = ? AND up.user_id = ? AND up.shares > 0
        ORDER BY (up.shares * ap.current_price) DESC
        """,
        (gid, uid),
    ).fetchall()

    res = []
    for r in rows:
        shares = float(r["shares"])
        curr_price = float(r["current_price"])
        avg_price = float(r["avg_buy_price"])
        total_val = int(shares * curr_price)
        total_cost = int(shares * avg_price)
        pnl = total_val - total_cost
        pnl_pct = ((curr_price - avg_price) / avg_price * 100.0) if avg_price > 0 else 0.0

        res.append({
            "symbol": r["symbol"],
            "name": r["name"],
            "shares": shares,
            "current_price": round(curr_price, 2),
            "avg_buy_price": round(avg_price, 2),
            "total_value": total_val,
            "pnl": pnl,
            "pnl_pct": round(pnl_pct, 2),
        })
    return res


def buy_asset(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    symbol: str,
    shares: float,
) -> dict[str, Any]:
    """Buy shares of an asset at the current market price."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    cfg = get_guild_config(con, gid)
    sym = symbol.upper().strip()

    if shares <= 0:
        raise InvalidAmountError("La cantidad de acciones debe ser mayor que cero.")

    ensure_default_assets(con, gid)
    row = con.execute(
        "SELECT current_price, name FROM asset_prices WHERE guild_id = ? AND symbol = ?",
        (gid, sym),
    ).fetchone()
    if not row:
        raise ValueError(f"El activo '{sym}' no cotiza en el mercado.")

    current_price = float(row[0])
    asset_name = row[1]
    total_cost = int(round(shares * current_price))

    bal = get_balance(con, gid, uid)
    if bal["wallet"] < total_cost:
        raise InsufficientFundsError(required=total_cost, available=bal["wallet"], currency=cfg.currency_name)

    now_ms = int(time.time() * 1000)
    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        modify_balance(con, gid, uid, cash_delta=-total_cost, source="trading_buy", reference_id=sym, update_stats=False)

        # Update portfolio with weighted average cost
        p_row = con.execute(
            "SELECT shares, avg_buy_price FROM user_portfolio WHERE guild_id = ? AND user_id = ? AND symbol = ?",
            (gid, uid, sym),
        ).fetchone()

        if p_row:
            old_shares = float(p_row[0])
            old_avg = float(p_row[1])
            new_shares = old_shares + shares
            new_avg = ((old_shares * old_avg) + (shares * current_price)) / new_shares
            con.execute(
                "UPDATE user_portfolio SET shares = ?, avg_buy_price = ?, updated_at = ? WHERE guild_id = ? AND user_id = ? AND symbol = ?",
                (new_shares, new_avg, now_ms, gid, uid, sym),
            )
        else:
            con.execute(
                "INSERT INTO user_portfolio (guild_id, user_id, symbol, asset_id, shares, amount, avg_buy_price, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (gid, uid, sym, sym, shares, shares, current_price, now_ms),
            )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "guild_id": gid,
        "user_id": uid,
        "symbol": sym,
        "name": asset_name,
        "shares": shares,
        "price_per_share": current_price,
        "total_cost": total_cost,
    }


def sell_asset(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    symbol: str,
    shares: float,
) -> dict[str, Any]:
    """Sell shares from portfolio at the current market price."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    sym = symbol.upper().strip()

    if shares <= 0:
        raise InvalidAmountError("La cantidad a vender debe ser mayor que cero.")

    ensure_default_assets(con, gid)
    row = con.execute(
        "SELECT current_price, name FROM asset_prices WHERE guild_id = ? AND symbol = ?",
        (gid, sym),
    ).fetchone()
    if not row:
        raise ValueError(f"El activo '{sym}' no existe en el mercado.")

    current_price = float(row[0])
    asset_name = row[1]

    p_row = con.execute(
        "SELECT shares FROM user_portfolio WHERE guild_id = ? AND user_id = ? AND symbol = ?",
        (gid, uid, sym),
    ).fetchone()
    current_shares = float(p_row[0]) if p_row else 0.0

    if current_shares < shares:
        raise ValueError(f"No tienes suficientes acciones de {sym} (tienes {current_shares:g}, intentas vender {shares:g}).")

    total_revenue = int(round(shares * current_price))
    now_ms = int(time.time() * 1000)

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        new_shares = current_shares - shares
        if new_shares <= 0.0001:
            con.execute(
                "DELETE FROM user_portfolio WHERE guild_id = ? AND user_id = ? AND symbol = ?",
                (gid, uid, sym),
            )
        else:
            con.execute(
                "UPDATE user_portfolio SET shares = ?, updated_at = ? WHERE guild_id = ? AND user_id = ? AND symbol = ?",
                (new_shares, now_ms, gid, uid, sym),
            )

        modify_balance(con, gid, uid, cash_delta=total_revenue, source="trading_sell", reference_id=sym, update_stats=True)
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "guild_id": gid,
        "user_id": uid,
        "symbol": sym,
        "name": asset_name,
        "shares_sold": shares,
        "price_per_share": current_price,
        "total_revenue": total_revenue,
    }


def create_limit_order(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    symbol: str,
    order_type: str,
    shares: float,
    target_price: float,
) -> dict[str, Any]:
    """Create a limit order and lock funds or shares in escrow."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    sym = symbol.upper().strip()
    cfg = get_guild_config(con, gid)

    if order_type not in ("buy_limit", "sell_limit"):
        raise ValueError("Tipo de orden inválido. Usa 'buy_limit' o 'sell_limit'.")
    if shares <= 0:
        raise InvalidAmountError("Las acciones deben ser mayores que cero.")
    if target_price <= 0:
        raise InvalidAmountError("El precio objetivo debe ser mayor que cero.")

    ensure_default_assets(con, gid)
    now_ms = int(time.time() * 1000)

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        locked_funds = 0
        if order_type == "buy_limit":
            locked_funds = int(round(shares * target_price))
            bal = get_balance(con, gid, uid)
            if bal["wallet"] < locked_funds:
                raise InsufficientFundsError(required=locked_funds, available=bal["wallet"], currency=cfg.currency_name)
            modify_balance(con, gid, uid, cash_delta=-locked_funds, source="limit_order_lock", reference_id=sym, update_stats=False)
        else:
            # sell_limit: check and lock shares
            p_row = con.execute(
                "SELECT shares FROM user_portfolio WHERE guild_id = ? AND user_id = ? AND symbol = ?",
                (gid, uid, sym),
            ).fetchone()
            owned = float(p_row[0]) if p_row else 0.0
            if owned < shares:
                raise ValueError(f"No tienes suficientes acciones de {sym} para crear la orden de venta.")
            con.execute(
                "UPDATE user_portfolio SET shares = shares - ? WHERE guild_id = ? AND user_id = ? AND symbol = ?",
                (shares, gid, uid, sym),
            )

        cur = con.execute(
            """
            INSERT INTO trading_orders (guild_id, user_id, symbol, order_type, shares, target_price, locked_funds, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (gid, uid, sym, order_type, shares, target_price, locked_funds, now_ms),
        )
        order_id = cur.lastrowid
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "order_id": order_id,
        "guild_id": gid,
        "user_id": uid,
        "symbol": sym,
        "order_type": order_type,
        "shares": shares,
        "target_price": target_price,
        "locked_funds": locked_funds,
    }


def cancel_limit_order(con: sqlite3.Connection, guild_id: Any, user_id: Any, order_id: int) -> dict[str, Any]:
    """Cancel pending limit order and release escrowed funds or shares."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    now_ms = int(time.time() * 1000)

    con.row_factory = sqlite3.Row
    row = con.execute(
        "SELECT id, symbol, order_type, shares, target_price, locked_funds, status FROM trading_orders WHERE guild_id = ? AND user_id = ? AND id = ?",
        (gid, uid, order_id),
    ).fetchone()

    if not row or row["status"] != "pending":
        raise OrderNotFoundError(order_id)

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        con.execute(
            "UPDATE trading_orders SET status = 'cancelled' WHERE guild_id = ? AND id = ?",
            (gid, order_id),
        )

        if row["order_type"] == "buy_limit":
            modify_balance(con, gid, uid, cash_delta=row["locked_funds"], source="limit_order_cancel", reference_id=str(order_id), update_stats=False)
        else:
            con.execute(
                """
                INSERT INTO user_portfolio (guild_id, user_id, symbol, asset_id, shares, amount, avg_buy_price, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(guild_id, user_id, symbol) DO UPDATE SET
                    shares = shares + excluded.shares,
                    amount = amount + excluded.shares
                """,
                (gid, uid, row["symbol"], row["symbol"], row["shares"], row["shares"], row["target_price"], now_ms),
            )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {"order_id": order_id, "status": "cancelled", "symbol": row["symbol"]}


def process_limit_orders(con: sqlite3.Connection, guild_id: Any) -> int:
    """Execute all pending limit orders whose target price has been triggered."""
    gid = validate_guild_context(guild_id)
    now_ms = int(time.time() * 1000)

    con.row_factory = sqlite3.Row
    orders = con.execute(
        """
        SELECT o.id, o.user_id, o.symbol, o.order_type, o.shares, o.target_price, o.locked_funds,
               ap.current_price
        FROM trading_orders o
        JOIN asset_prices ap ON o.guild_id = ap.guild_id AND o.symbol = ap.symbol
        WHERE o.guild_id = ? AND o.status = 'pending'
        """,
        (gid,),
    ).fetchall()

    executed_count = 0
    for o in orders:
        curr = o["current_price"]
        target = o["target_price"]
        trigger = False
        if o["order_type"] == "buy_limit" and curr <= target:
            trigger = True
        elif o["order_type"] == "sell_limit" and curr >= target:
            trigger = True

        if trigger:
            if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
            try:
                con.execute("UPDATE trading_orders SET status = 'executed' WHERE guild_id = ? AND id = ?", (gid, o["id"]))
                if o["order_type"] == "buy_limit":
                    # Deliver shares to user portfolio
                    con.execute(
                        """
                        INSERT INTO user_portfolio (guild_id, user_id, symbol, asset_id, shares, amount, avg_buy_price, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(guild_id, user_id, symbol) DO UPDATE SET
                            shares = shares + excluded.shares,
                            amount = amount + excluded.shares,
                            updated_at = excluded.updated_at
                        """,
                        (gid, str(o["user_id"]), o["symbol"], o["symbol"], o["shares"], o["shares"], curr, now_ms),
                    )
                    # Refund surplus locked funds if market price was lower than target limit
                    cost = int(round(o["shares"] * curr))
                    surplus = o["locked_funds"] - cost
                    if surplus > 0:
                        modify_balance(
                            con,
                            gid,
                            str(o["user_id"]),
                            cash_delta=surplus,
                            source="limit_order_surplus_refund",
                            reference_id=str(o["id"]),
                            update_stats=False,
                            auto_commit=False,
                        )
                else:
                    # Deliver cash to seller
                    revenue = int(round(o["shares"] * curr))
                    modify_balance(
                        con,
                        gid,
                        str(o["user_id"]),
                        cash_delta=revenue,
                        source="limit_order_executed",
                        reference_id=str(o["id"]),
                        update_stats=True,
                        auto_commit=False,
                    )
                con.commit()
                executed_count += 1
            except Exception:
                con.rollback()

    return executed_count


def open_futures_position(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    symbol: str,
    position_type: str,
    margin: int,
    leverage: int,
) -> dict[str, Any]:
    """Open a leveraged derivatives futures position."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    sym = symbol.upper().strip()
    cfg = get_guild_config(con, gid)

    if position_type not in ("long", "short"):
        raise ValueError("La posición debe ser 'long' o 'short'.")
    if leverage < 2 or leverage > 10:
        raise ValueError("El apalancamiento debe estar entre 2x y 10x.")
    if margin < 100:
        raise InvalidAmountError("El margen mínimo es de 100.")

    ensure_default_assets(con, gid)
    row = con.execute("SELECT current_price, name FROM asset_prices WHERE guild_id = ? AND symbol = ?", (gid, sym)).fetchone()
    if not row:
        raise ValueError(f"El activo {sym} no existe en el mercado.")

    entry_price = float(row[0])
    bal = get_balance(con, gid, uid)
    if bal["wallet"] < margin:
        raise InsufficientFundsError(required=margin, available=bal["wallet"], currency=cfg.currency_name)

    # Compute liquidation price (90% margin loss threshold)
    if position_type == "long":
        liquidation_price = round(entry_price * (1.0 - (0.90 / leverage)), 2)
    else:
        liquidation_price = round(entry_price * (1.0 + (0.90 / leverage)), 2)

    now_ms = int(time.time() * 1000)
    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        modify_balance(con, gid, uid, cash_delta=-margin, source="futures_margin_lock", reference_id=sym, update_stats=False)
        cur = con.execute(
            """
            INSERT INTO trading_futures (guild_id, user_id, symbol, position_type, margin, leverage, entry_price, liquidation_price, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)
            """,
            (gid, uid, sym, position_type, margin, leverage, entry_price, liquidation_price, now_ms),
        )
        pos_id = cur.lastrowid
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "position_id": pos_id,
        "guild_id": gid,
        "user_id": uid,
        "symbol": sym,
        "position_type": position_type,
        "margin": margin,
        "leverage": leverage,
        "entry_price": entry_price,
        "liquidation_price": liquidation_price,
    }


def close_futures_position(con: sqlite3.Connection, guild_id: Any, user_id: Any, position_id: int) -> dict[str, Any]:
    """Close an open futures position and calculate final PnL."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    now_ms = int(time.time() * 1000)

    con.row_factory = sqlite3.Row
    pos = con.execute(
        """
        SELECT f.id, f.symbol, f.position_type, f.margin, f.leverage, f.entry_price, f.status,
               ap.current_price
        FROM trading_futures f
        JOIN asset_prices ap ON f.guild_id = ap.guild_id AND f.symbol = ap.symbol
        WHERE f.guild_id = ? AND f.user_id = ? AND f.id = ?
        """,
        (gid, uid, position_id),
    ).fetchone()

    if not pos or pos["status"] != "open":
        raise PositionNotFoundError(position_id)

    curr_price = float(pos["current_price"])
    entry_price = float(pos["entry_price"])
    margin = pos["margin"]
    leverage = pos["leverage"]

    if pos["position_type"] == "long":
        pnl_pct = (curr_price - entry_price) / entry_price * leverage
    else:
        pnl_pct = (entry_price - curr_price) / entry_price * leverage

    pnl_amount = int(round(margin * pnl_pct))
    total_return = max(0, margin + pnl_amount)

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        con.execute(
            "UPDATE trading_futures SET status = 'closed', closed_at = ? WHERE guild_id = ? AND id = ?",
            (now_ms, gid, position_id),
        )
        if total_return > 0:
            modify_balance(con, gid, uid, cash_delta=total_return, source="futures_close", reference_id=str(position_id), update_stats=True)
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "position_id": position_id,
        "symbol": pos["symbol"],
        "position_type": pos["position_type"],
        "margin": margin,
        "entry_price": entry_price,
        "exit_price": curr_price,
        "pnl_amount": pnl_amount,
        "total_returned": total_return,
        "status": "closed",
    }


def check_futures_liquidations(con: sqlite3.Connection, guild_id: Any) -> int:
    """Liquidate open positions that crossed their liquidation price threshold."""
    gid = validate_guild_context(guild_id)
    now_ms = int(time.time() * 1000)

    con.row_factory = sqlite3.Row
    open_positions = con.execute(
        """
        SELECT f.id, f.user_id, f.symbol, f.position_type, f.margin, f.entry_price, f.liquidation_price,
               ap.current_price
        FROM trading_futures f
        JOIN asset_prices ap ON f.guild_id = ap.guild_id AND f.symbol = ap.symbol
        WHERE f.guild_id = ? AND f.status = 'open'
        """,
        (gid,),
    ).fetchall()

    liquidated_count = 0
    for pos in open_positions:
        curr = float(pos["current_price"])
        liq = float(pos["liquidation_price"])
        is_liq = False
        if pos["position_type"] == "long" and curr <= liq:
            is_liq = True
        elif pos["position_type"] == "short" and curr >= liq:
            is_liq = True

        if is_liq:
            con.execute(
                "UPDATE trading_futures SET status = 'liquidated', closed_at = ? WHERE guild_id = ? AND id = ?",
                (now_ms, gid, pos["id"]),
            )
            con.commit()
            liquidated_count += 1

    return liquidated_count


def distribute_daily_dividends(con: sqlite3.Connection, guild_id: Any) -> int:
    """Distribute 1% dividend on stock holdings once per UTC day."""
    gid = validate_guild_context(guild_id)
    date_key = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    con.row_factory = sqlite3.Row
    portfolios = con.execute(
        """
        SELECT up.user_id, up.symbol, up.shares, ap.current_price
        FROM user_portfolio up
        JOIN asset_prices ap ON up.guild_id = ap.guild_id AND up.symbol = ap.symbol
        WHERE up.guild_id = ? AND ap.asset_type = 'stock' AND up.shares > 0
        """,
        (gid,),
    ).fetchall()

    users_paid = 0
    user_totals: dict[str, int] = {}
    for p in portfolios:
        uid = str(p["user_id"])
        val = int(p["shares"] * p["current_price"])
        div = max(1, int(val * 0.01))
        user_totals[uid] = user_totals.get(uid, 0) + div

    for uid, total_div in user_totals.items():
        # Check if already paid today
        row = con.execute(
            "SELECT amount FROM daily_dividends_log WHERE guild_id = ? AND user_id = ? AND date_key = ?",
            (gid, uid, date_key),
        ).fetchone()
        if not row:
            if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
            try:
                con.execute(
                    "INSERT INTO daily_dividends_log (guild_id, user_id, date_key, amount, paid_at) VALUES (?, ?, ?, ?, ?)",
                    (gid, uid, date_key, total_div, int(time.time())),
                )
                modify_balance(con, gid, uid, bank_delta=total_div, source="stock_dividends", reference_id=date_key, update_stats=True)
                con.commit()
                users_paid += 1
            except Exception:
                con.rollback()

    return users_paid

buy_asset_market = buy_asset
sell_asset_market = sell_asset
update_asset_prices_tick = update_asset_prices
claim_daily_dividends = distribute_daily_dividends


def get_all_asset_prices(con: sqlite3.Connection) -> list[dict[str, Any]]:
    """Fetch live trading market prices across all listed assets."""
    import json

    rows = con.execute(
        """SELECT COALESCE(NULLIF(asset_id, ''), symbol), name, symbol, COALESCE(NULLIF(type, ''), asset_type),
                  current_price, open_24h_price, COALESCE(NULLIF(high_24h_price, 0.0), high_24h),
                  COALESCE(NULLIF(low_24h_price, 0.0), low_24h), history, COALESCE(NULLIF(updated_at, 0), last_updated_at)
           FROM asset_prices ORDER BY current_price DESC"""
    ).fetchall()
    res = []
    for r in rows:
        try:
            hist = json.loads(r[8]) if r[8] else []
        except Exception:
            hist = []
        res.append({
            "asset_id": r[0],
            "name": r[1],
            "symbol": r[2],
            "type": r[3],
            "current_price": r[4],
            "open_24h_price": r[5],
            "high_24h_price": r[6],
            "low_24h_price": r[7],
            "history": hist,
            "updated_at": r[9],
        })
    return res


def get_asset_by_id(con: sqlite3.Connection, asset_id: str) -> dict[str, Any] | None:
    """Fetch a single asset quote by `asset_id` or `symbol`."""
    import json

    row = con.execute(
        """SELECT COALESCE(NULLIF(asset_id, ''), symbol), name, symbol, COALESCE(NULLIF(type, ''), asset_type),
                  current_price, open_24h_price, COALESCE(NULLIF(high_24h_price, 0.0), high_24h),
                  COALESCE(NULLIF(low_24h_price, 0.0), low_24h), history, COALESCE(NULLIF(updated_at, 0), last_updated_at)
           FROM asset_prices WHERE asset_id = ? OR symbol = ?""",
        (asset_id, asset_id),
    ).fetchone()
    if not row:
        return None
    try:
        hist = json.loads(row[8]) if row[8] else []
    except Exception:
        hist = []
    return {
        "asset_id": row[0],
        "name": row[1],
        "symbol": row[2],
        "type": row[3],
        "current_price": row[4],
        "open_24h_price": row[5],
        "high_24h_price": row[6],
        "low_24h_price": row[7],
        "history": hist,
        "updated_at": row[9],
    }


def update_asset_price_spot(
    con: sqlite3.Connection,
    asset_id: str,
    new_price: float,
    high_24h: float | None = None,
    low_24h: float | None = None,
) -> None:
    import json

    now_ms = int(time.time() * 1000)
    existing = get_asset_by_id(con, asset_id)
    history = existing["history"] if existing else []
    history.append(new_price)
    if len(history) > 24:
        history = history[-24:]
    high = high_24h or (max(new_price, existing["high_24h_price"]) if existing else new_price)
    low = low_24h or (min(new_price, existing["low_24h_price"]) if existing else new_price)
    con.execute(
        """UPDATE asset_prices
           SET current_price = ?, high_24h_price = ?, high_24h = ?, low_24h_price = ?, low_24h = ?,
               history = ?, updated_at = ?, last_updated_at = ?
           WHERE asset_id = ? OR symbol = ?""",
        (new_price, high, high, low, low, json.dumps(history), now_ms, now_ms, asset_id, asset_id),
    )
    con.commit()


def get_portfolio_detailed(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> list[dict[str, Any]]:
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    rows = con.execute(
        """SELECT COALESCE(NULLIF(up.asset_id, ''), up.symbol), COALESCE(NULLIF(up.amount, 0.0), up.shares),
                  up.invested, ap.name, ap.symbol, ap.current_price
           FROM user_portfolio up
           LEFT JOIN asset_prices ap ON (up.asset_id = ap.asset_id OR up.symbol = ap.symbol)
           WHERE up.guild_id = ? AND up.user_id = ? AND COALESCE(NULLIF(up.amount, 0.0), up.shares) > 0""",
        (gid, uid),
    ).fetchall()
    res = []
    for r in rows:
        amt = float(r[1])
        invested = float(r[2])
        curr_price = float(r[5] or 0.0)
        current_value = amt * curr_price
        pnl = current_value - invested
        res.append({
            "asset_id": r[0],
            "amount": amt,
            "invested": invested,
            "name": r[3] or r[0],
            "symbol": r[4] or str(r[0]).upper(),
            "current_price": curr_price,
            "current_value": current_value,
            "pnl": pnl,
        })
    return res


def buy_asset_spot(con: sqlite3.Connection, guild_id: Any, user_id: Any, asset_id: str, amount: float) -> dict[str, Any]:
    from utils.economy.errors import EconomyError, ItemNotFoundError

    if amount <= 0:
        raise EconomyError("Amount must be positive")
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    asset = get_asset_by_id(con, asset_id)
    if not asset:
        raise ItemNotFoundError(asset_id)

    total_cost = int(amount * float(asset["current_price"]))
    if not getattr(con, "in_transaction", False):
        con.execute("BEGIN IMMEDIATE")
    try:
        modify_balance(
            con, gid, uid, cash_delta=-total_cost, bank_delta=0,
            source=f"trade_buy:{asset_id}", allow_negative=False, check_jail=False, auto_commit=False,
        )
        con.execute(
            """INSERT INTO user_portfolio (guild_id, user_id, symbol, asset_id, shares, amount, invested)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(guild_id, user_id, asset_id) DO UPDATE SET
                   amount = amount + excluded.amount,
                   shares = shares + excluded.shares,
                   invested = invested + excluded.invested""",
            (gid, uid, asset_id, asset_id, amount, amount, total_cost),
        )
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"asset_id": asset_id, "amount": amount, "total_cost": total_cost}


def sell_asset_spot(con: sqlite3.Connection, guild_id: Any, user_id: Any, asset_id: str, amount: float) -> dict[str, Any]:
    from utils.economy.errors import EconomyError

    if amount <= 0:
        raise EconomyError("Amount must be positive")
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    row = con.execute(
        "SELECT amount, invested FROM user_portfolio WHERE guild_id = ? AND user_id = ? AND (asset_id = ? OR symbol = ?)",
        (gid, uid, asset_id, asset_id),
    ).fetchone()
    if not row or row[0] < amount:
        raise InsufficientFundsError(f"Insufficient holding of '{asset_id}' to sell")

    current_amt, invested = float(row[0]), float(row[1])
    asset = get_asset_by_id(con, asset_id)
    price = float(asset["current_price"]) if asset else 0.0
    revenue = int(amount * price)
    cost_basis_reduction = (amount / current_amt) * invested
    new_amt = current_amt - amount
    new_invested = max(0.0, invested - cost_basis_reduction)

    if not getattr(con, "in_transaction", False):
        con.execute("BEGIN IMMEDIATE")
    try:
        if new_amt <= 0.000001:
            con.execute(
                "DELETE FROM user_portfolio WHERE guild_id = ? AND user_id = ? AND (asset_id = ? OR symbol = ?)",
                (gid, uid, asset_id, asset_id),
            )
        else:
            con.execute(
                "UPDATE user_portfolio SET amount = ?, shares = ?, invested = ? WHERE guild_id = ? AND user_id = ? AND (asset_id = ? OR symbol = ?)",
                (new_amt, new_amt, new_invested, gid, uid, asset_id, asset_id),
            )
        modify_balance(
            con, gid, uid, cash_delta=revenue, bank_delta=0,
            source=f"trade_sell:{asset_id}", allow_negative=False, check_jail=False, auto_commit=False,
        )
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"asset_id": asset_id, "amount": amount, "revenue": revenue}
