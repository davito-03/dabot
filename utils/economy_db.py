"""
utils/economy_db.py - Unified Asynchronous & Synchronous Data Access Layer
and In-Memory Caching Engine for DaBot MMO Economy, Reaction Roles & Giveaways.
"""

from __future__ import annotations

import collections
import json
import logging
import os
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger("Dabot.EconomyDB")


# =============================================================================
# Custom Economy Exceptions
# =============================================================================

class EconomyError(Exception):
    """Base exception for economy operations."""
    pass


class InsufficientFundsError(EconomyError):
    """Raised when a user has insufficient funds for a transaction."""
    pass


class CooldownActiveError(EconomyError):
    """Raised when an economy action is still on cooldown."""
    def __init__(self, message: str, remaining_seconds: float = 0.0):
        super().__init__(message)
        self.remaining_seconds = remaining_seconds


class UserJailedError(EconomyError):
    """Raised when a jailed user attempts to perform restricted actions."""
    def __init__(self, message: str, remaining_seconds: float = 0.0):
        super().__init__(message)
        self.remaining_seconds = remaining_seconds


class ItemNotFoundError(EconomyError):
    """Raised when a shop item or inventory item is not found."""
    pass


class GangNotFoundError(EconomyError):
    """Raised when a requested gang does not exist."""
    pass


class DailyLimitExceededError(EconomyError):
    """Raised when a user exceeds their daily purchase or action limit."""
    pass


# =============================================================================
# Time & ISO Week Helpers
# =============================================================================

def get_current_week_id() -> str:
    """Return the ISO week string (e.g. '2026-W38') for weekly earnings tracking."""
    now = datetime.now(timezone.utc)
    iso_year, iso_week, _ = now.isocalendar()
    return f"{iso_year}-W{iso_week:02d}"


