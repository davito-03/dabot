"""Missions and marriages stored by Nexo.

Unloaded unless NEXO_FEATURES=1.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3

import discord
from discord import app_commands
from discord.ext import commands

from utils.nexo_missions import MissionError, claim_mission
from utils.nexo_social import delete_marriage, partner_of


def _enabled() -> bool:
    return os.environ.get("NEXO_FEATURES") == "1"


def _connect(bot: commands.Bot) -> sqlite3.Connection:
    path = getattr(bot.db, "db_name", None) or os.environ.get("DATABASE_PATH")
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=8000")
    return con


class NexoSocial(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    mision = app_commands.Group(name="mision", description="Misiones semanales de Nexo")
    matrimonio = app_commands.Group(name="matrimonio", description="Matrimonios de la comunidad Nexo")

    @mision.command(name="cobrar", description="Cobra una misión completada. Solo se paga una vez")
    async def cobrar(self, interaction: discord.Interaction, id_mision: int):
        def _claim():
            con = _connect(self.bot)
            try:
                return claim_mission(con, str(interaction.guild_id), str(interaction.user.id), id_mision)
            finally:
                con.close()

        try:
            result = await asyncio.to_thread(_claim)
        except MissionError as exc:
            await interaction.response.send_message(exc.message, ephemeral=True)
            return
        await interaction.response.send_message(
            f"Misión {result['title']} cobrada. +{result['reward']} nexocoins.",
            ephemeral=True,
        )

    @matrimonio.command(name="ver", description="Muestra con quién está casada una persona")
    async def ver(self, interaction: discord.Interaction, usuario: discord.Member | None = None):
        member = usuario or interaction.user
        def _get_partner():
            con = _connect(self.bot)
            try:
                return partner_of(con, str(interaction.guild_id), str(member.id))
            finally:
                con.close()
        partner = await asyncio.to_thread(_get_partner)
        if not partner:
            await interaction.response.send_message(f"{member.display_name} no tiene matrimonio en este servidor.", ephemeral=True)
            return
        await interaction.response.send_message(f"{member.display_name} está casado con <@{partner}>.", ephemeral=True)

    @matrimonio.command(name="divorcio", description="Disuelve el matrimonio en los dos sentidos")
    async def divorcio(self, interaction: discord.Interaction):
        def _end():
            con = _connect(self.bot)
            try:
                return delete_marriage(con, str(interaction.guild_id), str(interaction.user.id))
            finally:
                con.close()

        ended = await asyncio.to_thread(_end)
        if not ended:
            await interaction.response.send_message("No tienes un matrimonio que disolver.", ephemeral=True)
            return
        await interaction.response.send_message("Matrimonio disuelto.", ephemeral=True)


async def setup(bot: commands.Bot):
    if not _enabled():
        return
    from utils.nexo_scope import OFFICIAL_GUILD_ID
    await bot.add_cog(NexoSocial(bot), guild=discord.Object(id=OFFICIAL_GUILD_ID))
