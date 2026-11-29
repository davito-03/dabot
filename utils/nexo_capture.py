"""Wild capture and evolution.

Catch rates and the evolution map come from Nexo. A second safari attempt
inside the 60 second cooldown does not spend another ball. Evolution changes
the species once and consumes a stone only when that is the trigger.
"""

from __future__ import annotations

import json
import random
import sqlite3
import time
from functools import lru_cache
from pathlib import Path

from utils.nexo_domain import require_nexocoin_guild
from utils.nexo_ledger import add_wallet
from utils.nexo_pets import catalog, species

SAFARI_COOLDOWN_MS = 60_000
_EVO = Path(__file__).resolve().parents[1] / "configs" / "nexo_evolution_map.json"

RATES = {
    "mitico": 0.015,
    "legendario": 0.03,
    "epico": 0.15,
    "raro": 0.35,
    "poco_comun": 0.55,
    "comun": 0.75,
}
BALLS = {"pokeball": 1.0, "superball": 1.5, "ultraball": 2.0, "masterball": 100.0}


class CaptureError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@lru_cache(maxsize=1)
def evolution_map() -> dict:
    if not _EVO.exists():
        return {}
    return json.loads(_EVO.read_text(encoding="utf-8"))


def _roll(rng) -> float:
    if rng is None:
        return random.random()
    if hasattr(rng, "random"):
        return float(rng.random())
    return float(rng())


def _inventory(con: sqlite3.Connection, guild_id: str, user_id: str) -> dict:
    row = con.execute(
        "SELECT inventory FROM economy WHERE guild_id = ? AND user_id = ?",
        (str(guild_id), str(user_id)),
    ).fetchone()
    if row is None:
        raise CaptureError("No tienes cartera de nexocoin.")
    try:
        return json.loads(row[0] or "{}")
    except json.JSONDecodeError:
        return {}


def _save_inventory(con: sqlite3.Connection, guild_id: str, user_id: str, inv: dict) -> None:
    con.execute(
        "UPDATE economy SET inventory = ? WHERE guild_id = ? AND user_id = ?",
        (json.dumps(inv, ensure_ascii=False), str(guild_id), str(user_id)),
    )


def _region_pool(region: str) -> list[dict]:
    return [pet for pet in catalog().values() if pet.get("region") == region] or list(catalog().values())


def roll_encounter(region: str, rng=None) -> dict:
    roll = _roll(rng) * 100
    if roll > 99.85:
        rarity = "mitico"
    elif roll > 99:
        rarity = "legendario"
    elif roll > 95:
        rarity = "epico"
    elif roll > 84:
        rarity = "raro"
    elif roll > 58:
        rarity = "poco_comun"
    else:
        rarity = "comun"
    pool = [pet for pet in _region_pool(region) if pet.get("rarity") == rarity]
    if not pool:
        pool = _region_pool(region)
    choice = pool[int(_roll(rng) * len(pool)) % len(pool)]
    return choice


