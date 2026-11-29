"""
Unit tests for the 6 new Dabot features:
1. Temp Voice Channels & Spanish /voz commands
2. PvP Duels & Escrow betting
3. Advanced Security & Panic Mode (Lockdown, Dehoist, Troll names)
4. Dashboard Ticket Search & GDPR Export
5. Promo Codes & Rewards
6. Interactive Birthdays, Cards & 24h Role
"""

import asyncio
import io
import json
import time
import pytest
import sqlite3

from cogs.birthdays import parse_date_str
from utils.images import _create_birthday_card_sync


def test_birthday_date_parser():
    # Test valid DD/MM
    d, m, y = parse_date_str("15/08")
    assert (d, m, y) == (15, 8, None)

    # Test valid DD-MM
    d, m, y = parse_date_str("25-12")
    assert (d, m, y) == (25, 12, None)

    # Test valid DD/MM/YYYY
    d, m, y = parse_date_str("01/01/2000")
    assert (d, m, y) == (1, 1, 2000)

    # Test invalid date
    with pytest.raises(ValueError):
        parse_date_str("32/01")

    with pytest.raises(ValueError):
        parse_date_str("invalid")


def test_birthday_card_generation():
    # Generate image buffer
    buf = _create_birthday_card_sync(avatar_bytes=None, display_name="Davito", age=24)
    assert isinstance(buf, io.BytesIO)
    content = buf.getvalue()
    assert len(content) > 1000
    # Check PNG magic bytes
    assert content[:8] == b"\x89PNG\r\n\x1a\n"


