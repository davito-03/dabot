"""utils/economy_db.py - Async & Sync Compatibility Facade over `utils.economy.*`.

All canonical SQLite queries, transactions, and invariants live inside
`utils/economy/*` and `utils/reaction_roles_db.py`. This module retains the
public `EconomyDB`, `SyncEconomyDB`, cache classes, exceptions, and module-level
contracts so existing cogs and tests operate cleanly on a single persistence core.
"""

from __future__ import annotations

import collections
import sqlite3
import threading
import time
from datetime import datetime, timezone
from typing import Any, Optional

from utils.economy import activities as _eco_activities
from utils.economy import gangs as _eco_gangs
from utils.economy import jobs as _eco_jobs
from utils.economy import ledger as _eco_ledger
from utils.economy import properties as _eco_props
from utils.economy import store as _eco_store
from utils.economy import trading as _eco_trading
from utils.economy.async_bridge import open_economy_connection, resolve_db_target, run_economy
from utils.economy.errors import (
    EconomyError,
    GangNotFoundError,
    InsufficientFundsError,
    ItemNotFoundError,
    LimitExceededError as DailyLimitExceededError,
)
from utils.economy.errors import CooldownActiveError as _BaseCooldownError
from utils.economy.errors import UserJailedError as _BaseJailedError
from utils.reaction_roles_db import (
    add_reaction_role,
    create_giveaway_sync,
    create_reaction_role_sync,
    delete_reaction_role_by_emoji,
    delete_reaction_role_by_id,
    delete_reaction_role_sync,
    delete_reaction_roles_for_message,
    delete_reaction_roles_for_role,
    end_giveaway_db,
    end_giveaway_sync,
    get_active_giveaways_due,
    get_all_monitored_messages,
    get_giveaways_sync,
    get_guild_giveaways_summary,
    get_guild_reaction_roles,
    get_reaction_role,
    get_reaction_roles_sync,
)

ACTION_COLUMNS = _eco_activities.ACTION_COLUMNS


class CooldownActiveError(_BaseCooldownError):
    """Compatibility wrapper accepting `(action_or_message, remaining_seconds)`."""

    def __init__(self, action_or_msg: str, remaining_seconds: float = 0.0):
        super().__init__(action_or_msg, remaining_seconds)


class UserJailedError(_BaseJailedError):
    """Compatibility wrapper accepting `(message, remaining_seconds)` or `(remaining_seconds,)`."""

    def __init__(self, remaining_or_msg: float | str = 0.0, remaining_seconds: float = 0.0):
        super().__init__(remaining_or_msg, remaining_seconds)


def get_current_week_id() -> str:
    """Return the ISO week string (e.g. '2026-W38') for weekly earnings tracking."""
    return _eco_ledger.get_current_week_id()


