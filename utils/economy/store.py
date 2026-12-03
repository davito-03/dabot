"""utils/economy/store.py - Shop catalog, user inventory, purchases, sales, and consumables."""

from __future__ import annotations

import json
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
    InsufficientStockError,
    InvalidAmountError,
    ItemNotFoundError,
    UserJailedError,
)
from utils.economy.ledger import (
    get_balance,
    is_user_jailed,
    modify_balance,
)

DEFAULT_SHOP_ITEMS = [
    {
        "item_id": "candado",
        "name": "Candado de Seguridad",
        "description": "Protege tu cartera de un intento de robo. Se rompe tras defenderte.",
        "price": 400,
        "category": "defensa",
        "emoji": "🔒",
        "stock": -1,
        "max_per_user": 5,
        "daily_limit": -1,
        "is_consumable": 1,
        "effect_json": json.dumps({"type": "defense_rob"}),
    },
    {
        "item_id": "ganzua",
        "name": "Ganzúa Maestra",
        "description": "Aumenta la probabilidad de éxito de tus robos en un 25%.",
        "price": 450,
        "category": "herramienta",
        "emoji": "🗝️",
        "stock": -1,
        "max_per_user": 5,
        "daily_limit": -1,
        "is_consumable": 1,
        "effect_json": json.dumps({"type": "offense_rob"}),
    },
    {
        "item_id": "seguro",
        "name": "Seguro Jurídico",
        "description": "Paga la fianza automáticamente si fallas un crimen, evitando multas y cárcel.",
        "price": 500,
        "category": "proteccion",
        "emoji": "📋",
        "stock": -1,
        "max_per_user": 3,
        "daily_limit": -1,
        "is_consumable": 1,
        "effect_json": json.dumps({"type": "crime_bail"}),
    },
    {
        "item_id": "cafe",
        "name": "Café de Langosta",
        "description": "Te llena de energía y reinicia tu tiempo de espera para volver a trabajar.",
        "price": 150,
        "category": "consumible",
        "emoji": "☕",
        "stock": -1,
        "max_per_user": 10,
        "daily_limit": 5,
        "is_consumable": 1,
        "effect_json": json.dumps({"type": "reset_cooldown", "target": "last_work"}),
    },
    {
        "item_id": "amuleto",
        "name": "Amuleto de Coral",
        "description": "Atrae la buena fortuna para actividades del casino y la pesca.",
        "price": 600,
        "category": "suerte",
        "emoji": "🪸",
        "stock": -1,
        "max_per_user": 3,
        "daily_limit": -1,
        "is_consumable": 1,
        "effect_json": json.dumps({"type": "luck_boost"}),
    },
    {
        "item_id": "cana_pesca",
        "name": "Caña de Carbono",
        "description": "Imprescindible para salir a pescar en los arrecifes y bahías.",
        "price": 800,
        "category": "herramienta",
        "emoji": "🎣",
        "stock": -1,
        "max_per_user": 1,
        "daily_limit": -1,
        "is_consumable": 0,
        "effect_json": json.dumps({"type": "tool_fishing"}),
    },
    {
        "item_id": "cebo",
        "name": "Cebo Marino",
        "description": "Cebo fresco para atraer las mejores presas en la pesca.",
        "price": 50,
        "category": "consumible",
        "emoji": "🪱",
        "stock": -1,
        "max_per_user": 50,
        "daily_limit": 20,
        "is_consumable": 1,
        "effect_json": json.dumps({"type": "bait_fishing"}),
    },
    {
        "item_id": "trampa_marina",
        "name": "Nasa Langostera",
        "description": "Trampa tradicional para capturar langostas y mariscos del fondo oceánico.",
        "price": 350,
        "category": "herramienta",
        "emoji": "🕸️",
        "stock": -1,
        "max_per_user": 5,
        "daily_limit": -1,
        "is_consumable": 1,
        "effect_json": json.dumps({"type": "trap_harvest"}),
    },
]