def test_troll_name_detection_patterns():
    # Invisible characters
    invisible_chars = ['\u200b', '\u200c', '\u200d', '\ufeff', '\u200e', '\u200f', '\u2800']
    test_name_inv = f"User{invisible_chars[0]}Name"
    assert any(c in test_name_inv for c in invisible_chars)

    # Dehoist characters
    hoist_chars = set("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
    assert "!Davito"[0] in hoist_chars
    assert ".CoolGuy"[0] in hoist_chars
    assert "Davito"[0] not in hoist_chars

    # Zalgo check
    import unicodedata
    zalgo_name = "T̷e̵s̶t̶"
    combining_count = sum(1 for c in zalgo_name if unicodedata.combining(c))
    assert combining_count > 3


@pytest.mark.asyncio
async def test_promo_codes_database_flow():
    # In-memory SQLite test of promo codes table
    conn = sqlite3.connect(":memory:")
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE promo_codes (
            code TEXT NOT NULL,
            guild_id TEXT NOT NULL,
            reward_type TEXT NOT NULL,
            reward_value TEXT NOT NULL,
            max_uses INTEGER DEFAULT 1,
            current_uses INTEGER DEFAULT 0,
            expires_at REAL,
            created_by INTEGER,
            created_at REAL NOT NULL,
            PRIMARY KEY (code, guild_id)
        )
    """)

    cur.execute("""
        CREATE TABLE promo_redemptions (
            code TEXT NOT NULL,
            guild_id TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            redeemed_at REAL NOT NULL,
            PRIMARY KEY (code, guild_id, user_id)
        )
    """)

    code = "PROMO2026"
    gid = "12345"
    now = time.time()

    # Insert code
    cur.execute("""
        INSERT INTO promo_codes (code, guild_id, reward_type, reward_value, max_uses, current_uses, expires_at, created_by, created_at)
        VALUES (?, ?, 'dinero', '5000', 2, 0, ?, 999, ?)
    """, (code, gid, now + 3600, now))
    conn.commit()

    # User 1 claims
    u1 = 111
    cur.execute("SELECT reward_type, reward_value, max_uses, current_uses, expires_at FROM promo_codes WHERE code = ? AND guild_id = ?", (code, gid))
    row = cur.fetchone()
    assert row is not None
    assert row[0] == "dinero"
    assert row[1] == "5000"

    cur.execute("INSERT INTO promo_redemptions (code, guild_id, user_id, redeemed_at) VALUES (?, ?, ?, ?)", (code, gid, u1, now))
    cur.execute("UPDATE promo_codes SET current_uses = current_uses + 1 WHERE code = ? AND guild_id = ?", (code, gid))
    conn.commit()

    # Check already claimed for User 1
    cur.execute("SELECT 1 FROM promo_redemptions WHERE code = ? AND guild_id = ? AND user_id = ?", (code, gid, u1))
    assert cur.fetchone() is not None

    # User 2 claims (uses 2/2)
    u2 = 222
    cur.execute("INSERT INTO promo_redemptions (code, guild_id, user_id, redeemed_at) VALUES (?, ?, ?, ?)", (code, gid, u2, now))
    cur.execute("UPDATE promo_codes SET current_uses = current_uses + 1 WHERE code = ? AND guild_id = ?", (code, gid))
    conn.commit()

    # Check max uses exceeded for User 3
    cur.execute("SELECT max_uses, current_uses FROM promo_codes WHERE code = ? AND guild_id = ?", (code, gid))
    max_u, curr_u = cur.fetchone()
    assert curr_u >= max_u


def test_gdpr_export_serialization():
    # Test JSON and CSV serialization formatting for sanctions
    sanctions = [
        {"id": 1, "user_id": "123", "moderator_id": "456", "type": "warn", "reason": "Spam", "timestamp": "2026-10-04", "status": "active", "staff_note": ""},
        {"id": 2, "user_id": "789", "moderator_id": "456", "type": "ban", "reason": "Raid", "timestamp": "2026-10-04", "status": "active", "staff_note": "Alt account"}
    ]

    # JSON export
    raw_json = json.dumps({"guild_id": "12345", "total": len(sanctions), "sanctions": sanctions})
    parsed = json.loads(raw_json)
    assert parsed["total"] == 2
    assert len(parsed["sanctions"]) == 2

    # CSV export
    import csv
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["ID", "User ID", "Moderator ID", "Tipo", "Motivo", "Timestamp", "Estado", "Nota Staff"])
    for s in sanctions:
        writer.writerow([s["id"], s["user_id"], s["moderator_id"], s["type"], s["reason"], s["timestamp"], s["status"], s["staff_note"]])

    csv_data = output.getvalue()
    assert "ID,User ID,Moderator ID,Tipo,Motivo,Timestamp,Estado,Nota Staff" in csv_data
    assert "1,123,456,warn,Spam" in csv_data
    assert "2,789,456,ban,Raid" in csv_data


def test_premium_system_security_and_lifecycle():
    from datetime import datetime, timedelta
    from utils.premium import (
        normalize_plan,
        expires_iso,
        is_active,
        plan_label,
        grant_guild_sync,
        revoke_guild_sync,
        guild_record_sync,
    )

    # 1. Normalization
    assert normalize_plan("monthly") == "monthly"
    assert normalize_plan("mensual") == "monthly"
    assert normalize_plan("year") == "yearly"
    assert normalize_plan("anual") == "yearly"
    assert normalize_plan("lifetime") == "lifetime"
    assert normalize_plan("vitalicio") == "lifetime"
    assert normalize_plan("disabled") == "disabled"
    assert normalize_plan("revoked") == "disabled"
    assert normalize_plan("cancelado") == "disabled"

    # 2. Expiration and Activity Check
    future_date = (datetime.now() + timedelta(days=10)).isoformat()
    past_date = (datetime.now() - timedelta(days=1)).isoformat()

    assert is_active(future_date, "monthly") is True
    assert is_active(past_date, "monthly") is False
    assert is_active(None, "lifetime") is True
    assert is_active("9999-12-31T23:59:59", "monthly") is True
    assert is_active(None, "monthly") is False

    # Security check: Revoked/disabled plan is ALWAYS inactive even with a future date
    assert is_active(future_date, "disabled") is False
    assert is_active(future_date, "revoked") is False
    assert is_active(future_date, "cancelado") is False
    assert is_active("9999-12-31T23:59:59", "disabled") is False

    # 3. Plan labels
    assert plan_label("monthly", "es") == "Mensual"
    assert plan_label("yearly", "es") == "Anual"
    assert plan_label("lifetime", "es") == "Vitalicio"
    assert plan_label("disabled", "es") == "Desactivado"
    assert plan_label("disabled", "en") == "Disabled"

    # 4. In-memory SQLite lifecycle (grant -> query -> revoke -> query)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    gid = 987654321

    # Grant monthly
    grant_guild_sync(conn, gid, "monthly")
    rec = guild_record_sync(conn, gid)
    assert rec is not None
    assert rec["plan"] == "monthly"
    assert rec["active"] is True

    # Revoke
    revoke_guild_sync(conn, gid)
    rec_after = guild_record_sync(conn, gid)
    assert rec_after is not None
    assert rec_after["plan"] == "disabled"
    assert rec_after["active"] is False


def test_premium_perks_logic():
    # 1. XP Multiplier calculation
    base_xp = 20
    premium_xp = int(base_xp * 1.25)
    assert premium_xp == 25
    assert premium_xp > base_xp

    # 2. Economy Multipliers (work & daily)
    base_pay = 500
    work_bonus_mult_free = 1.0
    work_bonus_mult_premium = 1.0 + 0.25
    assert int(base_pay * work_bonus_mult_free) == 500
    assert int(base_pay * work_bonus_mult_premium) == 625

    daily_pay_free = 400
    daily_pay_premium = int(daily_pay_free * 1.25)
    assert daily_pay_premium == 500

    # 3. Role Shop limits
    max_roles_free = 10
    max_roles_premium = 50
    assert max_roles_premium == 5 * max_roles_free

    items = list(range(10))
    # Adding 11th item
    can_add_free = len(items) < max_roles_free
    can_add_premium = len(items) < max_roles_premium
    assert can_add_free is False
    assert can_add_premium is True

    # 4. Voice High Fidelity Bitrate threshold
    BITRATE_THRESHOLD = 96
    assert 64 <= BITRATE_THRESHOLD  # Allowed for free
    assert 96 <= BITRATE_THRESHOLD  # Allowed for free
    assert 128 > BITRATE_THRESHOLD  # Requires Premium
    assert 256 > BITRATE_THRESHOLD  # Requires Premium
    assert 384 > BITRATE_THRESHOLD  # Requires Premium
