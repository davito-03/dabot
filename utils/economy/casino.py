"""utils/economy/casino.py - State-machine persistent wagering & casino engine for Dabot.

Provides atomic, multi-community gambling features:
- Coinflip & Dice Duels (with escrow)
- Multi-bet European Roulette (numbers 0-36, red/black, even/odd, dozens)
- Interactive Blackjack (state-machine with Hit, Stand, Double Down, Dealer AI, 3:2 Blackjack)
- Progressive Guild Jackpot (funded by house edge, winnable on rare events)
- Crash recovery & automatic refunds for interrupted/expired wagering tables
"""

from __future__ import annotations

import json
import logging
import random
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple

from utils.economy.config import get_guild_config, require_economy_enabled, validate_guild_context
from utils.economy.errors import (
    EconomyError,
    InsufficientFundsError,
    LimitExceededError,
)
from utils.economy.ledger import get_balance, modify_balance

logger = logging.getLogger("dabot.economy.casino")

SUITS = ["♠", "♥", "♦", "♣"]
RANKS = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"]


def _create_deck() -> List[str]:
    deck = [f"{rank}{suit}" for suit in SUITS for rank in RANKS]
    random.shuffle(deck)
    return deck


def calculate_hand_value(hand: List[str]) -> Tuple[int, bool]:
    """Calculate Blackjack hand value and whether it is a soft hand (contains usable Ace)."""
    value = 0
    aces = 0

    for card in hand:
        rank = card[:-1]
        if rank in ["J", "Q", "K"]:
            value += 10
        elif rank == "A":
            aces += 1
            value += 11
        else:
            value += int(rank)

    while value > 21 and aces > 0:
        value -= 10
        aces -= 1

    is_soft = aces > 0
    return value, is_soft


# -----------------------------------------------------------------------------
# Progressive Guild Jackpot Helpers
# -----------------------------------------------------------------------------

def get_or_init_jackpot(con: sqlite3.Connection, guild_id: str) -> int:
    """Fetch current progressive jackpot pool for the guild, initializing if missing."""
    validate_guild_context(guild_id)
    cur = con.execute("SELECT pool FROM casino_jackpot WHERE guild_id = ?", (guild_id,))
    row = cur.fetchone()
    if row:
        return int(row[0])
    
    now = int(time.time())
    initial_pool = 10000
    con.execute(
        "INSERT OR IGNORE INTO casino_jackpot (guild_id, pool, updated_at) VALUES (?, ?, ?)",
        (guild_id, initial_pool, now)
    )
    con.commit()
    return initial_pool


def contribute_to_jackpot(con: sqlite3.Connection, guild_id: str, amount: int) -> None:
    """Add funds to guild jackpot pool from house edge losses."""
    if amount <= 0:
        return
    get_or_init_jackpot(con, guild_id)
    now = int(time.time())
    con.execute(
        """
        UPDATE casino_jackpot
        SET pool = pool + ?, updated_at = ?
        WHERE guild_id = ?
        """,
        (amount, now, guild_id)
    )


# -----------------------------------------------------------------------------
# Coinflip (Individual)
# -----------------------------------------------------------------------------

def play_coinflip(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    choice: str,  # 'cara' or 'cruz'
    bet_amount: int
) -> Dict[str, Any]:
    """Single-player atomic coinflip.
    
    50% win chance. Payout 2x on win.
    House edge (10% of lost bet) contributes to guild jackpot.
    """
    validate_guild_context(guild_id)
    choice = choice.lower().strip()
    if choice not in ["cara", "cruz"]:
        raise EconomyError("La elección debe ser 'cara' o 'cruz'.")

    cfg = require_economy_enabled(con, guild_id)
    if bet_amount < 1:
        raise EconomyError("La apuesta mínima es de 1.")
    if bet_amount > cfg.max_casino_bet:
        raise LimitExceededError(f"La apuesta máxima permitida en este servidor es de {cfg.max_casino_bet}.")

    bal = get_balance(con, guild_id, user_id)
    if bal["wallet"] < bet_amount:
        raise InsufficientFundsError(required=bet_amount, available=bal["wallet"], currency=cfg.currency_name)

    # Deduct bet atomically
    modify_balance(
        con, guild_id, user_id,
        cash_delta=-bet_amount,
        source="casino_bet",
        reference_id="coinflip"
    )

    outcome = random.choice(["cara", "cruz"])
    won = (outcome == choice)
    payout = bet_amount * 2 if won else 0
    net_profit = bet_amount if won else -bet_amount

    jackpot_won = False
    jackpot_amount = 0

    if won:
        modify_balance(
            con, guild_id, user_id,
            cash_delta=payout,
            source="casino_win",
            reference_id="coinflip"
        )
    else:
        jackpot_contrib = max(1, int(bet_amount * 0.05))
        contribute_to_jackpot(con, guild_id, jackpot_contrib)

    con.commit()

    return {
        "choice": choice,
        "outcome": outcome,
        "won": won,
        "bet": bet_amount,
        "payout": payout,
        "net_profit": net_profit,
        "jackpot_won": jackpot_won,
        "jackpot_amount": jackpot_amount
    }


