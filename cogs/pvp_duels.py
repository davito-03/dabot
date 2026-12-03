"""
cogs/pvp_duels.py - Sistema de Apuestas y Duelos PvP en Economía para Dabot.
Duelos interactivos de Dados, Piedra Papel Tijera, Ruleta Rusa y Coinflip con retención de fondos (escrow).
"""

from __future__ import annotations

import logging
import random
from typing import Any, Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy_db import EconomyDB
from utils.economy.cog_guards import EconomyCogMixin
from utils.slash_roots import attach_subcommand, detach_subcommand

logger = logging.getLogger("Dabot.PvPDuels")

COLOR_PRIMARY = 0x5865F2
COLOR_SUCCESS = 0x57F287
COLOR_DANGER = 0xED4245
COLOR_WARN = 0xFEE75C
COLOR_GOLD = 0xF1C40F


def fmt_num(amount: int, guild_id: Any = None) -> str:
    """Formatea cantidades con separador de miles y emoji de moneda."""
    sym = "🪙"
    if guild_id:
        try:
            from utils.economy.config import get_currency_symbol
            sym = get_currency_symbol(guild_id)
        except Exception:
            pass
    return f"{amount:,}".replace(",", ".") + f" {sym}"


class PvPDuels(EconomyCogMixin, commands.Cog):
    """Cog para apuestas y duelos PvP multijugador con escrow y minijuegos."""

    economy_module_label = "duelos"

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.eco = EconomyDB(bot.db)

    async def cog_load(self):
        attach_subcommand(self.bot, self, self.duelo, root_name="game")

    async def cog_unload(self):
        detach_subcommand(self.bot, "game", "duelo")

    # ══════════════════════════════════════════════════════════════════════
    #  Comando: /game duelo (slash) y !apostar (prefijo)
    # ══════════════════════════════════════════════════════════════════════

    @commands.command(name="apostar", aliases=["apuesta"], help="Desafía a otro usuario a un duelo PvP de minijuegos con fichas.")
    async def apostar_prefix(self, ctx, usuario: discord.Member, cantidad: int, juego: str = "dados"):
        await ctx.send("💡 Usa el comando slash `/game duelo` para retar a otro miembro a minijuegos interactivos.")

    @app_commands.command(
        name="duelo",
        description="Reta a un compañero a un duelo PvP de minijuegos."
    )
    @app_commands.describe(
        usuario="Usuario a desafiar",
        cantidad="Cantidad en juego",
        juego="Minijuego a disputar"
    )
    async def duelo(
        self,
        interaction: discord.Interaction,
        usuario: discord.Member,
        cantidad: int,
        juego: Literal["dados", "rps", "supervivencia", "moneda"] = "dados",
    ):
        await self._iniciar_duelo(interaction, usuario, cantidad, juego)

    async def _iniciar_duelo(
        self,
        interaction: discord.Interaction,
        rival: discord.Member,
        cantidad: int,
        juego: str,
    ):
        if not interaction.guild:
            await interaction.response.send_message("❌ Este comando solo puede usarse en un servidor.", ephemeral=True)
            return

        challenger = interaction.user
        if rival.bot:
            await interaction.response.send_message("❌ No puedes desafiar a un bot.", ephemeral=True)
            return
        if rival.id == challenger.id:
            await interaction.response.send_message("❌ No puedes desafiarte a ti mismo.", ephemeral=True)
            return
        if cantidad < 10:
            await interaction.response.send_message("❌ La cantidad mínima es de 10 🪙.", ephemeral=True)
            return

        gid = str(interaction.guild.id)

        # Validar saldo del retador
        bal_challenger = await self.eco.get_balance(gid, challenger.id)
        if bal_challenger.get("wallet", 0) < cantidad:
            await interaction.response.send_message(
                f"❌ No tienes suficientes fondos en tu cartera ({fmt_num(bal_challenger.get('wallet', 0))}).",
                ephemeral=True
            )
            return

        # Validar saldo del rival
        bal_rival = await self.eco.get_balance(gid, rival.id)
        if bal_rival.get("wallet", 0) < cantidad:
            await interaction.response.send_message(
                f"❌ {rival.mention} no tiene suficientes fondos ({fmt_num(bal_rival.get('wallet', 0))}) para este duelo.",
                ephemeral=True
            )
            return

        # Retener fondos del retador en custodia (escrow)
        await self.eco.modify_balance(gid, challenger.id, cash_delta=-cantidad, source="duel_escrow")

        nombres_juegos = {
            "dados": "🎲 Tirada de Dados (2d6)",
            "rps": "✂️ Piedra, Papel o Tijera",
            "supervivencia": "💥 Desafío de Supervivencia",
            "ruleta_rusa": "💥 Desafío de Supervivencia",
            "moneda": "🪙 Cara o Cruz (50/50)",
        }
        juego_nom = nombres_juegos.get(juego, "🎲 Dados")

        embed = discord.Embed(
            title="⚔️ Desafío de Duelo PvP",
            description=(
                f"**{challenger.mention}** ha desafiado a **{rival.mention}** a un duelo.\n\n"
                f"🎮 **Juego:** {juego_nom}\n"
                f"💰 **Fichas individuales:** {fmt_num(cantidad)}\n"
                f"🏆 **Bote total en juego:** **{fmt_num(cantidad * 2)}**\n\n"
                f"{rival.mention}, pulsa un botón para aceptar o rechazar.\n"
                f"*(Tienes 60 segundos antes de que expire)*"
            ),
            color=COLOR_PRIMARY,
        )
        embed.set_footer(text="Fondos retenidos en custodia hasta la resolución del duelo.")

        view = DuelInvitationView(
            cog=self,
            challenger=challenger,
            rival=rival,
            amount=cantidad,
            game_type=juego,
            guild_id=gid,
        )

        await interaction.response.send_message(content=f"{rival.mention}", embed=embed, view=view)
        view.message = await interaction.original_response()


