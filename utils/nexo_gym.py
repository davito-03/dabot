"""Gyms, the champion league and raids.

Rewards follow Nexo: a gym pays its listed coins on a win and then locks that
leader for 24 hours and any gym for 25 minutes. The 10,000,000 champion prize
is paid only when the champion badge is inserted. A raid pays each contributor
once, when the conditional update is the one that drops the boss to zero.
"""

from __future__ import annotations

import json
import sqlite3
import time
from functools import lru_cache
from pathlib import Path

from utils.nexo_domain import require_nexocoin_guild
from utils.nexo_ledger import add_wallet
from utils.nexo_pets import species

GYM_ATTEMPT_MS = 25 * 60 * 1000
GYM_LEADER_MS = 24 * 60 * 60 * 1000
RAID_ATTACK_MS = 10 * 60 * 1000
CHAMPION_COINS = 10_000_000
ELITE_FOUR = ("lorelei_suprema", "bruno_supremo", "agatha_suprema", "lance_supremo")
LEAGUE = (
    {"id": "lorelei_suprema", "name": "Lorelei", "hp": 680, "atk": 370},
    {"id": "bruno_supremo", "name": "Bruno", "hp": 720, "atk": 400},
    {"id": "agatha_suprema", "name": "Agatha", "hp": 640, "atk": 390},
    {"id": "lance_supremo", "name": "Lance", "hp": 760, "atk": 420},
)
_LEADERS = Path(__file__).resolve().parents[1] / "configs" / "nexo_gym_leaders.json"


class GymError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@lru_cache(maxsize=1)
def leaders() -> dict[str, dict]:
    data = json.loads(_LEADERS.read_text(encoding="utf-8"))
    return {row["id"]: row for row in data}


_STRONG = {
    "agua": {"fuego", "tierra", "roca"},
    "fuego": {"planta", "hielo", "bicho", "acero"},
    "planta": {"agua", "tierra", "roca"},
    "electrico": {"agua", "volador"},
    "lucha": {"normal", "hielo", "roca", "siniestro", "acero"},
    "roca": {"fuego", "hielo", "volador", "bicho"},
}
_WEAK = {
    "agua": {"electrico", "planta"},
    "fuego": {"agua", "tierra", "roca"},
    "planta": {"fuego", "hielo", "veneno", "volador", "bicho"},
    "electrico": {"tierra"},
    "normal": {"lucha"},
    "roca": {"agua", "planta", "lucha", "tierra", "acero"},
}


def _effectiveness(attacker: list, defender: list) -> float:
    mult = 1.0
    for attack in attacker or ["normal"]:
        chart_s = _STRONG.get(attack, set())
        chart_w = _WEAK.get(attack, set())
        for defense in defender or ["normal"]:
            if defense in chart_s:
                mult *= 1.5
            if defense in chart_w:
                mult *= 0.67
    if mult >= 1.4:
        return 1.5
    if mult <= 0.7:
        return 0.67
    return 1.0


def _player_fighter(pet) -> dict:
    spec = species(pet["pet_type"]) or {}
    level = int(pet["level"])
    return {
        "name": pet["name"],
        "types": spec.get("types") or ["normal"],
        "maxHp": round(int(spec.get("baseHp") or 100) + level * 9.5),
        "currentHp": round(int(spec.get("baseHp") or 100) + level * 9.5),
        "atk": round(int(spec.get("baseAtk") or 50) + level * 3),
        "def": round(int(spec.get("baseDef") or 40) + level * 2.5),
        "spd": round(int(spec.get("baseSpd") or 50) + level * 2.5),
        "moveName": spec.get("skillName") or "Placaje",
    }