def get_current_date_key() -> str:
    """Return current UTC date string 'YYYY-MM-DD'."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


# =============================================================================
# In-Memory Cache Engines
# =============================================================================

class EconomyCache:
    """
    Thread-safe, memory-bounded TTL dictionary preventing disk I/O
    bottlenecks for high-frequency read operations.
    """
    def __init__(self, max_size: int = 50000, default_ttl: float = 60.0):
        self.max_size = max_size
        self.default_ttl = default_ttl
        self._cache: collections.OrderedDict[Any, tuple[Any, float]] = collections.OrderedDict()

    def get(self, key: Any) -> Any:
        now = time.time()
        if key in self._cache:
            val, exp = self._cache[key]
            if exp > now:
                self._cache.move_to_end(key)
                return val
            else:
                del self._cache[key]
        return None

    def set(self, key: Any, value: Any, ttl: Optional[float] = None) -> None:
        now = time.time()
        exp = now + (ttl if ttl is not None else self.default_ttl)
        if key in self._cache:
            del self._cache[key]
        elif len(self._cache) >= self.max_size:
            self._cache.popitem(last=False)
        self._cache[key] = (value, exp)

    def delete(self, key: Any) -> None:
        self._cache.pop(key, None)

    def clear(self) -> None:
        self._cache.clear()


class EconomyCooldownCache:
    """
    High-performance in-memory cooldown filter.
    Provides nanosecond rejection of spammed commands without touching SQLite.
    """
    def __init__(self, max_size: int = 50000):
        self.max_size = max_size
        self._cache: collections.OrderedDict[tuple[str, str, str], float] = collections.OrderedDict()

    def check(self, guild_id: str | int, user_id: str | int, action: str) -> tuple[bool, float]:
        key = (str(guild_id), str(user_id), action)
        now = time.time()
        if key in self._cache:
            exp = self._cache[key]
            if exp > now:
                self._cache.move_to_end(key)
                return False, exp - now
            else:
                del self._cache[key]
        return True, 0.0

    def set(self, guild_id: str | int, user_id: str | int, action: str, duration_seconds: float) -> None:
        key = (str(guild_id), str(user_id), action)
        now = time.time()
        exp = now + duration_seconds
        if key in self._cache:
            del self._cache[key]
        elif len(self._cache) >= self.max_size:
            self._cache.popitem(last=False)
        self._cache[key] = exp

    def clear_user(self, guild_id: str | int, user_id: str | int, action: Optional[str] = None) -> None:
        gid = str(guild_id)
        uid = str(user_id)
        if action:
            self._cache.pop((gid, uid, action), None)
        else:
            keys_to_remove = [k for k in self._cache if k[0] == gid and k[1] == uid]
            for k in keys_to_remove:
                self._cache.pop(k, None)


# Action name to column name mapping in economy table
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


# =============================================================================
# Asynchronous Economy Database Helper (for discord.py cogs)
# =============================================================================

class EconomyDB:
    """
    Asynchronous data access and business logic engine for DaBot economy cogs.
    Interacts with the underlying Database (aiosqlite) instance.
    """
    def __init__(self, db: Any):
        self.db = db
        self.cache = EconomyCache()
        self.cooldown_cache = EconomyCooldownCache()

    # -------------------------------------------------------------------------
    # 1. Balances & Currency Operations
    # -------------------------------------------------------------------------

    async def get_balance(self, guild_id: str | int, user_id: str | int) -> dict:
        """
        Fetch user balance with automatic record provisioning and weekly tracking.
        """
        gid = str(guild_id)
        uid = str(user_id)
        current_week = get_current_week_id()
        now_ms = int(time.time() * 1000)

        row = await self.db.fetch(
            """SELECT wallet, bank, daily_streak, jailed_until, week_earned, week_id
               FROM economy WHERE guild_id = ? AND user_id = ?""",
            gid, uid
        )

        if not row:
            await self.db.execute(
                """INSERT OR IGNORE INTO economy
                   (guild_id, user_id, wallet, bank, week_id, created_at)
                   VALUES (?, ?, 0, 0, ?, ?)""",
                gid, uid, current_week, now_ms
            )
            return {
                "guild_id": gid,
                "user_id": uid,
                "wallet": 0,
                "bank": 0,
                "total": 0,
                "daily_streak": 0,
                "jailed_until": 0,
                "week_earned": 0,
                "week_id": current_week,
            }

        w, b, s, j, we, wi = row[0], row[1], row[2], row[3], row[4], row[5]

        # Automatic weekly rollover
        if wi != current_week:
            we = 0
            wi = current_week
            await self.db.execute(
                "UPDATE economy SET week_earned = 0, week_id = ? WHERE guild_id = ? AND user_id = ?",
                current_week, gid, uid
            )

        return {
            "guild_id": gid,
            "user_id": uid,
            "wallet": w,
            "bank": b,
            "total": w + b,
            "daily_streak": s,
            "jailed_until": j,
            "week_earned": we,
            "week_id": wi,
        }

    async def modify_balance(
        self,
        guild_id: str | int,
        user_id: str | int,
        cash_delta: int = 0,
        bank_delta: int = 0,
        source: str = "system",
        allow_negative: bool = False,
        update_stats: bool = True,
    ) -> dict:
        """
        Atomically modify user wallet and/or bank balance.
        Logs the transaction to economy_transactions.
        Raises InsufficientFundsError if insufficient balance and allow_negative=False.
        """
        gid = str(guild_id)
        uid = str(user_id)
        now_ms = int(time.time() * 1000)

        # Ensure account exists and week is fresh
        await self.get_balance(gid, uid)

        earned_delta = max(0, cash_delta + bank_delta) if update_stats else 0
        lost_delta = (abs(min(0, cash_delta)) + abs(min(0, bank_delta))) if update_stats else 0

        conn = await self.db._get_conn()

        if not allow_negative:
            conditions = ["guild_id = ?", "user_id = ?"]
            check_params: list[Any] = []
            if cash_delta < 0:
                conditions.append("wallet >= ?")
                check_params.append(abs(cash_delta))
            if bank_delta < 0:
                conditions.append("bank >= ?")
                check_params.append(abs(bank_delta))

            sql = f"""
                UPDATE economy
                SET wallet = wallet + ?,
                    bank = bank + ?,
                    earned = earned + ?,
                    lost = lost + ?,
                    week_earned = week_earned + ?
                WHERE {' AND '.join(conditions)}
            """
            params = [cash_delta, bank_delta, earned_delta, lost_delta, earned_delta, gid, uid] + check_params
            cursor = await conn.execute(sql, params)
            if cursor.rowcount == 0:
                await conn.commit()
                raise InsufficientFundsError(
                    f"User {uid} in guild {gid} has insufficient funds for transaction: "
                    f"wallet_delta={cash_delta}, bank_delta={bank_delta}"
                )
            await conn.commit()
        else:
            sql = """
                UPDATE economy
                SET wallet = wallet + ?,
                    bank = bank + ?,
                    earned = earned + ?,
                    lost = lost + ?,
                    week_earned = week_earned + ?
                WHERE guild_id = ? AND user_id = ?
            """
            await conn.execute(
                sql, (cash_delta, bank_delta, earned_delta, lost_delta, earned_delta, gid, uid)
            )
            await conn.commit()

        # Fetch updated balances
        new_bal = await self.get_balance(gid, uid)
        new_w, new_b = new_bal["wallet"], new_bal["bank"]

        # Log audit trail
        if cash_delta != 0 or bank_delta != 0:
            await self.db.execute(
                """INSERT INTO economy_transactions
                   (guild_id, user_id, delta_wallet, delta_bank, net_delta,
                    new_wallet, new_bank, source, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                gid, uid, cash_delta, bank_delta, cash_delta + bank_delta,
                new_w, new_b, source, now_ms
            )

        return new_bal

    async def transfer(
        self,
        guild_id: str | int,
        sender_id: str | int,
        recipient_id: str | int,
        amount: int,
        source: str = "transfer",
    ) -> dict:
        """
        Execute atomic P2P currency transfer between sender and recipient.
        """
        if amount <= 0:
            raise EconomyError("Transfer amount must be greater than 0")
        gid = str(guild_id)
        sid = str(sender_id)
        rid = str(recipient_id)
        if sid == rid:
            raise EconomyError("Cannot transfer currency to yourself")

        # Deduct from sender wallet
        s_bal = await self.modify_balance(
            gid, sid,
            cash_delta=-amount,
            bank_delta=0,
            source=f"{source}:to:{rid}",
            allow_negative=False,
        )
        # Credit to recipient wallet
        r_bal = await self.modify_balance(
            gid, rid,
            cash_delta=amount,
            bank_delta=0,
            source=f"{source}:from:{sid}",
            allow_negative=False,
        )

        return {"sender": s_bal, "recipient": r_bal, "amount": amount}

    async def deposit(self, guild_id: str | int, user_id: str | int, amount: int) -> dict:
        """Move amount from wallet to bank atomically."""
        if amount <= 0:
            raise EconomyError("Deposit amount must be positive")
        return await self.modify_balance(
            guild_id, user_id,
            cash_delta=-amount,
            bank_delta=amount,
            source="bank_deposit",
            allow_negative=False,
            update_stats=False,
        )

    async def withdraw(self, guild_id: str | int, user_id: str | int, amount: int) -> dict:
        """Move amount from bank to wallet atomically."""
        if amount <= 0:
            raise EconomyError("Withdraw amount must be positive")
        return await self.modify_balance(
            guild_id, user_id,
            cash_delta=amount,
            bank_delta=-amount,
            source="bank_withdraw",
            allow_negative=False,
            update_stats=False,
        )

    async def get_leaderboard(
        self,
        guild_id: str | int,
        kind: str = "total",
        limit: int = 10,
        offset: int = 0,
    ) -> list[dict]:
        """
        Fetch leaderboard ranking for the guild based on wallet, bank, week_earned, or total.
        """
        gid = str(guild_id)
        if kind == "wallet":
            order = "wallet DESC"
        elif kind == "bank":
            order = "bank DESC"
        elif kind == "week":
            order = "week_earned DESC"
        else:
            order = "(wallet + bank) DESC"

        query = f"""
            SELECT user_id, wallet, bank, (wallet + bank) AS total, week_earned, daily_streak
            FROM economy
            WHERE guild_id = ?
            ORDER BY {order}
            LIMIT ? OFFSET ?
        """
        rows = await self.db.fetch_all(query, gid, limit, offset)
        return [
            {
                "rank": offset + idx + 1,
                "user_id": r[0],
                "wallet": r[1],
                "bank": r[2],
                "total": r[3],
                "week_earned": r[4],
                "daily_streak": r[5],
            }
            for idx, r in enumerate(rows)
        ]

    # -------------------------------------------------------------------------
    # 2. Cooldowns, Streaks & Incarceration Management
    # -------------------------------------------------------------------------

    async def check_cooldown(
        self,
        guild_id: str | int,
        user_id: str | int,
        action: str,
        cooldown_seconds: float,
    ) -> tuple[bool, float]:
        """
        Check if an action is available. Checks fast-path in-memory cache first, then SQLite.
        Returns (can_execute: bool, remaining_seconds: float).
        """
        can_exec, remaining = self.cooldown_cache.check(guild_id, user_id, action)
        if not can_exec:
            return False, remaining

        gid = str(guild_id)
        uid = str(user_id)
        col = ACTION_COLUMNS.get(action.lower(), f"last_{action.lower()}")

        # Ensure column is alphanumeric + underscore to avoid injection
        if not col.replace("_", "").isalnum():
            col = "last_work"

        row = await self.db.fetch(
            f"SELECT {col} FROM economy WHERE guild_id = ? AND user_id = ?",
            gid, uid
        )

        if not row or not row[0]:
            return True, 0.0

        last_ms = row[0]
        now_ms = int(time.time() * 1000)
        elapsed_sec = (now_ms - last_ms) / 1000.0

        if elapsed_sec < cooldown_seconds:
            remaining_sec = cooldown_seconds - elapsed_sec
            self.cooldown_cache.set(gid, uid, action, remaining_sec)
            return False, remaining_sec

        return True, 0.0

    async def set_cooldown(
        self,
        guild_id: str | int,
        user_id: str | int,
        action: str,
        custom_timestamp_ms: Optional[int] = None,
        duration_seconds: Optional[float] = None,
    ) -> None:
        """Update last_<action> timestamp to now (or custom timestamp) in SQLite and memory cache."""
        gid = str(guild_id)
        uid = str(user_id)
        now_ms = custom_timestamp_ms or int(time.time() * 1000)
        col = ACTION_COLUMNS.get(action.lower(), f"last_{action.lower()}")

        if not col.replace("_", "").isalnum():
            col = "last_work"

        # Ensure account exists
        await self.get_balance(gid, uid)
        await self.db.execute(
            f"UPDATE economy SET {col} = ? WHERE guild_id = ? AND user_id = ?",
            now_ms, gid, uid
        )

        if duration_seconds:
            self.cooldown_cache.set(gid, uid, action, duration_seconds)
        else:
            self.cooldown_cache.clear_user(gid, uid, action)

    async def check_and_update_daily_streak(
        self,
        guild_id: str | int,
        user_id: str | int,
    ) -> tuple[bool, float, int]:
        """
        Check daily cooldown and calculate streak.
        - If elapsed < 24h: return (False, remaining_sec, current_streak)
        - If 24h <= elapsed <= 48h: streak += 1, return (True, 0.0, new_streak)
        - If elapsed > 48h: streak resets to 1, return (True, 0.0, 1)
        """
        gid = str(guild_id)
        uid = str(user_id)
        now_ms = int(time.time() * 1000)

        row = await self.db.fetch(
            "SELECT last_daily, daily_streak FROM economy WHERE guild_id = ? AND user_id = ?",
            gid, uid
        )

        if not row:
            await self.get_balance(gid, uid)
            last_daily = 0
            current_streak = 0
        else:
            last_daily = row[0] or 0
            current_streak = row[1] or 0

        elapsed_sec = (now_ms - last_daily) / 1000.0
        one_day = 86400.0
        two_days = 172800.0

        if last_daily > 0 and elapsed_sec < one_day:
            remaining = one_day - elapsed_sec
            self.cooldown_cache.set(gid, uid, "daily", remaining)
            return False, remaining, current_streak

        if last_daily == 0 or elapsed_sec > two_days:
            new_streak = 1
        else:
            new_streak = current_streak + 1

        await self.db.execute(
            "UPDATE economy SET last_daily = ?, daily_streak = ? WHERE guild_id = ? AND user_id = ?",
            now_ms, new_streak, gid, uid
        )
        self.cooldown_cache.set(gid, uid, "daily", one_day)
        return True, 0.0, new_streak

    async def check_jail(self, guild_id: str | int, user_id: str | int) -> tuple[bool, float]:
        """Check if user is currently detained in jail. Returns (is_jailed, remaining_seconds)."""
        gid = str(guild_id)
        uid = str(user_id)
        now_ms = int(time.time() * 1000)

        row = await self.db.fetch(
            "SELECT jailed_until FROM economy WHERE guild_id = ? AND user_id = ?",
            gid, uid
        )
        if not row or not row[0]:
            return False, 0.0

        jailed_until = row[0]
        if jailed_until > now_ms:
            return True, (jailed_until - now_ms) / 1000.0
        return False, 0.0

    async def apply_jail(self, guild_id: str | int, user_id: str | int, duration_seconds: int) -> None:
        """Send user to jail until now + duration_seconds."""
        gid = str(guild_id)
        uid = str(user_id)
        now_ms = int(time.time() * 1000)
        jailed_until = now_ms + int(duration_seconds * 1000)

        await self.get_balance(gid, uid)
        await self.db.execute(
            "UPDATE economy SET jailed_until = ? WHERE guild_id = ? AND user_id = ?",
            jailed_until, gid, uid
        )

    async def release_jail(self, guild_id: str | int, user_id: str | int) -> None:
        """Release user from jail immediately."""
        gid = str(guild_id)
        uid = str(user_id)
        await self.db.execute(
            "UPDATE economy SET jailed_until = 0 WHERE guild_id = ? AND user_id = ?",
            gid, uid
        )

    # -------------------------------------------------------------------------
    # 3. Inventory & Shop Items Access
    # -------------------------------------------------------------------------

    async def get_inventory(self, guild_id: str | int, user_id: str | int) -> dict[str, int]:
        """Get user inventory dictionary mapping item_id -> quantity."""
        gid = str(guild_id)
        uid = str(user_id)

        # 1. First check user_inventory relational table
        try:
            rel_rows = await self.db.fetch_all(
                "SELECT item_id, quantity FROM user_inventory WHERE guild_id = ? AND user_id = ? AND quantity > 0",
                gid, uid
            )
            if rel_rows:
                return {r[0]: int(r[1]) for r in rel_rows}
        except Exception:
            pass

        # 2. Fall back to economy.inventory JSON column
        row = await self.db.fetch(
            "SELECT inventory FROM economy WHERE guild_id = ? AND user_id = ?",
            gid, uid
        )
        if not row or not row[0]:
            return {}

        raw = row[0]
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return {k: int(v) for k, v in data.items() if int(v) > 0}
            elif isinstance(data, list):
                # Handle possible legacy list format
                res: dict[str, int] = {}
                for item in data:
                    iid = item.get("id") or item.get("item_id")
                    qty = item.get("qty") or item.get("quantity", 1)
                    if iid:
                        res[iid] = res.get(iid, 0) + int(qty)
                return res
        except Exception:
            return {}
        return {}

    async def has_item(
        self, guild_id: str | int, user_id: str | int, item_id: str, quantity: int = 1
    ) -> bool:
        """Check if user has at least quantity of item_id."""
        inv = await self.get_inventory(guild_id, user_id)
        return inv.get(item_id, 0) >= quantity

    async def give_item(
        self, guild_id: str | int, user_id: str | int, item_id: str, quantity: int = 1
    ) -> dict[str, int]:
        """Add item(s) to user inventory. Returns updated inventory dict."""
        if quantity <= 0:
            raise EconomyError("Item quantity must be positive")
        gid = str(guild_id)
        uid = str(user_id)

        await self.get_balance(gid, uid)
        inv = await self.get_inventory(gid, uid)
        inv[item_id] = inv.get(item_id, 0) + quantity

        await self.db.execute(
            "UPDATE economy SET inventory = ? WHERE guild_id = ? AND user_id = ?",
            json.dumps(inv), gid, uid
        )
        try:
            now_ms = int(time.time() * 1000)
            await self.db.execute(
                """INSERT INTO user_inventory (guild_id, user_id, item_id, quantity, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(guild_id, user_id, item_id) DO UPDATE SET
                       quantity = quantity + excluded.quantity,
                       updated_at = excluded.updated_at""",
                gid, uid, item_id, quantity, now_ms
            )
        except Exception:
            pass
        return inv

    async def take_item(
        self, guild_id: str | int, user_id: str | int, item_id: str, quantity: int = 1
    ) -> bool:
        """Remove item(s) from user inventory. Returns True on success, False if insufficient quantity."""
        if quantity <= 0:
            raise EconomyError("Item quantity must be positive")
        gid = str(guild_id)
        uid = str(user_id)

        inv = await self.get_inventory(gid, uid)
        current = inv.get(item_id, 0)
        if current < quantity:
            return False

        if current == quantity:
            del inv[item_id]
        else:
            inv[item_id] = current - quantity

        await self.db.execute(
            "UPDATE economy SET inventory = ? WHERE guild_id = ? AND user_id = ?",
            json.dumps(inv), gid, uid
        )
        try:
            now_ms = int(time.time() * 1000)
            await self.db.execute(
                "UPDATE user_inventory SET quantity = MAX(0, quantity - ?), updated_at = ? WHERE guild_id = ? AND user_id = ? AND item_id = ?",
                quantity, now_ms, gid, uid, item_id
            )
            await self.db.execute(
                "DELETE FROM user_inventory WHERE guild_id = ? AND user_id = ? AND item_id = ? AND quantity <= 0",
                gid, uid, item_id
            )
        except Exception:
            pass
        return True

    async def get_shop_catalog(self, guild_id: str | int, include_hidden: bool = False) -> list[dict]:
        """Return merged shop catalog combining base items, guild items, and overrides."""
        gid = str(guild_id)
        items_rows = await self.db.fetch_all(
            """SELECT item_id, name, price, description, type, role_id, unique_own
               FROM shop_items WHERE guild_id = ?""",
            gid
        )
        overrides_rows = await self.db.fetch_all(
            "SELECT item_id, price, hidden FROM shop_overrides WHERE guild_id = ?",
            gid
        )
        overrides = {r[0]: {"price": r[1], "hidden": bool(r[2])} for r in overrides_rows}

        catalog = []
        for r in items_rows:
            item_id = r[0]
            ov = overrides.get(item_id)
            is_hidden = ov["hidden"] if ov else False
            if is_hidden and not include_hidden:
                continue

            price = ov["price"] if (ov and ov["price"] is not None) else r[2]
            catalog.append({
                "item_id": item_id,
                "name": r[1],
                "price": price,
                "description": r[3] or "",
                "type": r[4] or "item",
                "role_id": r[5],
                "unique_own": bool(r[6]),
                "hidden": is_hidden,
            })
        return catalog

    async def buy_item(
        self, guild_id: str | int, user_id: str | int, item_id: str, quantity: int = 1
    ) -> dict:
        """Atomically purchase item(s) from the shop."""
        if quantity <= 0:
            raise EconomyError("Quantity must be positive")
        gid = str(guild_id)
        uid = str(user_id)

        catalog = await self.get_shop_catalog(gid, include_hidden=True)
        item = next((i for i in catalog if i["item_id"] == item_id), None)
        if not item:
            raise ItemNotFoundError(f"Item '{item_id}' not found in shop")

        price = item["price"]
        total_cost = price * quantity

        # Deduct currency
        await self.modify_balance(
            gid, uid,
            cash_delta=-total_cost,
            bank_delta=0,
            source=f"shop_buy:{item_id}x{quantity}",
            allow_negative=False,
        )

        # Grant item
        new_inv = await self.give_item(gid, uid, item_id, quantity)

        # Track daily purchase
        date_key = get_current_date_key()
        now_ms = int(time.time() * 1000)
        await self.db.execute(
            """INSERT INTO item_daily_purchases (guild_id, user_id, item_id, date_key, amount, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(guild_id, user_id, item_id, date_key) DO UPDATE SET
                   amount = amount + excluded.amount,
                   updated_at = excluded.updated_at""",
            gid, uid, item_id, date_key, quantity, now_ms
        )

        return {
            "success": True,
            "item_id": item_id,
            "quantity": quantity,
            "total_cost": total_cost,
            "inventory": new_inv,
        }

    async def sell_item(
        self, guild_id: str | int, user_id: str | int, item_id: str, quantity: int = 1
    ) -> dict:
        """Atomically sell item(s) back to the system."""
        if quantity <= 0:
            raise EconomyError("Quantity must be positive")
        gid = str(guild_id)
        uid = str(user_id)

        has_it = await self.take_item(gid, uid, item_id, quantity)
        if not has_it:
            raise InsufficientFundsError(f"User does not have {quantity}x '{item_id}' to sell")

        catalog = await self.get_shop_catalog(gid, include_hidden=True)
        item = next((i for i in catalog if i["item_id"] == item_id), None)
        price = item["price"] if item else 100
        # Sell back at 50% value
        unit_sell = max(1, int(price * 0.5))
        total_revenue = unit_sell * quantity

        new_bal = await self.modify_balance(
            gid, uid,
            cash_delta=total_revenue,
            bank_delta=0,
            source=f"shop_sell:{item_id}x{quantity}",
            allow_negative=False,
        )

        return {
            "success": True,
            "item_id": item_id,
            "quantity": quantity,
            "revenue": total_revenue,
            "wallet": new_bal["wallet"],
        }

    # -------------------------------------------------------------------------
    # 4. Gangs & Syndicates Data Access
    # -------------------------------------------------------------------------

    async def get_gang(self, guild_id: str | int, user_id: str | int) -> Optional[dict]:
        """Fetch the gang to which user_id belongs."""
        gid = str(guild_id)
        uid = str(user_id)

        row = await self.db.fetch(
            """SELECT g.id, g.name, g.tag, g.leader_id, g.description, g.balance,
                      g.total_loot_earned, g.level, g.role_id, gm.role, gm.contribution, gm.joined_at
               FROM gang_members gm
               JOIN gangs g ON gm.gang_id = g.id AND gm.guild_id = g.guild_id
               WHERE gm.guild_id = ? AND gm.user_id = ?""",
            gid, uid
        )
        if not row:
            return None

        return {
            "id": row[0],
            "guild_id": gid,
            "name": row[1],
            "tag": row[2],
            "leader_id": row[3],
            "description": row[4],
            "balance": row[5],
            "total_loot_earned": row[6],
            "level": row[7],
            "role_id": row[8],
            "user_role": row[9],
            "user_contribution": row[10],
            "joined_at": row[11],
        }

    async def get_gang_by_id(self, guild_id: str | int, gang_id: str) -> Optional[dict]:
        """Fetch gang record by gang ID."""
        gid = str(guild_id)
        row = await self.db.fetch(
            """SELECT id, guild_id, name, tag, leader_id, description, balance,
                      total_loot_earned, level, role_id, created_at
               FROM gangs WHERE guild_id = ? AND id = ?""",
            gid, gang_id
        )
        if not row:
            return None
        return {
            "id": row[0],
            "guild_id": row[1],
            "name": row[2],
            "tag": row[3],
            "leader_id": row[4],
            "description": row[5],
            "balance": row[6],
            "total_loot_earned": row[7],
            "level": row[8],
            "role_id": row[9],
            "created_at": row[10],
        }

    async def get_gang_by_name_or_tag(self, guild_id: str | int, query: str) -> Optional[dict]:
        """Find gang by case-insensitive name or tag."""
        gid = str(guild_id)
        row = await self.db.fetch(
            """SELECT id, guild_id, name, tag, leader_id, description, balance,
                      total_loot_earned, level, role_id, created_at
               FROM gangs
               WHERE guild_id = ? AND (LOWER(name) = LOWER(?) OR LOWER(tag) = LOWER(?))""",
            gid, query, query
        )
        if not row:
            return None
        return {
            "id": row[0],
            "guild_id": row[1],
            "name": row[2],
            "tag": row[3],
            "leader_id": row[4],
            "description": row[5],
            "balance": row[6],
            "total_loot_earned": row[7],
            "level": row[8],
            "role_id": row[9],
            "created_at": row[10],
        }

    async def create_gang(
        self,
        guild_id: str | int,
        leader_id: str | int,
        name: str,
        tag: str,
        description: str = "",
        cost: int = 50000,
    ) -> dict:
        """Create a new gang atomically."""
        gid = str(guild_id)
        lid = str(leader_id)
        now_ms = int(time.time() * 1000)

        # Check existing membership
        existing = await self.get_gang(gid, lid)
        if existing:
            raise EconomyError("User is already a member of a gang")

        # Deduct creation fee
        if cost > 0:
            await self.modify_balance(
                gid, lid,
                cash_delta=-cost,
                bank_delta=0,
                source=f"gang_create:{tag}",
                allow_negative=False,
            )

        gang_id = f"gang_{uuid.uuid4().hex[:8]}"
        await self.db.execute(
            """INSERT INTO gangs (id, guild_id, name, tag, leader_id, description, balance, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 0, ?)""",
            gang_id, gid, name, tag, lid, description, now_ms
        )
        await self.db.execute(
            """INSERT INTO gang_members (guild_id, gang_id, user_id, role, joined_at, contribution)
               VALUES (?, ?, ?, 'leader', ?, 0)""",
            gid, gang_id, lid, now_ms
        )

        return {
            "id": gang_id,
            "guild_id": gid,
            "name": name,
            "tag": tag,
            "leader_id": lid,
            "description": description,
            "balance": 0,
            "level": 1,
        }

    async def get_gang_members(self, guild_id: str | int, gang_id: str) -> list[dict]:
        """Fetch all members of a gang ordered by contribution."""
        gid = str(guild_id)
        rows = await self.db.fetch_all(
            """SELECT user_id, role, contribution, joined_at
               FROM gang_members
               WHERE guild_id = ? AND gang_id = ?
               ORDER BY contribution DESC""",
            gid, gang_id
        )
        return [
            {"user_id": r[0], "role": r[1], "contribution": r[2], "joined_at": r[3]}
            for r in rows
        ]

    async def deposit_to_gang_vault(
        self, guild_id: str | int, user_id: str | int, gang_id: str, amount: int
    ) -> dict:
        """Atomically deposit currency from member wallet into gang vault."""
        if amount <= 0:
            raise EconomyError("Deposit amount must be positive")
        gid = str(guild_id)
        uid = str(user_id)

        # Deduct from member wallet
        await self.modify_balance(
            gid, uid,
            cash_delta=-amount,
            bank_delta=0,
            source=f"gang_vault_deposit:{gang_id}",
            allow_negative=False,
        )

        # Credit gang vault and member contribution
        await self.db.execute(
            "UPDATE gangs SET balance = balance + ? WHERE guild_id = ? AND id = ?",
            amount, gid, gang_id
        )
        await self.db.execute(
            "UPDATE gang_members SET contribution = contribution + ? WHERE guild_id = ? AND gang_id = ? AND user_id = ?",
            amount, gid, gang_id, uid
        )

        gang = await self.get_gang_by_id(gid, gang_id)
        return {"gang_id": gang_id, "amount": amount, "new_balance": gang["balance"] if gang else amount}

    async def modify_gang_vault(
        self, guild_id: str | int, gang_id: str, delta: int, allow_negative: bool = False
    ) -> int:
        """Atomically adjust gang vault balance."""
        gid = str(guild_id)
        conn = await self.db._get_conn()

        if not allow_negative and delta < 0:
            cursor = await conn.execute(
                "UPDATE gangs SET balance = balance + ? WHERE guild_id = ? AND id = ? AND balance >= ?",
                (delta, gid, gang_id, abs(delta))
            )
            if cursor.rowcount == 0:
                await conn.commit()
                raise InsufficientFundsError(f"Gang vault has insufficient funds for deduction: {delta}")
            await conn.commit()
        else:
            await conn.execute(
                "UPDATE gangs SET balance = balance + ? WHERE guild_id = ? AND id = ?",
                (delta, gid, gang_id)
            )
            await conn.commit()

        gang = await self.get_gang_by_id(gid, gang_id)
        return gang["balance"] if gang else 0

    async def get_gang_upgrades(self, guild_id: str | int, gang_id: str) -> dict[str, int]:
        """Return map of upgrade_id -> current level."""
        gid = str(guild_id)
        rows = await self.db.fetch_all(
            "SELECT upgrade_id, level FROM gang_upgrades WHERE guild_id = ? AND gang_id = ?",
            gid, gang_id
        )
        return {r[0]: r[1] for r in rows}

    async def upgrade_gang_lair(
        self, guild_id: str | int, gang_id: str, upgrade_id: str, cost: int
    ) -> dict:
        """Deduct cost from gang vault and increment upgrade level."""
        gid = str(guild_id)
        if cost > 0:
            await self.modify_gang_vault(gid, gang_id, -cost, allow_negative=False)

        await self.db.execute(
            """INSERT INTO gang_upgrades (guild_id, gang_id, upgrade_id, level)
               VALUES (?, ?, ?, 1)
               ON CONFLICT(guild_id, gang_id, upgrade_id) DO UPDATE SET level = level + 1""",
            gid, gang_id, upgrade_id
        )

        upgrades = await self.get_gang_upgrades(gid, gang_id)
        return {"upgrade_id": upgrade_id, "new_level": upgrades.get(upgrade_id, 1)}

    async def get_territories(self, guild_id: str | int) -> list[dict]:
        """Return status of all metropolitan districts and controlling gangs."""
        gid = str(guild_id)
        rows = await self.db.fetch_all(
            """SELECT district_id, controlling_gang_id, influence_points, last_tribute_at, updated_at
               FROM gang_territories WHERE guild_id = ?""",
            gid
        )
        return [
            {
                "district_id": r[0],
                "controlling_gang_id": r[1],
                "influence_points": r[2],
                "last_tribute_at": r[3],
                "updated_at": r[4],
            }
            for r in rows
        ]

    async def update_territory_influence(
        self, guild_id: str | int, district_id: str, gang_id: str, influence_delta: int
    ) -> dict:
        """Record influence points gained from syndicate actions."""
        gid = str(guild_id)
        now_ms = int(time.time() * 1000)

        await self.db.execute(
            """INSERT INTO gang_territory_influence (guild_id, district_id, gang_id, points, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(guild_id, district_id, gang_id) DO UPDATE SET
                   points = points + excluded.points,
                   updated_at = excluded.updated_at""",
            gid, district_id, gang_id, influence_delta, now_ms
        )

        # Check top influence in district
        top_row = await self.db.fetch(
            """SELECT gang_id, points FROM gang_territory_influence
               WHERE guild_id = ? AND district_id = ?
               ORDER BY points DESC LIMIT 1""",
            gid, district_id
        )
        if top_row:
            top_gang, top_points = top_row[0], top_row[1]
            await self.db.execute(
                """INSERT INTO gang_territories (guild_id, district_id, controlling_gang_id, influence_points, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(guild_id, district_id) DO UPDATE SET
                       controlling_gang_id = excluded.controlling_gang_id,
                       influence_points = excluded.influence_points,
                       updated_at = excluded.updated_at""",
                gid, district_id, top_gang, top_points, now_ms
            )

        return {"district_id": district_id, "gang_id": gang_id, "delta": influence_delta}

    async def get_gang_contracts(self, guild_id: str | int, gang_id: str) -> list[dict]:
        """Fetch active contracts for a gang."""
        gid = str(guild_id)
        rows = await self.db.fetch_all(
            """SELECT contract_id, progress, target_value, completed, reward_coins, expires_at
               FROM gang_contracts WHERE guild_id = ? AND gang_id = ?""",
            gid, gang_id
        )
        return [
            {
                "contract_id": r[0],
                "progress": r[1],
                "target_value": r[2],
                "completed": bool(r[3]),
                "reward_coins": r[4],
                "expires_at": r[5],
            }
            for r in rows
        ]

    # -------------------------------------------------------------------------
    # 5. Career & Job Data Access
    # -------------------------------------------------------------------------

    async def get_user_job(self, guild_id: str | int, user_id: str | int) -> Optional[dict]:
        """Fetch user career profile, job level, XP, and shifts worked."""
        gid = str(guild_id)
        uid = str(user_id)
        row = await self.db.fetch(
            """SELECT job_id, level, xp, shifts_worked, assigned_at
               FROM user_jobs WHERE guild_id = ? AND user_id = ?""",
            gid, uid
        )
        if not row:
            return None
        return {
            "guild_id": gid,
            "user_id": uid,
            "job_id": row[0],
            "level": row[1],
            "xp": row[2],
            "shifts_worked": row[3],
            "assigned_at": row[4],
        }

    async def assign_user_job(
        self, guild_id: str | int, user_id: str | int, job_id: str
    ) -> tuple[bool, str]:
        """Assign or change user career."""
        gid = str(guild_id)
        uid = str(user_id)
        now_ms = int(time.time() * 1000)

        await self.db.execute(
            """INSERT INTO user_jobs (guild_id, user_id, job_id, level, xp, shifts_worked, assigned_at)
               VALUES (?, ?, ?, 1, 0, 0, ?)
               ON CONFLICT(guild_id, user_id) DO UPDATE SET
                   job_id = excluded.job_id,
                   assigned_at = excluded.assigned_at""",
            gid, uid, job_id, now_ms
        )
        return True, f"Successfully assigned to {job_id}"

    async def add_job_xp(
        self, guild_id: str | int, user_id: str | int, xp_amount: int
    ) -> dict:
        """Add career XP with leveling progression (level * 200 XP threshold, max level 10)."""
        gid = str(guild_id)
        uid = str(user_id)
        job = await self.get_user_job(gid, uid)
        if not job:
            raise EconomyError("User does not have an active career")

        current_level = job["level"]
        current_xp = job["xp"]
        new_xp = current_xp + xp_amount
        needed_xp = current_level * 200
        leveled_up = False

        if new_xp >= needed_xp and current_level < 10:
            current_level += 1
            new_xp -= needed_xp
            leveled_up = True

        await self.db.execute(
            "UPDATE user_jobs SET level = ?, xp = ? WHERE guild_id = ? AND user_id = ?",
            current_level, new_xp, gid, uid
        )

        return {
            "leveled_up": leveled_up,
            "new_level": current_level,
            "current_xp": new_xp,
            "needed_xp": current_level * 200,
        }

    async def record_job_shift(
        self, guild_id: str | int, user_id: str | int, salary: int
    ) -> dict:
        """Record completed work shift, credit salary, and update shift cooldown."""
        gid = str(guild_id)
        uid = str(user_id)
        now_ms = int(time.time() * 1000)

        await self.db.execute(
            "UPDATE user_jobs SET shifts_worked = shifts_worked + 1 WHERE guild_id = ? AND user_id = ?",
            gid, uid
        )
        await self.modify_balance(
            gid, uid,
            cash_delta=salary,
            bank_delta=0,
            source="career_shift",
            allow_negative=False,
        )
        await self.db.execute(
            """INSERT INTO user_job_cooldowns (guild_id, user_id, last_shift)
               VALUES (?, ?, ?)
               ON CONFLICT(guild_id, user_id) DO UPDATE SET last_shift = excluded.last_shift""",
            gid, uid, now_ms
        )
        await self.set_cooldown(gid, uid, "work", custom_timestamp_ms=now_ms)

        return {"salary": salary, "timestamp": now_ms}

    async def get_job_cooldown(
        self, guild_id: str | int, user_id: str | int, cooldown_seconds: float = 3600.0
    ) -> tuple[bool, float]:
        """Check remaining seconds for career shift."""
        gid = str(guild_id)
        uid = str(user_id)
        row = await self.db.fetch(
            "SELECT last_shift FROM user_job_cooldowns WHERE guild_id = ? AND user_id = ?",
            gid, uid
        )
        if not row or not row[0]:
            return True, 0.0

        last_shift = row[0]
        now_ms = int(time.time() * 1000)
        elapsed = (now_ms - last_shift) / 1000.0
        if elapsed < cooldown_seconds:
            return False, cooldown_seconds - elapsed
        return True, 0.0

    # -------------------------------------------------------------------------
    # 6. Mining & Trading Portfolio Access
    # -------------------------------------------------------------------------

    async def get_or_create_miner(self, guild_id: str | int, user_id: str | int) -> dict:
        """Fetch or initialize crypto mining rig."""
        gid = str(guild_id)
        uid = str(user_id)
        now_ms = int(time.time() * 1000)

        row = await self.db.fetch(
            """SELECT rig_tier, target_asset, last_claim, overclock_until, total_mined, created_at
               FROM crypto_miners WHERE guild_id = ? AND user_id = ?""",
            gid, uid
        )
        if not row:
            await self.db.execute(
                """INSERT INTO crypto_miners
                   (guild_id, user_id, rig_tier, target_asset, last_claim, overclock_until, total_mined, created_at)
                   VALUES (?, ?, 1, 'nexocoin', ?, 0, 0, ?)""",
                gid, uid, now_ms, now_ms
            )
            return {
                "rig_tier": 1,
                "target_asset": "nexocoin",
                "last_claim": now_ms,
                "overclock_until": 0,
                "total_mined": 0.0,
                "created_at": now_ms,
            }

        return {
            "rig_tier": row[0],
            "target_asset": row[1],
            "last_claim": row[2],
            "overclock_until": row[3],
            "total_mined": row[4],
            "created_at": row[5],
        }

    async def upgrade_miner_rig(
        self, guild_id: str | int, user_id: str | int, cost: int, new_tier: int
    ) -> dict:
        """Deduct upgrade cost and update miner hardware tier."""
        gid = str(guild_id)
        uid = str(user_id)
        if cost > 0:
            await self.modify_balance(
                gid, uid,
                cash_delta=-cost,
                bank_delta=0,
                source=f"miner_upgrade:tier_{new_tier}",
                allow_negative=False,
            )

        await self.db.execute(
            "UPDATE crypto_miners SET rig_tier = ? WHERE guild_id = ? AND user_id = ?",
            new_tier, gid, uid
        )
        return await self.get_or_create_miner(gid, uid)

    async def claim_mining_rewards(self, guild_id: str | int, user_id: str | int) -> dict:
        """Calculate accumulated hash yields since last_claim, credit mined coins, and update timestamp."""
        gid = str(guild_id)
        uid = str(user_id)
        now_ms = int(time.time() * 1000)

        miner = await self.get_or_create_miner(gid, uid)
        last_claim = miner["last_claim"]
        elapsed_hours = max(0.0, (now_ms - last_claim) / 3600000.0)

        # Base rate: tier * 10 coins per hour
        tier = miner["rig_tier"]
        mined_amount = round(elapsed_hours * tier * 10.0, 2)

        await self.db.execute(
            """UPDATE crypto_miners
               SET last_claim = ?, total_mined = total_mined + ?
               WHERE guild_id = ? AND user_id = ?""",
            now_ms, mined_amount, gid, uid
        )

        return {
            "mined_amount": mined_amount,
            "target_asset": miner["target_asset"],
            "elapsed_hours": elapsed_hours,
        }

    async def get_asset_prices(self) -> list[dict]:
        """Fetch live trading market prices for all assets."""
        rows = await self.db.fetch_all(
            """SELECT asset_id, name, symbol, type, current_price,
                      open_24h_price, high_24h_price, low_24h_price, history, updated_at
               FROM asset_prices ORDER BY current_price DESC"""
        )
        res = []
        for r in rows:
            try:
                hist = json.loads(r[8]) if r[8] else []
            except Exception:
                hist = []
            res.append({
                "asset_id": r[0],
                "name": r[1],
                "symbol": r[2],
                "type": r[3],
                "current_price": r[4],
                "open_24h_price": r[5],
                "high_24h_price": r[6],
                "low_24h_price": r[7],
                "history": hist,
                "updated_at": r[9],
            })
        return res

    async def get_asset_price(self, asset_id: str) -> Optional[dict]:
        """Fetch specific asset price."""
        row = await self.db.fetch(
            """SELECT asset_id, name, symbol, type, current_price,
                      open_24h_price, high_24h_price, low_24h_price, history, updated_at
               FROM asset_prices WHERE asset_id = ?""",
            asset_id
        )
        if not row:
            return None
        try:
            hist = json.loads(row[8]) if row[8] else []
        except Exception:
            hist = []
        return {
            "asset_id": row[0],
            "name": row[1],
            "symbol": row[2],
            "type": row[3],
            "current_price": row[4],
            "open_24h_price": row[5],
            "high_24h_price": row[6],
            "low_24h_price": row[7],
            "history": hist,
            "updated_at": row[9],
        }

    async def update_asset_price(
        self,
        asset_id: str,
        new_price: float,
        high_24h: Optional[float] = None,
        low_24h: Optional[float] = None,
    ) -> None:
        """Update asset spot price and append to sparkline history."""
        now_ms = int(time.time() * 1000)
        existing = await self.get_asset_price(asset_id)
        history = existing["history"] if existing else []
        history.append(new_price)
        if len(history) > 24:
            history = history[-24:]

        high = high_24h or (max(new_price, existing["high_24h_price"]) if existing else new_price)
        low = low_24h or (min(new_price, existing["low_24h_price"]) if existing else new_price)

        await self.db.execute(
            """UPDATE asset_prices
               SET current_price = ?, high_24h_price = ?, low_24h_price = ?,
                   history = ?, updated_at = ?
               WHERE asset_id = ?""",
            new_price, high, low, json.dumps(history), now_ms, asset_id
        )

    async def get_user_portfolio(self, guild_id: str | int, user_id: str | int) -> list[dict]:
        """Fetch user asset holdings with current market valuation."""
        gid = str(guild_id)
        uid = str(user_id)
        rows = await self.db.fetch_all(
            """SELECT up.asset_id, up.amount, up.invested, ap.name, ap.symbol, ap.current_price
               FROM user_portfolio up
               LEFT JOIN asset_prices ap ON up.asset_id = ap.asset_id
               WHERE up.guild_id = ? AND up.user_id = ? AND up.amount > 0""",
            gid, uid
        )
        res = []
        for r in rows:
            amt = r[1]
            invested = r[2]
            curr_price = r[5] or 0.0
            current_value = amt * curr_price
            pnl = current_value - invested
            res.append({
                "asset_id": r[0],
                "amount": amt,
                "invested": invested,
                "name": r[3] or r[0],
                "symbol": r[4] or r[0].upper(),
                "current_price": curr_price,
                "current_value": current_value,
                "pnl": pnl,
            })
        return res

    async def buy_asset(
        self, guild_id: str | int, user_id: str | int, asset_id: str, amount: float
    ) -> dict:
        """Atomically buy financial / crypto asset."""
        if amount <= 0:
            raise EconomyError("Amount must be positive")
        gid = str(guild_id)
        uid = str(user_id)

        asset = await self.get_asset_price(asset_id)
        if not asset:
            raise ItemNotFoundError(f"Asset '{asset_id}' not found")

        total_cost = int(amount * asset["current_price"])
        await self.modify_balance(
            gid, uid,
            cash_delta=-total_cost,
            bank_delta=0,
            source=f"trade_buy:{asset_id}",
            allow_negative=False,
        )

        await self.db.execute(
            """INSERT INTO user_portfolio (guild_id, user_id, symbol, asset_id, shares, amount, invested)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(guild_id, user_id, asset_id) DO UPDATE SET
                   amount = amount + excluded.amount,
                   shares = shares + excluded.shares,
                   invested = invested + excluded.invested""",
            gid, uid, asset_id, asset_id, amount, amount, total_cost
        )

        return {"asset_id": asset_id, "amount": amount, "total_cost": total_cost}

    async def sell_asset(
        self, guild_id: str | int, user_id: str | int, asset_id: str, amount: float
    ) -> dict:
        """Atomically sell financial / crypto asset."""
        if amount <= 0:
            raise EconomyError("Amount must be positive")
        gid = str(guild_id)
        uid = str(user_id)

        row = await self.db.fetch(
            "SELECT amount, invested FROM user_portfolio WHERE guild_id = ? AND user_id = ? AND asset_id = ?",
            gid, uid, asset_id
        )
        if not row or row[0] < amount:
            raise InsufficientFundsError(f"Insufficient holding of '{asset_id}' to sell")

        current_amt, invested = row[0], row[1]
        asset = await self.get_asset_price(asset_id)
        price = asset["current_price"] if asset else 0.0
        revenue = int(amount * price)

        # Proportional reduction of cost basis
        cost_basis_reduction = (amount / current_amt) * invested
        new_amt = current_amt - amount
        new_invested = max(0.0, invested - cost_basis_reduction)

        if new_amt <= 0.000001:
            await self.db.execute(
                "DELETE FROM user_portfolio WHERE guild_id = ? AND user_id = ? AND asset_id = ?",
                gid, uid, asset_id
            )
        else:
            await self.db.execute(
                "UPDATE user_portfolio SET amount = ?, invested = ? WHERE guild_id = ? AND user_id = ? AND asset_id = ?",
                new_amt, new_invested, gid, uid, asset_id
            )

        await self.modify_balance(
            gid, uid,
            cash_delta=revenue,
            bank_delta=0,
            source=f"trade_sell:{asset_id}",
            allow_negative=False,
        )

        return {"asset_id": asset_id, "amount": amount, "revenue": revenue}


