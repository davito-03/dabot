"""utils/economy/schema.py - Complete DDL statements and versioned schema management for Dabot Economy."""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

logger = logging.getLogger("Dabot.Economy.Schema")

SCHEMA_VERSION = 3

ECONOMY_ONLY_TABLE_NAMES = [
    "economy_configs",
    "economy",
    "economy_transactions",
    "idempotent_operations",
    "loans",
    "bank_fixed_deposits",
    "lottery",
    "shop_items",
    "shop_overrides",
    "user_inventory",
    "item_daily_purchases",
    "market_listings",
    "auctions",
    "p2p_offers",
    "asset_prices",
    "user_portfolio",
    "daily_dividends_log",
    "crypto_miners",
    "tax_runs",
    "user_cards",
    "card_trades",
    "collection_claims",
    "casino_jackpot",
    "casino_active_tables",
    "user_pets",
    "user_pokedex",
    "user_missions",
    "user_achievements",
    "user_titles",
    "user_title_equipped",
    "bank_heists",
    "heist_target_security",
    "user_heist_profiles",
    "user_heist_roles",
    "user_heist_relics",
    "gangs",
    "gang_members",
    "gang_upgrades",
    "gang_territories",
    "gang_territory_influence",
    "gang_contracts",
    "gang_transactions",
    "police_officers",
    "properties",
    "user_jobs",
    "user_job_cooldowns",
    "trading_orders",
    "trading_futures",
]

