"""
cogs/casino.py - Casino completo de Nexo con 15 subcomandos en español,
Jackpot Progresivo Global, Blackjack interactivo con Split, Ruleta Rusa,
Salas Multijugador en canal (Mesa, Carrera, Globo, Bote, Duelo) y amuleto de la suerte.

Paridad 100% con:
- /opt/nexo/src/commands/economy/casino.ts
- /opt/nexo/src/modules/economy/tables.ts
- /opt/nexo/src/modules/economy/jackpot.ts
"""

from __future__ import annotations

import asyncio
import math
import random
import time
import logging
from typing import Any, Optional

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy_db import EconomyDB
from utils.economy.cog_guards import EconomyCogMixin

logger = logging.getLogger("Dabot.Casino")

COLOR_PRIMARY = 0x5865F2
COLOR_SUCCESS = 0x57F287
COLOR_DANGER = 0xED4245
COLOR_WARN = 0xFEE75C
COLOR_ECO = 0xF1C40F
COLOR_DARK = 0x2B2D31

DEFAULT_BASE_JACKPOT = 50000
SLOT_SYMBOLS = ["🐱", "🌸", "⭐", "💎", "🍒", "🍋", "7️⃣"]
HORSE_NAMES = [
    {"emoji": "🐱", "name": "Mochi"},
    {"emoji": "🌸", "name": "Sakura"},
    {"emoji": "⚡", "name": "Nexo"},
    {"emoji": "🖤", "name": "Shadow"},
    {"emoji": "👑", "name": "Rey Gato"},
]


def fmt_num(amount: int, guild_id: Any = None) -> str:
    """Formatea números al estilo es-ES con separador de miles y símbolo de moneda."""
    sym = "🦞"
    if guild_id:
        try:
            from utils.economy.config import get_currency_symbol
            sym = get_currency_symbol(guild_id)
        except Exception:
            pass
    return f"{amount:,}".replace(",", ".") + f" {sym}"


# -----------------------------------------------------------------------------
# Modals para entrada de apuestas numéricas en mesas multijugador
# -----------------------------------------------------------------------------

class BetInputModal(discord.ui.Modal):
    """Modal emergente para introducir la cantidad a apostar en una mesa."""

    bet_amount = discord.ui.TextInput(
        label="Cantidad a apostar (mínimo 10)",
        placeholder="Ej: 100",
        min_length=2,
        max_length=12,
        required=True,
    )

    def __init__(self, title: str, callback_coro):
        super().__init__(title=title)
        self.callback_coro = callback_coro

    async def on_submit(self, interaction: discord.Interaction):
        raw = self.bet_amount.value.strip().replace(".", "").replace(",", "")
        if not raw.isdigit():
            await interaction.response.send_message("Debes ingresar un número válido.", ephemeral=True)
            return
        amount = int(raw)
        if amount < 10:
            await interaction.response.send_message("La apuesta mínima es de 10 🪙.", ephemeral=True)
            return
        await self.callback_coro(interaction, amount)


# -----------------------------------------------------------------------------
# Vistas para Blackjack individual con soporte para Split
# -----------------------------------------------------------------------------

def draw_card() -> int:
    """Extrae una carta del 1 al 13, con figuras valiendo 10 y As valiendo 1."""
    return min(random.randint(1, 13), 10)


def calc_hand_total(cards: list[int]) -> int:
    """Calcula el total de una mano considerando el As como 1 u 11."""
    s = sum(cards)
    if 1 in cards and s + 10 <= 21:
        s += 10
    return s


def format_hand(cards: list[int]) -> str:
    return f"{' + '.join(str(c) for c in cards)} = **{calc_hand_total(cards)}**"


class BlackjackView(discord.ui.View):
    """Vista interactiva para la partida de Blackjack individual con Hit, Stand y Split."""

    def __init__(self, cog: Casino, ctx: commands.Context, bet: int, lucky: bool):
        super().__init__(timeout=120)
        self.cog = cog
        self.ctx = ctx
        self.user_id = ctx.author.id
        self.guild_id = ctx.guild.id
        self.bet = bet
        self.amuleto = lucky
        self.hands: list[dict] = [{"cards": [draw_card(), draw_card()], "done": False}]
        self.active_hand = 0
        self.dealer: list[int] = [draw_card(), draw_card()]
        self.hand_over = False
        self.update_buttons()

    def can_split(self) -> bool:
        return (
            len(self.hands) == 1
            and not self.hands[0]["done"]
            and len(self.hands[0]["cards"]) == 2
            and self.hands[0]["cards"][0] == self.hands[0]["cards"][1]
        )

    def update_buttons(self):
        self.split_btn.disabled = not self.can_split()
        if not self.can_split() and len(self.hands) > 1:
            # Si ya se hizo split, ocultar o deshabilitar botón
            self.split_btn.disabled = True

    def build_description(self) -> str:
        lines = []
        for idx, h in enumerate(self.hands):
            marker = " ◀️ **Tu turno**" if idx == self.active_hand and len(self.hands) > 1 and not h["done"] else ""
            label = f"Mano {idx + 1}" if len(self.hands) > 1 else "Tu mano"
            lines.append(f"{label}: {format_hand(h['cards'])}{marker}")

        dealer_str = f"Dealer: **{self.dealer[0]}** + ?"
        desc = "\n".join(lines) + f"\n{dealer_str}\nApuesta por mano: {fmt_num(self.bet)}"
        if self.can_split():
            desc += (
                "\n\n🪓 **Split disponible:** como tus dos cartas tienen el mismo valor, "
                "puedes separarlas en dos manos. Se añade otra apuesta igual y juegas cada mano por separado."
            )
        return desc

    def build_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title="🃏 Blackjack · 21 contra Neko",
            description=self.build_description(),
            color=COLOR_PRIMARY,
        )
        return embed

    async def advance_or_finish(self, interaction: discord.Interaction):
        # Avanzar a la siguiente mano incompleta si existe
        while self.active_hand < len(self.hands) and self.hands[self.active_hand]["done"]:
            self.active_hand += 1

        if self.active_hand < len(self.hands):
            self.update_buttons()
            await interaction.response.edit_message(embed=self.build_embed(), view=self)
            return

        # Todas las manos completas: turno del dealer
        await self.finish_game(interaction)

    async def finish_game(self, interaction: discord.Interaction):
        self.hand_over = True
        self.stop()

        while calc_hand_total(self.dealer) < 17:
            self.dealer.append(draw_card())

        dealer_total = calc_hand_total(self.dealer)
        total_payout = 0
        result_lines = []

        for idx, h in enumerate(self.hands):
            player_total = calc_hand_total(h["cards"])
            hand_label = f"Mano {idx + 1}" if len(self.hands) > 1 else "Mano"
            if player_total > 21:
                result_lines.append(f"**{hand_label}:** {format_hand(h['cards'])} · Te pasaste, pierdes {fmt_num(self.bet)}.")
            elif dealer_total > 21 or player_total > dealer_total:
                mult = 2.2 if self.amuleto else 2.0
                win_amount = math.floor(self.bet * mult)
                total_payout += win_amount
                result_lines.append(f"**{hand_label}:** {format_hand(h['cards'])} · ¡Ganas **{fmt_num(win_amount)}**!")
            elif player_total == dealer_total:
                total_payout += self.bet
                result_lines.append(f"**{hand_label}:** {format_hand(h['cards'])} · Empate, recuperas {fmt_num(self.bet)}.")
            else:
                result_lines.append(f"**{hand_label}:** {format_hand(h['cards'])} · Pierdes contra el dealer ({dealer_total}).")

        gid, uid = str(self.guild_id), str(self.user_id)
        if total_payout > 0:
            await self.cog.eco.modify_balance(
                guild_id=gid,
                user_id=uid,
                cash_delta=total_payout,
                source="blackjack_payout",
            )

        bal = await self.cog.eco.get_balance(gid, uid)
        color = COLOR_SUCCESS if total_payout > self.bet * len(self.hands) else (COLOR_WARN if total_payout > 0 else COLOR_DANGER)
        embed = discord.Embed(
            title="🃏 Blackjack · Resultado Final",
            description=(
                "\n".join(result_lines) +
                f"\n\nDealer: {format_hand(self.dealer)}\n"
                f"Retorno total: **{fmt_num(total_payout)}**\n"
                f"Cartera: **{fmt_num(bal['wallet'])}**"
            ),
            color=color,
        )
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Pedir", style=discord.ButtonStyle.primary, emoji="🃏")
    async def hit_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Esta partida pertenece a otro jugador.", ephemeral=True)
            return

        current_hand = self.hands[self.active_hand]
        current_hand["cards"].append(draw_card())
        if calc_hand_total(current_hand["cards"]) > 21:
            current_hand["done"] = True
            await self.advance_or_finish(interaction)
        else:
            self.update_buttons()
            await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="Plantarse", style=discord.ButtonStyle.secondary, emoji="✋")
    async def stand_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Esta partida pertenece a otro jugador.", ephemeral=True)
            return

        self.hands[self.active_hand]["done"] = True
        await self.advance_or_finish(interaction)

    @discord.ui.button(label="Split (apuesta x2)", style=discord.ButtonStyle.success, emoji="🪓")
    async def split_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Esta partida pertenece a otro jugador.", ephemeral=True)
            return

        if not self.can_split():
            await interaction.response.send_message("No puedes hacer split en este momento.", ephemeral=True)
            return

        gid, uid = str(self.guild_id), str(self.user_id)
        bal = await self.cog.eco.get_balance(gid, uid)
        if bal["wallet"] < self.bet:
            await interaction.response.send_message(
                f"Necesitas {fmt_num(self.bet)} adicionales en cartera para hacer split.",
                ephemeral=True,
            )
            return

        # Cobrar segunda apuesta para la mano dividida
        await self.cog.eco.modify_balance(gid, uid, cash_delta=-self.bet, source="blackjack_split")
        orig_cards = self.hands[0]["cards"]
        self.hands = [
            {"cards": [orig_cards[0], draw_card()], "done": False},
            {"cards": [orig_cards[1], draw_card()], "done": False},
        ]
        self.active_hand = 0
        self.update_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def on_timeout(self):
        if not self.hand_over:
            # Reembolso de la apuesta si caduca sin jugar
            total_refund = self.bet * len(self.hands)
            await self.cog.eco.modify_balance(
                guild_id=self.guild_id,
                user_id=self.user_id,
                cash_delta=total_refund,
                source="blackjack_timeout_refund",
            )
            logger.info(f"Blackjack expirado para {self.user_id}: reembolsados {total_refund}")


