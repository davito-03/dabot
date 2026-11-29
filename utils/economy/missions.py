"""utils/economy/missions.py - Daily/weekly missions, achievements, and unlockable titles.

Provides:
- Generation and tracking of daily guild missions
- Atomic reward claiming (with idempotency protection)
- Milestones and achievements tracking
- Title equipping and display
"""

from __future__ import annotations

import logging
import sqlite3
import time
from typing import Any, Dict, List, Optional

from utils.economy.config import validate_guild_context
from utils.economy.errors import EconomyError
from utils.economy.ledger import modify_balance
from utils.economy.store import give_user_item

logger = logging.getLogger("dabot.economy.missions")

ACHIEVEMENTS_CATALOG = {
    "primer_ahorro": {
        "title": "Primeros Ahorros",
        "description": "Deposita dinero en el banco por primera vez.",
        "reward_cash": 250,
        "title_reward": "Ahorrador Prudente"
    },
    "magnate_langosta": {
        "title": "Magnate de la Langosta",
        "description": "Alcanza 1.000.000 de langostitas de patrimonio total.",
        "reward_cash": 50000,
        "title_reward": "Magnate de la Langosta"
    },
    "pescador_incansable": {
        "title": "Pescador Incansable",
        "description": "Completa 50 jornadas laborales.",
        "reward_cash": 5000,
        "title_reward": "Pescador Incansable"
    },
    "maestro_safari": {
        "title": "Biólogo Marino",
        "description": "Descubre al menos 4 especies distintas en el safari.",
        "reward_cash": 3000,
        "title_reward": "Biólogo Marino"
    },
    "rey_del_casino": {
        "title": "Tiburón del Casino",
        "description": "Gana una apuesta en el casino de al menos 10.000 langostitas.",
        "reward_cash": 10000,
        "title_reward": "Tiburón del Casino"
    }
}

MISSION_TEMPLATES = [
    {
        "mission_id": "work_2",
        "title": "Jornada Doble",
        "description": "Completa 2 turnos de trabajo en el arrecife.",
        "objective_type": "work",
        "target_amount": 2,
        "reward_cash": 500,
        "reward_item": "cafe"
    },
    {
        "mission_id": "deposit_500",
        "title": "Asegurando el Botín",
        "description": "Deposita al menos 500 langostitas en el banco.",
        "objective_type": "deposit",
        "target_amount": 500,
        "reward_cash": 400,
        "reward_item": None
    },
    {
        "mission_id": "casino_3",
        "title": "Noche de Apuestas",
        "description": "Juega 3 partidas en el casino (ruleta, coinflip o blackjack).",
        "objective_type": "casino_play",
        "target_amount": 3,
        "reward_cash": 600,
        "reward_item": "amuleto"
    },
    {
        "mission_id": "safari_1",
        "title": "Expedición Oceánica",
        "description": "Realiza 1 expedición en el Safari Submarino.",
        "objective_type": "safari",
        "target_amount": 1,
        "reward_cash": 450,
        "reward_item": "cebo"
    },
    {
        "mission_id": "crime_1",
        "title": "Riesgo en las Sombras",
        "description": "Intenta realizar 1 delito o atraco.",
        "objective_type": "crime",
        "target_amount": 1,
        "reward_cash": 550,
        "reward_item": "ganzua"
    }
]


def ensure_daily_missions(con: sqlite3.Connection, guild_id: str, user_id: str) -> List[Dict[str, Any]]:
    """Ensure user has 3 active daily missions generated for the current day."""
    validate_guild_context(guild_id)
    now = int(time.time())

    cur = con.execute(
        """
        SELECT id, mission_id, title, description, objective_type, target_amount, current_amount, reward_cash, reward_item, claimed, expires_at
        FROM user_missions
        WHERE guild_id = ? AND user_id = ? AND expires_at > ?
        """,
        (guild_id, user_id, now)
    )
    rows = cur.fetchall()

    if len(rows) >= 3:
        return [
            {
                "id": r[0],
                "mission_id": r[1],
                "title": r[2],
                "description": r[3],
                "objective_type": r[4],
                "target_amount": r[5],
                "current_amount": r[6],
                "reward_cash": r[7],
                "reward_item": r[8],
                "claimed": bool(r[9]),
                "expires_at": r[10],
                "completed": r[6] >= r[5]
            }
            for r in rows
        ]

    # Clean old expired
    con.execute(
        "DELETE FROM user_missions WHERE guild_id = ? AND user_id = ? AND expires_at <= ?",
        (guild_id, user_id, now)
    )

    expires_at = now + 86400
    chosen = MISSION_TEMPLATES[:3]
    for tmpl in chosen:
        con.execute(
            """
            INSERT INTO user_missions
            (guild_id, user_id, mission_id, title, description, objective_type, target_amount, current_amount, reward_cash, reward_item, claimed, expires_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 0, ?, ?)
            """,
            (
                guild_id, user_id, tmpl["mission_id"], tmpl["title"], tmpl["description"],
                tmpl["objective_type"], tmpl["target_amount"], tmpl["reward_cash"], tmpl["reward_item"],
                expires_at, now
            )
        )
    con.commit()

    return ensure_daily_missions(con, guild_id, user_id)


