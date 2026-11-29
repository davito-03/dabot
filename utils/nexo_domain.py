"""Two economic domains share one SQLite file and never share a balance.

Nexocoin lives in the Nexo tables (`economy`, `economy_transactions`, portfolios,
properties, gangs, pets). Dabot's older wallet lives in `users` and
`guild_economy`. Rows are also isolated by `guild_id`. A Nexo command refuses
any guild other than the official community and the small historical guild
already stored in Nexo's database, unless a test sets NEXO_ECONOMY_OPEN=1.
"""

from __future__ import annotations

import os

from utils.nexo_scope import OFFICIAL_GUILD_ID

NEXOCOIN_GUILDS = {
    str(OFFICIAL_GUILD_ID),
    "1545491305763971213",
}

NEXOCOIN_TABLES = frozenset({
    "economy",
    "economy_transactions",
    "user_portfolio",
    "properties",
    "loans",
    "gangs",
    "gang_members",
    "user_pets",
    "trading_orders",
    "trading_futures_positions",
})

DABOT_LEGACY_TABLES = frozenset({
    "users",
    "guild_economy",
    "guild_inventory",
    "guild_shop",
})


class DomainError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def require_nexocoin_guild(guild_id: str) -> str:
    guild = str(guild_id)
    if os.environ.get("NEXO_ECONOMY_OPEN") == "1":
        return guild
    if guild not in NEXOCOIN_GUILDS:
        raise DomainError("Los nexocoins solo existen en la comunidad Nexo.")
    return guild


def domains_are_separate() -> bool:
    return NEXOCOIN_TABLES.isdisjoint(DABOT_LEGACY_TABLES)