def _enemy_fighter(species_id: str, level: int, explicit: dict | None = None) -> dict:
    if explicit and explicit.get("hp"):
        spec = species(species_id) or {}
        return {
            "name": spec.get("name") or species_id,
            "types": spec.get("types") or ["normal"],
            "maxHp": int(explicit["hp"]),
            "currentHp": int(explicit["hp"]),
            "atk": int(explicit["atk"]),
            "def": int(explicit["def"]),
            "spd": int(explicit["spd"]),
            "moveName": spec.get("skillName") or "Placaje",
            "level": level,
        }
    spec = species(species_id) or {}
    return {
        "name": spec.get("name") or species_id,
        "types": spec.get("types") or ["normal"],
        "maxHp": round(int(spec.get("baseHp") or 80) * 0.9 + level * 8.5),
        "currentHp": round(int(spec.get("baseHp") or 80) * 0.9 + level * 8.5),
        "atk": round(int(spec.get("baseAtk") or 40) * 0.75 + level * 2.8),
        "def": round(int(spec.get("baseDef") or 40) * 0.75 + level * 2.4),
        "spd": round(int(spec.get("baseSpd") or 40) * 0.75 + level * 2.4),
        "moveName": spec.get("skillName") or "Placaje",
        "level": level,
    }


def stage_battle(player_team: list[dict], enemy_team: list[dict], *, rng=None) -> str:
    """Same turn order and damage formula as Nexo's simulateGymStageBattle."""
    import random

    roll = rng.random if rng is not None else random.random
    enemies = [dict(mon) for mon in enemy_team]
    players = player_team
    p_idx = next((i for i, mon in enumerate(players) if mon["currentHp"] > 0), -1)
    e_idx = next((i for i, mon in enumerate(enemies) if mon["currentHp"] > 0), -1)
    turn = 1
    while p_idx != -1 and e_idx != -1 and turn <= 50:
        player = players[p_idx]
        enemy = enemies[e_idx]
        player_first = player["spd"] >= enemy["spd"] or roll() < 0.35
        pairs = ((player, enemy, True), (enemy, player, False)) if player_first else ((enemy, player, False), (player, enemy, True))
        for attacker, defender, attacker_is_player in pairs:
            if attacker["currentHp"] <= 0 or defender["currentHp"] <= 0:
                continue
            mult = _effectiveness(attacker["types"], defender["types"])
            crit = 1.5 if roll() < 0.12 else 1.0
            damage = max(15, round(((attacker["atk"] * 1.25) - (defender["def"] * 0.45)) * mult * crit * (0.85 + roll() * 0.3)))
            defender["currentHp"] = max(0, defender["currentHp"] - damage)
        p_idx = next((i for i, mon in enumerate(players) if mon["currentHp"] > 0), -1)
        e_idx = next((i for i, mon in enumerate(enemies) if mon["currentHp"] > 0), -1)
        turn += 1
    return "player" if any(mon["currentHp"] > 0 for mon in players) else "enemy"


def _clear_gym(pets, leader: dict) -> bool:
    player = [_player_fighter(pet) for pet in pets]
    stages = list(leader.get("trainers") or []) + [{"name": leader["name"], "team": leader.get("team") or []}]
    for stage in stages:
        enemies = [_enemy_fighter(mon["species"], int(mon["level"])) for mon in stage.get("team") or []]
        if not enemies:
            continue
        if stage_battle(player, enemies) != "player":
            return False
        for mon in player:
            if mon["currentHp"] > 0:
                mon["currentHp"] = mon["maxHp"]
    return True


