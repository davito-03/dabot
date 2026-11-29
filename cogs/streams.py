import discord
from discord.ext import commands, tasks
from discord import app_commands
import logging
import datetime
import aiohttp
import asyncio


class Streams(commands.Cog):
    """
    Stream alerts using Discord Presence detection and periodic external polling (Kick / Twitch).
    """
    def __init__(self, bot):
        self.bot = bot
        self.logger = logging.getLogger('Dabot.Streams')
        # Track who we've already notified to avoid spam: {guild_id: {user_id: last_notified_timestamp}}
        self._notified: dict[int, dict[int, float]] = {}
        self._external_notified: dict[str, float] = {}  # key: f"{platform}:{username}" -> ts
        self._cooldown_hours = 6  # Don't notify again within 6 hours
        self._http_session: aiohttp.ClientSession | None = None
        self.check_external_streams.start()

    def cog_unload(self):
        self.check_external_streams.cancel()
        if self._http_session and not self._http_session.closed:
            asyncio.create_task(self._http_session.close())

    stream_group = app_commands.Group(
        name="stream",
        description="Stream alert notifications.",
        default_permissions=discord.Permissions(manage_guild=True)
    )

    @stream_group.command(name="add", description="Track a member's streams and notify in a channel.")
    @app_commands.describe(
        member="The Discord member to track",
        channel="Channel to send stream alerts"
    )
    async def stream_add(self, interaction: discord.Interaction,
                          member: discord.Member,
                          channel: discord.TextChannel):
        await interaction.response.defer(ephemeral=True)

        # Use their Discord username as the "username" for presence-based tracking
        username = str(member.id)

        try:
            await self.bot.db.execute(
                """INSERT INTO stream_alerts (guild_id, channel_id, platform, username, last_notified)
                   VALUES (?, ?, 'discord', ?, NULL)""",
                interaction.guild.id, channel.id, username
            )
        except Exception:
            await interaction.followup.send(f"❌ {member.mention} is already being tracked.", ephemeral=True)
            return

        embed = discord.Embed(
            title="📡 Stream Alert Added",
            description=(
                f"**Member:** {member.mention}\n"
                f"**Channel:** {channel.mention}\n\n"
                f"When {member.display_name} starts streaming on Discord, "
                f"an alert will be sent automatically."
            ),
            color=discord.Color.purple()
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @stream_group.command(name="remove", description="Stop tracking a member's streams.")
    @app_commands.describe(member="The member to stop tracking")
    async def stream_remove(self, interaction: discord.Interaction, member: discord.Member):
        await self.bot.db.execute(
            "DELETE FROM stream_alerts WHERE guild_id = ? AND username = ?",
            interaction.guild.id, str(member.id)
        )
        await interaction.response.send_message(f"✅ Stopped tracking {member.mention}.", ephemeral=True)

    @stream_group.command(name="twitch", description="Avisa cuando un streamer de Twitch inicie directo.")
    @app_commands.describe(
        canal_twitch="Nombre de usuario del canal de Twitch (ej: ibai)",
        canal_discord="Canal donde se publicará el aviso",
    )
    async def stream_twitch(
        self,
        interaction: discord.Interaction,
        canal_twitch: str,
        canal_discord: discord.TextChannel,
    ):
        name = canal_twitch.strip().lower()
        try:
            await self.bot.db.execute(
                """INSERT INTO stream_alerts (guild_id, channel_id, platform, username, last_notified)
                   VALUES (?, ?, 'twitch', ?, NULL)""",
                interaction.guild.id, canal_discord.id, name
            )
        except Exception:
            await self.bot.db.execute(
                """UPDATE stream_alerts SET channel_id = ? WHERE guild_id = ? AND platform = 'twitch' AND username = ?""",
                canal_discord.id, interaction.guild.id, name
            )

        embed = discord.Embed(
            title="🟣 Alerta de Twitch Configurada",
            description=(
                f"**Canal de Twitch:** [{name}](https://twitch.tv/{name})\n"
                f"**Canal de Avisos:** {canal_discord.mention}\n\n"
                f"Dabot avisará automáticamente cuando **{name}** comience un directo."
            ),
            color=discord.Color.purple(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @stream_group.command(name="youtube", description="Avisa cuando un canal de YouTube publique un nuevo vídeo.")
    @app_commands.describe(
        canal_youtube="Nombre o ID del canal de YouTube",
        canal_discord="Canal donde se publicará el aviso",
    )
    async def stream_youtube(
        self,
        interaction: discord.Interaction,
        canal_youtube: str,
        canal_discord: discord.TextChannel,
    ):
        name = canal_youtube.strip()
        try:
            await self.bot.db.execute(
                """INSERT INTO stream_alerts (guild_id, channel_id, platform, username, last_notified)
                   VALUES (?, ?, 'youtube', ?, NULL)""",
                interaction.guild.id, canal_discord.id, name
            )
        except Exception:
            await self.bot.db.execute(
                """UPDATE stream_alerts SET channel_id = ? WHERE guild_id = ? AND platform = 'youtube' AND username = ?""",
                canal_discord.id, interaction.guild.id, name
            )

        embed = discord.Embed(
            title="🔴 Alerta de YouTube Configurada",
            description=(
                f"**Canal de YouTube:** {name}\n"
                f"**Canal de Avisos:** {canal_discord.mention}\n\n"
                f"Dabot enviará una notificación cuando se detecte un nuevo vídeo."
            ),
            color=discord.Color.red(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @stream_group.command(name="kick", description="Avisa cuando un streamer de Kick inicie directo.")
    @app_commands.describe(
        canal_kick="Nombre de usuario del canal de Kick (ej: xqc, westcol)",
        canal_discord="Canal donde se publicará el aviso",
    )
    async def stream_kick(
        self,
        interaction: discord.Interaction,
        canal_kick: str,
        canal_discord: discord.TextChannel,
    ):
        name = canal_kick.strip().lower()
        try:
            await self.bot.db.execute(
                """INSERT INTO stream_alerts (guild_id, channel_id, platform, username, last_notified)
                   VALUES (?, ?, 'kick', ?, NULL)""",
                interaction.guild.id, canal_discord.id, name
            )
        except Exception:
            await self.bot.db.execute(
                """UPDATE stream_alerts SET channel_id = ? WHERE guild_id = ? AND platform = 'kick' AND username = ?""",
                canal_discord.id, interaction.guild.id, name
            )

        embed = discord.Embed(
            title="🟢 Alerta de Kick Configurada",
            description=(
                f"**Canal de Kick:** [{name}](https://kick.com/{name})\n"
                f"**Canal de Avisos:** {canal_discord.mention}\n\n"
                f"Dabot revisará automáticamente y avisará cuando **{name}** inicie directo."
            ),
            color=discord.Color.from_str("#53FC18"),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @stream_group.command(name="list", description="List all tracked streamers and alerts.")
    async def stream_list(self, interaction: discord.Interaction):
        rows = await self.bot.db.fetch_all(
            "SELECT username, channel_id, platform FROM stream_alerts WHERE guild_id = ?",
            interaction.guild.id
        )

        if not rows:
            await interaction.response.send_message("📡 No hay alertas de directos ni canales configurados.", ephemeral=True)
            return

        embed = discord.Embed(title="📡 Alertas de Directos y Creadores", color=discord.Color.purple())
        lines = []
        for item in rows:
            username = item[0]
            channel_id = item[1]
            platform = item[2] if len(item) > 2 else "discord"
            channel = interaction.guild.get_channel(channel_id)
            ch_str = channel.mention if channel else f"#{channel_id}"

            if platform == "twitch":
                lines.append(f"• 🟣 **Twitch:** [{username}](https://twitch.tv/{username}) → {ch_str}")
            elif platform == "kick":
                lines.append(f"• 🟢 **Kick:** [{username}](https://kick.com/{username}) → {ch_str}")
            elif platform == "youtube":
                lines.append(f"• 🔴 **YouTube:** `{username}` → {ch_str}")
            else:
                member = interaction.guild.get_member(int(username)) if str(username).isdigit() else None
                m_str = member.mention if member else f"`{username}`"
                lines.append(f"• 🎧 **Discord:** {m_str} → {ch_str}")

        embed.description = "\n".join(lines)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @commands.Cog.listener()
    async def on_presence_update(self, before: discord.Member, after: discord.Member):
        """Detect when a member starts streaming via Discord Presence."""
        if after.bot:
            return

        # Check if they started streaming
        was_streaming = any(
            isinstance(a, discord.Streaming) for a in (before.activities or [])
        )
        is_streaming = None
        for activity in (after.activities or []):
            if isinstance(activity, discord.Streaming):
                is_streaming = activity
                break

        if was_streaming or not is_streaming:
            return  # Already was streaming or not streaming now

        guild_id = after.guild.id
        user_id = after.id

        # Check cooldown
        now = datetime.datetime.now().timestamp()
        guild_notified = self._notified.setdefault(guild_id, {})
        last = guild_notified.get(user_id, 0)
        if now - last < self._cooldown_hours * 3600:
            return

        # Check if this member is tracked
        alert = await self.bot.db.fetch(
            "SELECT channel_id FROM stream_alerts WHERE guild_id = ? AND username = ?",
            guild_id, str(user_id)
        )

        if not alert:
            return

        channel_id = alert[0]
        channel = after.guild.get_channel(channel_id)
        if not channel:
            return

        # Build the alert embed
        embed = discord.Embed(
            title=f"🔴 {after.display_name} is now LIVE!",
            description=is_streaming.details or "Come watch the stream!",
            color=discord.Color.red(),
            timestamp=datetime.datetime.now(),
            url=is_streaming.url
        )

        if is_streaming.game:
            embed.add_field(name="Playing", value=is_streaming.game, inline=True)

        if is_streaming.platform:
            embed.add_field(name="Platform", value=is_streaming.platform, inline=True)

        if is_streaming.url:
            embed.add_field(name="Link", value=f"[Watch Stream]({is_streaming.url})", inline=True)

        embed.set_thumbnail(url=after.display_avatar.url)

        if is_streaming.assets and is_streaming.assets.get('large_image'):
            large_img = is_streaming.assets['large_image']
            if large_img.startswith('twitch:'):
                embed.set_image(url=f"https://static-cdn.jtvnw.net/previews-ttv/live_user_{large_img[7:]}-640x360.jpg")

        try:
            await channel.send(
                f"🔴 **{after.display_name}** is live! {is_streaming.url or ''}",
                embed=embed
            )
            # Update cooldown
            guild_notified[user_id] = now
            await self.bot.db.execute(
                "UPDATE stream_alerts SET last_notified = ? WHERE guild_id = ? AND username = ?",
                datetime.datetime.now().isoformat(), guild_id, str(user_id)
            )
            self.logger.info(f"📡 Stream alert sent for {after.display_name} in {after.guild.name}")
        except discord.Forbidden:
            self.logger.warning(f"Cannot send stream alert in {channel.name}")

    @tasks.loop(minutes=3)
    async def check_external_streams(self):
        """Revisa periódicamente creadores de Kick registrados y avisa cuando inician directo."""
        try:
            alerts = await self.bot.db.fetch_all(
                "SELECT guild_id, channel_id, platform, username, last_notified FROM stream_alerts WHERE platform = 'kick'"
            )
            if not alerts:
                return

            if self._http_session is None or self._http_session.closed:
                self._http_session = aiohttp.ClientSession(headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                    "Accept": "application/json"
                })

            by_streamer = {}
            for gid, cid, plat, uname, last_notif in alerts:
                by_streamer.setdefault(uname.lower(), []).append((gid, cid, last_notif))

            now_ts = datetime.datetime.now(datetime.timezone.utc).timestamp()

            for username, targets in by_streamer.items():
                last_time = self._external_notified.get(f"kick:{username}", 0)
                if now_ts - last_time < 4 * 3600:
                    continue

                try:
                    async with self._http_session.get(f"https://kick.com/api/v2/channels/{username}", timeout=10) as resp:
                        if resp.status != 200:
                            continue
                        data = await resp.json()

                    livestream = data.get("livestream")
                    if not livestream:
                        continue

                    title = livestream.get("session_title") or "¡En directo en Kick!"
                    category = "Varios"
                    categories = livestream.get("categories")
                    if categories and isinstance(categories, list) and len(categories) > 0:
                        category = categories[0].get("name", "Varios")
                    elif livestream.get("category"):
                        category = livestream.get("category", {}).get("name", "Varios")

                    viewers = livestream.get("viewer_count", 0)
                    thumbnail = None
                    if livestream.get("thumbnail") and isinstance(livestream["thumbnail"], dict):
                        thumbnail = livestream["thumbnail"].get("url")
                    avatar = None
                    if data.get("user") and isinstance(data["user"], dict):
                        avatar = data["user"].get("profile_pic")

                    stream_url = f"https://kick.com/{username}"
                    embed = discord.Embed(
                        title=f"🟢 ¡{data.get('user', {}).get('username', username)} está en directo en Kick!",
                        description=f"**{title}**\n\n🎮 **Categoría:** `{category}`\n👥 **Espectadores:** `{viewers}`",
                        url=stream_url,
                        color=discord.Color.from_str("#53FC18"),
                        timestamp=datetime.datetime.now(datetime.timezone.utc)
                    )
                    if thumbnail:
                        embed.set_image(url=thumbnail)
                    if avatar:
                        embed.set_thumbnail(url=avatar)
                    embed.set_footer(text="Kick.com Stream Alerts • Dabot")

                    self._external_notified[f"kick:{username}"] = now_ts
                    iso_now = datetime.datetime.now(datetime.timezone.utc).isoformat()

                    for gid, cid, _ in targets:
                        guild = self.bot.get_guild(gid)
                        if not guild:
                            continue
                        channel = guild.get_channel(cid)
                        if not channel:
                            continue
                        try:
                            await channel.send(
                                f"🟢 **¡{username} está en directo en Kick!** {stream_url}",
                                embed=embed
                            )
                            await self.bot.db.execute(
                                "UPDATE stream_alerts SET last_notified = ? WHERE guild_id = ? AND platform = 'kick' AND username = ?",
                                iso_now, gid, username
                            )
                        except Exception as e:
                            self.logger.warning(f"Failed to send Kick alert in {gid}/{cid}: {e}")

                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    self.logger.debug(f"Error checking Kick stream for {username}: {e}")

                await asyncio.sleep(1)

        except Exception as e:
            self.logger.error(f"Error in check_external_streams loop: {e}")

    @check_external_streams.before_loop
    async def before_check_external_streams(self):
        await self.bot.wait_until_ready()
        await asyncio.sleep(45)


async def setup(bot):
    await bot.add_cog(Streams(bot))