# -----------------------------------------------------------------------------
# Roulette (European 0-36)
# -----------------------------------------------------------------------------

RED_NUMBERS = {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}
BLACK_NUMBERS = {2, 4, 6, 8, 10, 11, 13, 15, 17, 20, 22, 24, 26, 28, 29, 31, 33, 35}

def play_roulette(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    bet_type: str,
    bet_amount: int
) -> Dict[str, Any]:
    """Atomic European Roulette (numbers 0 to 36)."""
    validate_guild_context(guild_id)
    bet_type = str(bet_type).lower().strip()
    cfg = require_economy_enabled(con, guild_id)

    if bet_amount < 1:
        raise EconomyError("La apuesta mínima es de 1.")
    if bet_amount > cfg.max_casino_bet:
        raise LimitExceededError(f"La apuesta máxima permitida en este servidor es de {cfg.max_casino_bet}.")

    is_number = False
    target_number = -1
    multiplier = 0

    if bet_type in ["rojo", "red"]:
        multiplier = 2
    elif bet_type in ["negro", "black"]:
        multiplier = 2
    elif bet_type in ["par", "even"]:
        multiplier = 2
    elif bet_type in ["impar", "odd"]:
        multiplier = 2
    elif bet_type in ["1-12", "docena1"]:
        multiplier = 3
    elif bet_type in ["13-24", "docena2"]:
        multiplier = 3
    elif bet_type in ["25-36", "docena3"]:
        multiplier = 3
    elif bet_type.isdigit() and 0 <= int(bet_type) <= 36:
        is_number = True
        target_number = int(bet_type)
        multiplier = 36
    else:
        raise EconomyError(
            "Tipo de apuesta no válido. Usa: 'rojo', 'negro', 'par', 'impar', '1-12', '13-24', '25-36' o un número entre 0 y 36."
        )

    bal = get_balance(con, guild_id, user_id)
    if bal["wallet"] < bet_amount:
        raise InsufficientFundsError(required=bet_amount, available=bal["wallet"], currency=cfg.currency_name)

    # Deduct bet
    modify_balance(
        con, guild_id, user_id,
        cash_delta=-bet_amount,
        source="casino_bet",
        reference_id=f"roulette_{bet_type}"
    )

    winning_number = random.randint(0, 36)
    if winning_number == 0:
        color = "verde"
    elif winning_number in RED_NUMBERS:
        color = "rojo"
    else:
        color = "negro"

    won = False
    if is_number:
        won = (winning_number == target_number)
    elif bet_type in ["rojo", "red"] and color == "rojo":
        won = True
    elif bet_type in ["negro", "black"] and color == "negro":
        won = True
    elif bet_type in ["par", "even"] and winning_number != 0 and winning_number % 2 == 0:
        won = True
    elif bet_type in ["impar", "odd"] and winning_number != 0 and winning_number % 2 != 0:
        won = True
    elif bet_type in ["1-12", "docena1"] and 1 <= winning_number <= 12:
        won = True
    elif bet_type in ["13-24", "docena2"] and 13 <= winning_number <= 24:
        won = True
    elif bet_type in ["25-36", "docena3"] and 25 <= winning_number <= 36:
        won = True

    payout = bet_amount * multiplier if won else 0
    net_profit = payout - bet_amount

    jackpot_pool = get_or_init_jackpot(con, guild_id)
    jackpot_won = False
    jackpot_payout = 0

    if is_number and won and target_number in [0, 7] and random.random() < 0.10 and jackpot_pool > 5000:
        jackpot_won = True
        jackpot_payout = jackpot_pool
        con.execute(
            "UPDATE casino_jackpot SET pool = 5000, last_winner_id = ?, last_win_amount = ?, updated_at = ? WHERE guild_id = ?",
            (user_id, jackpot_payout, int(time.time()), guild_id)
        )

    if won:
        total_credit = payout + jackpot_payout
        modify_balance(
            con, guild_id, user_id,
            cash_delta=total_credit,
            source="casino_win",
            reference_id=f"roulette_{winning_number}"
        )
    else:
        jackpot_contrib = max(1, int(bet_amount * 0.05))
        contribute_to_jackpot(con, guild_id, jackpot_contrib)

    con.commit()

    return {
        "bet_type": bet_type,
        "bet_amount": bet_amount,
        "winning_number": winning_number,
        "color": color,
        "won": won,
        "payout": payout,
        "net_profit": net_profit,
        "jackpot_won": jackpot_won,
        "jackpot_payout": jackpot_payout
    }


