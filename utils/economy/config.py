"""utils/economy/config.py - Multi-community guild configuration and currency formatting."""

from __future__ import annotations

import collections
import os
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass
from typing import Any, Optional

from utils.economy.errors import (
    EconomyDisabledError,
    GuildContextRequiredError,
)

DEFAULT_CURRENCY_NAME = "langostitas"
DEFAULT_CURRENCY_SINGULAR = "langostita"
DEFAULT_CURRENCY_SYMBOL = "🦞"


def resolve_db_path() -> str:
    """Find the SQLite database file across local, container, and test environments."""
    env_path = os.environ.get("DATABASE_PATH")
    if env_path and os.path.exists(env_path):
        return env_path
    for candidate in (
        "/app/data/dabot.db",
        "/opt/dabot/data/dabot.db",
        "data/dabot.db",
        "dabot.db",
    ):
        if os.path.exists(candidate):
            return candidate
    return env_path or "dabot.db"


def validate_guild_context(guild_id: Any) -> str:
    """
    Validate that an operation is executing inside a valid guild context.
    Raises GuildContextRequiredError if guild_id is missing, zero, or empty.
    """
    if guild_id is None:
        raise GuildContextRequiredError()
    gid_str = str(guild_id).strip()
    if not gid_str or gid_str in ("0", "None", "false", "null", "undefined"):
        raise GuildContextRequiredError()
    return gid_str


def begin_immediate(con: sqlite3.Connection) -> None:
    """Safely start an immediate transaction if not already in transaction."""
    if not getattr(con, "in_transaction", False):
        try:
            if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            pass



@dataclass
class GuildEconomyConfig:
    guild_id: str
    enabled: bool = True
    currency_name: str = DEFAULT_CURRENCY_NAME
    currency_singular: str = DEFAULT_CURRENCY_SINGULAR
    currency_symbol: str = DEFAULT_CURRENCY_SYMBOL
    daily_reward: int = 250
    daily_streak_bonus: int = 25
    weekly_reward: int = 1500
    work_min: int = 50
    work_max: int = 150
    work_cooldown: int = 3600
    crime_min: int = 150
    crime_max: int = 400
    crime_cooldown: int = 7200
    rob_cooldown: int = 14400
    rob_min_target_balance: int = 200
    rob_max_percent: float = 0.25
    market_tax_rate: float = 0.05
    transfer_tax_rate: float = 0.0
    bank_initial_capacity: int = 50000
    max_casino_bet: int = 500000
    created_at: int = 0
    updated_at: int = 0

    def format_amount(self, amount: int, show_symbol: bool = True, show_name: bool = True) -> str:
        """Format an amount using this guild's currency rules."""
        abs_val = abs(int(amount))
        name = self.currency_singular if abs_val == 1 else self.currency_name
        parts = []
        if amount < 0:
            formatted_num = f"-{abs_val:,}"
        else:
            formatted_num = f"{abs_val:,}"
        parts.append(formatted_num)
        if show_symbol and self.currency_symbol:
            parts.append(self.currency_symbol)
        if show_name and name:
            parts.append(name)
        return " ".join(parts)

    def format_n(self, amount: int | float) -> str:
        """Format an amount with emoji, bold number, and dynamic currency name (e.g. '🦞 **1,000** langostitas')."""
        abs_val = abs(int(amount))
        name = self.currency_singular if abs_val == 1 else self.currency_name
        sign = "-" if amount < 0 else ""
        return f"{self.currency_symbol} **{sign}{abs_val:,}** {name}".strip()

    def get_name(self, amount: int | float = 2) -> str:
        """Return dynamic singular/plural currency name."""
        return self.currency_singular if abs(int(amount)) == 1 else self.currency_name


class _ConfigCache:
    """Thread-safe bounded in-memory cache for guild configs."""

    def __init__(self, ttl: float = 60.0, max_size: int = 1000):
        self.ttl = ttl
        self.max_size = max_size
        self._lock = threading.Lock()
        self._entries: collections.OrderedDict[str, tuple[GuildEconomyConfig, float]] = collections.OrderedDict()

    def get(self, guild_id: str) -> Optional[GuildEconomyConfig]:
        now = time.monotonic()
        with self._lock:
            if guild_id in self._entries:
                cfg, exp = self._entries[guild_id]
                if exp > now:
                    self._entries.move_to_end(guild_id)
                    return cfg
                del self._entries[guild_id]
        return None

    def set(self, guild_id: str, cfg: GuildEconomyConfig) -> None:
        now = time.monotonic()
        with self._lock:
            if len(self._entries) >= self.max_size:
                self._entries.popitem(last=False)
            self._entries[guild_id] = (cfg, now + self.ttl)

    def invalidate(self, guild_id: str) -> None:
        with self._lock:
            self._entries.pop(guild_id, None)


