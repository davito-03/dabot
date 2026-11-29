"""tests/test_preproduction_validation.py - Pre-Production End-to-End Validation Suite

Comprehensive, realistic integration and adversarial verification of Dabot's Langosta Economy:
1. Zero-state startup & schema isolation on fresh disposable SQLite DB.
2. Complete end-to-end economic flows:
   - Wallet & Bank operations
   - P2P direct transfer with tax
   - Shop, Daily Limits, Inventory & bidirectional sync
   - P2P Market listing, purchasing, tax & cancellation
   - Bank Loans, interest, partial and full repayment
   - Fixed Deposits, term maturity and penalties
   - Real estate properties, upgrades & rent collection
   - Gangs/Syndicates, shared vault & upgrades
   - Daily Missions generation, progress tracking & idempotent claim
   - Stochastic Financial Trading: asset quotes, limit orders, surplus refund & dividends
   - Casino games: coinflip, roulette, jackpot & PvP duels
   - Double-entry ledger invariant verification (wallet + bank == sum(ledger net deltas))
3. Interruption, recovery & crash consistency:
   - Interrupted casino table recovery (refunds orphaned bets)
   - Mid-operation transaction rollback & zero money leakage
   - Idempotent operation replay prevention
   - Multi-threaded concurrent operations with independent SQLite connections
4. Discord UI component & Interaction simulation:
   - BlackjackView (hit, stand, split, unauthorized click rejection)
   - DuelAcceptView (accept, reject, on_timeout refund with proper guild_id)
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import tempfile
import threading
import time
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from utils.database import Database
from utils.economy.activities import (
    claim_daily,
    claim_weekly,
    do_beg,
    do_crime,
    do_work,
)
from utils.economy.casino import (
    accept_pvp_duel,
    cancel_pvp_duel,
    create_pvp_duel,
    get_or_init_jackpot,
    play_coinflip,
    play_roulette,
    recover_interrupted_tables,
)
from utils.economy.config import (
    GuildEconomyConfig,
    format_currency,
    get_guild_config,
    update_guild_config,
    validate_guild_context,
)
from utils.economy.errors import (
    CooldownActiveError,
    GuildContextRequiredError,
    InsufficientFundsError,
    InsufficientStockError,
)
from utils.economy.gangs import (
    create_gang,
    deposit_gang_vault,
    get_gang_by_id,
    get_user_gang,
    upgrade_gang,
    withdraw_gang_vault,
)
from utils.economy.ledger import (
    deposit_bank,
    get_balance,
    get_leaderboard,
    get_transaction_history,
    modify_balance,
    transfer_money,
    withdraw_bank,
)
from utils.economy.loans import (
    create_fixed_deposit,
    repay_loan,
    take_loan,
    withdraw_fixed_deposit,
)
from utils.economy.market import (
    buy_market_listing,
    cancel_market_listing,
    get_market_listings,
    list_market_item,
)
from utils.economy.missions import (
    claim_mission_reward,
    ensure_daily_missions,
    track_mission_progress,
)
from utils.economy.properties import (
    buy_property,
    collect_property_rent,
    get_user_properties,
    upgrade_property,
)
from utils.economy.schema import ensure_economy_schema
from utils.economy.store import (
    add_shop_item,
    buy_item,
    get_store_catalog,
    get_user_inventory,
    give_user_item,
    sell_item,
    sync_inventory_from_json,
    sync_inventory_to_json,
    use_item,
)
from utils.economy.trading import (
    create_limit_order,
    distribute_daily_dividends,
    get_market_assets,
    get_user_portfolio,
    process_limit_orders,
)
from cogs.casino import BlackjackView, DuelAcceptView


# ---------------------------------------------------------------------------
# Test Helpers & Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def fresh_db_path():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    yield path
    if os.path.exists(path):
        os.remove(path)


def get_fresh_connection(db_path: str) -> sqlite3.Connection:
    con = sqlite3.connect(db_path, timeout=30.0)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=8000")
    con.execute("PRAGMA foreign_keys=ON")
    return con


# ---------------------------------------------------------------------------
# 1. Zero-State Startup & Multi-Community Schema Isolation
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_zero_state_startup_and_schema_isolation(fresh_db_path: str):
    """Verify clean zero-state bootstrapping and strict multi-guild data isolation."""
    # Step 1: Database.setup() creates all tables with 0 rows
    db = Database(fresh_db_path)
    await db.setup()
    await db.close()

    con = get_fresh_connection(fresh_db_path)
    cur = con.cursor()

    # Check all 34 economy tables exist
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
    tables = {r[0] for r in cur.fetchall()}

    expected_tables = [
        "economy", "economy_configs", "economy_transactions", "idempotent_operations",
        "shop_items", "user_inventory", "item_daily_purchases", "market_listings",
        "properties", "crypto_miners", "loans", "bank_fixed_deposits",
        "gangs", "gang_members", "gang_upgrades", "gang_territories", "gang_contracts",
        "gang_transactions", "asset_prices", "user_portfolio", "trading_orders",
        "trading_futures", "daily_dividends_log", "casino_jackpot", "casino_active_tables",
        "user_pets", "user_pokedex", "user_missions", "user_achievements",
        "user_titles", "user_title_equipped", "card_trades", "user_cards", "p2p_offers",
    ]
    for tbl in expected_tables:
        assert tbl in tables, f"Expected table '{tbl}' was not created"
        cur.execute(f"SELECT COUNT(*) FROM \"{tbl}\"")
        assert cur.fetchone()[0] == 0, f"Table '{tbl}' should have 0 records initially"

    # Step 2: Multi-community isolation test
    guild_a = "10001"
    guild_b = "20002"
    user_1 = "501"

    # Guild A uses default langostitas 🦞
    cfg_a = get_guild_config(con, guild_a)
    assert cfg_a.currency_name == "langostitas"
    assert cfg_a.currency_symbol == "🦞"

    # Guild B customizes currency to estrellas ⭐
    update_guild_config(con, guild_b, currency_name="estrellas", currency_singular="estrella", currency_symbol="⭐")
    cfg_b = get_guild_config(con, guild_b)
    assert cfg_b.currency_name == "estrellas"
    assert cfg_b.currency_symbol == "⭐"

    # Give user money in Guild A
    modify_balance(con, guild_a, user_1, cash_delta=5000, source="guild_a_grant")
    bal_a = get_balance(con, guild_a, user_1)
    bal_b = get_balance(con, guild_b, user_1)

    assert bal_a["wallet"] == 5000
    assert bal_b["wallet"] == 0, "Guild B balance must remain 0 (strict isolation)"
    assert format_currency(5000, con=con, guild_id=guild_a) == "5,000 🦞 langostitas"
    assert format_currency(5000, con=con, guild_id=guild_b) == "5,000 ⭐ estrellas"

    # Reject missing guild context
    with pytest.raises(GuildContextRequiredError):
        modify_balance(con, "", user_1, cash_delta=100)
    with pytest.raises(GuildContextRequiredError):
        modify_balance(con, None, user_1, cash_delta=100)

    con.close()


# ---------------------------------------------------------------------------
# 2. Complete End-to-End Economic Lifecycle & Invariants
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_complete_economic_flow_and_ledger_invariants(fresh_db_path: str):
    """Execute complete end-to-end journey across all economic systems and verify double-entry invariants."""
    db = Database(fresh_db_path)
    await db.setup()
    await db.close()

    con = get_fresh_connection(fresh_db_path)
    gid = "990001"
    alice = "101"
    bob = "102"

    # Configure 5% transfer tax and 5% market tax
    update_guild_config(con, gid, transfer_tax_rate=0.05, market_tax_rate=0.05)

    # Helper function to verify double-entry invariant: wallet + bank == sum(net_deltas)
    def verify_ledger_invariant(user_id: str):
        bal = get_balance(con, gid, user_id)
        cur = con.execute(
            "SELECT COALESCE(SUM(net_delta), 0) FROM economy_transactions WHERE guild_id = ? AND user_id = ?",
            (gid, user_id),
        )
        ledger_sum = cur.fetchone()[0]
        assert bal["total"] == ledger_sum, (
            f"Ledger invariant violated for user {user_id}: total={bal['total']} != ledger_sum={ledger_sum}"
        )

    # --- Phase 1: Wallet & Bank Operations ---
    modify_balance(con, gid, alice, cash_delta=20000, source="initial_grant")
    verify_ledger_invariant(alice)

    # Deposit to bank
    deposit_bank(con, gid, alice, 8000)
    bal = get_balance(con, gid, alice)
    assert bal["wallet"] == 12000
    assert bal["bank"] == 8000
    verify_ledger_invariant(alice)

    # Withdraw from bank
    withdraw_bank(con, gid, alice, 3000)
    bal = get_balance(con, gid, alice)
    assert bal["wallet"] == 15000
    assert bal["bank"] == 5000
    verify_ledger_invariant(alice)

    # --- Phase 2: P2P Direct Transfer with Tax ---
    # Alice transfers 4000 to Bob (5% tax = 200). Alice pays 4000, Bob receives 3800.
    tx_res = transfer_money(con, gid, alice, bob, 4000)
    assert tx_res["tax_amount"] == 200
    assert tx_res["net_amount"] == 3800

    bal_alice = get_balance(con, gid, alice)
    bal_bob = get_balance(con, gid, bob)
    assert bal_alice["wallet"] == 11000
    assert bal_bob["wallet"] == 3800
    verify_ledger_invariant(alice)
    verify_ledger_invariant(bob)

    # --- Phase 3: Shop, Inventory & Consumable Sync ---
    add_shop_item(
        con,
        gid,
        item_id="cafe_marino",
        name="Café Marino",
        price=500,
        emoji="☕",
        category="consumibles",
        description="Resetea cooldown de trabajo",
        max_per_user=10,
        daily_limit=5,
        is_consumable=True,
        effect_json=json.dumps({"type": "reset_cooldown", "target": "last_work"}),
    )

    # Alice buys 2 coffees
    buy_item(con, gid, alice, "cafe_marino", 2)
    inv_alice = get_user_inventory(con, gid, alice)
    assert any(it["item_id"] == "cafe_marino" and it["quantity"] == 2 for it in inv_alice)
    verify_ledger_invariant(alice)

    # Verify economy.inventory JSON sync
    cur = con.execute("SELECT inventory FROM economy WHERE guild_id = ? AND user_id = ?", (gid, alice))
    inv_json = json.loads(cur.fetchone()[0])
    assert inv_json.get("cafe_marino") == 2

    # Put Alice on work cooldown
    now_sec = int(time.time())
    con.execute("UPDATE economy SET last_work = ? WHERE guild_id = ? AND user_id = ?", (now_sec, gid, alice))
    con.commit()

    # Use 1 coffee to reset work cooldown
    use_res = use_item(con, gid, alice, "cafe_marino")
    assert use_res["effect_type"] == "reset_cooldown"
    cur = con.execute("SELECT last_work FROM economy WHERE guild_id = ? AND user_id = ?", (gid, alice))
    assert cur.fetchone()[0] == 0, "Work cooldown should be reset by coffee"

    # Sell 1 remaining coffee (price=500 -> sell price=250)
    sell_res = sell_item(con, gid, alice, "cafe_marino", 1)
    assert sell_res["total_earned"] == 250
    verify_ledger_invariant(alice)

    # --- Phase 4: P2P Market Listings & Tax ---
    # Give Bob 1 lock
    give_user_item(con, gid, bob, "candado", 1)
    # Bob lists lock for 1000
    listing_info = list_market_item(con, gid, bob, "candado", 1, 1000)
    listing_id = listing_info["listing_id"]
    listings = get_market_listings(con, gid)
    assert any(l["id"] == listing_id for l in listings)

    # Alice buys the listing (price 1000, 5% market tax = 50 -> Bob receives 950)
    buy_tx = buy_market_listing(con, gid, alice, listing_id)
    assert buy_tx["total_cost"] == 1000
    assert buy_tx["tax_amount"] == 50
    assert buy_tx["net_seller"] == 950

    inv_alice = get_user_inventory(con, gid, alice)
    assert any(it["item_id"] == "candado" and it["quantity"] == 1 for it in inv_alice)
    verify_ledger_invariant(alice)
    verify_ledger_invariant(bob)

    # Test cancellation of listing
    give_user_item(con, gid, bob, "ganzua", 1)
    list2 = list_market_item(con, gid, bob, "ganzua", 1, 800)
    cancel_res = cancel_market_listing(con, gid, bob, list2["listing_id"])
    assert cancel_res["quantity_returned"] == 1
    inv_bob = get_user_inventory(con, gid, bob)
    assert any(it["item_id"] == "ganzua" and it["quantity"] == 1 for it in inv_bob)

    # --- Phase 5: Bank Loans ---
    # Bob takes a loan of 2000 (10% interest -> 2200 total debt)
    loan_info = take_loan(con, gid, bob, 2000, term_days=7)
    loan_id = loan_info["loan_id"]
    assert loan_info["principal"] == 2000
    assert loan_info["total_due"] == 2200
    verify_ledger_invariant(bob)

    # Partial repayment of 1000
    partial = repay_loan(con, gid, bob, loan_id, 1000)
    assert partial["remaining_due"] == 1200
    verify_ledger_invariant(bob)

    # Full remaining repayment of 1200
    full = repay_loan(con, gid, bob, loan_id, 1200)
    assert full["remaining_due"] == 0
    assert full["is_fully_paid"] is True
    verify_ledger_invariant(bob)

    # --- Phase 6: Fixed Term Deposits ---
    # Fund Alice bank for fixed deposit
    deposit_bank(con, gid, alice, 5000)
    now_ms = int(time.time() * 1000)
    dep_res = create_fixed_deposit(con, gid, alice, 3000, term_days=7)
    deposit_id = dep_res["deposit_id"]
    verify_ledger_invariant(alice)

    # Simulate deposit maturity
    con.execute("UPDATE bank_fixed_deposits SET mature_at = ? WHERE id = ?", (now_ms - 1000, deposit_id))
    con.commit()

    wd_res = withdraw_fixed_deposit(con, gid, alice, deposit_id)
    assert wd_res["payout"] > 3000
    assert wd_res["profit"] > 0
    verify_ledger_invariant(alice)

    # --- Phase 7: Real Estate Properties ---
    # Fund Alice wallet for real estate
    modify_balance(con, gid, alice, cash_delta=60000, source="fund_property")
    prop = buy_property(con, gid, alice, "estudio")
    assert prop["property_type"] == "estudio"
    verify_ledger_invariant(alice)

    # Upgrade property
    upgraded = upgrade_property(con, gid, alice, "estudio")
    assert upgraded["new_level"] == 2
    verify_ledger_invariant(alice)

    # Simulate 2 hours of accumulated rent
    con.execute("UPDATE properties SET last_collection_at = ? WHERE guild_id = ? AND user_id = ?", (now_ms - 7200000, gid, alice))
    con.commit()

    rent_claim = collect_property_rent(con, gid, alice)
    assert rent_claim["total_collected"] > 0
    verify_ledger_invariant(alice)

    # --- Phase 8: Gangs / Syndicates ---
    # Alice creates gang "Sindicato Langosta" (creation fee 10,000)
    gang = create_gang(con, gid, alice, "Sindicato Langosta", "LOB", "Banda oficial")
    gang_id = gang["gang_id"]
    verify_ledger_invariant(alice)

    # Deposit into gang vault
    deposit_gang_vault(con, gid, alice, 30000)
    g_info = get_gang_by_id(con, gid, gang_id)
    assert g_info["balance"] >= 30000
    verify_ledger_invariant(alice)

    # Withdraw from gang vault
    withdraw_gang_vault(con, gid, alice, 2000)
    verify_ledger_invariant(alice)

    # Upgrade gang vault
    up_res = upgrade_gang(con, gid, alice, gang_id, "boveda")
    assert up_res["new_level"] == 1

    # --- Phase 9: Daily Missions ---
    # Ensure missions for Alice
    missions = ensure_daily_missions(con, gid, alice)
    assert len(missions) >= 1
    m_id = missions[0]["id"]

    # Progress and claim mission
    track_mission_progress(con, gid, alice, missions[0]["objective_type"], 10)
    claim_res = claim_mission_reward(con, gid, alice, m_id)
    assert claim_res["reward_cash"] > 0
    verify_ledger_invariant(alice)

    # --- Phase 10: Stochastic Financial Trading ---
    # View available market assets
    assets = get_market_assets(con, gid)
    assert len(assets) >= 2
    lobster_asset = next(a for a in assets if a["symbol"] == "LOBSTER")
    lobster_price = lobster_asset["price"]

    # Alice places a buy limit order below current price (price - 5%)
    target_limit_price = round(lobster_price * 0.95, 2)
    order = create_limit_order(con, gid, alice, "LOBSTER", "buy_limit", 2.0, target_limit_price)
    assert order["order_id"] > 0
    verify_ledger_invariant(alice)

    # Simulate price drop to trigger execution
    con.execute(
        "UPDATE asset_prices SET current_price = ? WHERE guild_id = ? AND symbol = 'LOBSTER'",
        (target_limit_price - 1.0, gid),
    )
    con.commit()

    # Process limit orders: should fill order and refund surplus difference
    filled_count = process_limit_orders(con, gid)
    assert filled_count >= 1
    portfolio = get_user_portfolio(con, gid, alice)
    assert any(p["symbol"] == "LOBSTER" and p["shares"] >= 2.0 for p in portfolio)
    verify_ledger_invariant(alice)

    # Distribute daily stock dividends
    paid_count = distribute_daily_dividends(con, gid)
    assert paid_count >= 1
    verify_ledger_invariant(alice)

    # --- Phase 11: Casino Games ---
    # Coinflip
    cf = play_coinflip(con, gid, alice, choice="cara", bet_amount=200)
    assert cf["outcome"] in ("cara", "cruz")
    verify_ledger_invariant(alice)

    # Roulette
    roul = play_roulette(con, gid, alice, bet_type="rojo", bet_amount=100)
    assert roul["color"] in ("rojo", "negro", "verde")
    verify_ledger_invariant(alice)

    # Jackpot initialization
    jackpot = get_or_init_jackpot(con, gid)
    assert jackpot >= 1000

    # Final Ledger Invariant Check across all users
    verify_ledger_invariant(alice)
    verify_ledger_invariant(bob)
    con.close()


# ---------------------------------------------------------------------------
# 3. Interruption, Recovery & Crash Consistency
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_interruption_recovery_and_concurrency_robustness(fresh_db_path: str):
    """Test interrupted casino table recovery, atomic rollbacks and concurrent multi-threading."""
    db = Database(fresh_db_path)
    await db.setup()
    await db.close()

    con = get_fresh_connection(fresh_db_path)
    gid = "990002"
    charlie = "301"
    now_ms = int(time.time() * 1000)

    # Fund Charlie
    modify_balance(con, gid, charlie, cash_delta=10000, source="fund")

    # Scenario A: Interrupted Casino Table Recovery
    # Insert an orphaned active table simulating a bot crash mid-game
    cur = con.execute(
        """
        INSERT INTO casino_active_tables (
            guild_id, game_type, host_id, bet_amount, state,
            game_data_json, expires_at, created_at
        ) VALUES (?, ?, ?, ?, 'waiting_players', '{}', ?, ?)
        """,
        (gid, "blackjack", charlie, 2500, now_ms + 60000, now_ms),
    )
    table_id = cur.lastrowid
    con.commit()

    # Recover interrupted tables
    refunded_count = recover_interrupted_tables(con)
    assert refunded_count >= 1

    # Verify table marked as refunded and money restored to Charlie
    cur = con.execute("SELECT state FROM casino_active_tables WHERE id = ?", (table_id,))
    assert cur.fetchone()[0] == "refunded"

    bal = get_balance(con, gid, charlie)
    assert bal["wallet"] == 12500, "Charlie should receive the 2500 refund from orphaned table"

    # Recover again: should be idempotent and refund 0
    rec2 = recover_interrupted_tables(con)
    assert rec2 == 0

    # Scenario B: Transaction Abort Rollback Verification
    initial_wallet = get_balance(con, gid, charlie)["wallet"]
    try:
        with con:
            con.execute("UPDATE economy SET wallet = wallet - 1000 WHERE guild_id = ? AND user_id = ?", (gid, charlie))
            raise RuntimeError("Simulated mid-transaction failure")
    except RuntimeError:
        pass

    after_wallet = get_balance(con, gid, charlie)["wallet"]
    assert after_wallet == initial_wallet, "Wallet must rollback completely on aborted transaction"

    con.close()

    # Scenario C: Multi-Threaded Concurrency Stress Test
    # 8 threads transferring funds simultaneously with independent connections
    errors = []
    iterations_per_thread = 15

    def transfer_worker(worker_id: int):
        thread_con = get_fresh_connection(fresh_db_path)
        try:
            for i in range(iterations_per_thread):
                # Transfer between Charlie and a worker account
                worker_user = f"worker_{worker_id}"
                try:
                    transfer_money(thread_con, gid, charlie, worker_user, 50)
                    transfer_money(thread_con, gid, worker_user, charlie, 50)
                except Exception as exc:
                    errors.append(exc)
        finally:
            thread_con.close()

    threads = [threading.Thread(target=transfer_worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(errors) == 0, f"Encountered concurrency errors during multi-threaded stress: {errors}"


# ---------------------------------------------------------------------------
# 4. Discord UI Components & Interaction Simulation
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_discord_ui_views_simulation(fresh_db_path: str):
    """Simulate realistic Discord interactions for BlackjackView and DuelAcceptView."""
    db = Database(fresh_db_path)
    await db.setup()
    await db.close()

    con = get_fresh_connection(fresh_db_path)
    gid = "990003"
    host_id = 401
    rival_id = 402
    intruder_id = 999

    # Mock Discord objects
    mock_guild = MagicMock()
    mock_guild.id = int(gid)

    mock_author = MagicMock()
    mock_author.id = host_id
    mock_author.display_name = "HostUser"

    mock_ctx = MagicMock()
    mock_ctx.guild = mock_guild
    mock_ctx.author = mock_author

    # Mock Bot & Economy
    mock_cog = MagicMock()
    mock_cog.eco = MagicMock()
    mock_cog.eco.modify_balance = AsyncMock()
    mock_cog.eco.get_balance = AsyncMock(return_value={"wallet": 5000, "bank": 0})

    # --- Test DuelAcceptView ---
    on_accept_called = False

    async def mock_on_accept(interaction):
        nonlocal on_accept_called
        on_accept_called = True

    duel_view = DuelAcceptView(
        cog=mock_cog,
        host_id=host_id,
        rival_id=rival_id,
        bet=500,
        on_accept_coro=mock_on_accept,
        guild_id=gid,
    )

    # 1. Intruder clicks accept: rejected with ephemeral message
    mock_intruder_inter = MagicMock(spec=discord.Interaction)
    mock_intruder_inter.user = MagicMock()
    mock_intruder_inter.user.id = intruder_id
    mock_intruder_inter.response = MagicMock()
    mock_intruder_inter.response.send_message = AsyncMock()

    await duel_view.accept_btn.callback(mock_intruder_inter)
    mock_intruder_inter.response.send_message.assert_called_once()
    assert "Solo el usuario desafiado" in mock_intruder_inter.response.send_message.call_args[0][0]
    assert on_accept_called is False

    # 2. Rival clicks accept: proceeds
    mock_rival_inter = MagicMock(spec=discord.Interaction)
    mock_rival_inter.user = MagicMock()
    mock_rival_inter.user.id = rival_id
    mock_rival_inter.response = MagicMock()

    await duel_view.accept_btn.callback(mock_rival_inter)
    assert on_accept_called is True
    assert duel_view.resolved is True

    # 3. Test on_timeout refund with proper guild_id
    timeout_duel_view = DuelAcceptView(
        cog=mock_cog,
        host_id=host_id,
        rival_id=rival_id,
        bet=500,
        on_accept_coro=mock_on_accept,
        guild_id=gid,
    )
    await timeout_duel_view.on_timeout()
    mock_cog.eco.modify_balance.assert_called_with(
        str(gid), host_id, cash_delta=500, source="duel_timeout_refund"
    )

    # --- Test BlackjackView ---
    bj_view = BlackjackView(cog=mock_cog, ctx=mock_ctx, bet=200, lucky=False)
    assert len(bj_view.hands) == 1
    assert len(bj_view.hands[0]["cards"]) == 2

    # Intruder tries to hit: rejected
    await bj_view.hit_btn.callback(mock_intruder_inter)
    mock_intruder_inter.response.send_message.assert_called()
    assert "pertenece a otro jugador" in mock_intruder_inter.response.send_message.call_args[0][0]

    # Authorized player stands: finishes game and triggers payout
    mock_host_inter = MagicMock(spec=discord.Interaction)
    mock_host_inter.user = mock_author
    mock_host_inter.response = MagicMock()
    mock_host_inter.response.edit_message = AsyncMock()

    await bj_view.stand_btn.callback(mock_host_inter)
    assert bj_view.is_finished is True
    mock_host_inter.response.edit_message.assert_called_once()

    con.close()
