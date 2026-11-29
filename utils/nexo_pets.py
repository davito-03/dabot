"""Pokémon ownership operations that must stay consistent with Nexo.

Trade swaps both owners, registers the Pokédex and applies trade evolutions
inside one transaction. A failed step leaves both Pokémon with their original
trainer. The catalog and evolution map are the extracts of Nexo's data files.
"""

from __future__ import annotations

import json
import sqlite3
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_CATALOG = _ROOT / "configs" / "nexo_pokemon_catalog.json"
_TRADES = _ROOT / "configs" / "nexo_trade_evolutions.json"


class PetError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@lru_cache(maxsize=1)
def catalog() -> dict[str, dict[str, Any]]:
    if not _CATALOG.exists():
        return {}
    return json.loads(_CATALOG.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def trade_evolutions() -> dict[str, str]:
    if not _TRADES.exists():
        return {}
    return json.loads(_TRADES.read_text(encoding="utf-8"))


def species(species_id: str) -> dict[str, Any] | None:
    return catalog().get(str(species_id).lower())


def _display_name(pet_name: str, current: dict[str, Any], evolved: dict[str, Any]) -> str:
    low = pet_name.lower()
    if low == str(current.get("name", "")).lower() or low == str(current.get("pokemonName", "")).lower():
        return str(evolved.get("name") or evolved.get("pokemonName") or pet_name)
    return pet_name


def _register(con: sqlite3.Connection, guild_id: str, user_id: str, species_id: str, now_ms: int) -> None:
    con.execute(
        """INSERT OR IGNORE INTO user_pokedex (guild_id, user_id, species_id, caught_at)
           VALUES (?, ?, ?, ?)""",
        (str(guild_id), str(user_id), species_id.lower().strip(), now_ms),
    )


def list_pets(con: sqlite3.Connection, guild_id: str, user_id: str) -> list[sqlite3.Row]:
    con.row_factory = sqlite3.Row
    return list(
        con.execute(
            """SELECT * FROM user_pets
               WHERE guild_id = ? AND user_id = ?
               ORDER BY is_active DESC, level DESC, id ASC""",
            (str(guild_id), str(user_id)),
        )
    )


def pokedex(con: sqlite3.Connection, guild_id: str, user_id: str) -> list[str]:
    rows = con.execute(
        """SELECT species_id FROM user_pokedex
           WHERE guild_id = ? AND user_id = ? ORDER BY species_id""",
        (str(guild_id), str(user_id)),
    ).fetchall()
    return [r[0] for r in rows]


def execute_trade(
    con: sqlite3.Connection,
    guild_id: str,
    user1_id: str,
    pet1_id: int,
    user2_id: str,
    pet2_id: int,
) -> dict[str, Any]:
    if str(user1_id) == str(user2_id):
        raise PetError("Un entrenador no puede intercambiar consigo mismo.")
    if int(pet1_id) == int(pet2_id):
        raise PetError("Hay que elegir dos Pokémon distintos.")
    con.execute("BEGIN IMMEDIATE")
    try:
        con.row_factory = sqlite3.Row
        pet1 = con.execute(
            "SELECT * FROM user_pets WHERE id = ? AND guild_id = ? AND user_id = ?",
            (int(pet1_id), str(guild_id), str(user1_id)),
        ).fetchone()
        pet2 = con.execute(
            "SELECT * FROM user_pets WHERE id = ? AND guild_id = ? AND user_id = ?",
            (int(pet2_id), str(guild_id), str(user2_id)),
        ).fetchone()
        if pet1 is None or pet2 is None:
            raise PetError("Uno de los Pokémon ya no pertenece a ese entrenador.")
        sp1 = species(pet1["pet_type"])
        sp2 = species(pet2["pet_type"])
        if sp1 is None or sp2 is None:
            raise PetError("No se reconoce la especie de uno de los Pokémon.")
        moved1 = con.execute(
            "UPDATE user_pets SET user_id = ?, is_active = 0 WHERE id = ? AND guild_id = ? AND user_id = ?",
            (str(user2_id), int(pet1["id"]), str(guild_id), str(user1_id)),
        )
        moved2 = con.execute(
            "UPDATE user_pets SET user_id = ?, is_active = 0 WHERE id = ? AND guild_id = ? AND user_id = ?",
            (str(user1_id), int(pet2["id"]), str(guild_id), str(user2_id)),
        )
        if moved1.rowcount != 1 or moved2.rowcount != 1:
            raise PetError("El intercambio chocó con otro movimiento y se ha cancelado.")
        now = int(time.time() * 1000)
        _register(con, guild_id, user2_id, sp1["id"], now)
        _register(con, guild_id, user1_id, sp2["id"], now)
        evolved: dict[str, str] = {}
        evo = trade_evolutions()
        for pet, spec, new_owner in (
            (pet1, sp1, user2_id),
            (pet2, sp2, user1_id),
        ):
            target = evo.get(str(spec["id"]))
            if not target:
                continue
            evolved_spec = species(target)
            if evolved_spec is None:
                continue
            new_name = _display_name(pet["name"], spec, evolved_spec)
            con.execute(
                "UPDATE user_pets SET pet_type = ?, name = ? WHERE id = ? AND guild_id = ?",
                (evolved_spec["id"], new_name, int(pet["id"]), str(guild_id)),
            )
            _register(con, guild_id, new_owner, evolved_spec["id"], now)
            evolved[str(pet["id"])] = evolved_spec["id"]
        owners = {
            int(r[0]): r[1]
            for r in con.execute(
                "SELECT id, user_id FROM user_pets WHERE id IN (?, ?)",
                (int(pet1["id"]), int(pet2["id"])),
            )
        }
        if owners.get(int(pet1["id"])) != str(user2_id) or owners.get(int(pet2["id"])) != str(user1_id):
            raise PetError("La propiedad quedó inconsistente y se ha revertido.")
        con.execute("COMMIT")
        return {
            "pet1_id": int(pet1["id"]),
            "pet2_id": int(pet2["id"]),
            "pet1_owner": str(user2_id),
            "pet2_owner": str(user1_id),
            "evolved": evolved,
        }
    except Exception:
        con.execute("ROLLBACK")
        raise