DDL_STATEMENTS = [
    # -------------------------------------------------------------------------
    # 1. Guild Configuration & Isolation
    # -------------------------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS economy_configs (
        guild_id TEXT PRIMARY KEY,
        enabled INTEGER NOT NULL DEFAULT 1,
        currency_name TEXT NOT NULL DEFAULT 'langostitas',
        currency_singular TEXT NOT NULL DEFAULT 'langostita',
        currency_symbol TEXT NOT NULL DEFAULT '🦞',
        daily_reward INTEGER NOT NULL DEFAULT 250,
        daily_streak_bonus INTEGER NOT NULL DEFAULT 25,
        weekly_reward INTEGER NOT NULL DEFAULT 1500,
        work_min INTEGER NOT NULL DEFAULT 50,
        work_max INTEGER NOT NULL DEFAULT 150,
        work_cooldown INTEGER NOT NULL DEFAULT 3600,
        crime_min INTEGER NOT NULL DEFAULT 150,
        crime_max INTEGER NOT NULL DEFAULT 400,
        crime_cooldown INTEGER NOT NULL DEFAULT 7200,
        rob_cooldown INTEGER NOT NULL DEFAULT 14400,
        rob_min_target_balance INTEGER NOT NULL DEFAULT 200,
        rob_max_percent REAL NOT NULL DEFAULT 0.25,
        market_tax_rate REAL NOT NULL DEFAULT 0.05,
        transfer_tax_rate REAL NOT NULL DEFAULT 0.0,
        bank_initial_capacity INTEGER NOT NULL DEFAULT 50000,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    );
    """,

    # -------------------------------------------------------------------------
    # 2. Balances, Ledger & Idempotency
    # -------------------------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS economy (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        wallet INTEGER NOT NULL DEFAULT 0,
        bank INTEGER NOT NULL DEFAULT 0,
        last_work INTEGER NOT NULL DEFAULT 0,
        last_daily INTEGER NOT NULL DEFAULT 0,
        last_weekly INTEGER NOT NULL DEFAULT 0,
        last_crime INTEGER NOT NULL DEFAULT 0,
        last_rob INTEGER NOT NULL DEFAULT 0,
        last_fish INTEGER NOT NULL DEFAULT 0,
        last_hunt INTEGER NOT NULL DEFAULT 0,
        last_beg INTEGER NOT NULL DEFAULT 0,
        daily_streak INTEGER NOT NULL DEFAULT 0,
        earned INTEGER NOT NULL DEFAULT 0,
        lost INTEGER NOT NULL DEFAULT 0,
        week_earned INTEGER NOT NULL DEFAULT 0,
        week_id TEXT NOT NULL DEFAULT '',
        jailed_until INTEGER NOT NULL DEFAULT 0,
        inventory TEXT NOT NULL DEFAULT '{}',
        created_at INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_eco_wallet ON economy (guild_id, wallet DESC);",
    "CREATE INDEX IF NOT EXISTS idx_eco_bank ON economy (guild_id, bank DESC);",
    "CREATE INDEX IF NOT EXISTS idx_eco_net ON economy (guild_id, wallet DESC, bank DESC);",

    """
    CREATE TABLE IF NOT EXISTS economy_transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        delta_wallet INTEGER NOT NULL DEFAULT 0,
        delta_bank INTEGER NOT NULL DEFAULT 0,
        net_delta INTEGER NOT NULL DEFAULT 0,
        new_wallet INTEGER NOT NULL DEFAULT 0,
        new_bank INTEGER NOT NULL DEFAULT 0,
        source TEXT NOT NULL,
        reference_id TEXT NOT NULL DEFAULT '',
        created_at INTEGER NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_eco_tx_guild_user ON economy_transactions (guild_id, user_id, created_at DESC);",
    "CREATE INDEX IF NOT EXISTS idx_eco_tx_guild_source ON economy_transactions (guild_id, source, created_at DESC);",

    """
    CREATE TABLE IF NOT EXISTS idempotent_operations (
        guild_id TEXT NOT NULL,
        operation_key TEXT NOT NULL,
        user_id TEXT NOT NULL,
        action TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        result_json TEXT NOT NULL DEFAULT '{}',
        created_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        PRIMARY KEY (guild_id, operation_key)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_idempotent_expires ON idempotent_operations (expires_at);",

    # -------------------------------------------------------------------------
    # 3. Store, Inventory & P2P Commerce
    # -------------------------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS shop_items (
        guild_id TEXT NOT NULL,
        item_id TEXT NOT NULL,
        name TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        price INTEGER NOT NULL,
        category TEXT NOT NULL DEFAULT 'general',
        type TEXT NOT NULL DEFAULT 'role',
        emoji TEXT NOT NULL DEFAULT '📦',
        role_id TEXT,
        stock INTEGER NOT NULL DEFAULT -1,
        max_per_user INTEGER NOT NULL DEFAULT -1,
        daily_limit INTEGER NOT NULL DEFAULT -1,
        is_consumable INTEGER NOT NULL DEFAULT 1,
        unique_own INTEGER NOT NULL DEFAULT 0,
        effect_json TEXT NOT NULL DEFAULT '{}',
        created_by TEXT,
        created_at INTEGER NOT NULL,
        PRIMARY KEY (guild_id, item_id)
    );
    """,

    """
    CREATE TABLE IF NOT EXISTS user_inventory (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        item_id TEXT NOT NULL,
        quantity INTEGER NOT NULL DEFAULT 0,
        updated_at INTEGER NOT NULL,
        PRIMARY KEY (guild_id, user_id, item_id)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_inventory_lookup ON user_inventory (guild_id, user_id);",

    """
    CREATE TABLE IF NOT EXISTS item_daily_purchases (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        item_id TEXT NOT NULL,
        date_key TEXT NOT NULL,
        count INTEGER NOT NULL DEFAULT 0,
        amount INTEGER NOT NULL DEFAULT 0,
        updated_at INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, item_id, date_key)
    );
    """,

    """
    CREATE TABLE IF NOT EXISTS market_listings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        seller_id TEXT NOT NULL,
        item_id TEXT NOT NULL,
        quantity INTEGER NOT NULL DEFAULT 0,
        qty INTEGER NOT NULL DEFAULT 0,
        price_per_unit INTEGER NOT NULL DEFAULT 0,
        price INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'active',
        created_at INTEGER NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_market_active ON market_listings (guild_id, status, created_at DESC);",

    """
    CREATE TABLE IF NOT EXISTS p2p_offers (
        id TEXT PRIMARY KEY,
        guild_id TEXT NOT NULL,
        sender_id TEXT NOT NULL,
        target_id TEXT NOT NULL,
        type TEXT NOT NULL DEFAULT 'sell',
        item_id TEXT NOT NULL DEFAULT '',
        quantity INTEGER NOT NULL DEFAULT 1,
        price INTEGER NOT NULL DEFAULT 0,
        sender_items TEXT NOT NULL DEFAULT '{}',
        sender_cash INTEGER NOT NULL DEFAULT 0,
        target_items TEXT NOT NULL DEFAULT '{}',
        target_cash INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'pending',
        message_id TEXT,
        channel_id TEXT,
        created_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_p2p_target ON p2p_offers (guild_id, target_id, status);",

    # -------------------------------------------------------------------------
    # 4. Properties, Businesses, Loans & Production
    # -------------------------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS properties (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        property_type TEXT NOT NULL DEFAULT '',
        property_id TEXT NOT NULL DEFAULT '',
        level INTEGER NOT NULL DEFAULT 1,
        last_collection_at INTEGER NOT NULL DEFAULT 0,
        last_collect INTEGER NOT NULL DEFAULT 0,
        total_collected INTEGER NOT NULL DEFAULT 0,
        purchased_at INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, property_type)
    );
    """,

    """
    CREATE TABLE IF NOT EXISTS crypto_miners (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        miner_type TEXT NOT NULL DEFAULT 'basic',
        hashrate INTEGER NOT NULL DEFAULT 10,
        overclock_level INTEGER NOT NULL DEFAULT 0,
        durability INTEGER NOT NULL DEFAULT 100,
        last_payout_at INTEGER NOT NULL DEFAULT 0,
        purchased_at INTEGER NOT NULL DEFAULT 0,
        rig_tier INTEGER NOT NULL DEFAULT 1,
        target_asset TEXT NOT NULL DEFAULT 'BTC',
        last_claim INTEGER NOT NULL DEFAULT 0,
        overclock_until INTEGER NOT NULL DEFAULT 0,
        total_mined REAL NOT NULL DEFAULT 0.0,
        created_at INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, miner_type)
    );
    """,

    """
    CREATE TABLE IF NOT EXISTS loans (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        principal INTEGER NOT NULL,
        interest_rate REAL NOT NULL DEFAULT 0.05,
        total_due INTEGER NOT NULL DEFAULT 0,
        paid_amount INTEGER NOT NULL DEFAULT 0,
        due_date INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'active',
        created_at INTEGER NOT NULL DEFAULT 0,
        owed INTEGER NOT NULL DEFAULT 0,
        rate REAL NOT NULL DEFAULT 0.05,
        taken_at INTEGER NOT NULL DEFAULT 0,
        due_at INTEGER NOT NULL DEFAULT 0,
        last_penalty_at INTEGER NOT NULL DEFAULT 0
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_loans_user ON loans (guild_id, user_id, status);",

    """
    CREATE TABLE IF NOT EXISTS bank_fixed_deposits (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        principal INTEGER NOT NULL DEFAULT 0,
        interest_rate REAL NOT NULL DEFAULT 0.05,
        term_days INTEGER NOT NULL DEFAULT 0,
        mature_at INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'active',
        created_at INTEGER NOT NULL DEFAULT 0,
        amount INTEGER NOT NULL DEFAULT 0,
        plan_days INTEGER NOT NULL DEFAULT 0,
        reward_amount INTEGER NOT NULL DEFAULT 0,
        ends_at INTEGER NOT NULL DEFAULT 0,
        claimed INTEGER NOT NULL DEFAULT 0
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_fixed_deposits ON bank_fixed_deposits (guild_id, user_id, status);",

    # -------------------------------------------------------------------------
    # 5. Gangs & Organizations
    # -------------------------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS gangs (
        guild_id TEXT NOT NULL,
        gang_id TEXT NOT NULL,
        id TEXT,
        name TEXT NOT NULL,
        tag TEXT NOT NULL,
        leader_id TEXT NOT NULL,
        bank INTEGER NOT NULL DEFAULT 0,
        balance INTEGER NOT NULL DEFAULT 0,
        level INTEGER NOT NULL DEFAULT 1,
        description TEXT NOT NULL DEFAULT '',
        total_loot_earned INTEGER NOT NULL DEFAULT 0,
        last_tribute_at INTEGER NOT NULL DEFAULT 0,
        role_id TEXT NOT NULL DEFAULT '',
        created_at INTEGER NOT NULL,
        PRIMARY KEY (guild_id, gang_id)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_gangs_id ON gangs (guild_id, id);",

    """
    CREATE TABLE IF NOT EXISTS gang_members (
        guild_id TEXT NOT NULL,
        gang_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'member',
        contributed_total INTEGER NOT NULL DEFAULT 0,
        contribution INTEGER NOT NULL DEFAULT 0,
        joined_at INTEGER NOT NULL,
        PRIMARY KEY (guild_id, gang_id, user_id)
    );
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_gang_user_single ON gang_members (guild_id, user_id);",

    """
    CREATE TABLE IF NOT EXISTS gang_upgrades (
        guild_id TEXT NOT NULL,
        gang_id TEXT NOT NULL,
        upgrade_id TEXT NOT NULL,
        level INTEGER NOT NULL DEFAULT 1,
        purchased_at INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, gang_id, upgrade_id)
    );
    """,

    """
    CREATE TABLE IF NOT EXISTS gang_territories (
        guild_id TEXT NOT NULL,
        territory_id TEXT NOT NULL,
        district_id TEXT NOT NULL DEFAULT '',
        controlling_gang_id TEXT,
        defense_level INTEGER NOT NULL DEFAULT 1,
        influence_points INTEGER NOT NULL DEFAULT 0,
        last_revenue_at INTEGER NOT NULL DEFAULT 0,
        last_tribute_at INTEGER NOT NULL DEFAULT 0,
        updated_at INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, territory_id)
    );
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_gang_territories_district ON gang_territories (guild_id, district_id) WHERE district_id != '';",

    """
    CREATE TABLE IF NOT EXISTS gang_contracts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        gang_id TEXT NOT NULL,
        contract_type TEXT NOT NULL DEFAULT '',
        contract_id TEXT NOT NULL DEFAULT '',
        target_amount INTEGER NOT NULL DEFAULT 0,
        target_value INTEGER NOT NULL DEFAULT 0,
        current_amount INTEGER NOT NULL DEFAULT 0,
        progress INTEGER NOT NULL DEFAULT 0,
        reward INTEGER NOT NULL DEFAULT 0,
        reward_coins INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'active',
        completed INTEGER NOT NULL DEFAULT 0,
        expires_at INTEGER NOT NULL DEFAULT 0,
        created_at INTEGER NOT NULL DEFAULT 0
    );
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_gang_contracts_id ON gang_contracts (guild_id, gang_id, contract_id) WHERE contract_id != '';",

    """
    CREATE TABLE IF NOT EXISTS gang_transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        gang_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        delta INTEGER NOT NULL,
        new_bank INTEGER NOT NULL,
        action TEXT NOT NULL,
        created_at INTEGER NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_gang_tx ON gang_transactions (guild_id, gang_id, created_at DESC);",

    # -------------------------------------------------------------------------
    # 6. Financial Market & Derivatives
    # -------------------------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS asset_prices (
        guild_id TEXT NOT NULL DEFAULT 'global',
        symbol TEXT NOT NULL,
        asset_id TEXT NOT NULL DEFAULT '',
        name TEXT NOT NULL,
        asset_type TEXT NOT NULL DEFAULT 'stock',
        type TEXT NOT NULL DEFAULT 'stock',
        current_price REAL NOT NULL,
        previous_price REAL NOT NULL DEFAULT 0.0,
        open_24h_price REAL NOT NULL DEFAULT 0.0,
        low_24h REAL NOT NULL DEFAULT 0.0,
        low_24h_price REAL NOT NULL DEFAULT 0.0,
        high_24h REAL NOT NULL DEFAULT 0.0,
        high_24h_price REAL NOT NULL DEFAULT 0.0,
        volatility REAL NOT NULL DEFAULT 0.05,
        history TEXT NOT NULL DEFAULT '[]',
        last_updated_at INTEGER NOT NULL DEFAULT 0,
        updated_at INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, symbol)
    );
    """,

    """
    CREATE TABLE IF NOT EXISTS user_portfolio (
        guild_id TEXT NOT NULL DEFAULT 'global',
        user_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        asset_id TEXT NOT NULL DEFAULT '',
        shares REAL NOT NULL DEFAULT 0.0,
        amount REAL NOT NULL DEFAULT 0.0,
        invested REAL NOT NULL DEFAULT 0.0,
        avg_buy_price REAL NOT NULL DEFAULT 0.0,
        updated_at INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, symbol)
    );
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_portfolio_guild_user_symbol ON user_portfolio (guild_id, user_id, symbol);",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_portfolio_guild_user_asset ON user_portfolio (guild_id, user_id, asset_id);",

    """
    CREATE TABLE IF NOT EXISTS trading_orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        order_type TEXT NOT NULL, -- 'buy_limit', 'sell_limit'
        shares REAL NOT NULL,
        target_price REAL NOT NULL,
        locked_funds INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'pending',
        created_at INTEGER NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_trading_orders ON trading_orders (guild_id, symbol, status);",

    """
    CREATE TABLE IF NOT EXISTS trading_futures (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        symbol TEXT NOT NULL,
        position_type TEXT NOT NULL, -- 'long', 'short'
        margin INTEGER NOT NULL,
        leverage INTEGER NOT NULL,
        entry_price REAL NOT NULL,
        liquidation_price REAL NOT NULL,
        status TEXT NOT NULL DEFAULT 'open',
        created_at INTEGER NOT NULL,
        closed_at INTEGER
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_futures_user ON trading_futures (guild_id, user_id, status);",

    """
    CREATE TABLE IF NOT EXISTS daily_dividends_log (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL DEFAULT '',
        date_key TEXT NOT NULL,
        amount INTEGER NOT NULL DEFAULT 0,
        total_distributed REAL NOT NULL DEFAULT 0.0,
        recipients_count INTEGER NOT NULL DEFAULT 0,
        paid_at INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, date_key)
    );
    """,

    # -------------------------------------------------------------------------
    # 7. Casino & State-Machine Wagering
    # -------------------------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS casino_jackpot (
        guild_id TEXT PRIMARY KEY,
        pool INTEGER NOT NULL DEFAULT 5000,
        last_winner_id TEXT,
        last_win_amount INTEGER NOT NULL DEFAULT 0,
        updated_at INTEGER NOT NULL
    );
    """,

    """
    CREATE TABLE IF NOT EXISTS casino_active_tables (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        game_type TEXT NOT NULL,
        host_id TEXT NOT NULL,
        rival_id TEXT,
        bet_amount INTEGER NOT NULL,
        state TEXT NOT NULL DEFAULT 'waiting_players', -- 'waiting_players', 'in_progress', 'resolving', 'completed', 'refunded'
        game_data_json TEXT NOT NULL DEFAULT '{}',
        expires_at INTEGER NOT NULL,
        created_at INTEGER NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_casino_tables_state ON casino_active_tables (guild_id, state, expires_at);",

    # -------------------------------------------------------------------------
    # 8. Pets, Quests, Achievements & Progression
    # -------------------------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS user_pets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        species_id TEXT NOT NULL,
        species_name TEXT NOT NULL,
        nickname TEXT,
        level INTEGER NOT NULL DEFAULT 1,
        experience INTEGER NOT NULL DEFAULT 0,
        hp INTEGER NOT NULL DEFAULT 50,
        attack INTEGER NOT NULL DEFAULT 10,
        defense INTEGER NOT NULL DEFAULT 10,
        speed INTEGER NOT NULL DEFAULT 10,
        is_active INTEGER NOT NULL DEFAULT 0,
        last_feed INTEGER NOT NULL DEFAULT 0,
        last_pet INTEGER NOT NULL DEFAULT 0,
        created_at INTEGER NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_pets_user ON user_pets (guild_id, user_id);",

    """
    CREATE TABLE IF NOT EXISTS user_pokedex (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        species_id TEXT NOT NULL,
        discovered_at INTEGER NOT NULL,
        PRIMARY KEY (guild_id, user_id, species_id)
    );
    """,

    """
    CREATE TABLE IF NOT EXISTS user_missions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        mission_id TEXT NOT NULL,
        title TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        objective_type TEXT NOT NULL,
        target_amount INTEGER NOT NULL,
        current_amount INTEGER NOT NULL DEFAULT 0,
        reward_cash INTEGER NOT NULL DEFAULT 0,
        reward_item TEXT,
        claimed INTEGER NOT NULL DEFAULT 0,
        expires_at INTEGER NOT NULL,
        created_at INTEGER NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_missions_user ON user_missions (guild_id, user_id, claimed);",

    """
    CREATE TABLE IF NOT EXISTS user_achievements (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        achievement_id TEXT NOT NULL,
        reward_claimed INTEGER NOT NULL DEFAULT 0,
        unlocked_at INTEGER NOT NULL DEFAULT 0,
        earned_at TEXT DEFAULT '',
        PRIMARY KEY (guild_id, user_id, achievement_id)
    );
    """,

    """
    CREATE TABLE IF NOT EXISTS user_titles (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        title_id TEXT NOT NULL,
        unlocked_at INTEGER NOT NULL,
        PRIMARY KEY (guild_id, user_id, title_id)
    );
    """,

    """
    CREATE TABLE IF NOT EXISTS user_title_equipped (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        title_id TEXT NOT NULL DEFAULT '',
        equipped_title TEXT NOT NULL DEFAULT '',
        updated_at INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    );
    """,

    """
    CREATE TABLE IF NOT EXISTS user_cards (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        card_id TEXT NOT NULL,
        quantity INTEGER NOT NULL DEFAULT 1,
        unlocked_at INTEGER NOT NULL DEFAULT 0,
        obtained_at INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, card_id)
    );
    """,

    """
    CREATE TABLE IF NOT EXISTS card_trades (
        trade_id TEXT PRIMARY KEY,
        guild_id TEXT NOT NULL,
        sender_id TEXT NOT NULL,
        target_id TEXT NOT NULL,
        offered_card TEXT NOT NULL,
        requested_card TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        created_at INTEGER NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_card_trades_target ON card_trades (guild_id, target_id, status);",

    # -------------------------------------------------------------------------
    # 8. Extended MMO Tables (Lottery, Shop Overrides, Auctions, Heists, Police, Jobs)
    # -------------------------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS lottery (
        guild_id TEXT PRIMARY KEY,
        pot INTEGER NOT NULL DEFAULT 0,
        last_draw INTEGER NOT NULL DEFAULT 0
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS shop_overrides (
        guild_id TEXT NOT NULL,
        item_id TEXT NOT NULL,
        price INTEGER,
        hidden INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, item_id)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS auctions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        seller_id TEXT NOT NULL,
        seller_tag TEXT NOT NULL,
        item_id TEXT NOT NULL,
        item_name TEXT NOT NULL,
        quantity INTEGER NOT NULL DEFAULT 1,
        starting_bid INTEGER NOT NULL,
        current_bid INTEGER NOT NULL,
        highest_bidder_id TEXT,
        highest_bidder_tag TEXT,
        channel_id TEXT,
        message_id TEXT,
        ends_at INTEGER NOT NULL,
        closed INTEGER NOT NULL DEFAULT 0,
        created_at INTEGER NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_auctions_guild ON auctions (guild_id, closed, ends_at);",
    """
    CREATE TABLE IF NOT EXISTS tax_runs (
        guild_id TEXT NOT NULL,
        week_id TEXT NOT NULL,
        collected INTEGER NOT NULL DEFAULT 0,
        taxed INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, week_id)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS collection_claims (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        collection_id TEXT NOT NULL,
        reward_amount INTEGER NOT NULL DEFAULT 10000,
        claimed_at INTEGER NOT NULL,
        PRIMARY KEY (guild_id, user_id, collection_id)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS bank_heists (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        leader_id TEXT NOT NULL,
        participants TEXT NOT NULL,
        loot_amount INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'planning',
        ends_at INTEGER NOT NULL,
        created_at INTEGER NOT NULL,
        target_id TEXT NOT NULL DEFAULT 'banco'
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_bank_heists_guild ON bank_heists (guild_id, created_at DESC);",
    """
    CREATE TABLE IF NOT EXISTS heist_target_security (
        guild_id TEXT NOT NULL,
        target_id TEXT NOT NULL,
        security_level INTEGER NOT NULL DEFAULT 1,
        consecutive_wins INTEGER NOT NULL DEFAULT 0,
        last_heist_at INTEGER NOT NULL DEFAULT 0,
        updated_at INTEGER NOT NULL,
        PRIMARY KEY (guild_id, target_id)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_heist_target_sec ON heist_target_security (guild_id, target_id);",
    """
    CREATE TABLE IF NOT EXISTS user_heist_profiles (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        total_heists INTEGER NOT NULL DEFAULT 0,
        heists_won INTEGER NOT NULL DEFAULT 0,
        total_loot INTEGER NOT NULL DEFAULT 0,
        reputation INTEGER NOT NULL DEFAULT 0,
        active_role TEXT NOT NULL DEFAULT 'tirador',
        PRIMARY KEY (guild_id, user_id)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_heist_profiles_rep ON user_heist_profiles (guild_id, reputation DESC);",
    """
    CREATE TABLE IF NOT EXISTS user_heist_roles (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        role_id TEXT NOT NULL,
        level INTEGER NOT NULL DEFAULT 1,
        xp INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, role_id)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS user_heist_relics (
        id TEXT NOT NULL PRIMARY KEY,
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        relic_id TEXT NOT NULL,
        target_id TEXT NOT NULL,
        obtained_at INTEGER NOT NULL,
        is_displayed INTEGER NOT NULL DEFAULT 1
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_user_relics_user ON user_heist_relics (guild_id, user_id, obtained_at DESC);",
    """
    CREATE TABLE IF NOT EXISTS gang_territory_influence (
        guild_id TEXT NOT NULL,
        district_id TEXT NOT NULL,
        gang_id TEXT NOT NULL,
        points INTEGER NOT NULL DEFAULT 0,
        updated_at INTEGER NOT NULL,
        PRIMARY KEY (guild_id, district_id, gang_id)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS police_officers (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        rank TEXT NOT NULL DEFAULT 'Cadete',
        joined_at INTEGER NOT NULL,
        intercepts_won INTEGER NOT NULL DEFAULT 0,
        total_fines_collected INTEGER NOT NULL DEFAULT 0,
        cooldown_until INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_police_officers ON police_officers (guild_id, user_id);",
    """
    CREATE TABLE IF NOT EXISTS user_jobs (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        job_id TEXT NOT NULL,
        level INTEGER NOT NULL DEFAULT 1,
        xp INTEGER NOT NULL DEFAULT 0,
        shifts_worked INTEGER NOT NULL DEFAULT 0,
        assigned_at INTEGER NOT NULL,
        PRIMARY KEY (guild_id, user_id)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS user_job_cooldowns (
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        last_shift INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    );
    """,
]

MIGRATION_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "loans": [
        ("id", "INTEGER"),
        ("status", "TEXT NOT NULL DEFAULT 'active'"),
        ("total_due", "INTEGER NOT NULL DEFAULT 0"),
        ("paid_amount", "INTEGER NOT NULL DEFAULT 0"),
        ("interest_rate", "REAL NOT NULL DEFAULT 0.05"),
        ("due_date", "INTEGER NOT NULL DEFAULT 0"),
        ("created_at", "INTEGER NOT NULL DEFAULT 0"),
        ("owed", "INTEGER NOT NULL DEFAULT 0"),
        ("rate", "REAL NOT NULL DEFAULT 0.05"),
        ("taken_at", "INTEGER NOT NULL DEFAULT 0"),
        ("due_at", "INTEGER NOT NULL DEFAULT 0"),
        ("last_penalty_at", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "bank_fixed_deposits": [
        ("status", "TEXT NOT NULL DEFAULT 'active'"),
        ("principal", "INTEGER NOT NULL DEFAULT 0"),
        ("term_days", "INTEGER NOT NULL DEFAULT 0"),
        ("mature_at", "INTEGER NOT NULL DEFAULT 0"),
        ("amount", "INTEGER NOT NULL DEFAULT 0"),
        ("plan_days", "INTEGER NOT NULL DEFAULT 0"),
        ("reward_amount", "INTEGER NOT NULL DEFAULT 0"),
        ("ends_at", "INTEGER NOT NULL DEFAULT 0"),
        ("claimed", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "crypto_miners": [
        ("miner_type", "TEXT NOT NULL DEFAULT 'basic'"),
        ("hashrate", "INTEGER NOT NULL DEFAULT 10"),
        ("overclock_level", "INTEGER NOT NULL DEFAULT 0"),
        ("durability", "INTEGER NOT NULL DEFAULT 100"),
        ("last_payout_at", "INTEGER NOT NULL DEFAULT 0"),
        ("purchased_at", "INTEGER NOT NULL DEFAULT 0"),
        ("rig_tier", "INTEGER NOT NULL DEFAULT 1"),
        ("target_asset", "TEXT NOT NULL DEFAULT 'BTC'"),
        ("last_claim", "INTEGER NOT NULL DEFAULT 0"),
        ("overclock_until", "INTEGER NOT NULL DEFAULT 0"),
        ("total_mined", "REAL NOT NULL DEFAULT 0.0"),
        ("created_at", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "properties": [
        ("property_type", "TEXT NOT NULL DEFAULT ''"),
        ("property_id", "TEXT NOT NULL DEFAULT ''"),
        ("total_collected", "INTEGER NOT NULL DEFAULT 0"),
        ("last_collection_at", "INTEGER NOT NULL DEFAULT 0"),
        ("last_collect", "INTEGER NOT NULL DEFAULT 0"),
        ("purchased_at", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "gangs": [
        ("gang_id", "TEXT NOT NULL DEFAULT ''"),
        ("id", "INTEGER"),
        ("bank", "INTEGER NOT NULL DEFAULT 0"),
        ("balance", "INTEGER NOT NULL DEFAULT 0"),
        ("total_loot_earned", "INTEGER NOT NULL DEFAULT 0"),
        ("last_tribute_at", "INTEGER NOT NULL DEFAULT 0"),
        ("role_id", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "gang_members": [
        ("contributed_total", "INTEGER NOT NULL DEFAULT 0"),
        ("contribution", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "gang_upgrades": [
        ("purchased_at", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "gang_territories": [
        ("territory_id", "TEXT NOT NULL DEFAULT ''"),
        ("district_id", "TEXT NOT NULL DEFAULT ''"),
        ("defense_level", "INTEGER NOT NULL DEFAULT 1"),
        ("influence_points", "INTEGER NOT NULL DEFAULT 0"),
        ("last_revenue_at", "INTEGER NOT NULL DEFAULT 0"),
        ("last_tribute_at", "INTEGER NOT NULL DEFAULT 0"),
        ("updated_at", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "gang_contracts": [
        ("contract_type", "TEXT NOT NULL DEFAULT ''"),
        ("contract_id", "TEXT NOT NULL DEFAULT ''"),
        ("target_amount", "INTEGER NOT NULL DEFAULT 0"),
        ("target_value", "INTEGER NOT NULL DEFAULT 0"),
        ("current_amount", "INTEGER NOT NULL DEFAULT 0"),
        ("progress", "INTEGER NOT NULL DEFAULT 0"),
        ("reward", "INTEGER NOT NULL DEFAULT 0"),
        ("reward_coins", "INTEGER NOT NULL DEFAULT 0"),
        ("status", "TEXT NOT NULL DEFAULT 'active'"),
        ("completed", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "asset_prices": [
        ("guild_id", "TEXT NOT NULL DEFAULT 'global'"),
        ("symbol", "TEXT NOT NULL DEFAULT ''"),
        ("asset_id", "TEXT NOT NULL DEFAULT ''"),
        ("asset_type", "TEXT NOT NULL DEFAULT 'stock'"),
        ("type", "TEXT NOT NULL DEFAULT 'stock'"),
        ("previous_price", "REAL NOT NULL DEFAULT 0.0"),
        ("open_24h_price", "REAL NOT NULL DEFAULT 0.0"),
        ("low_24h", "REAL NOT NULL DEFAULT 0.0"),
        ("low_24h_price", "REAL NOT NULL DEFAULT 0.0"),
        ("high_24h", "REAL NOT NULL DEFAULT 0.0"),
        ("high_24h_price", "REAL NOT NULL DEFAULT 0.0"),
        ("volatility", "REAL NOT NULL DEFAULT 0.05"),
        ("history", "TEXT NOT NULL DEFAULT '[]'"),
        ("last_updated_at", "INTEGER NOT NULL DEFAULT 0"),
        ("updated_at", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "user_portfolio": [
        ("guild_id", "TEXT NOT NULL DEFAULT 'global'"),
        ("symbol", "TEXT NOT NULL DEFAULT ''"),
        ("asset_id", "TEXT NOT NULL DEFAULT ''"),
        ("shares", "REAL NOT NULL DEFAULT 0.0"),
        ("amount", "REAL NOT NULL DEFAULT 0.0"),
        ("invested", "REAL NOT NULL DEFAULT 0.0"),
        ("avg_buy_price", "REAL NOT NULL DEFAULT 0.0"),
    ],
    "daily_dividends_log": [
        ("user_id", "TEXT NOT NULL DEFAULT ''"),
        ("amount", "INTEGER NOT NULL DEFAULT 0"),
        ("total_distributed", "REAL NOT NULL DEFAULT 0.0"),
        ("recipients_count", "INTEGER NOT NULL DEFAULT 0"),
        ("paid_at", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "casino_jackpot": [
        ("pool", "INTEGER NOT NULL DEFAULT 10000"),
        ("amount", "INTEGER NOT NULL DEFAULT 10000"),
        ("last_winner_id", "TEXT"),
        ("last_winner_tag", "TEXT"),
        ("last_win_amount", "INTEGER NOT NULL DEFAULT 0"),
        ("last_won_amount", "INTEGER NOT NULL DEFAULT 0"),
        ("last_won_at", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "item_daily_purchases": [
        ("count", "INTEGER NOT NULL DEFAULT 0"),
        ("amount", "INTEGER NOT NULL DEFAULT 0"),
        ("updated_at", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "market_listings": [
        ("quantity", "INTEGER NOT NULL DEFAULT 0"),
        ("qty", "INTEGER NOT NULL DEFAULT 0"),
        ("price_per_unit", "INTEGER NOT NULL DEFAULT 0"),
        ("price", "INTEGER NOT NULL DEFAULT 0"),
        ("status", "TEXT NOT NULL DEFAULT 'active'"),
    ],
    "p2p_offers": [
        ("sender_items", "TEXT NOT NULL DEFAULT '{}'"),
        ("sender_cash", "INTEGER NOT NULL DEFAULT 0"),
        ("target_items", "TEXT NOT NULL DEFAULT '{}'"),
        ("target_cash", "INTEGER NOT NULL DEFAULT 0"),
        ("item_id", "TEXT"),
        ("quantity", "INTEGER NOT NULL DEFAULT 1"),
        ("price", "INTEGER NOT NULL DEFAULT 0"),
        ("message_id", "TEXT"),
        ("channel_id", "TEXT"),
        ("type", "TEXT NOT NULL DEFAULT 'sell'"),
    ],
    "user_achievements": [
        ("reward_claimed", "INTEGER NOT NULL DEFAULT 0"),
        ("unlocked_at", "INTEGER NOT NULL DEFAULT 0"),
        ("earned_at", "TEXT"),
    ],
    "user_cards": [
        ("unlocked_at", "INTEGER NOT NULL DEFAULT 0"),
        ("obtained_at", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "user_title_equipped": [
        ("title_id", "TEXT NOT NULL DEFAULT ''"),
        ("equipped_title", "TEXT NOT NULL DEFAULT ''"),
        ("updated_at", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "economy": [
        ("last_hack", "INTEGER NOT NULL DEFAULT 0"),
        ("last_scavenge", "INTEGER NOT NULL DEFAULT 0"),
        ("last_extort", "INTEGER NOT NULL DEFAULT 0"),
        ("last_overtime", "INTEGER NOT NULL DEFAULT 0"),
        ("work_boost_until", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "economy_transactions": [
        ("reference_id", "TEXT NOT NULL DEFAULT ''"),
    ],
    "shop_items": [
        ("is_consumable", "INTEGER NOT NULL DEFAULT 1"),
        ("max_per_user", "INTEGER NOT NULL DEFAULT -1"),
        ("effect_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("category", "TEXT NOT NULL DEFAULT 'general'"),
        ("daily_limit", "INTEGER NOT NULL DEFAULT -1"),
        ("stock", "INTEGER NOT NULL DEFAULT -1"),
        ("emoji", "TEXT NOT NULL DEFAULT '📦'"),
        ("created_by", "TEXT"),
        ("unique_own", "INTEGER NOT NULL DEFAULT 0"),
        ("type", "TEXT NOT NULL DEFAULT 'role'"),
    ],
}

SYNC_TRIGGERS: list[str] = [
    """
    CREATE TRIGGER IF NOT EXISTS trg_loans_sync_rowid AFTER INSERT ON loans
    WHEN new.id IS NULL OR new.id = 0
    BEGIN
        UPDATE loans SET id = new.rowid WHERE rowid = new.rowid;
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_loans_sync_insert AFTER INSERT ON loans
    BEGIN
        UPDATE loans SET
            owed = CASE WHEN (owed IS NULL OR owed = 0) AND total_due > 0 THEN total_due ELSE owed END,
            total_due = CASE WHEN (total_due IS NULL OR total_due = 0) AND owed > 0 THEN owed ELSE total_due END,
            due_date = CASE WHEN (due_date IS NULL OR due_date = 0) AND due_at > 0 THEN due_at ELSE due_date END,
            due_at = CASE WHEN (due_at IS NULL OR due_at = 0) AND due_date > 0 THEN due_date ELSE due_at END,
            rate = CASE WHEN (rate IS NULL OR rate = 0.0) AND interest_rate > 0 THEN interest_rate ELSE rate END,
            interest_rate = CASE WHEN (interest_rate IS NULL OR interest_rate = 0.0) AND rate > 0 THEN rate ELSE interest_rate END,
            created_at = CASE WHEN (created_at IS NULL OR created_at = 0) AND taken_at > 0 THEN taken_at ELSE created_at END,
            taken_at = CASE WHEN (taken_at IS NULL OR taken_at = 0) AND created_at > 0 THEN created_at ELSE taken_at END
        WHERE rowid = new.rowid;
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_loans_sync_update AFTER UPDATE OF owed, total_due, paid_amount ON loans
    BEGIN
        UPDATE loans SET
            status = CASE WHEN new.status = 'active' AND (new.owed <= 0 OR (new.total_due > 0 AND new.paid_amount >= new.total_due)) THEN 'paid' ELSE new.status END,
            owed = CASE WHEN new.total_due > 0 AND new.paid_amount > 0 THEN MAX(0, new.total_due - new.paid_amount) ELSE new.owed END
        WHERE rowid = new.rowid;
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_properties_sync_insert AFTER INSERT ON properties
    BEGIN
        UPDATE properties SET
            property_id = CASE WHEN (property_id IS NULL OR property_id = '') THEN property_type ELSE property_id END,
            property_type = CASE WHEN (property_type IS NULL OR property_type = '') THEN property_id ELSE property_type END,
            last_collect = CASE WHEN (last_collect IS NULL OR last_collect = 0) THEN last_collection_at ELSE last_collect END,
            last_collection_at = CASE WHEN (last_collection_at IS NULL OR last_collection_at = 0) THEN last_collect ELSE last_collection_at END
        WHERE rowid = new.rowid;
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_gangs_sync_insert AFTER INSERT ON gangs
    BEGIN
        UPDATE gangs SET
            gang_id = CASE WHEN (gang_id IS NULL OR gang_id = '') THEN CAST(id AS TEXT) ELSE gang_id END,
            id = CASE WHEN (id IS NULL OR id = '') THEN gang_id ELSE id END,
            bank = CASE WHEN (bank IS NULL OR bank = 0) AND balance > 0 THEN balance ELSE bank END,
            balance = CASE WHEN (balance IS NULL OR balance = 0) AND bank > 0 THEN bank ELSE balance END
        WHERE rowid = new.rowid;
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_gangs_sync_update_bank AFTER UPDATE OF bank ON gangs
    WHEN new.balance != new.bank
    BEGIN
        UPDATE gangs SET balance = new.bank WHERE rowid = new.rowid;
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_gangs_sync_update_balance AFTER UPDATE OF balance ON gangs
    WHEN new.bank != new.balance
    BEGIN
        UPDATE gangs SET bank = new.balance WHERE rowid = new.rowid;
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_bank_deposits_sync_insert AFTER INSERT ON bank_fixed_deposits
    BEGIN
        UPDATE bank_fixed_deposits SET
            principal = CASE WHEN (principal IS NULL OR principal = 0) AND amount > 0 THEN amount ELSE principal END,
            amount = CASE WHEN (amount IS NULL OR amount = 0) AND principal > 0 THEN principal ELSE amount END,
            term_days = CASE WHEN (term_days IS NULL OR term_days = 0) AND plan_days > 0 THEN plan_days ELSE term_days END,
            plan_days = CASE WHEN (plan_days IS NULL OR plan_days = 0) AND term_days > 0 THEN term_days ELSE plan_days END,
            mature_at = CASE WHEN (mature_at IS NULL OR mature_at = 0) AND ends_at > 0 THEN ends_at ELSE mature_at END,
            ends_at = CASE WHEN (ends_at IS NULL OR ends_at = 0) AND mature_at > 0 THEN mature_at ELSE ends_at END,
            status = CASE WHEN (status IS NULL OR status = '') AND claimed = 1 THEN 'claimed' ELSE status END
        WHERE rowid = new.rowid;
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_asset_prices_sync_insert AFTER INSERT ON asset_prices
    BEGIN
        UPDATE asset_prices SET
            symbol = CASE WHEN (symbol IS NULL OR symbol = '') THEN asset_id ELSE symbol END,
            asset_id = CASE WHEN (asset_id IS NULL OR asset_id = '') THEN symbol ELSE asset_id END,
            asset_type = CASE WHEN (asset_type IS NULL OR asset_type = '') THEN type ELSE asset_type END,
            type = CASE WHEN (type IS NULL OR type = '') THEN asset_type ELSE type END,
            low_24h = CASE WHEN (low_24h IS NULL OR low_24h = 0.0) THEN low_24h_price ELSE low_24h END,
            high_24h = CASE WHEN (high_24h IS NULL OR high_24h = 0.0) THEN high_24h_price ELSE high_24h END,
            last_updated_at = CASE WHEN (last_updated_at IS NULL OR last_updated_at = 0) THEN updated_at ELSE last_updated_at END
        WHERE rowid = new.rowid;
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_portfolio_sync_insert AFTER INSERT ON user_portfolio
    BEGIN
        UPDATE user_portfolio SET
            symbol = CASE WHEN (symbol IS NULL OR symbol = '') THEN asset_id ELSE symbol END,
            asset_id = CASE WHEN (asset_id IS NULL OR asset_id = '') THEN symbol ELSE asset_id END,
            shares = CASE WHEN (shares IS NULL OR shares = 0.0) THEN amount ELSE shares END,
            amount = CASE WHEN (amount IS NULL OR amount = 0.0) THEN shares ELSE amount END
        WHERE rowid = new.rowid;
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS trg_market_listings_sync_insert AFTER INSERT ON market_listings
    BEGIN
        UPDATE market_listings SET
            quantity = CASE WHEN (quantity IS NULL OR quantity = 0) AND qty > 0 THEN qty ELSE quantity END,
            qty = CASE WHEN (qty IS NULL OR qty = 0) AND quantity > 0 THEN quantity ELSE qty END,
            price_per_unit = CASE WHEN (price_per_unit IS NULL OR price_per_unit = 0) AND price > 0 THEN price ELSE price_per_unit END,
            price = CASE WHEN (price IS NULL OR price = 0) AND price_per_unit > 0 THEN price_per_unit ELSE price END
        WHERE rowid = new.rowid;
    END;
    """,
]


def _run_migrations(con: sqlite3.Connection) -> None:
    """Inspect existing tables and migrate missing columns safely."""
    cur = con.execute("SELECT name FROM sqlite_master WHERE type='table'")
    existing_tables = {r[0] for r in cur.fetchall()}

    for table_name, columns in MIGRATION_COLUMNS.items():
        if table_name not in existing_tables:
            continue
        col_cur = con.execute(f"PRAGMA table_info({table_name})")
        existing_cols = {r[1] for r in col_cur.fetchall()}

        for col_name, col_def in columns:
            if col_name not in existing_cols:
                try:
                    con.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")
                    try:
                        con.execute(f"UPDATE {table_name} SET {col_name} = {col_name}")
                    except Exception:
                        pass
                except Exception as e:
                    logger.debug("Column migration skipped for %s.%s: %s", table_name, col_name, e)


def _match_gang_vaults(con: sqlite3.Connection) -> None:
    """Iguala los dos saldos de cada banda antes de crear los disparadores que los mantienen iguales.

    Hasta ahora los comandos solo tocaban ``balance``. Sin esto, el primer cambio copiaría encima
    el ``bank`` viejo y la banda perdería su dinero.
    """
    done = con.execute("SELECT 1 FROM sqlite_master WHERE type = 'trigger' AND name = 'trg_gangs_sync_update_bank'").fetchone()
    if done:
        return
    try:
        con.execute("UPDATE gangs SET bank = balance WHERE COALESCE(balance, 0) != 0 AND COALESCE(bank, 0) != balance")
        con.execute("UPDATE gangs SET balance = bank WHERE COALESCE(balance, 0) = 0 AND COALESCE(bank, 0) != 0")
    except sqlite3.Error as e:
        logger.warning("No se pudieron igualar los saldos de las bandas: %s", e)


def ensure_economy_schema(con: sqlite3.Connection | str) -> None:
    """Execute all schema creation, migrations, triggers, and indexing statements idempotently."""
    close_after = False
    if isinstance(con, str):
        con = sqlite3.connect(con)
        close_after = True

    try:
        _run_migrations(con)
        for stmt in DDL_STATEMENTS:
            try:
                con.execute(stmt)
            except Exception as e:
                logger.debug("Statement skipped or already applied: %s", e)

        _run_migrations(con)
        _match_gang_vaults(con)
        for trg in SYNC_TRIGGERS:
            try:
                con.execute(trg)
            except Exception as e:
                logger.debug("Trigger skipped or already applied: %s", e)

        con.commit()
        logger.info("Dabot unified multi-community economy schema verified.")
    finally:
        if close_after:
            con.close()


async def ensure_economy_schema_async(db_or_conn: Any) -> None:
    """Async wrapper to ensure unified schema across any Database or aiosqlite connection."""
    import asyncio
    db_name = getattr(db_or_conn, "db_name", None)
    if not db_name and hasattr(db_or_conn, "_conn"):
        db_name = getattr(db_or_conn, "db_name", "dabot.db")
    if not db_name and isinstance(db_or_conn, str):
        db_name = db_or_conn
    if not db_name:
        db_name = "dabot.db"

    def _worker():
        con = sqlite3.connect(db_name)
        try:
            ensure_economy_schema(con)
        finally:
            con.close()

    await asyncio.to_thread(_worker)
