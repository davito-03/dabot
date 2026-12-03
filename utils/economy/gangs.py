"""utils/economy/gangs.py - Gangs, organizations, shared bank vault, territories, and audit logging."""

from __future__ import annotations

import re
import sqlite3
import time
from typing import Any, Optional

from utils.economy.config import (
    get_guild_config,
    validate_guild_context,
)
from utils.economy.errors import (
    GangNotFoundError,
    InsufficientFundsError,
    InvalidAmountError,
)
from utils.economy.ledger import (
    get_balance,
    modify_balance,
)

GANG_CREATION_FEE = 10000

GANG_UPGRADES_CATALOG = {
    "boveda": {
        "name": "Bóveda Acorazada",
        "description": "Incrementa la capacidad máxima y seguridad de los fondos de la banda.",
        "cost_multiplier": 8000,
        "max_level": 5,
    },
    "miembros": {
        "name": "Sede Ampliada",
        "description": "Aumenta el límite de miembros máximos que pueden formar parte de la banda.",
        "cost_multiplier": 5000,
        "max_level": 5,
    },
    "influencia": {
        "name": "Red de Contactos",
        "description": "Aumenta un 10% por nivel la recaudación de tributos en territorios controlados.",
        "cost_multiplier": 12000,
        "max_level": 5,
    },
}

TERRITORIES_CATALOG = [
    {"id": "muelle_norte", "name": "Muelle Norte de Carga", "base_revenue_hour": 150},
    {"id": "arrecife_central", "name": "Arrecife Central", "base_revenue_hour": 300},
    {"id": "lonja_pesquera", "name": "La Lonja Pesquera", "base_revenue_hour": 500},
    {"id": "banco_submarino", "name": "Distrito Financiero Abisal", "base_revenue_hour": 1200},
]


def ensure_territories(con: sqlite3.Connection, guild_id: str) -> None:
    now_ms = int(time.time() * 1000)
    for t in TERRITORIES_CATALOG:
        con.execute(
            """
            INSERT OR IGNORE INTO gang_territories (guild_id, territory_id, district_id, defense_level, last_revenue_at, updated_at)
            VALUES (?, ?, ?, 1, ?, ?)
            """,
            (guild_id, t["id"], t["id"], now_ms, now_ms),
        )


def create_gang(
    con: sqlite3.Connection,
    guild_id: Any,
    leader_id: Any,
    name: str,
    tag: str,
    description: str = "",
) -> dict[str, Any]:
    """Create a new gang/organization. Requires creation fee from leader's wallet."""
    gid = validate_guild_context(guild_id)
    leader = str(leader_id)
    cfg = get_guild_config(con, gid)

    clean_name = name.strip()
    clean_tag = tag.strip().upper()

    if len(clean_name) < 3 or len(clean_name) > 32:
        raise ValueError("El nombre de la banda debe tener entre 3 y 32 caracteres.")
    if len(clean_tag) < 2 or len(clean_tag) > 6:
        raise ValueError("La etiqueta (tag) debe tener entre 2 y 6 caracteres.")

    # Check leader is not already in any gang
    row = con.execute(
        "SELECT gang_id FROM gang_members WHERE guild_id = ? AND user_id = ?",
        (gid, leader),
    ).fetchone()
    if row:
        raise ValueError("Ya eres miembro de una banda. Debes abandonarla antes de fundar otra.")

    # Check unique name and tag in guild
    existing = con.execute(
        "SELECT gang_id FROM gangs WHERE guild_id = ? AND (LOWER(name) = LOWER(?) OR UPPER(tag) = UPPER(?))",
        (gid, clean_name, clean_tag),
    ).fetchone()
    if existing:
        raise ValueError("Ya existe una banda con ese nombre o etiqueta en este servidor.")

    bal = get_balance(con, gid, leader)
    if bal["wallet"] < GANG_CREATION_FEE:
        raise InsufficientFundsError(required=GANG_CREATION_FEE, available=bal["wallet"], currency=cfg.currency_name)

    now_ms = int(time.time() * 1000)
    gang_id = f"gang_{re.sub(r'[^a-zA-Z0-9]', '', clean_tag).lower()}_{int(time.time())}"

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        modify_balance(con, gid, leader, cash_delta=-GANG_CREATION_FEE, source="gang_creation", reference_id=gang_id, update_stats=False)
        con.execute(
            """
            INSERT INTO gangs (id, guild_id, gang_id, name, tag, leader_id, bank, balance, level, description, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 0, 0, 1, ?, ?)
            """,
            (gang_id, gid, gang_id, clean_name, clean_tag, leader, description, now_ms),
        )
        con.execute(
            """
            INSERT INTO gang_members (guild_id, gang_id, user_id, role, contributed_total, contribution, joined_at)
            VALUES (?, ?, ?, 'leader', 0, 0, ?)
            """,
            (gid, gang_id, leader, now_ms),
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "gang_id": gang_id,
        "guild_id": gid,
        "name": clean_name,
        "tag": clean_tag,
        "leader_id": leader,
        "fee_paid": GANG_CREATION_FEE,
    }


