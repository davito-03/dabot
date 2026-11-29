"""
cogs/giveaways.py - Full Giveaway System & Decoupled Web Dashboard Sync for DaBot.
Provides persistent GiveawayView buttons, background countdown loop, level and role requirements,
dual-mode reaction listener (🎉), multi-winner draw, rerolls, and web dashboard API synchronization.
"""

from __future__ import annotations

import datetime
from datetime import timezone
import json
import logging
import random
import re
from typing import Optional, Union

import discord
from discord import app_commands
from discord.ext import commands, tasks

logger = logging.getLogger("Dabot.Giveaways")


def parse_duration(duration_str: str) -> Optional[int]:
    """Parse duration string like 10m, 2h, 1d into total seconds."""
    time_units = {"m": 60, "h": 3600, "d": 86400, "s": 1}
    match = re.match(r"^(\d+)([smhd])$", duration_str.strip().lower())
    if not match:
        return None
    amount, unit = match.groups()
    return int(amount) * time_units[unit]


class GiveawayView(discord.ui.View):
    """Persistent interactive view for entering and leaving giveaways."""

    def __init__(self, bot: commands.Bot):
        super().__init__(timeout=None)
        self.bot = bot

    @discord.ui.button(
        label="Enter Giveaway",
        style=discord.ButtonStyle.primary,
        emoji="🎉",
        custom_id="giveaway_enter",
    )
    async def enter_giveaway(self, interaction: discord.Interaction, button: discord.ui.Button):
        # Fetch giveaway from database
        giveaway = await self.bot.db.fetch(
            "SELECT * FROM giveaways WHERE message_id = ? AND ended = 0",
            interaction.message.id,
        )

        if not giveaway:
            await interaction.response.send_message("❌ ¡Este sorteo ya ha finalizado!", ephemeral=True)
            return

        giveaway_id, guild_id, channel_id, message_id, prize, winners_count, end_time, host_id, requirements, participants_json, ended = giveaway

        try:
            participants = json.loads(participants_json) if participants_json else []
        except Exception:
            participants = []

        try:
            reqs = json.loads(requirements) if requirements else {}
        except Exception:
            reqs = {}

        # 1. Check Level requirement
        if reqs.get("min_level"):
            min_lvl = int(reqs["min_level"])
            level_data = await self.bot.db.fetch(
                "SELECT level FROM guild_levels WHERE guild_id = ? AND user_id = ?",
                interaction.guild.id, interaction.user.id
            )
            user_level = level_data[0] if level_data else 0
            if user_level < min_lvl:
                await interaction.response.send_message(
                    f"❌ Necesitas ser nivel **{min_lvl}** o superior para participar (tu nivel actual es **{user_level}**).",
                    ephemeral=True,
                )
                return

        # 2. Check Role requirement
        if reqs.get("required_role"):
            role_id = int(reqs["required_role"])
            member = interaction.guild.get_member(interaction.user.id)
            if not member or not any(r.id == role_id for r in member.roles):
                await interaction.response.send_message(
                    f"❌ Necesitas tener el rol <@&{role_id}> para participar en este sorteo.",
                    ephemeral=True,
                )
                return

        # 3. Check duplicate entry
        if interaction.user.id in participants:
            await interaction.response.send_message(
                "❌ ¡Ya estás participando en este sorteo! Usa el botón **Leave Giveaway** si deseas retirarte.",
                ephemeral=True,
            )
            return

        # Add participant
        participants.append(interaction.user.id)
        await self.bot.db.execute(
            "UPDATE giveaways SET participants = ? WHERE id = ?",
            json.dumps(participants), giveaway_id
        )

        # Update embed
        embed = interaction.message.embeds[0]
        for i, field in enumerate(embed.fields):
            if field.name == "🎟️ Entries":
                embed.set_field_at(i, name="🎟️ Entries", value=f"**{len(participants)}**", inline=True)
                break

        button.label = f"Enter Giveaway ({len(participants)})"
        try:
            await interaction.message.edit(embed=embed, view=self)
        except Exception:
            pass

        await interaction.response.send_message(
            f"✅ ¡Has entrado al sorteo por **{prize}**! ¡Mucha suerte! 🍀",
            ephemeral=True,
        )

        # DM confirmation
        try:
            end_dt = datetime.datetime.fromisoformat(end_time)
            end_ts = int(end_dt.timestamp())
            dm_embed = discord.Embed(
                title="🎉 ¡Entrada Confirmada al Sorteo!",
                description=(
                    f"Has entrado al sorteo por **{prize}**.\n\n"
                    f"⏰ **Finaliza:** <t:{end_ts}:R>\n"
                    f"📍 **Servidor:** **{interaction.guild.name}**"
                ),
                color=discord.Color.from_rgb(88, 101, 242),
            )
            await interaction.user.send(embed=dm_embed)
        except Exception:
            pass

    @discord.ui.button(
        label="Leave Giveaway",
        style=discord.ButtonStyle.danger,
        emoji="❌",
        custom_id="giveaway_leave",
    )
    async def leave_giveaway(self, interaction: discord.Interaction, button: discord.ui.Button):
        giveaway = await self.bot.db.fetch(
            "SELECT * FROM giveaways WHERE message_id = ? AND ended = 0",
            interaction.message.id,
        )

        if not giveaway:
            await interaction.response.send_message("❌ ¡Este sorteo ya ha finalizado!", ephemeral=True)
            return

        giveaway_id, guild_id, channel_id, message_id, prize, winners_count, end_time, host_id, requirements, participants_json, ended = giveaway

        try:
            participants = json.loads(participants_json) if participants_json else []
        except Exception:
            participants = []

        if interaction.user.id not in participants:
            await interaction.response.send_message("❌ No estás participando en este sorteo.", ephemeral=True)
            return

        participants.remove(interaction.user.id)
        await self.bot.db.execute(
            "UPDATE giveaways SET participants = ? WHERE id = ?",
            json.dumps(participants), giveaway_id
        )

        # Update embed
        embed = interaction.message.embeds[0]
        for i, field in enumerate(embed.fields):
            if field.name == "🎟️ Entries":
                embed.set_field_at(i, name="🎟️ Entries", value=f"**{len(participants)}**", inline=True)
                break

        for item in self.children:
            if hasattr(item, "custom_id") and item.custom_id == "giveaway_enter":
                item.label = f"Enter Giveaway ({len(participants)})" if len(participants) > 0 else "Enter Giveaway"
                break

        try:
            await interaction.message.edit(embed=embed, view=self)
        except Exception:
            pass

        await interaction.response.send_message("✅ Te has retirado del sorteo.", ephemeral=True)


