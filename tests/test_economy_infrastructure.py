"""
Unit and integration tests for DaBot MMO Economy schema, EconomyDB, and SyncEconomyDB.
"""

import asyncio
import os
import sqlite3
import tempfile
import time
import pytest

from utils.database import Database
from utils.economy.schema import ensure_economy_schema
from utils.economy_schema import ECONOMY_TABLE_NAMES, ECONOMY_STATEMENTS, MIGRATION_STATEMENTS
from utils.economy_db import (
    EconomyCache,
    EconomyCooldownCache,
    EconomyDB,
    SyncEconomyDB,
    InsufficientFundsError,
    EconomyError,
    ItemNotFoundError,
    get_balance as module_get_balance,
    modify_balance as module_modify_balance,
    get_inventory as module_get_inventory,
    get_gang as module_get_gang,
    add_reaction_role,
    get_reaction_role,
    get_guild_reaction_roles,
    delete_reaction_role_by_id,
    get_all_monitored_messages,
    get_guild_giveaways_summary,
    end_giveaway_db,
)


@pytest.fixture
def temp_db_path():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        path = f.name
    yield path
    if os.path.exists(path):
        os.remove(path)


@pytest.mark.asyncio
async def test_schema_creation_and_tables(temp_db_path):
    db = Database(temp_db_path)
    await db.setup()

    conn = sqlite3.connect(temp_db_path)
    cur = conn.cursor()
    tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    conn.close()

    for table_name in ECONOMY_TABLE_NAMES:
        assert table_name in tables, f"Missing table {table_name}"

    await db.close()


def test_economy_cache():
    cache = EconomyCache(max_size=3, default_ttl=0.2)
    cache.set("a", 1)
    cache.set("b", 2)
    cache.set("c", 3)

    assert cache.get("a") == 1
    assert cache.get("b") == 2
    assert cache.get("c") == 3

    # Test eviction on max size
    cache.set("d", 4)
    assert cache.get("d") == 4
    # 'a' was accessed most recently before 'b' and 'c', so oldest accessed key evicted

    # Test TTL expiration
    time.sleep(0.25)
    assert cache.get("d") is None


def test_cooldown_cache():
    cd_cache = EconomyCooldownCache(max_size=100)
    can_exec, rem = cd_cache.check("100", "200", "work")
    assert can_exec is True
    assert rem == 0.0

    cd_cache.set("100", "200", "work", 10.0)
    can_exec, rem = cd_cache.check("100", "200", "work")
    assert can_exec is False
    assert rem > 8.0

    cd_cache.clear_user("100", "200", "work")
    can_exec, rem = cd_cache.check("100", "200", "work")
    assert can_exec is True


@pytest.mark.asyncio
async def test_balances_and_transactions(temp_db_path):
    db = Database(temp_db_path)
    await db.setup()
    eco = EconomyDB(db)

    # 1. Provision default balance
    bal = await eco.get_balance(1001, 2001)
    assert bal["wallet"] == 0
    assert bal["bank"] == 0
    assert bal["total"] == 0

    # 2. Add cash
    bal = await eco.modify_balance(1001, 2001, cash_delta=500, source="daily")
    assert bal["wallet"] == 500
    assert bal["bank"] == 0
    assert bal["total"] == 500

    # 3. Deposit to bank
    bal = await eco.deposit(1001, 2001, amount=200)
    assert bal["wallet"] == 300
    assert bal["bank"] == 200

    # 4. Withdraw from bank
    bal = await eco.withdraw(1001, 2001, amount=100)
    assert bal["wallet"] == 400
    assert bal["bank"] == 100

    # 5. Insufficient funds check
    with pytest.raises(InsufficientFundsError):
        await eco.modify_balance(1001, 2001, cash_delta=-1000, allow_negative=False)

    # 6. Allow negative balance
    bal = await eco.modify_balance(1001, 2001, cash_delta=-500, allow_negative=True)
    assert bal["wallet"] == -100

    # 7. Transfer
    # Give user 2001 some positive cash first
    await eco.modify_balance(1001, 2001, cash_delta=1000, allow_negative=True)
    transfer_res = await eco.transfer(1001, 2001, 2002, amount=300)
    assert transfer_res["amount"] == 300
    assert transfer_res["recipient"]["wallet"] == 300

    # 8. Check audit transactions
    tx_rows = await db.fetch_all(
        "SELECT delta_wallet, new_wallet, source FROM economy_transactions WHERE guild_id = ? AND user_id = ?",
        "1001", "2001"
    )
    assert len(tx_rows) >= 4

    await db.close()


