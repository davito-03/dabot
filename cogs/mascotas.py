"""cogs/mascotas.py - Sistema de mascotas acuáticas, safari oceánico y compañeros de Dabot.

Proporciona comandos de Discord para:
- Safari submarino y captura de criaturas marinas
- Gestión de inventario de mascotas y estadísticas
- Selección de compañero activo con potenciadores (buffs pasivos)
- Alimentación y subida de nivel
- Registro de Pokédex marina del servidor
"""

from __future__ import annotations

import asyncio
import sqlite3
from typing import Any, Callable

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy.config import get_guild_config, require_economy_enabled
from utils.economy.errors import EconomyDisabledError, EconomyError
from utils.economy.pets import (
    feed_pet,
    get_pokedex,
    get_user_pets,
    go_safari,
    set_active_pet,
)


class Mascotas(commands.Cog):
    """Cog para gestión de mascotas acuáticas, safari y bufos pasivos."""

    __cog_name__ = "Mascotas"

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    mascotas_group = app_commands.Group(
        name="mascotas",
        description="Safari oceánico, compañeros marinos y criaturas de Dabot",
        guild_only=True,
    )

    def _get_con(self) -> sqlite3.Connection:
        db_path = getattr(self.bot.db, "db_name", "dabot.db")
        return sqlite3.connect(db_path)

    async def _run_sync(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        def _target():
            con = self._get_con()
            try:
                return fn(con)
            finally:
                con.close()
        return await asyncio.to_thread(_target)

    def _build_disabled_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title="🔴 Sistema de Mascotas Desactivado",
            description=(
                "El sistema de **economía y mascotas** está desactivado en este servidor.\n\n"
                "⭐ Un administrador puede activarlo usando `/eco config activado:True` "
                "o desde el panel de control web en **[dabot.davito.es](https://dabot.davito.es)**."
            ),
            color=discord.Color.red()
        )
        embed.set_footer(text="Dabot Economía • dabot.davito.es")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not interaction.guild_id:
            return True
        gid = str(interaction.guild_id)
        cfg = await self._run_sync(lambda con: get_guild_config(con, gid))
        if not cfg.enabled:
            embed = self._build_disabled_embed()
            if not interaction.response.is_done():
                await interaction.response.send_message(embed=embed, ephemeral=True)
            return False
        return True

    @mascotas_group.command(name="safari", description="Embárcate en una expedición de safari submarino para atrapar criaturas")
    @app_commands.describe(usar_trampa="Usa una trampa marina de tu inventario para aumentar la probabilidad de captura")
    async def safari(self, interaction: discord.Interaction, usar_trampa: bool = False) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)
        try:
            res, cfg = await self._run_sync(lambda con: (go_safari(con, gid, uid, use_trap=usar_trampa), require_economy_enabled(con, gid)))

            if res["captured"]:
                color = discord.Color.gold() if res["rarity"] == "Legendario" else discord.Color.green()
                embed = discord.Embed(
                    title="🌊 ¡Criatura Marina Capturada!",
                    description=f"Durante tu expedición submarina has encontrado y atrapado a:\n\n"
                                f"🌟 **{res['species_name']}** ({res['rarity']})\n"
                                f"_{res['description']}_\n\n"
                                f"Se ha añadido a tu colección de mascotas (`/mascotas lista`) y registrado en tu Pokédex.",
                    color=color
                )
                if res["used_trap"]:
                    embed.set_footer(text="Usaste una Trampa Marina con éxito (+35% probabilidad).")
            else:
                embed = discord.Embed(
                    title="🌊 Expedición Submarina",
                    description=f"Avistaste a un **{res['species_name']}** ({res['rarity']}), pero se escabulló rápidamente en las corrientes marinas antes de que pudieras atraparlo.\n\n"
                                f"¡Mejor suerte en tu próxima inmersión!",
                    color=discord.Color.blue()
                )
            await interaction.response.send_message(embed=embed)
        except EconomyDisabledError:
            await interaction.response.send_message(embed=self._build_disabled_embed(), ephemeral=True)
        except EconomyError as e:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Error", description=str(e), color=discord.Color.red()),
                ephemeral=True
            )

    @mascotas_group.command(name="lista", description="Consulta las criaturas marinas que has capturado")
    async def lista(self, interaction: discord.Interaction) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)
        try:
            pets = await self._run_sync(lambda con: get_user_pets(con, gid, uid))
            if not pets:
                embed = discord.Embed(
                    title="🐠 Tus Criaturas Marinas",
                    description="No tienes ninguna mascota capturada aún. Usa `/mascotas safari` para explorar el arrecife.",
                    color=discord.Color.blue()
                )
                await interaction.response.send_message(embed=embed)
                return

            embed = discord.Embed(
                title=f"🐠 Criaturas Marinas de {interaction.user.display_name}",
                description="Mascotas acompañantes en este servidor:",
                color=discord.Color.blue()
            )
            for p in pets[:15]:
                status = "⭐ **COMPAÑERO ACTIVO**" if p["is_active"] else "Descansando"
                embed.add_field(
                    name=f"#{p['id']} {p['species_name']} (Nivel {p['level']})",
                    value=f"Estado: {status}\nHP: `{p['hp']}` | ATK: `{p['attack']}` | DEF: `{p['defense']}`",
                    inline=False
                )
            await interaction.response.send_message(embed=embed)
        except EconomyDisabledError:
            await interaction.response.send_message(embed=self._build_disabled_embed(), ephemeral=True)
        except EconomyError as e:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Error", description=str(e), color=discord.Color.red()),
                ephemeral=True
            )

    @mascotas_group.command(name="equipar", description="Elige a tu mascota como compañero activo para activar sus ventajas")
    @app_commands.describe(id_mascota="Identificador ID de tu mascota (ver con /mascotas lista)")
    async def equipar(self, interaction: discord.Interaction, id_mascota: int) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)
        try:
            res = await self._run_sync(lambda con: set_active_pet(con, gid, uid, id_mascota))
            embed = discord.Embed(
                title="⭐ Compañero Asignado",
                description=f"Has seleccionado a **{res['species_name']}** (ID #{id_mascota}) como tu compañero activo.\n"
                            f"Sus mejoras pasivas ya se encuentran activas en el servidor.",
                color=discord.Color.green()
            )
            await interaction.response.send_message(embed=embed)
        except EconomyDisabledError:
            await interaction.response.send_message(embed=self._build_disabled_embed(), ephemeral=True)
        except EconomyError as e:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Error", description=str(e), color=discord.Color.red()),
                ephemeral=True
            )

    @mascotas_group.command(name="alimentar", description="Alimenta a una de tus mascotas para darle experiencia y subirla de nivel")
    @app_commands.describe(id_mascota="Identificador ID de la mascota")
    async def alimentar(self, interaction: discord.Interaction, id_mascota: int) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)
        try:
            res = await self._run_sync(lambda con: feed_pet(con, gid, uid, id_mascota))
            desc = f"Has alimentado a tu **{res['species_name']}**.\nGanó `+{res['exp_gained']} EXP`."
            if res["leveled_up"]:
                desc += f"\n\n🎉 **¡Ha subido al Nivel {res['new_level']}!** Sus atributos y ventajas han mejorado."
            embed = discord.Embed(title="🍖 Mascota Alimentada", description=desc, color=discord.Color.green())
            await interaction.response.send_message(embed=embed)
        except EconomyDisabledError:
            await interaction.response.send_message(embed=self._build_disabled_embed(), ephemeral=True)
        except EconomyError as e:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Error", description=str(e), color=discord.Color.red()),
                ephemeral=True
            )

    @mascotas_group.command(name="pokedex", description="Consulta las especies descubiertas en tu Pokédex marina")
    async def pokedex(self, interaction: discord.Interaction) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)
        try:
            dex = await self._run_sync(lambda con: get_pokedex(con, gid, uid))
            embed = discord.Embed(
                title="📖 Pokédex Marina del Servidor",
                description=f"Has descubierto **{dex['discovered_count']}** de **{dex['total_species']}** especies marinas registradas.",
                color=discord.Color.teal()
            )
            for entry in dex["entries"]:
                icon = "✅" if entry["discovered"] else "❓"
                embed.add_field(
                    name=f"{icon} {entry['name']} ({entry['rarity']})",
                    value=entry["description"],
                    inline=False
                )
            await interaction.response.send_message(embed=embed)
        except EconomyDisabledError:
            await interaction.response.send_message(embed=self._build_disabled_embed(), ephemeral=True)
        except EconomyError as e:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Error", description=str(e), color=discord.Color.red()),
                ephemeral=True
            )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Mascotas(bot))
