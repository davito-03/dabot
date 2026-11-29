"""utils/economy/market.py - P2P Marketplace and direct trading offers between users."""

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
    InsufficientStockError,
    InvalidAmountError,
    SelfTransactionError,
)
from utils.economy.ledger import (
    get_balance,
    modify_balance,
)
from utils.economy.store import get_shop_item


def list_market_item(
    con: sqlite3.Connection,
    guild_id: Any,
    seller_id: Any,
    item_id: str,
    quantity: int,
    price_per_unit: int = 0,
    unit_price: Optional[int] = None,
) -> dict[str, Any]:
    """Put items from inventory on public marketplace in escrow."""
    if unit_price is not None:
        price_per_unit = unit_price
    gid = validate_guild_context(guild_id)
    seller = str(seller_id)

    if quantity <= 0:
        raise InvalidAmountError("La cantidad debe ser mayor que cero.")
    if price_per_unit <= 0:
        raise InvalidAmountError("El precio por unidad debe ser mayor que cero.")

    item_def = get_shop_item(con, gid, item_id)
    now_ms = int(time.time() * 1000)

    # Check inventory
    row = con.execute(
        "SELECT quantity FROM user_inventory WHERE guild_id = ? AND user_id = ? AND item_id = ?",
        (gid, seller, item_id),
    ).fetchone()
    current_qty = row[0] if row else 0
    if current_qty < quantity:
        raise InsufficientStockError(f"No tienes suficientes unidades de {item_def['name']} (tienes {current_qty}).")

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        # Deduct from inventory into escrow
        if current_qty == quantity:
            con.execute(
                "DELETE FROM user_inventory WHERE guild_id = ? AND user_id = ? AND item_id = ?",
                (gid, seller, item_id),
            )
        else:
            con.execute(
                "UPDATE user_inventory SET quantity = quantity - ?, updated_at = ? WHERE guild_id = ? AND user_id = ? AND item_id = ?",
                (quantity, now_ms, gid, seller, item_id),
            )

        cur = con.execute(
            """
            INSERT INTO market_listings (
                guild_id, seller_id, item_id, quantity, qty, price_per_unit, price, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?)
            """,
            (gid, seller, item_id, quantity, quantity, price_per_unit, price_per_unit, now_ms),
        )
        listing_id = cur.lastrowid
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "listing_id": listing_id,
        "guild_id": gid,
        "seller_id": seller,
        "item_id": item_id,
        "item_name": item_def["name"],
        "emoji": item_def["emoji"],
        "quantity": quantity,
        "price_per_unit": price_per_unit,
    }


def cancel_market_listing(
    con: sqlite3.Connection,
    guild_id: Any,
    seller_id: Any,
    listing_id: int,
) -> dict[str, Any]:
    """Cancel an active listing and return escrowed items to seller's inventory."""
    gid = validate_guild_context(guild_id)
    seller = str(seller_id)
    now_ms = int(time.time() * 1000)

    con.row_factory = sqlite3.Row
    row = con.execute(
        "SELECT id, seller_id, item_id, COALESCE(quantity, qty, 0) AS quantity, status FROM market_listings WHERE guild_id = ? AND id = ?",
        (gid, listing_id),
    ).fetchone()

    if not row or row["status"] != "active":
        raise ValueError(f"La oferta #{listing_id} no está activa o no existe.")

    if str(row["seller_id"]) != seller:
        raise ValueError("No eres el propietario de esta oferta.")

    item_id = row["item_id"]
    quantity = row["quantity"]

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        con.execute(
            "UPDATE market_listings SET status = 'cancelled' WHERE guild_id = ? AND id = ?",
            (gid, listing_id),
        )

        con.execute(
            """
            INSERT INTO user_inventory (guild_id, user_id, item_id, quantity, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, user_id, item_id) DO UPDATE SET
                quantity = quantity + excluded.quantity,
                updated_at = excluded.updated_at
            """,
            (gid, seller, item_id, quantity, now_ms),
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "listing_id": listing_id,
        "item_id": item_id,
        "quantity_returned": quantity,
    }