# -----------------------------------------------------------------------------
# Blackjack (State-Machine Interactive Engine)
# -----------------------------------------------------------------------------

def start_blackjack_game(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    bet_amount: int
) -> Dict[str, Any]:
    """Start an interactive Blackjack session."""
    validate_guild_context(guild_id)
    cfg = require_economy_enabled(con, guild_id)

    if bet_amount < 1:
        raise EconomyError("La apuesta mínima es de 1.")
    if bet_amount > cfg.max_casino_bet:
        raise LimitExceededError(f"La apuesta máxima permitida en este servidor es de {cfg.max_casino_bet}.")

    cur = con.execute(
        """
        SELECT id FROM casino_active_tables
        WHERE guild_id = ? AND host_id = ? AND game_type = 'blackjack' AND state = 'in_progress'
        """,
        (guild_id, user_id)
    )
    existing = cur.fetchone()
    if existing:
        raise EconomyError(f"Ya tienes una partida de Blackjack activa (Mesa #{existing[0]}). Termínala antes de abrir otra.")

    bal = get_balance(con, guild_id, user_id)
    if bal["wallet"] < bet_amount:
        raise InsufficientFundsError(required=bet_amount, available=bal["wallet"], currency=cfg.currency_name)

    modify_balance(
        con, guild_id, user_id,
        cash_delta=-bet_amount,
        source="casino_bet",
        reference_id="blackjack_deal"
    )

    deck = _create_deck()
    player_hand = [deck.pop(), deck.pop()]
    dealer_hand = [deck.pop(), deck.pop()]

    p_val, _ = calculate_hand_value(player_hand)
    d_val, _ = calculate_hand_value(dealer_hand)

    is_natural_blackjack = (p_val == 21)
    dealer_natural = (d_val == 21)

    now = int(time.time())
    expires_at = now + 300

    game_data = {
        "deck": deck,
        "player_hand": player_hand,
        "dealer_hand": dealer_hand,
        "can_double": True,
        "doubled": False
    }

    if is_natural_blackjack:
        if dealer_natural:
            state = "completed"
            result = "push"
            payout = bet_amount
            modify_balance(
                con, guild_id, user_id,
                cash_delta=payout,
                source="casino_refund",
                reference_id="blackjack_push"
            )
        else:
            state = "completed"
            result = "blackjack_win"
            payout = int(bet_amount * 2.5)
            modify_balance(
                con, guild_id, user_id,
                cash_delta=payout,
                source="casino_win",
                reference_id="blackjack_natural"
            )
    else:
        state = "in_progress"
        result = "in_progress"
        payout = 0

    cur_ins = con.execute(
        """
        INSERT INTO casino_active_tables
        (guild_id, game_type, host_id, bet_amount, state, game_data_json, expires_at, created_at)
        VALUES (?, 'blackjack', ?, ?, ?, ?, ?, ?)
        """,
        (guild_id, user_id, bet_amount, state, json.dumps(game_data), expires_at, now)
    )
    table_id = cur_ins.lastrowid
    con.commit()

    return {
        "table_id": table_id,
        "state": state,
        "result": result,
        "bet_amount": bet_amount,
        "player_hand": player_hand,
        "player_value": p_val,
        "dealer_visible": [dealer_hand[0], "🂠"] if state == "in_progress" else dealer_hand,
        "dealer_value": calculate_hand_value([dealer_hand[0]])[0] if state == "in_progress" else d_val,
        "payout": payout,
        "can_double": True if state == "in_progress" else False
    }