def catch_wild(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    *,
    region: str = "kanto",
    ball: str = "pokeball",
    berry: str | None = None,
    now_ms: int | None = None,
    rng=None,
    species_id: str | None = None,
) -> dict:
    from utils.nexo_pets import _register

    guild_id = require_nexocoin_guild(guild_id)
    con.row_factory = sqlite3.Row
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    ball = ball.lower().strip()
    if ball not in BALLS:
        raise CaptureError("Esa ball no existe.")
    con.execute("BEGIN IMMEDIATE")
    try:
        row = con.execute(
            "SELECT last_safari_at FROM user_pokemon_cooldowns WHERE guild_id = ? AND user_id = ?",
            (str(guild_id), str(user_id)),
        ).fetchone()
        if row and int(row[0] or 0) > 0 and now_ms - int(row[0]) < SAFARI_COOLDOWN_MS:
            raise CaptureError("El safari está en cooldown.")
        inv = _inventory(con, guild_id, user_id)
        if int(inv.get(ball, 0)) < 1:
            raise CaptureError("No te queda esa ball.")
        inv[ball] = int(inv[ball]) - 1
        if inv[ball] <= 0:
            del inv[ball]
        berry_bonus = 0.0
        cannot_flee = False
        double_rewards = False
        if berry:
            berry = berry.lower().strip()
            if int(inv.get(berry, 0)) < 1:
                raise CaptureError("No te queda esa baya.")
            inv[berry] = int(inv[berry]) - 1
            if inv[berry] <= 0:
                del inv[berry]
            if berry == "baya_frambu":
                berry_bonus = 0.15
            elif berry == "baya_latano":
                cannot_flee = True
            elif berry == "baya_pinia":
                double_rewards = True
        _save_inventory(con, guild_id, user_id, inv)
        con.execute(
            """INSERT INTO user_pokemon_cooldowns (guild_id, user_id, last_gym_attempt, last_explore_at, last_safari_at)
               VALUES (?, ?, 0, 0, ?)
               ON CONFLICT(guild_id, user_id) DO UPDATE SET last_safari_at = excluded.last_safari_at""",
            (str(guild_id), str(user_id), now_ms),
        )
        spec = species(species_id) if species_id else roll_encounter(region, rng)
        if spec is None:
            raise CaptureError("No hay especies en esa región.")
        rate = RATES.get(spec.get("rarity"), 0.5) * BALLS[ball]
        cap = 1.0
        if ball == "masterball" and spec.get("rarity") == "mitico":
            cap = 0.70
        elif ball == "masterball" and spec.get("rarity") == "legendario":
            cap = 0.85
        elif ball != "masterball" and spec.get("rarity") == "mitico":
            cap = 0.20
        elif ball != "masterball" and spec.get("rarity") == "legendario":
            cap = 0.30
        elif ball != "masterball":
            cap = 0.95
        chance = min(cap, rate + berry_bonus)
        success = _roll(rng) <= chance
        fled = False
        if not success and not cannot_flee:
            flee_chance = 0.50 if spec.get("rarity") in {"legendario", "mitico"} else 0.35
            fled = _roll(rng) < flee_chance
        pet_id = None
        coins = 0
        if success:
            cur = con.execute(
                """INSERT INTO user_pets
                   (guild_id, user_id, pet_type, name, level, exp, happiness, last_feed, last_pet, created_at, is_active)
                   VALUES (?, ?, ?, ?, 1, 0, 100, ?, ?, ?, 0)""",
                (str(guild_id), str(user_id), spec["id"], spec["name"], now_ms, now_ms, now_ms),
            )
            pet_id = int(cur.lastrowid)
            _register(con, guild_id, user_id, spec["id"], now_ms)
            coins = 400 if double_rewards else 200
            add_wallet(con, guild_id, user_id, coins, f"Captura de {spec['name']}")
        con.execute("COMMIT")
        return {"success": success, "fled": fled, "species_id": spec["id"], "pet_id": pet_id, "ball": ball, "coins": coins}
    except Exception:
        con.execute("ROLLBACK")
        raise


def evolve_pet(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    pet_id: int,
    *,
    stone: str | None = None,
) -> dict:
    from utils.nexo_pets import _register

    con.row_factory = sqlite3.Row
    con.execute("BEGIN IMMEDIATE")
    try:
        pet = con.execute(
            "SELECT * FROM user_pets WHERE id = ? AND guild_id = ? AND user_id = ?",
            (int(pet_id), str(guild_id), str(user_id)),
        ).fetchone()
        if pet is None:
            raise CaptureError("Ese Pokémon no es tuyo.")
        options = evolution_map().get(pet["pet_type"]) or []
        chosen = None
        inv = _inventory(con, guild_id, user_id)
        if stone:
            stone = stone.lower().strip()
            chosen = next((opt for opt in options if opt.get("trigger") == "stone" and opt.get("item") == stone), None)
            if chosen is None:
                raise CaptureError("Esa piedra no evoluciona a este Pokémon.")
            if int(inv.get(stone, 0)) < 1:
                raise CaptureError("No tienes esa piedra.")
        else:
            chosen = next((opt for opt in options if opt.get("trigger") == "level" and int(pet["level"]) >= int(opt.get("minLevel") or 1)), None)
            if chosen is None:
                raise CaptureError("Todavía no cumple la condición de evolución.")
        target = species(chosen["target"])
        if target is None:
            raise CaptureError("La especie de destino no está en el catálogo.")
        if stone:
            inv[stone] = int(inv[stone]) - 1
            if inv[stone] <= 0:
                del inv[stone]
            _save_inventory(con, guild_id, user_id, inv)
        con.execute(
            "UPDATE user_pets SET pet_type = ?, name = ? WHERE id = ? AND user_id = ?",
            (target["id"], target["name"], int(pet_id), str(user_id)),
        )
        _register(con, guild_id, user_id, target["id"], int(time.time() * 1000))
        con.execute("COMMIT")
        return {"from": pet["pet_type"], "to": target["id"]}
    except Exception:
        con.execute("ROLLBACK")
        raise