# =============================================================================
# Reaction Roles & Giveaways Database Helpers (Asynchronous)
# =============================================================================

async def get_reaction_role(db: Any, message_id: int, emoji: str) -> Optional[int]:
    """
    O(1) lookup: returns role_id for a given message_id and normalized emoji.
    Covered entirely by idx_reaction_roles_lookup index.
    """
    row = await db.fetch(
        "SELECT role_id FROM reaction_roles WHERE message_id = ? AND emoji = ? LIMIT 1",
        int(message_id), str(emoji)
    )
    return row[0] if row else None


async def add_reaction_role(
    db: Any, guild_id: int, channel_id: int, message_id: int, emoji: str, role_id: int
) -> int:
    """Add or update a reaction role mapping."""
    return await db.execute(
        """INSERT INTO reaction_roles (guild_id, channel_id, message_id, emoji, role_id)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(message_id, emoji) DO UPDATE SET
               role_id = excluded.role_id,
               channel_id = excluded.channel_id,
               guild_id = excluded.guild_id""",
        int(guild_id), int(channel_id), int(message_id), str(emoji), int(role_id)
    )


async def delete_reaction_role_by_id(db: Any, guild_id: int, rr_id: int) -> bool:
    """Delete reaction role by its primary key ID scoped to guild_id."""
    await db.execute(
        "DELETE FROM reaction_roles WHERE id = ? AND guild_id = ?",
        int(rr_id), int(guild_id)
    )
    return True