# ══════════════════════════════════════════════════════════════════════
#  Vista de Aceptación / Rechazo del Duelo
# ══════════════════════════════════════════════════════════════════════

class DuelInvitationView(discord.ui.View):
    def __init__(
        self,
        cog: PvPDuels,
        challenger: discord.Member,
        rival: discord.Member,
        amount: int,
        game_type: str,
        guild_id: str,
    ):
        super().__init__(timeout=60.0)
        self.cog = cog
        self.challenger = challenger
        self.rival = rival
        self.amount = amount
        self.game_type = game_type
        self.guild_id = guild_id
        self.message: Optional[discord.Message] = None
        self.settled = False

    async def on_timeout(self):
        if self.settled:
            return
        self.settled = True
        # Reembolso de fondos retenidos al retador
        await self.cog.eco.modify_balance(self.guild_id, self.challenger.id, cash_delta=self.amount, source="duel_refund")
        for item in self.children:
            item.disabled = True
        embed = discord.Embed(
            title="⏱️ Duelo Expirado",
            description=f"El desafío de {self.challenger.mention} a {self.rival.mention} ha caducado sin respuesta.\nLos fondos de **{fmt_num(self.amount)}** han sido devueltos a {self.challenger.mention}.",
            color=COLOR_WARN,
        )
        try:
            if self.message:
                await self.message.edit(embed=embed, view=self)
        except Exception:
            pass

    @discord.ui.button(label="Aceptar Duelo", style=discord.ButtonStyle.success, emoji="⚔️")
    async def accept_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.rival.id:
            await interaction.response.send_message("❌ Solo el usuario retado puede responder a este desafío.", ephemeral=True)
            return

        if self.settled:
            await interaction.response.send_message("Este duelo ya ha sido resuelto.", ephemeral=True)
            return

        # Verificar saldo actual del rival
        bal = await self.cog.eco.get_balance(self.guild_id, self.rival.id)
        if bal.get("wallet", 0) < self.amount:
            await interaction.response.send_message(
                f"❌ Ya no tienes saldo suficiente ({fmt_num(bal.get('wallet', 0))}) para aceptar.",
                ephemeral=True
            )
            return

        self.settled = True
        self.stop()

        # Retener fondos del rival en custodia
        await self.cog.eco.modify_balance(self.guild_id, self.rival.id, cash_delta=-self.amount, source="duel_escrow")

        # Iniciar el minijuego elegido
        if self.game_type == "dados":
            await self._jugar_dados(interaction)
        elif self.game_type == "rps":
            await self._jugar_rps(interaction)
        elif self.game_type in ("ruleta_rusa", "supervivencia"):
            await self._jugar_ruleta_rusa(interaction)
        else:
            await self._jugar_moneda(interaction)

    @discord.ui.button(label="Rechazar", style=discord.ButtonStyle.danger, emoji="❌")
    async def decline_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.rival.id and interaction.user.id != self.challenger.id:
            await interaction.response.send_message("❌ No participas en este desafío.", ephemeral=True)
            return

        if self.settled:
            return
        self.settled = True
        self.stop()

        # Devolver fondos al retador
        await self.cog.eco.modify_balance(self.guild_id, self.challenger.id, cash_delta=self.amount, source="duel_refund")
        for item in self.children:
            item.disabled = True

        razon = f"{self.rival.mention} ha declinado el duelo." if interaction.user.id == self.rival.id else f"{self.challenger.mention} ha cancelado su desafío."
        embed = discord.Embed(
            title="🚫 Duelo Cancelado",
            description=f"{razon}\nSe han reembolsado los **{fmt_num(self.amount)}** a {self.challenger.mention}.",
            color=COLOR_DANGER,
        )
        await interaction.response.edit_message(embed=embed, view=self)

    # ---------------- Minijuegos ----------------

    async def _jugar_dados(self, interaction: discord.Interaction):
        """Duelo de dados 2d6"""
        pot = self.amount * 2

        # Tirar dados hasta que no haya empate
        while True:
            d1_a, d1_b = random.randint(1, 6), random.randint(1, 6)
            d2_a, d2_b = random.randint(1, 6), random.randint(1, 6)
            tot_challenger = d1_a + d1_b
            tot_rival = d2_a + d2_b
            if tot_challenger != tot_rival:
                break

        winner = self.challenger if tot_challenger > tot_rival else self.rival
        loser = self.rival if winner == self.challenger else self.challenger

        # Entregar premio al ganador
        await self.cog.eco.modify_balance(self.guild_id, winner.id, cash_delta=pot, source="duel_win")

        embed = discord.Embed(
            title="🎲 Duelo de Dados · ¡Resultado!",
            description=(
                f"**{self.challenger.display_name}** lanzó: 🎲 `[{d1_a}] + [{d1_b}]` = **{tot_challenger}**\n"
                f"**{self.rival.display_name}** lanzó: 🎲 `[{d2_a}] + [{d2_b}]` = **{tot_rival}**\n\n"
                f"👑 **¡{winner.mention} gana el duelo y se lleva el bote de {fmt_num(pot)}!** 💰\n"
                f"💀 {loser.mention} ha perdido su apuesta de {fmt_num(self.amount)}."
            ),
            color=COLOR_GOLD,
        )
        embed.set_thumbnail(url=winner.display_avatar.url)
        await interaction.response.edit_message(embed=embed, view=None)

    async def _jugar_moneda(self, interaction: discord.Interaction):
        """Duelo de cara o cruz"""
        pot = self.amount * 2
        resultado = random.choice(["cara", "cruz"])
        winner = random.choice([self.challenger, self.rival])
        loser = self.rival if winner == self.challenger else self.challenger

        await self.cog.eco.modify_balance(self.guild_id, winner.id, cash_delta=pot, source="duel_win")

        embed = discord.Embed(
            title="🪙 Cara o Cruz · ¡Resultado!",
            description=(
                f"La moneda vuela por el aire y cae en... **¡{resultado.upper()}!** 🪙\n\n"
                f"👑 **¡{winner.mention} ha ganado el duelo y se embolsa {fmt_num(pot)}!**\n"
                f"💀 {loser.mention} ha perdido **{fmt_num(self.amount)}**."
            ),
            color=COLOR_GOLD,
        )
        embed.set_thumbnail(url=winner.display_avatar.url)
        await interaction.response.edit_message(embed=embed, view=None)

    async def _jugar_rps(self, interaction: discord.Interaction):
        """Piedra, Papel o Tijera interactivo"""
        pot = self.amount * 2
        rps_view = RPSDuelView(self.cog, self.challenger, self.rival, self.amount, pot, self.guild_id)
        embed = discord.Embed(
            title="✂️ Piedra, Papel o Tijera · ¡En Juego!",
            description=(
                f"Duelo entre **{self.challenger.mention}** y **{self.rival.mention}**.\n\n"
                f"Ambos contendientes debéis pulsar vuestra elección abajo.\n"
                f"*(Vuestra elección es secreta hasta que ambos hayan votado)*\n\n"
                f"💰 Bote en disputa: **{fmt_num(pot)}**"
            ),
            color=COLOR_PRIMARY,
        )
        await interaction.response.edit_message(embed=embed, view=rps_view)
        rps_view.message = await interaction.original_response()

    async def _jugar_ruleta_rusa(self, interaction: discord.Interaction):
        """Ruleta rusa por turnos con 6 recámaras y 1 bala"""
        pot = self.amount * 2
        rr_view = RussianRouletteDuelView(self.cog, self.challenger, self.rival, self.amount, pot, self.guild_id)
        embed = discord.Embed(
            title="💥 Ruleta Rusa · ¡Gira el tambor!",
            description=(
                f"Duelo a muerte súbita entre **{self.challenger.mention}** y **{self.rival.mention}**.\n\n"
                f"Un revólver de 6 recámaras con **1 sola bala**. Quien apriete el gatillo en la bala pierde.\n\n"
                f"👉 Turno de: **{self.challenger.mention}**\n\n"
                f"💰 Bote en juego: **{fmt_num(pot)}**"
            ),
            color=COLOR_DANGER,
        )
        await interaction.response.edit_message(embed=embed, view=rr_view)
        rr_view.message = await interaction.original_response()


