"""utils/economy/pets.py - Aquatic creatures, safari expedition, companion progression and buffs.

Provides:
- Multi-community safari expeditions and capture mechanics
- Companionship system (active pet buffs to work, defense, crime, interest)
- Species collection / Pokédex tracking
- Pet leveling, feeding, interaction
"""

from __future__ import annotations

import logging
import random
import sqlite3
import time
from typing import Any, Dict, List

from utils.economy.config import get_guild_config, require_economy_enabled, validate_guild_context
from utils.economy.errors import (
    CooldownActiveError,
    EconomyDisabledError,
    EconomyError,
    InsufficientFundsError,
)
from utils.economy.ledger import get_balance, modify_balance

logger = logging.getLogger("dabot.economy.pets")

SPECIES_CATALOG = {
    "langosta_dorada": {
        "name": "Langosta Dorada Imperial",
        "rarity": "Legendario",
        "weight": 5,
        "base_hp": 120,
        "base_atk": 25,
        "base_def": 25,
        "base_spd": 20,
        "buff": "work_bonus_pct",
        "buff_val": 25,
        "description": "El soberano de los mares de Dabot. Otorga +25% de recompensas en trabajos."
    },
    "cangrejo_ermitano": {
        "name": "Cangrejo Ermitaño Acorazado",
        "rarity": "Común",
        "weight": 40,
        "base_hp": 70,
        "base_atk": 8,
        "base_def": 22,
        "base_spd": 5,
        "buff": "defense_bonus_pct",
        "buff_val": 20,
        "description": "Caparazón impenetrable. Otorga +20% de defensa frente a robos de otros usuarios."
    },
    "pulpo_sabio": {
        "name": "Pulpo Sabio de las Fosas",
        "rarity": "Raro",
        "weight": 25,
        "base_hp": 85,
        "base_atk": 14,
        "base_def": 12,
        "base_spd": 16,
        "buff": "streak_bonus_pct",
        "buff_val": 15,
        "description": "Posee sabiduría oceánica. Otorga +15% de bonus en recompensas diarias."
    },
    "tiburon_arrecife": {
        "name": "Tiburón de Arrecife Sombrío",
        "rarity": "Épico",
        "weight": 15,
        "base_hp": 100,
        "base_atk": 28,
        "base_def": 14,
        "base_spd": 22,
        "buff": "crime_bonus_pct",
        "buff_val": 15,
        "description": "Depredador nato. Aumenta la probabilidad de éxito en delitos un +15%."
    },
    "tortuga_marina": {
        "name": "Tortuga Marina Ancestral",
        "rarity": "Raro",
        "weight": 25,
        "base_hp": 110,
        "base_atk": 10,
        "base_def": 24,
        "base_spd": 8,
        "buff": "interest_bonus_pct",
        "buff_val": 10,
        "description": "Longevidad y paciencia. Aumenta el rendimiento de depósitos bancarios un +10%."
    },
    "camaron_pistola": {
        "name": "Camarón Pistola Sónico",
        "rarity": "Raro",
        "weight": 25,
        "base_hp": 65,
        "base_atk": 24,
        "base_def": 10,
        "base_spd": 25,
        "buff": "casino_luck_pct",
        "buff_val": 10,
        "description": "Dispara ondas de choque acuáticas. Aporta suerte extra en apuestas."
    },
    "medusa_luminosa": {
        "name": "Medusa Luminosa Abisal",
        "rarity": "Común",
        "weight": 40,
        "base_hp": 60,
        "base_atk": 12,
        "base_def": 10,
        "base_spd": 12,
        "buff": "mining_bonus_pct",
        "buff_val": 15,
        "description": "Ilumina los rincones oscuros del arrecife. Aumenta la producción minera un +15%."
    }
}


def _roll_wild_species() -> str:
    species_keys = list(SPECIES_CATALOG.keys())
    weights = [SPECIES_CATALOG[k]["weight"] for k in species_keys]
    return random.choices(species_keys, weights=weights, k=1)[0]