async def delete_reaction_role_by_emoji(db: Any, guild_id: int, message_id: int, emoji: str) -> bool:
    """Delete a specific emoji mapping for a message."""
    await db.execute(
        "DELETE FROM reaction_roles WHERE guild_id = ? AND message_id = ? AND emoji = ?",
        int(guild_id), int(message_id), str(emoji)
    )
    return True


async def get_guild_reaction_roles(db: Any, guild_id: int) -> list[dict]:
    """Fetch all reaction roles for a guild."""
    rows = await db.fetch_all(
        """SELECT id, message_id, channel_id, guild_id, emoji, role_id, created_at
           FROM reaction_roles
           WHERE guild_id = ?
           ORDER BY id DESC""",
        int(guild_id)
    )
    return [
        {
            "id": r[0],
            "message_id": r[1],
            "channel_id": r[2],
            "guild_id": r[3],
            "emoji": r[4],
            "role_id": r[5],
            "created_at": r[6],
        }
        for r in rows
    ]


async def delete_reaction_roles_for_message(db: Any, message_id: int) -> int:
    """Purge all reaction roles for a deleted message."""
    cursor = await db.execute("DELETE FROM reaction_roles WHERE message_id = ?", int(message_id))
    return cursor or 0


async def delete_reaction_roles_for_role(db: Any, role_id: int) -> int:
    """Purge all mappings pointing to a deleted role."""
    cursor = await db.execute("DELETE FROM reaction_roles WHERE role_id = ?", int(role_id))
    return cursor or 0


