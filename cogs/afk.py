import discord
from discord.ext import commands
from discord import app_commands
import datetime
import logging

log = logging.getLogger("Dabot.AFK")


class AFK(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        # Mapping: (guild_id, user_id) -> {"reason": str, "since": datetime, "original_nick": str | None, "had_custom_nick": bool}
        self.afk_users: dict[tuple[int, int], dict] = {}

    async def cog_load(self):
        """Create database table and load any persistent AFK states."""
        await self.bot.db.execute('''
            CREATE TABLE IF NOT EXISTS afk_users (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                original_nick TEXT,
                had_custom_nick INTEGER DEFAULT 0,
                reason TEXT,
                since TEXT NOT NULL,
                PRIMARY KEY (guild_id, user_id)
            )
        ''')
        try:
            rows = await self.bot.db.fetch_all("SELECT guild_id, user_id, original_nick, had_custom_nick, reason, since FROM afk_users")
            for r in rows:
                g_id, u_id, orig_nick, had_nick, reason, since_str = r
                try:
                    dt = datetime.datetime.fromisoformat(since_str)
                except Exception:
                    dt = datetime.datetime.utcnow()
                self.afk_users[(g_id, u_id)] = {
                    "reason": reason or "AFK",
                    "since": dt,
                    "original_nick": orig_nick,
                    "had_custom_nick": bool(had_nick),
                }
            log.info(f"Cargados {len(self.afk_users)} estados AFK activos.")
        except Exception as e:
            log.error(f"Error cargando estados AFK: {e}")

    # -------------------------------------------------------------------------
    # Slash Command: /afk
    # -------------------------------------------------------------------------
    @app_commands.command(
        name="afk",
        description="Ponte en estado AFK. Tu apodo llevará [AFK] y se restaurará al volver a hablar."
    )
    @app_commands.describe(motivo="Motivo de tu ausencia (opcional)")
    @app_commands.guild_only()
    async def afk_slash(self, interaction: discord.Interaction, motivo: str = "AFK"):
        guild = interaction.guild
        member = interaction.user
        if not guild or not isinstance(member, discord.Member):
            await interaction.response.send_message("❌ Este comando solo puede usarse dentro de un servidor.", ephemeral=True)
            return

        current_name = member.display_name
        had_custom_nick = member.nick is not None
        original_nick = member.nick

        # Preparar apodo con [AFK] preservando el formato y emojis exactos
        new_nick = f"[AFK] {current_name}"[:32]
        nick_changed = False

        # Intentar cambiar apodo si el bot tiene permisos y jerarquía
        bot_member = guild.me
        if bot_member.guild_permissions.manage_nicknames:
            if member != guild.owner and bot_member.top_role > member.top_role:
                try:
                    await member.edit(nick=new_nick, reason="Estado AFK activado")
                    nick_changed = True
                except Exception as exc:
                    log.debug(f"No se pudo cambiar el apodo a {member}: {exc}")

        now_dt = datetime.datetime.utcnow()
        key = (guild.id, member.id)
        self.afk_users[key] = {
            "reason": motivo,
            "since": now_dt,
            "original_nick": original_nick,
            "had_custom_nick": had_custom_nick,
        }

        # Guardar en SQLite
        await self.bot.db.execute(
            """INSERT OR REPLACE INTO afk_users (guild_id, user_id, original_nick, had_custom_nick, reason, since)
               VALUES (?, ?, ?, ?, ?, ?)""",
            guild.id, member.id, original_nick, 1 if had_custom_nick else 0, motivo, now_dt.isoformat()
        )

        embed = discord.Embed(
            title="💤 Estado AFK Activado",
            description=f"**{current_name}** ahora está AFK: *{motivo}*",
            color=discord.Color.from_rgb(0, 255, 136),
            timestamp=datetime.datetime.utcnow(),
        )
        if nick_changed:
            embed.add_field(name="🏷️ Apodo Temporal", value=f"`{new_nick}`", inline=False)
        embed.set_footer(text="Escribe en cualquier canal del servidor para desactivar el AFK y restaurar tu apodo.")
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # Prefix Command: !afk
    # -------------------------------------------------------------------------
    @commands.command(name="afk", help="Activa el modo AFK con prefijo.")
    @commands.guild_only()
    async def afk_prefix(self, ctx: commands.Context, *, motivo: str = "AFK"):
        guild = ctx.guild
        member = ctx.author
        current_name = member.display_name
        had_custom_nick = member.nick is not None
        original_nick = member.nick

        new_nick = f"[AFK] {current_name}"[:32]
        nick_changed = False

        bot_member = guild.me
        if bot_member.guild_permissions.manage_nicknames:
            if member != guild.owner and bot_member.top_role > member.top_role:
                try:
                    await member.edit(nick=new_nick, reason="Estado AFK activado")
                    nick_changed = True
                except Exception:
                    pass

        now_dt = datetime.datetime.utcnow()
        key = (guild.id, member.id)
        self.afk_users[key] = {
            "reason": motivo,
            "since": now_dt,
            "original_nick": original_nick,
            "had_custom_nick": had_custom_nick,
        }

        await self.bot.db.execute(
            """INSERT OR REPLACE INTO afk_users (guild_id, user_id, original_nick, had_custom_nick, reason, since)
               VALUES (?, ?, ?, ?, ?, ?)""",
            guild.id, member.id, original_nick, 1 if had_custom_nick else 0, motivo, now_dt.isoformat()
        )

        embed = discord.Embed(
            title="💤 Estado AFK Activado",
            description=f"**{current_name}** ahora está AFK: *{motivo}*",
            color=discord.Color.from_rgb(0, 255, 136),
            timestamp=datetime.datetime.utcnow(),
        )
        if nick_changed:
            embed.add_field(name="🏷️ Apodo Temporal", value=f"`{new_nick}`", inline=False)
        embed.set_footer(text="Escribe en cualquier canal del servidor para desactivar el AFK y restaurar tu apodo.")
        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # Listener: on_message
    # -------------------------------------------------------------------------
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return

        guild = message.guild
        member = message.author
        key = (guild.id, member.id)

        # ── 1. Desactivar AFK si el usuario vuelve a escribir ─────────────
        if key in self.afk_users:
            afk_data = self.afk_users.pop(key)
            await self.bot.db.execute("DELETE FROM afk_users WHERE guild_id = ? AND user_id = ?", guild.id, member.id)

            since = afk_data["since"]
            delta = datetime.datetime.utcnow() - since
            total_sec = int(delta.total_seconds())
            hours, rem = divmod(total_sec, 3600)
            mins, secs = divmod(rem, 60)
            if hours > 0:
                duration_str = f"{hours}h {mins}m"
            elif mins > 0:
                duration_str = f"{mins}m {secs}s"
            else:
                duration_str = f"{secs}s"

            # Restaurar el apodo original exacto
            bot_member = guild.me
            nick_restored = False
            if bot_member.guild_permissions.manage_nicknames:
                if member != guild.owner and bot_member.top_role > member.top_role:
                    try:
                        target_nick = afk_data["original_nick"] if afk_data.get("had_custom_nick") else None
                        await member.edit(nick=target_nick, reason="Estado AFK desactivado")
                        nick_restored = True
                    except Exception as e:
                        log.debug(f"No se pudo restaurar el apodo a {member}: {e}")

            restored_txt = " y he restaurado tu apodo original" if nick_restored else ""
            try:
                await message.channel.send(
                    f"👋 ¡Bienvenido de nuevo, {member.mention}! He retirado tu estado AFK{restored_txt} "
                    f"(estuviste ausente **{duration_str}**).",
                    delete_after=8
                )
            except discord.Forbidden:
                pass

        # ── 2. Avisar si alguien menciona a un usuario AFK ─────────────────
        notified = set()
        for mentioned in message.mentions:
            m_key = (guild.id, mentioned.id)
            if m_key in self.afk_users and mentioned.id not in notified:
                afk_data = self.afk_users[m_key]
                since = afk_data["since"]
                delta = datetime.datetime.utcnow() - since
                total_sec = int(delta.total_seconds())
                hours, rem = divmod(total_sec, 3600)
                mins, _ = divmod(rem, 60)
                duration_str = f"{hours}h {mins}m" if hours > 0 else f"{mins}m"

                embed = discord.Embed(
                    description=(
                        f"💤 **{mentioned.display_name}** está AFK: *{afk_data['reason']}*\n"
                        f"⏱️ Ausente desde hace **{duration_str}**"
                    ),
                    color=discord.Color.greyple()
                )
                try:
                    await message.channel.send(embed=embed, delete_after=10)
                except discord.Forbidden:
                    pass
                notified.add(mentioned.id)


async def setup(bot):
    await bot.add_cog(AFK(bot))
