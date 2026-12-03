"""utils/economy/properties.py - Real estate, housing, passive rent collection, and crypto mining rigs."""

from __future__ import annotations

import sqlite3
import time
from typing import Any

from utils.economy.config import (
    get_guild_config,
    validate_guild_context,
)
from utils.economy.errors import (
    InsufficientFundsError,
)
from utils.economy.ledger import (
    get_balance,
    modify_balance,
)

PROPERTY_CATALOG = {
    "estudio": {
        "name": "Acua-Estudio del Muelle",
        "description": "Estudio acogedor en el muelle pesquero. Ideal para empezar a generar rentas.",
        "base_cost": 5000,
        "base_yield_hour": 35,
        "max_level": 5,
        "emoji": "🏠",
    },
    "arrecife": {
        "name": "Arrecife Coralino",
        "description": "Bungalow privado sobre pilotes en el arrecife con vistas al océano.",
        "base_cost": 25000,
        "base_yield_hour": 190,
        "max_level": 5,
        "emoji": "🏝️",
    },
    "villa": {
        "name": "Villa Langostera",
        "description": "Residencia de lujo con muelle privado y piscina marina climatizada.",
        "base_cost": 100000,
        "base_yield_hour": 900,
        "max_level": 5,
        "emoji": "🏡",
    },
    "mansion": {
        "name": "Mansión de la Bahía",
        "description": "Mansión señorial con helipuerto y vistas panorámicas a toda la costa.",
        "base_cost": 500000,
        "base_yield_hour": 5000,
        "max_level": 5,
        "emoji": "🏰",
    },
    "rascacielos": {
        "name": "Rascacielos Dabot",
        "description": "Torre corporativa de negocios de 40 plantas en el centro financiero.",
        "base_cost": 2500000,
        "base_yield_hour": 28000,
        "max_level": 5,
        "emoji": "🏙️",
    },
}

MINER_CATALOG = {
    "antminer_s1": {
        "name": "Minero Básico S1",
        "description": "Equipo de minería de bajo consumo para procesar transacciones del arrecife.",
        "cost": 3000,
        "hashrate": 20,
        "yield_hour": 25,
        "emoji": "📟",
    },
    "gpu_rig_rtx": {
        "name": "Rig GPU Cuádruple",
        "description": "Plataforma de tarjetas gráficas refrigeradas por líquido con gran potencia.",
        "cost": 15000,
        "hashrate": 110,
        "yield_hour": 140,
        "emoji": "🖥️",
    },
    "asic_abyssal": {
        "name": "Granja ASIC Abisal",
        "description": "Instalación industrial submarina diseñada para minería cuántica masiva.",
        "cost": 75000,
        "hashrate": 650,
        "yield_hour": 800,
        "emoji": "⚡",
    },
}


def get_property_catalog() -> dict[str, dict[str, Any]]:
    return PROPERTY_CATALOG


def get_miner_catalog() -> dict[str, dict[str, Any]]:
    return MINER_CATALOG


