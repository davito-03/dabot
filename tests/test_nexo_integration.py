"""Isolated checks for the Nexo migration and the economy invariants it must keep."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from nexo_migrate import classify, main as migrate_main, refuse_write  # noqa: E402
from utils.nexo_futures import MarketError, cancel_order, close_position, create_order, fill_due_orders, liquidate_due, open_position
from utils.nexo_missions import MissionError, claim_mission
from utils.nexo_pets import PetError, execute_trade
from utils.nexo_social import SocialError, create_marriage, delete_marriage, partner_of


def _eco(con: sqlite3.Connection) -> None:
    con.executescript(
        """
        CREATE TABLE economy (
            guild_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            wallet INTEGER NOT NULL DEFAULT 0,
            bank INTEGER NOT NULL DEFAULT 0,
            earned INTEGER NOT NULL DEFAULT 0,
            lost INTEGER NOT NULL DEFAULT 0,
            week_earned INTEGER NOT NULL DEFAULT 0,
            week_id TEXT NOT NULL DEFAULT '',
            jailed_until INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (guild_id, user_id)
        );
        CREATE TABLE economy_transactions (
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
        """
    )


def _market(con: sqlite3.Connection) -> None:
    _eco(con)
    con.executescript(
        """
        CREATE TABLE asset_prices (
            asset_id TEXT PRIMARY KEY,
            name TEXT, symbol TEXT, type TEXT,
            current_price REAL, open_24h_price REAL, high_24h_price REAL,
            low_24h_price REAL, history TEXT, updated_at INTEGER
        );
        CREATE TABLE user_portfolio (
            guild_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            asset_id TEXT NOT NULL,
            amount REAL NOT NULL DEFAULT 0,
            invested REAL NOT NULL DEFAULT 0,
            PRIMARY KEY (guild_id, user_id, asset_id)
        );
        CREATE TABLE trading_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            order_type TEXT NOT NULL,
            asset_id TEXT NOT NULL,
            target_price REAL NOT NULL,
            qty REAL NOT NULL,
            locked_coins INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at INTEGER NOT NULL,
            filled_at INTEGER
        );
        CREATE TABLE trading_futures_positions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            asset_id TEXT NOT NULL,
            side TEXT NOT NULL,
            margin INTEGER NOT NULL,
            leverage INTEGER NOT NULL,
            entry_price REAL NOT NULL,
            liquidation_price REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            pnl INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL,
            closed_at INTEGER
        );
        INSERT INTO asset_prices (asset_id, name, symbol, type, current_price)
        VALUES ('btc', 'Bitcoin', 'BTC', 'cripto', 100);
        INSERT INTO economy (guild_id, user_id, wallet, bank) VALUES ('g', 'u', 1000, 500);
        """
    )


def test_production_paths_are_refused():
    with pytest.raises(SystemExit):
        refuse_write("/opt/dabot/data/dabot.db")
    with pytest.raises(SystemExit):
        refuse_write("/opt/nexo/data/nexo.db")


def test_migration_keeps_balances_and_is_idempotent(tmp_path: Path):
    source = tmp_path / "nexo.db"
    dest = tmp_path / "dabot.db"
    src = sqlite3.connect(source)
    dst = sqlite3.connect(dest)
    _eco(src)
    _eco(dst)
    src.execute("INSERT INTO economy (guild_id, user_id, wallet, bank) VALUES ('1394', 'a', 100, 40)")
    src.execute("INSERT INTO economy (guild_id, user_id, wallet, bank) VALUES ('1394', 'b', 5, 0)")
    src.execute(
        """INSERT INTO economy_transactions
           (id, guild_id, user_id, delta_wallet, delta_bank, net_delta, new_wallet, new_bank, source, created_at)
           VALUES (1, '1394', 'a', 100, 0, 100, 100, 40, 'seed', 1)"""
    )
    src.execute(
        """CREATE TABLE user_pets (
            id INTEGER PRIMARY KEY,
            guild_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            pet_type TEXT NOT NULL,
            name TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 0
        )"""
    )
    src.execute("INSERT INTO user_pets (id, guild_id, user_id, pet_type, name, is_active) VALUES (7, '1394', 'a', 'machoke', 'Machoke', 1)")
    src.execute(
        """CREATE TABLE tickets (
            id INTEGER PRIMARY KEY,
            guild_id TEXT NOT NULL,
            opener_id TEXT NOT NULL,
            status TEXT NOT NULL
        )"""
    )
    src.execute("INSERT INTO tickets (id, guild_id, opener_id, status) VALUES (3, '1394', 'a', 'open')")
    dst.execute("INSERT INTO economy (guild_id, user_id, wallet, bank) VALUES ('999', 'local', 50, 10)")
    dst.execute("INSERT INTO economy (guild_id, user_id, wallet, bank) VALUES ('1394', 'a', 999, 1)")
    dst.execute(
        """INSERT INTO economy_transactions
           (id, guild_id, user_id, delta_wallet, delta_bank, net_delta, new_wallet, new_bank, source, created_at)
           VALUES (1, '999', 'local', 1, 0, 1, 50, 10, 'dabot-test', 1)"""
    )
    dst.execute(
        """CREATE TABLE tickets (
            id INTEGER PRIMARY KEY,
            guild_id INTEGER NOT NULL,
            opener_id INTEGER NOT NULL,
            status TEXT NOT NULL
        )"""
    )
    dst.execute("INSERT INTO tickets (id, guild_id, opener_id, status) VALUES (3, 999, 1, 'open')")
    src.commit()
    dst.commit()
    src.close()
    dst.close()

    report = tmp_path / "report.json"
    migrate_main(["apply", "--source", str(source), "--dest", str(dest), "--report", str(report)])
    con = sqlite3.connect(dest)
    # Conflicting Nexo account is not summed and not overwritten.
    assert con.execute("SELECT wallet, bank FROM economy WHERE guild_id='1394' AND user_id='a'").fetchone() == (999, 1)
    # The other Nexo account arrives intact. Dabot's own guild stays.
    assert con.execute("SELECT wallet, bank FROM economy WHERE guild_id='1394' AND user_id='b'").fetchone() == (5, 0)
    assert con.execute("SELECT wallet, bank FROM economy WHERE guild_id='999' AND user_id='local'").fetchone() == (50, 10)
    # Surrogate collision keeps both ledger rows.
    assert con.execute("SELECT COUNT(*) FROM economy_transactions").fetchone()[0] == 2
    assert con.execute("SELECT source FROM economy_transactions WHERE id=1").fetchone()[0] == "dabot-test"
    assert con.execute("SELECT COUNT(*) FROM economy_transactions WHERE guild_id='1394'").fetchone()[0] == 1
    assert con.execute("SELECT user_id FROM user_pets WHERE id=7").fetchone()[0] == "a"
    # Incompatible tickets stay in their own tables.
    assert con.execute("SELECT opener_id FROM tickets WHERE id=3").fetchone()[0] == 1
    assert con.execute("SELECT opener_id FROM nexo_tickets WHERE id=3").fetchone()[0] == "a"
    conflicts = con.execute("SELECT COUNT(*) FROM nexo_import_conflicts").fetchone()[0]
    assert conflicts == 1
    con.close()

    before = sqlite3.connect(dest).execute("SELECT COUNT(*) FROM economy_transactions").fetchone()[0]
    migrate_main(["apply", "--source", str(source), "--dest", str(dest), "--report", str(tmp_path / "second.json")])
    con = sqlite3.connect(dest)
    assert con.execute("SELECT COUNT(*) FROM economy_transactions").fetchone()[0] == before
    assert con.execute("SELECT COUNT(*) FROM user_pets").fetchone()[0] == 1
    assert con.execute("SELECT wallet FROM economy WHERE guild_id='1394' AND user_id='b'").fetchone()[0] == 5
    con.close()


def test_classify_shadows_incompatible_tickets(tmp_path: Path):
    source = tmp_path / "s.db"
    dest = tmp_path / "d.db"
    src = sqlite3.connect(source)
    dst = sqlite3.connect(dest)
    src.execute("CREATE TABLE tickets (id INTEGER PRIMARY KEY, guild_id TEXT)")
    dst.execute("CREATE TABLE tickets (id INTEGER PRIMARY KEY, guild_id INTEGER)")
    src.commit()
    dst.commit()
    plans = classify(src, dst)
    assert plans[0]["mode"] == "shadow"
    assert plans[0]["dest"] == "nexo_tickets"
    src.close()
    dst.close()


def test_futures_margin_uses_bank_and_cannot_close_twice():
    con = sqlite3.connect(":memory:")
    _market(con)
    opened = open_position(con, "g", "u", "btc", "long", 1200, 2)
    wallet, bank = con.execute("SELECT wallet, bank FROM economy WHERE user_id='u'").fetchone()
    assert (wallet, bank) == (0, 300)
    con.execute("UPDATE asset_prices SET current_price = 110 WHERE asset_id = 'btc'")
    closed = close_position(con, "g", "u", opened["id"])
    assert closed["returned_coins"] > 0
    with pytest.raises(MarketError):
        close_position(con, "g", "u", opened["id"])
    # The failed second close must not pay again.
    paid = con.execute("SELECT COUNT(*) FROM economy_transactions WHERE source LIKE 'Cierre de futuros%'").fetchone()[0]
    assert paid == 1


def test_limit_order_locks_once_and_fill_is_single():
    con = sqlite3.connect(":memory:")
    _market(con)
    order = create_order(con, "g", "u", "buy_limit", "btc", 90, 2)
    assert order["locked_coins"] == 180
    assert con.execute("SELECT wallet FROM economy WHERE user_id='u'").fetchone()[0] == 820
    con.execute("UPDATE asset_prices SET current_price = 90 WHERE asset_id='btc'")
    assert fill_due_orders(con) == [order["id"]]
    assert fill_due_orders(con) == []
    amount, invested = con.execute("SELECT amount, invested FROM user_portfolio WHERE user_id='u'").fetchone()
    assert amount == 2
    assert invested == 180
    cancel_wallet = con.execute("SELECT wallet FROM economy WHERE user_id='u'").fetchone()[0]
    with pytest.raises(MarketError):
        cancel_order(con, "g", "u", order["id"])
    assert con.execute("SELECT wallet FROM economy WHERE user_id='u'").fetchone()[0] == cancel_wallet


def test_liquidation_does_not_return_margin():
    con = sqlite3.connect(":memory:")
    _market(con)
    opened = open_position(con, "g", "u", "btc", "long", 500, 5)
    con.execute("UPDATE asset_prices SET current_price = 1 WHERE asset_id='btc'")
    hit = liquidate_due(con)
    assert hit == [opened["id"]]
    assert liquidate_due(con) == []
    status, pnl = con.execute("SELECT status, pnl FROM trading_futures_positions WHERE id=?", (opened["id"],)).fetchone()
    assert status == "liquidated"
    assert pnl == -500
    wallet, bank = con.execute("SELECT wallet, bank FROM economy WHERE user_id='u'").fetchone()
    assert wallet + bank == 1000


def test_pokemon_trade_is_atomic_and_evolves_once():
    con = sqlite3.connect(":memory:")
    con.executescript(
        """
        CREATE TABLE user_pets (
            id INTEGER PRIMARY KEY,
            guild_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            pet_type TEXT NOT NULL,
            name TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE user_pokedex (
            guild_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            species_id TEXT NOT NULL,
            caught_at INTEGER NOT NULL,
            PRIMARY KEY (guild_id, user_id, species_id)
        );
        INSERT INTO user_pets (id, guild_id, user_id, pet_type, name, is_active) VALUES
            (1, 'g', 'a', 'machoke', 'Machoke', 1),
            (2, 'g', 'b', 'onix', 'Onix', 1);
        """
    )
    result = execute_trade(con, "g", "a", 1, "b", 2)
    assert result["evolved"]["1"] == "machamp"
    assert result["evolved"]["2"] == "steelix"
    rows = {row[0]: (row[1], row[2]) for row in con.execute("SELECT id, user_id, pet_type FROM user_pets")}
    assert rows[1] == ("b", "machamp")
    assert rows[2] == ("a", "steelix")
    assert con.execute("SELECT COUNT(*) FROM user_pets").fetchone()[0] == 2
    with pytest.raises(PetError):
        execute_trade(con, "g", "a", 1, "b", 2)
    assert con.execute("SELECT user_id FROM user_pets WHERE id=1").fetchone()[0] == "b"


def test_mission_reward_is_paid_once():
    con = sqlite3.connect(":memory:")
    _eco(con)
    con.executescript(
        """
        CREATE TABLE missions (
            id INTEGER PRIMARY KEY,
            guild_id TEXT NOT NULL,
            title TEXT NOT NULL,
            reward INTEGER NOT NULL,
            goal INTEGER NOT NULL,
            active INTEGER NOT NULL
        );
        CREATE TABLE mission_progress (
            mission_id INTEGER NOT NULL,
            user_id TEXT NOT NULL,
            progress INTEGER NOT NULL,
            claimed INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (mission_id, user_id)
        );
        INSERT INTO economy (guild_id, user_id, wallet) VALUES ('g', 'u', 10);
        INSERT INTO missions (id, guild_id, title, reward, goal, active) VALUES (4, 'g', 'Hablar', 25, 3, 1);
        INSERT INTO mission_progress (mission_id, user_id, progress, claimed) VALUES (4, 'u', 3, 0);
        """
    )
    first = claim_mission(con, "g", "u", 4)
    assert first["reward"] == 25
    assert con.execute("SELECT wallet FROM economy WHERE user_id='u'").fetchone()[0] == 35
    with pytest.raises(MissionError):
        claim_mission(con, "g", "u", 4)
    assert con.execute("SELECT wallet FROM economy WHERE user_id='u'").fetchone()[0] == 35
    assert con.execute("SELECT COUNT(*) FROM economy_transactions WHERE source LIKE 'Recompensa de misión%'").fetchone()[0] == 1


def test_marriage_is_bidirectional_and_not_duplicated():
    con = sqlite3.connect(":memory:")
    con.execute(
        """CREATE TABLE marriages (
            guild_id TEXT NOT NULL,
            user1_id TEXT NOT NULL,
            user2_id TEXT NOT NULL,
            married_at INTEGER NOT NULL,
            PRIMARY KEY (guild_id, user1_id)
        )"""
    )
    create_marriage(con, "g", "a", "b")
    assert partner_of(con, "g", "a") == "b"
    assert partner_of(con, "g", "b") == "a"
    with pytest.raises(SocialError):
        create_marriage(con, "g", "a", "c")
    assert delete_marriage(con, "g", "a") is True
    assert partner_of(con, "g", "b") is None
    assert con.execute("SELECT COUNT(*) FROM marriages").fetchone()[0] == 0
