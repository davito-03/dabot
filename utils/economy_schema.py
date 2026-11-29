"""
utils/economy_schema.py - Database DDL statements and migration helpers
for the Nexo MMO Economy and Reaction Roles systems in DaBot.
"""

# All 38 Nexo Economy tables + 1 Reaction Roles table (39 tables total)
ECONOMY_TABLE_NAMES = [
    "economy",
    "economy_transactions",
    "loans",
    "bank_fixed_deposits",
    "lottery",
    "shop_items",
    "shop_overrides",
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
    "police_officers",
    "properties",
    "user_jobs",
    "user_job_cooldowns",
    "reaction_roles",
]

ECONOMY_STATEMENTS = [
    # -------------------------------------------------------------------------
    # 1. Core Economy & Banking
    # -------------------------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS economy (
      guild_id TEXT NOT NULL,
      user_id TEXT NOT NULL,
      wallet INTEGER NOT NULL DEFAULT 0,
      bank INTEGER NOT NULL DEFAULT 0,
      last_work INTEGER NOT NULL DEFAULT 0,
      last_daily INTEGER NOT NULL DEFAULT 0,
      last_crime INTEGER NOT NULL DEFAULT 0,
      last_rob INTEGER NOT NULL DEFAULT 0,
      last_hack INTEGER NOT NULL DEFAULT 0,
      last_weekly INTEGER NOT NULL DEFAULT 0,
      last_fish INTEGER NOT NULL DEFAULT 0,
      last_hunt INTEGER NOT NULL DEFAULT 0,
      last_beg INTEGER NOT NULL DEFAULT 0,
      daily_streak INTEGER NOT NULL DEFAULT 0,
      earned INTEGER NOT NULL DEFAULT 0,
      lost INTEGER NOT NULL DEFAULT 0,
      work_boost_until INTEGER NOT NULL DEFAULT 0,
      inventory TEXT NOT NULL DEFAULT '{}',
      jailed_until INTEGER NOT NULL DEFAULT 0,
      week_earned INTEGER NOT NULL DEFAULT 0,
      week_id TEXT NOT NULL DEFAULT '',
      created_at INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY (guild_id, user_id)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_eco_wallet ON economy (guild_id, wallet DESC);",
    "CREATE INDEX IF NOT EXISTS idx_eco_bank ON economy (guild_id, bank DESC);",
    "CREATE INDEX IF NOT EXISTS idx_eco_net ON economy (guild_id, wallet DESC, bank DESC);",
    "CREATE INDEX IF NOT EXISTS idx_eco_week ON economy (guild_id, week_id, week_earned DESC);",

    # 2. Transaction Audit Log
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
      created_at INTEGER NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_eco_tx_guild_user ON economy_transactions (guild_id, user_id, created_at DESC);",

    # 3. Loans
    """
    CREATE TABLE IF NOT EXISTS loans (
      guild_id TEXT NOT NULL,
      user_id TEXT NOT NULL,
      principal INTEGER NOT NULL,
      owed INTEGER NOT NULL DEFAULT 0,
      rate REAL NOT NULL DEFAULT 0.05,
      taken_at INTEGER NOT NULL DEFAULT 0,
      due_at INTEGER NOT NULL DEFAULT 0,
      last_penalty_at INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY (guild_id, user_id)
    );
    """,

    # 4. Bank Fixed Deposits
    """
    CREATE TABLE IF NOT EXISTS bank_fixed_deposits (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      guild_id TEXT NOT NULL,
      user_id TEXT NOT NULL,
      amount INTEGER NOT NULL,
      plan_days INTEGER NOT NULL,
      interest_rate REAL NOT NULL,
      reward_amount INTEGER NOT NULL,
      ends_at INTEGER NOT NULL,
      claimed INTEGER NOT NULL DEFAULT 0,
      created_at INTEGER NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_fixed_deposits_user ON bank_fixed_deposits (guild_id, user_id, claimed);",

    # 5. Lottery
    """
    CREATE TABLE IF NOT EXISTS lottery (
      guild_id TEXT PRIMARY KEY,
      pot INTEGER NOT NULL DEFAULT 0,
      last_draw INTEGER NOT NULL DEFAULT 0
    );
    """,

    # -------------------------------------------------------------------------
    # 2. Shop, Marketplaces, Auctions & P2P Offers
    # -------------------------------------------------------------------------
    # 6. Shop Items
    """
    CREATE TABLE IF NOT EXISTS shop_items (
      guild_id TEXT NOT NULL,
      item_id TEXT NOT NULL,
      name TEXT NOT NULL,
      price INTEGER NOT NULL,
      description TEXT NOT NULL DEFAULT '',
      type TEXT NOT NULL DEFAULT 'item',
      role_id TEXT,
      unique_own INTEGER NOT NULL DEFAULT 0,
      created_by TEXT,
      created_at INTEGER NOT NULL,
      PRIMARY KEY (guild_id, item_id)
    );
    """,

    # 7. Shop Overrides
    """
    CREATE TABLE IF NOT EXISTS shop_overrides (
      guild_id TEXT NOT NULL,
      item_id TEXT NOT NULL,
      price INTEGER,
      hidden INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY (guild_id, item_id)
    );
    """,

    # 8. Daily Item Purchase Limits
    """
    CREATE TABLE IF NOT EXISTS item_daily_purchases (
      guild_id TEXT NOT NULL,
      user_id TEXT NOT NULL,
      item_id TEXT NOT NULL,
      date_key TEXT NOT NULL,
      amount INTEGER NOT NULL DEFAULT 0,
      updated_at INTEGER NOT NULL,
      PRIMARY KEY (guild_id, user_id, item_id, date_key)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_item_daily_purchases ON item_daily_purchases (guild_id, user_id, item_id, date_key);",

    # 9. Market Listings
    """
    CREATE TABLE IF NOT EXISTS market_listings (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      guild_id TEXT NOT NULL,
      seller_id TEXT NOT NULL,
      item_id TEXT NOT NULL,
      qty INTEGER NOT NULL,
      price INTEGER NOT NULL,
      created_at INTEGER NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_market_guild ON market_listings (guild_id, created_at DESC);",

    # 10. Auctions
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

    # 11. P2P Direct Trade Offers
    """
    CREATE TABLE IF NOT EXISTS p2p_offers (
      id TEXT PRIMARY KEY,
      guild_id TEXT NOT NULL,
      sender_id TEXT NOT NULL,
      target_id TEXT NOT NULL,
      type TEXT NOT NULL,
      item_id TEXT NOT NULL,
      quantity INTEGER NOT NULL DEFAULT 1,
      price INTEGER NOT NULL,
      status TEXT NOT NULL DEFAULT 'pending',
      message_id TEXT,
      channel_id TEXT,
      expires_at INTEGER NOT NULL,
      created_at INTEGER NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_p2p_offers_target ON p2p_offers (guild_id, target_id, status);",

    # -------------------------------------------------------------------------
    # 3. Financial Markets, Passive Systems & Taxes
    # -------------------------------------------------------------------------
    # 12. Asset Spot Prices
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

    # 13. Trading User Portfolio
    """
    CREATE TABLE IF NOT EXISTS user_portfolio (
      guild_id TEXT NOT NULL DEFAULT 'global',
      user_id TEXT NOT NULL,
      asset_id TEXT NOT NULL,
      symbol TEXT NOT NULL DEFAULT '',
      shares REAL NOT NULL DEFAULT 0.0,
      amount REAL NOT NULL DEFAULT 0.0,
      invested REAL NOT NULL DEFAULT 0.0,
      avg_buy_price REAL NOT NULL DEFAULT 0.0,
      updated_at INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY (guild_id, user_id, asset_id)
    );
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_portfolio_guild_user_symbol ON user_portfolio (guild_id, user_id, symbol);",
    "CREATE INDEX IF NOT EXISTS idx_portfolio_user ON user_portfolio (guild_id, user_id);",

    # 14. Daily Dividends Log
    """
    CREATE TABLE IF NOT EXISTS daily_dividends_log (
      guild_id TEXT NOT NULL DEFAULT 'global',
      user_id TEXT NOT NULL DEFAULT '',
      date_key TEXT NOT NULL,
      amount INTEGER NOT NULL DEFAULT 0,
      total_distributed REAL NOT NULL DEFAULT 0,
      recipients_count INTEGER NOT NULL DEFAULT 0,
      paid_at INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY (guild_id, user_id, date_key)
    );
    """,

    # 15. Crypto Miners
    """
    CREATE TABLE IF NOT EXISTS crypto_miners (
      guild_id TEXT NOT NULL,
      user_id TEXT NOT NULL,
      rig_tier INTEGER NOT NULL DEFAULT 1,
      target_asset TEXT NOT NULL DEFAULT 'nexocoin',
      last_claim INTEGER NOT NULL,
      overclock_until INTEGER NOT NULL DEFAULT 0,
      total_mined REAL NOT NULL DEFAULT 0,
      created_at INTEGER NOT NULL,
      PRIMARY KEY (guild_id, user_id)
    );
    """,

    # 16. Wealth Tax Runs
    """
    CREATE TABLE IF NOT EXISTS tax_runs (
      guild_id TEXT NOT NULL,
      week_id TEXT NOT NULL,
      collected INTEGER NOT NULL DEFAULT 0,
      taxed INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY (guild_id, week_id)
    );
    """,

    # -------------------------------------------------------------------------
    # 4. Cards, Collections & Progressive Jackpot
    # -------------------------------------------------------------------------
    # 17. User Gacha Cards
    """
    CREATE TABLE IF NOT EXISTS user_cards (
      guild_id TEXT NOT NULL,
      user_id TEXT NOT NULL,
      card_id TEXT NOT NULL,
      quantity INTEGER NOT NULL DEFAULT 1,
      obtained_at INTEGER NOT NULL,
      PRIMARY KEY (guild_id, user_id, card_id)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_user_cards_user ON user_cards (guild_id, user_id);",

    # 18. Card P2P Trades
    """
    CREATE TABLE IF NOT EXISTS card_trades (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      guild_id TEXT NOT NULL,
      sender_id TEXT NOT NULL,
      receiver_id TEXT NOT NULL,
      offered_cards TEXT NOT NULL,
      requested_cards TEXT NOT NULL,
      status TEXT NOT NULL DEFAULT 'pending',
      message_id TEXT,
      channel_id TEXT,
      expires_at INTEGER NOT NULL,
      created_at INTEGER NOT NULL
    );
    """,

    # 19. Item Collection Claims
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

    # 20. Casino Progressive Jackpot
    """
    CREATE TABLE IF NOT EXISTS casino_jackpot (
      guild_id TEXT PRIMARY KEY,
      amount INTEGER NOT NULL DEFAULT 50000,
      last_winner_id TEXT,
      last_winner_tag TEXT,
      last_won_amount INTEGER DEFAULT 0,
      last_won_at INTEGER DEFAULT 0,
      updated_at INTEGER NOT NULL
    );
    """,

    # -------------------------------------------------------------------------
    # 5. Achievements & Cosmetics
    # -------------------------------------------------------------------------
    # 21. User Achievements (Supports both bot achievements & economy achievements)
    """
    CREATE TABLE IF NOT EXISTS user_achievements (
      guild_id TEXT NOT NULL,
      user_id TEXT NOT NULL,
      achievement_id TEXT NOT NULL,
      unlocked_at INTEGER NOT NULL DEFAULT 0,
      earned_at TEXT DEFAULT '',
      PRIMARY KEY (guild_id, user_id, achievement_id)
    );
    """,

    # 22. User Titles
    """
    CREATE TABLE IF NOT EXISTS user_titles (
      guild_id TEXT NOT NULL,
      user_id TEXT NOT NULL,
      title_id TEXT NOT NULL,
      unlocked_at INTEGER NOT NULL,
      PRIMARY KEY (guild_id, user_id, title_id)
    );
    """,

    # 23. User Title Equipped
    """
    CREATE TABLE IF NOT EXISTS user_title_equipped (
      guild_id TEXT NOT NULL,
      user_id TEXT NOT NULL,
      equipped_title TEXT NOT NULL,
      updated_at INTEGER NOT NULL,
      PRIMARY KEY (guild_id, user_id)
    );
    """,

    # -------------------------------------------------------------------------
    # 6. Cooperative Heists
    # -------------------------------------------------------------------------
    # 24. Bank Heists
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

    # 25. Heist Target Security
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

    # 26. User Heist Profiles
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

    # 27. User Heist Roles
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

    # 28. User Heist Relics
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

    # -------------------------------------------------------------------------
    # 7. Gangs & Syndicates
    # -------------------------------------------------------------------------
    # 29. Gangs
    """
    CREATE TABLE IF NOT EXISTS gangs (
      id TEXT NOT NULL PRIMARY KEY,
      guild_id TEXT NOT NULL,
      name TEXT NOT NULL,
      tag TEXT NOT NULL,
      leader_id TEXT NOT NULL,
      description TEXT NOT NULL DEFAULT '',
      balance INTEGER NOT NULL DEFAULT 0,
      total_loot_earned INTEGER NOT NULL DEFAULT 0,
      level INTEGER NOT NULL DEFAULT 1,
      last_tribute_at INTEGER NOT NULL DEFAULT 0,
      role_id TEXT NOT NULL DEFAULT '',
      created_at INTEGER NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_gangs_guild ON gangs (guild_id, total_loot_earned DESC);",

    # 30. Gang Members
    """
    CREATE TABLE IF NOT EXISTS gang_members (
      guild_id TEXT NOT NULL,
      gang_id TEXT NOT NULL,
      user_id TEXT NOT NULL,
      role TEXT NOT NULL DEFAULT 'member',
      joined_at INTEGER NOT NULL,
      contribution INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY (guild_id, user_id)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_gang_members_gang ON gang_members (guild_id, gang_id);",

    # 31. Gang Lair Upgrades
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

    # 32. Gang Territory Districts
    """
    CREATE TABLE IF NOT EXISTS gang_territories (
      guild_id TEXT NOT NULL,
      district_id TEXT NOT NULL,
      controlling_gang_id TEXT,
      influence_points INTEGER NOT NULL DEFAULT 0,
      last_tribute_at INTEGER NOT NULL DEFAULT 0,
      updated_at INTEGER NOT NULL,
      PRIMARY KEY (guild_id, district_id)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_gang_territories ON gang_territories (guild_id, district_id);",

    # 33. Gang Territory Influence Points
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

    # 34. Gang Syndicate Contracts
    """
    CREATE TABLE IF NOT EXISTS gang_contracts (
      guild_id TEXT NOT NULL,
      gang_id TEXT NOT NULL,
      contract_id TEXT NOT NULL,
      progress INTEGER NOT NULL DEFAULT 0,
      target_value INTEGER NOT NULL,
      completed INTEGER NOT NULL DEFAULT 0,
      reward_coins INTEGER NOT NULL,
      expires_at INTEGER NOT NULL,
      PRIMARY KEY (guild_id, gang_id, contract_id)
    );
    """,

    # -------------------------------------------------------------------------
    # 8. Police, Real Estate & Careers
    # -------------------------------------------------------------------------
    # 35. Police Officers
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

    # 36. Real Estate Properties
    """
    CREATE TABLE IF NOT EXISTS properties (
      guild_id TEXT NOT NULL,
      user_id TEXT NOT NULL,
      property_id TEXT NOT NULL DEFAULT '',
      level INTEGER NOT NULL DEFAULT 1,
      last_collect INTEGER NOT NULL DEFAULT 0,
      purchased_at INTEGER NOT NULL,
      PRIMARY KEY (guild_id, user_id, property_id)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_properties_user ON properties (guild_id, user_id);",

    # 37. User Career Jobs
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

    # 38. User Job Shift Cooldowns
    """
    CREATE TABLE IF NOT EXISTS user_job_cooldowns (
      guild_id TEXT NOT NULL,
      user_id TEXT NOT NULL,
      last_shift INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY (guild_id, user_id)
    );
    """,

    # -------------------------------------------------------------------------
    # 9. Reaction Roles
    # -------------------------------------------------------------------------
    # 39. Reaction Roles
    """
    CREATE TABLE IF NOT EXISTS reaction_roles (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      message_id INTEGER NOT NULL,
      channel_id INTEGER NOT NULL,
      guild_id INTEGER NOT NULL,
      emoji TEXT NOT NULL,
      role_id INTEGER NOT NULL,
      created_at INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
      UNIQUE (message_id, emoji)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_reaction_roles_lookup ON reaction_roles (message_id, emoji, role_id);",
    "CREATE INDEX IF NOT EXISTS idx_reaction_roles_guild ON reaction_roles (guild_id, id DESC);",
    "CREATE INDEX IF NOT EXISTS idx_reaction_roles_role ON reaction_roles (role_id);",

    # -------------------------------------------------------------------------
    # 10. Giveaways Schema & Performance Indexes
    # -------------------------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS giveaways (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER,
        channel_id INTEGER,
        message_id INTEGER,
        prize TEXT,
        winners_count INTEGER,
        end_time TEXT,
        host_id INTEGER,
        requirements TEXT,
        participants TEXT,
        ended BOOLEAN DEFAULT 0
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_giveaways_active ON giveaways (ended, end_time);",
    "CREATE INDEX IF NOT EXISTS idx_giveaways_message ON giveaways (message_id);",
    "CREATE INDEX IF NOT EXISTS idx_giveaways_guild_ended ON giveaways (guild_id, ended, id DESC);",
]

# Migration statements for backwards-compatibility and schema harmonization
MIGRATION_STATEMENTS = [
    "ALTER TABLE user_achievements ADD COLUMN unlocked_at INTEGER DEFAULT 0",
    "ALTER TABLE user_achievements ADD COLUMN earned_at TEXT DEFAULT ''",
    "ALTER TABLE reaction_roles ADD COLUMN id INTEGER PRIMARY KEY AUTOINCREMENT",
]