def challenge_gym(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    leader_id: str,
    pet_id: int,
    *,
    now_ms: int | None = None,
) -> dict:
    con.row_factory = sqlite3.Row
    guild_id = require_nexocoin_guild(guild_id)
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    leader = leaders().get(leader_id)
    if leader is None:
        raise GymError("Ese líder no existe.")
    con.execute("BEGIN IMMEDIATE")
    try:
        cool = con.execute(
            "SELECT last_gym_attempt FROM user_pokemon_cooldowns WHERE guild_id = ? AND user_id = ?",
            (str(guild_id), str(user_id)),
        ).fetchone()
        if cool and int(cool[0] or 0) and now_ms - int(cool[0]) < GYM_ATTEMPT_MS:
            raise GymError("Debes descansar antes de otro gimnasio.")
        beaten = con.execute(
            """SELECT last_beaten_at FROM user_gym_cooldowns
               WHERE guild_id = ? AND user_id = ? AND leader_id = ?""",
            (str(guild_id), str(user_id), leader_id),
        ).fetchone()
        if beaten and now_ms - int(beaten[0]) < GYM_LEADER_MS:
            raise GymError("Ya has derrotado a este líder hoy.")
        pets = con.execute(
            """SELECT * FROM user_pets WHERE guild_id = ? AND user_id = ?
               ORDER BY CASE WHEN id = ? THEN 0 ELSE 1 END, is_active DESC, level DESC, id ASC
               LIMIT 6""",
            (str(guild_id), str(user_id), int(pet_id)),
        ).fetchall()
        if not pets or int(pets[0]["id"]) != int(pet_id):
            raise GymError("Ese Pokémon no es tuyo.")
        won = _clear_gym(pets, leader)
        con.execute(
            """INSERT INTO user_pokemon_cooldowns (guild_id, user_id, last_gym_attempt, last_explore_at, last_safari_at)
               VALUES (?, ?, ?, 0, 0)
               ON CONFLICT(guild_id, user_id) DO UPDATE SET last_gym_attempt = excluded.last_gym_attempt""",
            (str(guild_id), str(user_id), now_ms),
        )
        paid = 0
        if won:
            con.execute(
                """INSERT INTO user_gym_cooldowns (guild_id, user_id, leader_id, last_beaten_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(guild_id, user_id, leader_id) DO UPDATE SET last_beaten_at = excluded.last_beaten_at""",
                (str(guild_id), str(user_id), leader_id, now_ms),
            )
            con.execute(
                """INSERT OR IGNORE INTO user_gym_badges (guild_id, user_id, badge_id, beaten_at)
                   VALUES (?, ?, ?, ?)""",
                (str(guild_id), str(user_id), leader["badgeId"], now_ms),
            )
            paid = int(leader["rewardCoins"])
            add_wallet(con, guild_id, user_id, paid, f"Gimnasio {leader['name']}")
        con.execute("COMMIT")
        return {"won": won, "paid": paid, "leader": leader["id"]}
    except Exception:
        con.execute("ROLLBACK")
        raise


def finish_league(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    *,
    now_ms: int | None = None,
) -> dict:
    """Pay the champion prize once. The caller has already won the four matches."""
    guild_id = require_nexocoin_guild(guild_id)
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    con.execute("BEGIN IMMEDIATE")
    try:
        marks = ",".join("?" for _ in ELITE_FOUR)
        beaten = con.execute(
            f"""SELECT COUNT(*) FROM user_gym_badges
                WHERE guild_id = ? AND user_id = ? AND badge_id IN ({marks})""",
            (str(guild_id), str(user_id), *ELITE_FOUR),
        ).fetchone()[0]
        if int(beaten) < len(ELITE_FOUR):
            con.execute("ROLLBACK")
            return {"paid": 0, "already": False, "missing": len(ELITE_FOUR) - int(beaten)}
        inserted = con.execute(
            """INSERT OR IGNORE INTO user_gym_badges (guild_id, user_id, badge_id, beaten_at)
               VALUES (?, ?, 'liga_campeon', ?)""",
            (str(guild_id), str(user_id), now_ms),
        )
        paid = 0
        if inserted.rowcount == 1:
            paid = CHAMPION_COINS
            add_wallet(con, guild_id, user_id, paid, "Gran Premio de Campeón de la Liga Pokémon")
        con.execute("COMMIT")
        return {"paid": paid, "already": paid == 0}
    except Exception:
        con.execute("ROLLBACK")
        raise


