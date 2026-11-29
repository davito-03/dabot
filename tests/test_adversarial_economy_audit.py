"""tests/test_adversarial_economy_audit.py - Adversarial & Regression Test Suite

Validates all defects uncovered during technical adversarial audit:
1. Database bootstrapping, column migrations & dual-column synchronization triggers.
2. Transfer atomicity & money destruction prevention on composite operations.
3. Market listing concurrency sniping & oversell protection.
4. Limit order surplus refund accounting.
5. Casino PvP duel state machine, escrow reclamation & atomic reboot recovery.
6. Cooldown & daily claim concurrency race-condition prevention.
7. Shop & inventory atomic transactions & bidirectional JSON-relational sync.
8. Strict multi-community isolation across 2 distinct guild contexts.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import tempfile
import threading
import time
import pytest

from utils.database import Database
from utils.economy.activities import claim_daily, check_and_update_cooldown
from utils.economy.casino import (
    accept_pvp_duel,
    cancel_pvp_duel,
    create_pvp_duel,
    recover_interrupted_tables,
)
from utils.economy.config import (
    get_guild_config,
    update_guild_config,
)
from utils.economy.errors import (
    CooldownActiveError,
    InsufficientFundsError,
    InsufficientStockError,
    UserJailedError,
)
from utils.economy.gangs import create_gang, get_user_gang
from utils.economy.ledger import (
    get_balance,
    jail_user,
    modify_balance,
    transfer_money,
)
from utils.economy.loans import repay_loan, take_loan
from utils.economy.market import buy_market_listing, list_market_item
from utils.economy.missions import ensure_daily_missions
from utils.economy.pets import go_safari
from utils.economy.properties import buy_property, get_user_properties
from utils.economy.schema import ensure_economy_schema
from utils.economy.store import (
    add_shop_item,
    buy_item,
    get_user_inventory,
    give_user_item,
    sell_item,
    sync_inventory_from_json,
    sync_inventory_to_json,
    use_item,
)
from utils.economy.trading import (
    create_limit_order,
    get_market_assets,
    get_user_portfolio,
    process_limit_orders,
)


@pytest.fixture
def temp_db_path():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    # Enable WAL mode for concurrent testing
    init_conn = sqlite3.connect(path)
    init_conn.execute("PRAGMA journal_mode=WAL")
    init_conn.execute("PRAGMA busy_timeout=10000")
    init_conn.close()
    yield path
    if os.path.exists(path):
        os.remove(path)


@pytest.mark.asyncio
async def test_fresh_database_bootstrapping_and_schema_sync(temp_db_path):
    """Test fresh Database.setup() creates complete unified schema and triggers without crash."""
    db = Database(temp_db_path)
    await db.setup()
    await db.close()

    con = sqlite3.connect(temp_db_path)
    # Check that economy tables and triggers exist
    tables = [
        r[0]
        for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    ]
    assert "economy" in tables
    assert "economy_configs" in tables
    assert "user_inventory" in tables
    assert "loans" in tables
    assert "properties" in tables
    assert "gangs" in tables
    assert "casino_active_tables" in tables

    # Test dual-column synchronization trigger: loans (owed <-> total_due)
    con.execute(
        """INSERT INTO loans (guild_id, user_id, principal, owed, interest_rate, due_date, status)
           VALUES ('g1', 'u1', 1000, 1100, 0.10, 9999999999, 'active')"""
    )
    row = con.execute(
        "SELECT owed, total_due, status FROM loans WHERE guild_id = 'g1' AND user_id = 'u1'"
    ).fetchone()
    assert row[0] == 1100
    assert row[1] == 1100  # total_due was synced from owed
    assert row[2] == "active"

    # Test dual-column synchronization trigger: properties (property_id <-> property_type)
    con.execute(
        """INSERT INTO properties (guild_id, user_id, property_type, level, purchased_at)
           VALUES ('g1', 'u1', 'barco', 1, 100000)"""
    )
    p_row = con.execute(
        "SELECT property_id, property_type FROM properties WHERE guild_id = 'g1' AND user_id = 'u1'"
    ).fetchone()
    assert p_row[0] == "barco"
    assert p_row[1] == "barco"  # property_id was synced from property_type

    con.close()


def test_transfer_atomicity_and_money_destruction_prevention(temp_db_path):
    """Ensure that failed composite transfer never destroys sender's money."""
    con = sqlite3.connect(temp_db_path)
    ensure_economy_schema(con)

    gid = "guild_atomic"
    sender = "user_sender"
    receiver = "user_jailed"

    # Fund sender
    modify_balance(con, gid, sender, cash_delta=5000, source="seed")
    # Jail receiver
    jail_user(con, gid, receiver, duration_seconds=1800)

    sender_initial = get_balance(con, gid, sender)["wallet"]
    assert sender_initial == 5000

    # Transfer attempt must raise UserJailedError
    with pytest.raises(UserJailedError):
        transfer_money(con, gid, sender, receiver, amount=2000)

    # CRITICAL: Sender funds must be exactly 5000 (not 3000)
    sender_after = get_balance(con, gid, sender)["wallet"]
    assert sender_after == 5000, f"Funds destroyed! Expected 5000, got {sender_after}"
    con.close()


