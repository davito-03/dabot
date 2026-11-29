"""cogs/misiones.py - Sistema de misiones diarias, logros y títulos cosméticos de Dabot.

Proporciona comandos de Discord para:
- Consultar misiones diarias generadas para cada usuario
- Reclamación idempotente de recompensas (dinero y objetos)
- Registro y desbloqueo de logros comunitarios
- Equipamiento de títulos honoríficos
"""

from __future__ import annotations

import asyncio
import sqlite3
from typing import Any, Callable

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy.config import get_guild_config
from utils.economy.errors import EconomyError
from utils.economy.missions import (
    ACHIEVEMENTS_CATALOG,
    claim_mission_reward,
    ensure_daily_missions,
    equip_title,
    get_equipped_title,
)


class Misiones(commands.Cog):
    """Cog para misiones periódicas, logros y títulos honoríficos."""

    __cog_name__ = "Misiones"

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    misiones_group = app_commands.Group(
        name="misiones",
        description="Misiones diarias, logros y títulos de honor en el servidor",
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

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not interaction.guild_id:
            return True
        gid = str(interaction.guild_id)
        cfg = await self._run_sync(lambda con: get_guild_config(con, gid))
        if not cfg.enabled:
            embed = discord.Embed(
                title="🔴 Sistema de Misiones Desactivado",
                description=(
                    "El sistema de **economía y misiones** está desactivado en este servidor.\n\n"
                    "⭐ Un administrador puede activarlo usando `/eco config activado:True` "
                    "o desde el panel de control web en **[dabot.davito.es](https://dabot.davito.es)**."
                ),
                color=discord.Color.red()
            )
            embed.set_footer(text="Dabot Economía • dabot.davito.es")
            if not interaction.response.is_done():
                await interaction.response.send_message(embed=embed, ephemeral=True)
            return False
        return True

    @misiones_group.command(name="diarias", description="Consulta tus misiones diarias activas y tu progreso")
    async def diarias(self, interaction: discord.Interaction) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)
        missions, cfg = await self._run_sync(lambda con: (ensure_daily_missions(con, gid, uid), get_guild_config(con, gid)))

        embed = discord.Embed(
            title=f"📋 Misiones Diarias de {interaction.user.display_name}",
            description=f"Completa objetivos en el servidor para conseguir recompensas en {cfg.currency_name}:",
            color=discord.Color.gold()
        )
        for m in missions:
            status_icon = "🎁 ¡LISTA PARA RECLAMAR!" if m["completed"] and not m["claimed"] else (
                "✅ RECLAMADA" if m["claimed"] else f"⏳ {m['current_amount']}/{m['target_amount']}"
            )
            reward_desc = f"{m['reward_cash']:,} {cfg.currency_symbol}"
            if m.get("reward_item"):
                reward_desc += f" + Objeto `{m['reward_item']}`"

            embed.add_field(
                name=f"Misión #{m['id']}: {m['title']}",
                value=f"{m['description']}\n**Progreso:** {status_icon}\n**Premio:** {reward_desc}",
                inline=False
            )
        embed.set_footer(text="Para cobrar una misión completada usa /misiones reclamar <id>.")
        await interaction.response.send_message(embed=embed)

    @misiones_group.command(name="reclamar", description="Reclama la recompensa de una misión diaria completada")
    @app_commands.describe(id_mision="Número identificador de la misión (ver en /misiones diarias)")
    async def reclamar(self, interaction: discord.Interaction, id_mision: int) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)
        try:
            res, cfg = await self._run_sync(lambda con: (claim_mission_reward(con, gid, uid, id_mision), get_guild_config(con, gid)))
            desc = f"Has completado y cobrado la misión **{res['title']}**.\n\n" \
                   f"💰 **Recompensa:** `{res['reward_cash']:,}` {cfg.currency_symbol} ingresados a tu cartera."
            if res.get("reward_item"):
                desc += f"\n📦 **Artículo recibido:** `{res['reward_item']}` (añadido a tu inventario)."

            embed = discord.Embed(title="🎉 ¡Misión Reclamada con Éxito!", description=desc, color=discord.Color.green())
            await interaction.response.send_message(embed=embed)
        except EconomyError as e:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Error", description=str(e), color=discord.Color.red()),
                ephemeral=True
            )

    @misiones_group.command(name="logros", description="Consulta el catálogo de logros y títulos desbloqueables")
    async def logros(self, interaction: discord.Interaction) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)
        def _get_achievements(con):
            cfg = get_guild_config(con, gid)
            cur = con.execute("SELECT achievement_id FROM user_achievements WHERE guild_id = ? AND user_id = ?", (gid, uid))
            unlocked = {r[0] for r in cur.fetchall()}
            equipped = get_equipped_title(con, gid, uid)
            return cfg, unlocked, equipped

        cfg, unlocked, equipped = await self._run_sync(_get_achievements)

        embed = discord.Embed(
            title=f"🏆 Salón de Logros - {interaction.guild.name}",
            description=f"Título equipado actualmente: **{equipped or 'Ninguno'}**\nProgreso: **{len(unlocked)}/{len(ACHIEVEMENTS_CATALOG)}** desbloqueados.",
            color=discord.Color.purple()
        )
        for ach_id, data in ACHIEVEMENTS_CATALOG.items():
            is_unlocked = ach_id in unlocked
            icon = "⭐" if is_unlocked else "🔒"
            embed.add_field(
                name=f"{icon} {data['title']}",
                value=f"{data['description']}\nRecompensa: `{data['reward_cash']:,}` {cfg.currency_symbol} | Título: `[{data['title_reward']}]`",
                inline=False
            )
        await interaction.response.send_message(embed=embed)

    @misiones_group.command(name="titulo", description="Equipa un título honorífico desbloqueado para mostrarlo en el servidor")
    @app_commands.describe(nombre_titulo="Nombre exacto del título a equipar")
    async def titulo(self, interaction: discord.Interaction, nombre_titulo: str) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)
        try:
            await self._run_sync(lambda con: equip_title(con, gid, uid, nombre_titulo.strip()))
            embed = discord.Embed(
                title="🎖️ Título Equipado",
                description=f"A partir de ahora lucirás el título honorífico: **«{nombre_titulo.strip()}»** en este servidor.",
                color=discord.Color.green()
            )
            await interaction.response.send_message(embed=embed)
        except EconomyError as e:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Error", description=str(e), color=discord.Color.red()),
                ephemeral=True
            )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Misiones(bot))