def get_user_properties(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> list[dict[str, Any]]:
    """Return all properties owned by user in guild with pending rent calculations."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    now_ms = int(time.time() * 1000)

    con.row_factory = sqlite3.Row
    rows = con.execute(
        """
        SELECT property_type, level, last_collection_at, total_collected, purchased_at
        FROM properties
        WHERE guild_id = ? AND user_id = ?
        ORDER BY level DESC
        """,
        (gid, uid),
    ).fetchall()

    results = []
    for r in rows:
        ptype = r["property_type"]
        pdef = PROPERTY_CATALOG.get(ptype)
        if not pdef:
            continue

        level = r["level"]
        elapsed_hours = (now_ms - r["last_collection_at"]) / (1000.0 * 3600.0)
        capped_hours = min(48.0, elapsed_hours)  # Cap accumulation at 48 hours
        hourly_yield = int(pdef["base_yield_hour"] * (1.0 + 0.40 * (level - 1)))
        pending_rent = int(hourly_yield * capped_hours)

        upgrade_cost = int(pdef["base_cost"] * (level + 1) * 0.70) if level < pdef["max_level"] else 0

        results.append({
            "property_type": ptype,
            "name": pdef["name"],
            "emoji": pdef["emoji"],
            "description": pdef["description"],
            "level": level,
            "max_level": pdef["max_level"],
            "hourly_yield": hourly_yield,
            "pending_rent": pending_rent,
            "total_collected": r["total_collected"],
            "upgrade_cost": upgrade_cost,
            "purchased_at": r["purchased_at"],
        })

    return results


def buy_property(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    property_type: str,
) -> dict[str, Any]:
    """Buy a property level 1 if user has sufficient wallet funds."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    cfg = get_guild_config(con, gid)

    pdef = PROPERTY_CATALOG.get(property_type)
    if not pdef:
        raise ValueError(f"El tipo de propiedad '{property_type}' no existe.")

    row = con.execute(
        "SELECT level FROM properties WHERE guild_id = ? AND user_id = ? AND property_type = ?",
        (gid, uid, property_type),
    ).fetchone()
    if row:
        raise ValueError(f"Ya eres propietario de {pdef['name']}. Usa '/propiedad mejorar' para subir su nivel.")

    cost = pdef["base_cost"]
    bal = get_balance(con, gid, uid)
    if bal["wallet"] < cost:
        raise InsufficientFundsError(required=cost, available=bal["wallet"], currency=cfg.currency_name)

    now_ms = int(time.time() * 1000)
    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        modify_balance(
            con,
            gid,
            uid,
            cash_delta=-cost,
            source="property_buy",
            reference_id=property_type,
            update_stats=False,
            auto_commit=False,
        )
        con.execute(
            """
            INSERT INTO properties (
                guild_id, user_id, property_id, property_type, level,
                last_collect, last_collection_at, total_collected, purchased_at
            )
            VALUES (?, ?, ?, ?, 1, ?, ?, 0, ?)
            """,
            (gid, uid, property_type, property_type, now_ms, now_ms, now_ms),
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "guild_id": gid,
        "user_id": uid,
        "property_id": property_type,
        "property_type": property_type,
        "name": pdef["name"],
        "cost": cost,
        "level": 1,
    }


def upgrade_property(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    property_type: str,
) -> dict[str, Any]:
    """Upgrade an existing property to the next tier."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    cfg = get_guild_config(con, gid)

    pdef = PROPERTY_CATALOG.get(property_type)
    if not pdef:
        raise ValueError(f"Tipo de propiedad '{property_type}' no reconocido.")

    row = con.execute(
        "SELECT level FROM properties WHERE guild_id = ? AND user_id = ? AND property_type = ?",
        (gid, uid, property_type),
    ).fetchone()
    if not row:
        raise ValueError(f"No tienes en propiedad {pdef['name']}. Adquiérela primero con '/propiedad comprar'.")

    current_level = row[0]
    if current_level >= pdef["max_level"]:
        raise ValueError(f"{pdef['name']} ya se encuentra en su nivel máximo ({pdef['max_level']}).")

    next_level = current_level + 1
    upgrade_cost = int(pdef["base_cost"] * next_level * 0.70)

    bal = get_balance(con, gid, uid)
    if bal["wallet"] < upgrade_cost:
        raise InsufficientFundsError(required=upgrade_cost, available=bal["wallet"], currency=cfg.currency_name)

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        modify_balance(con, gid, uid, cash_delta=-upgrade_cost, source="property_upgrade", reference_id=property_type, update_stats=False)
        con.execute(
            "UPDATE properties SET level = ? WHERE guild_id = ? AND user_id = ? AND property_type = ?",
            (next_level, gid, uid, property_type),
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "guild_id": gid,
        "user_id": uid,
        "property_type": property_type,
        "name": pdef["name"],
        "cost": upgrade_cost,
        "new_level": next_level,
    }


def sell_property(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    property_type: str,
) -> dict[str, Any]:
    """Sell property for 50% refund of base and upgrade costs."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)

    pdef = PROPERTY_CATALOG.get(property_type)
    if not pdef:
        raise ValueError(f"Tipo de propiedad '{property_type}' desconocido.")

    row = con.execute(
        "SELECT level FROM properties WHERE guild_id = ? AND user_id = ? AND property_type = ?",
        (gid, uid, property_type),
    ).fetchone()
    if not row:
        raise ValueError(f"No eres dueño de {pdef['name']}.")

    level = row[0]
    total_invested = pdef["base_cost"]
    for l in range(2, level + 1):
        total_invested += int(pdef["base_cost"] * l * 0.70)

    refund = total_invested // 2

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        con.execute(
            "DELETE FROM properties WHERE guild_id = ? AND user_id = ? AND property_type = ?",
            (gid, uid, property_type),
        )
        modify_balance(con, gid, uid, cash_delta=refund, source="property_sell", reference_id=property_type, update_stats=True)
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "guild_id": gid,
        "user_id": uid,
        "property_type": property_type,
        "name": pdef["name"],
        "refund": refund,
    }