def action_blackjack(
    con: sqlite3.Connection,
    guild_id: str,
    user_id: str,
    table_id: int,
    action: str
) -> Dict[str, Any]:
    """Execute action on Blackjack table."""
    validate_guild_context(guild_id)
    cfg = require_economy_enabled(con, guild_id)
    action = action.lower().strip()
    if action not in ["hit", "stand", "double"]:
        raise EconomyError("Acción inválida. Opciones: 'hit', 'stand', 'double'.")

    cur = con.execute(
        """
        SELECT bet_amount, game_data_json, state, expires_at
        FROM casino_active_tables
        WHERE id = ? AND guild_id = ? AND host_id = ?
        """,
        (table_id, guild_id, user_id)
    )
    row = cur.fetchone()
    if not row:
        raise EconomyError("No se encontró la mesa de Blackjack indicada.")

    bet_amount, game_data_json, state, expires_at = row
    if state != "in_progress":
        raise EconomyError(f"Esta mesa ya ha finalizado con estado '{state}'.")

    now = int(time.time())
    if now > expires_at:
        modify_balance(
            con, guild_id, user_id,
            cash_delta=bet_amount,
            source="casino_refund",
            reference_id=f"blackjack_expired_{table_id}"
        )
        con.execute("UPDATE casino_active_tables SET state = 'refunded' WHERE id = ?", (table_id,))
        con.commit()
        raise EconomyError("La mesa de Blackjack expiró por inactividad. Tu apuesta ha sido reembolsada.")

    game_data = json.loads(game_data_json)
    deck: List[str] = game_data["deck"]
    player_hand: List[str] = game_data["player_hand"]
    dealer_hand: List[str] = game_data["dealer_hand"]

    result = "in_progress"
    payout = 0

    if action == "double":
        if not game_data.get("can_double", False):
            raise EconomyError("Solo puedes doblar en tu primera jugada.")
        bal = get_balance(con, guild_id, user_id)
        if bal["wallet"] < bet_amount:
            raise InsufficientFundsError(required=bet_amount, available=bal["wallet"], currency=cfg.currency_name)

        modify_balance(
            con, guild_id, user_id,
            cash_delta=-bet_amount,
            source="casino_bet",
            reference_id=f"blackjack_double_{table_id}"
        )
        bet_amount *= 2
        game_data["doubled"] = True
        player_hand.append(deck.pop())
        p_val, _ = calculate_hand_value(player_hand)
        action = "stand"

    elif action == "hit":
        game_data["can_double"] = False
        player_hand.append(deck.pop())
        p_val, _ = calculate_hand_value(player_hand)
        if p_val > 21:
            state = "completed"
            result = "bust"
            contribute_to_jackpot(con, guild_id, max(1, int(bet_amount * 0.05)))

    if action == "stand" and state != "completed":
        p_val, _ = calculate_hand_value(player_hand)
        if p_val > 21:
            state = "completed"
            result = "bust"
            contribute_to_jackpot(con, guild_id, max(1, int(bet_amount * 0.05)))
        else:
            d_val, _ = calculate_hand_value(dealer_hand)
            while d_val < 17:
                dealer_hand.append(deck.pop())
                d_val, _ = calculate_hand_value(dealer_hand)

            state = "completed"
            if d_val > 21:
                result = "dealer_bust"
                payout = bet_amount * 2
            elif p_val > d_val:
                result = "win"
                payout = bet_amount * 2
            elif p_val == d_val:
                result = "push"
                payout = bet_amount
            else:
                result = "loss"
                payout = 0
                contribute_to_jackpot(con, guild_id, max(1, int(bet_amount * 0.05)))

            if payout > 0:
                modify_balance(
                    con, guild_id, user_id,
                    cash_delta=payout,
                    source="casino_refund" if result == "push" else "casino_win",
                    reference_id=f"blackjack_res_{table_id}"
                )

    game_data["deck"] = deck
    game_data["player_hand"] = player_hand
    game_data["dealer_hand"] = dealer_hand
    game_data["can_double"] = False if action == "hit" else game_data.get("can_double", False)

    con.execute(
        """
        UPDATE casino_active_tables
        SET bet_amount = ?, state = ?, game_data_json = ?
        WHERE id = ?
        """,
        (bet_amount, state, json.dumps(game_data), table_id)
    )

    p_final_val, _ = calculate_hand_value(player_hand)
    d_final_val, _ = calculate_hand_value(dealer_hand)
    con.commit()

    return {
        "table_id": table_id,
        "state": state,
        "result": result,
        "bet_amount": bet_amount,
        "player_hand": player_hand,
        "player_value": p_final_val,
        "dealer_hand": dealer_hand if state == "completed" else [dealer_hand[0], "🂠"],
        "dealer_value": d_final_val if state == "completed" else calculate_hand_value([dealer_hand[0]])[0],
        "payout": payout,
        "can_double": game_data.get("can_double", False) if state == "in_progress" else False
    }


