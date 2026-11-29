"""RPG battles with the coin ranges from Nexo's low-level monster table.

Cross-system bonuses are not applied. The coin credit and the win counter
commit together, so a failed write does not leave a victory without loot or
loot without a victory.
"""

from __future__ import annotations

import random
import sqlite3
import time

from utils.nexo_domain import require_nexocoin_guild
from utils.nexo_ledger import add_wallet

CLASSES = {
    "guerrero": {"hp": 120, "attack": 18, "defense": 14, "speed": 9},
    "mago": {"hp": 85, "attack": 24, "defense": 8, "speed": 11},
    "picaro": {"hp": 90, "attack": 20, "defense": 9, "speed": 16},
}
STARTER = {
    "name": "Slime Ácido",
    "hp": 60,
    "attack": 11,
    "defense": 5,
    "xp": 45,
    "coins": (15, 35),
}


class RpgError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def xp_for_level(level: int) -> int:
    return int(100 * (1.32 ** (level - 1)))


def ensure_player(con: sqlite3.Connection, guild_id: str, user_id: str, cls: str = "guerrero") -> None:
    stats = CLASSES[cls]
    now = int(time.time() * 1000)
    con.execute(
        """INSERT OR IGNORE INTO rpg_players
           (guild_id, user_id, class, level, xp, hp, max_hp, attack, defense, speed, potions,
            wins, losses, dungeon_floor, created_at, updated_at, last_battle_at, last_dungeon_at)
           VALUES (?, ?, ?, 1, 0, ?, ?, ?, ?, ?, 1, 0, 0, 1, ?, ?, 0, 0)""",
        (str(guild_id), str(user_id), cls, stats["hp"], stats["hp"], stats["attack"], stats["defense"], stats["speed"], now, now),
    )


def battle(con: sqlite3.Connection, guild_id: str, user_id: str, *, rng: random.Random | None = None) -> dict:
    guild_id = require_nexocoin_guild(guild_id)
    rng = rng or random.Random()
    con.row_factory = sqlite3.Row
    con.execute("BEGIN IMMEDIATE")
    try:
        ensure_player(con, guild_id, user_id)
        player = con.execute(
            "SELECT * FROM rpg_players WHERE guild_id = ? AND user_id = ?",
            (str(guild_id), str(user_id)),
        ).fetchone()
        monster = STARTER
        player_hp = int(player["hp"])
        monster_hp = monster["hp"]
        for _ in range(10):
            damage = max(6, int((int(player["attack"]) - monster["defense"] * 0.5) * (0.85 + rng.random() * 0.3)))
            monster_hp -= damage
            if monster_hp <= 0:
                break
            taken = max(4, int((monster["attack"] - int(player["defense"]) * 0.5) * (0.85 + rng.random() * 0.3)))
            player_hp = max(0, player_hp - taken)
            if player_hp <= 0:
                break
        won = monster_hp <= 0 and player_hp > 0
        coins = 0
        xp = 0
        level = int(player["level"])
        xp_total = int(player["xp"])
        wins = int(player["wins"])
        losses = int(player["losses"])
        if won:
            wins += 1
            xp = monster["xp"]
            coins = monster["coins"][0] + rng.randint(0, monster["coins"][1] - monster["coins"][0])
            xp_total += xp
            while xp_total >= xp_for_level(level):
                xp_total -= xp_for_level(level)
                level += 1
            add_wallet(con, guild_id, user_id, coins, f"RPG {monster['name']}")
        else:
            losses += 1
        con.execute(
            """UPDATE rpg_players
               SET hp = ?, level = ?, xp = ?, wins = ?, losses = ?, updated_at = ?, last_battle_at = ?
               WHERE guild_id = ? AND user_id = ?""",
            (max(1, player_hp), level, xp_total, wins, losses, int(time.time() * 1000), int(time.time() * 1000), str(guild_id), str(user_id)),
        )
        con.execute("COMMIT")
        return {"won": won, "coins": coins, "xp": xp, "level": level}
    except Exception:
        con.execute("ROLLBACK")
        raise