def get_current_date_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def ensure_default_shop_items(con: sqlite3.Connection, guild_id: Any) -> None:
    """Seed default catalog into guild shop if table empty for this guild."""
    gid = validate_guild_context(guild_id)
    now_ms = int(time.time() * 1000)

    for item in DEFAULT_SHOP_ITEMS:
        con.execute(
            """
            INSERT OR IGNORE INTO shop_items (
                guild_id, item_id, name, description, price, category,
                emoji, stock, max_per_user, daily_limit, is_consumable,
                effect_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                gid,
                item["item_id"],
                item["name"],
                item["description"],
                item["price"],
                item["category"],
                item["emoji"],
                item["stock"],
                item["max_per_user"],
                item["daily_limit"],
                item["is_consumable"],
                item["effect_json"],
                now_ms,
            ),
        )
    con.commit()


def get_shop_items(con: sqlite3.Connection, guild_id: Any, category: Optional[str] = None) -> list[dict[str, Any]]:
    """Return all catalog items for guild."""
    gid = validate_guild_context(guild_id)
    ensure_default_shop_items(con, gid)

    con.row_factory = sqlite3.Row
    if category:
        rows = con.execute(
            """
            SELECT item_id, name, description, price, category, emoji,
                   role_id, stock, max_per_user, daily_limit, is_consumable, effect_json
            FROM shop_items
            WHERE guild_id = ? AND category = ?
            ORDER BY price ASC
            """,
            (gid, category),
        ).fetchall()
    else:
        rows = con.execute(
            """
            SELECT item_id, name, description, price, category, emoji,
                   role_id, stock, max_per_user, daily_limit, is_consumable, effect_json
            FROM shop_items
            WHERE guild_id = ?
            ORDER BY category ASC, price ASC
            """,
            (gid,),
        ).fetchall()

    return [dict(r) for r in rows]


def get_shop_item(con: sqlite3.Connection, guild_id: Any, item_id: str) -> dict[str, Any]:
    """Retrieve specific shop item or raise ItemNotFoundError."""
    gid = validate_guild_context(guild_id)
    ensure_default_shop_items(con, gid)

    con.row_factory = sqlite3.Row
    row = con.execute(
        """
        SELECT item_id, name, description, price, category, emoji,
               role_id, stock, max_per_user, daily_limit, is_consumable, effect_json
        FROM shop_items
        WHERE guild_id = ? AND item_id = ?
        """,
        (gid, item_id),
    ).fetchone()

    if not row:
        raise ItemNotFoundError(item_id)
    return dict(row)


def add_shop_item(
    con: sqlite3.Connection,
    guild_id: Any,
    item_id: str,
    name: str,
    price: int,
    description: str = "",
    category: str = "general",
    emoji: str = "📦",
    role_id: Optional[str] = None,
    stock: int = -1,
    max_per_user: int = -1,
    daily_limit: int = -1,
    is_consumable: bool = True,
    effect_json: str = "{}",
) -> dict[str, Any]:
    """Add or overwrite a custom item in the guild shop."""
    gid = validate_guild_context(guild_id)
    now_ms = int(time.time() * 1000)

    con.execute(
        """
        INSERT INTO shop_items (
            guild_id, item_id, name, description, price, category,
            emoji, role_id, stock, max_per_user, daily_limit,
            is_consumable, effect_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(guild_id, item_id) DO UPDATE SET
            name = excluded.name,
            description = excluded.description,
            price = excluded.price,
            category = excluded.category,
            emoji = excluded.emoji,
            role_id = excluded.role_id,
            stock = excluded.stock,
            max_per_user = excluded.max_per_user,
            daily_limit = excluded.daily_limit,
            is_consumable = excluded.is_consumable,
            effect_json = excluded.effect_json
        """,
        (
            gid,
            item_id,
            name,
            description,
            price,
            category,
            emoji,
            role_id,
            stock,
            max_per_user,
            daily_limit,
            1 if is_consumable else 0,
            effect_json,
            now_ms,
        ),
    )
    con.commit()
    return get_shop_item(con, gid, item_id)


def remove_shop_item(con: sqlite3.Connection, guild_id: Any, item_id: str) -> bool:
    """Remove item from guild catalog."""
    gid = validate_guild_context(guild_id)
    cur = con.execute(
        "DELETE FROM shop_items WHERE guild_id = ? AND item_id = ?",
        (gid, item_id),
    )
    con.commit()
    return cur.rowcount > 0


def sync_inventory_to_json(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> None:
    """Sync relational user_inventory rows into economy.inventory JSON column."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    rows = con.execute(
        "SELECT item_id, quantity FROM user_inventory WHERE guild_id = ? AND user_id = ? AND quantity > 0",
        (gid, uid),
    ).fetchall()
    inv_dict = {r[0]: r[1] for r in rows}
    con.execute(
        "UPDATE economy SET inventory = ? WHERE guild_id = ? AND user_id = ?",
        (json.dumps(inv_dict), gid, uid),
    )


def sync_inventory_from_json(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> None:
    """If user_inventory is empty but economy.inventory has items, import them."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    count_row = con.execute(
        "SELECT COUNT(*) FROM user_inventory WHERE guild_id = ? AND user_id = ? AND quantity > 0",
        (gid, uid),
    ).fetchone()
    count = count_row[0] if count_row else 0
    if count == 0:
        row = con.execute("SELECT inventory FROM economy WHERE guild_id = ? AND user_id = ?", (gid, uid)).fetchone()
        if row and row[0]:
            try:
                data = json.loads(row[0])
                if isinstance(data, dict):
                    now_ms = int(time.time() * 1000)
                    for k, v in data.items():
                        if int(v) > 0:
                            con.execute(
                                """
                                INSERT INTO user_inventory (guild_id, user_id, item_id, quantity, updated_at)
                                VALUES (?, ?, ?, ?, ?)
                                ON CONFLICT(guild_id, user_id, item_id) DO UPDATE SET quantity = excluded.quantity
                                """,
                                (gid, uid, str(k), int(v), now_ms),
                            )
            except Exception:
                pass


def get_user_inventory(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> list[dict[str, Any]]:
    """Return list of inventory items owned by user in guild."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    ensure_default_shop_items(con, gid)
    sync_inventory_from_json(con, gid, uid)

    con.row_factory = sqlite3.Row
    rows = con.execute(
        """
        SELECT ui.item_id, ui.quantity, s.name, s.emoji, s.category, s.description, s.is_consumable, s.price
        FROM user_inventory ui
        LEFT JOIN shop_items s ON ui.guild_id = s.guild_id AND ui.item_id = s.item_id
        WHERE ui.guild_id = ? AND ui.user_id = ? AND ui.quantity > 0
        ORDER BY s.category ASC, s.name ASC
        """,
        (gid, uid),
    ).fetchall()

    return [
        {
            "item_id": r["item_id"],
            "quantity": r["quantity"],
            "name": r["name"] or r["item_id"],
            "emoji": r["emoji"] or "📦",
            "category": r["category"] or "general",
            "description": r["description"] or "",
            "is_consumable": bool(r["is_consumable"]),
            "price": r["price"] or 0,
        }
        for r in rows
    ]


def buy_item(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    item_id: str,
    quantity: int = 1,
) -> dict[str, Any]:
    """Atomically purchase items from shop, checking stock, funds, and limits."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)

    if quantity <= 0:
        raise InvalidAmountError("La cantidad debe ser mayor que cero.")

    jailed, rem = is_user_jailed(con, gid, uid)
    if jailed:
        raise UserJailedError(rem)

    item = get_shop_item(con, gid, item_id)
    cfg = get_guild_config(con, gid)
    now_ms = int(time.time() * 1000)
    date_key = get_current_date_key()

    # 1. Check stock
    if item["stock"] != -1 and item["stock"] < quantity:
        raise InsufficientStockError(f"Solo quedan {item['stock']} unidades de {item['name']}.")

    # 2. Check daily purchase limit
    if item["daily_limit"] != -1:
        row = con.execute(
            """
            SELECT COALESCE(count, amount, 0) FROM item_daily_purchases
            WHERE guild_id = ? AND user_id = ? AND item_id = ? AND date_key = ?
            """,
            (gid, uid, item_id, date_key),
        ).fetchone()
        current_purchases = row[0] if row else 0
        if current_purchases + quantity > item["daily_limit"]:
            allowed = max(0, item["daily_limit"] - current_purchases)
            raise InsufficientStockError(
                f"Límite diario alcanzado para {item['name']}. Puedes comprar hasta {allowed} más hoy."
            )

    # 3. Check user inventory maximum cap
    if item["max_per_user"] != -1:
        inv_row = con.execute(
            "SELECT quantity FROM user_inventory WHERE guild_id = ? AND user_id = ? AND item_id = ?",
            (gid, uid, item_id),
        ).fetchone()
        current_owned = inv_row[0] if inv_row else 0
        if current_owned + quantity > item["max_per_user"]:
            allowed = max(0, item["max_per_user"] - current_owned)
            raise InsufficientStockError(
                f"Capacidad máxima alcanzada ({item['max_per_user']}). Solo puedes comprar {allowed} más."
            )

    # 4. Total cost & balance check
    total_cost = item["price"] * quantity
    bal = get_balance(con, gid, uid)
    if bal["wallet"] < total_cost:
        raise InsufficientFundsError(required=total_cost, available=bal["wallet"], currency=cfg.currency_name)

    # 5. Atomic execution
    if not getattr(con, "in_transaction", False):
        con.execute("BEGIN IMMEDIATE")
    try:
        # Atomic stock decrement if finite
        if item["stock"] != -1:
            cur = con.execute(
                "UPDATE shop_items SET stock = stock - ? WHERE guild_id = ? AND item_id = ? AND stock >= ?",
                (quantity, gid, item_id, quantity),
            )
            if cur.rowcount == 0:
                raise InsufficientStockError(f"Stock insuficiente para {item['name']}.")

        # Deduct wallet with auto_commit=False
        modify_balance(
            con,
            gid,
            uid,
            cash_delta=-total_cost,
            source="shop_buy",
            reference_id=item_id,
            update_stats=False,
            auto_commit=False,
        )

        # Update daily purchase tracking
        con.execute(
            """
            INSERT INTO item_daily_purchases (guild_id, user_id, item_id, date_key, count, amount, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, user_id, item_id, date_key) DO UPDATE SET
                count = count + excluded.count,
                amount = amount + excluded.amount,
                updated_at = excluded.updated_at
            """,
            (gid, uid, item_id, date_key, quantity, quantity, now_ms),
        )

        # Credit user inventory
        con.execute(
            """
            INSERT INTO user_inventory (guild_id, user_id, item_id, quantity, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, user_id, item_id) DO UPDATE SET
                quantity = quantity + excluded.quantity,
                updated_at = excluded.updated_at
            """,
            (gid, uid, item_id, quantity, now_ms),
        )

        # Sync to legacy JSON representation
        sync_inventory_to_json(con, gid, uid)

        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "guild_id": gid,
        "user_id": uid,
        "item_id": item_id,
        "item_name": item["name"],
        "emoji": item["emoji"],
        "quantity": quantity,
        "total_cost": total_cost,
    }


def sell_item(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    item_id: str,
    quantity: int = 1,
) -> dict[str, Any]:
    """Sell items from inventory back to the system (50% value)."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)

    if quantity <= 0:
        raise InvalidAmountError("La cantidad debe ser mayor que cero.")

    item = get_shop_item(con, gid, item_id)
    now_ms = int(time.time() * 1000)
    sell_price_per_unit = max(1, item["price"] // 2)
    total_earned = sell_price_per_unit * quantity

    if not getattr(con, "in_transaction", False):
        con.execute("BEGIN IMMEDIATE")
    try:
        cur = con.execute(
            "UPDATE user_inventory SET quantity = quantity - ?, updated_at = ? WHERE guild_id = ? AND user_id = ? AND item_id = ? AND quantity >= ?",
            (quantity, now_ms, gid, uid, item_id, quantity),
        )
        if cur.rowcount == 0:
            raise InsufficientStockError(f"No tienes suficientes unidades de {item['name']}.")

        con.execute(
            "DELETE FROM user_inventory WHERE guild_id = ? AND user_id = ? AND item_id = ? AND quantity <= 0",
            (gid, uid, item_id),
        )

        modify_balance(
            con,
            gid,
            uid,
            cash_delta=total_earned,
            source="shop_sell",
            reference_id=item_id,
            update_stats=True,
            auto_commit=False,
        )

        sync_inventory_to_json(con, gid, uid)
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "guild_id": gid,
        "user_id": uid,
        "item_id": item_id,
        "item_name": item["name"],
        "emoji": item["emoji"],
        "quantity": quantity,
        "unit_sell_price": sell_price_per_unit,
        "total_earned": total_earned,
    }


def use_item(con: sqlite3.Connection, guild_id: Any, user_id: Any, item_id: str) -> dict[str, Any]:
    """Consume an item from inventory and activate its effect."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)

    item = get_shop_item(con, gid, item_id)
    if not item["is_consumable"]:
        raise ValueError(f"{item['name']} es un artículo permanente o equipable, no consumible.")

    if not getattr(con, "in_transaction", False):
        con.execute("BEGIN IMMEDIATE")
    try:
        cur = con.execute(
            "UPDATE user_inventory SET quantity = quantity - 1, updated_at = ? WHERE guild_id = ? AND user_id = ? AND item_id = ? AND quantity >= 1",
            (int(time.time() * 1000), gid, uid, item_id),
        )
        if cur.rowcount == 0:
            raise InsufficientStockError(f"No tienes ningún {item['name']} en tu inventario.")

        con.execute(
            "DELETE FROM user_inventory WHERE guild_id = ? AND user_id = ? AND item_id = ? AND quantity <= 0",
            (gid, uid, item_id),
        )

        # Process effect
        effect = {}
        try:
            effect = json.loads(item["effect_json"])
        except Exception:
            pass

        effect_type = effect.get("type", "generic")
        message = f"Has utilizado **{item['name']}** {item['emoji']}."

        allowed_targets = {"last_work", "last_crime", "last_rob", "last_fish", "last_beg"}
        if effect_type == "reset_cooldown":
            target_col = effect.get("target", "last_work")
            if target_col in allowed_targets:
                con.execute(f"UPDATE economy SET {target_col} = 0 WHERE guild_id = ? AND user_id = ?", (gid, uid))
            message = f"☕ ¡Te has tomado un {item['name']}! Tu tiempo de espera de trabajo se ha restablecido a cero."

        sync_inventory_to_json(con, gid, uid)
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "guild_id": gid,
        "user_id": uid,
        "item_id": item_id,
        "item_name": item["name"],
        "effect_type": effect_type,
        "message": message,
    }


def give_user_item(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    item_id: str,
    quantity: int = 1,
) -> dict[str, Any]:
    """Grant items directly to a user's inventory (reward, quest, drop)."""
    from utils.economy.ledger import ensure_account

    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    if quantity <= 0:
        return {}
    now_ms = int(time.time() * 1000)
    ensure_account(con, gid, uid, now_ms=now_ms)
    if not getattr(con, "in_transaction", False):
        con.execute("BEGIN IMMEDIATE")
    try:
        con.execute(
            """
            INSERT INTO user_inventory (guild_id, user_id, item_id, quantity, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, user_id, item_id) DO UPDATE SET
                quantity = quantity + excluded.quantity,
                updated_at = excluded.updated_at
            """,
            (gid, uid, item_id, quantity, now_ms),
        )
        sync_inventory_to_json(con, gid, uid)
        con.commit()
    except Exception:
        con.rollback()
        raise
    return get_inventory_map(con, gid, uid)


def get_inventory_map(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> dict[str, int]:
    """Return `{item_id: quantity}` without seeding default shop catalog items."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)

    try:
        rel_rows = con.execute(
            "SELECT item_id, quantity FROM user_inventory WHERE guild_id = ? AND user_id = ? AND quantity > 0",
            (gid, uid),
        ).fetchall()
        if rel_rows:
            return {r[0]: int(r[1]) for r in rel_rows}
    except Exception:
        pass

    row = con.execute(
        "SELECT inventory FROM economy WHERE guild_id = ? AND user_id = ?",
        (gid, uid),
    ).fetchone()
    if not row or not row[0]:
        return {}
    try:
        data = json.loads(row[0])
        if isinstance(data, dict):
            return {str(k): int(v) for k, v in data.items() if int(v) > 0}
        if isinstance(data, list):
            res: dict[str, int] = {}
            for item in data:
                iid = item.get("id") or item.get("item_id")
                qty = item.get("qty") or item.get("quantity", 1)
                if iid and int(qty) > 0:
                    res[str(iid)] = res.get(str(iid), 0) + int(qty)
            return res
    except Exception:
        return {}
    return {}


def take_user_item(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    item_id: str,
    quantity: int = 1,
) -> bool:
    """Deduct item(s) atomically from relational & JSON inventory."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    if quantity <= 0:
        raise InvalidAmountError("La cantidad debe ser mayor que cero.")

    sync_inventory_from_json(con, gid, uid)
    inv = get_inventory_map(con, gid, uid)
    if inv.get(item_id, 0) < quantity:
        return False

    now_ms = int(time.time() * 1000)
    if not getattr(con, "in_transaction", False):
        con.execute("BEGIN IMMEDIATE")
    try:
        cur = con.execute(
            """UPDATE user_inventory SET quantity = quantity - ?, updated_at = ?
               WHERE guild_id = ? AND user_id = ? AND item_id = ? AND quantity >= ?""",
            (quantity, now_ms, gid, uid, item_id, quantity),
        )
        if cur.rowcount == 0:
            con.rollback()
            return False
        con.execute(
            "DELETE FROM user_inventory WHERE guild_id = ? AND user_id = ? AND item_id = ? AND quantity <= 0",
            (gid, uid, item_id),
        )
        sync_inventory_to_json(con, gid, uid)
        con.commit()
    except Exception:
        con.rollback()
        raise
    return True


def get_shop_catalog_merged(
    con: sqlite3.Connection,
    guild_id: Any,
    include_hidden: bool = False,
) -> list[dict[str, Any]]:
    """Return guild shop items merged with `shop_overrides` without auto-seeding defaults."""
    gid = validate_guild_context(guild_id)
    items_rows = con.execute(
        """SELECT item_id, name, price, description, type, role_id, unique_own
           FROM shop_items WHERE guild_id = ?""",
        (gid,),
    ).fetchall()
    overrides_rows = con.execute(
        "SELECT item_id, price, hidden FROM shop_overrides WHERE guild_id = ?",
        (gid,),
    ).fetchall()
    overrides = {r[0]: {"price": r[1], "hidden": bool(r[2])} for r in overrides_rows}

    catalog = []
    for r in items_rows:
        item_id = r[0]
        ov = overrides.get(item_id)
        is_hidden = ov["hidden"] if ov else False
        if is_hidden and not include_hidden:
            continue
        price = ov["price"] if (ov and ov["price"] is not None) else r[2]
        catalog.append({
            "item_id": item_id,
            "name": r[1],
            "price": price,
            "description": r[3] or "",
            "type": r[4] or "item",
            "role_id": r[5],
            "unique_own": bool(r[6]),
            "hidden": is_hidden,
        })
    return catalog


def buy_item_merged(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    item_id: str,
    quantity: int = 1,
) -> dict[str, Any]:
    """Purchase shop item from merged catalog (`shop_items` + `shop_overrides`)."""
    if quantity <= 0:
        raise InvalidAmountError("Quantity must be positive")
    gid = validate_guild_context(guild_id)
    uid = str(user_id)

    catalog = get_shop_catalog_merged(con, gid, include_hidden=True)
    item = next((i for i in catalog if i["item_id"] == item_id), None)
    if not item:
        raise ItemNotFoundError(item_id)

    total_cost = int(item["price"]) * quantity
    now_ms = int(time.time() * 1000)
    date_key = get_current_date_key()

    if not getattr(con, "in_transaction", False):
        con.execute("BEGIN IMMEDIATE")
    try:
        modify_balance(
            con,
            gid,
            uid,
            cash_delta=-total_cost,
            bank_delta=0,
            source=f"shop_buy:{item_id}x{quantity}",
            allow_negative=False,
            check_jail=False,
            auto_commit=False,
        )
        con.execute(
            """INSERT INTO user_inventory (guild_id, user_id, item_id, quantity, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(guild_id, user_id, item_id) DO UPDATE SET
                   quantity = quantity + excluded.quantity,
                   updated_at = excluded.updated_at""",
            (gid, uid, item_id, quantity, now_ms),
        )
        sync_inventory_to_json(con, gid, uid)
        con.execute(
            """INSERT INTO item_daily_purchases (guild_id, user_id, item_id, date_key, count, amount, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(guild_id, user_id, item_id, date_key) DO UPDATE SET
                   count = count + excluded.count,
                   amount = amount + excluded.amount,
                   updated_at = excluded.updated_at""",
            (gid, uid, item_id, date_key, quantity, quantity, now_ms),
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "success": True,
        "item_id": item_id,
        "quantity": quantity,
        "total_cost": total_cost,
        "inventory": get_inventory_map(con, gid, uid),
    }


def sell_item_merged(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    item_id: str,
    quantity: int = 1,
) -> dict[str, Any]:
    """Sell owned item at 50% of merged catalog price."""
    if quantity <= 0:
        raise InvalidAmountError("Quantity must be positive")
    gid = validate_guild_context(guild_id)
    uid = str(user_id)

    if not take_user_item(con, gid, uid, item_id, quantity):
        raise InsufficientFundsError(f"User does not have {quantity}x '{item_id}' to sell")

    catalog = get_shop_catalog_merged(con, gid, include_hidden=True)
    item = next((i for i in catalog if i["item_id"] == item_id), None)
    price = int(item["price"]) if item else 100
    total_revenue = max(1, int(price * 0.5)) * quantity

    new_bal = modify_balance(
        con,
        gid,
        uid,
        cash_delta=total_revenue,
        bank_delta=0,
        source=f"shop_sell:{item_id}x{quantity}",
        allow_negative=False,
        check_jail=False,
    )
    return {
        "success": True,
        "item_id": item_id,
        "quantity": quantity,
        "revenue": total_revenue,
        "wallet": new_bal["wallet"],
    }


get_store_catalog = get_shop_items