# -----------------------------------------------------------------------------
# PvP Wagering Duel (Coinflip / Dice)
# -----------------------------------------------------------------------------

def create_pvp_duel(
    con: sqlite3.Connection,
    guild_id: str,
    host_id: str,
    rival_id: str,
    game_type: str,
    bet_amount: int
) -> int:
    """Create a persistent challenge table between two users with escrow."""
    validate_guild_context(guild_id)
    if host_id == rival_id:
        raise EconomyError("No puedes retarte a ti mismo a un duelo.")

    cfg = require_economy_enabled(con, guild_id)
    if bet_amount < 1:
        raise EconomyError("La apuesta mínima es de 1.")
    if bet_amount > cfg.max_casino_bet:
        raise LimitExceededError(f"La apuesta máxima permitida es de {cfg.max_casino_bet}.")

    host_bal = get_balance(con, guild_id, host_id)
    if host_bal["wallet"] < bet_amount:
        raise InsufficientFundsError(required=bet_amount, available=host_bal["wallet"], currency=cfg.currency_name)

    modify_balance(
        con, guild_id, host_id,
        cash_delta=-bet_amount,
        source="casino_bet",
        reference_id=f"duel_escrow_{game_type}"
    )

    now = int(time.time())
    expires_at = now + 600
    game_data = {"status": "waiting_acceptance"}

    cur = con.execute(
        """
        INSERT INTO casino_active_tables
        (guild_id, game_type, host_id, rival_id, bet_amount, state, game_data_json, expires_at, created_at)
        VALUES (?, ?, ?, ?, ?, 'waiting_players', ?, ?, ?)
        """,
        (guild_id, game_type, host_id, rival_id, bet_amount, json.dumps(game_data), expires_at, now)
    )
    table_id = cur.lastrowid
    con.commit()
    return table_id