# -----------------------------------------------------------------------------
# Vista para Ruleta Rusa contra la Casa
# -----------------------------------------------------------------------------

RUSSIAN_HOUSE_MULTIPLIERS = [0.40, 0.75, 1.20, 2.20, 4.50]


class RussianHouseView(discord.ui.View):
    """Vista interactiva para disparar la ruleta rusa contra la casa o retirarse cobrando."""

    def __init__(self, cog: Casino, user_id: int, guild_id: int, bet: int):
        super().__init__(timeout=90)
        self.cog = cog
        self.user_id = user_id
        self.guild_id = guild_id
        self.bet = bet
        self.chamber = 0
        self.bullet_at = random.randint(0, 5)
        self.is_over = False
        self.update_buttons()

    def update_buttons(self):
        self.shoot_btn.label = f"🔫 Disparar (Cámara {self.chamber + 1}/6)"
        if self.chamber == 0:
            self.cashout_btn.disabled = True
            self.cashout_btn.label = "💰 Cobrar (Supera la cámara 1)"
            self.cashout_btn.style = discord.ButtonStyle.secondary
        else:
            mult = RUSSIAN_HOUSE_MULTIPLIERS[self.chamber - 1]
            payout = math.floor(self.bet * mult)
            self.cashout_btn.disabled = False
            self.cashout_btn.label = f"💰 Cobrar {fmt_num(payout)} ({mult}x)"
            self.cashout_btn.style = discord.ButtonStyle.success if mult >= 1.0 else discord.ButtonStyle.secondary

    @discord.ui.button(label="🔫 Disparar", style=discord.ButtonStyle.danger)
    async def shoot_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Esta partida pertenece a otro usuario.", ephemeral=True)
            return

        if self.chamber == self.bullet_at:
            # ¡Bala encontrada! Pierde todo
            self.is_over = True
            self.stop()
            for child in self.children:
                child.disabled = True

            embed = discord.Embed(
                title="💥 ¡¡¡BANG!!! Ruleta Rusa",
                description=(
                    f"💀 **¡La bala estaba en la cámara {self.chamber + 1}!**\n\n"
                    f"Has perdido tu apuesta de **{fmt_num(self.bet)}**."
                ),
                color=COLOR_DANGER,
            )
            await interaction.response.edit_message(embed=embed, view=self)
            return

        # Cámara vacía: sobrevive
        self.chamber += 1
        if self.chamber >= 5:
            # Ha superado todas las cámaras seguras (5 cámaras sobrevividas, la 6ª es la bala inevitable)
            mult = RUSSIAN_HOUSE_MULTIPLIERS[-1]  # 4.50x
            payout = math.floor(self.bet * mult)
            self.is_over = True
            self.stop()
            for child in self.children:
                child.disabled = True

            gid, uid = str(self.guild_id), str(self.user_id)
            await self.cog.eco.modify_balance(gid, uid, cash_delta=payout, source="rusa_casa_jackpot")
            await self.cog.check_achievements(gid, uid, {"action": "rusa_survived"})

            embed = discord.Embed(
                title="🏆 ¡¡¡HAZAÑA LEGENDARIA!!!",
                description=(
                    f"🎯 Has sobrevivido a 5 cámaras consecutivas con éxito absoluto.\n\n"
                    f"🎉 ¡Ganas el premio mayor de **{fmt_num(payout)}** ({mult}x)!"
                ),
                color=COLOR_ECO,
            )
            await interaction.response.edit_message(embed=embed, view=self)
            return

        # Siguiente disparo disponible
        self.update_buttons()
        mult = RUSSIAN_HOUSE_MULTIPLIERS[self.chamber - 1]
        payout = math.floor(self.bet * mult)
        embed = discord.Embed(
            title="🎯 Ruleta Rusa contra la Casa",
            description=(
                f"¡*Click*! Cámara {self.chamber}/6 vacía. ¡Sigues vivo!\n\n"
                f"Premio actual asegurado: **{fmt_num(payout)}** ({mult}x).\n"
                "¿Te arriesgas al siguiente disparo o cobras?"
            ),
            color=COLOR_WARN if mult >= 1.0 else COLOR_PRIMARY,
        )
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="💰 Cobrar", style=discord.ButtonStyle.success)
    async def cashout_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Esta partida pertenece a otro usuario.", ephemeral=True)
            return

        if self.chamber < 1:
            await interaction.response.send_message("Debes sobrevivir al menos al primer disparo.", ephemeral=True)
            return

        mult = RUSSIAN_HOUSE_MULTIPLIERS[self.chamber - 1]
        payout = math.floor(self.bet * mult)
        self.is_over = True
        self.stop()
        for child in self.children:
            child.disabled = True

        gid, uid = str(self.guild_id), str(self.user_id)
        await self.cog.eco.modify_balance(gid, uid, cash_delta=payout, source="rusa_casa_cashout")
        if mult >= 1.0:
            await self.cog.check_achievements(gid, uid, {"action": "rusa_survived"})

        embed = discord.Embed(
            title="🚪 Retirada con Éxito",
            description=(
                f"Has decidido no tentar más a la suerte y cobrar.\n\n"
                f"Has ganado **{fmt_num(payout)}** ({mult}x)."
            ),
            color=COLOR_SUCCESS,
        )
        await interaction.response.edit_message(embed=embed, view=self)

    async def on_timeout(self):
        if not self.is_over:
            # Reembolso de seguridad si timeout antes de resolver
            if self.chamber > 0:
                mult = RUSSIAN_HOUSE_MULTIPLIERS[self.chamber - 1]
                payout = math.floor(self.bet * mult)
                await self.cog.eco.modify_balance(self.guild_id, self.user_id, cash_delta=payout, source="rusa_timeout")
            else:
                await self.cog.eco.modify_balance(self.guild_id, self.user_id, cash_delta=self.bet, source="rusa_timeout")


# -----------------------------------------------------------------------------
# Vista para Duelos entre 2 Jugadores (Coinflip y Ruleta Rusa)
# -----------------------------------------------------------------------------

class DuelAcceptView(discord.ui.View):
    """Vista con botones Aceptar/Rechazar para desafíos entre 2 usuarios."""

    def __init__(self, cog: Casino, host_id: int, rival_id: int, bet: int, on_accept_coro, guild_id: int | str | None = None):
        super().__init__(timeout=60)
        self.cog = cog
        self.guild_id = str(guild_id) if guild_id is not None else None
        self.host_id = host_id
        self.rival_id = rival_id
        self.bet = bet
        self.on_accept_coro = on_accept_coro
        self.resolved = False

    @discord.ui.button(label="Aceptar", emoji="⚔️", style=discord.ButtonStyle.success)
    async def accept_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.rival_id:
            await interaction.response.send_message("Solo el usuario desafiado puede aceptar.", ephemeral=True)
            return

        self.resolved = True
        self.stop()
        await self.on_accept_coro(interaction)

    @discord.ui.button(label="Rechazar", emoji="🏳️", style=discord.ButtonStyle.danger)
    async def reject_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.rival_id and interaction.user.id != self.host_id:
            await interaction.response.send_message("No formas parte de este desafío.", ephemeral=True)
            return

        self.resolved = True
        self.stop()
        # Devolver apuesta al host
        gid = self.guild_id or (str(interaction.guild_id) if interaction.guild_id else None)
        if gid:
            await self.cog.eco.modify_balance(gid, self.host_id, cash_delta=self.bet, source="duel_reject_refund")
        for child in self.children:
            child.disabled = True
        embed = discord.Embed(
            title="Duelo Cancelado",
            description=f"El desafío de **{fmt_num(self.bet)}** ha sido rechazado.",
            color=COLOR_DANGER,
        )
        await interaction.response.edit_message(embed=embed, view=self)

    async def on_timeout(self):
        if not self.resolved and self.guild_id:
            await self.cog.eco.modify_balance(self.guild_id, self.host_id, cash_delta=self.bet, source="duel_timeout_refund")


