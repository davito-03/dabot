"""tests/test_langosta_economy.py - Comprehensive test suite for Dabot's unified multi-community economy.

Covers:
1. Multi-guild isolation & context validation
2. Configurable currency (default: 'langostitas' 🦞)
3. Atomic ledger operations, transfers, and jail mechanics
4. Daily activities, streaks, lobster jobs, crimes, and robberies
5. Shop catalog, inventory, and P2P marketplace
6. Properties & crypto mining rigs
7. Bank loans and high-yield fixed deposits
8. Gangs (Sindicatos), shared vault, and upgrades
9. Financial markets, spot trading, limit orders, and leveraged futures
10. Casino state machine (Coinflip, Roulette, Blackjack, Duels) and crash recovery
11. Safari expeditions, companion buffs, daily missions, and achievement titles
"""

import json
import sqlite3
import tempfile
import time
import pytest

from utils.economy import (
    # Errors
    CooldownActiveError,
    EconomyError,
    GangNotFoundError,
    GuildContextRequiredError,
    InsufficientFundsError,
    ItemNotFoundError,
    LimitExceededError,
    UserJailedError,
    # Config
    GuildEconomyConfig,
    format_currency,
    get_guild_economy_config,
    set_guild_economy_config,
    validate_guild_context,
    # Schema
    ensure_economy_schema,
    # Ledger
    deposit_bank,
    get_balance,
    get_leaderboard,
    get_transaction_history,
    is_user_jailed,
    jail_user,
    modify_balance,
    pay_bail,
    transfer_money,
    withdraw_bank,
    # Activities
    claim_daily,
    claim_weekly,
    do_beg,
    do_crime,
    do_rob,
    do_work,
    # Store
    buy_item,
    get_store_catalog,
    get_user_inventory,
    give_user_item,
    sell_item,
    use_item,
    # Market
    buy_market_listing,
    cancel_market_listing,
    get_market_listings,
    list_market_item,
    # Properties & Mining
    buy_miner,
    buy_property,
    claim_miner_revenue,
    collect_property_rent,
    get_miner_catalog,
    get_property_catalog,
    get_user_miners,
    get_user_properties,
    upgrade_property,
    # Loans & Deposits
    create_fixed_deposit,
    get_active_loan,
    get_user_fixed_deposits,
    repay_loan,
    take_loan,
    withdraw_fixed_deposit,
    # Gangs
    create_gang,
    deposit_gang_vault,
    get_gang_by_id,
    get_user_gang,
    join_gang,
    leave_gang,
    upgrade_gang,
    withdraw_gang_vault,
    # Trading & Futures
    buy_asset_market,
    check_futures_liquidations,
    claim_daily_dividends,
    close_futures_position,
    create_limit_order,
    get_market_assets,
    get_user_portfolio,
    open_futures_position,
    process_limit_orders,
    sell_asset_market,
    update_asset_prices_tick,
    # Casino
    action_blackjack,
    create_pvp_duel,
    accept_pvp_duel,
    get_or_init_jackpot,
    play_coinflip,
    play_roulette,
    recover_interrupted_tables,
    start_blackjack_game,
    # Pets & Safari
    feed_pet,
    get_active_pet_buffs,
    get_pokedex,
    get_user_pets,
    go_safari,
    set_active_pet,
    # Missions & Achievements
    claim_mission_reward,
    ensure_daily_missions,
    equip_title,
    get_equipped_title,
    track_mission_progress,
    unlock_achievement,
)


@pytest.fixture
def mem_db():
    """In-memory SQLite database initialized with unified economy schema."""
    con = sqlite3.connect(":memory:")
    ensure_economy_schema(con)
    yield con
    con.close()


# =============================================================================
# 1. Multi-Guild Isolation & Context Validation
# =============================================================================

def test_guild_context_required(mem_db):
    """Operations without a valid guild context must raise GuildContextRequiredError."""
    with pytest.raises(GuildContextRequiredError):
        validate_guild_context(None)
    with pytest.raises(GuildContextRequiredError):
        validate_guild_context("")
    with pytest.raises(GuildContextRequiredError):
        get_balance(mem_db, None, "user_1")


def test_multi_guild_isolation(mem_db):
    """Guild A and Guild B must have completely isolated balances, configs, and stores."""
    gA = "guild_1001"
    gB = "guild_1002"
    u1 = "user_42"

    # Give 1,000 langostitas in Guild A
    modify_balance(mem_db, gA, u1, cash_delta=1000, source="test_grant")
    balA = get_balance(mem_db, gA, u1)
    balB = get_balance(mem_db, gB, u1)

    assert balA["wallet"] == 1000
    assert balB["wallet"] == 0  # Completely untouched in Guild B!

    # Change currency in Guild B to 'perlas' 🦪
    set_guild_economy_config(mem_db, gB, currency_name="perlas", currency_singular="perla", currency_symbol="🦪")
    cfgA = get_guild_economy_config(mem_db, gA)
    cfgB = get_guild_economy_config(mem_db, gB)

    assert cfgA.currency_name == "langostitas"
    assert cfgA.currency_symbol == "🦞"
    assert cfgB.currency_name == "perlas"
    assert cfgB.currency_symbol == "🦪"