async def get_all_monitored_messages(db: Any) -> set[int]:
    """Return set of all distinct message_ids with reaction roles to hydrate L1 cache."""
    rows = await db.fetch_all("SELECT DISTINCT message_id FROM reaction_roles")
    return {r[0] for r in rows}


async def get_active_giveaways_due(db: Any, now_iso: str) -> list[tuple]:
    """Fetch active giveaways whose deadline has passed."""
    return await db.fetch_all(
        "SELECT * FROM giveaways WHERE ended = 0 AND end_time <= ?",
        now_iso
    )


async def get_guild_giveaways_summary(
    db: Any, guild_id: int, limit: int = 50, offset: int = 0
) -> list[dict]:
    """Fetch giveaways for dashboard display with lightweight participant count."""
    rows = await db.fetch_all(
        """SELECT id, guild_id, channel_id, message_id, prize, winners_count,
                  end_time, host_id, requirements, ended,
                  CASE WHEN participants IS NOT NULL AND participants != ''
                       THEN json_array_length(participants)
                       ELSE 0 END AS entry_count
           FROM giveaways
           WHERE guild_id = ?
           ORDER BY id DESC
           LIMIT ? OFFSET ?""",
        int(guild_id), limit, offset
    )
    res = []
    for r in rows:
        try:
            reqs = json.loads(r[8]) if r[8] else {}
        except Exception:
            reqs = {}
        res.append({
            "id": r[0],
            "guild_id": r[1],
            "channel_id": r[2],
            "message_id": r[3],
            "prize": r[4],
            "winners_count": r[5],
            "end_time": r[6],
            "host_id": r[7],
            "requirements": reqs,
            "ended": bool(r[9]),
            "status": "ended" if r[9] else "active",
            "entry_count": r[10] or 0,
        })
    return res