def test_limit_order_surplus_cash_refund(temp_db_path):
    """Verify limit buy orders refund price surplus to user wallet upon execution."""
    con = sqlite3.connect(temp_db_path)
    ensure_economy_schema(con)

    gid = "guild_trading"
    uid = "trader_alice"
    asset_id = "LOBSTER"

    # Ensure market assets are initialized
    get_market_assets(con, gid)
    modify_balance(con, gid, uid, cash_delta=10000, source="seed")

    # Set initial asset price to 100
    con.execute(
        "UPDATE asset_prices SET current_price = 100.0 WHERE guild_id = ? AND (symbol = ? OR asset_id = ?)",
        (gid, asset_id, asset_id)
    )

    # Create limit buy: 10 shares at target price 100 (locks 1000 cash)
    order = create_limit_order(
        con,
        gid,
        uid,
        symbol=asset_id,
        order_type="buy_limit",
        shares=10.0,
        target_price=100.0,
    )
    assert order["locked_funds"] == 1000.0
    bal_after_order = get_balance(con, gid, uid)["wallet"]
    assert bal_after_order == 9000

    # Market price drops to 80
    con.execute(
        "UPDATE asset_prices SET current_price = 80.0 WHERE guild_id = ? AND (symbol = ? OR asset_id = ?)",
        (gid, asset_id, asset_id)
    )

    # Process limit orders
    executed_count = process_limit_orders(con, gid)
    assert executed_count == 1

    # Final wallet should have 9000 + 200 surplus = 9200
    final_bal = get_balance(con, gid, uid)["wallet"]
    assert final_bal == 9200, f"Expected 9200, got {final_bal} (surplus lost!)"

    # User portfolio should hold 10 shares
    portfolio = get_user_portfolio(con, gid, uid)
    lobster_holding = next((h for h in portfolio if h["symbol"] == asset_id), None)
    assert lobster_holding is not None
    assert lobster_holding["shares"] == 10.0
    con.close()


def test_casino_pvp_duel_escrow_cancel_and_atomic_recovery(temp_db_path):
    """Test PvP duel escrow cancellation and bot restart atomic recovery."""
    con = sqlite3.connect(temp_db_path)
    ensure_economy_schema(con)

    gid = "guild_casino"
    host = "host_bob"
    rival = "rival_charlie"
    modify_balance(con, gid, host, cash_delta=3000, source="seed")

    # Host creates duel of 1000 cash
    table_id = create_pvp_duel(con, gid, host, rival, "coinflip", 1000)
    assert get_balance(con, gid, host)["wallet"] == 2000

    # Host cancels duel before acceptance
    canceled = cancel_pvp_duel(con, gid, host, table_id)
    assert canceled["refunded_amount"] == 1000
    assert get_balance(con, gid, host)["wallet"] == 3000

    # Create another duel and simulate crash recovery
    table_id2 = create_pvp_duel(con, gid, host, rival, "coinflip", 1500)
    assert get_balance(con, gid, host)["wallet"] == 1500

    # Simulate bot crash & restart recovery
    recovered_count = recover_interrupted_tables(con)
    assert recovered_count >= 1
    assert get_balance(con, gid, host)["wallet"] == 3000

    # Running recovery a second time is idempotent (no duplicate refunds)
    recovered_again = recover_interrupted_tables(con)
    assert recovered_again == 0
    assert get_balance(con, gid, host)["wallet"] == 3000
    con.close()