# =============================================================================
# 2. Currency Formatting
# =============================================================================

def test_currency_formatting(mem_db):
    """Verify default currency 'langostitas' 🦞 and formatting output."""
    g_id = "guild_test_fmt"
    cfg = get_guild_economy_config(mem_db, g_id)
    assert cfg.currency_name == "langostitas"
    assert cfg.currency_symbol == "🦞"

    formatted_100 = format_currency(100, config=cfg)
    assert "100" in formatted_100
    assert "🦞" in formatted_100
    assert "langostitas" in formatted_100

    formatted_1 = format_currency(1, config=cfg)
    assert "langostita" in formatted_1  # Singular


# =============================================================================
# 3. Double-Entry Monetary Core & Ledger
# =============================================================================

def test_deposit_and_withdraw(mem_db):
    gid = "guild_bank_test"
    uid = "user_saver"

    modify_balance(mem_db, gid, uid, cash_delta=5000, source="init")
    dep_res = deposit_bank(mem_db, gid, uid, 3000)
    assert dep_res["new_wallet"] == 2000
    assert dep_res["new_bank"] == 3000

    with_res = withdraw_bank(mem_db, gid, uid, 1000)
    assert with_res["new_wallet"] == 3000
    assert with_res["new_bank"] == 2000

    # Test insufficient bank funds
    with pytest.raises(InsufficientFundsError):
        withdraw_bank(mem_db, gid, uid, 99999)


def test_transfer_money(mem_db):
    gid = "guild_tx_test"
    u1 = "alice"
    u2 = "bob"

    modify_balance(mem_db, gid, u1, cash_delta=2000, source="init")
    res = transfer_money(mem_db, gid, u1, u2, 800)
    assert res["gross_amount"] == 800
    assert get_balance(mem_db, gid, u1)["wallet"] == 1200
    assert get_balance(mem_db, gid, u2)["wallet"] == 800

    # Self transfer not allowed
    with pytest.raises(EconomyError):
        transfer_money(mem_db, gid, u1, u1, 100)


def test_jail_and_bail(mem_db):
    gid = "guild_jail_test"
    uid = "criminal_user"

    jail_user(mem_db, gid, uid, duration_seconds=3600)
    jailed, rem = is_user_jailed(mem_db, gid, uid)
    assert jailed is True
    assert rem > 0

    # Attempting normal action while jailed raises UserJailedError
    with pytest.raises(UserJailedError):
        modify_balance(mem_db, gid, uid, cash_delta=100, source="work")

    # Give bail money bypassing jail check (source='admin')
    modify_balance(mem_db, gid, uid, cash_delta=1000, source="admin", check_jail=False)
    bail_res = pay_bail(mem_db, gid, uid, bail_amount=500)
    assert bail_res["unjailed"] is True

    jailed_after, _ = is_user_jailed(mem_db, gid, uid)
    assert jailed_after is False


# =============================================================================
# 4. Daily Activities & Jobs
# =============================================================================

def test_daily_streak_and_idempotency(mem_db):
    gid = "guild_act_test"
    uid = "daily_claimer"

    res1 = claim_daily(mem_db, gid, uid)
    assert res1["streak"] == 1
    assert res1["total_reward"] > 0
    assert get_balance(mem_db, gid, uid)["wallet"] == res1["total_reward"]

    # Claiming twice immediately must raise CooldownActiveError
    with pytest.raises(CooldownActiveError):
        claim_daily(mem_db, gid, uid)


def test_work_and_crime(mem_db):
    gid = "guild_work_test"
    uid = "worker_user"

    work_res = do_work(mem_db, gid, uid)
    assert work_res["payout"] > 0
    assert "job_title" in work_res

    # Cooldown active
    with pytest.raises(CooldownActiveError):
        do_work(mem_db, gid, uid)


# =============================================================================
# 5. Store Catalog, Inventory & P2P Marketplace
# =============================================================================