def get_current_date_key() -> str:
    """Return current UTC date string 'YYYY-MM-DD'."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class EconomyCache:
    """Thread-safe, memory-bounded TTL dictionary for economy reads."""

    def __init__(self, max_size: int = 50000, default_ttl: float = 60.0):
        self.max_size = max_size
        self.default_ttl = default_ttl
        self._lock = threading.Lock()
        self._cache: collections.OrderedDict[Any, tuple[Any, float]] = collections.OrderedDict()

    def get(self, key: Any) -> Any:
        now = time.time()
        with self._lock:
            if key in self._cache:
                val, exp = self._cache[key]
                if exp > now:
                    self._cache.move_to_end(key)
                    return val
                del self._cache[key]
        return None

    def set(self, key: Any, value: Any, ttl: Optional[float] = None) -> None:
        now = time.time()
        exp = now + (ttl if ttl is not None else self.default_ttl)
        with self._lock:
            if key in self._cache:
                del self._cache[key]
            elif len(self._cache) >= self.max_size:
                self._cache.popitem(last=False)
            self._cache[key] = (value, exp)

    def delete(self, key: Any) -> None:
        with self._lock:
            self._cache.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()


class EconomyCooldownCache:
    """High-performance thread-safe in-memory cooldown filter."""

    def __init__(self, max_size: int = 50000):
        self.max_size = max_size
        self._lock = threading.Lock()
        self._cache: collections.OrderedDict[tuple[str, str, str], float] = collections.OrderedDict()

    def check(self, guild_id: str | int, user_id: str | int, action: str) -> tuple[bool, float]:
        key = (str(guild_id), str(user_id), action)
        now = time.time()
        with self._lock:
            if key in self._cache:
                exp = self._cache[key]
                if exp > now:
                    self._cache.move_to_end(key)
                    return False, exp - now
                del self._cache[key]
        return True, 0.0

    def set(self, guild_id: str | int, user_id: str | int, action: str, duration_seconds: float) -> None:
        key = (str(guild_id), str(user_id), action)
        exp = time.time() + duration_seconds
        with self._lock:
            if key in self._cache:
                del self._cache[key]
            elif len(self._cache) >= self.max_size:
                self._cache.popitem(last=False)
            self._cache[key] = exp

    def clear_user(self, guild_id: str | int, user_id: str | int, action: Optional[str] = None) -> None:
        gid = str(guild_id)
        uid = str(user_id)
        with self._lock:
            if action:
                self._cache.pop((gid, uid, action), None)
            else:
                for k in [k for k in self._cache if k[0] == gid and k[1] == uid]:
                    self._cache.pop(k, None)


class EconomyDB:
    """Asynchronous compatibility facade over canonical `utils.economy.*` operations."""

    def __init__(self, db: Any):
        self.db = db
        self.cache = EconomyCache()
        self.cooldown_cache = EconomyCooldownCache()

    async def get_balance(self, guild_id: str | int, user_id: str | int) -> dict:
        return await run_economy(
            self.db,
            lambda con: _eco_ledger.get_balance(con, str(guild_id), str(user_id)),
            write=False,
        )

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
        return await run_economy(
            self.db,
            lambda con: _eco_ledger.modify_balance(
                con,
                str(guild_id),
                str(user_id),
                cash_delta=cash_delta,
                bank_delta=bank_delta,
                source=source,
                allow_negative=allow_negative,
                update_stats=update_stats,
                check_jail=False,
            ),
            write=True,
        )

    async def transfer(
        self,
        guild_id: str | int,
        sender_id: str | int,
        recipient_id: str | int,
        amount: int,
        source: str = "transfer",
    ) -> dict:
        if amount <= 0:
            raise EconomyError("Transfer amount must be greater than 0")
        gid, sid, rid = str(guild_id), str(sender_id), str(recipient_id)
        if sid == rid:
            raise EconomyError("Cannot transfer currency to yourself")

        def _op(con: sqlite3.Connection) -> dict:
            con.execute("BEGIN IMMEDIATE")
            try:
                s_bal = _eco_ledger.modify_balance(
                    con, gid, sid,
                    cash_delta=-amount, bank_delta=0,
                    source=f"{source}:to:{rid}", allow_negative=False, check_jail=False, auto_commit=False,
                )
                r_bal = _eco_ledger.modify_balance(
                    con, gid, rid,
                    cash_delta=amount, bank_delta=0,
                    source=f"{source}:from:{sid}", allow_negative=False, check_jail=False, auto_commit=False,
                )
                con.commit()
                return {"sender": s_bal, "recipient": r_bal, "amount": amount}
            except Exception:
                con.rollback()
                raise

        return await run_economy(self.db, _op, write=True)

    async def deposit(self, guild_id: str | int, user_id: str | int, amount: int) -> dict:
        if amount <= 0:
            raise EconomyError("Deposit amount must be positive")
        return await self.modify_balance(
            guild_id, user_id, cash_delta=-amount, bank_delta=amount, source="bank_deposit", update_stats=False
        )

    async def withdraw(self, guild_id: str | int, user_id: str | int, amount: int) -> dict:
        if amount <= 0:
            raise EconomyError("Withdraw amount must be positive")
        return await self.modify_balance(
            guild_id, user_id, cash_delta=amount, bank_delta=-amount, source="bank_withdraw", update_stats=False
        )

    async def get_leaderboard(
        self, guild_id: str | int, kind: str = "total", limit: int = 10, offset: int = 0
    ) -> list[dict]:
        sort_by = "net" if kind == "total" else kind
        if offset == 0:
            return await run_economy(
                self.db,
                lambda con: _eco_ledger.get_leaderboard(con, str(guild_id), sort_by=sort_by, limit=limit),
                write=False,
            )

        def _paged(con: sqlite3.Connection) -> list[dict]:
            order_map = {
                "wallet": "wallet DESC",
                "bank": "bank DESC",
                "week": "week_earned DESC",
            }
            order = order_map.get(kind, "(wallet + bank) DESC")
            rows = con.execute(
                f"""SELECT user_id, wallet, bank, (wallet + bank) AS total, week_earned, daily_streak
                    FROM economy WHERE guild_id = ? ORDER BY {order} LIMIT ? OFFSET ?""",
                (str(guild_id), limit, offset),
            ).fetchall()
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

        return await run_economy(self.db, _paged, write=False)

    async def check_cooldown(
        self, guild_id: str | int, user_id: str | int, action: str, cooldown_seconds: float
    ) -> tuple[bool, float]:
        can_exec, remaining = self.cooldown_cache.check(guild_id, user_id, action)
        if not can_exec:
            return False, remaining
        ok, rem = await run_economy(
            self.db,
            lambda con: _eco_activities.check_cooldown(con, guild_id, user_id, action, cooldown_seconds),
            write=False,
        )
        if not ok:
            self.cooldown_cache.set(str(guild_id), str(user_id), action, rem)
        return ok, rem

    async def set_cooldown(
        self,
        guild_id: str | int,
        user_id: str | int,
        action: str,
        custom_timestamp_ms: Optional[int] = None,
        duration_seconds: Optional[float] = None,
    ) -> None:
        await run_economy(
            self.db,
            lambda con: _eco_activities.set_cooldown(con, guild_id, user_id, action, custom_timestamp_ms),
            write=True,
        )
        if duration_seconds:
            self.cooldown_cache.set(str(guild_id), str(user_id), action, duration_seconds)
        else:
            self.cooldown_cache.clear_user(str(guild_id), str(user_id), action)

    async def check_and_update_daily_streak(
        self, guild_id: str | int, user_id: str | int
    ) -> tuple[bool, float, int]:
        ok, rem, streak = await run_economy(
            self.db,
            lambda con: _eco_activities.check_and_update_daily_streak(con, guild_id, user_id),
            write=True,
        )
        if not ok:
            self.cooldown_cache.set(str(guild_id), str(user_id), "daily", rem)
        else:
            self.cooldown_cache.set(str(guild_id), str(user_id), "daily", 86400.0)
        return ok, rem, streak

    async def check_jail(self, guild_id: str | int, user_id: str | int) -> tuple[bool, float]:
        return await run_economy(
            self.db,
            lambda con: _eco_ledger.is_user_jailed(con, str(guild_id), str(user_id)),
            write=False,
        )

    async def apply_jail(self, guild_id: str | int, user_id: str | int, duration_seconds: int) -> None:
        await run_economy(
            self.db,
            lambda con: _eco_ledger.jail_user(con, str(guild_id), str(user_id), duration_seconds),
            write=True,
        )

    async def release_jail(self, guild_id: str | int, user_id: str | int) -> None:
        await run_economy(
            self.db,
            lambda con: _eco_ledger.unjail_user(con, str(guild_id), str(user_id)),
            write=True,
        )

    async def get_inventory(self, guild_id: str | int, user_id: str | int) -> dict[str, int]:
        return await run_economy(
            self.db,
            lambda con: _eco_store.get_inventory_map(con, str(guild_id), str(user_id)),
            write=False,
        )

    async def has_item(
        self, guild_id: str | int, user_id: str | int, item_id: str, quantity: int = 1
    ) -> bool:
        inv = await self.get_inventory(guild_id, user_id)
        return inv.get(item_id, 0) >= quantity

    async def give_item(
        self, guild_id: str | int, user_id: str | int, item_id: str, quantity: int = 1
    ) -> dict[str, int]:
        if quantity <= 0:
            raise EconomyError("Item quantity must be positive")
        return await run_economy(
            self.db,
            lambda con: _eco_store.give_user_item(con, str(guild_id), str(user_id), item_id, quantity),
            write=True,
        )

    async def take_item(
        self, guild_id: str | int, user_id: str | int, item_id: str, quantity: int = 1
    ) -> bool:
        if quantity <= 0:
            raise EconomyError("Item quantity must be positive")
        return await run_economy(
            self.db,
            lambda con: _eco_store.take_user_item(con, str(guild_id), str(user_id), item_id, quantity),
            write=True,
        )

    async def get_shop_catalog(self, guild_id: str | int, include_hidden: bool = False) -> list[dict]:
        return await run_economy(
            self.db,
            lambda con: _eco_store.get_shop_catalog_merged(con, str(guild_id), include_hidden=include_hidden),
            write=False,
        )

    async def buy_item(
        self, guild_id: str | int, user_id: str | int, item_id: str, quantity: int = 1
    ) -> dict:
        return await run_economy(
            self.db,
            lambda con: _eco_store.buy_item_merged(con, str(guild_id), str(user_id), item_id, quantity),
            write=True,
        )

    async def sell_item(
        self, guild_id: str | int, user_id: str | int, item_id: str, quantity: int = 1
    ) -> dict:
        return await run_economy(
            self.db,
            lambda con: _eco_store.sell_item_merged(con, str(guild_id), str(user_id), item_id, quantity),
            write=True,
        )

    async def get_gang(self, guild_id: str | int, user_id: str | int) -> Optional[dict]:
        return await run_economy(
            self.db,
            lambda con: _eco_gangs.get_user_gang_profile(con, str(guild_id), str(user_id)),
            write=False,
        )

    async def get_gang_by_id(self, guild_id: str | int, gang_id: str) -> Optional[dict]:
        return await run_economy(
            self.db,
            lambda con: _eco_gangs.get_gang_by_id_profile(con, str(guild_id), gang_id),
            write=False,
        )

    async def get_gang_by_name_or_tag(self, guild_id: str | int, query: str) -> Optional[dict]:
        return await run_economy(
            self.db,
            lambda con: _eco_gangs.get_gang_by_name_or_tag(con, str(guild_id), query),
            write=False,
        )

    async def create_gang(
        self,
        guild_id: str | int,
        leader_id: str | int,
        name: str,
        tag: str,
        description: str = "",
        cost: int = 50000,
    ) -> dict:
        return await run_economy(
            self.db,
            lambda con: _eco_gangs.create_gang_with_cost(
                con, str(guild_id), str(leader_id), name, tag, description=description, cost=cost
            ),
            write=True,
        )

    async def get_gang_members(self, guild_id: str | int, gang_id: str) -> list[dict]:
        return await run_economy(
            self.db,
            lambda con: _eco_gangs.get_gang_members_list(con, str(guild_id), gang_id),
            write=False,
        )

    async def deposit_to_gang_vault(
        self, guild_id: str | int, user_id: str | int, gang_id: str, amount: int
    ) -> dict:
        res = await run_economy(
            self.db,
            lambda con: _eco_gangs.deposit_gang_vault(con, str(guild_id), str(user_id), gang_id, amount),
            write=True,
        )
        return {"gang_id": res["gang_id"], "amount": res["deposited"], "new_balance": res["vault_balance"]}

    async def modify_gang_vault(
        self, guild_id: str | int, gang_id: str, delta: int, allow_negative: bool = False
    ) -> int:
        return await run_economy(
            self.db,
            lambda con: _eco_gangs.modify_gang_vault_delta(
                con, str(guild_id), gang_id, delta, allow_negative=allow_negative
            ),
            write=(delta != 0),
        )

    async def get_gang_upgrades(self, guild_id: str | int, gang_id: str) -> dict[str, int]:
        return await run_economy(
            self.db,
            lambda con: _eco_gangs.get_gang_upgrades_map(con, str(guild_id), gang_id),
            write=False,
        )

    async def upgrade_gang_lair(
        self, guild_id: str | int, gang_id: str, upgrade_id: str, cost: int
    ) -> dict:
        return await run_economy(
            self.db,
            lambda con: _eco_gangs.upgrade_gang_lair(con, str(guild_id), gang_id, upgrade_id, cost),
            write=True,
        )

    async def get_territories(self, guild_id: str | int) -> list[dict]:
        return await run_economy(
            self.db,
            lambda con: _eco_gangs.get_territories_status(con, str(guild_id)),
            write=False,
        )

    async def update_territory_influence(
        self, guild_id: str | int, district_id: str, gang_id: str, influence_delta: int
    ) -> dict:
        return await run_economy(
            self.db,
            lambda con: _eco_gangs.update_territory_influence(
                con, str(guild_id), district_id, gang_id, influence_delta
            ),
            write=True,
        )

    async def get_gang_contracts(self, guild_id: str | int, gang_id: str) -> list[dict]:
        return await run_economy(
            self.db,
            lambda con: _eco_gangs.get_gang_contracts(con, str(guild_id), gang_id),
            write=False,
        )

    async def get_user_job(self, guild_id: str | int, user_id: str | int) -> Optional[dict]:
        return await run_economy(
            self.db,
            lambda con: _eco_jobs.get_user_job(con, str(guild_id), str(user_id)),
            write=False,
        )

    async def assign_user_job(
        self, guild_id: str | int, user_id: str | int, job_id: str
    ) -> tuple[bool, str]:
        return await run_economy(
            self.db,
            lambda con: _eco_jobs.assign_user_job(con, str(guild_id), str(user_id), job_id),
            write=True,
        )

    async def add_job_xp(self, guild_id: str | int, user_id: str | int, xp_amount: int) -> dict:
        return await run_economy(
            self.db,
            lambda con: _eco_jobs.add_job_xp(con, str(guild_id), str(user_id), xp_amount),
            write=True,
        )

    async def record_job_shift(self, guild_id: str | int, user_id: str | int, salary: int) -> dict:
        return await run_economy(
            self.db,
            lambda con: _eco_jobs.record_job_shift(con, str(guild_id), str(user_id), salary),
            write=True,
        )

    async def get_job_cooldown(
        self, guild_id: str | int, user_id: str | int, cooldown_seconds: float = 3600.0
    ) -> tuple[bool, float]:
        return await run_economy(
            self.db,
            lambda con: _eco_jobs.get_job_cooldown(con, str(guild_id), str(user_id), cooldown_seconds),
            write=False,
        )

    async def get_or_create_miner(self, guild_id: str | int, user_id: str | int) -> dict:
        return await run_economy(
            self.db,
            lambda con: _eco_props.get_or_create_miner_rig(con, str(guild_id), str(user_id)),
            write=True,
        )

    async def upgrade_miner_rig(
        self, guild_id: str | int, user_id: str | int, cost: int, new_tier: int
    ) -> dict:
        return await run_economy(
            self.db,
            lambda con: _eco_props.upgrade_miner_rig(con, str(guild_id), str(user_id), cost, new_tier),
            write=True,
        )

    async def claim_mining_rewards(self, guild_id: str | int, user_id: str | int) -> dict:
        return await run_economy(
            self.db,
            lambda con: _eco_props.claim_mining_rewards(con, str(guild_id), str(user_id)),
            write=True,
        )

    async def get_asset_prices(self) -> list[dict]:
        return await run_economy(self.db, _eco_trading.get_all_asset_prices, write=False)

    async def get_asset_price(self, asset_id: str) -> Optional[dict]:
        return await run_economy(
            self.db,
            lambda con: _eco_trading.get_asset_by_id(con, asset_id),
            write=False,
        )

    async def update_asset_price(
        self,
        asset_id: str,
        new_price: float,
        high_24h: Optional[float] = None,
        low_24h: Optional[float] = None,
    ) -> None:
        await run_economy(
            self.db,
            lambda con: _eco_trading.update_asset_price_spot(con, asset_id, new_price, high_24h, low_24h),
            write=True,
        )

    async def get_user_portfolio(self, guild_id: str | int, user_id: str | int) -> list[dict]:
        return await run_economy(
            self.db,
            lambda con: _eco_trading.get_portfolio_detailed(con, str(guild_id), str(user_id)),
            write=False,
        )

    async def buy_asset(
        self, guild_id: str | int, user_id: str | int, asset_id: str, amount: float
    ) -> dict:
        return await run_economy(
            self.db,
            lambda con: _eco_trading.buy_asset_spot(con, str(guild_id), str(user_id), asset_id, amount),
            write=True,
        )

    async def sell_asset(
        self, guild_id: str | int, user_id: str | int, asset_id: str, amount: float
    ) -> dict:
        return await run_economy(
            self.db,
            lambda con: _eco_trading.sell_asset_spot(con, str(guild_id), str(user_id), asset_id, amount),
            write=True,
        )


class SyncEconomyDB:
    """Synchronous data access compatibility wrapper delegating to `utils.economy.*`."""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or resolve_db_target()

    def get_connection(self) -> sqlite3.Connection:
        return open_economy_connection(self.db_path)

    def get_balance(self, conn: sqlite3.Connection, guild_id: int | str, user_id: int | str) -> dict:
        return _eco_ledger.get_balance(conn, str(guild_id), str(user_id))

    def modify_balance(
        self,
        conn: sqlite3.Connection,
        guild_id: int | str,
        user_id: int | str,
        cash_delta: int = 0,
        bank_delta: int = 0,
        source: str = "dashboard_admin",
    ) -> dict:
        """Ajuste hecho por un administrador: quitar de más deja a cero, nunca en números rojos."""
        before = _eco_ledger.get_balance(conn, str(guild_id), str(user_id))
        return _eco_ledger.modify_balance(
            conn,
            str(guild_id),
            str(user_id),
            cash_delta=max(cash_delta, -max(0, before["wallet"])),
            bank_delta=max(bank_delta, -max(0, before["bank"])),
            source=source,
            allow_negative=True,
            check_jail=False,
        )

    def get_inventory(self, conn: sqlite3.Connection, guild_id: int | str, user_id: int | str) -> dict[str, int]:
        return _eco_store.get_inventory_map(conn, str(guild_id), str(user_id))

    def get_gang(self, conn: sqlite3.Connection, guild_id: int | str, user_id: int | str) -> Optional[dict]:
        return _eco_gangs.get_user_gang_profile(conn, str(guild_id), str(user_id))

    def get_leaderboard(
        self, conn: sqlite3.Connection, guild_id: int | str, kind: str = "total", limit: int = 10, offset: int = 0
    ) -> list[dict]:
        sort_by = "net" if kind == "total" else kind
        return _eco_ledger.get_leaderboard(conn, str(guild_id), sort_by=sort_by, limit=limit)

    def get_shop_catalog(
        self, conn: sqlite3.Connection, guild_id: int | str, include_hidden: bool = False
    ) -> list[dict]:
        return _eco_store.get_shop_catalog_merged(conn, str(guild_id), include_hidden=include_hidden)

    def get_reaction_roles(self, conn: sqlite3.Connection, guild_id: int | str) -> list[dict]:
        return get_reaction_roles_sync(conn, guild_id)

    def create_reaction_role(
        self, conn: sqlite3.Connection, guild_id: int, channel_id: int, message_id: int, emoji: str, role_id: int
    ) -> int:
        return create_reaction_role_sync(conn, guild_id, channel_id, message_id, emoji, role_id)

    def delete_reaction_role(self, conn: sqlite3.Connection, guild_id: int, rr_id: int) -> bool:
        return delete_reaction_role_sync(conn, guild_id, rr_id)

    def get_giveaways(
        self, conn: sqlite3.Connection, guild_id: int | str, limit: int = 50, offset: int = 0
    ) -> list[dict]:
        return get_giveaways_sync(conn, guild_id, limit=limit, offset=offset)

    def create_giveaway(
        self, conn: sqlite3.Connection, guild_id: int, channel_id: int, message_id: int,
        prize: str, winners_count: int, end_time: str, host_id: int = 0, requirements: str = "{}"
    ) -> int:
        return create_giveaway_sync(
            conn, guild_id, channel_id, message_id, prize, winners_count, end_time,
            host_id=host_id, requirements=requirements,
        )

    def end_giveaway(self, conn: sqlite3.Connection, giveaway_id: int) -> bool:
        return end_giveaway_sync(conn, giveaway_id)


sync_economy_db = SyncEconomyDB()
_default_economy_db: Optional[EconomyDB] = None


def get_default_economy_db() -> EconomyDB:
    global _default_economy_db
    if _default_economy_db is None:
        from utils.database import Database
        _default_economy_db = EconomyDB(Database())
    return _default_economy_db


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
