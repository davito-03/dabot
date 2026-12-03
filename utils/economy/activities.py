"""utils/economy/activities.py - Core economy activities: work, daily, crime, rob, beg, fish, hunt."""

from __future__ import annotations

import random
import sqlite3
import time
from typing import Any

from utils.economy.config import (
    get_guild_config,
    validate_guild_context,
)
from utils.economy.errors import (
    CooldownActiveError,
    InsufficientFundsError,
    SelfTransactionError,
    UserJailedError,
)
from utils.economy.ledger import (
    ensure_account,
    get_balance,
    is_user_jailed,
    jail_user,
    modify_balance,
)

WORK_FLAVORS = [
    {"title": "Pescar en el arrecife de langostas", "emoji": "🦞"},
    {"title": "Reparar las redes de arrastre artesanal", "emoji": "🕸️"},
    {"title": "Cocinar una mariscada para el banquete", "emoji": "🍲"},
    {"title": "Vigilar el faro marino de Dabot", "emoji": "🗼"},
    {"title": "Clasificar conchas y perlas en el puerto", "emoji": "🦪"},
    {"title": "Navegar el barco de expedición abisal", "emoji": "⛵"},
    {"title": "Programar un nuevo comando para Dabot", "emoji": "💻"},
    {"title": "Cultivar algas en la granja marina", "emoji": "🌿"},
    {"title": "Servir cócteles en la cantina del muelle", "emoji": "🍹"},
    {"title": "Limpiar el acuario de la comunidad", "emoji": "🫧"},
    {"title": "Rescatar una langosta atrapada en un sedal", "emoji": "🌊"},
    {"title": "Cartografiar las fosas submarinas", "emoji": "🗺️"},
]

CRIME_FLAVORS_SUCCESS = [
    {"title": "Contrabando de perlas negras en el puerto", "emoji": "💎"},
    {"title": "Hackeo al datamart de la lonja marina", "emoji": "💻"},
    {"title": "Asalto sigiloso a un almacén de conservas gourmet", "emoji": "🥫"},
    {"title": "Extorsión a un corsario contrabandista", "emoji": "🏴‍☠️"},
    {"title": "Falsificación de billetes de la cámara acorazada", "emoji": "🖨️"},
]

CRIME_FLAVORS_FAIL = [
    {"reason": "Te descubrieron las cámaras del muelle", "emoji": "🚨"},
    {"reason": "Activaste la alarma silenciosa del almacén", "emoji": "🔔"},
    {"reason": "La guardia costera te interceptó en lancha", "emoji": "🚤"},
    {"reason": "Un dron de patrulla te identificó por biometría", "emoji": "🛸"},
]

BEG_RESPONSES_SUCCESS = [
    "Un pescador bondadoso te dio unas monedas.",
    "Encontraste calderilla brillante junto al muelle.",
    "El dueño del restaurante de mariscos tuvo compasión.",
    "Una turista te arrojó unas monedas para tu sombrero.",
]

BEG_RESPONSES_FAIL = [
    "Nadie te hizo caso en el puerto hoy.",
    "Un guardia te miró mal y te echó de la plaza.",
    "Revisaste el suelo pero solo encontraste arena y algas.",
]


def check_and_update_cooldown(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    column_name: str,
    cooldown_seconds: float,
    action_name: str,
) -> None:
    """Check if action cooldown has elapsed and update timestamp atomically."""
    ensure_account(con, guild_id, user_id)
    now = time.time()
    now_ms = int(now * 1000)

    con.row_factory = sqlite3.Row
    row = con.execute(
        f"SELECT {column_name} FROM economy WHERE guild_id = ? AND user_id = ?",
        (guild_id, user_id),
    ).fetchone()

    last_ts_ms = int(row[0]) if row and row[0] else 0
    last_ts = last_ts_ms / 1000.0
    elapsed = now - last_ts

    if elapsed < cooldown_seconds:
        raise CooldownActiveError(action_name, cooldown_seconds - elapsed)

    cur = con.execute(
        f"UPDATE economy SET {column_name} = ? WHERE guild_id = ? AND user_id = ? AND ({column_name} = ? OR {column_name} IS NULL)",
        (now_ms, guild_id, user_id, last_ts_ms),
    )
    if cur.rowcount == 0:
        raise CooldownActiveError(action_name, cooldown_seconds)
    con.commit()



