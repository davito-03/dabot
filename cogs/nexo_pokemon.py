"""Pokémon commands for the Nexo community.

The cog stays unloaded unless NEXO_FEATURES=1. That keeps a production restart
from registering commands before the copied database is in place.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3

import discord
from discord import app_commands
from discord.ext import commands

from utils.nexo_pets import PetError, execute_trade, list_pets, pokedex, species


def _enabled() -> bool:
    return os.environ.get("NEXO_FEATURES") == "1"


def _connect(bot: commands.Bot) -> sqlite3.Connection:
    path = getattr(bot.db, "db_name", None) or os.environ.get("DATABASE_PATH")
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=8000")
    return con


class NexoPokemon(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    pokemon = app_commands.Group(name="pokemon", description="Equipo, Pokédex e intercambios de Nexo")

    @pokemon.command(name="equipo", description="Muestra los Pokémon de un entrenador")
    async def equipo(self, interaction: discord.Interaction, usuario: discord.Member | None = None):
        member = usuario or interaction.user
        def _get_rows():
            con = _connect(self.bot)
            try:
                return list_pets(con, str(interaction.guild_id), str(member.id))
            finally:
                con.close()
        rows = await asyncio.to_thread(_get_rows)
        if not rows:
            await interaction.response.send_message(f"{member.display_name} no tiene Pokémon en este servidor.", ephemeral=True)
            return
        lines = []
        for pet in rows[:25]:
            spec = species(pet["pet_type"]) or {}
            active = " · activo" if pet["is_active"] else ""
            lines.append(f"`{pet['id']}` {spec.get('name', pet['pet_type'])} · nv {pet['level']}{active}")
        extra = f"\n… y {len(rows) - 25} más." if len(rows) > 25 else ""
        await interaction.response.send_message(
            f"Equipo de {member.display_name} ({len(rows)}):\n" + "\n".join(lines) + extra,
            ephemeral=True,
        )

    @pokemon.command(name="pokedex", description="Muestra cuántas especies has registrado")
    async def pokedex_cmd(self, interaction: discord.Interaction):
        def _get_pokedex():
            con = _connect(self.bot)
            try:
                return pokedex(con, str(interaction.guild_id), str(interaction.user.id))
            finally:
                con.close()
        seen = await asyncio.to_thread(_get_pokedex)
        await interaction.response.send_message(
            f"Pokédex: {len(seen)} especies registradas.",
            ephemeral=True,
        )

    @pokemon.command(name="intercambiar", description="Intercambia un Pokémon tuyo por el de otro entrenador")
    async def intercambiar(
        self,
        interaction: discord.Interaction,
        entrenador: discord.Member,
        tu_pokemon: int,
        su_pokemon: int,
    ):
        if entrenador.id == interaction.user.id:
            await interaction.response.send_message("Elige a otro entrenador.", ephemeral=True)
            return

        def _trade():
            con = _connect(self.bot)
            try:
                return execute_trade(
                    con,
                    str(interaction.guild_id),
                    str(interaction.user.id),
                    tu_pokemon,
                    str(entrenador.id),
                    su_pokemon,
                )
            finally:
                con.close()

        try:
            result = await asyncio.to_thread(_trade)
        except PetError as exc:
            await interaction.response.send_message(exc.message, ephemeral=True)
            return
        evolved = ", ".join(f"`{pet}` → {name}" for pet, name in result["evolved"].items()) or "sin evolución"
        await interaction.response.send_message(
            f"Intercambio hecho. {interaction.user.mention} y {entrenador.mention} han cambiado sus Pokémon. {evolved}.",
            allowed_mentions=discord.AllowedMentions(users=True),
        )


    @pokemon.command(name="capturar", description="Intenta capturar un Pokémon salvaje. Respeta el cooldown de un minuto")
    async def capturar(self, interaction: discord.Interaction, region: str = "kanto", ball: str = "pokeball"):
        from utils.nexo_capture import CaptureError, catch_wild

        def _run():
            con = _connect(self.bot)
            try:
                return catch_wild(con, str(interaction.guild_id), str(interaction.user.id), region=region, ball=ball)
            finally:
                con.close()

        try:
            result = await asyncio.to_thread(_run)
        except CaptureError as exc:
            await interaction.response.send_message(exc.message, ephemeral=True)
            return
        if result["success"]:
            await interaction.response.send_message(f"Capturado `{result['species_id']}` con id {result['pet_id']}.")
        else:
            await interaction.response.send_message(f"`{result['species_id']}` ha escapado. La ball se ha gastado.", ephemeral=True)

    @pokemon.command(name="evolucionar", description="Evoluciona un Pokémon propio por nivel o con una piedra")
    async def evolucionar(self, interaction: discord.Interaction, pokemon_id: int, piedra: str | None = None):
        from utils.nexo_capture import CaptureError, evolve_pet

        def _run():
            con = _connect(self.bot)
            try:
                return evolve_pet(con, str(interaction.guild_id), str(interaction.user.id), pokemon_id, stone=piedra)
            finally:
                con.close()

        try:
            result = await asyncio.to_thread(_run)
        except CaptureError as exc:
            await interaction.response.send_message(exc.message, ephemeral=True)
            return
        await interaction.response.send_message(f"`{result['from']}` ha evolucionado a `{result['to']}`.")

    @pokemon.command(name="gimnasio", description="Desafía a un líder. El premio se cobra una vez por victoria")
    async def gimnasio(self, interaction: discord.Interaction, lider: str, pokemon_id: int):
        from utils.nexo_gym import GymError, challenge_gym

        def _run():
            con = _connect(self.bot)
            try:
                return challenge_gym(con, str(interaction.guild_id), str(interaction.user.id), lider, pokemon_id)
            finally:
                con.close()

        try:
            result = await asyncio.to_thread(_run)
        except GymError as exc:
            await interaction.response.send_message(exc.message, ephemeral=True)
            return
        await interaction.response.send_message(
            f"Líder `{result['leader']}`: {'victoria' if result['won'] else 'derrota'}. Premio {result['paid']}.",
            ephemeral=True,
        )

    @pokemon.command(name="liga", description="Cobra el premio de campeón una sola vez")
    async def liga(self, interaction: discord.Interaction):
        from utils.nexo_gym import finish_league

        def _run():
            con = _connect(self.bot)
            try:
                return finish_league(con, str(interaction.guild_id), str(interaction.user.id))
            finally:
                con.close()

        result = await asyncio.to_thread(_run)
        if result["already"]:
            await interaction.response.send_message("El premio de campeón ya estaba cobrado.", ephemeral=True)
            return
        await interaction.response.send_message(f"Premio de campeón: {result['paid']} nexocoins.")

    @pokemon.command(name="incursion", description="Ataca la incursión activa con uno de tus Pokémon")
    async def incursion(self, interaction: discord.Interaction, pokemon_id: int):
        from utils.nexo_gym import GymError, attack_raid

        def _run():
            con = _connect(self.bot)
            try:
                return attack_raid(con, str(interaction.guild_id), str(interaction.user.id), pokemon_id)
            finally:
                con.close()

        try:
            result = await asyncio.to_thread(_run)
        except GymError as exc:
            await interaction.response.send_message(exc.message, ephemeral=True)
            return
        await interaction.response.send_message(
            f"Daño {result['damage']}. {'El jefe ha caído.' if result['defeated'] else 'El jefe sigue en pie.'}",
            ephemeral=True,
        )


async def setup(bot: commands.Bot):
    if not _enabled():
        return
    from utils.nexo_scope import OFFICIAL_GUILD_ID
    await bot.add_cog(NexoPokemon(bot), guild=discord.Object(id=OFFICIAL_GUILD_ID))