def go_safari(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    use_trap: bool = False
) -> Dict[str, Any]:
    """Embark on a safari expedition to discover and capture oceanic creatures."""
    validate_guild_context(guild_id)
    cfg = require_economy_enabled(con, guild_id)
    safari_cost = 300

    bal = get_balance(con, guild_id, user_id)
    if bal["wallet"] < safari_cost:
        raise InsufficientFundsError(required=safari_cost, available=bal["wallet"], currency=cfg.currency_name)

    has_trap = False
    if use_trap:
        cur = con.execute(
            "SELECT quantity FROM user_inventory WHERE guild_id = ? AND user_id = ? AND item_id = 'trampa_marina'",
            (guild_id, user_id)
        )
        trap_row = cur.fetchone()
        if trap_row and trap_row[0] > 0:
            has_trap = True
            con.execute(
                "UPDATE user_inventory SET quantity = quantity - 1 WHERE guild_id = ? AND user_id = ? AND item_id = 'trampa_marina'",
                (guild_id, user_id)
            )

    modify_balance(
        con, guild_id, user_id,
        cash_delta=-safari_cost,
        source="safari_ticket",
        reference_id="safari_entry"
    )

    wild_id = _roll_wild_species()
    spec_data = SPECIES_CATALOG[wild_id]

    base_chances = {
        "Común": 0.70,
        "Raro": 0.50,
        "Épico": 0.35,
        "Legendario": 0.15
    }
    chance = base_chances.get(spec_data["rarity"], 0.40)
    if has_trap:
        chance = min(0.95, chance + 0.35)

    captured = (random.random() < chance)
    pet_record = None

    if captured:
        now = int(time.time())
        cur = con.execute(
            """
            INSERT INTO user_pets
            (guild_id, user_id, species_id, species_name, hp, attack, defense, speed, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                guild_id, user_id, wild_id, spec_data["name"],
                spec_data["base_hp"], spec_data["base_atk"], spec_data["base_def"], spec_data["base_spd"],
                now
            )
        )
        pet_id = cur.lastrowid

        con.execute(
            """
            INSERT OR IGNORE INTO user_pokedex (guild_id, user_id, species_id, discovered_at)
            VALUES (?, ?, ?, ?)
            """,
            (guild_id, user_id, wild_id, now)
        )

        pet_record = {
            "id": pet_id,
            "species_id": wild_id,
            "species_name": spec_data["name"],
            "rarity": spec_data["rarity"]
        }

    con.commit()

    return {
        "species_id": wild_id,
        "species_name": spec_data["name"],
        "rarity": spec_data["rarity"],
        "description": spec_data["description"],
        "used_trap": has_trap,
        "captured": captured,
        "pet": pet_record
    }


def get_user_pets(con: sqlite3.Connection, guild_id: str, user_id: str) -> List[Dict[str, Any]]:
    """List all pets owned by user in guild."""
    validate_guild_context(guild_id)
    require_economy_enabled(con, guild_id)
    cur = con.execute(
        """
        SELECT id, species_id, species_name, nickname, level, experience, hp, attack, defense, speed, is_active, last_feed, last_pet
        FROM user_pets
        WHERE guild_id = ? AND user_id = ?
        ORDER BY is_active DESC, level DESC, id ASC
        """,
        (guild_id, user_id)
    )
    rows = cur.fetchall()
    pets = []
    for r in rows:
        pets.append({
            "id": r[0],
            "species_id": r[1],
            "species_name": r[2],
            "nickname": r[3] or r[2],
            "level": r[4],
            "experience": r[5],
            "hp": r[6],
            "attack": r[7],
            "defense": r[8],
            "speed": r[9],
            "is_active": bool(r[10]),
            "last_feed": r[11],
            "last_pet": r[12]
        })
    return pets


def set_active_pet(con: sqlite3.Connection, guild_id: str, user_id: str, pet_id: int) -> Dict[str, Any]:
    """Select a pet as active companion. Only one active pet allowed per user."""
    validate_guild_context(guild_id)
    require_economy_enabled(con, guild_id)
    cur = con.execute(
        "SELECT id, species_name FROM user_pets WHERE id = ? AND guild_id = ? AND user_id = ?",
        (pet_id, guild_id, user_id)
    )
    row = cur.fetchone()
    if not row:
        raise EconomyError("No posees esa mascota.")

    con.execute(
        "UPDATE user_pets SET is_active = 0 WHERE guild_id = ? AND user_id = ?",
        (guild_id, user_id)
    )
    con.execute(
        "UPDATE user_pets SET is_active = 1 WHERE id = ?",
        (pet_id,)
    )
    con.commit()

    return {"pet_id": pet_id, "species_name": row[1], "active": True}


def feed_pet(con: sqlite3.Connection, guild_id: str, user_id: str, pet_id: int) -> Dict[str, Any]:
    """Feed pet to grant exp and level up. Cooldown 4 hours."""
    validate_guild_context(guild_id)
    require_economy_enabled(con, guild_id)
    feed_cooldown = 4 * 3600
    now = int(time.time())

    cur = con.execute(
        "SELECT id, species_name, level, experience, last_feed FROM user_pets WHERE id = ? AND guild_id = ? AND user_id = ?",
        (pet_id, guild_id, user_id)
    )
    row = cur.fetchone()
    if not row:
        raise EconomyError("Mascota no encontrada.")

    p_id, s_name, level, exp, last_feed = row
    elapsed = now - last_feed
    if elapsed < feed_cooldown:
        remaining = feed_cooldown - elapsed
        raise CooldownActiveError("Tu mascota ya está llena.", remaining)

    exp_gain = random.randint(25, 45)
    new_exp = exp + exp_gain
    leveled_up = False
    new_level = level

    if new_exp >= new_level * 100:
        new_exp -= new_level * 100
        new_level += 1
        leveled_up = True

    con.execute(
        """
        UPDATE user_pets
        SET level = ?, experience = ?, last_feed = ?,
            hp = hp + ?, attack = attack + ?, defense = defense + ?
        WHERE id = ?
        """,
        (new_level, new_exp, now, 5 if leveled_up else 0, 2 if leveled_up else 0, 2 if leveled_up else 0, pet_id)
    )
    con.commit()

    return {
        "pet_id": pet_id,
        "species_name": s_name,
        "exp_gained": exp_gain,
        "new_level": new_level,
        "leveled_up": leveled_up
    }


def get_active_pet_buffs(con: sqlite3.Connection, guild_id: str, user_id: str) -> Dict[str, Any]:
    """Get active companion buffs for user in guild."""
    validate_guild_context(guild_id)
    cfg = get_guild_config(con, guild_id)
    if not cfg.enabled:
        return {}
    cur = con.execute(
        """
        SELECT species_id, level
        FROM user_pets
        WHERE guild_id = ? AND user_id = ? AND is_active = 1
        """,
        (guild_id, user_id)
    )
    row = cur.fetchone()
    if not row:
        return {}

    species_id, level = row
    spec_data = SPECIES_CATALOG.get(species_id)
    if not spec_data:
        return {}

    buff_name = spec_data["buff"]
    base_val = spec_data["buff_val"]
    scaled_val = base_val + (level - 1) * 1

    return {
        buff_name: scaled_val,
        "species_name": spec_data["name"],
        "level": level
    }


def get_pokedex(con: sqlite3.Connection, guild_id: str, user_id: str) -> Dict[str, Any]:
    """Get discovered creatures in guild Pokédex."""
    validate_guild_context(guild_id)
    require_economy_enabled(con, guild_id)
    cur = con.execute(
        "SELECT species_id, discovered_at FROM user_pokedex WHERE guild_id = ? AND user_id = ?",
        (guild_id, user_id)
    )
    rows = cur.fetchall()
    discovered = {r[0]: r[1] for r in rows}

    catalog_entries = []
    for sp_id, data in SPECIES_CATALOG.items():
        is_disc = sp_id in discovered
        catalog_entries.append({
            "species_id": sp_id,
            "name": data["name"] if is_disc else "???",
            "rarity": data["rarity"] if is_disc else "???",
            "discovered": is_disc,
            "description": data["description"] if is_disc else "Criatura marina oculta en las profundidades."
        })

    return {
        "discovered_count": len(discovered),
        "total_species": len(SPECIES_CATALOG),
        "entries": catalog_entries
    }
