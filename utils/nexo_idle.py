"""Idle claim.

Coins per hour follow Nexo's floor formula without companion bonuses.
The claim updates last_claim_at only if it still has the value that was read,
so two concurrent claims cannot both be paid.
"""

from __future__ import annotations

import sqlite3
import time

from utils.nexo_domain import require_nexocoin_guild
from utils.nexo_ledger import add_wallet, deduct_funds
from utils.nexo_pets import catalog

MAX_HOURS = 24
MIN_MS = 5 * 60 * 1000


class IdleError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def ensure_hero(con: sqlite3.Connection, guild_id: str, user_id: str, now_ms: int) -> None:
    con.execute(
        """INSERT OR IGNORE INTO idle_rpg_players
           (guild_id, user_id, hero_name, hero_class, level, xp, floor, max_floor, ascensions,
            astral_shards, arcane_dust, equipment, last_claim_at, created_at)
           VALUES (?, ?, 'Héroe', 'paladin', 1, 0, 1, 1, 0, 0, 0, '{}', ?, ?)""",
        (str(guild_id), str(user_id), now_ms, now_ms),
    )


def claim(con: sqlite3.Connection, guild_id: str, user_id: str, *, now_ms: int | None = None) -> dict:
    guild_id = require_nexocoin_guild(guild_id)
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    con.row_factory = sqlite3.Row
    con.execute("BEGIN IMMEDIATE")
    try:
        ensure_hero(con, guild_id, user_id, now_ms)
        player = con.execute(
            "SELECT * FROM idle_rpg_players WHERE guild_id = ? AND user_id = ?",
            (str(guild_id), str(user_id)),
        ).fetchone()
        elapsed = max(0, now_ms - int(player["last_claim_at"]))
        if elapsed < MIN_MS:
            raise IdleError("Deja pasar al menos 5 minutos.")
        hours = min(MAX_HOURS, elapsed / 3_600_000)
        bonus = _companion_idle_bonus(con, guild_id, user_id)
        coins = int((60 + int(player["floor"]) * 15) * (1 + bonus) * hours)
        xp = int((80 + int(player["floor"]) * 20) * hours)
        dust = int((2 + int(player["floor"]) * 0.4) * hours)
        updated = con.execute(
            """UPDATE idle_rpg_players
               SET last_claim_at = ?, xp = xp + ?, arcane_dust = arcane_dust + ?
               WHERE guild_id = ? AND user_id = ? AND last_claim_at = ?""",
            (now_ms, xp, dust, str(guild_id), str(user_id), int(player["last_claim_at"])),
        )
        if updated.rowcount != 1:
            raise IdleError("Ese botín ya fue reclamado.")
        if coins:
            add_wallet(con, guild_id, user_id, coins, "Recompensa idle")
        con.execute("COMMIT")
        return {"coins": coins, "xp": xp, "dust": dust, "hours": hours, "companion_bonus": bonus}
    except Exception:
        con.execute("ROLLBACK")
        raise


def _companion_idle_bonus(con: sqlite3.Connection, guild_id: str, user_id: str) -> float:
    pet = con.execute(
        """SELECT pet_type, level FROM user_pets
           WHERE guild_id = ? AND user_id = ? AND is_active = 1
           ORDER BY id ASC LIMIT 1""",
        (str(guild_id), str(user_id)),
    ).fetchone()
    if pet is None:
        return 0.0
    spec = catalog().get(pet["pet_type"]) or {}
    types = {str(item).lower() for item in spec.get("types") or []}
    if not types.intersection({"lucha", "acero", "dragon"}):
        return 0.0
    scale = min(0.08, (int(pet["level"]) // 10) * 0.01)
    return 0.05 + scale


def forge(con: sqlite3.Connection, guild_id: str, user_id: str, slot: str = "weapon") -> dict:
    guild_id = require_nexocoin_guild(guild_id)
    con.row_factory = sqlite3.Row
    con.execute("BEGIN IMMEDIATE")
    try:
        player = con.execute(
            "SELECT * FROM idle_rpg_players WHERE guild_id = ? AND user_id = ?",
            (str(guild_id), str(user_id)),
        ).fetchone()
        if player is None:
            raise IdleError("No tienes héroe.")
        import json
        equipment = json.loads(player["equipment"] or "{}")
        item = equipment.get(slot)
        if not item:
            raise IdleError(f"No tienes ningún objeto en {slot}.")
        level = int(item.get("level") or 0)
        if level >= 15:
            raise IdleError("Este objeto ya está en +15.")
        dust_cost = int(15 + level * 8)
        coin_cost = int(100 + level * 60)
        if int(player["arcane_dust"]) < dust_cost:
            raise IdleError("No tienes polvo arcano suficiente.")
        if not deduct_funds(con, guild_id, user_id, coin_cost, f"Forja {slot}"):
            raise IdleError("No tienes nexocoins suficientes para la forja.")
        item["level"] = level + 1
        equipment[slot] = item
        updated = con.execute(
            """UPDATE idle_rpg_players
               SET arcane_dust = arcane_dust - ?, equipment = ?
               WHERE guild_id = ? AND user_id = ? AND arcane_dust >= ?""",
            (dust_cost, json.dumps(equipment), str(guild_id), str(user_id), dust_cost),
        )
        if updated.rowcount != 1:
            raise IdleError("La forja no pudo descontar el polvo.")
        con.execute("COMMIT")
        return {"slot": slot, "level": level + 1, "coins": coin_cost, "dust": dust_cost}
    except Exception:
        con.execute("ROLLBACK")
        raise


def ascend(con: sqlite3.Connection, guild_id: str, user_id: str) -> dict:
    guild_id = require_nexocoin_guild(guild_id)
    con.row_factory = sqlite3.Row
    con.execute("BEGIN IMMEDIATE")
    try:
        player = con.execute(
            "SELECT floor, ascensions, astral_shards FROM idle_rpg_players WHERE guild_id = ? AND user_id = ?",
            (str(guild_id), str(user_id)),
        ).fetchone()
        if player is None or int(player["floor"]) < 20:
            raise IdleError("Debes alcanzar al menos el piso 20.")
        shards = max(1, (int(player["floor"]) - 15) // 5)
        con.execute(
            """UPDATE idle_rpg_players
               SET astral_shards = astral_shards + ?, ascensions = ascensions + 1,
                   floor = 1, last_claim_at = ?
               WHERE guild_id = ? AND user_id = ? AND floor >= 20""",
            (shards, int(__import__("time").time() * 1000), str(guild_id), str(user_id)),
        )
        con.execute("COMMIT")
        return {"shards": shards}
    except Exception:
        con.execute("ROLLBACK")
        raise
