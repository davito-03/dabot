"""Commands for the Nexo systems that did not already have a Dabot group.

`/rpg` belongs to the AI adventure cog, so the Nexo RPG is `/nexo-rpg`.
Nothing is registered unless NEXO_FEATURES=1.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3

import discord
from discord import app_commands
from discord.ext import commands

from utils.nexo_backup import create_backup
from utils.nexo_idle import IdleError, claim
from utils.nexo_minigames import MinigameError, open_bet, pay_hangman, settle_bet
from utils.nexo_neko import get_memory
from utils.nexo_rpg import RpgError, battle


def _enabled() -> bool:
    return os.environ.get("NEXO_FEATURES") == "1"


def _connect(bot: commands.Bot) -> sqlite3.Connection:
    path = getattr(bot.db, "db_name", None) or os.environ.get("DATABASE_PATH")
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=8000")
    return con


class NexoExtra(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    nexo_rpg = app_commands.Group(name="nexo-rpg", description="Combates del RPG de Nexo")
    idle = app_commands.Group(name="idle", description="Héroe idle de Nexo")
    neko = app_commands.Group(name="neko", description="Memoria del asistente de tickets")
    copia = app_commands.Group(name="copia", description="Copia ZIP de datos de Nexo")
    conecta4 = app_commands.Group(name="conecta4", description="Apuesta de Conecta 4")
    tresenraya = app_commands.Group(name="tresenraya", description="Apuesta de tres en raya")
    ahorcado = app_commands.Group(name="ahorcado", description="Premio del ahorcado")

    @nexo_rpg.command(name="batalla", description="Pelea contra un monstruo y cobra el rango de monedas una vez")
    async def batalla(self, interaction: discord.Interaction):
        def _run():
            con = _connect(self.bot)
            try:
                return battle(con, str(interaction.guild_id), str(interaction.user.id))
            finally:
                con.close()

        try:
            result = await asyncio.to_thread(_run)
        except RpgError as exc:
            await interaction.response.send_message(exc.message, ephemeral=True)
            return
        await interaction.response.send_message(
            f"{'Victoria' if result['won'] else 'Derrota'}. Monedas {result['coins']}. Nivel {result['level']}.",
            ephemeral=True,
        )

    @idle.command(name="reclamar", description="Reclama el botín idle acumulado una sola vez")
    async def reclamar(self, interaction: discord.Interaction):
        def _run():
            con = _connect(self.bot)
            try:
                return claim(con, str(interaction.guild_id), str(interaction.user.id))
            finally:
                con.close()

        try:
            result = await asyncio.to_thread(_run)
        except IdleError as exc:
            await interaction.response.send_message(exc.message, ephemeral=True)
            return
        await interaction.response.send_message(f"Idle: {result['coins']} nexocoins.", ephemeral=True)

    @neko.command(name="memoria", description="Muestra el proveedor y el turno guardados de un ticket")
    async def memoria(self, interaction: discord.Interaction, ticket_id: int):
        def _run():
            con = _connect(self.bot)
            try:
                return dict(get_memory(con, ticket_id))
            finally:
                con.close()

        memory = await asyncio.to_thread(_run)
        await interaction.response.send_message(
            f"Ticket {ticket_id}: turno {memory['turn_count']}, motor {memory['last_provider'] or 'ninguno'}.",
            ephemeral=True,
        )

    @copia.command(name="crear", description="Genera una copia ZIP de casos, niveles y la ficha entregada")
    async def crear(self, interaction: discord.Interaction):
        def _run():
            con = _connect(self.bot)
            try:
                return len(create_backup(con, str(interaction.guild_id), str(interaction.user.id), {"roles": [], "channels": []}))
            finally:
                con.close()

        size = await asyncio.to_thread(_run)
        await interaction.response.send_message(f"Copia generada ({size} bytes).", ephemeral=True)

    @conecta4.command(name="abrir", description="Fija las fichas en juego de los dos jugadores")
    async def abrir(self, interaction: discord.Interaction, rival: discord.Member, apuesta: int):
        def _run():
            con = _connect(self.bot)
            try:
                open_bet(con, str(interaction.guild_id), f"c4-{interaction.id}", str(interaction.user.id), str(rival.id), apuesta)
            finally:
                con.close()

        try:
            await asyncio.to_thread(_run)
        except MinigameError as exc:
            await interaction.response.send_message(exc.message, ephemeral=True)
            return
        await interaction.response.send_message("Partida iniciada.", ephemeral=True)

    @conecta4.command(name="liquidar", description="Paga el bote una sola vez")
    async def liquidar(self, interaction: discord.Interaction, partida: str, ganador: discord.Member, apuesta: int, rival_id: str):
        def _run():
            con = _connect(self.bot)
            try:
                return settle_bet(con, str(interaction.guild_id), partida, str(interaction.user.id), rival_id, apuesta, str(ganador.id))
            finally:
                con.close()

        try:
            result = await asyncio.to_thread(_run)
        except MinigameError as exc:
            await interaction.response.send_message(exc.message, ephemeral=True)
            return
        await interaction.response.send_message(f"Bote liquidado: {result['pot']}.", ephemeral=True)

    @tresenraya.command(name="abrir", description="Fija las fichas en juego de tres en raya")
    async def raya_abrir(self, interaction: discord.Interaction, rival: discord.Member, apuesta: int):
        def _run():
            con = _connect(self.bot)
            try:
                open_bet(con, str(interaction.guild_id), f"raya-{interaction.id}", str(interaction.user.id), str(rival.id), apuesta)
            finally:
                con.close()

        try:
            await asyncio.to_thread(_run)
        except MinigameError as exc:
            await interaction.response.send_message(exc.message, ephemeral=True)
            return
        await interaction.response.send_message("Apuesta de tres en raya bloqueada.", ephemeral=True)

    @ahorcado.command(name="cobrar", description="Entrega el premio del ahorcado una sola vez")
    async def cobrar(self, interaction: discord.Interaction, partida: str, premio: int):
        def _run():
            con = _connect(self.bot)
            try:
                pay_hangman(con, str(interaction.guild_id), partida, str(interaction.user.id), premio)
            finally:
                con.close()

        try:
            await asyncio.to_thread(_run)
        except MinigameError as exc:
            await interaction.response.send_message(exc.message, ephemeral=True)
            return
        await interaction.response.send_message(f"Premio de ahorcado: {premio}.", ephemeral=True)


async def setup(bot: commands.Bot):
    if not _enabled():
        return
    from utils.nexo_scope import OFFICIAL_GUILD_ID
    await bot.add_cog(NexoExtra(bot), guild=discord.Object(id=OFFICIAL_GUILD_ID))