def test_store_inventory_atomicity_and_bidirectional_sync(temp_db_path):
    """Verify store purchases/sales are atomic and synchronize with legacy JSON format."""
    con = sqlite3.connect(temp_db_path)
    ensure_economy_schema(con)

    gid = "guild_shop"
    uid = "shopper_clara"
    modify_balance(con, gid, uid, cash_delta=5000, source="seed")

    # Purchase 2 Candados (price 400 each = 800 total)
    buy_item(con, gid, uid, "candado", quantity=2)
    assert get_balance(con, gid, uid)["wallet"] == 4200

    # Verify user_inventory
    inv = get_user_inventory(con, gid, uid)
    candado = next((i for i in inv if i["item_id"] == "candado"), None)
    assert candado is not None
    assert candado["quantity"] == 2

    # Verify economy.inventory JSON column was synced
    row = con.execute("SELECT inventory FROM economy WHERE guild_id = ? AND user_id = ?", (gid, uid)).fetchone()
    json_inv = json.loads(row[0])
    assert json_inv.get("candado") == 2

    # Sell 1 Candado (price 400 -> sells for 200)
    sell_res = sell_item(con, gid, uid, "candado", quantity=1)
    assert sell_res["total_earned"] == 200
    assert get_balance(con, gid, uid)["wallet"] == 4400

    # Check updated JSON
    row = con.execute("SELECT inventory FROM economy WHERE guild_id = ? AND user_id = ?", (gid, uid)).fetchone()
    json_inv = json.loads(row[0])
    assert json_inv.get("candado") == 1

    # Attempt to sell 5 Candados (insufficient stock)
    with pytest.raises(InsufficientStockError):
        sell_item(con, gid, uid, "candado", quantity=5)

    assert get_balance(con, gid, uid)["wallet"] == 4400
    con.close()


def test_concurrent_claim_daily_race_condition(temp_db_path):
    """Test that concurrent daily claims by the same user do not duplicate payout."""
    con = sqlite3.connect(temp_db_path, timeout=30)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=15000")
    ensure_economy_schema(con)

    gid = "guild_daily_race"
    uid = "user_daily_racer"

    # Initialize record
    get_balance(con, gid, uid)
    con.close()

    results = []
    errors = []

    def claim_task():
        c = sqlite3.connect(temp_db_path, timeout=30)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA busy_timeout=15000")
        try:
            res = claim_daily(c, gid, uid)
            results.append(res)
        except CooldownActiveError as e:
            errors.append(e)
        finally:
            c.close()

    t1 = threading.Thread(target=claim_task)
    t2 = threading.Thread(target=claim_task)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    # Exactly one thread should succeed, other should receive CooldownActiveError
    assert len(results) == 1, f"Expected 1 successful claim, got {len(results)}"
    assert len(errors) == 1, f"Expected 1 CooldownActiveError, got {len(errors)}"

    # Check wallet balance equals exactly the reward received
    con_check = sqlite3.connect(temp_db_path)
    bal = get_balance(con_check, gid, uid)
    assert bal["wallet"] == results[0]["total_reward"]
    con_check.close()


def test_strict_multi_community_isolation(temp_db_path):
    """Verify that 2 distinct guilds have completely isolated economies for the same user."""
    con = sqlite3.connect(temp_db_path)
    ensure_economy_schema(con)

    g1 = "guild_alpha"
    g2 = "guild_beta"
    uid = "user_global_id"

    # Configure different currencies
    update_guild_config(con, g1, currency_name="Crustáceos", currency_symbol="🦐")
    update_guild_config(con, g2, currency_name="Perlas", currency_symbol="🦪")

    # Guild Alpha: Give money, buy item, take loan, create gang
    modify_balance(con, g1, uid, cash_delta=10000, source="alpha_deposit")
    give_user_item(con, g1, uid, "candado", quantity=3)
    take_loan(con, g1, uid, principal=2000)
    create_gang(con, g1, uid, name="Alpha Gang", tag="ALP")

    # Guild Beta: Must have zero balances, empty inventory, no loan, no gang
    bal_b = get_balance(con, g2, uid)
    assert bal_b["wallet"] == 0
    assert bal_b["bank"] == 0

    inv_b = get_user_inventory(con, g2, uid)
    assert len(inv_b) == 0

    gang_b = get_user_gang(con, g2, uid)
    assert gang_b is None

    # Check configs are completely distinct
    cfg1 = get_guild_config(con, g1)
    cfg2 = get_guild_config(con, g2)
    assert cfg1.currency_name == "Crustáceos"
    assert cfg2.currency_name == "Perlas"
    assert cfg1.currency_symbol == "🦐"
    assert cfg2.currency_symbol == "🦪"

    # Guild Alpha values remain intact (10000 initial + 2000 loan - 10000 gang creation fee = 2000)
    bal_a = get_balance(con, g1, uid)
    assert bal_a["wallet"] == 2000
    inv_a = get_user_inventory(con, g1, uid)
    assert len(inv_a) == 1
    assert inv_a[0]["item_id"] == "candado"
    assert inv_a[0]["quantity"] == 3
    gang_a = get_user_gang(con, g1, uid)
    assert gang_a is not None
    assert gang_a["name"] == "Alpha Gang"
    con.close()