def get_user_gang(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> Optional[dict[str, Any]]:
    """Return gang data if user is a member of any gang in the guild."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)

    con.row_factory = sqlite3.Row
    row = con.execute(
        """
        SELECT g.gang_id, g.name, g.tag, g.leader_id, g.bank, g.level, g.description,
               gm.role, gm.contributed_total, gm.joined_at
        FROM gang_members gm
        JOIN gangs g ON gm.guild_id = g.guild_id AND gm.gang_id = g.gang_id
        WHERE gm.guild_id = ? AND gm.user_id = ?
        """,
        (gid, uid),
    ).fetchone()

    return dict(row) if row else None


def get_gang_details(con: sqlite3.Connection, guild_id: Any, gang_id: str) -> dict[str, Any]:
    """Retrieve full gang profile, member count, and upgrades."""
    gid = validate_guild_context(guild_id)

    con.row_factory = sqlite3.Row
    gang_row = con.execute(
        "SELECT gang_id, name, tag, leader_id, bank, level, description, created_at FROM gangs WHERE guild_id = ? AND gang_id = ?",
        (gid, gang_id),
    ).fetchone()
    if not gang_row:
        raise GangNotFoundError(gang_id)

    members = con.execute(
        "SELECT user_id, role, contributed_total, joined_at FROM gang_members WHERE guild_id = ? AND gang_id = ? ORDER BY contributed_total DESC",
        (gid, gang_id),
    ).fetchall()

    upgrades = con.execute(
        "SELECT upgrade_id, level FROM gang_upgrades WHERE guild_id = ? AND gang_id = ?",
        (gid, gang_id),
    ).fetchall()
    upgrade_map = {u["upgrade_id"]: u["level"] for u in upgrades}

    return {
        "gang_id": gang_row["gang_id"],
        "name": gang_row["name"],
        "tag": gang_row["tag"],
        "leader_id": str(gang_row["leader_id"]),
        "bank": gang_row["bank"],
        "balance": gang_row["bank"],
        "level": gang_row["level"],
        "description": gang_row["description"],
        "members_count": len(members),
        "members": [dict(m) for m in members],
        "upgrades": upgrade_map,
        "created_at": gang_row["created_at"],
    }


def deposit_gang_vault(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    amount_or_gang_id: Any,
    amount: Optional[int] = None,
) -> dict[str, Any]:
    """Deposit personal wallet funds into gang shared vault."""
    target_amount = amount if amount is not None else int(amount_or_gang_id)
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    cfg = get_guild_config(con, gid)

    if target_amount <= 0:
        raise InvalidAmountError("La cantidad a depositar debe ser mayor que cero.")

    gang = get_user_gang(con, gid, uid)
    if not gang:
        raise ValueError("No perteneces a ninguna banda.")

    gang_id = gang["gang_id"]
    bal = get_balance(con, gid, uid)
    if bal["wallet"] < target_amount:
        raise InsufficientFundsError(required=target_amount, available=bal["wallet"], currency=cfg.currency_name)

    now_ms = int(time.time() * 1000)
    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        modify_balance(con, gid, uid, cash_delta=-target_amount, source="gang_vault_deposit", reference_id=gang_id, update_stats=False)
        con.execute(
            "UPDATE gangs SET bank = bank + ? WHERE guild_id = ? AND gang_id = ?",
            (target_amount, gid, gang_id),
        )
        con.execute(
            "UPDATE gang_members SET contributed_total = contributed_total + ?, contribution = contribution + ? WHERE guild_id = ? AND gang_id = ? AND user_id = ?",
            (target_amount, target_amount, gid, gang_id, uid),
        )

        row = con.execute("SELECT bank FROM gangs WHERE guild_id = ? AND gang_id = ?", (gid, gang_id)).fetchone()
        new_bank = row[0]

        con.execute(
            """
            INSERT INTO gang_transactions (guild_id, gang_id, user_id, delta, new_bank, action, created_at)
            VALUES (?, ?, ?, ?, ?, 'deposit', ?)
            """,
            (gid, gang_id, uid, target_amount, new_bank, now_ms),
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "gang_id": gang_id,
        "user_id": uid,
        "deposited": target_amount,
        "new_gang_vault": new_bank,
        "vault_balance": new_bank,
    }


def withdraw_gang_vault(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    amount_or_gang_id: Any,
    amount: Optional[int] = None,
) -> dict[str, Any]:
    """Withdraw funds from gang shared vault to personal wallet. Requires leader or officer role."""
    target_amount = amount if amount is not None else int(amount_or_gang_id)
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    cfg = get_guild_config(con, gid)

    if target_amount <= 0:
        raise InvalidAmountError("La cantidad a retirar debe ser mayor que cero.")

    gang = get_user_gang(con, gid, uid)
    if not gang:
        raise ValueError("No perteneces a ninguna banda.")

    if gang["role"] not in ("leader", "officer"):
        raise PermissionError("Solo los líderes y oficiales pueden retirar fondos de la bóveda de la banda.")

    gang_id = gang["gang_id"]
    now_ms = int(time.time() * 1000)

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        cur = con.execute(
            "UPDATE gangs SET bank = bank - ? WHERE guild_id = ? AND gang_id = ? AND bank >= ?",
            (target_amount, gid, gang_id, target_amount),
        )
        if cur.rowcount == 0:
            row = con.execute("SELECT bank FROM gangs WHERE guild_id = ? AND gang_id = ?", (gid, gang_id)).fetchone()
            avail = row[0] if row else 0
            raise InsufficientFundsError(required=target_amount, available=avail, currency=cfg.currency_name)

        modify_balance(con, gid, uid, cash_delta=target_amount, source="gang_vault_withdraw", reference_id=gang_id, update_stats=False)

        row = con.execute("SELECT bank FROM gangs WHERE guild_id = ? AND gang_id = ?", (gid, gang_id)).fetchone()
        new_bank = row[0]

        con.execute(
            """
            INSERT INTO gang_transactions (guild_id, gang_id, user_id, delta, new_bank, action, created_at)
            VALUES (?, ?, ?, ?, ?, 'withdraw', ?)
            """,
            (gid, gang_id, uid, -target_amount, new_bank, now_ms),
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "gang_id": gang_id,
        "user_id": uid,
        "withdrawn": target_amount,
        "new_gang_vault": new_bank,
        "vault_balance": new_bank,
    }


def join_gang(con: sqlite3.Connection, guild_id: Any, user_id: Any, gang_id: str) -> dict[str, Any]:
    """Join an open gang."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)

    current = get_user_gang(con, gid, uid)
    if current:
        raise ValueError("Ya formas parte de una banda. Debes abandonarla primero.")

    details = get_gang_details(con, gid, gang_id)
    max_members = 10 + (details["upgrades"].get("miembros", 0) * 5)
    if details["members_count"] >= max_members:
        raise ValueError(f"La banda '{details['name']}' ha alcanzado su límite de {max_members} miembros.")

    now_ms = int(time.time() * 1000)
    con.execute(
        """
        INSERT INTO gang_members (guild_id, gang_id, user_id, role, contributed_total, contribution, joined_at)
        VALUES (?, ?, ?, 'member', 0, 0, ?)
        """,
        (gid, gang_id, uid, now_ms),
    )
    con.commit()
    return {"gang_id": gang_id, "user_id": uid, "gang_name": details["name"]}


def leave_gang(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> dict[str, Any]:
    """Leave current gang. If user is leader, must transfer leadership or disband."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)

    gang = get_user_gang(con, gid, uid)
    if not gang:
        raise ValueError("No formas parte de ninguna banda.")

    if gang["role"] == "leader":
        members_count = con.execute(
            "SELECT COUNT(*) FROM gang_members WHERE guild_id = ? AND gang_id = ?",
            (gid, gang["gang_id"]),
        ).fetchone()[0]
        if members_count > 1:
            raise ValueError("Como líder, debes transferir el liderazgo a otro miembro o disolver la banda.")

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        con.execute(
            "DELETE FROM gang_members WHERE guild_id = ? AND gang_id = ? AND user_id = ?",
            (gid, gang["gang_id"], uid),
        )
        # If leader was sole member, delete gang
        if gang["role"] == "leader":
            con.execute("DELETE FROM gangs WHERE guild_id = ? AND gang_id = ?", (gid, gang["gang_id"]))
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {"gang_id": gang["gang_id"], "gang_name": gang["name"]}


def upgrade_gang(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    gang_id: str,
    upgrade_type: str
) -> dict[str, Any]:
    """Upgrade a gang attribute (miembros, boveda, defensa) using gang vault funds."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    upgrade_type = upgrade_type.lower().strip()
    if upgrade_type not in ["miembros", "boveda", "defensa"]:
        raise ValueError("Tipo de mejora inválido. Opciones: 'miembros', 'boveda', 'defensa'.")

    gang = get_user_gang(con, gid, uid)
    if not gang or gang["gang_id"] != gang_id:
        raise ValueError("No perteneces a esta banda.")
    if gang["role"] not in ["leader", "coleader"]:
        raise PermissionError("Solo el líder o colíderes pueden mejorar la banda.")

    details = get_gang_details(con, gid, gang_id)
    upgrades = details["upgrades"]
    current_lvl = upgrades.get(upgrade_type, 0)
    cost = 25000 * (current_lvl + 1)

    if details["bank"] < cost:
        raise ValueError(f"Fondos insuficientes en la bóveda de la banda. Coste: {cost:,} (Disponible: {details['bank']:,}).")

    upgrades[upgrade_type] = current_lvl + 1
    new_bank = details["bank"] - cost
    now_ms = int(time.time() * 1000)

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        con.execute(
            "UPDATE gangs SET bank = ?, level = level + 1 WHERE guild_id = ? AND gang_id = ?",
            (new_bank, gid, gang_id)
        )
        con.execute(
            """
            INSERT INTO gang_upgrades (guild_id, gang_id, upgrade_id, level, purchased_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, gang_id, upgrade_id) DO UPDATE SET
                level = excluded.level,
                purchased_at = excluded.purchased_at
            """,
            (gid, gang_id, upgrade_type, current_lvl + 1, now_ms)
        )
        con.execute(
            """
            INSERT INTO gang_transactions (guild_id, gang_id, user_id, delta, new_bank, action, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (gid, gang_id, uid, -cost, new_bank, f"upgrade_{upgrade_type}", now_ms)
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "gang_id": gang_id,
        "upgrade_type": upgrade_type,
        "new_level": current_lvl + 1,
        "cost": cost,
        "remaining_vault": new_bank
    }


get_gang_by_id = get_gang_details


def get_user_gang_profile(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> Optional[dict[str, Any]]:
    """Return user's gang profile matching the extended gang record fields."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    row = con.execute(
        """SELECT COALESCE(g.id, g.gang_id), g.name, g.tag, g.leader_id, g.description,
                  COALESCE(g.balance, g.bank, 0), COALESCE(g.total_loot_earned, 0),
                  g.level, g.role_id, gm.role, COALESCE(gm.contribution, gm.contributed_total, 0), gm.joined_at
           FROM gang_members gm
           JOIN gangs g ON (gm.gang_id = g.id OR gm.gang_id = g.gang_id) AND gm.guild_id = g.guild_id
           WHERE gm.guild_id = ? AND gm.user_id = ?""",
        (gid, uid),
    ).fetchone()
    if not row:
        return None
    return {
        "id": row[0],
        "guild_id": gid,
        "name": row[1],
        "tag": row[2],
        "leader_id": row[3],
        "description": row[4],
        "balance": row[5],
        "total_loot_earned": row[6],
        "level": row[7],
        "role_id": row[8],
        "user_role": row[9],
        "user_contribution": row[10],
        "joined_at": row[11],
    }


def get_gang_by_id_profile(con: sqlite3.Connection, guild_id: Any, gang_id: str) -> Optional[dict[str, Any]]:
    """Fetch gang profile dict by `id` or `gang_id` without raising."""
    gid = validate_guild_context(guild_id)
    row = con.execute(
        """SELECT COALESCE(id, gang_id), guild_id, name, tag, leader_id, description,
                  COALESCE(balance, bank, 0), COALESCE(total_loot_earned, 0), level, role_id, created_at
           FROM gangs WHERE guild_id = ? AND (id = ? OR gang_id = ?)""",
        (gid, gang_id, gang_id),
    ).fetchone()
    if not row:
        return None
    return {
        "id": row[0],
        "guild_id": row[1],
        "name": row[2],
        "tag": row[3],
        "leader_id": row[4],
        "description": row[5],
        "balance": row[6],
        "total_loot_earned": row[7],
        "level": row[8],
        "role_id": row[9],
        "created_at": row[10],
    }


def get_gang_by_name_or_tag(con: sqlite3.Connection, guild_id: Any, query: str) -> Optional[dict[str, Any]]:
    """Find gang by case-insensitive name or tag."""
    gid = validate_guild_context(guild_id)
    row = con.execute(
        """SELECT COALESCE(id, gang_id), guild_id, name, tag, leader_id, description,
                  COALESCE(balance, bank, 0), COALESCE(total_loot_earned, 0), level, role_id, created_at
           FROM gangs
           WHERE guild_id = ? AND (LOWER(name) = LOWER(?) OR LOWER(tag) = LOWER(?))""",
        (gid, query, query),
    ).fetchone()
    if not row:
        return None
    return {
        "id": row[0],
        "guild_id": row[1],
        "name": row[2],
        "tag": row[3],
        "leader_id": row[4],
        "description": row[5],
        "balance": row[6],
        "total_loot_earned": row[7],
        "level": row[8],
        "role_id": row[9],
        "created_at": row[10],
    }


def create_gang_with_cost(
    con: sqlite3.Connection,
    guild_id: Any,
    leader_id: Any,
    name: str,
    tag: str,
    description: str = "",
    cost: int = 50000,
) -> dict[str, Any]:
    """Create a gang with caller-specified creation cost (supports zero/custom fee)."""
    import uuid
    gid = validate_guild_context(guild_id)
    lid = str(leader_id)
    now_ms = int(time.time() * 1000)

    if get_user_gang_profile(con, gid, lid):
        from utils.economy.errors import EconomyError
        raise EconomyError("User is already a member of a gang")

    if not getattr(con, "in_transaction", False):
        con.execute("BEGIN IMMEDIATE")
    try:
        if cost > 0:
            modify_balance(
                con, gid, lid,
                cash_delta=-cost, bank_delta=0,
                source=f"gang_create:{tag}", allow_negative=False, check_jail=False, auto_commit=False,
            )
        gang_id = f"gang_{uuid.uuid4().hex[:8]}"
        con.execute(
            """INSERT INTO gangs (id, gang_id, guild_id, name, tag, leader_id, description, balance, bank, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, ?)""",
            (gang_id, gang_id, gid, name, tag, lid, description, now_ms),
        )
        con.execute(
            """INSERT INTO gang_members (guild_id, gang_id, user_id, role, joined_at, contribution, contributed_total)
               VALUES (?, ?, ?, 'leader', ?, 0, 0)""",
            (gid, gang_id, lid, now_ms),
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "id": gang_id,
        "guild_id": gid,
        "name": name,
        "tag": tag,
        "leader_id": lid,
        "description": description,
        "balance": 0,
        "level": 1,
    }


def get_gang_members_list(con: sqlite3.Connection, guild_id: Any, gang_id: str) -> list[dict[str, Any]]:
    gid = validate_guild_context(guild_id)
    rows = con.execute(
        """SELECT user_id, role, COALESCE(contribution, contributed_total, 0), joined_at
           FROM gang_members WHERE guild_id = ? AND gang_id = ?
           ORDER BY COALESCE(contribution, contributed_total, 0) DESC""",
        (gid, gang_id),
    ).fetchall()
    return [
        {"user_id": r[0], "role": r[1], "contribution": r[2], "joined_at": r[3]}
        for r in rows
    ]


def modify_gang_vault_delta(
    con: sqlite3.Connection,
    guild_id: Any,
    gang_id: str,
    delta: int,
    allow_negative: bool = False,
) -> int:
    gid = validate_guild_context(guild_id)
    if not getattr(con, "in_transaction", False):
        con.execute("BEGIN IMMEDIATE")
    try:
        if not allow_negative and delta < 0:
            cur = con.execute(
                """UPDATE gangs SET balance = balance + ?, bank = bank + ?
                   WHERE guild_id = ? AND (id = ? OR gang_id = ?) AND COALESCE(balance, bank, 0) >= ?""",
                (delta, delta, gid, gang_id, gang_id, abs(delta)),
            )
            if cur.rowcount == 0:
                con.rollback()
                raise InsufficientFundsError(f"Gang vault has insufficient funds for deduction: {delta}")
        elif delta != 0:
            con.execute(
                """UPDATE gangs SET balance = balance + ?, bank = bank + ?
                   WHERE guild_id = ? AND (id = ? OR gang_id = ?)""",
                (delta, delta, gid, gang_id, gang_id),
            )
        con.commit()
    except Exception:
        con.rollback()
        raise
    g = get_gang_by_id_profile(con, gid, gang_id)
    return g["balance"] if g else 0


def get_gang_upgrades_map(con: sqlite3.Connection, guild_id: Any, gang_id: str) -> dict[str, int]:
    gid = validate_guild_context(guild_id)
    rows = con.execute(
        "SELECT upgrade_id, level FROM gang_upgrades WHERE guild_id = ? AND gang_id = ?",
        (gid, gang_id),
    ).fetchall()
    return {r[0]: int(r[1]) for r in rows}


def upgrade_gang_lair(
    con: sqlite3.Connection, guild_id: Any, gang_id: str, upgrade_id: str, cost: int
) -> dict[str, Any]:
    gid = validate_guild_context(guild_id)
    now_ms = int(time.time() * 1000)
    if cost > 0:
        modify_gang_vault_delta(con, gid, gang_id, -cost, allow_negative=False)
    con.execute(
        """INSERT INTO gang_upgrades (guild_id, gang_id, upgrade_id, level, purchased_at)
           VALUES (?, ?, ?, 1, ?)
           ON CONFLICT(guild_id, gang_id, upgrade_id) DO UPDATE SET level = level + 1""",
        (gid, gang_id, upgrade_id, now_ms),
    )
    con.commit()
    upgrades = get_gang_upgrades_map(con, gid, gang_id)
    return {"upgrade_id": upgrade_id, "new_level": upgrades.get(upgrade_id, 1)}


def get_territories_status(con: sqlite3.Connection, guild_id: Any) -> list[dict[str, Any]]:
    gid = validate_guild_context(guild_id)
    rows = con.execute(
        """SELECT COALESCE(NULLIF(district_id, ''), territory_id), controlling_gang_id,
                  influence_points, last_tribute_at, updated_at
           FROM gang_territories WHERE guild_id = ?""",
        (gid,),
    ).fetchall()
    return [
        {
            "district_id": r[0],
            "controlling_gang_id": r[1],
            "influence_points": r[2],
            "last_tribute_at": r[3],
            "updated_at": r[4],
        }
        for r in rows
    ]


def update_territory_influence(
    con: sqlite3.Connection, guild_id: Any, district_id: str, gang_id: str, influence_delta: int
) -> dict[str, Any]:
    gid = validate_guild_context(guild_id)
    now_ms = int(time.time() * 1000)
    con.execute(
        """INSERT INTO gang_territory_influence (guild_id, district_id, gang_id, points, updated_at)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(guild_id, district_id, gang_id) DO UPDATE SET
               points = points + excluded.points,
               updated_at = excluded.updated_at""",
        (gid, district_id, gang_id, influence_delta, now_ms),
    )
    top_row = con.execute(
        """SELECT gang_id, points FROM gang_territory_influence
           WHERE guild_id = ? AND district_id = ?
           ORDER BY points DESC LIMIT 1""",
        (gid, district_id),
    ).fetchone()
    if top_row:
        top_gang, top_points = top_row[0], top_row[1]
        # Sin ON CONFLICT: en producción la clave es el distrito y en una base nueva, el territorio.
        updated = con.execute(
            """UPDATE gang_territories SET controlling_gang_id = ?, influence_points = ?, updated_at = ?
               WHERE guild_id = ? AND (district_id = ? OR territory_id = ?)""",
            (top_gang, top_points, now_ms, gid, district_id, district_id),
        )
        if updated.rowcount == 0:
            con.execute(
                """INSERT INTO gang_territories (guild_id, territory_id, district_id, controlling_gang_id, influence_points, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (gid, district_id, district_id, top_gang, top_points, now_ms),
            )
    con.commit()
    return {"district_id": district_id, "gang_id": gang_id, "delta": influence_delta}


def get_gang_contracts(con: sqlite3.Connection, guild_id: Any, gang_id: str) -> list[dict[str, Any]]:
    gid = validate_guild_context(guild_id)
    rows = con.execute(
        """SELECT COALESCE(NULLIF(contract_id, ''), contract_type), COALESCE(progress, current_amount, 0),
                  COALESCE(target_value, target_amount, 0), completed, COALESCE(reward_coins, reward, 0), expires_at
           FROM gang_contracts WHERE guild_id = ? AND gang_id = ?""",
        (gid, gang_id),
    ).fetchall()
    return [
        {
            "contract_id": r[0],
            "progress": r[1],
            "target_value": r[2],
            "completed": bool(r[3]),
            "reward_coins": r[4],
            "expires_at": r[5],
        }
        for r in rows
    ]