def claim_daily(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> dict[str, Any]:
    """
    Claim daily reward with progressive streak tracking.
    Cooldown: 20 hours to provide daily flexibility.
    """
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    cfg = get_guild_config(con, gid)

    jailed, rem = is_user_jailed(con, gid, uid)
    if jailed:
        raise UserJailedError(rem)

    now = time.time()
    now_ms = int(now * 1000)

    bal = get_balance(con, gid, uid)
    row = con.execute(
        "SELECT last_daily, daily_streak FROM economy WHERE guild_id = ? AND user_id = ?",
        (gid, uid),
    ).fetchone()

    last_daily_ms = int(row[0]) if row and row[0] else 0
    last_daily = last_daily_ms / 1000.0
    streak = int(row[1]) if row and row[1] else 0
    elapsed = now - last_daily

    cooldown = 20 * 3600  # 20 hours
    if elapsed < cooldown:
        raise CooldownActiveError("daily", cooldown - elapsed)

    # Streak logic: if claimed within 48 hours, increment; otherwise reset to 1
    if elapsed <= 48 * 3600:
        new_streak = streak + 1
    else:
        new_streak = 1

    capped_streak = min(new_streak, 30)
    bonus = capped_streak * cfg.daily_streak_bonus
    total_reward = cfg.daily_reward + bonus

    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        cur = con.execute(
            "UPDATE economy SET last_daily = ?, daily_streak = ? WHERE guild_id = ? AND user_id = ? AND (last_daily = ? OR last_daily IS NULL)",
            (now_ms, new_streak, gid, uid, last_daily_ms),
        )
        if cur.rowcount == 0:
            raise CooldownActiveError("daily", cooldown)

        modify_balance(
            con,
            gid,
            uid,
            cash_delta=total_reward,
            source="daily",
            reference_id=f"streak_{new_streak}",
            update_stats=True,
            auto_commit=False,
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "guild_id": gid,
        "user_id": uid,
        "base_reward": cfg.daily_reward,
        "streak_bonus": bonus,
        "total_reward": total_reward,
        "streak": new_streak,
    }


def claim_weekly(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> dict[str, Any]:
    """Claim weekly reward with 7-day cooldown."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    cfg = get_guild_config(con, gid)

    jailed, rem = is_user_jailed(con, gid, uid)
    if jailed:
        raise UserJailedError(rem)

    cooldown = 7 * 86400  # 7 days
    check_and_update_cooldown(con, gid, uid, "last_weekly", cooldown, "weekly")

    modify_balance(
        con,
        gid,
        uid,
        cash_delta=cfg.weekly_reward,
        source="weekly",
        update_stats=True,
    )

    return {
        "guild_id": gid,
        "user_id": uid,
        "reward": cfg.weekly_reward,
    }


def do_work(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> dict[str, Any]:
    """Execute work activity with cooldown and payout."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    cfg = get_guild_config(con, gid)

    jailed, rem = is_user_jailed(con, gid, uid)
    if jailed:
        raise UserJailedError(rem)

    check_and_update_cooldown(con, gid, uid, "last_work", cfg.work_cooldown, "work")

    payout = random.randint(cfg.work_min, cfg.work_max)
    flavor = random.choice(WORK_FLAVORS)

    modify_balance(
        con,
        gid,
        uid,
        cash_delta=payout,
        source="work",
        reference_id=flavor["title"],
        update_stats=True,
    )

    return {
        "guild_id": gid,
        "user_id": uid,
        "job_title": flavor["title"],
        "job_emoji": flavor["emoji"],
        "payout": payout,
    }


def do_crime(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> dict[str, Any]:
    """
    Execute high-risk crime. 60% success, 40% failure (fine + 5 min jail).
    If user holds item 'seguro' in inventory, insurance pays bail automatically.
    """
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    cfg = get_guild_config(con, gid)

    jailed, rem = is_user_jailed(con, gid, uid)
    if jailed:
        raise UserJailedError(rem)

    check_and_update_cooldown(con, gid, uid, "last_crime", cfg.crime_cooldown, "crimen")

    success = random.random() < 0.60
    if success:
        payout = random.randint(cfg.crime_min, cfg.crime_max)
        flavor = random.choice(CRIME_FLAVORS_SUCCESS)
        modify_balance(con, gid, uid, cash_delta=payout, source="crime_success", update_stats=True)
        return {
            "success": True,
            "title": flavor["title"],
            "emoji": flavor["emoji"],
            "amount": payout,
        }

    # Failure
    fine = random.randint(cfg.crime_min // 2, cfg.crime_max // 2)
    flavor = random.choice(CRIME_FLAVORS_FAIL)
    bal = get_balance(con, gid, uid)
    actual_fine = min(fine, bal["wallet"])

    # Check for insurance
    row = con.execute(
        "SELECT quantity FROM user_inventory WHERE guild_id = ? AND user_id = ? AND item_id = 'seguro'",
        (gid, uid),
    ).fetchone()
    has_insurance = bool(row and row[0] > 0)

    if has_insurance:
        # Consume insurance, waive fine and jail
        con.execute(
            "UPDATE user_inventory SET quantity = quantity - 1 WHERE guild_id = ? AND user_id = ? AND item_id = 'seguro'",
            (gid, uid),
        )
        con.commit()
        return {
            "success": False,
            "title": flavor["reason"],
            "emoji": flavor["emoji"],
            "fine": 0,
            "jailed_seconds": 0,
            "saved_by_insurance": True,
        }

    jail_duration = 300  # 5 minutes
    if actual_fine > 0:
        modify_balance(con, gid, uid, cash_delta=-actual_fine, source="crime_fine", update_stats=True)
    jail_user(con, gid, uid, jail_duration)

    return {
        "success": False,
        "title": flavor["reason"],
        "emoji": flavor["emoji"],
        "fine": actual_fine,
        "jailed_seconds": jail_duration,
        "saved_by_insurance": False,
    }


def do_rob(con: sqlite3.Connection, guild_id: Any, thief_id: Any, target_id: Any) -> dict[str, Any]:
    """
    Attempt to rob another member in the guild.
    Defense items: 'candado' blocks theft and fines thief.
    Offense items: 'ganzua' boosts thief success rate by +25%.
    """
    gid = validate_guild_context(guild_id)
    thief = str(thief_id)
    target = str(target_id)
    cfg = get_guild_config(con, gid)

    if thief == target:
        raise SelfTransactionError("No puedes robarte a ti mismo.")

    jailed, rem = is_user_jailed(con, gid, thief)
    if jailed:
        raise UserJailedError(rem)

    target_bal = get_balance(con, gid, target)
    if target_bal["wallet"] < cfg.rob_min_target_balance:
        raise InsufficientFundsError(
            required=cfg.rob_min_target_balance,
            available=target_bal["wallet"],
            currency=cfg.currency_name,
        )

    check_and_update_cooldown(con, gid, thief, "last_rob", cfg.rob_cooldown, "robar")

    # Check target defense: candado
    def_row = con.execute(
        "SELECT quantity FROM user_inventory WHERE guild_id = ? AND user_id = ? AND item_id = 'candado'",
        (gid, target),
    ).fetchone()
    has_lock = bool(def_row and def_row[0] > 0)

    if has_lock:
        # Lock breaks and repels the thief!
        con.execute(
            "UPDATE user_inventory SET quantity = quantity - 1 WHERE guild_id = ? AND user_id = ? AND item_id = 'candado'",
            (gid, target),
        )
        fine = min(200, get_balance(con, gid, thief)["wallet"])
        if fine > 0:
            modify_balance(con, gid, thief, cash_delta=-fine, source="rob_lock_repel", update_stats=True)
        jail_user(con, gid, thief, 600)  # 10 min jail
        return {
            "success": False,
            "blocked_by_lock": True,
            "stolen": 0,
            "fine": fine,
            "jailed_seconds": 600,
        }

    # Check thief bonus: ganzua
    off_row = con.execute(
        "SELECT quantity FROM user_inventory WHERE guild_id = ? AND user_id = ? AND item_id = 'ganzua'",
        (gid, thief),
    ).fetchone()
    has_pick = bool(off_row and off_row[0] > 0)
    if has_pick:
        con.execute(
            "UPDATE user_inventory SET quantity = quantity - 1 WHERE guild_id = ? AND user_id = ? AND item_id = 'ganzua'",
            (gid, thief),
        )

    success_rate = 0.70 if has_pick else 0.45
    success = random.random() < success_rate

    if success:
        pct = random.uniform(0.10, cfg.rob_max_percent)
        stolen = max(1, int(target_bal["wallet"] * pct))
        if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
        try:
            modify_balance(con, gid, target, cash_delta=-stolen, source="robbed", reference_id=thief, update_stats=True, auto_commit=False)
            modify_balance(con, gid, thief, cash_delta=stolen, source="rob_success", reference_id=target, update_stats=True, auto_commit=False)
            con.commit()
        except Exception:
            con.rollback()
            raise

        return {
            "success": True,
            "blocked_by_lock": False,
            "stolen": stolen,
            "fine": 0,
            "jailed_seconds": 0,
        }

    # Failed robbery
    fine = min(250, get_balance(con, gid, thief)["wallet"])
    if fine > 0:
        modify_balance(con, gid, thief, cash_delta=-fine, source="rob_failed", update_stats=True)
    jail_user(con, gid, thief, 600)

    return {
        "success": False,
        "blocked_by_lock": False,
        "stolen": 0,
        "fine": fine,
        "jailed_seconds": 600,
    }


def do_beg(con: sqlite3.Connection, guild_id: Any, user_id: Any) -> dict[str, Any]:
    """Beg for spare change. 30 min cooldown."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)

    jailed, rem = is_user_jailed(con, gid, uid)
    if jailed:
        raise UserJailedError(rem)

    cooldown = 1800  # 30 min
    check_and_update_cooldown(con, gid, uid, "last_beg", cooldown, "mendigar")

    success = random.random() < 0.75
    if success:
        amount = random.randint(15, 60)
        resp = random.choice(BEG_RESPONSES_SUCCESS)
        modify_balance(con, gid, uid, cash_delta=amount, source="beg_success", update_stats=True)
        return {"success": True, "amount": amount, "message": resp}

    resp = random.choice(BEG_RESPONSES_FAIL)
    return {"success": False, "amount": 0, "message": resp}


ACTION_COLUMNS = {
    "work": "last_work",
    "daily": "last_daily",
    "crime": "last_crime",
    "rob": "last_rob",
    "hack": "last_hack",
    "weekly": "last_weekly",
    "fish": "last_fish",
    "hunt": "last_hunt",
    "beg": "last_beg",
}


def _cooldown_col(action: str) -> str:
    col = ACTION_COLUMNS.get(action.lower(), f"last_{action.lower()}")
    return col if col.replace("_", "").isalnum() else "last_work"


def check_cooldown(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    action: str,
    cooldown_seconds: float,
) -> tuple[bool, float]:
    """Return `(can_execute, remaining_seconds)` for an economy action."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    col = _cooldown_col(action)
    row = con.execute(
        f"SELECT {col} FROM economy WHERE guild_id = ? AND user_id = ?",
        (gid, uid),
    ).fetchone()
    if not row or not row[0]:
        return True, 0.0
    elapsed_sec = (int(time.time() * 1000) - int(row[0])) / 1000.0
    if elapsed_sec < cooldown_seconds:
        return False, cooldown_seconds - elapsed_sec
    return True, 0.0


def set_cooldown(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
    action: str,
    custom_timestamp_ms: int | None = None,
) -> None:
    """Update `last_<action>` timestamp for a guild member."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    col = _cooldown_col(action)
    now_ms = int(custom_timestamp_ms if custom_timestamp_ms is not None else time.time() * 1000)
    ensure_account(con, gid, uid, now_ms=now_ms)
    con.execute(
        f"UPDATE economy SET {col} = ? WHERE guild_id = ? AND user_id = ?",
        (now_ms, gid, uid),
    )
    con.commit()


def check_and_update_daily_streak(
    con: sqlite3.Connection,
    guild_id: Any,
    user_id: Any,
) -> tuple[bool, float, int]:
    """Check 24h daily cooldown and update streak inside a single transaction."""
    gid = validate_guild_context(guild_id)
    uid = str(user_id)
    now_ms = int(time.time() * 1000)
    ensure_account(con, gid, uid, now_ms=now_ms)

    row = con.execute(
        "SELECT last_daily, daily_streak FROM economy WHERE guild_id = ? AND user_id = ?",
        (gid, uid),
    ).fetchone()
    last_daily = int(row[0] or 0) if row else 0
    current_streak = int(row[1] or 0) if row else 0

    elapsed_sec = (now_ms - last_daily) / 1000.0
    one_day = 86400.0
    two_days = 172800.0

    if last_daily > 0 and elapsed_sec < one_day:
        return False, one_day - elapsed_sec, current_streak

    new_streak = 1 if (last_daily == 0 or elapsed_sec > two_days) else current_streak + 1
    con.execute(
        "UPDATE economy SET last_daily = ?, daily_streak = ? WHERE guild_id = ? AND user_id = ?",
        (now_ms, new_streak, gid, uid),
    )
    con.commit()
    return True, 0.0, new_streak