def collect_property_rent(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> dict[str, Any]:
    """Collect accumulated rent from all owned properties."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    now_ms = int(time.time() * 1000)

    props = get_user_properties(con, gid, uid)
    if not props:
        raise ValueError("No posees ninguna propiedad inmobiliaria de la que cobrar alquileres.")

    total_rent = sum(p["pending_rent"] for p in props)
    if total_rent <= 0:
        return {
            "total_collected": 0,
            "rent_collected": 0,
            "properties_count": len(props),
            "message": "Aún no ha pasado suficiente tiempo para cobrar rentas (mínimo unos minutos).",
        }

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        con.execute(
            """
            UPDATE properties
            SET last_collection_at = ?,
                total_collected = total_collected + ?
            WHERE guild_id = ? AND user_id = ?
            """,
            (now_ms, total_rent, gid, uid),
        )
        modify_balance(con, gid, uid, bank_delta=total_rent, source="property_rent", update_stats=True)
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "total_collected": total_rent,
        "rent_collected": total_rent,
        "properties_count": len(props),
        "message": f"Se han ingresado {total_rent:,} en tu cuenta bancaria procedentes de tus alquileres.",
    }


def get_user_miners(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> list[dict[str, Any]]:
    """Return user crypto miners with accumulated yields."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    now_ms = int(time.time() * 1000)

    con.row_factory = sqlite3.Row
    rows = con.execute(
        """
        SELECT miner_type, hashrate, overclock_level, durability, last_payout_at, purchased_at
        FROM crypto_miners
        WHERE guild_id = ? AND user_id = ?
        """,
        (gid, uid),
    ).fetchall()

    res = []
    for r in rows:
        mdef = MINER_CATALOG.get(r["miner_type"])
        if not mdef:
            continue
        elapsed_hours = (now_ms - r["last_payout_at"]) / (1000.0 * 3600.0)
        capped_hours = min(24.0, elapsed_hours)
        pending = int(mdef["yield_hour"] * (1.0 + 0.15 * r["overclock_level"]) * capped_hours)
        res.append({
            "miner_type": r["miner_type"],
            "name": mdef["name"],
            "emoji": mdef["emoji"],
            "hashrate": r["hashrate"],
            "overclock": r["overclock_level"],
            "durability": r["durability"],
            "pending_yield": pending,
        })
    return res


def buy_miner(con: sqlite3.Connection, guild_id: Any, user_id: Any, miner_type: str) -> dict[str, Any]:
    """Purchase a crypto miner rig."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    cfg = get_guild_config(con, gid)

    mdef = MINER_CATALOG.get(miner_type)
    if not mdef:
        raise ValueError(f"Tipo de minero '{miner_type}' desconocido.")

    cost = mdef["cost"]
    bal = get_balance(con, gid, uid)
    if bal["wallet"] < cost:
        raise InsufficientFundsError(required=cost, available=bal["wallet"], currency=cfg.currency_name)

    now_ms = int(time.time() * 1000)
    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        modify_balance(con, gid, uid, cash_delta=-cost, source="miner_buy", reference_id=miner_type, update_stats=False)
        con.execute(
            """
            INSERT INTO crypto_miners (guild_id, user_id, miner_type, hashrate, overclock_level, durability, last_payout_at, purchased_at)
            VALUES (?, ?, ?, ?, 0, 100, ?, ?)
            ON CONFLICT(guild_id, user_id, miner_type) DO UPDATE SET
                hashrate = hashrate + excluded.hashrate,
                durability = 100,
                last_payout_at = excluded.last_payout_at
            """,
            (gid, uid, miner_type, mdef["hashrate"], now_ms, now_ms),
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "guild_id": gid,
        "user_id": uid,
        "miner_type": miner_type,
        "name": mdef["name"],
        "cost": cost,
    }


def claim_miner_revenue(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> dict[str, Any]:
    """Claim mining rewards from all rigs."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    now_ms = int(time.time() * 1000)

    miners = get_user_miners(con, gid, uid)
    if not miners:
        raise ValueError("No posees ningún equipo de minería.")

    total_revenue = sum(m["pending_yield"] for m in miners)
    if total_revenue <= 0:
        return {"total_claimed": 0, "yield_claimed": 0, "message": "Tus mineros aún están computando bloques. Vuelve más tarde."}

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        con.execute(
            "UPDATE crypto_miners SET last_payout_at = ? WHERE guild_id = ? AND user_id = ?",
            (now_ms, gid, uid),
        )
        modify_balance(con, gid, uid, bank_delta=total_revenue, source="mining_revenue", update_stats=True)
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "total_collected": total_revenue,
        "yield_claimed": total_revenue,
        "miners_count": len(miners),
        "message": f"Has ingresado {total_revenue:,} procedentes de tus rigs de minería.",
    }