def track_mission_progress(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    objective_type: str,
    amount: int = 1
) -> None:
    """Increment progress for active missions matching the objective_type."""
    if amount <= 0:
        return
    validate_guild_context(guild_id)
    now = int(time.time())

    con.execute(
        """
        UPDATE user_missions
        SET current_amount = MIN(target_amount, current_amount + ?)
        WHERE guild_id = ? AND user_id = ? AND objective_type = ? AND expires_at > ? AND claimed = 0
        """,
        (amount, guild_id, user_id, objective_type, now)
    )
    con.commit()


def claim_mission_reward(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    mission_db_id: int
) -> Dict[str, Any]:
    """Claim reward for a completed mission idempotently."""
    validate_guild_context(guild_id)
    now = int(time.time())

    cur = con.execute(
        """
        SELECT id, title, target_amount, current_amount, reward_cash, reward_item, claimed, expires_at
        FROM user_missions
        WHERE id = ? AND guild_id = ? AND user_id = ?
        """,
        (mission_db_id, guild_id, user_id)
    )
    row = cur.fetchone()
    if not row:
        raise EconomyError("Misión no encontrada.")

    m_id, title, target, current, reward_cash, reward_item, claimed, expires_at = row
    if claimed:
        raise EconomyError("Ya has reclamado la recompensa de esta misión.")
    if current < target:
        raise EconomyError(f"Misión no completada aún ({current}/{target}).")
    if now > expires_at:
        raise EconomyError("Esta misión ha expirado.")

    cur_up = con.execute(
        "UPDATE user_missions SET claimed = 1 WHERE id = ? AND claimed = 0",
        (mission_db_id,)
    )
    if cur_up.rowcount == 0:
        raise EconomyError("La misión ya fue reclamada concurrentemente.")

    if reward_cash > 0:
        modify_balance(
            con, guild_id, user_id,
            cash_delta=reward_cash,
            source="mission_reward",
            reference_id=f"mission_{m_id}"
        )

    if reward_item:
        give_user_item(con, guild_id, user_id, reward_item, 1)

    con.commit()

    return {
        "mission_id": mission_db_id,
        "title": title,
        "reward_cash": reward_cash,
        "reward_item": reward_item
    }


# -----------------------------------------------------------------------------
# Achievements & Titles
# -----------------------------------------------------------------------------

def unlock_achievement(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    achievement_id: str
) -> Optional[Dict[str, Any]]:
    """Unlock an achievement and award its title and prize if not already claimed."""
    validate_guild_context(guild_id)
    data = ACHIEVEMENTS_CATALOG.get(achievement_id)
    if not data:
        return None

    now = int(time.time())
    cur = con.execute(
        "SELECT achievement_id FROM user_achievements WHERE guild_id = ? AND user_id = ? AND achievement_id = ?",
        (guild_id, user_id, achievement_id)
    )
    if cur.fetchone():
        return None  # Already unlocked

    con.execute(
        """
        INSERT INTO user_achievements (guild_id, user_id, achievement_id, reward_claimed, unlocked_at)
        VALUES (?, ?, ?, 1, ?)
        """,
        (guild_id, user_id, achievement_id, now)
    )

    if data.get("title_reward"):
        con.execute(
            """
            INSERT OR IGNORE INTO user_titles (guild_id, user_id, title_id, unlocked_at)
            VALUES (?, ?, ?, ?)
            """,
            (guild_id, user_id, data["title_reward"], now)
        )

    if data["reward_cash"] > 0:
        modify_balance(
            con, guild_id, user_id,
            cash_delta=data["reward_cash"],
            source="achievement_reward",
            reference_id=f"achievement_{achievement_id}"
        )

    con.commit()

    return {
        "achievement_id": achievement_id,
        "title": data["title"],
        "reward_cash": data["reward_cash"],
        "title_reward": data.get("title_reward")
    }


def equip_title(con: sqlite3.Connection, guild_id: str, user_id: str, title_id: str) -> None:
    """Equip an unlocked cosmetic title."""
    validate_guild_context(guild_id)
    cur = con.execute(
        "SELECT title_id FROM user_titles WHERE guild_id = ? AND user_id = ? AND title_id = ?",
        (guild_id, user_id, title_id)
    )
    if not cur.fetchone():
        raise EconomyError(f"No tienes desbloqueado el título '{title_id}'.")

    con.execute(
        """
        INSERT INTO user_title_equipped (guild_id, user_id, title_id)
        VALUES (?, ?, ?)
        ON CONFLICT(guild_id, user_id) DO UPDATE SET title_id = excluded.title_id
        """,
        (guild_id, user_id, title_id)
    )
    con.commit()


def get_equipped_title(con: sqlite3.Connection, guild_id: str, user_id: str) -> Optional[str]:
    """Fetch user's currently equipped title."""
    validate_guild_context(guild_id)
    cur = con.execute(
        "SELECT title_id FROM user_title_equipped WHERE guild_id = ? AND user_id = ?",
        (guild_id, user_id)
    )
    row = cur.fetchone()
    return row[0] if row else None