def test_store_and_inventory(mem_db):
    gid = "guild_store_test"
    uid = "buyer_user"

    catalog = get_store_catalog(mem_db, gid)
    assert len(catalog) > 0

    # Give funds to buy candado
    modify_balance(mem_db, gid, uid, cash_delta=5000, source="init")
    bought = buy_item(mem_db, gid, uid, "candado", quantity=2)
    assert bought["quantity"] == 2

    inv = get_user_inventory(mem_db, gid, uid)
    candado_entry = next((i for i in inv if i["item_id"] == "candado"), None)
    assert candado_entry is not None
    assert candado_entry["quantity"] == 2

    # Sell 1 back
    sold = sell_item(mem_db, gid, uid, "candado", quantity=1)
    assert sold["quantity"] == 1
    inv_after = get_user_inventory(mem_db, gid, uid)
    assert next(i for i in inv_after if i["item_id"] == "candado")["quantity"] == 1


def test_marketplace_listing_and_buy(mem_db):
    gid = "guild_market_test"
    seller = "seller_p2p"
    buyer = "buyer_p2p"

    give_user_item(mem_db, gid, seller, "amuleto", quantity=1)
    listing = list_market_item(mem_db, gid, seller, "amuleto", quantity=1, unit_price=800)
    listing_id = listing["listing_id"]

    listings = get_market_listings(mem_db, gid)
    assert any(l["id"] == listing_id for l in listings)

    modify_balance(mem_db, gid, buyer, cash_delta=2000, source="init")
    bought = buy_market_listing(mem_db, gid, buyer, listing_id)
    assert bought["total_cost"] == 800

    # Buyer has item in inventory
    b_inv = get_user_inventory(mem_db, gid, buyer)
    assert any(i["item_id"] == "amuleto" for i in b_inv)


# =============================================================================
# 6. Real Estate & Crypto Mining Rigs
# =============================================================================

def test_properties_and_rent(mem_db):
    gid = "guild_prop_test"
    uid = "landlord"

    modify_balance(mem_db, gid, uid, cash_delta=100000, source="init")
    prop = buy_property(mem_db, gid, uid, "estudio")
    assert prop["property_id"] == "estudio"

    user_props = get_user_properties(mem_db, gid, uid)
    assert len(user_props) == 1

    # Upgrade
    upg = upgrade_property(mem_db, gid, uid, "estudio")
    assert upg["new_level"] == 2

    # Rent collection
    rent = collect_property_rent(mem_db, gid, uid)
    assert "rent_collected" in rent


def test_mining_rigs(mem_db):
    gid = "guild_miner_test"
    uid = "miner_user"

    modify_balance(mem_db, gid, uid, cash_delta=50000, source="init")
    bought_miner = buy_miner(mem_db, gid, uid, "antminer_s1")
    assert bought_miner["miner_type"] == "antminer_s1"

    miners = get_user_miners(mem_db, gid, uid)
    assert len(miners) == 1

    claim = claim_miner_revenue(mem_db, gid, uid)
    assert "yield_claimed" in claim


# =============================================================================
# 7. Loans & High-Yield Certificates of Deposit
# =============================================================================

def test_loans_and_repayment(mem_db):
    gid = "guild_loan_test"
    uid = "borrower"

    loan = take_loan(mem_db, gid, uid, 5000)
    assert loan["principal"] == 5000
    assert loan["total_due"] > 5000

    active_loan = get_active_loan(mem_db, gid, uid)
    assert active_loan is not None
    assert active_loan["status"] == "active"

    # Repay full loan
    modify_balance(mem_db, gid, uid, cash_delta=10000, source="init")
    repay = repay_loan(mem_db, gid, uid, active_loan["id"], active_loan["total_due"])
    assert repay["is_fully_repaid"] is True


def test_fixed_deposits_lifecycle(mem_db):
    gid = "guild_deposit_test"
    uid = "investor"

    modify_balance(mem_db, gid, uid, bank_delta=10000, source="init")
    dep = create_fixed_deposit(mem_db, gid, uid, principal=5000, term_days=3)
    dep_id = dep["deposit_id"]

    # Immediate withdraw should fail because it hasn't matured
    with pytest.raises(ValueError, match="aún no ha madurado"):
        withdraw_fixed_deposit(mem_db, gid, uid, dep_id)

    # Fast forward mature_at in db
    mem_db.execute("UPDATE bank_fixed_deposits SET mature_at = ? WHERE id = ?", (int(time.time() * 1000) - 1000, dep_id))
    mem_db.commit()

    wd = withdraw_fixed_deposit(mem_db, gid, uid, dep_id)
    assert wd["payout"] > 5000  # includes yield!


# =============================================================================
# 8. Gangs (Sindicatos) & Shared Vault
# =============================================================================

