"""Bet settlement for the minigames Nexo runs and Dabot does not.

Connect Four and tres en raya take both stakes up front. The pot is paid once.
Hangman pays its reward once per game id.
"""

from __future__ import annotations

import sqlite3
import time

from utils.nexo_ledger import add_wallet, deduct_funds


class MinigameError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _mark(con: sqlite3.Connection, game_id: str, kind: str) -> None:
    cur = con.execute(
        "INSERT OR IGNORE INTO nexo_minigame_settlements (game_id, kind, settled_at) VALUES (?, ?, ?)",
        (game_id, kind, int(time.time() * 1000)),
    )
    if cur.rowcount != 1:
        raise MinigameError("Esa partida ya está liquidada.")


def open_bet(con: sqlite3.Connection, guild_id: str, game_id: str, user_a: str, user_b: str, bet: int) -> None:
    if bet < 1:
        raise MinigameError("La apuesta mínima es 1.")
    if str(user_a) == str(user_b):
        raise MinigameError("Hacen falta dos jugadores.")
    con.execute("BEGIN IMMEDIATE")
    try:
        _mark(con, game_id, "open")
        if not deduct_funds(con, guild_id, user_a, bet, f"Apuesta {game_id}"):
            raise MinigameError("El primer jugador no tiene saldo.")
        if not deduct_funds(con, guild_id, user_b, bet, f"Apuesta {game_id}"):
            raise MinigameError("El segundo jugador no tiene saldo.")
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise


def settle_bet(
    con: sqlite3.Connection,
    guild_id: str,
    game_id: str,
    user_a: str,
    user_b: str,
    bet: int,
    winner: str | None,
) -> dict:
    con.execute("BEGIN IMMEDIATE")
    try:
        _mark(con, f"{game_id}:settle", "settle")
        if winner is None:
            add_wallet(con, guild_id, user_a, bet, f"Empate {game_id}", stats=False)
            add_wallet(con, guild_id, user_b, bet, f"Empate {game_id}", stats=False)
        elif str(winner) not in {str(user_a), str(user_b)}:
            raise MinigameError("El ganador no jugaba esta partida.")
        else:
            add_wallet(con, guild_id, winner, bet * 2, f"Premio {game_id}", stats=False)
        con.execute("COMMIT")
        return {"winner": winner, "pot": bet * 2}
    except Exception:
        con.execute("ROLLBACK")
        raise


class ConnectFour:
    """7x6 board. A finished game can be settled only by the bet helper."""

    def __init__(self) -> None:
        self.grid = [[0 for _ in range(7)] for _ in range(6)]
        self.turn = 1
        self.winner_id: int | None = None
        self.draw = False

    def drop(self, column: int) -> None:
        if self.winner_id or self.draw:
            raise MinigameError("La partida ya terminó.")
        if column < 0 or column > 6:
            raise MinigameError("Columna inválida.")
        for row in range(5, -1, -1):
            if self.grid[row][column] == 0:
                self.grid[row][column] = self.turn
                if self._wins(row, column):
                    self.winner_id = self.turn
                elif all(self.grid[0][col] for col in range(7)):
                    self.draw = True
                else:
                    self.turn = 2 if self.turn == 1 else 1
                return
        raise MinigameError("Esa columna está llena.")

    def _wins(self, row: int, column: int) -> bool:
        player = self.grid[row][column]
        directions = ((1, 0), (0, 1), (1, 1), (1, -1))
        for dx, dy in directions:
            count = 1
            for sign in (1, -1):
                x, y = row + dx * sign, column + dy * sign
                while 0 <= x < 6 and 0 <= y < 7 and self.grid[x][y] == player:
                    count += 1
                    x += dx * sign
                    y += dy * sign
            if count >= 4:
                return True
        return False

    def render(self) -> str:
        marks = {0: "·", 1: "X", 2: "O"}
        return "\n".join("".join(marks[cell] for cell in row) for row in self.grid)


def pay_hangman(con: sqlite3.Connection, guild_id: str, game_id: str, user_id: str, reward: int) -> None:
    if reward < 1:
        raise MinigameError("El premio no es válido.")
    con.execute("BEGIN IMMEDIATE")
    try:
        _mark(con, game_id, "hangman")
        add_wallet(con, guild_id, user_id, reward, f"Ahorcado {game_id}")
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