# ══════════════════════════════════════════════════════════════════════
#  Vista Interactiva: Piedra, Papel o Tijera (RPS)
# ══════════════════════════════════════════════════════════════════════

class RPSDuelView(discord.ui.View):
    def __init__(self, cog: PvPDuels, challenger: discord.Member, rival: discord.Member, amount: int, pot: int, guild_id: str):
        super().__init__(timeout=60.0)
        self.cog = cog
        self.challenger = challenger
        self.rival = rival
        self.amount = amount
        self.pot = pot
        self.guild_id = guild_id
        self.choices: dict[int, str] = {}
        self.message: Optional[discord.Message] = None

    async def on_timeout(self):
        # Si alguno no eligió, reembolsar
        await self.cog.eco.modify_balance(self.guild_id, self.challenger.id, cash_delta=self.amount, source="duel_refund")
        await self.cog.eco.modify_balance(self.guild_id, self.rival.id, cash_delta=self.amount, source="duel_refund")
        embed = discord.Embed(
            title="⏱️ Duelo RPS Cancelado por Inactividad",
            description="Uno de los jugadores no eligió su jugada a tiempo. Fondos reembolsados.",
            color=COLOR_WARN,
        )
        try:
            if self.message:
                await self.message.edit(embed=embed, view=None)
        except Exception:
            pass

    async def _handle_choice(self, interaction: discord.Interaction, choice: str):
        uid = interaction.user.id
        if uid not in (self.challenger.id, self.rival.id):
            await interaction.response.send_message("❌ No participas en este duelo.", ephemeral=True)
            return

        if uid in self.choices:
            await interaction.response.send_message("Ya has elegido tu jugada.", ephemeral=True)
            return

        self.choices[uid] = choice
        iconos = {"piedra": "🪨 Piedra", "papel": "📄 Papel", "tijeras": "✂️ Tijeras"}
        await interaction.response.send_message(f"Has elegido **{iconos[choice]}**. Esperando al oponente...", ephemeral=True)

        if len(self.choices) == 2:
            self.stop()
            await self._resolve_game()

    @discord.ui.button(label="Piedra", style=discord.ButtonStyle.secondary, emoji="🪨")
    async def rock_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_choice(interaction, "piedra")

    @discord.ui.button(label="Papel", style=discord.ButtonStyle.secondary, emoji="📄")
    async def paper_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_choice(interaction, "papel")

    @discord.ui.button(label="Tijeras", style=discord.ButtonStyle.secondary, emoji="✂️")
    async def scissors_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_choice(interaction, "tijeras")

    async def _resolve_game(self):
        c_choice = self.choices[self.challenger.id]
        r_choice = self.choices[self.rival.id]
        iconos = {"piedra": "🪨 Piedra", "papel": "📄 Papel", "tijeras": "✂️ Tijeras"}

        if c_choice == r_choice:
            # Empate: reiniciar elecciones
            self.choices.clear()
            embed = discord.Embed(
                title="⚔️ RPS · ¡Empate!",
                description=(
                    f"Ambos habéis sacado **{iconos[c_choice]}**.\n\n"
                    "¡Volved a elegir abajo!"
                ),
                color=COLOR_WARN,
            )
            if self.message:
                await self.message.edit(embed=embed, view=self)
            return

        # Reglas: piedra vence tijeras, tijeras vence papel, papel vence piedra
        wins_against = {"piedra": "tijeras", "tijeras": "papel", "papel": "piedra"}
        if wins_against[c_choice] == r_choice:
            winner = self.challenger
            loser = self.rival
        else:
            winner = self.rival
            loser = self.challenger

        await self.cog.eco.modify_balance(self.guild_id, winner.id, cash_delta=self.pot, source="duel_win")

        embed = discord.Embed(
            title="✂️ RPS · ¡Fin del Duelo!",
            description=(
                f"**{self.challenger.display_name}**: {iconos[c_choice]}\n"
                f"**{self.rival.display_name}**: {iconos[r_choice]}\n\n"
                f"👑 **¡{winner.mention} gana el duelo y se lleva {fmt_num(self.pot)}!** 🏆\n"
                f"💀 {loser.mention} ha perdido **{fmt_num(self.amount)}**."
            ),
            color=COLOR_GOLD,
        )
        embed.set_thumbnail(url=winner.display_avatar.url)
        if self.message:
            await self.message.edit(embed=embed, view=None)