def buy_market_listing(
    con: sqlite3.Connection,
    guild_id: Any,
    buyer_id: Any,
    listing_id: int,
    buy_quantity: Optional[int] = None,
) -> dict[str, Any]:
    """Purchase items from a public marketplace listing with automatic tax deduction."""
    gid = validate_guild_context(guild_id)
    buyer = str(buyer_id)
    cfg = get_guild_config(con, gid)
    now_ms = int(time.time() * 1000)

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        con.row_factory = sqlite3.Row
        row = con.execute(
            "SELECT id, seller_id, item_id, COALESCE(quantity, qty, 0) AS quantity, COALESCE(price_per_unit, price, 0) AS price_per_unit, status FROM market_listings WHERE guild_id = ? AND id = ?",
            (gid, listing_id),
        ).fetchone()

        if not row or row["status"] != "active":
            raise ValueError(f"La oferta #{listing_id} ya no está disponible.")

        seller = str(row["seller_id"])
        if seller == buyer:
            raise SelfTransactionError("No puedes comprar tu propia oferta del mercado.")

        available_qty = row["quantity"]
        quantity_to_buy = available_qty if buy_quantity is None else int(buy_quantity)

        if quantity_to_buy <= 0:
            raise InvalidAmountError("La cantidad debe ser mayor que cero.")
        if quantity_to_buy > available_qty:
            raise InsufficientStockError(f"Solo hay {available_qty} unidades disponibles en esta oferta.")

        price_per_unit = row["price_per_unit"]
        item_id = row["item_id"]
        total_cost = price_per_unit * quantity_to_buy
        tax_amount = int(total_cost * cfg.market_tax_rate)
        net_seller = total_cost - tax_amount

        buyer_bal = get_balance(con, gid, buyer)
        if buyer_bal["wallet"] < total_cost:
            raise InsufficientFundsError(required=total_cost, available=buyer_bal["wallet"], currency=cfg.currency_name)

        # 1. Deduct funds from buyer
        modify_balance(
            con,
            gid,
            buyer,
            cash_delta=-total_cost,
            source="market_buy",
            reference_id=str(listing_id),
            update_stats=False,
            auto_commit=False,
        )

        # 2. Credit net funds to seller
        modify_balance(
            con,
            gid,
            seller,
            cash_delta=net_seller,
            source="market_sold",
            reference_id=str(listing_id),
            update_stats=True,
            auto_commit=False,
        )

        # 3. Deliver items to buyer
        con.execute(
            """
            INSERT INTO user_inventory (guild_id, user_id, item_id, quantity, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, user_id, item_id) DO UPDATE SET
                quantity = quantity + excluded.quantity,
                updated_at = excluded.updated_at
            """,
            (gid, buyer, item_id, quantity_to_buy, now_ms),
        )

        # 4. Atomic conditional update to prevent concurrent overselling
        remaining_qty = available_qty - quantity_to_buy
        new_status = 'sold' if remaining_qty == 0 else 'active'
        cur = con.execute(
            "UPDATE market_listings SET quantity = ?, qty = ?, status = ? WHERE guild_id = ? AND id = ? AND status = 'active' AND (quantity >= ? OR qty >= ?)",
            (remaining_qty, remaining_qty, new_status, gid, listing_id, quantity_to_buy, quantity_to_buy),
        )
        if cur.rowcount == 0:
            raise InsufficientStockError("La oferta fue modificada o agotada por otra transacción simultánea.")

        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "listing_id": listing_id,
        "guild_id": gid,
        "buyer_id": buyer,
        "seller_id": seller,
        "item_id": item_id,
        "quantity_bought": quantity_to_buy,
        "price_per_unit": price_per_unit,
        "total_cost": total_cost,
        "tax_amount": tax_amount,
        "net_seller": net_seller,
    }


def get_active_market_listings(
    con: sqlite3.Connection,
    guild_id: Any,
    item_id: Optional[str] = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Retrieve active market listings in a guild."""
    gid = validate_guild_context(guild_id)
    limit = max(1, min(50, int(limit)))

    con.row_factory = sqlite3.Row
    if item_id:
        rows = con.execute(
            """
            SELECT ml.id, ml.seller_id, ml.item_id,
                   COALESCE(ml.quantity, ml.qty, 0) AS quantity,
                   COALESCE(ml.price_per_unit, ml.price, 0) AS price_per_unit,
                   ml.created_at, s.name, s.emoji, s.category
            FROM market_listings ml
            LEFT JOIN shop_items s ON ml.guild_id = s.guild_id AND ml.item_id = s.item_id
            WHERE ml.guild_id = ? AND ml.status = 'active' AND ml.item_id = ?
            ORDER BY ml.price_per_unit ASC, ml.created_at DESC
            LIMIT ?
            """,
            (gid, item_id, limit),
        ).fetchall()
    else:
        rows = con.execute(
            """
            SELECT ml.id, ml.seller_id, ml.item_id,
                   COALESCE(ml.quantity, ml.qty, 0) AS quantity,
                   COALESCE(ml.price_per_unit, ml.price, 0) AS price_per_unit,
                   ml.created_at, s.name, s.emoji, s.category
            FROM market_listings ml
            LEFT JOIN shop_items s ON ml.guild_id = s.guild_id AND ml.item_id = s.item_id
            WHERE ml.guild_id = ? AND ml.status = 'active'
            ORDER BY ml.created_at DESC
            LIMIT ?
            """,
            (gid, limit),
        ).fetchall()

    return [
        {
            "id": r["id"],
            "seller_id": str(r["seller_id"]),
            "item_id": r["item_id"],
            "item_name": r["name"] or r["item_id"],
            "emoji": r["emoji"] or "📦",
            "quantity": r["quantity"],
            "price_per_unit": r["price_per_unit"],
            "created_at": r["created_at"],
        }
        for r in rows
    ]
get_market_listings = get_active_market_listings