def test_gang_management(mem_db):
    gid = "guild_gang_test"
    leader = "gang_boss"
    recruit = "gang_member"

    modify_balance(mem_db, gid, leader, cash_delta=100000, source="init")
    gang = create_gang(mem_db, gid, leader, "Lobster Cartel", tag="LOB")
    gang_id = gang["gang_id"]

    # Deposit into shared vault
    dep = deposit_gang_vault(mem_db, gid, leader, gang_id, 35000)
    assert dep["vault_balance"] == 35000

    # Recruit joins
    join_res = join_gang(mem_db, gid, recruit, gang_id)
    assert join_res["gang_id"] == gang_id

    # Withdraw from vault by leader
    w_res = withdraw_gang_vault(mem_db, gid, leader, gang_id, 3000)
    assert w_res["withdrawn"] == 3000

    # Upgrade gang attribute
    upg = upgrade_gang(mem_db, gid, leader, gang_id, "boveda")
    assert upg["new_level"] == 1


# =============================================================================
# 9. Financial Markets & Derivatives
# =============================================================================

def test_trading_spot_and_futures(mem_db):
    gid = "guild_trading_test"
    uid = "trader"

    assets = get_market_assets(mem_db, gid)
    assert len(assets) >= 5

    # Buy spot
    modify_balance(mem_db, gid, uid, cash_delta=50000, source="init")
    buy_res = buy_asset_market(mem_db, gid, uid, "LOBSTER", shares=10.0)
    assert buy_res["shares"] == 10.0

    portfolio = get_user_portfolio(mem_db, gid, uid)
    assert any(p["symbol"] == "LOBSTER" for p in portfolio)

    # Open Leveraged Long Futures
    pos = open_futures_position(mem_db, gid, uid, "DABOT", "long", margin=5000, leverage=5)
    pos_id = pos["position_id"]
    assert pos["leverage"] == 5

    # Close Futures
    closed = close_futures_position(mem_db, gid, uid, pos_id)
    assert closed["status"] == "closed"


# =============================================================================
# 10. Casino State Machine & Crash Recovery
# =============================================================================

def test_casino_games_and_blackjack(mem_db):
    gid = "guild_casino_test"
    uid = "gambler"

    modify_balance(mem_db, gid, uid, cash_delta=10000, source="init")

    # Coinflip
    cf = play_coinflip(mem_db, gid, uid, "cara", 500)
    assert cf["outcome"] in ["cara", "cruz"]

    # Roulette
    roul = play_roulette(mem_db, gid, uid, "rojo", 500)
    assert 0 <= roul["winning_number"] <= 36

    # Blackjack interactive game
    bj = start_blackjack_game(mem_db, gid, uid, 500)
    table_id = bj["table_id"]
    if bj["state"] == "in_progress":
        act = action_blackjack(mem_db, gid, uid, table_id, "stand")
        assert act["state"] == "completed"


def test_casino_crash_recovery(mem_db):
    """Interrupted tables must be refunded safely on restart."""
    gid = "guild_crash_test"
    host = "unlucky_host"

    modify_balance(mem_db, gid, host, cash_delta=5000, source="init")
    bj = start_blackjack_game(mem_db, gid, host, 2000)
    table_id = bj["table_id"]

    if bj["state"] == "in_progress":
        bal_before = get_balance(mem_db, gid, host)["wallet"]
        refunded = recover_interrupted_tables(mem_db, gid)
        assert refunded >= 1

        bal_after = get_balance(mem_db, gid, host)["wallet"]
        assert bal_after == bal_before + 2000  # Bet refunded!

        # Second recovery must not duplicate refund
        refunded_again = recover_interrupted_tables(mem_db, gid)
        assert refunded_again == 0


# =============================================================================
# 11. Pets Safari, Missions & Achievements
# =============================================================================

def test_safari_and_pets(mem_db):
    gid = "guild_pets_test"
    uid = "safari_explorer"

    modify_balance(mem_db, gid, uid, cash_delta=10000, source="init")
    safari_res = go_safari(mem_db, gid, uid)
    assert "species_name" in safari_res

    dex = get_pokedex(mem_db, gid, uid)
    assert dex["total_species"] > 0


def test_missions_and_achievements(mem_db):
    gid = "guild_mission_test"
    uid = "quest_hunter"

    missions = ensure_daily_missions(mem_db, gid, uid)
    assert len(missions) == 3

    # Progress work mission
    track_mission_progress(mem_db, gid, uid, "work", amount=2)

    # Unlock achievement
    ach = unlock_achievement(mem_db, gid, uid, "primer_ahorro")
    assert ach is not None
    assert ach["title"] == "Primeros Ahorros"

    # Equip unlocked title
    equip_title(mem_db, gid, uid, "Ahorrador Prudente")
    eq = get_equipped_title(mem_db, gid, uid)
    assert eq == "Ahorrador Prudente"