@pytest.mark.asyncio
async def test_leaderboard(temp_db_path):
    db = Database(temp_db_path)
    await db.setup()
    eco = EconomyDB(db)

    await eco.modify_balance(999, 1, cash_delta=100)
    await eco.modify_balance(999, 2, cash_delta=500)
    await eco.modify_balance(999, 3, cash_delta=250)

    lb = await eco.get_leaderboard(999, kind="wallet", limit=10)
    assert len(lb) == 3
    assert lb[0]["user_id"] == "2"
    assert lb[0]["wallet"] == 500
    assert lb[1]["user_id"] == "3"
    assert lb[2]["user_id"] == "1"

    await db.close()


@pytest.mark.asyncio
async def test_cooldowns_and_jail(temp_db_path):
    db = Database(temp_db_path)
    await db.setup()
    eco = EconomyDB(db)

    # Work cooldown
    can_work, rem = await eco.check_cooldown(1, 1, "work", cooldown_seconds=60)
    assert can_work is True
    assert rem == 0.0

    await eco.set_cooldown(1, 1, "work", duration_seconds=60)
    can_work, rem = await eco.check_cooldown(1, 1, "work", cooldown_seconds=60)
    assert can_work is False
    assert rem > 50.0

    # Jail
    is_jailed, j_rem = await eco.check_jail(1, 1)
    assert is_jailed is False

    await eco.apply_jail(1, 1, duration_seconds=120)
    is_jailed, j_rem = await eco.check_jail(1, 1)
    assert is_jailed is True
    assert j_rem > 100.0

    await eco.release_jail(1, 1)
    is_jailed, j_rem = await eco.check_jail(1, 1)
    assert is_jailed is False

    await db.close()


@pytest.mark.asyncio
async def test_inventory_and_shop(temp_db_path):
    db = Database(temp_db_path)
    await db.setup()
    eco = EconomyDB(db)

    # Inventory empty initially
    inv = await eco.get_inventory(1, 10)
    assert inv == {}

    # Give item
    inv = await eco.give_item(1, 10, "potion", 3)
    assert inv["potion"] == 3
    assert await eco.has_item(1, 10, "potion", 2) is True
    assert await eco.has_item(1, 10, "potion", 4) is False

    # Take item
    taken = await eco.take_item(1, 10, "potion", 1)
    assert taken is True
    assert (await eco.get_inventory(1, 10))["potion"] == 2

    # Shop setup & buy
    await db.execute(
        """INSERT INTO shop_items (guild_id, item_id, name, price, description, type, created_at)
           VALUES ('1', 'shield', 'Iron Shield', 150, 'A sturdy shield', 'item', ?)""",
        int(time.time() * 1000)
    )
    catalog = await eco.get_shop_catalog(1)
    assert len(catalog) == 1
    assert catalog[0]["name"] == "Iron Shield"

    # Buy item with sufficient funds
    await eco.modify_balance(1, 10, cash_delta=500)
    buy_res = await eco.buy_item(1, 10, "shield", quantity=2)
    assert buy_res["success"] is True
    assert buy_res["total_cost"] == 300
    assert (await eco.get_balance(1, 10))["wallet"] == 200
    assert (await eco.get_inventory(1, 10))["shield"] == 2

    # Sell item
    sell_res = await eco.sell_item(1, 10, "shield", quantity=1)
    assert sell_res["success"] is True
    assert (await eco.get_inventory(1, 10))["shield"] == 1

    await db.close()


