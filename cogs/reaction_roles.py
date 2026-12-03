"""
cogs/reaction_roles.py - Reaction Roles Cog for DaBot.
Provides reaction-to-role bindings using raw listeners (on_raw_reaction_add/remove),
in-memory L1 cache message filtering, custom vs Unicode emoji normalization,
uncached member resolution, and deletion event cleanup.
"""

from __future__ import annotations

import datetime
from datetime import timezone
import logging
import re
from typing import Optional, Union

import discord
from discord import app_commands
from discord.ext import commands

from utils.reaction_roles_db import (
    get_all_monitored_messages,
    delete_reaction_roles_for_message,
    delete_reaction_roles_for_role,
    get_guild_reaction_roles,
    add_reaction_role,
    delete_reaction_role_by_emoji,
)
from utils.roles_ui import handle_role_selection
from utils.slash_roots import attach_subgroup, detach_subgroup

logger = logging.getLogger("Dabot.ReactionRoles")


def normalize_emoji(emoji: Union[str, discord.PartialEmoji, discord.Emoji]) -> str:
    """
    Normalize any emoji representation into a canonical lookup string.
    - Unicode emojis: clean unicode character (e.g. '🎮').
    - Custom emojis: normalized to standard <:name:id> or <a:name:id>.
    """
    if isinstance(emoji, (discord.PartialEmoji, discord.Emoji)):
        if emoji.id:
            prefix = "a" if getattr(emoji, "animated", False) else ""
            return f"<{prefix}:{emoji.name}:{emoji.id}>"
        return str(emoji.name)

    s = str(emoji).strip()
    # Match custom emoji format <:name:id> or <a:name:id>
    match = re.match(r"^<(a?):([a-zA-Z0-9_]+):(\d+)>$", s)
    if match:
        anim, name, eid = match.groups()
        prefix = "a" if anim else ""
        return f"<{prefix}:{name}:{eid}>"

    return s