_CACHE = _ConfigCache()


def get_guild_config(con: Optional[sqlite3.Connection | Any] = None, guild_id: Any = None) -> GuildEconomyConfig:
    """
    Load the economy configuration for a guild. If not set, return defaults
    and automatically provision record.
    Supports both:
      get_guild_config(con, guild_id)
      get_guild_config(guild_id)
      get_guild_config(guild_id=gid)
    """
    if guild_id is None and con is not None and not isinstance(con, sqlite3.Connection):
        guild_id = con
        con = None

    gid = validate_guild_context(guild_id)
    cached = _CACHE.get(gid)
    if cached is not None:
        return cached

    if con is None:
        db_p = resolve_db_path()
        try:
            with sqlite3.connect(db_p, timeout=10.0) as local_con:
                return get_guild_config(local_con, gid)
        except Exception:
            fallback = GuildEconomyConfig(guild_id=gid)
            _CACHE.set(gid, fallback)
            return fallback

    con.row_factory = sqlite3.Row
    row = con.execute(
        """
        SELECT guild_id, enabled, currency_name, currency_singular, currency_symbol,
               daily_reward, daily_streak_bonus, weekly_reward, work_min, work_max,
               work_cooldown, crime_min, crime_max, crime_cooldown, rob_cooldown,
               rob_min_target_balance, rob_max_percent, market_tax_rate, transfer_tax_rate,
               bank_initial_capacity, created_at, updated_at
        FROM economy_configs
        WHERE guild_id = ?
        """,
        (gid,),
    ).fetchone()

    now_ms = int(time.time() * 1000)
    if row is None:
        default_cfg = GuildEconomyConfig(
            guild_id=gid,
            created_at=now_ms,
            updated_at=now_ms,
        )
        con.execute(
            """
            INSERT OR IGNORE INTO economy_configs (
                guild_id, enabled, currency_name, currency_singular, currency_symbol,
                daily_reward, daily_streak_bonus, weekly_reward, work_min, work_max,
                work_cooldown, crime_min, crime_max, crime_cooldown, rob_cooldown,
                rob_min_target_balance, rob_max_percent, market_tax_rate, transfer_tax_rate,
                bank_initial_capacity, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                gid,
                1 if default_cfg.enabled else 0,
                default_cfg.currency_name,
                default_cfg.currency_singular,
                default_cfg.currency_symbol,
                default_cfg.daily_reward,
                default_cfg.daily_streak_bonus,
                default_cfg.weekly_reward,
                default_cfg.work_min,
                default_cfg.work_max,
                default_cfg.work_cooldown,
                default_cfg.crime_min,
                default_cfg.crime_max,
                default_cfg.crime_cooldown,
                default_cfg.rob_cooldown,
                default_cfg.rob_min_target_balance,
                default_cfg.rob_max_percent,
                default_cfg.market_tax_rate,
                default_cfg.transfer_tax_rate,
                default_cfg.bank_initial_capacity,
                now_ms,
                now_ms,
            ),
        )
        con.commit()
        _CACHE.set(gid, default_cfg)
        return default_cfg

    cfg = GuildEconomyConfig(
        guild_id=row["guild_id"],
        enabled=bool(row["enabled"]),
        currency_name=row["currency_name"] or DEFAULT_CURRENCY_NAME,
        currency_singular=row["currency_singular"] or DEFAULT_CURRENCY_SINGULAR,
        currency_symbol=row["currency_symbol"] if row["currency_symbol"] is not None else DEFAULT_CURRENCY_SYMBOL,
        daily_reward=row["daily_reward"],
        daily_streak_bonus=row["daily_streak_bonus"],
        weekly_reward=row["weekly_reward"],
        work_min=row["work_min"],
        work_max=row["work_max"],
        work_cooldown=row["work_cooldown"],
        crime_min=row["crime_min"],
        crime_max=row["crime_max"],
        crime_cooldown=row["crime_cooldown"],
        rob_cooldown=row["rob_cooldown"],
        rob_min_target_balance=row["rob_min_target_balance"],
        rob_max_percent=float(row["rob_max_percent"]),
        market_tax_rate=float(row["market_tax_rate"]),
        transfer_tax_rate=float(row["transfer_tax_rate"]),
        bank_initial_capacity=row["bank_initial_capacity"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )
    _CACHE.set(gid, cfg)
    return cfg


def update_guild_config(
    con: sqlite3.Connection,
    guild_id: Any,
    **updates: Any,
) -> GuildEconomyConfig:
    """Update settings for a guild and invalidate cache."""
    gid = validate_guild_context(guild_id)
    now_ms = int(time.time() * 1000)

    # Ensure baseline row exists
    current = get_guild_config(con, gid)

    valid_fields = set(asdict(current).keys()) - {"guild_id", "created_at"}
    filtered_updates = {k: v for k, v in updates.items() if k in valid_fields}

    if not filtered_updates:
        return current

    filtered_updates["updated_at"] = now_ms

    set_clauses = []
    params = []
    for k, v in filtered_updates.items():
        set_clauses.append(f"{k} = ?")
        if isinstance(v, bool):
            params.append(1 if v else 0)
        else:
            params.append(v)

    params.append(gid)
    con.execute(
        f"UPDATE economy_configs SET {', '.join(set_clauses)} WHERE guild_id = ?",
        params,
    )
    con.commit()
    _CACHE.invalidate(gid)
    return get_guild_config(con, gid)


def require_economy_enabled(con: sqlite3.Connection, guild_id: Any) -> GuildEconomyConfig:
    """Ensure economy is enabled in guild, raising EconomyDisabledError if not."""
    cfg = get_guild_config(con, guild_id)
    if not cfg.enabled:
        raise EconomyDisabledError()
    return cfg


def format_currency(
    amount: int,
    config: Optional[GuildEconomyConfig] = None,
    con: Optional[sqlite3.Connection] = None,
    guild_id: Any = None,
) -> str:
    """
    Format currency amount using guild's configured name and symbol.
    Defaults to 'langostitas' and '🦞'.
    """
    if config is not None:
        return config.format_amount(amount)
    if guild_id is not None:
        try:
            cfg = get_guild_config(con, guild_id)
            return cfg.format_amount(amount)
        except Exception:
            pass
    fallback = GuildEconomyConfig(guild_id="fallback")
    return fallback.format_amount(amount)


def get_currency_name(guild_id: Any, con: Optional[sqlite3.Connection] = None, amount: int | float = 2) -> str:
    """Get the guild's configured currency name (plural or singular)."""
    try:
        cfg = get_guild_config(con, guild_id)
        return cfg.get_name(amount)
    except Exception:
        return DEFAULT_CURRENCY_NAME if abs(int(amount)) != 1 else DEFAULT_CURRENCY_SINGULAR


def get_currency_singular(guild_id: Any, con: Optional[sqlite3.Connection] = None) -> str:
    """Get the guild's configured currency singular name."""
    try:
        cfg = get_guild_config(con, guild_id)
        return cfg.currency_singular
    except Exception:
        return DEFAULT_CURRENCY_SINGULAR


def get_currency_symbol(guild_id: Any, con: Optional[sqlite3.Connection] = None) -> str:
    """Get the guild's configured currency symbol/emoji."""
    try:
        cfg = get_guild_config(con, guild_id)
        return cfg.currency_symbol
    except Exception:
        return DEFAULT_CURRENCY_SYMBOL


def format_coin(amount: int | float, guild_id: Any = None, config: Optional[GuildEconomyConfig] = None) -> str:
    """Format coins dynamically as '{symbol} **{amount}** {name}' for a guild."""
    if config:
        return config.format_n(amount)
    if guild_id:
        try:
            cfg = get_guild_config(guild_id=guild_id)
            return cfg.format_n(amount)
        except Exception:
            pass
    fallback = GuildEconomyConfig(guild_id=str(guild_id or "default"))
    return fallback.format_n(amount)


get_guild_economy_config = get_guild_config
set_guild_economy_config = update_guild_config

