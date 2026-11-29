"""Tables the Nexo engines need. Applied only to the database a caller passes in."""

from __future__ import annotations

import sqlite3

STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS economy (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        wallet INTEGER NOT NULL DEFAULT 0,
        bank INTEGER NOT NULL DEFAULT 0,
        earned INTEGER NOT NULL DEFAULT 0,
        lost INTEGER NOT NULL DEFAULT 0,
        week_earned INTEGER NOT NULL DEFAULT 0,
        week_id TEXT NOT NULL DEFAULT '',
        jailed_until INTEGER NOT NULL DEFAULT 0,
        inventory TEXT NOT NULL DEFAULT '{}',
        created_at INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    )""",
    """CREATE TABLE IF NOT EXISTS economy_transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        delta_wallet INTEGER NOT NULL DEFAULT 0,
        delta_bank INTEGER NOT NULL DEFAULT 0,
        net_delta INTEGER NOT NULL DEFAULT 0,
        new_wallet INTEGER NOT NULL DEFAULT 0,
        new_bank INTEGER NOT NULL DEFAULT 0,
        source TEXT NOT NULL,
        created_at INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS user_pets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        pet_type TEXT NOT NULL,
        name TEXT NOT NULL,
        level INTEGER NOT NULL DEFAULT 1,
        exp INTEGER NOT NULL DEFAULT 0,
        happiness INTEGER NOT NULL DEFAULT 100,
        last_feed INTEGER NOT NULL DEFAULT 0,
        last_pet INTEGER NOT NULL DEFAULT 0,
        on_expedition_until INTEGER NOT NULL DEFAULT 0,
        expedition_hours INTEGER NOT NULL DEFAULT 0,
        expedition_reward TEXT,
        created_at INTEGER NOT NULL,
        is_active INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS user_pokedex (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        species_id TEXT NOT NULL,
        caught_at INTEGER NOT NULL,
        PRIMARY KEY (guild_id, user_id, species_id)
    )""",
    """CREATE TABLE IF NOT EXISTS user_gym_badges (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        badge_id TEXT NOT NULL,
        beaten_at INTEGER NOT NULL,
        PRIMARY KEY (guild_id, user_id, badge_id)
    )""",
    """CREATE TABLE IF NOT EXISTS user_gym_cooldowns (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        leader_id TEXT NOT NULL,
        last_beaten_at INTEGER NOT NULL,
        PRIMARY KEY (guild_id, user_id, leader_id)
    )""",
    """CREATE TABLE IF NOT EXISTS user_pokemon_cooldowns (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        last_gym_attempt INTEGER NOT NULL DEFAULT 0,
        last_explore_at INTEGER NOT NULL DEFAULT 0,
        last_safari_at INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    )""",
    """CREATE TABLE IF NOT EXISTS pokemon_raids (
        guild_id TEXT NOT NULL,
        raid_id TEXT NOT NULL,
        boss_species_id TEXT NOT NULL,
        boss_name TEXT NOT NULL,
        max_hp INTEGER NOT NULL,
        current_hp INTEGER NOT NULL,
        level INTEGER NOT NULL DEFAULT 70,
        reward_coins INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'active',
        started_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        PRIMARY KEY (guild_id, raid_id)
    )""",
    """CREATE TABLE IF NOT EXISTS pokemon_raid_attacks (
        guild_id TEXT NOT NULL,
        raid_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        pet_id INTEGER NOT NULL,
        damage INTEGER NOT NULL,
        last_attack_at INTEGER NOT NULL,
        total_attacks INTEGER NOT NULL DEFAULT 1,
        PRIMARY KEY (guild_id, raid_id, user_id)
    )""",
    """CREATE TABLE IF NOT EXISTS rpg_players (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        class TEXT NOT NULL,
        level INTEGER NOT NULL DEFAULT 1,
        xp INTEGER NOT NULL DEFAULT 0,
        hp INTEGER NOT NULL,
        max_hp INTEGER NOT NULL,
        attack INTEGER NOT NULL,
        defense INTEGER NOT NULL,
        speed INTEGER NOT NULL,
        potions INTEGER NOT NULL DEFAULT 1,
        wins INTEGER NOT NULL DEFAULT 0,
        losses INTEGER NOT NULL DEFAULT 0,
        dungeon_floor INTEGER NOT NULL DEFAULT 1,
        clan_id INTEGER,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        last_battle_at INTEGER NOT NULL DEFAULT 0,
        last_dungeon_at INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    )""",
    """CREATE TABLE IF NOT EXISTS idle_rpg_players (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        hero_name TEXT NOT NULL,
        hero_class TEXT NOT NULL,
        level INTEGER NOT NULL DEFAULT 1,
        xp INTEGER NOT NULL DEFAULT 0,
        floor INTEGER NOT NULL DEFAULT 1,
        max_floor INTEGER NOT NULL DEFAULT 1,
        ascensions INTEGER NOT NULL DEFAULT 0,
        astral_shards INTEGER NOT NULL DEFAULT 0,
        arcane_dust INTEGER NOT NULL DEFAULT 0,
        equipment TEXT NOT NULL DEFAULT '{}',
        last_claim_at INTEGER NOT NULL,
        created_at INTEGER NOT NULL,
        PRIMARY KEY (guild_id, user_id)
    )""",
    """CREATE TABLE IF NOT EXISTS ticket_ai_memory (
        ticket_id INTEGER PRIMARY KEY,
        summary TEXT,
        facts TEXT,
        last_provider TEXT,
        last_model TEXT,
        turn_count INTEGER NOT NULL DEFAULT 0,
        updated_at INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS nexo_backup_files (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        path TEXT NOT NULL,
        created_by TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        restored_at INTEGER
    )""",
    """CREATE TABLE IF NOT EXISTS cases (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        case_id INTEGER NOT NULL,
        type TEXT NOT NULL,
        user_id TEXT NOT NULL,
        moderator_id TEXT NOT NULL,
        reason TEXT,
        created_at INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS levels (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        xp INTEGER NOT NULL DEFAULT 0,
        level INTEGER NOT NULL DEFAULT 0,
        messages INTEGER NOT NULL DEFAULT 0,
        voice_seconds INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    )""",
    """CREATE TABLE IF NOT EXISTS nexo_minigame_settlements (
        game_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        settled_at INTEGER NOT NULL
    )""",
)


def ensure_runtime_schema(con: sqlite3.Connection) -> None:
    for stmt in STATEMENTS:
        con.execute(stmt)
    con.commit()