class RussianPlayerDuelView(discord.ui.View):
    """Vista para los disparos por turnos en ruleta rusa entre 2 jugadores."""

    def __init__(self, cog: Casino, host: discord.Member, rival: discord.Member, bet: int):
        super().__init__(timeout=120)
        self.cog = cog
        self.host = host
        self.rival = rival
        self.bet = bet
        self.pot = bet * 2
        self.chamber = 0
        self.bullet_at = random.randint(0, 5)
        self.current_turn = host
        self.is_over = False
        self.update_buttons()

    def update_buttons(self):
        self.shoot_btn.label = f"🔫 Disparar: Turno de {self.current_turn.display_name} ({self.chamber + 1}/6)"

    @discord.ui.button(label="🔫 Disparar", style=discord.ButtonStyle.danger)
    async def shoot_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.current_turn.id:
            await interaction.response.send_message("No es tu turno de apretar el gatillo.", ephemeral=True)
            return

        if self.chamber == self.bullet_at:
            # Bala: este jugador muere, el otro gana el bote
            self.is_over = True
            self.stop()
            winner = self.rival if self.current_turn.id == self.host.id else self.host
            loser = self.current_turn

            gid, wid = str(interaction.guild_id), str(winner.id)
            await self.cog.eco.modify_balance(gid, wid, cash_delta=self.pot, source="russian_duel_win")

            for child in self.children:
                child.disabled = True

            embed = discord.Embed(
                title="💥 ¡¡¡BANG!!! Ruleta Rusa Finalizada",
                description=(
                    f"💀 <@{loser.id}> apretó el gatillo en la cámara **{self.chamber + 1}** y salió la bala.\n\n"
                    f"🏆 ¡<@{winner.id}> sobrevive y se lleva el bote total de **{fmt_num(self.pot)}**!"
                ),
                color=COLOR_SUCCESS,
            )
            await interaction.response.edit_message(embed=embed, view=self)
            return

        # Sobrevive: turno del otro
        self.chamber += 1
        self.current_turn = self.rival if self.current_turn.id == self.host.id else self.host
        self.update_buttons()

        embed = discord.Embed(
            title="🎯 Ruleta Rusa · Duelo a Muerte",
            description=(
                f"¡*Click*! Cámara {self.chamber}/6 vacía.\n"
                f"Le toca el revólver a <@{self.current_turn.id}>.\n\n"
                f"Bote acumulado en juego: **{fmt_num(self.pot)}**"
            ),
            color=COLOR_PRIMARY,
        )
        await interaction.response.edit_message(embed=embed, view=self)


# -----------------------------------------------------------------------------
# Cog Principal de Casino
# -----------------------------------------------------------------------------