@pytest.mark.asyncio
async def test_gangs_system(temp_db_path):
    db = Database(temp_db_path)
    await db.setup()
    eco = EconomyDB(db)

    # Leader balance
    await eco.modify_balance(50, 100, cash_delta=100000)

    # Create gang
    gang = await eco.create_gang(50, 100, "The Cobras", "COB", "Deadly venom", cost=50000)
    assert gang["name"] == "The Cobras"
    assert gang["tag"] == "COB"
    assert (await eco.get_balance(50, 100))["wallet"] == 50000

    # Get gang
    member_gang = await eco.get_gang(50, 100)
    assert member_gang is not None
    assert member_gang["tag"] == "COB"
    assert member_gang["user_role"] == "leader"

    # Deposit to vault
    await eco.deposit_to_gang_vault(50, 100, gang["id"], 20000)
    vault_bal = await eco.modify_gang_vault(50, gang["id"], 0)
    assert vault_bal == 20000

    # Upgrade lair
    upgrade_res = await eco.upgrade_gang_lair(50, gang["id"], "armory", cost=5000)
    assert upgrade_res["new_level"] == 1
    assert await eco.modify_gang_vault(50, gang["id"], 0) == 15000

    # Territories & Influence
    await eco.update_territory_influence(50, "downtown", gang["id"], 100)
    territories = await eco.get_territories(50)
    assert len(territories) == 1
    assert territories[0]["district_id"] == "downtown"
    assert territories[0]["controlling_gang_id"] == gang["id"]
    assert territories[0]["influence_points"] == 100

    await db.close()


@pytest.mark.asyncio
async def test_careers_and_shifts(temp_db_path):
    db = Database(temp_db_path)
    await db.setup()
    eco = EconomyDB(db)

    # Assign career
    ok, msg = await eco.assign_user_job(10, 42, "miner")
    assert ok is True
    job = await eco.get_user_job(10, 42)
    assert job["job_id"] == "miner"
    assert job["level"] == 1
    assert job["xp"] == 0

    # Add XP & level up
    res = await eco.add_job_xp(10, 42, 250)
    assert res["leveled_up"] is True
    assert res["new_level"] == 2
    assert res["current_xp"] == 50

    # Record shift
    shift_res = await eco.record_job_shift(10, 42, salary=350)
    assert shift_res["salary"] == 350
    bal = await eco.get_balance(10, 42)
    assert bal["wallet"] == 350

    await db.close()


@pytest.mark.asyncio
async def test_mining_and_trading(temp_db_path):
    db = Database(temp_db_path)
    await db.setup()
    eco = EconomyDB(db)

    # Miner
    miner = await eco.get_or_create_miner(1, 77)
    assert miner["rig_tier"] == 1
    assert miner["target_asset"] == "nexocoin"

    await eco.modify_balance(1, 77, cash_delta=10000)
    upgraded = await eco.upgrade_miner_rig(1, 77, cost=2000, new_tier=2)
    assert upgraded["rig_tier"] == 2

    # Asset prices
    await db.execute(
        """INSERT INTO asset_prices (asset_id, name, symbol, type, current_price, open_24h_price, high_24h_price, low_24h_price, updated_at)
           VALUES ('nexo', 'Nexo Coin', 'NEXO', 'crypto', 10.0, 10.0, 12.0, 9.0, ?)""",
        int(time.time() * 1000)
    )
    prices = await eco.get_asset_prices()
    assert len(prices) == 1
    assert prices[0]["symbol"] == "NEXO"

    # Buy asset
    buy_asset_res = await eco.buy_asset(1, 77, "nexo", amount=50.0)
    assert buy_asset_res["total_cost"] == 500

    portfolio = await eco.get_user_portfolio(1, 77)
    assert len(portfolio) == 1
    assert portfolio[0]["amount"] == 50.0
    assert portfolio[0]["current_value"] == 500.0

    # Sell asset
    sell_res = await eco.sell_asset(1, 77, "nexo", amount=20.0)
    assert sell_res["revenue"] == 200
    portfolio = await eco.get_user_portfolio(1, 77)
    assert portfolio[0]["amount"] == 30.0

    await db.close()


