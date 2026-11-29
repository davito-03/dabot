"""In-memory casino tables.

Nexo refunds open roulette, race, balloon, jackpot and russian bets on
SIGTERM, before the Discord client is destroyed. A second call in the same
process finds the tables already cleared and refunds nothing.
"""

from __future__ import annotations

import sqlite3

from utils.nexo_ledger import add_wallet


class CasinoFloor:
    def __init__(self) -> None:
        self.bets: dict[str, list[tuple[str, str, int]]] = {}
        self.closed = False

    def open_table(self, table_id: str) -> None:
        if self.closed:
            raise RuntimeError("El suelo ya cerró.")
        self.bets.setdefault(table_id, [])

    def place(self, table_id: str, guild_id: str, user_id: str, amount: int, con: sqlite3.Connection) -> None:
        if table_id not in self.bets or self.closed:
            raise RuntimeError("La mesa no acepta apuestas.")
        con.execute("BEGIN IMMEDIATE")
        try:
            ok = add_wallet(con, guild_id, user_id, -amount, f"Apuesta mesa {table_id}")
            if ok == 0 and amount > 0:
                # add_wallet clamps at zero and returns the applied delta.
                raise RuntimeError("Saldo insuficiente.")
            if ok != -amount:
                raise RuntimeError("Saldo insuficiente.")
            self.bets[table_id].append((str(guild_id), str(user_id), int(amount)))
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise

    def refund_open_tables(self, con: sqlite3.Connection) -> int:
        if self.closed:
            return 0
        con.execute("BEGIN IMMEDIATE")
        try:
            refunded = 0
            for table_id, bets in list(self.bets.items()):
                for guild_id, user_id, amount in bets:
                    add_wallet(con, guild_id, user_id, amount, f"Reembolso mesa {table_id}", stats=False)
                    refunded += amount
            self.bets.clear()
            self.closed = True
            con.execute("COMMIT")
            return refunded
        except Exception:
            con.execute("ROLLBACK")
            raise