class ReactionRoles(commands.Cog):
    """Automatic Reaction-to-Role Assignment and Management."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # In-Memory L1 Cache to avoid SQLite overhead on high-traffic chat
        self._monitored_messages: set[int] = set()

    async def cog_load(self):
        """Hydrate L1 cache with monitored message IDs and attach /roles autoroles subgroup."""
        attach_subgroup(
            self.bot,
            self,
            self.autoroles_group,
            root_name="roles",
            root_description="Paneles de auto-roles y tienda de roles del servidor.",
        )
        try:
            self._monitored_messages = await get_all_monitored_messages(self.bot.db)
            logger.info(f"Hydrated reaction-role L1 cache with {len(self._monitored_messages)} messages.")
        except Exception as e:
            logger.error(f"Error hydrating reaction role cache: {e}")

    # =========================================================================
    # Raw Reaction Listeners
    # =========================================================================

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        """Triggered when any user reacts to a message in any guild."""
        if not payload.guild_id:
            return

        # O(1) in-memory filter: skip normal messages immediately
        if payload.message_id not in self._monitored_messages:
            return

        # Ignore bot reactions
        if self.bot.user and payload.user_id == self.bot.user.id:
            return

        guild = self.bot.get_guild(payload.guild_id)
        if not guild:
            return

        # Resolve member (uncached member handling)
        member = payload.member
        if not member:
            member = guild.get_member(payload.user_id)
        if not member:
            try:
                member = await guild.fetch_member(payload.user_id)
            except (discord.NotFound, discord.HTTPException):
                return

        if member.bot:
            return

        # Match emoji in database
        role_id = await self._find_matching_role(payload.message_id, payload.emoji)
        if not role_id:
            return

        role = guild.get_role(role_id)
        if not role:
            return

        # Hierarchy & permission check
        me = guild.me or guild.get_member(self.bot.user.id)
        if not me or not me.guild_permissions.manage_roles or role >= me.top_role or role.managed:
            return

        if role not in member.roles:
            try:
                await member.add_roles(role, reason="Reaction Role: Reacción añadida")
            except Exception as e:
                logger.debug(f"Failed to add reaction role {role.name} to {member}: {e}")

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent):
        """Triggered when any user removes a reaction."""
        if not payload.guild_id:
            return

        # O(1) in-memory filter
        if payload.message_id not in self._monitored_messages:
            return

        if self.bot.user and payload.user_id == self.bot.user.id:
            return

        guild = self.bot.get_guild(payload.guild_id)
        if not guild:
            return

        # Discord NEVER provides payload.member on reaction remove!
        member = guild.get_member(payload.user_id)
        if not member:
            try:
                member = await guild.fetch_member(payload.user_id)
            except (discord.NotFound, discord.HTTPException):
                return

        if member.bot:
            return

        role_id = await self._find_matching_role(payload.message_id, payload.emoji)
        if not role_id:
            return

        role = guild.get_role(role_id)
        if not role:
            return

        me = guild.me or guild.get_member(self.bot.user.id)
        if not me or not me.guild_permissions.manage_roles or role >= me.top_role or role.managed:
            return

        if role in member.roles:
            try:
                await member.remove_roles(role, reason="Reaction Role: Reacción retirada")
            except Exception as e:
                logger.debug(f"Failed to remove reaction role {role.name} from {member}: {e}")

    async def _find_matching_role(self, message_id: int, partial_emoji: discord.PartialEmoji) -> Optional[int]:
        """Fuzzy and exact emoji matcher against the reaction_roles table."""
        # 1. Try exact match using string
        norm = normalize_emoji(partial_emoji)
        row = await self.bot.db.fetch(
            "SELECT role_id FROM reaction_roles WHERE message_id = ? AND emoji = ? LIMIT 1",
            message_id, norm
        )
        if row:
            return row[0]

        # 2. If custom emoji, match by emoji ID or name:id
        if partial_emoji.id:
            row = await self.bot.db.fetch(
                """SELECT role_id FROM reaction_roles
                   WHERE message_id = ? AND (emoji LIKE ? OR emoji = ?) LIMIT 1""",
                message_id, f"%:{partial_emoji.id}>", str(partial_emoji.id)
            )
            if row:
                return row[0]

        # 3. If unicode, match by emoji name
        if partial_emoji.name:
            row = await self.bot.db.fetch(
                "SELECT role_id FROM reaction_roles WHERE message_id = ? AND emoji = ? LIMIT 1",
                message_id, partial_emoji.name
            )
            if row:
                return row[0]

        return None

    # =========================================================================
    # Deletion & Role Cleanup Listeners
    # =========================================================================

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent):
        """Purge bindings when a message containing reaction roles is deleted."""
        if payload.message_id in self._monitored_messages:
            await delete_reaction_roles_for_message(self.bot.db, payload.message_id)
            self._monitored_messages.discard(payload.message_id)
            logger.info(f"Purged reaction roles for deleted message {payload.message_id}.")

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent):
        """Purge bindings for bulk-deleted messages."""
        for msg_id in payload.message_ids:
            if msg_id in self._monitored_messages:
                await delete_reaction_roles_for_message(self.bot.db, msg_id)
                self._monitored_messages.discard(msg_id)

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role):
        """Purge bindings when a linked role is deleted from the server."""
        await delete_reaction_roles_for_role(self.bot.db, role.id)

    # =========================================================================
    # Slash / Hybrid Group: /rr & /reactionrole
    # =========================================================================

    @commands.group(name="rr", aliases=["reactionrole", "rolesreaccion"], description="🎭 Configuración de Reaction Roles.")
    @commands.has_permissions(manage_roles=True)
    async def rr(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            embed = discord.Embed(
                title="🎭 Comandos de Reaction Roles",
                description=(
                    "`/rr add <message_id> <canal> <emoji> <rol>` — Vincular un rol a una reacción\n"
                    "`/rr remove <message_id> <emoji>` — Desvincular reacción\n"
                    "`/rr list` — Ver mapeos activos en este servidor\n"
                    "`/rr clear <message_id>` — Eliminar todos los mapeos de un mensaje"
                ),
                color=discord.Color.purple(),
            )
            await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # 1. /rr add
    # -------------------------------------------------------------------------
    @rr.command(name="add", description="Vincular un emoji y rol a un mensaje existente.")
    @commands.has_permissions(manage_roles=True)
    @app_commands.describe(
        message_id="ID del mensaje donde se reaccionará",
        canal="Canal donde se encuentra el mensaje",
        emoji="Emoji a reaccionar (Unicode o del servidor)",
        rol="Rol de Discord a asignar",
    )
    async def rr_add(
        self,
        ctx: commands.Context,
        message_id: str,
        canal: discord.TextChannel,
        emoji: str,
        rol: discord.Role,
    ):
        try:
            msg_id = int(message_id.strip())
        except Exception:
            await ctx.send("❌ ID de mensaje no válida.", ephemeral=True)
            return

        gid = ctx.guild.id
        me = ctx.guild.me or ctx.guild.get_member(self.bot.user.id)
        if not me or not me.guild_permissions.manage_roles:
            await ctx.send("❌ El bot no tiene el permiso `Gestionar Roles`.", ephemeral=True)
            return

        if rol >= me.top_role:
            await ctx.send("❌ El rol seleccionado está por encima o al mismo nivel que el rol del bot.", ephemeral=True)
            return

        if rol.managed:
            await ctx.send("❌ No se pueden asignar roles gestionados por integraciones o Nitro.", ephemeral=True)
            return

        # Fetch message in channel
        try:
            target_msg = await canal.fetch_message(msg_id)
        except Exception:
            await ctx.send(f"❌ No se pudo encontrar el mensaje `{msg_id}` en el canal {canal.mention}.", ephemeral=True)
            return

        norm_emoji = normalize_emoji(emoji)

        # React on the message to initialize counter
        try:
            # If standard <:name:id> format, extract partial or use as is
            await target_msg.add_reaction(emoji.strip())
        except Exception as e:
            logger.debug(f"Could not react to message: {e}")

        # Save to database
        await add_reaction_role(self.bot.db, gid, canal.id, msg_id, norm_emoji, rol.id)
        self._monitored_messages.add(msg_id)

        embed = discord.Embed(
            title="✅ Reaction Role Configurado",
            description=(
                f"Se ha vinculado correctamente el rol {rol.mention}.\n\n"
                f"• **Mensaje:** [Ir al mensaje]({target_msg.jump_url}) (`{msg_id}`)\n"
                f"• **Canal:** {canal.mention}\n"
                f"• **Emoji:** {emoji}\n"
                f"• **Rol otorgado:** {rol.mention}"
            ),
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # 2. /rr remove
    # -------------------------------------------------------------------------
    @rr.command(name="remove", description="Eliminar la vinculación de un emoji en un mensaje.")
    @commands.has_permissions(manage_roles=True)
    @app_commands.describe(
        message_id="ID del mensaje",
        emoji="Emoji a desvincular",
    )
    async def rr_remove(self, ctx: commands.Context, message_id: str, emoji: str):
        try:
            msg_id = int(message_id.strip())
        except Exception:
            await ctx.send("❌ ID de mensaje no válida.", ephemeral=True)
            return

        gid = ctx.guild.id
        norm_emoji = normalize_emoji(emoji)
        await delete_reaction_role_by_emoji(self.bot.db, gid, msg_id, norm_emoji)

        # Check if any bindings remain for msg_id
        rem = await self.bot.db.fetch("SELECT 1 FROM reaction_roles WHERE message_id = ?", msg_id)
        if not rem:
            self._monitored_messages.discard(msg_id)

        embed = discord.Embed(
            title="🗑️ Reaction Role Eliminado",
            description=f"Se ha desvinculado el emoji {emoji} del mensaje `{msg_id}`.",
            color=discord.Color.orange(),
        )
        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # 3. /rr list
    # -------------------------------------------------------------------------
    @rr.command(name="list", description="Ver todos los Reaction Roles configurados en este servidor.")
    @commands.has_permissions(manage_roles=True)
    async def rr_list(self, ctx: commands.Context):
        gid = ctx.guild.id
        rows = await get_guild_reaction_roles(self.bot.db, gid)

        if not rows:
            await ctx.send("ℹ️ No hay Reaction Roles configurados en este servidor actualmente.", ephemeral=True)
            return

        embed = discord.Embed(
            title="🎭 Reaction Roles Activos en el Servidor",
            color=discord.Color.purple(),
            timestamp=datetime.datetime.now(timezone.utc),
        )

        # Group by channel & message_id
        grouped: dict[int, list[dict]] = {}
        for r in rows:
            grouped.setdefault(r["message_id"], []).append(r)

        for m_id, items in list(grouped.items())[:10]:
            ch_id = items[0]["channel_id"]
            lines = [f"• {it['emoji']} ➔ <@&{it['role_id']}> (`ID: {it['id']}`)" for it in items]
            embed.add_field(
                name=f"📍 Canal <#{ch_id}> · Mensaje `{m_id}`",
                value="\n".join(lines),
                inline=False,
            )

        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # 4. /rr clear
    # -------------------------------------------------------------------------
    @rr.command(name="clear", description="Eliminar todas las vinculaciones de roles de un mensaje.")
    @commands.has_permissions(manage_roles=True)
    @app_commands.describe(message_id="ID del mensaje a limpiar")
    async def rr_clear(self, ctx: commands.Context, message_id: str):
        try:
            msg_id = int(message_id.strip())
        except Exception:
            await ctx.send("❌ ID de mensaje no válida.", ephemeral=True)
            return

        await delete_reaction_roles_for_message(self.bot.db, msg_id)
        self._monitored_messages.discard(msg_id)

        embed = discord.Embed(
            title="🧹 Reaction Roles Limpiados",
            description=f"Se han eliminado todos los Reaction Roles vinculados al mensaje `{msg_id}`.",
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed)

    # =========================================================================
    # Auto-Roles Interactivos (Botones y Menús Desplegables)
    # =========================================================================

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.type != discord.InteractionType.component:
            return

        custom_id = interaction.data.get("custom_id", "")

        # 1. Manejo de botones de rol: dabot:btnrole:<id>, rr_<id>, dabot:role:<id>
        role_id: Optional[int] = None
        if custom_id.startswith("dabot:btnrole:") or custom_id.startswith("dabot:role:"):
            parts = custom_id.split(":")
            if parts[-1].isdigit():
                role_id = int(parts[-1])
        elif custom_id.startswith("rr_"):
            raw_id = custom_id[3:]
            if raw_id.isdigit():
                role_id = int(raw_id)

        if role_id is not None:
            guild = interaction.guild
            if not guild:
                return

            role = guild.get_role(role_id)
            if not role:
                await interaction.response.send_message("❌ El rol asociado ya no existe en este servidor.", ephemeral=True)
                return

            bot_member = guild.me
            if not bot_member.guild_permissions.manage_roles or role >= bot_member.top_role:
                await interaction.response.send_message(
                    "❌ No tengo permisos suficientes para asignarte este rol (debe estar por debajo del rol más alto de Dabot).",
                    ephemeral=True
                )
                return

            member = interaction.user
            if not isinstance(member, discord.Member):
                member = guild.get_member(interaction.user.id)
            if not member:
                return

            if role in member.roles:
                try:
                    await member.remove_roles(role, reason="Auto-rol interactivo por botón (Dabot)")
                    await interaction.response.send_message(f"❌ Se te ha retirado el rol **{role.name}**.", ephemeral=True)
                except Exception as e:
                    await interaction.response.send_message(f"❌ Error al retirar el rol: {e}", ephemeral=True)
            else:
                try:
                    await member.add_roles(role, reason="Auto-rol interactivo por botón (Dabot)")
                    await interaction.response.send_message(f"✅ Se te ha asignado el rol **{role.name}**.", ephemeral=True)
                except Exception as e:
                    await interaction.response.send_message(f"❌ Error al asignar el rol: {e}", ephemeral=True)

        # 2. Manejo de select menu de roles heredado (utils/roles_ui.py)
        elif custom_id.startswith("dabot:roleselect"):
            values = interaction.data.get("values", [])
            await handle_role_selection(interaction, values)

        # 3. Manejo de select menu de roles: dabot:selectrole
        elif custom_id == "dabot:selectrole":
            values = interaction.data.get("values", [])
            guild = interaction.guild
            if not guild:
                return
            member = interaction.user if isinstance(interaction.user, discord.Member) else guild.get_member(interaction.user.id)
            if not member:
                return

            added = []
            removed = []
            bot_member = guild.me

            for val in values:
                try:
                    role_id = int(val)
                    role = guild.get_role(role_id)
                    if not role or role >= bot_member.top_role:
                        continue
                    if role in member.roles:
                        await member.remove_roles(role, reason="Auto-rol interactivo por menú (Dabot)")
                        removed.append(role.name)
                    else:
                        await member.add_roles(role, reason="Auto-rol interactivo por menú (Dabot)")
                        added.append(role.name)
                except Exception:
                    pass

            lines = []
            if added:
                lines.append(f"✅ Asignados: **{', '.join(added)}**")
            if removed:
                lines.append(f"❌ Retirados: **{', '.join(removed)}**")
            await interaction.response.send_message("\n".join(lines) or "Sin cambios de roles.", ephemeral=True)

    # Subgrupo /roles autoroles
    autoroles_group = app_commands.Group(
        name="autoroles",
        description="Crea paneles de auto-asignación de roles por botones o menús desplegables.",
    )

    async def cog_unload(self):
        detach_subgroup(self.bot, "roles", "autoroles")

    @autoroles_group.command(name="botones", description="Crea un mensaje con botones para que los miembros elijan sus roles.")
    @app_commands.checks.has_permissions(manage_roles=True)
    @app_commands.describe(
        titulo="Título del panel (ej: Roles de Notificaciones)",
        descripcion="Descripción o instrucciones para los miembros",
        rol1="Primer rol",
        rol2="Segundo rol (opcional)",
        rol3="Tercer rol (opcional)",
        rol4="Cuarto rol (opcional)",
        rol5="Quinto rol (opcional)",
    )
    async def autoroles_botones(
        self,
        interaction: discord.Interaction,
        titulo: str,
        descripcion: str,
        rol1: discord.Role,
        rol2: Optional[discord.Role] = None,
        rol3: Optional[discord.Role] = None,
        rol4: Optional[discord.Role] = None,
        rol5: Optional[discord.Role] = None,
    ):
        roles = [r for r in [rol1, rol2, rol3, rol4, rol5] if r is not None]
        if not roles:
            await interaction.response.send_message("❌ Debes especificar al menos un rol.", ephemeral=True)
            return

        embed = discord.Embed(
            title=f"🎭 {titulo}",
            description=f"{descripcion}\n\n*Haz clic en los botones de abajo para asignarte o quitarte los roles.*",
            color=discord.Color.from_rgb(0, 255, 136),
        )
        embed.set_footer(text="Dabot · Sistema de Auto-roles")

        view = discord.ui.View(timeout=None)
        for r in roles:
            view.add_item(discord.ui.Button(
                label=r.name[:80],
                style=discord.ButtonStyle.secondary,
                custom_id=f"dabot:btnrole:{r.id}",
            ))

        await interaction.channel.send(embed=embed, view=view)
        await interaction.response.send_message("✅ Panel de auto-roles por botones creado con éxito.", ephemeral=True)

    @autoroles_group.command(name="menu", description="Crea un mensaje con un menú desplegable para elegir roles.")
    @app_commands.checks.has_permissions(manage_roles=True)
    @app_commands.describe(
        titulo="Título del panel (ej: Elige tus Juegos)",
        descripcion="Descripción o instrucciones",
        rol1="Primer rol",
        rol2="Segundo rol (opcional)",
        rol3="Tercer rol (opcional)",
        rol4="Cuarto rol (opcional)",
        rol5="Quinto rol (opcional)",
    )
    async def autoroles_menu(
        self,
        interaction: discord.Interaction,
        titulo: str,
        descripcion: str,
        rol1: discord.Role,
        rol2: Optional[discord.Role] = None,
        rol3: Optional[discord.Role] = None,
        rol4: Optional[discord.Role] = None,
        rol5: Optional[discord.Role] = None,
    ):
        roles = [r for r in [rol1, rol2, rol3, rol4, rol5] if r is not None]
        if not roles:
            await interaction.response.send_message("❌ Debes especificar al menos un rol.", ephemeral=True)
            return

        embed = discord.Embed(
            title=f"📋 {titulo}",
            description=f"{descripcion}\n\n*Usa el menú desplegable para elegir tus roles.*",
            color=discord.Color.from_rgb(0, 255, 136),
        )
        embed.set_footer(text="Dabot · Sistema de Auto-roles")

        view = discord.ui.View(timeout=None)
        options = [
            discord.SelectOption(
                label=r.name[:100],
                value=str(r.id),
                description=f"Asignar o retirar @{r.name}"[:100],
            )
            for r in roles
        ]
        select = discord.ui.Select(
            placeholder="Selecciona uno o más roles...",
            min_values=1,
            max_values=len(options),
            options=options,
            custom_id="dabot:selectrole",
        )
        view.add_item(select)

        await interaction.channel.send(embed=embed, view=view)
        await interaction.response.send_message("✅ Panel de auto-roles por menú creado con éxito.", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(ReactionRoles(bot))