class Giveaways(commands.Cog):
    """Full Giveaway System with Persistent Controls and Web API Sync."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.check_giveaways.start()

    async def cog_load(self):
        # Register persistent view so buttons function across restarts
        self.bot.add_view(GiveawayView(self.bot))

    def cog_unload(self):
        self.check_giveaways.cancel()

    # =========================================================================
    # Background Countdown & Web Dashboard Sync Loop
    # =========================================================================

    @tasks.loop(seconds=30)
    async def check_giveaways(self):
        """Check for giveaways that need to end or unposted giveaways created via Dashboard API."""
        if self.bot.is_closed():
            return
        try:
            # 1. Sync unposted giveaways created via web dashboard (message_id = 0)
            unposted = await self.bot.db.fetch_all(
                """SELECT id, guild_id, channel_id, prize, winners_count, end_time, host_id, requirements
                   FROM giveaways WHERE message_id = 0 AND ended = 0"""
            )
            for g in unposted:
                g_id, g_guild_id, g_channel_id, g_prize, g_winners, g_end_time, g_host_id, g_reqs = g
                guild = self.bot.get_guild(g_guild_id)
                if not guild:
                    continue
                channel = guild.get_channel(g_channel_id)
                if not channel or not isinstance(channel, discord.TextChannel):
                    continue

                try:
                    end_dt = datetime.datetime.fromisoformat(g_end_time)
                except Exception:
                    end_dt = datetime.datetime.now(timezone.utc) + datetime.timedelta(hours=1)

                end_ts = int(end_dt.timestamp())
                embed = discord.Embed(
                    title=f"🎉 {g_prize}",
                    description=(
                        f"¡Haz clic en el botón inferior para participar!\n\n"
                        f"⏰ **Finaliza:** <t:{end_ts}:R>\n"
                        f"🏆 **Ganadores:** {g_winners}\n"
                        f"🎯 **Organizado por:** <@{g_host_id}>"
                    ),
                    color=discord.Color.from_rgb(88, 101, 242),
                    timestamp=end_dt,
                )

                try:
                    reqs_dict = json.loads(g_reqs) if g_reqs else {}
                except Exception:
                    reqs_dict = {}

                req_parts = []
                if reqs_dict.get("min_level"):
                    req_parts.append(f"Nivel {reqs_dict['min_level']}+")
                if reqs_dict.get("required_role"):
                    req_parts.append(f"<@&{reqs_dict['required_role']}>")
                if req_parts:
                    embed.add_field(name="📋 Requisitos", value=", ".join(req_parts), inline=True)

                embed.add_field(name="🎟️ Entries", value="0", inline=True)
                embed.set_footer(text="Organizado desde el panel de control • Finaliza")

                view = GiveawayView(self.bot)
                msg = await channel.send(embed=embed, view=view)
                await self.bot.db.execute("UPDATE giveaways SET message_id = ? WHERE id = ?", msg.id, g_id)
                logger.info(f"Synchronized unposted giveaway #{g_id} to channel {channel.name}.")

            # 2. Check due giveaways to end
            now_iso = datetime.datetime.now(timezone.utc).isoformat()
            due_giveaways = await self.bot.db.fetch_all(
                "SELECT * FROM giveaways WHERE ended = 0 AND end_time <= ?",
                now_iso
            )
            for g_data in due_giveaways:
                await self.end_giveaway(g_data)

        except Exception as e:
            if not self.bot.is_closed():
                logger.error(f"Error in check_giveaways task: {e}")

    @check_giveaways.before_loop
    async def before_check_giveaways(self):
        await self.bot.wait_until_ready()

    # =========================================================================
    # Dual-Mode Reaction Listener (🎉)
    # =========================================================================

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        """Dual-mode: also permit entering a giveaway by reacting with 🎉."""
        if str(payload.emoji.name) != "🎉":
            return
        if self.bot.user and payload.user_id == self.bot.user.id:
            return

        giveaway = await self.bot.db.fetch(
            "SELECT * FROM giveaways WHERE message_id = ? AND ended = 0",
            payload.message_id
        )
        if not giveaway:
            return

        giveaway_id, guild_id, channel_id, message_id, prize, winners_count, end_time, host_id, requirements, participants_json, ended = giveaway

        try:
            participants = json.loads(participants_json) if participants_json else []
        except Exception:
            participants = []

        if payload.user_id in participants:
            return

        # Requirements check
        try:
            reqs = json.loads(requirements) if requirements else {}
        except Exception:
            reqs = {}

        if reqs.get("min_level"):
            min_lvl = int(reqs["min_level"])
            level_data = await self.bot.db.fetch(
                "SELECT level FROM guild_levels WHERE guild_id = ? AND user_id = ?",
                guild_id, payload.user_id
            )
            user_level = level_data[0] if level_data else 0
            if user_level < min_lvl:
                return

        if reqs.get("required_role"):
            role_id = int(reqs["required_role"])
            guild = self.bot.get_guild(guild_id)
            if guild:
                member = payload.member or guild.get_member(payload.user_id)
                if not member or not any(r.id == role_id for r in member.roles):
                    return

        # Add participant and update DB
        participants.append(payload.user_id)
        await self.bot.db.execute(
            "UPDATE giveaways SET participants = ? WHERE id = ?",
            json.dumps(participants), giveaway_id
        )

        guild = self.bot.get_guild(guild_id)
        if guild:
            ch = guild.get_channel(channel_id)
            if ch and isinstance(ch, discord.TextChannel):
                try:
                    msg = await ch.fetch_message(message_id)
                    if msg and msg.embeds:
                        embed = msg.embeds[0]
                        for i, field in enumerate(embed.fields):
                            if field.name == "🎟️ Entries":
                                embed.set_field_at(i, name="🎟️ Entries", value=f"**{len(participants)}**", inline=True)
                                break
                        view = GiveawayView(self.bot)
                        for item in view.children:
                            if hasattr(item, "custom_id") and item.custom_id == "giveaway_enter":
                                item.label = f"Enter Giveaway ({len(participants)})"
                                break
                        await msg.edit(embed=embed, view=view)
                except Exception:
                    pass

    # =========================================================================
    # Giveaway Finalization & Winner Selection
    # =========================================================================

    async def end_giveaway(self, giveaway_data: Union[tuple, int, str]) -> bool:
        """End a giveaway, pick winners, update embed, announce in channel, and DM winners."""
        if isinstance(giveaway_data, (int, str)):
            row = await self.bot.db.fetch("SELECT * FROM giveaways WHERE id = ? OR message_id = ?", giveaway_data, giveaway_data)
            if not row:
                return False
            giveaway_data = row

        (
            giveaway_id, guild_id, channel_id, message_id, prize,
            winners_count, end_time, host_id, requirements, participants_json, ended
        ) = giveaway_data

        guild = self.bot.get_guild(guild_id)
        if not guild:
            return False

        channel = guild.get_channel(channel_id)
        if not channel or not isinstance(channel, discord.TextChannel):
            return False

        try:
            message = await channel.fetch_message(message_id)
        except Exception:
            message = None

        # Parse participants
        try:
            participants = json.loads(participants_json) if participants_json else []
        except Exception:
            participants = []

        # Select winners
        if len(participants) == 0:
            winners = []
        elif len(participants) <= winners_count:
            winners = participants[:]
        else:
            winners = random.sample(participants, winners_count)

        # Mark ended in database
        await self.bot.db.execute("UPDATE giveaways SET ended = 1 WHERE id = ?", giveaway_id)

        # Update embed
        embed = discord.Embed(
            title=f"🎉 {prize}",
            description="**🏁 ¡Sorteo Finalizado!**",
            color=discord.Color.red(),
            timestamp=datetime.datetime.now(timezone.utc),
        )
        embed.add_field(name="🎯 Organizado por", value=f"<@{host_id}>", inline=True)
        embed.add_field(name="🎟️ Total Participantes", value=f"**{len(participants)}**", inline=True)

        if winners:
            winner_mentions = [f"<@{w}>" for w in winners]
            embed.add_field(name="🏆 Ganadores", value="\n".join(winner_mentions), inline=False)
        else:
            embed.add_field(name="🏆 Ganadores", value="No hubo participantes válidos", inline=False)

        embed.set_footer(text="Sorteo finalizado")

        if message:
            try:
                await message.edit(embed=embed, view=None)
            except Exception:
                pass

        # Channel announcement
        if winners:
            winner_mentions = [f"<@{w}>" for w in winners]
            await channel.send(f"🎉 ¡Felicidades {', '.join(winner_mentions)}! ¡Has ganado **{prize}**!")

            # DM winners through abuse guard
            for winner_id in winners:
                user = guild.get_member(winner_id)
                if user:
                    try:
                        from utils.abuse import guard as abuse_guard
                        ag = abuse_guard(self.bot)
                        prize_text = str(prize or "")
                        if ag and not await ag.allow_outbound(
                            guild=guild,
                            actor_id=host_id,
                            dest_id=winner_id,
                            text=prize_text,
                            kind="giveaway_dm",
                        ):
                            continue
                        dm_embed = discord.Embed(
                            title="🎉🏆 ¡Has Ganado un Sorteo!",
                            description=f"¡Felicidades! Has ganado **{prize}** en **{guild.name}**!",
                            color=discord.Color.gold(),
                            timestamp=datetime.datetime.now(timezone.utc),
                        )
                        dm_embed.set_footer(text=f"Organizado por miembro #{host_id}")
                        await user.send(embed=dm_embed)
                    except Exception:
                        pass

        return True

    async def reroll_giveaway(self, message_id_or_id: Union[int, str], winners_count: Optional[int] = None) -> list[int]:
        """Reroll winners for an ended giveaway."""
        giveaway = await self.bot.db.fetch(
            "SELECT * FROM giveaways WHERE message_id = ? OR id = ?",
            message_id_or_id, message_id_or_id
        )
        if not giveaway:
            return []

        giveaway_id, guild_id, channel_id, msg_id, prize, orig_winners, end_time, host_id, requirements, participants_json, ended = giveaway
        count = winners_count or orig_winners

        try:
            participants = json.loads(participants_json) if participants_json else []
        except Exception:
            participants = []

        if not participants:
            return []

        winners = participants[:] if len(participants) <= count else random.sample(participants, count)
        return winners

    # =========================================================================
    # Slash / Hybrid Group: /giveaway
    # =========================================================================

    @commands.hybrid_group(name="giveaway", aliases=["g"], description="🎉 Sistema de sorteos de la comunidad.")
    async def giveaway(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            embed = discord.Embed(
                title="🎉 Comandos de Sorteos",
                description=(
                    "`/giveaway start <duración> <ganadores> <premio>` — Iniciar un nuevo sorteo\n"
                    "`/giveaway end <msg_id>` — Finalizar sorteo antes de tiempo\n"
                    "`/giveaway reroll <msg_id>` — Elegir nuevos ganadores aleatorios\n"
                    "`/giveaway list` — Ver sorteos activos en el servidor\n"
                    "`/giveaway info <msg_id>` — Información detallada de un sorteo"
                ),
                color=discord.Color.purple(),
            )
            await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # 1. /giveaway start
    # -------------------------------------------------------------------------
    @giveaway.command(name="start", description="Iniciar un nuevo sorteo en el canal.")
    @commands.has_permissions(manage_guild=True)
    @app_commands.describe(
        duration="Duración del sorteo (ej: 10m, 2h, 1d)",
        winners="Número de ganadores a elegir",
        prize="Premio que se sorteará",
        min_level="Nivel mínimo requerido en el servidor (opcional)",
        required_role="Rol necesario para participar (opcional)",
    )
    async def giveaway_start(
        self,
        ctx: commands.Context,
        duration: str,
        winners: int,
        prize: str,
        min_level: int = 0,
        required_role: Optional[discord.Role] = None,
    ):
        secs = parse_duration(duration)
        if not secs or secs < 10:
            await ctx.send("❌ Formato de duración inválido o demasiado corto. Usa: `10m`, `2h`, `1d`.", ephemeral=True)
            return

        if winners < 1 or winners > 25:
            await ctx.send("❌ El número de ganadores debe estar entre 1 y 25.", ephemeral=True)
            return

        now = datetime.datetime.now(timezone.utc)
        end_time = now + datetime.timedelta(seconds=secs)
        end_ts = int(end_time.timestamp())

        reqs = {}
        req_parts = []
        if min_level > 0:
            reqs["min_level"] = min_level
            req_parts.append(f"Nivel {min_level}+")
        if required_role:
            reqs["required_role"] = required_role.id
            req_parts.append(required_role.mention)

        embed = discord.Embed(
            title=f"🎉 {prize}",
            description=(
                f"¡Haz clic en el botón inferior para participar!\n\n"
                f"⏰ **Finaliza:** <t:{end_ts}:R> (<t:{end_ts}:f>)\n"
                f"🏆 **Ganadores:** {winners}\n"
                f"🎯 **Organizado por:** {ctx.author.mention}"
            ),
            color=discord.Color.from_rgb(88, 101, 242),
            timestamp=end_time,
        )

        if req_parts:
            embed.add_field(name="📋 Requisitos", value=", ".join(req_parts), inline=True)

        embed.add_field(name="🎟️ Entries", value="0", inline=True)
        embed.set_footer(text=f"Duración: {duration} • Finaliza")

        view = GiveawayView(self.bot)
        msg = await ctx.send(embed=embed, view=view)

        # Save to database
        await self.bot.db.execute(
            """INSERT INTO giveaways
               (guild_id, channel_id, message_id, prize, winners_count, end_time, host_id, requirements, participants, ended)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, '[]', 0)""",
            ctx.guild.id, ctx.channel.id, msg.id, prize, winners, end_time.isoformat(), ctx.author.id, json.dumps(reqs)
        )

    # -------------------------------------------------------------------------
    # 2. /giveaway end
    # -------------------------------------------------------------------------
    @giveaway.command(name="end", description="Finalizar un sorteo activo antes de tiempo.")
    @commands.has_permissions(manage_guild=True)
    @app_commands.describe(message_id="ID del mensaje del sorteo")
    async def giveaway_end(self, ctx: commands.Context, message_id: str):
        try:
            msg_id = int(message_id.strip())
        except Exception:
            await ctx.send("❌ ID de mensaje no válido.", ephemeral=True)
            return

        giveaway = await self.bot.db.fetch(
            "SELECT * FROM giveaways WHERE message_id = ? AND guild_id = ? AND ended = 0",
            msg_id, ctx.guild.id
        )
        if not giveaway:
            await ctx.send("❌ No se encontró ningún sorteo activo con esa ID de mensaje.", ephemeral=True)
            return

        await self.end_giveaway(giveaway)
        await ctx.send("✅ Sorteo finalizado exitosamente.")

    # -------------------------------------------------------------------------
    # 3. /giveaway reroll
    # -------------------------------------------------------------------------
    @giveaway.command(name="reroll", description="Elegir un nuevo ganador aleatorio para un sorteo ya finalizado.")
    @commands.has_permissions(manage_guild=True)
    @app_commands.describe(giveaway_id="ID del mensaje del sorteo a re-sortear")
    async def giveaway_reroll(self, ctx: commands.Context, giveaway_id: str):
        try:
            msg_id = int(giveaway_id.strip())
        except Exception:
            await ctx.send("❌ ID de mensaje no válido.", ephemeral=True)
            return

        giveaway = await self.bot.db.fetch(
            "SELECT * FROM giveaways WHERE message_id = ? AND guild_id = ?",
            msg_id, ctx.guild.id
        )
        if not giveaway:
            await ctx.send("❌ No se encontró ningún sorteo con esa ID.", ephemeral=True)
            return

        g_id, guild_id, channel_id, m_id, prize, w_count, end_time, host_id, reqs_json, p_json, ended = giveaway

        if not ended:
            await ctx.send("❌ Este sorteo aún no ha finalizado.", ephemeral=True)
            return

        try:
            participants = json.loads(p_json) if p_json else []
        except Exception:
            participants = []

        if not participants:
            await ctx.send("❌ No hay participantes registrados en este sorteo.", ephemeral=True)
            return

        channel = ctx.guild.get_channel(channel_id)
        previous_winners = set()
        if channel:
            try:
                msg = await channel.fetch_message(m_id)
                if msg and msg.embeds:
                    for field in msg.embeds[0].fields:
                        if field.name == "🏆 Ganadores":
                            matches = re.findall(r"<@!?(\d+)>", field.value)
                            for match_id in matches:
                                previous_winners.add(int(match_id))
            except Exception:
                pass

        valid_participants = [p for p in participants if p not in previous_winners]
        if not valid_participants:
            await ctx.send("❌ No hay suficientes participantes válidos (excluyendo anteriores ganadores) para hacer un reroll.", ephemeral=True)
            return

        new_winner = random.choice(valid_participants)
        
        embed = discord.Embed(
            title="🎉 ¡Nuevo Ganador del Sorteo!",
            description=f"Se ha vuelto a sortear **{prize}**.\n\n🏆 **Nuevo Ganador:** <@{new_winner}>",
            color=discord.Color.gold(),
            timestamp=datetime.datetime.now(timezone.utc),
        )
        embed.set_footer(text=f"Sorteo ID: {m_id}")

        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # 4. /giveaway list
    # -------------------------------------------------------------------------
    class GiveawayPagination(discord.ui.View):
        def __init__(self, embeds: list[discord.Embed]):
            super().__init__(timeout=120)
            self.embeds = embeds
            self.current_page = 0
            self.update_buttons()

        def update_buttons(self):
            self.prev_button.disabled = self.current_page == 0
            self.next_button.disabled = self.current_page == len(self.embeds) - 1

        @discord.ui.button(label="◀", style=discord.ButtonStyle.primary, custom_id="prev_page")
        async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
            self.current_page -= 1
            self.update_buttons()
            await interaction.response.edit_message(embed=self.embeds[self.current_page], view=self)

        @discord.ui.button(label="▶", style=discord.ButtonStyle.primary, custom_id="next_page")
        async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
            self.current_page += 1
            self.update_buttons()
            await interaction.response.edit_message(embed=self.embeds[self.current_page], view=self)

    @giveaway.command(name="list", description="Listar sorteos activos en este servidor.")
    async def giveaway_list(self, ctx: commands.Context):
        giveaways = await self.bot.db.fetch_all(
            "SELECT * FROM giveaways WHERE guild_id = ? AND ended = 0 ORDER BY id DESC",
            ctx.guild.id
        )
        if not giveaways:
            await ctx.send("No hay sorteos activos", ephemeral=True)
            return

        embeds = []
        # Paginate with 5 giveaways per page
        items_per_page = 5
        for i in range(0, len(giveaways), items_per_page):
            chunk = giveaways[i:i + items_per_page]
            embed = discord.Embed(
                title="🎉 Sorteos Activos",
                color=discord.Color.from_rgb(88, 101, 242),
                timestamp=datetime.datetime.now(timezone.utc),
            )
            for g in chunk:
                g_id, g_guild, channel_id, msg_id, prize, w_count, end_time, host_id, reqs_json, p_json, ended = g
                try:
                    p_list = json.loads(p_json) if p_json else []
                except Exception:
                    p_list = []

                try:
                    end_dt = datetime.datetime.fromisoformat(end_time)
                    time_str = f"<t:{int(end_dt.timestamp())}:R>"
                except Exception:
                    time_str = end_time

                embed.add_field(
                    name=f"🎁 {prize}",
                    value=(
                        f"**Participantes:** {len(p_list)}\n"
                        f"**Finaliza:** {time_str}\n"
                        f"**Host:** <@{host_id}>\n"
                        f"**ID:** `{msg_id}`"
                    ),
                    inline=False,
                )
            page_num = (i // items_per_page) + 1
            total_pages = (len(giveaways) + items_per_page - 1) // items_per_page
            embed.set_footer(text=f"Página {page_num}/{total_pages}")
            embeds.append(embed)

        if len(embeds) == 1:
            await ctx.send(embed=embeds[0])
        else:
            view = self.GiveawayPagination(embeds)
            await ctx.send(embed=embeds[0], view=view)

    # -------------------------------------------------------------------------
    # 5. /giveaway info
    # -------------------------------------------------------------------------
    @giveaway.command(name="info", description="Ver información detallada de un sorteo.")
    @app_commands.describe(message_id="ID del mensaje del sorteo")
    async def giveaway_info(self, ctx: commands.Context, message_id: str):
        try:
            msg_id = int(message_id.strip())
        except Exception:
            await ctx.send("❌ ID de mensaje no válido.", ephemeral=True)
            return

        giveaway = await self.bot.db.fetch(
            "SELECT * FROM giveaways WHERE message_id = ? AND guild_id = ?",
            msg_id, ctx.guild.id
        )
        if not giveaway:
            await ctx.send("❌ No se encontró el sorteo especificado.", ephemeral=True)
            return

        g_id, g_guild, channel_id, msg_id_val, prize, w_count, end_time, host_id, reqs_json, p_json, ended = giveaway

        try:
            participants = json.loads(p_json) if p_json else []
        except Exception:
            participants = []

        try:
            reqs = json.loads(reqs_json) if reqs_json else {}
        except Exception:
            reqs = {}

        status = "🏁 Finalizado" if ended else "🟢 Activo"

        try:
            end_dt = datetime.datetime.fromisoformat(end_time)
            end_ts = int(end_dt.timestamp())
            time_str = f"<t:{end_ts}:F>" if ended else f"<t:{end_ts}:R> (<t:{end_ts}:F>)"
        except Exception:
            time_str = end_time

        req_parts = []
        if reqs.get("min_level"):
            req_parts.append(f"Nivel {reqs['min_level']}+")
        if reqs.get("required_role"):
            req_parts.append(f"<@&{reqs['required_role']}>")
        req_str = ", ".join(req_parts) if req_parts else "Ninguno"

        embed = discord.Embed(
            title=f"🎉 Información de Sorteo: {prize}",
            color=discord.Color.gold() if not ended else discord.Color.greyple(),
            timestamp=datetime.datetime.now(timezone.utc),
        )
        embed.add_field(name="📡 Estado", value=status, inline=True)
        embed.add_field(name="🎯 Anfitrión", value=f"<@{host_id}>", inline=True)
        embed.add_field(name="🏆 Ganadores", value=str(w_count), inline=True)
        embed.add_field(name="🎟️ Entradas", value=f"**{len(participants)}**", inline=True)
        embed.add_field(name="⏰ Finalización", value=time_str, inline=True)
        embed.add_field(name="📋 Requisitos", value=req_str, inline=True)
        embed.add_field(name="📍 Canal", value=f"<#{channel_id}>", inline=True)
        embed.add_field(name="🆔 Message ID", value=f"`{msg_id_val}`", inline=True)

        if participants:
            recent = participants[-10:]
            plist = ", ".join(f"<@{p}>" for p in recent)
            if len(participants) > 10:
                plist += f" ... (+{len(participants) - 10} más)"
            embed.add_field(name="👥 Participantes Recientes", value=plist, inline=False)

        await ctx.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Giveaways(bot))
