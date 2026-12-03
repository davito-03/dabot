"""
cogs/titulos.py - Gestión de títulos cosméticos desbloqueados mediante logros.
Paridad completa con /opt/nexo/src/commands/economy/titulos.ts
"""

from __future__ import annotations

import time
import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

logger = logging.getLogger("Dabot.Titulos")

COLOR_PRIMARY = 0x5865F2
COLOR_SUCCESS = 0x57F287
COLOR_DANGER = 0xED4245
COLOR_WARN = 0xFEE75C


class Titulos(commands.Cog):
    """Cog para gestionar y equipar títulos cosméticos conseguidos con logros."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def get_user_titles(self, guild_id: str | int, user_id: str | int) -> list[str]:
        """Obtiene la lista de títulos desbloqueados por un usuario."""
        rows = await self.bot.db.fetch_all(
            "SELECT title_id FROM user_titles WHERE guild_id = ? AND user_id = ?",
            str(guild_id),
            str(user_id),
        )
        return [r[0] for r in rows] if rows else []

    async def get_equipped_title(self, guild_id: str | int, user_id: str | int) -> Optional[str]:
        """Obtiene el título actualmente equipado por el usuario."""
        row = await self.bot.db.fetch(
            "SELECT equipped_title FROM user_title_equipped WHERE guild_id = ? AND user_id = ?",
            str(guild_id),
            str(user_id),
        )
        return row[0] if row and row[0] else None

    async def set_equipped_title(self, guild_id: str | int, user_id: str | int, title: Optional[str]) -> bool:
        """Equipa o desequipa un título cosmético."""
        gid, uid = str(guild_id), str(user_id)
        if not title:
            await self.bot.db.execute(
                "DELETE FROM user_title_equipped WHERE guild_id = ? AND user_id = ?",
                gid,
                uid,
            )
            return True

        unlocked = await self.get_user_titles(gid, uid)
        if title not in unlocked:
            return False

        now_ms = int(time.time() * 1000)
        await self.bot.db.execute(
            """INSERT OR REPLACE INTO user_title_equipped
               (guild_id, user_id, equipped_title, updated_at)
               VALUES (?, ?, ?, ?)""",
            gid,
            uid,
            title,
            now_ms,
        )
        return True

    @commands.hybrid_group(
        name="titulos",
        description="Gestiona y equipa tus títulos cosméticos conseguidos con logros",
    )
    @app_commands.describe(usuario="Ver títulos de otro miembro")
    async def titulos_group(self, ctx: commands.Context, usuario: Optional[discord.Member] = None):
        """Comando base: muestra los títulos desbloqueados y el título activo."""
        await self.ver(ctx, usuario=usuario)

    @titulos_group.command(
        name="ver",
        description="Ver tus títulos desbloqueados",
    )
    @app_commands.describe(usuario="Ver títulos de otro miembro")
    async def ver(self, ctx: commands.Context, usuario: Optional[discord.Member] = None):
        """Consulta los títulos cosméticos disponibles y equipados."""
        if not ctx.guild:
            await ctx.send("Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        target = usuario or ctx.author
        titles = await self.get_user_titles(ctx.guild.id, target.id)
        equipped = await self.get_equipped_title(ctx.guild.id, target.id)

        embed = discord.Embed(
            title=f"🎖️ Títulos Cosméticos · {target.display_name}",
            color=COLOR_PRIMARY,
        )
        if target.display_avatar:
            embed.set_thumbnail(url=target.display_avatar.url)

        desc_lines = [
            f"Título activo: **{equipped or '*(Ninguno equipado)*'}**",
            f"Títulos desbloqueados: **{len(titles)}**\n",
        ]

        if titles:
            for t in titles:
                is_eq = (t == equipped)
                prefix = "⭐" if is_eq else "🔹"
                suffix = " *(Equipado)*" if is_eq else ""
                desc_lines.append(f"{prefix} **{t}**{suffix}")
        else:
            desc_lines.append(
                "No has desbloqueado ningún título todavía. "
                "¡Completa logros con `/misiones vitrina` para conseguirlos!"
            )

        embed.description = "\n".join(desc_lines)
        await ctx.send(embed=embed)

    @titulos_group.command(
        name="equipar",
        description="Equipa un título que hayas desbloqueado",
    )
    @app_commands.describe(titulo="El título que deseas equipar")
    async def equipar(self, ctx: commands.Context, *, titulo: str):
        """Equipa un título desbloqueado para mostrarlo en el perfil."""
        if not ctx.guild:
            await ctx.send("Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        unlocked = await self.get_user_titles(ctx.guild.id, ctx.author.id)
        if titulo not in unlocked:
            embed = discord.Embed(
                title="❌ Título no disponible",
                description=(
                    f"No tienes el título **{titulo}** desbloqueado.\n"
                    "Usa `/misiones vitrina` para consultar qué necesitas para conseguirlo."
                ),
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        success = await self.set_equipped_title(ctx.guild.id, ctx.author.id, titulo)
        if success:
            embed = discord.Embed(
                title="🎖️ Título equipado",
                description=(
                    f"Te has equipado el título **{titulo}**.\n"
                    "Ahora será visible en tu tarjeta de `/eco perfil`."
                ),
                color=COLOR_SUCCESS,
            )
            await ctx.send(embed=embed)
        else:
            embed = discord.Embed(
                title="❌ Error al equipar",
                description="No se pudo equipar el título en este momento.",
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)

    @equipar.autocomplete("titulo")
    async def equipar_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        if not interaction.guild:
            return []
        titles = await self.get_user_titles(interaction.guild.id, interaction.user.id)
        query = current.lower().strip()
        filtered = [t for t in titles if not query or query in t.lower()]
        return [app_commands.Choice(name=t, value=t) for t in filtered[:25]]

    @titulos_group.command(
        name="desequipar",
        description="Quita tu título cosmético equipado",
    )
    async def desequipar(self, ctx: commands.Context):
        """Desequipa el título cosmético activo."""
        if not ctx.guild:
            await ctx.send("Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        current = await self.get_equipped_title(ctx.guild.id, ctx.author.id)
        if not current:
            embed = discord.Embed(
                description="No tienes ningún título equipado actualmente.",
                color=COLOR_WARN,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        await self.set_equipped_title(ctx.guild.id, ctx.author.id, None)
        embed = discord.Embed(
            title="🎖️ Título desequipado",
            description=f"Has quitado tu título **{current}**.",
            color=COLOR_PRIMARY,
        )
        await ctx.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Titulos(bot))