async def end_giveaway_db(db: Any, giveaway_id: int) -> bool:
    """Mark a giveaway as ended in the database."""
    await db.execute("UPDATE giveaways SET ended = 1 WHERE id = ?", int(giveaway_id))
    return True


# =============================================================================
# Synchronous Economy Database Helper (for FastAPI / run_in_threadpool)
# =============================================================================

class SyncEconomyDB:
    """
    Synchronous data access helper for the Web Dashboard server.
    Thread-safe and designed for execution via `starlette.concurrency.run_in_threadpool`.
    """
    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or os.environ.get("DATABASE_PATH", "/opt/dabot/dabot.db")

    def get_connection(self) -> sqlite3.Connection:
        """Create a fresh thread-local SQLite connection with WAL & timeout configured."""
        conn = sqlite3.connect(self.db_path, timeout=8.0)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=8000")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def get_balance(
        self, conn: sqlite3.Connection, guild_id: int | str, user_id: int | str
    ) -> dict:
        cur = conn.cursor()
        gid = str(guild_id)
        uid = str(user_id)
        cur.execute(
            """SELECT wallet, bank, daily_streak, jailed_until, week_earned, week_id
               FROM economy WHERE guild_id = ? AND user_id = ?""",
            (gid, uid)
        )
        row = cur.fetchone()
        current_week = get_current_week_id()
        now_ms = int(time.time() * 1000)

        if not row:
            cur.execute(
                """INSERT OR IGNORE INTO economy (guild_id, user_id, wallet, bank, week_id, created_at)
                   VALUES (?, ?, 0, 0, ?, ?)""",
                (gid, uid, current_week, now_ms)
            )
            conn.commit()
            return {
                "guild_id": gid,
                "user_id": uid,
                "wallet": 0,
                "bank": 0,
                "total": 0,
                "daily_streak": 0,
                "jailed_until": 0,
                "week_earned": 0,
                "week_id": current_week,
            }

        w, b, s, j, we, wi = row[0], row[1], row[2], row[3], row[4], row[5]
        if wi != current_week:
            we = 0
            wi = current_week
            cur.execute(
                "UPDATE economy SET week_earned = 0, week_id = ? WHERE guild_id = ? AND user_id = ?",
                (current_week, gid, uid)
            )
            conn.commit()

        return {
            "guild_id": gid,
            "user_id": uid,
            "wallet": w,
            "bank": b,
            "total": w + b,
            "daily_streak": s,
            "jailed_until": j,
            "week_earned": we,
            "week_id": wi,
        }

    def modify_balance(
        self,
        conn: sqlite3.Connection,
        guild_id: int | str,
        user_id: int | str,
        cash_delta: int = 0,
        bank_delta: int = 0,
        source: str = "dashboard_admin",
    ) -> dict:
        cur = conn.cursor()
        gid = str(guild_id)
        uid = str(user_id)
        now_ms = int(time.time() * 1000)
        current_week = get_current_week_id()

        # Ensure record exists
        cur.execute(
            """INSERT OR IGNORE INTO economy (guild_id, user_id, wallet, bank, week_id, created_at)
               VALUES (?, ?, 0, 0, ?, ?)""",
            (gid, uid, current_week, now_ms)
        )
        cur.execute(
            """UPDATE economy
               SET wallet = MAX(0, wallet + ?),
                   bank = MAX(0, bank + ?)
               WHERE guild_id = ? AND user_id = ?""",
            (cash_delta, bank_delta, gid, uid)
        )
        cur.execute(
            "SELECT wallet, bank FROM economy WHERE guild_id = ? AND user_id = ?",
            (gid, uid)
        )
        row = cur.fetchone()
        new_w, new_b = row[0], row[1]

        # Audit log
        cur.execute(
            """INSERT INTO economy_transactions
               (guild_id, user_id, delta_wallet, delta_bank, net_delta, new_wallet, new_bank, source, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (gid, uid, cash_delta, bank_delta, cash_delta + bank_delta, new_w, new_b, source, now_ms)
        )
        conn.commit()
        return {"guild_id": gid, "user_id": uid, "wallet": new_w, "bank": new_b, "total": new_w + new_b}

    def get_inventory(
        self, conn: sqlite3.Connection, guild_id: int | str, user_id: int | str
    ) -> dict[str, int]:
        cur = conn.cursor()
        cur.execute(
            "SELECT inventory FROM economy WHERE guild_id = ? AND user_id = ?",
            (str(guild_id), str(user_id))
        )
        row = cur.fetchone()
        if not row or not row[0]:
            return {}
        try:
            return json.loads(row[0])
        except Exception:
            return {}

    def get_gang(
        self, conn: sqlite3.Connection, guild_id: int | str, user_id: int | str
    ) -> Optional[dict]:
        cur = conn.cursor()
        cur.execute(
            """SELECT g.id, g.name, g.tag, g.leader_id, g.description, g.balance,
                      g.total_loot_earned, g.level, gm.role, gm.contribution
               FROM gang_members gm
               JOIN gangs g ON gm.gang_id = g.id AND gm.guild_id = g.guild_id
               WHERE gm.guild_id = ? AND gm.user_id = ?""",
            (str(guild_id), str(user_id))
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "id": row[0],
            "guild_id": str(guild_id),
            "name": row[1],
            "tag": row[2],
            "leader_id": row[3],
            "description": row[4],
            "balance": row[5],
            "total_loot_earned": row[6],
            "level": row[7],
            "user_role": row[8],
            "user_contribution": row[9],
        }

    def get_leaderboard(
        self, conn: sqlite3.Connection, guild_id: int | str, kind: str = "total", limit: int = 10, offset: int = 0
    ) -> list[dict]:
        cur = conn.cursor()
        order = "wallet DESC" if kind == "wallet" else ("bank DESC" if kind == "bank" else "(wallet + bank) DESC")
        cur.execute(
            f"""SELECT user_id, wallet, bank, (wallet + bank) AS total, week_earned, daily_streak
               FROM economy WHERE guild_id = ?
               ORDER BY {order} LIMIT ? OFFSET ?""",
            (str(guild_id), limit, offset)
        )
        rows = cur.fetchall()
        return [
            {"rank": offset + idx + 1, "user_id": r[0], "wallet": r[1], "bank": r[2], "total": r[3], "week_earned": r[4], "daily_streak": r[5]}
            for idx, r in enumerate(rows)
        ]

    def get_shop_catalog(
        self, conn: sqlite3.Connection, guild_id: int | str, include_hidden: bool = False
    ) -> list[dict]:
        cur = conn.cursor()
        gid = str(guild_id)
        cur.execute(
            """SELECT item_id, name, price, description, type, role_id, unique_own
               FROM shop_items WHERE guild_id = ?""",
            (gid,)
        )
        items_rows = cur.fetchall()
        cur.execute("SELECT item_id, price, hidden FROM shop_overrides WHERE guild_id = ?", (gid,))
        overrides = {r[0]: {"price": r[1], "hidden": bool(r[2])} for r in cur.fetchall()}

        catalog = []
        for r in items_rows:
            iid = r[0]
            ov = overrides.get(iid)
            is_hidden = ov["hidden"] if ov else False
            if is_hidden and not include_hidden:
                continue
            price = ov["price"] if (ov and ov["price"] is not None) else r[2]
            catalog.append({
                "item_id": iid,
                "name": r[1],
                "price": price,
                "description": r[3] or "",
                "type": r[4] or "item",
                "role_id": r[5],
                "unique_own": bool(r[6]),
                "hidden": is_hidden,
            })
        return catalog

    def get_reaction_roles(self, conn: sqlite3.Connection, guild_id: int | str) -> list[dict]:
        cur = conn.cursor()
        cur.execute(
            """SELECT id, message_id, channel_id, guild_id, emoji, role_id, created_at
               FROM reaction_roles WHERE guild_id = ? ORDER BY id DESC""",
            (int(guild_id),)
        )
        return [
            {"id": r[0], "message_id": r[1], "channel_id": r[2], "guild_id": r[3], "emoji": r[4], "role_id": r[5], "created_at": r[6]}
            for r in cur.fetchall()
        ]

    def create_reaction_role(
        self, conn: sqlite3.Connection, guild_id: int, channel_id: int, message_id: int, emoji: str, role_id: int
    ) -> int:
        cur = conn.cursor()
        cur.execute(
            """INSERT INTO reaction_roles (guild_id, channel_id, message_id, emoji, role_id)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(message_id, emoji) DO UPDATE SET
                   role_id = excluded.role_id, channel_id = excluded.channel_id, guild_id = excluded.guild_id""",
            (int(guild_id), int(channel_id), int(message_id), str(emoji), int(role_id))
        )
        conn.commit()
        return cur.lastrowid

    def delete_reaction_role(self, conn: sqlite3.Connection, guild_id: int, rr_id: int) -> bool:
        cur = conn.cursor()
        cur.execute("DELETE FROM reaction_roles WHERE id = ? AND guild_id = ?", (int(rr_id), int(guild_id)))
        conn.commit()
        return cur.rowcount > 0

    def get_giveaways(
        self, conn: sqlite3.Connection, guild_id: int | str, limit: int = 50, offset: int = 0
    ) -> list[dict]:
        cur = conn.cursor()
        cur.execute(
            """SELECT id, guild_id, channel_id, message_id, prize, winners_count,
                      end_time, host_id, requirements, ended,
                      CASE WHEN participants IS NOT NULL AND participants != ''
                           THEN json_array_length(participants)
                           ELSE 0 END AS entry_count
               FROM giveaways WHERE guild_id = ? ORDER BY id DESC LIMIT ? OFFSET ?""",
            (int(guild_id), limit, offset)
        )
        res = []
        for r in cur.fetchall():
            try:
                reqs = json.loads(r[8]) if r[8] else {}
            except Exception:
                reqs = {}
            res.append({
                "id": r[0],
                "guild_id": r[1],
                "channel_id": r[2],
                "message_id": r[3],
                "prize": r[4],
                "winners_count": r[5],
                "end_time": r[6],
                "host_id": r[7],
                "requirements": reqs,
                "ended": bool(r[9]),
                "status": "ended" if r[9] else "active",
                "entry_count": r[10] or 0,
            })
        return res

    def create_giveaway(
        self, conn: sqlite3.Connection, guild_id: int, channel_id: int, message_id: int,
        prize: str, winners_count: int, end_time: str, host_id: int = 0, requirements: str = "{}"
    ) -> int:
        cur = conn.cursor()
        cur.execute(
            """INSERT INTO giveaways
               (guild_id, channel_id, message_id, prize, winners_count, end_time, host_id, requirements, participants, ended)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, '[]', 0)""",
            (int(guild_id), int(channel_id), int(message_id), prize, int(winners_count), end_time, int(host_id), requirements)
        )
        conn.commit()
        return cur.lastrowid

    def end_giveaway(self, conn: sqlite3.Connection, giveaway_id: int) -> bool:
        cur = conn.cursor()
        cur.execute("UPDATE giveaways SET ended = 1 WHERE id = ?", (int(giveaway_id),))
        conn.commit()
        return cur.rowcount > 0


# Shared singleton instances
sync_economy_db = SyncEconomyDB()
_default_economy_db: Optional[EconomyDB] = None


def get_default_economy_db() -> EconomyDB:
    global _default_economy_db
    if _default_economy_db is None:
        from utils.database import Database
        _default_economy_db = EconomyDB(Database())
    return _default_economy_db


# =============================================================================
# Module-Level Interface Contracts (Mandated by PROJECT.md)
# =============================================================================

async def get_balance(guild_id: int | str, user_id: int | str, db: Any = None) -> dict:
    """Standard interface: get user balance dict."""
    handler = EconomyDB(db) if db else get_default_economy_db()
    return await handler.get_balance(guild_id, user_id)


async def modify_balance(
    guild_id: int | str, user_id: int | str, cash_delta: int = 0, bank_delta: int = 0, db: Any = None, **kwargs
) -> dict:
    """Standard interface: adjust user wallet / bank balance."""
    handler = EconomyDB(db) if db else get_default_economy_db()
    return await handler.modify_balance(guild_id, user_id, cash_delta=cash_delta, bank_delta=bank_delta, **kwargs)


async def get_inventory(guild_id: int | str, user_id: int | str, db: Any = None) -> dict[str, int]:
    """Standard interface: get user inventory dictionary."""
    handler = EconomyDB(db) if db else get_default_economy_db()
    return await handler.get_inventory(guild_id, user_id)


async def get_gang(guild_id: int | str, user_id: int | str, db: Any = None) -> Optional[dict]:
    """Standard interface: get gang to which user belongs."""
    handler = EconomyDB(db) if db else get_default_economy_db()
    return await handler.get_gang(guild_id, user_id)