class Casino(EconomyCogMixin, commands.Cog):
    """Cog principal de juegos de azar, ruleta, blackjack, jackpot y salas comunitarias."""

    economy_module_label = "casino"

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.eco = EconomyDB(bot.db)
        self.user_cooldowns: dict[int, float] = {}
        self.active_channel_tables: set[int] = set()

    def check_macro_cooldown(self, user_id: int) -> tuple[bool, float]:
        """Comprueba el cooldown macro de 4 segundos para evitar spam rápido."""
        now = time.time()
        last = self.user_cooldowns.get(user_id, 0)
        rem = 4.0 - (now - last)
        if rem > 0:
            return False, rem
        self.user_cooldowns[user_id] = now
        return True, 0.0

    async def feed_jackpot(self, guild_id: str | int, bet: int) -> int:
        """Añade el 1% de la apuesta al jackpot progresivo del servidor."""
        if bet <= 0:
            return 0
        gid = str(guild_id)
        contribution = max(1, math.floor(bet * 0.01))
        now_ms = int(time.time() * 1000)

        row = await self.bot.db.fetch("SELECT amount FROM casino_jackpot WHERE guild_id = ?", gid)
        if not row:
            await self.bot.db.execute(
                """INSERT INTO casino_jackpot
                   (guild_id, amount, last_winner_id, last_winner_tag, last_won_amount, last_won_at, updated_at)
                   VALUES (?, ?, NULL, NULL, 0, 0, ?)""",
                gid, DEFAULT_BASE_JACKPOT + contribution, now_ms,
            )
        else:
            await self.bot.db.execute(
                "UPDATE casino_jackpot SET amount = amount + ?, updated_at = ? WHERE guild_id = ?",
                contribution, now_ms, gid,
            )
        return contribution

    async def win_jackpot(self, guild_id: str | int, user_id: str | int, user_tag: str) -> int:
        """Concede el bote progresivo acumulado al ganador y lo reinicia a 50,000."""
        gid, uid = str(guild_id), str(user_id)
        now_ms = int(time.time() * 1000)
        row = await self.bot.db.fetch("SELECT amount FROM casino_jackpot WHERE guild_id = ?", gid)
        current_amount = row[0] if row and row[0] is not None else DEFAULT_BASE_JACKPOT
        prize = max(current_amount, DEFAULT_BASE_JACKPOT)

        await self.bot.db.execute(
            """INSERT OR REPLACE INTO casino_jackpot
               (guild_id, amount, last_winner_id, last_winner_tag, last_won_amount, last_won_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            gid, DEFAULT_BASE_JACKPOT, uid, user_tag, prize, now_ms, now_ms,
        )

        await self.eco.modify_balance(gid, uid, cash_delta=prize, source="casino_jackpot_win")
        return prize

    async def get_jackpot_info(self, guild_id: str | int) -> dict:
        """Recupera la información del jackpot acumulado."""
        gid = str(guild_id)
        row = await self.bot.db.fetch("SELECT * FROM casino_jackpot WHERE guild_id = ?", gid)
        if not row:
            return {
                "guild_id": gid,
                "amount": DEFAULT_BASE_JACKPOT,
                "last_winner_id": None,
                "last_winner_tag": None,
                "last_won_amount": 0,
                "last_won_at": 0,
            }
        return {
            "guild_id": gid,
            "amount": row[1],
            "last_winner_id": row[2],
            "last_winner_tag": row[3],
            "last_won_amount": row[4] or 0,
            "last_won_at": row[5] or 0,
        }

    async def check_achievements(self, guild_id: str | int, user_id: str | int, extra: dict = None):
        """Dispara la comprobación de logros si el cog de logros está cargado."""
        logros_cog = self.bot.get_cog("Logros")
        if logros_cog and hasattr(logros_cog, "check_user_achievements"):
            await logros_cog.check_user_achievements(guild_id, user_id, extra)

    # =========================================================================
    # COMANDOS INDIVIDUALES DE CASINO
    # =========================================================================

    @commands.hybrid_group(
        name="arcade",
        aliases=["casino", "recreativos"],
        description="Zona recreativa: minijuegos y salas multijugador",
        with_app_command=False,
    )
    async def casino_group(self, ctx: commands.Context):
        """Comando base de la zona arcade."""
        if ctx.invoked_subcommand is None:
            embed = discord.Embed(
                title="🕹️ Zona Recreativa de Nexo",
                description=(
                    "¡Bienvenido a la zona arcade! Usa los comandos de prefijo (ej. `!arcade coinflip`) para jugar:\n\n"
                    "• `!arcade coinflip <fichas> <lado>` — Cara o cruz\n"
                    "• `!arcade slots <fichas>` — Recreativa de símbolos con Gran Premio\n"
                    "• `!arcade ruleta <fichas> <color>` — Rueda de colores (rojo x2, negro x2, verde x14)\n"
                    "• `!arcade dados <fichas>` — Tira el dado (4, 5, 6 gana)\n"
                    "• `!arcade blackjack <fichas>` — 21 contra la casa con split\n"
                    "• `!arcade rusa-casa <fichas>` — Minijuego de supervivencia contra la casa\n"
                    "• `!arcade rusa-duelo <rival> <fichas>` — Desafío de supervivencia contra rival\n"
                    "• `!arcade rps <fichas> <jugada>` — Piedra, papel o tijera\n"
                    "• `!arcade mayor <fichas>` — Carta más alta\n"
                    "• `!arcade mesa [segundos]` — Mesa multijugador de predicción de color\n"
                    "• `!arcade carrera [segundos]` — Carrera interactiva multijugador\n"
                    "• `!arcade duelo <rival> <fichas>` — Duelo de coinflip\n"
                    "• `!arcade globo [segundos]` — Minijuego de inflar el globo multijugador\n"
                    "• `!arcade bote [segundos]` — Bote acumulado de sala\n"
                    "• `!arcade jackpot-global` — Consultar el Gran Premio Acumulado"
                ),
                color=COLOR_ECO,
            )
            await ctx.send(embed=embed)

    @casino_group.command(name="coinflip", description="Cara o cruz")
    @app_commands.describe(apuesta="Cantidad a apostar", lado="Tu predicción")
    @app_commands.choices(
        lado=[
            app_commands.Choice(name="cara", value="cara"),
            app_commands.Choice(name="cruz", value="cruz"),
        ]
    )
    async def coinflip(self, ctx: commands.Context, apuesta: int, lado: str):
        if not ctx.guild:
            await ctx.send("Comando solo disponible en un servidor.", ephemeral=True)
            return

        ok, rem = self.check_macro_cooldown(ctx.author.id)
        if not ok:
            await ctx.send(f"Espera **{rem:.1f}s** antes de apostar de nuevo.", ephemeral=True)
            return

        gid, uid = str(ctx.guild.id), str(ctx.author.id)
        jailed, _ = await self.eco.check_jail(gid, uid)
        if jailed:
            await ctx.send("Estás en el calabozo y no puedes apostar.", ephemeral=True)
            return

        if apuesta < 10:
            await ctx.send("La apuesta mínima es de 10 🪙.", ephemeral=True)
            return

        bal = await self.eco.get_balance(gid, uid)
        if bal["wallet"] < apuesta:
            await ctx.send(f"No tienes suficientes fondos en cartera. Tienes {fmt_num(bal['wallet'])}.", ephemeral=True)
            return

        lucky = await self.eco.take_item(gid, uid, "amuleto", 1)
        await self.feed_jackpot(gid, apuesta)

        win_chance = 56 if lucky else 50
        roll = lado if (random.randint(1, 100) <= win_chance) else ("cruz" if lado == "cara" else "cara")
        win = (roll == lado)

        if win:
            payout = math.floor(apuesta * (1.12 if lucky else 1.0))
            await self.eco.modify_balance(gid, uid, cash_delta=payout, source="casino_coinflip_win")
        else:
            await self.eco.modify_balance(gid, uid, cash_delta=-apuesta, source="casino_coinflip_loss")

        new_bal = await self.eco.get_balance(gid, uid)
        embed = discord.Embed(
            title="🪙 Coinflip",
            description=(
                f"Ha salido **{roll}**.\n"
                f"{'¡Ganas ' + fmt_num(payout) + '!' if win else 'Pierdes ' + fmt_num(apuesta) + '.'}\n"
                f"Cartera: **{fmt_num(new_bal['wallet'])}**"
            ),
            color=COLOR_SUCCESS if win else COLOR_DANGER,
        )
        if lucky:
            embed.set_footer(text="🍀 ¡Tu Amuleto de la Suerte aumentó tus probabilidades y premio!")
        await ctx.send(embed=embed)

    @casino_group.command(name="slots", description="Minijuego de recreativa: alinea símbolos para conseguir premios")
    @app_commands.describe(apuesta="Cantidad a apostar")
    async def slots(self, ctx: commands.Context, apuesta: int):
        if not ctx.guild:
            await ctx.send("Comando solo disponible en un servidor.", ephemeral=True)
            return

        ok, rem = self.check_macro_cooldown(ctx.author.id)
        if not ok:
            await ctx.send(f"Espera **{rem:.1f}s** antes de apostar de nuevo.", ephemeral=True)
            return

        gid, uid = str(ctx.guild.id), str(ctx.author.id)
        jailed, _ = await self.eco.check_jail(gid, uid)
        if jailed:
            await ctx.send("Estás en el calabozo y no puedes apostar.", ephemeral=True)
            return

        if apuesta < 10:
            await ctx.send("La apuesta mínima es de 10 🪙.", ephemeral=True)
            return

        bal = await self.eco.get_balance(gid, uid)
        if bal["wallet"] < apuesta:
            await ctx.send(f"No tienes suficientes fondos en cartera. Tienes {fmt_num(bal['wallet'])}.", ephemeral=True)
            return

        lucky = await self.eco.take_item(gid, uid, "amuleto", 1)
        await self.feed_jackpot(gid, apuesta)

        a = random.choice(SLOT_SYMBOLS)
        b = random.choice(SLOT_SYMBOLS)
        c = random.choice(SLOT_SYMBOLS)

        mult = 0.0
        won_jackpot = 0

        if a == b == c:
            if a == "7️⃣":
                mult = 12.0
                won_jackpot = await self.win_jackpot(gid, uid, str(ctx.author))
            elif a == "💎":
                mult = 8.0
                won_jackpot = await self.win_jackpot(gid, uid, str(ctx.author))
            else:
                mult = 5.0
        elif a == b or b == c or a == c:
            mult = 1.6

        if lucky and mult > 0:
            mult *= 1.12

        if mult > 0:
            delta = math.floor(apuesta * mult) - apuesta
            await self.eco.modify_balance(gid, uid, cash_delta=delta, source="casino_slots_win")
        else:
            delta = -apuesta
            await self.eco.modify_balance(gid, uid, cash_delta=-apuesta, source="casino_slots_loss")

        await self.check_achievements(gid, uid)
        new_bal = await self.eco.get_balance(gid, uid)

        if won_jackpot > 0:
            desc = (
                f"🎰💥 **¡¡¡JACKPOT GLOBAL PROGRESIVO!!!** 💥🎰\n\n"
                f"# **{a} {b} {c}**\n\n"
                f"🎉 ¡Te llevas el bote acumulado de **{fmt_num(won_jackpot)}**!\n"
                f"Premio de tirada: +{fmt_num(delta + apuesta)}\n"
                f"Cartera: **{fmt_num(new_bal['wallet'])}**"
            )
            color = COLOR_ECO
        elif mult > 0:
            desc = (
                f"**{a} {b} {c}**\n\n"
                f"¡Premio! Ganas **{fmt_num(delta + apuesta)}** ({mult:.1f}x)\n"
                f"Cartera: **{fmt_num(new_bal['wallet'])}**"
            )
            color = COLOR_SUCCESS
        else:
            desc = (
                f"**{a} {b} {c}**\n\n"
                f"No hubo suerte. Pierdes **{fmt_num(apuesta)}**.\n"
                f"Cartera: **{fmt_num(new_bal['wallet'])}**"
            )
            color = COLOR_DANGER

        embed = discord.Embed(title="🕹️ Recreativa de Nexo", description=desc, color=color)
        if lucky:
            embed.set_footer(text="🍀 ¡Amuleto de la Suerte activo: multiplicador x1.12!")
        await ctx.send(embed=embed)

    @casino_group.command(name="ruleta", description="Minijuego de colores: rojo x2, negro x2 o verde x14")
    @app_commands.describe(apuesta="Cantidad a apostar", color="Color elegido")
    @app_commands.choices(
        color=[
            app_commands.Choice(name="rojo x2", value="rojo"),
            app_commands.Choice(name="negro x2", value="negro"),
            app_commands.Choice(name="verde x14", value="verde"),
        ]
    )
    async def ruleta(self, ctx: commands.Context, apuesta: int, color: str):
        if not ctx.guild:
            await ctx.send("Comando solo disponible en un servidor.", ephemeral=True)
            return

        ok, rem = self.check_macro_cooldown(ctx.author.id)
        if not ok:
            await ctx.send(f"Espera **{rem:.1f}s** antes de apostar de nuevo.", ephemeral=True)
            return

        gid, uid = str(ctx.guild.id), str(ctx.author.id)
        jailed, _ = await self.eco.check_jail(gid, uid)
        if jailed:
            await ctx.send("Estás en el calabozo y no puedes apostar.", ephemeral=True)
            return

        if apuesta < 10:
            await ctx.send("La apuesta mínima es de 10 🪙.", ephemeral=True)
            return

        bal = await self.eco.get_balance(gid, uid)
        if bal["wallet"] < apuesta:
            await ctx.send(f"No tienes suficientes fondos. Tienes {fmt_num(bal['wallet'])}.", ephemeral=True)
            return

        lucky = await self.eco.take_item(gid, uid, "amuleto", 1)
        await self.feed_jackpot(gid, apuesta)

        # 0: verde, 1-7: rojo, 8-14: negro
        spin = random.randint(0, 14)
        landed = "verde" if spin == 0 else ("rojo" if spin <= 7 else "negro")

        mult = 0.0
        if color == landed:
            mult = 14.0 if landed == "verde" else 2.0
            if lucky:
                mult *= 1.12

        if mult > 0:
            delta = math.floor(apuesta * mult) - apuesta
            await self.eco.modify_balance(gid, uid, cash_delta=delta, source="casino_roulette_win")
        else:
            delta = -apuesta
            await self.eco.modify_balance(gid, uid, cash_delta=-apuesta, source="casino_roulette_loss")

        new_bal = await self.eco.get_balance(gid, uid)
        win = mult > 0
        embed = discord.Embed(
            title="🎡 Ruleta",
            description=(
                f"La bola cayó en número **{spin}** (**{landed.upper()}**).\n\n"
                f"{'¡Has acertado! Ganas ' + fmt_num(delta + apuesta) if win else 'Has fallado. Pierdes ' + fmt_num(apuesta)}.\n"
                f"Cartera: **{fmt_num(new_bal['wallet'])}**"
            ),
            color=COLOR_SUCCESS if win else COLOR_DANGER,
        )
        if lucky:
            embed.set_footer(text="🍀 ¡Amuleto de la suerte aplicado!")
        await ctx.send(embed=embed)

    @casino_group.command(name="dados", description="Tira el dado (4, 5 o 6 gana)")
    @app_commands.describe(apuesta="Cantidad a apostar")
    async def dados(self, ctx: commands.Context, apuesta: int):
        if not ctx.guild:
            await ctx.send("Comando solo disponible en un servidor.", ephemeral=True)
            return

        ok, rem = self.check_macro_cooldown(ctx.author.id)
        if not ok:
            await ctx.send(f"Espera **{rem:.1f}s** antes de apostar de nuevo.", ephemeral=True)
            return

        gid, uid = str(ctx.guild.id), str(ctx.author.id)
        jailed, _ = await self.eco.check_jail(gid, uid)
        if jailed:
            await ctx.send("Estás en el calabozo y no puedes apostar.", ephemeral=True)
            return

        if apuesta < 10:
            await ctx.send("La apuesta mínima es de 10 🪙.", ephemeral=True)
            return

        bal = await self.eco.get_balance(gid, uid)
        if bal["wallet"] < apuesta:
            await ctx.send(f"No tienes suficientes fondos. Tienes {fmt_num(bal['wallet'])}.", ephemeral=True)
            return

        lucky = await self.eco.take_item(gid, uid, "amuleto", 1)
        await self.feed_jackpot(gid, apuesta)

        die = random.randint(1, 6)
        win = (die >= 4)

        if win:
            payout = math.floor(apuesta * (1.12 if lucky else 1.0))
            await self.eco.modify_balance(gid, uid, cash_delta=payout, source="casino_dice_win")
        else:
            await self.eco.modify_balance(gid, uid, cash_delta=-apuesta, source="casino_dice_loss")

        new_bal = await self.eco.get_balance(gid, uid)
        embed = discord.Embed(
            title="🎲 Dados",
            description=(
                f"Ha salido un **{die}** 🎲.\n\n"
                f"{'¡Ganas ' + fmt_num(payout) + '!' if win else 'Pierdes ' + fmt_num(apuesta) + '.'}\n"
                f"Cartera: **{fmt_num(new_bal['wallet'])}**"
            ),
            color=COLOR_SUCCESS if win else COLOR_DANGER,
        )
        await ctx.send(embed=embed)

    @casino_group.command(name="blackjack", description="Minijuego 21 contra Neko con cartas de igual valor")
    @app_commands.describe(apuesta="Cantidad a apostar")
    async def blackjack(self, ctx: commands.Context, apuesta: int):
        if not ctx.guild:
            await ctx.send("Comando solo disponible en un servidor.", ephemeral=True)
            return

        ok, rem = self.check_macro_cooldown(ctx.author.id)
        if not ok:
            await ctx.send(f"Espera **{rem:.1f}s** antes de apostar de nuevo.", ephemeral=True)
            return

        gid, uid = str(ctx.guild.id), str(ctx.author.id)
        jailed, _ = await self.eco.check_jail(gid, uid)
        if jailed:
            await ctx.send("Estás en el calabozo y no puedes apostar.", ephemeral=True)
            return

        if apuesta < 10:
            await ctx.send("La apuesta mínima es de 10 🪙.", ephemeral=True)
            return

        bal = await self.eco.get_balance(gid, uid)
        if bal["wallet"] < apuesta:
            await ctx.send(f"No tienes suficientes fondos en cartera. Tienes {fmt_num(bal['wallet'])}.", ephemeral=True)
            return

        lucky = await self.eco.take_item(gid, uid, "amuleto", 1)
        await self.feed_jackpot(gid, apuesta)

        # Deducir apuesta inicial
        await self.eco.modify_balance(gid, uid, cash_delta=-apuesta, source="blackjack_start")

        view = BlackjackView(self, ctx, apuesta, lucky)
        await ctx.send(embed=view.build_embed(), view=view)

    @casino_group.command(name="rusa-casa", description="Minijuego de supervivencia por turnos contra la casa")
    @app_commands.describe(apuesta="Cantidad a apostar")
    async def rusa_casa(self, ctx: commands.Context, apuesta: int):
        if not ctx.guild:
            await ctx.send("Comando solo disponible en un servidor.", ephemeral=True)
            return

        gid, uid = str(ctx.guild.id), str(ctx.author.id)
        jailed, _ = await self.eco.check_jail(gid, uid)
        if jailed:
            await ctx.send("Estás en el calabozo y no puedes jugar.", ephemeral=True)
            return

        if apuesta < 10:
            await ctx.send("La apuesta mínima es de 10 🪙.", ephemeral=True)
            return

        bal = await self.eco.get_balance(gid, uid)
        if bal["wallet"] < apuesta:
            await ctx.send(f"No tienes suficientes fondos en cartera. Tienes {fmt_num(bal['wallet'])}.", ephemeral=True)
            return

        # Deducir apuesta inicial
        await self.eco.modify_balance(gid, uid, cash_delta=-apuesta, source="rusa_casa_start")
        await self.feed_jackpot(gid, apuesta)

        view = RussianHouseView(self, ctx.author.id, ctx.guild.id, apuesta)
        embed = discord.Embed(
            title="🎯 Desafío de Supervivencia contra la Casa",
            description=(
                f"Has colocado **{fmt_num(apuesta)}** sobre la mesa.\n"
                "Desafío de 6 rondas con multiplicadores progresivos:\n\n"
                "`[0.40x, 0.75x, 1.20x, 2.20x, 4.50x]`\n\n"
                "Debes superar la primera ronda para poder cobrar."
            ),
            color=COLOR_DANGER,
        )
        await ctx.send(embed=embed, view=view)

    @casino_group.command(name="rusa-duelo", description="Desafío de supervivencia por turnos contra otro jugador")
    @app_commands.describe(rival="Miembro al que deseas retar", apuesta="Cantidad en juego por cada uno")
    async def rusa_duelo(self, ctx: commands.Context, rival: discord.Member, apuesta: int):
        if not ctx.guild:
            await ctx.send("Comando solo disponible en un servidor.", ephemeral=True)
            return

        if rival.bot or rival.id == ctx.author.id:
            await ctx.send("Debes retar a otro miembro real del servidor.", ephemeral=True)
            return

        if apuesta < 10:
            await ctx.send("La apuesta mínima es de 10 🪙.", ephemeral=True)
            return

        gid = str(ctx.guild.id)
        bal_host = await self.eco.get_balance(gid, ctx.author.id)
        if bal_host["wallet"] < apuesta:
            await ctx.send(f"No tienes suficientes fondos en cartera ({fmt_num(bal_host['wallet'])}).", ephemeral=True)
            return

        bal_rival = await self.eco.get_balance(gid, rival.id)
        if bal_rival["wallet"] < apuesta:
            await ctx.send(f"<@{rival.id}> no tiene suficientes fondos para este duelo ({fmt_num(bal_rival['wallet'])}).", ephemeral=True)
            return

        # Retener apuesta del anfitrión
        await self.eco.modify_balance(gid, ctx.author.id, cash_delta=-apuesta, source="rusa_duel_escrow")

        async def start_duel_play(interaction: discord.Interaction):
            # Cobrar al rival
            await self.eco.modify_balance(gid, rival.id, cash_delta=-apuesta, source="rusa_duel_escrow")
            duel_view = RussianPlayerDuelView(self, ctx.author, rival, apuesta)
            duel_embed = discord.Embed(
                title="🎯 Ruleta Rusa · Duelo a Muerte",
                description=(
                    f"¡El duelo ha comenzado entre <@{ctx.author.id}> y <@{rival.id}>!\n"
                    f"Bote total en juego: **{fmt_num(apuesta * 2)}**.\n\n"
                    f"Empieza apretando el gatillo: <@{ctx.author.id}>."
                ),
                color=COLOR_PRIMARY,
            )
            await interaction.response.edit_message(embed=duel_embed, view=duel_view)

        view = DuelAcceptView(self, ctx.author.id, rival.id, apuesta, start_duel_play, guild_id=ctx.guild.id)
        embed = discord.Embed(
            title="⚔️ Desafío de Ruleta Rusa",
            description=(
                f"<@{ctx.author.id}> ha desafiado a <@{rival.id}> a una ruleta rusa por turnos.\n\n"
                f"Apuesta por persona: **{fmt_num(apuesta)}**\n"
                f"Bote total para el superviviente: **{fmt_num(apuesta * 2)}**\n\n"
                "Tienes 60 segundos para aceptar."
            ),
            color=COLOR_DANGER,
        )
        await ctx.send(content=f"<@{rival.id}>", embed=embed, view=view)

    @casino_group.command(name="rps", description="Piedra, papel o tijera con apuestas")
    @app_commands.describe(apuesta="Cantidad a apostar", jugada="Tu jugada")
    @app_commands.choices(
        jugada=[
            app_commands.Choice(name="piedra", value="piedra"),
            app_commands.Choice(name="papel", value="papel"),
            app_commands.Choice(name="tijera", value="tijera"),
        ]
    )
    async def rps(self, ctx: commands.Context, apuesta: int, jugada: str):
        if not ctx.guild:
            await ctx.send("Comando solo disponible en un servidor.", ephemeral=True)
            return

        ok, rem = self.check_macro_cooldown(ctx.author.id)
        if not ok:
            await ctx.send(f"Espera **{rem:.1f}s** antes de jugar de nuevo.", ephemeral=True)
            return

        gid, uid = str(ctx.guild.id), str(ctx.author.id)
        jailed, _ = await self.eco.check_jail(gid, uid)
        if jailed:
            await ctx.send("Estás en el calabozo y no puedes jugar.", ephemeral=True)
            return

        if apuesta < 10:
            await ctx.send("La cantidad mínima es de 10 🪙.", ephemeral=True)
            return

        bal = await self.eco.get_balance(gid, uid)
        if bal["wallet"] < apuesta:
            await ctx.send(f"No tienes suficientes fondos en cartera. Tienes {fmt_num(bal['wallet'])}.", ephemeral=True)
            return

        lucky = await self.eco.take_item(gid, uid, "amuleto", 1)
        await self.feed_jackpot(gid, apuesta)

        bot_choice = random.choice(["piedra", "papel", "tijera"])
        if jugada == bot_choice:
            outcome = "push"
        elif (
            (jugada == "piedra" and bot_choice == "tijera") or
            (jugada == "papel" and bot_choice == "piedra") or
            (jugada == "tijera" and bot_choice == "papel")
        ):
            outcome = "win"
        else:
            outcome = "lose"

        if outcome == "win":
            payout = math.floor(apuesta * (1.12 if lucky else 1.0))
            await self.eco.modify_balance(gid, uid, cash_delta=payout, source="casino_rps_win")
            res_str = f"¡Ganas **{fmt_num(payout)}**!"
            color = COLOR_SUCCESS
        elif outcome == "lose":
            await self.eco.modify_balance(gid, uid, cash_delta=-apuesta, source="casino_rps_loss")
            res_str = f"Pierdes **{fmt_num(apuesta)}**."
            color = COLOR_DANGER
        else:
            c_name = "fondos"
            try:
                from utils.economy.config import get_currency_name
                c_name = get_currency_name(gid)
            except Exception:
                pass
            res_str = f"¡Empate! Recuperas tus {c_name}."
            color = COLOR_WARN

        new_bal = await self.eco.get_balance(gid, uid)
        embed = discord.Embed(
            title="✂️ Piedra, Papel o Tijera",
            description=(
                f"Tú: **{jugada}** vs Neko: **{bot_choice}**\n\n"
                f"{res_str}\n"
                f"Cartera: **{fmt_num(new_bal['wallet'])}**"
            ),
            color=color,
        )
        await ctx.send(embed=embed)

    @casino_group.command(name="mayor", description="¿La siguiente carta es mayor?")
    @app_commands.describe(apuesta="Cantidad a apostar")
    async def mayor(self, ctx: commands.Context, apuesta: int):
        if not ctx.guild:
            await ctx.send("Comando solo disponible en un servidor.", ephemeral=True)
            return

        ok, rem = self.check_macro_cooldown(ctx.author.id)
        if not ok:
            await ctx.send(f"Espera **{rem:.1f}s** antes de jugar de nuevo.", ephemeral=True)
            return

        gid, uid = str(ctx.guild.id), str(ctx.author.id)
        jailed, _ = await self.eco.check_jail(gid, uid)
        if jailed:
            await ctx.send("Estás en el calabozo y no puedes jugar.", ephemeral=True)
            return

        if apuesta < 10:
            await ctx.send("La cantidad mínima es de 10 🪙.", ephemeral=True)
            return

        bal = await self.eco.get_balance(gid, uid)
        if bal["wallet"] < apuesta:
            await ctx.send(f"No tienes suficientes fondos en cartera. Tienes {fmt_num(bal['wallet'])}.", ephemeral=True)
            return

        lucky = await self.eco.take_item(gid, uid, "amuleto", 1)
        await self.feed_jackpot(gid, apuesta)

        c1 = random.randint(1, 13)
        c2 = random.randint(1, 13)
        win = (c2 > c1)

        if win:
            payout = math.floor(apuesta * (1.12 if lucky else 1.0))
            await self.eco.modify_balance(gid, uid, cash_delta=payout, source="casino_mayor_win")
        else:
            await self.eco.modify_balance(gid, uid, cash_delta=-apuesta, source="casino_mayor_loss")

        new_bal = await self.eco.get_balance(gid, uid)
        embed = discord.Embed(
            title="🃏 ¿Mayor?",
            description=(
                f"Primera carta: **{c1}** → Segunda carta: **{c2}**\n\n"
                f"{'¡Ganas ' + fmt_num(payout) + '!' if win else 'Pierdes ' + fmt_num(apuesta) + '.'}\n"
                f"Cartera: **{fmt_num(new_bal['wallet'])}**"
            ),
            color=COLOR_SUCCESS if win else COLOR_DANGER,
        )
        await ctx.send(embed=embed)

    @casino_group.command(name="duelo", description="Cara o cruz contra otro usuario")
    @app_commands.describe(rival="A quién retas", apuesta="Cantidad a apostar")
    async def duelo(self, ctx: commands.Context, rival: discord.Member, apuesta: int):
        if not ctx.guild:
            await ctx.send("Comando solo disponible en un servidor.", ephemeral=True)
            return

        if rival.bot or rival.id == ctx.author.id:
            await ctx.send("Debes retar a otro miembro real del servidor.", ephemeral=True)
            return

        if apuesta < 10:
            await ctx.send("La cantidad mínima es de 10 🪙.", ephemeral=True)
            return

        gid = str(ctx.guild.id)
        bal_host = await self.eco.get_balance(gid, ctx.author.id)
        if bal_host["wallet"] < apuesta:
            await ctx.send(f"No tienes suficientes fondos en cartera ({fmt_num(bal_host['wallet'])}).", ephemeral=True)
            return

        bal_rival = await self.eco.get_balance(gid, rival.id)
        if bal_rival["wallet"] < apuesta:
            await ctx.send(f"<@{rival.id}> no tiene suficientes fondos para este duelo.", ephemeral=True)
            return

        await self.eco.modify_balance(gid, ctx.author.id, cash_delta=-apuesta, source="duel_escrow")

        async def on_accept(interaction: discord.Interaction):
            await self.eco.modify_balance(gid, rival.id, cash_delta=-apuesta, source="duel_escrow")
            winner = random.choice([ctx.author, rival])
            pot = apuesta * 2
            await self.eco.modify_balance(gid, winner.id, cash_delta=pot, source="duel_win")

            embed = discord.Embed(
                title="🪙 Duelo de Coinflip · Resultado",
                description=(
                    f"¡La moneda ha girado en el aire!\n\n"
                    f"🏆 ¡El ganador es <@{winner.id}> y se lleva **{fmt_num(pot)}**!"
                ),
                color=COLOR_SUCCESS,
            )
            await interaction.response.edit_message(embed=embed, view=None)

        view = DuelAcceptView(self, ctx.author.id, rival.id, apuesta, on_accept, guild_id=ctx.guild.id)
        embed = discord.Embed(
            title="⚔️ Duelo de Coinflip",
            description=(
                f"<@{ctx.author.id}> ha desafiado a <@{rival.id}> a un duelo de 50/50.\n\n"
                f"Fichas: **{fmt_num(apuesta)}** cada uno (Bote: **{fmt_num(apuesta * 2)}**).\n"
                "Tienes 60 segundos para aceptar."
            ),
            color=COLOR_PRIMARY,
        )
        await ctx.send(content=f"<@{rival.id}>", embed=embed, view=view)

    @casino_group.command(name="jackpot-global", description="Consulta el gran premio acumulado de la sala")
    async def jackpot_global(self, ctx: commands.Context):
        if not ctx.guild:
            await ctx.send("Comando solo disponible en un servidor.", ephemeral=True)
            return

        jp = await self.get_jackpot_info(ctx.guild.id)
        winner_text = (
            f"🏆 **Último Ganador:** <@{jp['last_winner_id']}> (`{jp['last_winner_tag']}`)\n"
            f"💵 **Premio llevado:** {fmt_num(jp['last_won_amount'])}\n"
            f"🕒 **Fecha:** <t:{jp['last_won_at'] // 1000}:R>"
            if jp["last_winner_id"]
            else "🏆 **Último Ganador:** *¡Todavía nadie se lo ha llevado! Sé el primer afortunado.*"
        )

        embed = discord.Embed(
            title="🎰 Bote Progresivo Global Nexo",
            description=(
                f"# 💰 Bote Acumulado: **{fmt_num(jp['amount'])}**\n\n"
                "Cada apuesta realizada en el casino añade automáticamente un **1%** a este bote progresivo.\n\n"
                "🎯 **¿Cómo llevarse el bote?**\n"
                "Juega a las tragaperras con `/casino slots` y saca una línea de tres diamantes (**💎 💎 💎**) "
                "o tres sietes (**7️⃣ 7️⃣ 7️⃣**).\n\n" +
                winner_text
            ),
            color=COLOR_ECO,
        )
        await ctx.send(embed=embed)

    # =========================================================================
    # SALAS MULTIJUGADOR EN CANAL (MESA, CARRERA, GLOBO, BOTE)
    # =========================================================================

    @casino_group.command(name="mesa", description="Mesa multijugador de predicción de color")
    @app_commands.describe(segundos="Tiempo de ronda (15-90)")
    async def mesa(self, ctx: commands.Context, segundos: Optional[int] = 35):
        if not ctx.guild or not ctx.channel:
            await ctx.send("Comando solo disponible en un canal de servidor.", ephemeral=True)
            return

        cid = ctx.channel.id
        if cid in self.active_channel_tables:
            await ctx.send("Ya hay una partida activa en este canal. Espera a que termine.", ephemeral=True)
            return

        secs = min(90, max(15, segundos or 35))
        self.active_channel_tables.add(cid)
        bets: dict[int, dict] = {}

        class RouletteTableView(discord.ui.View):
            def __init__(self, cog: Casino):
                super().__init__(timeout=secs)
                self.cog = cog

            async def place_bet(self, interaction: discord.Interaction, color: str, amount: int):
                gid, uid = str(interaction.guild_id), str(interaction.user.id)
                bal = await self.cog.eco.get_balance(gid, uid)
                if bal["wallet"] < amount:
                    await interaction.response.send_message(
                        f"No tienes suficientes fondos en cartera ({fmt_num(bal['wallet'])}).",
                        ephemeral=True,
                    )
                    return

                await self.cog.eco.modify_balance(gid, uid, cash_delta=-amount, source="table_roulette_bet")
                bets[interaction.user.id] = {
                    "color": color,
                    "amount": amount,
                    "tag": interaction.user.display_name,
                }
                await interaction.response.send_message(
                    f"Has apostado **{fmt_num(amount)}** al **{color.upper()}**.",
                    ephemeral=True,
                )

            @discord.ui.button(label="Rojo x2", style=discord.ButtonStyle.danger)
            async def red_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
                modal = BetInputModal("Apuesta al Rojo x2", lambda i, a: self.place_bet(i, "rojo", a))
                await interaction.response.send_modal(modal)

            @discord.ui.button(label="Negro x2", style=discord.ButtonStyle.secondary)
            async def black_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
                modal = BetInputModal("Apuesta al Negro x2", lambda i, a: self.place_bet(i, "negro", a))
                await interaction.response.send_modal(modal)

            @discord.ui.button(label="Verde x14", style=discord.ButtonStyle.success)
            async def green_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
                modal = BetInputModal("Apuesta al Verde x14", lambda i, a: self.place_bet(i, "verde", a))
                await interaction.response.send_modal(modal)

        view = RouletteTableView(self)
        ends_at = int(time.time()) + secs
        embed = discord.Embed(
            title="🎡 Mesa de Ruleta Multijugador",
            description=(
                "Apuesta a **rojo x2**, **negro x2** o **verde x14** usando los botones.\n\n"
                f"La bola gira en <t:{ends_at}:R>."
            ),
            color=COLOR_PRIMARY,
        )
        msg = await ctx.send(embed=embed, view=view)

        await asyncio.sleep(secs)
        view.stop()
        self.active_channel_tables.discard(cid)

        # Girar ruleta
        spin = random.randint(0, 14)
        landed = "verde" if spin == 0 else ("rojo" if spin <= 7 else "negro")

        winners_lines = []
        gid = str(ctx.guild.id)
        for uid, b in bets.items():
            if b["color"] == landed:
                mult = 14 if landed == "verde" else 2
                payout = b["amount"] * mult
                await self.eco.modify_balance(gid, uid, cash_delta=payout, source="table_roulette_payout")
                winners_lines.append(f"🎉 **{b['tag']}** acertó al {landed} y gana **{fmt_num(payout)}**!")
            else:
                winners_lines.append(f"❌ **{b['tag']}** apostó al {b['color']} y perdió {fmt_num(b['amount'])}.")

        res_embed = discord.Embed(
            title="🎡 Resultado de la Ruleta",
            description=(
                f"La bola ha caído en el **{spin}** (**{landed.upper()}**)!\n\n" +
                ("\n".join(winners_lines) if winners_lines else "*Nadie apostó en esta ronda.*")
            ),
            color=COLOR_SUCCESS if any(b["color"] == landed for b in bets.values()) else COLOR_DARK,
        )
        try:
            await msg.edit(embed=res_embed, view=None)
        except Exception:
            await ctx.send(embed=res_embed)

    @casino_group.command(name="carrera", description="Carrera interactiva multijugador")
    @app_commands.describe(segundos="Tiempo de ronda (15-90)")
    async def carrera(self, ctx: commands.Context, segundos: Optional[int] = 35):
        if not ctx.guild or not ctx.channel:
            await ctx.send("Comando solo disponible en un canal de servidor.", ephemeral=True)
            return

        cid = ctx.channel.id
        if cid in self.active_channel_tables:
            await ctx.send("Ya hay una partida activa en este canal.", ephemeral=True)
            return

        secs = min(90, max(15, segundos or 35))
        self.active_channel_tables.add(cid)
        bets: dict[int, dict] = {}

        class HorseRaceView(discord.ui.View):
            def __init__(self, cog: Casino):
                super().__init__(timeout=secs)
                self.cog = cog

            async def place_horse_bet(self, interaction: discord.Interaction, horse_idx: int, amount: int):
                gid, uid = str(interaction.guild_id), str(interaction.user.id)
                bal = await self.cog.eco.get_balance(gid, uid)
                if bal["wallet"] < amount:
                    await interaction.response.send_message(
                        f"No tienes suficientes fondos ({fmt_num(bal['wallet'])}).",
                        ephemeral=True,
                    )
                    return

                await self.cog.eco.modify_balance(gid, uid, cash_delta=-amount, source="horse_bet")
                h_info = HORSE_NAMES[horse_idx]
                bets[interaction.user.id] = {
                    "horse": horse_idx,
                    "horse_name": h_info["name"],
                    "amount": amount,
                    "tag": interaction.user.display_name,
                }
                await interaction.response.send_message(
                    f"Has apostado **{fmt_num(amount)}** por **{h_info['emoji']} {h_info['name']}** (Pago 4x).",
                    ephemeral=True,
                )

            @discord.ui.button(label="Mochi 🐱", style=discord.ButtonStyle.primary)
            async def h0(self, interaction: discord.Interaction, button: discord.ui.Button):
                await interaction.response.send_modal(BetInputModal("Apuesta Mochi", lambda i, a: self.place_horse_bet(i, 0, a)))

            @discord.ui.button(label="Sakura 🌸", style=discord.ButtonStyle.primary)
            async def h1(self, interaction: discord.Interaction, button: discord.ui.Button):
                await interaction.response.send_modal(BetInputModal("Apuesta Sakura", lambda i, a: self.place_horse_bet(i, 1, a)))

            @discord.ui.button(label="Nexo ⚡", style=discord.ButtonStyle.primary)
            async def h2(self, interaction: discord.Interaction, button: discord.ui.Button):
                await interaction.response.send_modal(BetInputModal("Apuesta Nexo", lambda i, a: self.place_horse_bet(i, 2, a)))

            @discord.ui.button(label="Shadow 🖤", style=discord.ButtonStyle.primary)
            async def h3(self, interaction: discord.Interaction, button: discord.ui.Button):
                await interaction.response.send_modal(BetInputModal("Apuesta Shadow", lambda i, a: self.place_horse_bet(i, 3, a)))

            @discord.ui.button(label="Rey Gato 👑", style=discord.ButtonStyle.primary)
            async def h4(self, interaction: discord.Interaction, button: discord.ui.Button):
                await interaction.response.send_modal(BetInputModal("Apuesta Rey Gato", lambda i, a: self.place_horse_bet(i, 4, a)))

        view = HorseRaceView(self)
        ends_at = int(time.time()) + secs
        embed = discord.Embed(
            title="🏇 Gran Premio de Caballos de Nexo",
            description=(
                "¡Elige a tu caballo favorito y apuesta!\n"
                "El caballo ganador paga **4x** la apuesta.\n\n"
                f"La carrera comienza en <t:{ends_at}:R>."
            ),
            color=COLOR_PRIMARY,
        )
        msg = await ctx.send(embed=embed, view=view)

        await asyncio.sleep(secs)
        view.stop()

        # Bucle animado de carrera
        positions = [0, 0, 0, 0, 0]
        winner_idx = -1

        for step in range(12):
            for i in range(5):
                positions[i] += random.randint(1, 3)
                if positions[i] >= 10 and winner_idx == -1:
                    winner_idx = i

            track_lines = []
            for i, h in enumerate(HORSE_NAMES):
                pos = min(10, positions[i])
                bar = "=" * pos + ">" + " " * (10 - pos)
                track_lines.append(f"`[{bar}]` {h['emoji']} **{h['name']}**")

            race_embed = discord.Embed(
                title="🏇 ¡Carrera en Curso!",
                description="\n".join(track_lines),
                color=COLOR_WARN,
            )
            try:
                await msg.edit(embed=race_embed, view=None)
            except Exception:
                pass

            if winner_idx != -1:
                break
            await asyncio.sleep(1.0)

        self.active_channel_tables.discard(cid)
        winner_horse = HORSE_NAMES[winner_idx]

        # Liquidar apuestas
        gid = str(ctx.guild.id)
        results = []
        for uid, b in bets.items():
            if b["horse"] == winner_idx:
                payout = b["amount"] * 4
                await self.eco.modify_balance(gid, uid, cash_delta=payout, source="horse_race_payout")
                results.append(f"🏆 **{b['tag']}** confió en {winner_horse['name']} y gana **{fmt_num(payout)}**!")
            else:
                results.append(f"❌ **{b['tag']}** apostó por {b['horse_name']} y no ganó.")

        final_embed = discord.Embed(
            title=f"🏆 ¡{winner_horse['emoji']} {winner_horse['name']} Gana la Carrera!",
            description=(
                f"El primer caballo en cruzar la meta ha sido **{winner_horse['name']}**.\n\n" +
                ("\n".join(results) if results else "*Nadie apostó en esta carrera.*")
            ),
            color=COLOR_SUCCESS,
        )
        await ctx.send(embed=final_embed)

    @casino_group.command(name="globo", description="Minijuego compartido: entra y salta antes de que explote el globo")
    @app_commands.describe(segundos="Tiempo para entrar (15-60)")
    async def globo(self, ctx: commands.Context, segundos: Optional[int] = 35):
        if not ctx.guild or not ctx.channel:
            await ctx.send("Comando solo disponible en un canal de servidor.", ephemeral=True)
            return

        cid = ctx.channel.id
        if cid in self.active_channel_tables:
            await ctx.send("Ya hay una partida activa en este canal.", ephemeral=True)
            return

        secs = min(60, max(15, segundos or 35))
        self.active_channel_tables.add(cid)
        players: dict[int, dict] = {}

        # Fase 1: Entrada
        class JoinGloboView(discord.ui.View):
            def __init__(self, cog: Casino):
                super().__init__(timeout=secs)
                self.cog = cog

            async def join_globo(self, interaction: discord.Interaction, amount: int):
                gid, uid = str(interaction.guild_id), str(interaction.user.id)
                bal = await self.cog.eco.get_balance(gid, uid)
                if bal["wallet"] < amount:
                    await interaction.response.send_message(
                        f"No tienes suficientes fondos ({fmt_num(bal['wallet'])}).",
                        ephemeral=True,
                    )
                    return

                await self.cog.eco.modify_balance(gid, uid, cash_delta=-amount, source="globo_bet")
                players[interaction.user.id] = {
                    "amount": amount,
                    "cashed": None,
                    "tag": interaction.user.display_name,
                }
                await interaction.response.send_message(
                    f"¡Has subido al globo con **{fmt_num(amount)}**!",
                    ephemeral=True,
                )

            @discord.ui.button(label="🎈 Subir al Globo", style=discord.ButtonStyle.primary)
            async def join_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
                await interaction.response.send_modal(BetInputModal("Apuesta Globo", self.join_globo))

        view = JoinGloboView(self)
        ends_at = int(time.time()) + secs
        embed = discord.Embed(
            title="🎈 El Globo de Nexo (Crash Multiplayer)",
            description=(
                "¡Sube al globo antes del despegue!\n"
                "Una vez en el aire, el multiplicador subirá cada segundo.\n"
                "¡Salta en paracaídas antes de que explote para multiplicar tus monedas!\n\n"
                f"Despegue en <t:{ends_at}:R>."
            ),
            color=COLOR_PRIMARY,
        )
        msg = await ctx.send(embed=embed, view=view)

        await asyncio.sleep(secs)
        view.stop()

        if not players:
            self.active_channel_tables.discard(cid)
            await msg.edit(
                embed=discord.Embed(title="🎈 Despegue Cancelado", description="Nadie subió al globo.", color=COLOR_DARK),
                view=None,
            )
            return

        # Fase 2: Vuelo y saltos
        mult = 0.25
        crash = False
        gid = str(ctx.guild.id)

        class FlightGloboView(discord.ui.View):
            def __init__(self, cog: Casino):
                super().__init__(timeout=120)
                self.cog = cog

            @discord.ui.button(label="🪂 Saltar en Paracaídas (Cobrar)", style=discord.ButtonStyle.success)
            async def jump_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
                p = players.get(interaction.user.id)
                if not p:
                    await interaction.response.send_message("No estás dentro de este globo.", ephemeral=True)
                    return
                if p["cashed"] is not None:
                    await interaction.response.send_message("Ya has saltado del globo.", ephemeral=True)
                    return

                p["cashed"] = mult
                payout = math.floor(p["amount"] * mult)
                await self.cog.eco.modify_balance(gid, interaction.user.id, cash_delta=payout, source="globo_cashout")
                await interaction.response.send_message(
                    f"🪂 ¡Saltaste con éxito a **{mult:.2f}x** y cobraste **{fmt_num(payout)}**!",
                    ephemeral=True,
                )

        flight_view = FlightGloboView(self)

        while not crash and mult < 25.0:
            mult += 0.08
            # Probabilidad de crash que se incrementa cuadráticamente
            risk = 0.03 if mult < 1.0 else min(0.40, 0.05 + (mult - 1.0) * 0.02)
            if random.random() < risk:
                crash = True
                break

            # Comprobar si todos ya saltaron
            if all(p["cashed"] is not None for p in players.values()):
                break

            flight_embed = discord.Embed(
                title="🎈 ¡Globo en Vuelo!",
                description=(
                    f"# Multiplicador: **{mult:.2f}x**\n\n"
                    "¡Pulsa el botón para saltar y asegurar tus ganancias!"
                ),
                color=COLOR_ECO,
            )
            try:
                await msg.edit(embed=flight_embed, view=flight_view)
            except Exception:
                pass
            await asyncio.sleep(1.2)

        flight_view.stop()
        self.active_channel_tables.discard(cid)

        # Resumen final
        summary_lines = []
        for uid, p in players.items():
            if p["cashed"] is not None:
                payout = math.floor(p["amount"] * p["cashed"])
                summary_lines.append(f"🪂 **{p['tag']}** saltó a **{p['cashed']:.2f}x** y cobró **{fmt_num(payout)}**.")
            else:
                summary_lines.append(f"💥 **{p['tag']}** no saltó a tiempo y perdió {fmt_num(p['amount'])}.")

        final_embed = discord.Embed(
            title=f"💥 ¡¡¡EL GLOBO EXPLOTÓ a {mult:.2f}x!!!" if crash else f"🎈 ¡Globo completado a {mult:.2f}x!",
            description="\n".join(summary_lines),
            color=COLOR_DANGER if crash else COLOR_SUCCESS,
        )
        try:
            await msg.edit(embed=final_embed, view=None)
        except Exception:
            await ctx.send(embed=final_embed)

    @casino_group.command(name="bote", description="Bote acumulado de sala: todos aportan y uno se lleva el premio")
    @app_commands.describe(segundos="Tiempo para entrar (15-90)")
    async def bote(self, ctx: commands.Context, segundos: Optional[int] = 35):
        if not ctx.guild or not ctx.channel:
            await ctx.send("Comando solo disponible en un canal de servidor.", ephemeral=True)
            return

        cid = ctx.channel.id
        if cid in self.active_channel_tables:
            await ctx.send("Ya hay una partida activa en este canal.", ephemeral=True)
            return

        secs = min(90, max(15, segundos or 35))
        self.active_channel_tables.add(cid)
        pot_entries: dict[int, dict] = {}

        class BoteView(discord.ui.View):
            def __init__(self, cog: Casino):
                super().__init__(timeout=secs)
                self.cog = cog

            async def add_to_pot(self, interaction: discord.Interaction, amount: int):
                gid, uid = str(interaction.guild_id), str(interaction.user.id)
                bal = await self.cog.eco.get_balance(gid, uid)
                if bal["wallet"] < amount:
                    await interaction.response.send_message(
                        f"No tienes suficientes fondos ({fmt_num(bal['wallet'])}).",
                        ephemeral=True,
                    )
                    return

                await self.cog.eco.modify_balance(gid, uid, cash_delta=-amount, source="bote_sala_bet")
                if interaction.user.id in pot_entries:
                    pot_entries[interaction.user.id]["amount"] += amount
                else:
                    pot_entries[interaction.user.id] = {
                        "amount": amount,
                        "tag": interaction.user.display_name,
                    }
                await interaction.response.send_message(
                    f"Has añadido **{fmt_num(amount)}** al bote de la sala.",
                    ephemeral=True,
                )

            @discord.ui.button(label="🪙 Meter NexoCoins al Bote", style=discord.ButtonStyle.success)
            async def enter_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
                await interaction.response.send_modal(BetInputModal("Entrada al Bote", self.add_to_pot))

        view = BoteView(self)
        ends_at = int(time.time()) + secs
        embed = discord.Embed(
            title="🏺 Bote Comunitario de la Sala",
            description=(
                "¡Añade monedas al bote de la sala!\n"
                "Cuantas más monedas aportes, mayores serán tus probabilidades de victoria.\n"
                "¡Un único afortunado se llevará el **100% del bote**!\n\n"
                f"El sorteo se realizará en <t:{ends_at}:R>."
            ),
            color=COLOR_ECO,
        )
        msg = await ctx.send(embed=embed, view=view)

        await asyncio.sleep(secs)
        view.stop()
        self.active_channel_tables.discard(cid)

        if not pot_entries:
            await msg.edit(
                embed=discord.Embed(title="🏺 Bote Desierto", description="Nadie participó en este bote.", color=COLOR_DARK),
                view=None,
            )
            return

        total_pot = sum(p["amount"] for p in pot_entries.values())
        weighted_users = []
        for uid, p in pot_entries.items():
            weighted_users.extend([uid] * p["amount"])

        winner_id = random.choice(weighted_users)
        winner_tag = pot_entries[winner_id]["tag"]

        gid = str(ctx.guild.id)
        await self.eco.modify_balance(gid, winner_id, cash_delta=total_pot, source="bote_sala_win")

        win_embed = discord.Embed(
            title="🎉 ¡¡¡GANADOR DEL BOTE DE LA SALA!!! 🎉",
            description=(
                f"# 💰 Bote Total: **{fmt_num(total_pot)}**\n\n"
                f"🏆 ¡Enhorabuena a <@{winner_id}> (**{winner_tag}**)!\n"
                "Se lleva la totalidad de las monedas acumuladas."
            ),
            color=COLOR_SUCCESS,
        )
        await ctx.send(content=f"<@{winner_id}>", embed=win_embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Casino(bot))
