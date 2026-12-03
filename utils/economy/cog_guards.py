"""utils/economy/cog_guards.py - Non-blocking guild economy checks for Discord cogs."""

from __future__ import annotations

import asyncio
import sqlite3
from typing import Any, Iterable

import discord
from discord.ext import commands

from utils.economy.config import (
    _CACHE,
    GuildEconomyConfig,
    get_guild_config,
    resolve_db_path,
    validate_guild_context,
)


def build_economy_disabled_embed(module_label: str = "economía") -> discord.Embed:
    """Build a standardized embed informing users that economy/game modules are disabled."""
    is_core = module_label.strip().lower() in {"economía", "economia", ""}
    title = "🔴 Sistema Económico Desactivado" if is_core else f"🔴 Sistema de {module_label.capitalize()} Desactivado"
    subject = "economía" if is_core else f"economía y {module_label}"
    embed = discord.Embed(
        title=title,
        description=(
            f"El sistema de **{subject}** está desactivado en este servidor.\n\n"
            "⭐ Un administrador puede activarlo usando `/eco config activado:True` "
            "o desde el panel de control web en **[dabot.davito.es](https://dabot.davito.es)**."
        ),
        color=discord.Color.red(),
    )
    embed.set_footer(text="Dabot Economía • dabot.davito.es")
    return embed


async def get_guild_economy_config_async(bot: Any, guild_id: Any) -> GuildEconomyConfig:
    """Load GuildEconomyConfig without blocking the asyncio event loop on SQLite I/O."""
    gid = validate_guild_context(guild_id)
    cached = _CACHE.get(gid)
    if cached is not None:
        return cached

    db_path = getattr(getattr(bot, "db", None), "db_name", None) or resolve_db_path()

    def _load() -> GuildEconomyConfig:
        con = sqlite3.connect(db_path, timeout=10.0)
        try:
            return get_guild_config(con, gid)
        finally:
            con.close()

    return await asyncio.to_thread(_load)


async def ensure_economy_interaction(
    bot: Any,
    interaction: discord.Interaction,
    *,
    module_label: str = "economía",
    allow_commands: Iterable[str] = (),
) -> bool:
    """Non-blocking check for slash and hybrid-slash invocations."""
    if not interaction.guild_id:
        return True
    cmd_name = interaction.command.name if interaction.command else ""
    if cmd_name and cmd_name in allow_commands:
        return True

    cfg = await get_guild_economy_config_async(bot, interaction.guild_id)
    if cfg.enabled:
        return True

    embed = build_economy_disabled_embed(module_label)
    if not interaction.response.is_done():
        await interaction.response.send_message(embed=embed, ephemeral=True)
    return False


async def ensure_economy_context(
    bot: Any,
    ctx: commands.Context,
    *,
    module_label: str = "economía",
    allow_commands: Iterable[str] = (),
) -> bool:
    """Non-blocking check for prefix/hybrid invocations."""
    if getattr(ctx, "guild", None) is None:
        return True
    if getattr(ctx, "interaction", None) is not None:
        return True
    cmd_name = ctx.command.name if ctx.command else ""
    if cmd_name and cmd_name in allow_commands:
        return True

    cfg = await get_guild_economy_config_async(bot, ctx.guild.id)
    if cfg.enabled:
        return True

    embed = build_economy_disabled_embed(module_label)
    ctx._economy_disabled_replied = True
    try:
        await ctx.reply(embed=embed, delete_after=20, mention_author=False)
    except Exception:
        pass
    return False


class EconomyCogMixin:
    """Shared non-blocking guild economy guard mixin for Discord economy cogs."""

    economy_module_label: str = "economía"
    economy_allow_commands: tuple[str, ...] = ()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await ensure_economy_interaction(
            getattr(self, "bot", None),
            interaction,
            module_label=self.economy_module_label,
            allow_commands=self.economy_allow_commands,
        )

    async def cog_check(self, ctx: commands.Context) -> bool:
        return await ensure_economy_context(
            getattr(self, "bot", None),
            ctx,
            module_label=self.economy_module_label,
            allow_commands=self.economy_allow_commands,
        )