@pytest.mark.asyncio
async def test_reaction_roles_and_giveaways(temp_db_path):
    db = Database(temp_db_path)
    await db.setup()

    # Reaction role
    rr_id = await add_reaction_role(db, guild_id=123, channel_id=456, message_id=789, emoji="⭐", role_id=999)
    assert rr_id > 0

    role_id = await get_reaction_role(db, message_id=789, emoji="⭐")
    assert role_id == 999

    rrs = await get_guild_reaction_roles(db, guild_id=123)
    assert len(rrs) == 1
    assert rrs[0]["emoji"] == "⭐"

    monitored = await get_all_monitored_messages(db)
    assert 789 in monitored

    await delete_reaction_role_by_id(db, guild_id=123, rr_id=rrs[0]["id"])
    assert await get_reaction_role(db, message_id=789, emoji="⭐") is None

    # Giveaways
    await db.execute(
        """INSERT INTO giveaways (guild_id, channel_id, message_id, prize, winners_count, end_time, host_id, requirements, participants, ended)
           VALUES (123, 456, 789, 'Discord Nitro', 1, '2099-01-01T00:00:00', 111, '{}', '[10, 20, 30]', 0)"""
    )
    giveaways = await get_guild_giveaways_summary(db, guild_id=123)
    assert len(giveaways) == 1
    assert giveaways[0]["prize"] == "Discord Nitro"
    assert giveaways[0]["entry_count"] == 3
    assert giveaways[0]["status"] == "active"

    await end_giveaway_db(db, giveaways[0]["id"])
    giveaways = await get_guild_giveaways_summary(db, guild_id=123)
    assert giveaways[0]["ended"] is True
    assert giveaways[0]["status"] == "ended"

    await db.close()


def test_sync_economy_db(temp_db_path):
    # Initialize schema first with sqlite3
    conn = sqlite3.connect(temp_db_path)
    for stmt in ECONOMY_STATEMENTS:
        conn.execute(stmt)
    conn.commit()
    ensure_economy_schema(conn)  # como hace el bot: añade las columnas que falten

    sync_db = SyncEconomyDB(temp_db_path)
    # 1. Modify balance
    res = sync_db.modify_balance(conn, guild_id=777, user_id=888, cash_delta=1500)
    assert res["wallet"] == 1500

    # 2. Get balance
    bal = sync_db.get_balance(conn, guild_id=777, user_id=888)
    assert bal["wallet"] == 1500

    # 3. Create giveaway & end giveaway
    gw_id = sync_db.create_giveaway(conn, guild_id=777, channel_id=1, message_id=2, prize="Key", winners_count=1, end_time="2099-01-01")
    assert gw_id > 0
    gws = sync_db.get_giveaways(conn, guild_id=777)
    assert len(gws) == 1
    assert gws[0]["prize"] == "Key"

    sync_db.end_giveaway(conn, gw_id)
    gws = sync_db.get_giveaways(conn, guild_id=777)
    assert gws[0]["ended"] is True

    # 4. Reaction role
    rr_id = sync_db.create_reaction_role(conn, guild_id=777, channel_id=1, message_id=2, emoji="🎉", role_id=333)
    assert rr_id > 0
    rrs = sync_db.get_reaction_roles(conn, guild_id=777)
    assert len(rrs) == 1
    assert rrs[0]["emoji"] == "🎉"

    conn.close()