def get_or_create_miner_rig(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> dict[str, Any]:
    """Fetch or initialize legacy single-rig crypto miner record."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    now_ms = int(time.time() * 1000)

    row = con.execute(
        """SELECT rig_tier, target_asset, last_claim, overclock_until, total_mined, created_at
           FROM crypto_miners WHERE guild_id = ? AND user_id = ?""",
        (gid, uid),
    ).fetchone()
    if not row:
        con.execute(
            """INSERT INTO crypto_miners
               (guild_id, user_id, rig_tier, target_asset, last_claim, overclock_until, total_mined, created_at)
               VALUES (?, ?, 1, 'nexocoin', ?, 0, 0, ?)""",
            (gid, uid, now_ms, now_ms),
        )
        con.commit()
        return {
            "rig_tier": 1,
            "target_asset": "nexocoin",
            "last_claim": now_ms,
            "overclock_until": 0,
            "total_mined": 0.0,
            "created_at": now_ms,
        }
    return {
        "rig_tier": row[0],
        "target_asset": row[1],
        "last_claim": row[2],
        "overclock_until": row[3],
        "total_mined": row[4],
        "created_at": row[5],
    }


def upgrade_miner_rig(
    con: sqlite3.Connection, guild_id: Any, user_id: Any, cost: int, new_tier: int
) -> dict[str, Any]:
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    if cost > 0:
        modify_balance(
            con, gid, uid, cash_delta=-cost, bank_delta=0,
            source=f"miner_upgrade:tier_{new_tier}", allow_negative=False, check_jail=False, auto_commit=False,
        )
    con.execute(
        "UPDATE crypto_miners SET rig_tier = ? WHERE guild_id = ? AND user_id = ?",
        (new_tier, gid, uid),
    )
    con.commit()
    return get_or_create_miner_rig(con, gid, uid)


def claim_mining_rewards(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> dict[str, Any]:
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    now_ms = int(time.time() * 1000)

    miner = get_or_create_miner_rig(con, gid, uid)
    elapsed_hours = max(0.0, (now_ms - int(miner["last_claim"])) / 3600000.0)
    mined_amount = round(elapsed_hours * int(miner["rig_tier"]) * 10.0, 2)

    con.execute(
        """UPDATE crypto_miners SET last_claim = ?, total_mined = total_mined + ?
           WHERE guild_id = ? AND user_id = ?""",
        (now_ms, mined_amount, gid, uid),
    )
    con.commit()
    return {
        "mined_amount": mined_amount,
        "target_asset": miner["target_asset"],
        "elapsed_hours": elapsed_hours,
    }