def attack_raid(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    pet_id: int,
    *,
    now_ms: int | None = None,
    raid_id: str | None = None,
) -> dict:
    guild_id = require_nexocoin_guild(guild_id)
    con.row_factory = sqlite3.Row
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    con.execute("BEGIN IMMEDIATE")
    try:
        if raid_id is None:
            raid = con.execute(
                """SELECT * FROM pokemon_raids
                   WHERE guild_id = ? AND status = 'active' ORDER BY started_at DESC LIMIT 1""",
                (str(guild_id),),
            ).fetchone()
        else:
            raid = con.execute(
                "SELECT * FROM pokemon_raids WHERE guild_id = ? AND raid_id = ?",
                (str(guild_id), raid_id),
            ).fetchone()
        if raid is None or raid["status"] != "active" or int(raid["current_hp"]) <= 0:
            raise GymError("No hay una incursión activa.")
        if int(raid["expires_at"]) < now_ms:
            con.execute(
                "UPDATE pokemon_raids SET status = 'expired' WHERE guild_id = ? AND raid_id = ? AND status = 'active'",
                (str(guild_id), raid["raid_id"]),
            )
            raise GymError("La incursión ha expirado.")
        prev = con.execute(
            """SELECT last_attack_at FROM pokemon_raid_attacks
               WHERE guild_id = ? AND raid_id = ? AND user_id = ?""",
            (str(guild_id), raid["raid_id"], str(user_id)),
        ).fetchone()
        if prev and now_ms - int(prev[0]) < RAID_ATTACK_MS:
            raise GymError("Tu Pokémon está exhausto.")
        pet = con.execute(
            "SELECT * FROM user_pets WHERE id = ? AND guild_id = ? AND user_id = ?",
            (int(pet_id), str(guild_id), str(user_id)),
        ).fetchone()
        if pet is None:
            raise GymError("Ese Pokémon no es tuyo.")
        spec = species(pet["pet_type"]) or {}
        damage = int(spec.get("baseAtk") or 40) * 4 + int(pet["level"]) * 35
        defeated = con.execute(
            """UPDATE pokemon_raids
               SET current_hp = MAX(0, current_hp - ?),
                   status = CASE WHEN current_hp - ? <= 0 THEN 'defeated' ELSE status END
               WHERE guild_id = ? AND raid_id = ? AND status = 'active' AND current_hp > 0""",
            (damage, damage, str(guild_id), raid["raid_id"]),
        )
        if defeated.rowcount != 1:
            raise GymError("La incursión ya no acepta ataques.")
        con.execute(
            """INSERT INTO pokemon_raid_attacks
               (guild_id, raid_id, user_id, pet_id, damage, last_attack_at, total_attacks)
               VALUES (?, ?, ?, ?, ?, ?, 1)
               ON CONFLICT(guild_id, raid_id, user_id) DO UPDATE SET
                 damage = damage + excluded.damage,
                 total_attacks = total_attacks + 1,
                 last_attack_at = excluded.last_attack_at,
                 pet_id = excluded.pet_id""",
            (str(guild_id), raid["raid_id"], str(user_id), int(pet_id), damage, now_ms),
        )
        state = con.execute(
            "SELECT current_hp, status, reward_coins FROM pokemon_raids WHERE guild_id = ? AND raid_id = ?",
            (str(guild_id), raid["raid_id"]),
        ).fetchone()
        paid = []
        if state["status"] == "defeated":
            rows = con.execute(
                """SELECT user_id, damage FROM pokemon_raid_attacks
                   WHERE guild_id = ? AND raid_id = ? ORDER BY damage DESC""",
                (str(guild_id), raid["raid_id"]),
            ).fetchall()
            total = sum(int(r["damage"]) for r in rows) or 1
            for row in rows:
                share = int(row["damage"]) / total
                coins = max(10_000, round(int(state["reward_coins"]) * share))
                add_wallet(con, guild_id, row["user_id"], coins, f"Recompensa de Incursión: {raid['boss_name']}")
                paid.append({"user_id": row["user_id"], "coins": coins})
        con.execute("COMMIT")
        return {"damage": damage, "defeated": state["status"] == "defeated", "paid": paid, "hp": int(state["current_hp"])}
    except Exception:
        con.execute("ROLLBACK")
        raise