@pytest.mark.asyncio
async def test_module_level_interface_contracts(temp_db_path):
    db = Database(temp_db_path)
    await db.setup()

    # Test module-level contracts with explicit db passed
    bal = await module_modify_balance(100, 200, cash_delta=400, bank_delta=100, db=db)
    assert bal["wallet"] == 400
    assert bal["bank"] == 100

    b = await module_get_balance(100, 200, db=db)
    assert b["total"] == 500

    inv = await module_get_inventory(100, 200, db=db)
    assert inv == {}

    gang = await module_get_gang(100, 200, db=db)
    assert gang is None

    await db.close()


@pytest.mark.asyncio
async def test_user_achievements_coexistence(temp_db_path):
    db = Database(temp_db_path)
    await db.setup()

    # 1. Existing cogs/achievements.py pattern: integer achievement_id with earned_at TEXT
    await db.execute(
        "INSERT INTO user_achievements (user_id, guild_id, achievement_id, earned_at) VALUES (?, ?, ?, ?)",
        12345, 67890, 5, "2026-09-21T12:00:00"
    )
    row_bot = await db.fetch(
        "SELECT user_id, guild_id, achievement_id, earned_at, unlocked_at FROM user_achievements WHERE user_id = ? AND achievement_id = ?",
        12345, 5
    )
    assert row_bot is not None
    assert row_bot[0] == 12345
    assert row_bot[2] == 5
    assert row_bot[3] == "2026-09-21T12:00:00"

    # 2. Nexo economy achievements pattern: string achievement_id with unlocked_at INTEGER
    await db.execute(
        "INSERT INTO user_achievements (guild_id, user_id, achievement_id, unlocked_at) VALUES (?, ?, ?, ?)",
        "67890", "12345", "ahorrador_1", 1726912800000
    )
    row_eco = await db.fetch(
        "SELECT guild_id, user_id, achievement_id, unlocked_at FROM user_achievements WHERE user_id = ? AND achievement_id = ?",
        "12345", "ahorrador_1"
    )
    assert row_eco is not None
    assert row_eco[2] == "ahorrador_1"
    assert row_eco[3] == 1726912800000

    await db.close()


def test_live_dabot_db_verification():
    live_path = os.environ.get("DABOT_LIVE_DB", "/opt/dabot/data/dabot.db")
    if not os.path.exists(live_path):
        pytest.skip(f"Live database {live_path} not available here")

    # Read-only: never take write locks on the production database from a test.
    conn = sqlite3.connect(f"file:{live_path}?mode=ro", uri=True)
    cur = conn.cursor()
    tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    indexes = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
    conn.close()

    # Verify all 39 tables exist
    for t in ECONOMY_TABLE_NAMES:
        assert t in tables, f"Missing table in live dabot.db: {t}"

    # Verify key compound indexes exist
    expected_indexes = [
        "idx_eco_wallet",
        "idx_eco_bank",
        "idx_eco_net",
        "idx_eco_week",
        "idx_eco_tx_guild_user",
        "idx_reaction_roles_lookup",
        "idx_reaction_roles_guild",
        "idx_reaction_roles_role",
        "idx_giveaways_active",
        "idx_giveaways_message",
        "idx_giveaways_guild_ended",
        "idx_gangs_guild",
        "idx_gang_members_gang",
        "idx_bank_heists_guild",
    ]
    for idx in expected_indexes:
        assert idx in indexes, f"Missing index in live dabot.db: {idx}"



def test_economy_cooldowns_are_stored_as_durations():
    """El tercer dato de set_cooldown es una hora: pasarle segundos dejaba todas las esperas sin efecto."""
    import re
    from pathlib import Path

    for path in Path("cogs").glob("*.py"):
        found = re.findall(r'set_cooldown\([^)]*"[a-z]+", [1-9]\d*\)', path.read_text(encoding="utf-8"))
        assert not found, f"{path}: {found}"