def accept_pvp_duel(
    con: sqlite3.Connection,
    guild_id: str,
    table_id: int,
    rival_id: str
) -> Dict[str, Any]:
    """Rival accepts the challenge; atomic resolution and escrow payout."""
    validate_guild_context(guild_id)
    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        cur = con.execute(
            """
            SELECT host_id, rival_id, game_type, bet_amount, state, expires_at
            FROM casino_active_tables
            WHERE id = ? AND guild_id = ?
            """,
            (table_id, guild_id)
        )
        row = cur.fetchone()
        if not row:
            raise EconomyError("El reto no existe.")

        host_id, target_rival, game_type, bet_amount, state, expires_at = row
        if state != "waiting_players":
            raise EconomyError("Este duelo ya ha sido aceptado o cancelado.")
        if target_rival and target_rival != rival_id:
            raise EconomyError("Este reto no está dirigido a ti.")

        now = int(time.time())
        if now > expires_at:
            modify_balance(
                con, guild_id, host_id,
                cash_delta=bet_amount,
                source="casino_refund",
                reference_id=f"duel_refund_{table_id}",
                auto_commit=False,
            )
            con.execute("UPDATE casino_active_tables SET state = 'refunded' WHERE id = ?", (table_id,))
            con.commit()
            raise EconomyError("El reto ha expirado y la apuesta del creador ha sido reembolsada.")

        cfg = require_economy_enabled(con, guild_id)
        rival_bal = get_balance(con, guild_id, rival_id)
        if rival_bal["wallet"] < bet_amount:
            raise InsufficientFundsError(required=bet_amount, available=rival_bal["wallet"], currency=cfg.currency_name)

        modify_balance(
            con, guild_id, rival_id,
            cash_delta=-bet_amount,
            source="casino_bet",
            reference_id=f"duel_accept_{table_id}",
            auto_commit=False,
        )

        total_pot = bet_amount * 2
        if game_type == "duel_coinflip":
            coin = random.choice(["cara", "cruz"])
            winner_id = host_id if coin == "cara" else rival_id
            roll_details = {"coin": coin, "host_choice": "cara", "rival_choice": "cruz"}
        elif game_type == "duel_dice":
            host_roll = random.randint(1, 6) + random.randint(1, 6)
            rival_roll = random.randint(1, 6) + random.randint(1, 6)
            while host_roll == rival_roll:
                host_roll = random.randint(1, 6) + random.randint(1, 6)
                rival_roll = random.randint(1, 6) + random.randint(1, 6)
            winner_id = host_id if host_roll > rival_roll else rival_id
            roll_details = {"host_roll": host_roll, "rival_roll": rival_roll}
        else:
            winner_id = random.choice([host_id, rival_id])
            roll_details = {}

        modify_balance(
            con, guild_id, winner_id,
            cash_delta=total_pot,
            source="casino_win",
            reference_id=f"duel_payout_{table_id}",
            auto_commit=False,
        )

        res_data = {
            "winner_id": winner_id,
            "loser_id": rival_id if winner_id == host_id else host_id,
            "pot": total_pot,
            "details": roll_details
        }

        con.execute(
            """
            UPDATE casino_active_tables
            SET rival_id = ?, state = 'completed', game_data_json = ?
            WHERE id = ?
            """,
            (rival_id, json.dumps(res_data), table_id)
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return res_data


def cancel_pvp_duel(
    con: sqlite3.Connection,
    guild_id: str,
    host_id: str,
    table_id: int
) -> Dict[str, Any]:
    """Allow the host to cancel an unaccepted duel and recover the escrowed bet."""
    validate_guild_context(guild_id)
    if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
    try:
        cur = con.execute(
            """
            SELECT bet_amount, state, game_type
            FROM casino_active_tables
            WHERE id = ? AND guild_id = ? AND host_id = ?
            """,
            (table_id, guild_id, host_id)
        )
        row = cur.fetchone()
        if not row:
            raise EconomyError("No se encontró el duelo especificado o no eres el anfitrión.")

        bet_amount, state, game_type = row
        if state != "waiting_players":
            raise EconomyError(f"No se puede cancelar el duelo porque su estado actual es '{state}'.")

        cur_up = con.execute(
            "UPDATE casino_active_tables SET state = 'cancelled' WHERE id = ? AND state = 'waiting_players'",
            (table_id,)
        )
        if cur_up.rowcount == 0:
            raise EconomyError("El duelo ya ha sido aceptado o cancelado concurrentemente.")

        modify_balance(
            con, guild_id, host_id,
            cash_delta=bet_amount,
            source="casino_refund",
            reference_id=f"duel_cancel_{table_id}",
            auto_commit=False,
        )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "table_id": table_id,
        "state": "cancelled",
        "refunded_amount": bet_amount,
        "game_type": game_type
    }


# -----------------------------------------------------------------------------
# Crash Recovery Engine
# -----------------------------------------------------------------------------

def recover_interrupted_tables(con: sqlite3.Connection, guild_id: Optional[str] = None) -> int:
    """Recover and safely refund all unfinished or stuck tables upon bot startup or crash."""
    query = """
        SELECT id, guild_id, host_id, rival_id, bet_amount, state, game_type
        FROM casino_active_tables
        WHERE state IN ('in_progress', 'waiting_players')
    """
    params: List[Any] = []
    if guild_id:
        validate_guild_context(guild_id)
        query += " AND guild_id = ?"
        params.append(guild_id)

    cur = con.execute(query, params)
    rows = cur.fetchall()

    refunded_count = 0
    for row in rows:
        t_id, g_id, host_id, rival_id, bet_amount, state, g_type = row
        if not getattr(con, "in_transaction", False): con.execute("BEGIN IMMEDIATE")
        try:
            modify_balance(
                con, g_id, host_id,
                cash_delta=bet_amount,
                source="casino_refund",
                reference_id=f"crash_recovery_{t_id}",
                auto_commit=False,
            )
            if rival_id and state == "in_progress":
                modify_balance(
                    con, g_id, rival_id,
                    cash_delta=bet_amount,
                    source="casino_refund",
                    reference_id=f"crash_recovery_rival_{t_id}",
                    auto_commit=False,
                )

            con.execute(
                "UPDATE casino_active_tables SET state = 'refunded' WHERE id = ? AND state IN ('in_progress', 'waiting_players')",
                (t_id,)
            )
            con.commit()
            refunded_count += 1
            logger.info("Successfully refunded interrupted table %s in guild %s", t_id, g_id)
        except Exception as e:
            con.rollback()
            logger.error("Failed to refund table %s: %s", t_id, e)

    return refunded_count
