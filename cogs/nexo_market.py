"""Futures and limit orders from Nexo's trading engine.

Unloaded unless NEXO_FEATURES=1, so a restart cannot open a second writer
against balances that still live in the Nexo process.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3

import discord
from discord import app_commands
from discord.ext import commands

from utils.nexo_futures import MarketError, cancel_order, close_position, create_order, open_position


def _enabled() -> bool:
    return os.environ.get("NEXO_FEATURES") == "1"


def _connect(bot: commands.Bot) -> sqlite3.Connection:
    path = getattr(bot.db, "db_name", None) or os.environ.get("DATABASE_PATH")
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=8000")
    return con


class NexoMarket(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    futuros = app_commands.Group(name="futuros", description="Posiciones apalancadas de nexocoin")
    orden = app_commands.Group(name="orden", description="Órdenes límite de la bolsa de Nexo")

    @futuros.command(name="abrir", description="Abre un largo o un corto con margen de nexocoin")
    @app_commands.choices(
        direccion=[
            app_commands.Choice(name="Largo", value="long"),
            app_commands.Choice(name="Corto", value="short"),
        ],
        apalancamiento=[
            app_commands.Choice(name="1x", value=1),
            app_commands.Choice(name="2x", value=2),
            app_commands.Choice(name="3x", value=3),
            app_commands.Choice(name="5x", value=5),
        ],
    )
    async def abrir(
        self,
        interaction: discord.Interaction,
        activo: str,
        direccion: app_commands.Choice[str],
        margen: int,
        apalancamiento: app_commands.Choice[int],
    ):
        def _open():
            con = _connect(self.bot)
            try:
                return open_position(
                    con,
                    str(interaction.guild_id),
                    str(interaction.user.id),
                    activo.lower().strip(),
                    direccion.value,
                    margen,
                    apalancamiento.value,
                )
            finally:
                con.close()

        try:
            result = await asyncio.to_thread(_open)
        except MarketError as exc:
            await interaction.response.send_message(exc.message, ephemeral=True)
            return
        await interaction.response.send_message(
            f"Posición {result['id']} abierta. Entrada {result['entry_price']}. Liquidación {result['liquidation_price']}.",
            ephemeral=True,
        )

    @futuros.command(name="cerrar", description="Cierra una posición abierta y liquida el margen una sola vez")
    async def cerrar(self, interaction: discord.Interaction, id_posicion: int):
        def _close():
            con = _connect(self.bot)
            try:
                return close_position(con, str(interaction.guild_id), str(interaction.user.id), id_posicion)
            finally:
                con.close()

        try:
            result = await asyncio.to_thread(_close)
        except MarketError as exc:
            await interaction.response.send_message(exc.message, ephemeral=True)
            return
        await interaction.response.send_message(
            f"Posición cerrada. Resultado {result['pnl']}. Devueltos {result['returned_coins']} nexocoins.",
            ephemeral=True,
        )

    @orden.command(name="limite", description="Deja una compra límite y bloquea los nexocoins")
    async def limite(self, interaction: discord.Interaction, activo: str, precio: float, unidades: float):
        def _create():
            con = _connect(self.bot)
            try:
                return create_order(
                    con,
                    str(interaction.guild_id),
                    str(interaction.user.id),
                    "buy_limit",
                    activo.lower().strip(),
                    precio,
                    unidades,
                )
            finally:
                con.close()

        try:
            result = await asyncio.to_thread(_create)
        except MarketError as exc:
            await interaction.response.send_message(exc.message, ephemeral=True)
            return
        await interaction.response.send_message(
            f"Orden {result['id']} pendiente. Bloqueados {result['locked_coins']} nexocoins.",
            ephemeral=True,
        )

    @orden.command(name="cancelar", description="Cancela una orden pendiente y devuelve el bloqueo")
    async def cancelar(self, interaction: discord.Interaction, id_orden: int):
        def _cancel():
            con = _connect(self.bot)
            try:
                return cancel_order(con, str(interaction.guild_id), str(interaction.user.id), id_orden)
            finally:
                con.close()

        try:
            result = await asyncio.to_thread(_cancel)
        except MarketError as exc:
            await interaction.response.send_message(exc.message, ephemeral=True)
            return
        await interaction.response.send_message(
            f"Orden cancelada. Reembolsados {result['refunded_coins']} nexocoins.",
            ephemeral=True,
        )


async def setup(bot: commands.Bot):
    if not _enabled():
        return
    from utils.nexo_scope import OFFICIAL_GUILD_ID
    await bot.add_cog(NexoMarket(bot), guild=discord.Object(id=OFFICIAL_GUILD_ID))