# ══════════════════════════════════════════════════════════════════════
#  Vista Interactiva: Ruleta Rusa
# ══════════════════════════════════════════════════════════════════════

class RussianRouletteDuelView(discord.ui.View):
    def __init__(self, cog: PvPDuels, challenger: discord.Member, rival: discord.Member, amount: int, pot: int, guild_id: str):
        super().__init__(timeout=60.0)
        self.cog = cog
        self.challenger = challenger
        self.rival = rival
        self.amount = amount
        self.pot = pot
        self.guild_id = guild_id
        self.bullet_chamber = random.randint(1, 6)
        self.current_chamber = 1
        self.current_turn = challenger
        self.message: Optional[discord.Message] = None

    async def on_timeout(self):
        # Reembolso de fondos
        await self.cog.eco.modify_balance(self.guild_id, self.challenger.id, cash_delta=self.amount, source="duel_refund")
        await self.cog.eco.modify_balance(self.guild_id, self.rival.id, cash_delta=self.amount, source="duel_refund")
        embed = discord.Embed(
            title="⏱️ Ruleta Rusa Cancelada",
            description="Tiempo agotado en el turno. Los fondos han sido devueltos a ambos duelistas.",
            color=COLOR_WARN,
        )
        try:
            if self.message:
                await self.message.edit(embed=embed, view=None)
        except Exception:
            pass

    @discord.ui.button(label="Apretar Gatillo", style=discord.ButtonStyle.danger, emoji="🔫")
    async def trigger_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.current_turn.id:
            await interaction.response.send_message(f"❌ No es tu turno. Le toca a {self.current_turn.mention}.", ephemeral=True)
            return

        chamber = self.current_chamber
        self.current_chamber += 1

        if chamber == self.bullet_chamber:
            # ¡BANG! El jugador actual pierde
            self.stop()
            loser = self.current_turn
            winner = self.rival if loser == self.challenger else self.challenger

            await self.cog.eco.modify_balance(self.guild_id, winner.id, cash_delta=self.pot, source="duel_win")

            embed = discord.Embed(
                title="💥 ¡¡¡BAAAAANG!!! 💥",
                description=(
                    f"Recámara #{chamber}: **¡La bala estaba dentro!**\n\n"
                    f"💀 **{loser.mention} ha caído en el duelo.**\n\n"
                    f"👑 **¡{winner.mention} sobrevive y se lleva el bote de {fmt_num(self.pot)}!** 🏆"
                ),
                color=COLOR_DANGER,
            )
            embed.set_thumbnail(url=winner.display_avatar.url)
            await interaction.response.edit_message(embed=embed, view=None)
        else:
            # *Click* vacío, pasa el turno
            next_turn = self.rival if self.current_turn == self.challenger else self.challenger
            self.current_turn = next_turn

            embed = discord.Embed(
                title="🔫 *¡CLICK!* · Recámara vacía",
                description=(
                    f"Recámara #{chamber}: Sonó un chasquido hueco... **¡Estaba vacía!** 😮‍💨\n\n"
                    f"👉 **Ahora le toca a {next_turn.mention}.**\n"
                    f"Quedan **{6 - chamber}** recámaras disponibles.\n\n"
                    f"💰 Bote en disputa: **{fmt_num(self.pot)}**"
                ),
                color=COLOR_PRIMARY,
            )
            await interaction.response.edit_message(embed=embed, view=self)


async def setup(bot: commands.Bot):
    await bot.add_cog(PvPDuels(bot))
