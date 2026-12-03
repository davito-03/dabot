import discord
from discord.ext import commands, tasks
import datetime

class Scheduler(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.check_scheduled_messages.start()
        self.check_reminders.start()

    async def cog_load(self):
        await self.bot.db.execute('''
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                channel_id INTEGER,
                guild_id INTEGER,
                message TEXT NOT NULL,
                remind_at TEXT NOT NULL,
                is_dm INTEGER DEFAULT 1,
                created_at TEXT NOT NULL
            )
        ''')
        try:
            await self.bot.db.execute("ALTER TABLE reminders ADD COLUMN is_dm INTEGER DEFAULT 1")
        except Exception:
            pass

    def cog_unload(self):
        self.check_scheduled_messages.cancel()
        self.check_reminders.cancel()

    @tasks.loop(seconds=15)
    async def check_reminders(self):
        """Check for user reminders that need to be delivered."""
        now = datetime.datetime.utcnow().isoformat()
        try:
            rows = await self.bot.db.fetch_all(
                "SELECT id, user_id, channel_id, guild_id, message, is_dm FROM reminders WHERE remind_at <= ?",
                now
            )
            for r_id, user_id, channel_id, guild_id, text, is_dm in rows:
                user = self.bot.get_user(user_id)
                if not user:
                    try:
                        user = await self.bot.fetch_user(user_id)
                    except Exception:
                        user = None

                sent = False
                embed = discord.Embed(
                    title="⏰ ¡Recordatorio!",
                    description=text,
                    color=discord.Color.from_rgb(0, 255, 136),
                    timestamp=datetime.datetime.utcnow(),
                )
                embed.set_footer(text="Dabot · Sistema de Recordatorios")

                if is_dm and user:
                    try:
                        await user.send(embed=embed)
                        sent = True
                    except Exception:
                        pass

                if not sent and channel_id:
                    guild = self.bot.get_guild(guild_id) if guild_id else None
                    ch = guild.get_channel(channel_id) if guild else self.bot.get_channel(channel_id)
                    if ch:
                        try:
                            mention_str = user.mention if user else f"<@{user_id}>"
                            await ch.send(content=f"🔔 {mention_str}, ¡aquí tienes tu recordatorio!", embed=embed)
                        except Exception:
                            pass

                await self.bot.db.execute("DELETE FROM reminders WHERE id = ?", r_id)
        except Exception as exc:
            pass
    
    @tasks.loop(minutes=1)
    async def check_scheduled_messages(self):
        """Check for scheduled messages that need to be sent."""
        now = datetime.datetime.now().isoformat()
        
        messages = await self.bot.db.fetch_all(
            "SELECT id, guild_id, channel_id, message, created_by FROM scheduled_messages WHERE scheduled_time <= ?",
            now
        )
        
        for msg_id, guild_id, channel_id, message, created_by in messages:
            guild = self.bot.get_guild(guild_id)
            if guild:
                channel = guild.get_channel(channel_id)
                if channel:
                    try:
                        from utils.abuse import guard as abuse_guard
                        ag = abuse_guard(self.bot)
                        if ag and not await ag.allow_outbound(
                            guild=guild,
                            actor_id=created_by,
                            dest_id=channel_id,
                            text=message or "",
                            kind="schedule",
                        ):
                            await self.bot.db.execute(
                                "DELETE FROM scheduled_messages WHERE id = ?",
                                msg_id,
                            )
                            continue
                        embed = discord.Embed(
                            description=message,
                            color=discord.Color.blue(),
                            timestamp=datetime.datetime.now()
                        )
                        embed.set_footer(text=f"Scheduled message • ID: {msg_id}")
                        await channel.send(embed=embed)
                    except discord.HTTPException:
                        pass
            
            # Delete the scheduled message
            await self.bot.db.execute(
                "DELETE FROM scheduled_messages WHERE id = ?",
                msg_id
            )
    
    @check_scheduled_messages.before_loop
    async def before_check_scheduled_messages(self):
        await self.bot.wait_until_ready()
    
    @commands.group(name="schedule", invoke_without_command=True)
    async def schedule_group(self, ctx):
        """Comandos para programar mensajes."""
        if ctx.invoked_subcommand is None:
            await ctx.send("ℹ️ Usa `!schedule add <canal> <tiempo> <mensaje>`, `!schedule list` o `!schedule cancel <id>`.")

    @schedule_group.command(name="add", description="Schedule a message to be sent later.")
    @commands.has_permissions(manage_messages=True)
    async def schedule_add(self, ctx, channel: discord.TextChannel, time: str, *, message: str):
        """
        Schedule a message to be sent at a specific time.
        Time format: 10m, 2h, 1d (from now)
        """
        import re
        
        # Parse time
        time_units = {'m': 60, 'h': 3600, 'd': 86400}
        match = re.match(r'(\d+)([mhd])', time.lower())
        
        if not match:
            await ctx.send("❌ Invalid time format. Use: 10m, 2h, 1d")
            return
        
        amount, unit = match.groups()
        seconds = int(amount) * time_units[unit]
        
        scheduled_time = datetime.datetime.now() + datetime.timedelta(seconds=seconds)
        created_at = datetime.datetime.now()
        
        # Save to database
        msg_id = await self.bot.db.execute(
            "INSERT INTO scheduled_messages (guild_id, channel_id, message, scheduled_time, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            ctx.guild.id, channel.id, message, scheduled_time.isoformat(), ctx.author.id, created_at.isoformat()
        )
        
        embed = discord.Embed(
            title="⏰ Message Scheduled",
            description=f"Message will be sent in **{time}**",
            color=discord.Color.green()
        )
        embed.add_field(name="Channel", value=channel.mention, inline=True)
        embed.add_field(name="Time", value=f"<t:{int(scheduled_time.timestamp())}:R>", inline=True)
        embed.add_field(name="Message ID", value=f"`{msg_id}`", inline=True)
        embed.add_field(name="Message Preview", value=message[:100] + ("..." if len(message) > 100 else ""), inline=False)
        
        await ctx.send(embed=embed)
    
    @schedule_group.command(name="list", description="View all scheduled messages.")
    @commands.has_permissions(manage_messages=True)
    async def schedule_list(self, ctx):
        """
        View all scheduled messages for this server.
        """
        messages = await self.bot.db.fetch_all(
            "SELECT id, channel_id, message, scheduled_time, created_by FROM scheduled_messages WHERE guild_id = ? ORDER BY scheduled_time ASC",
            ctx.guild.id
        )
        
        if not messages:
            await ctx.send("📅 No scheduled messages.")
            return
        
        embed = discord.Embed(
            title="📅 Scheduled Messages",
            description=f"Total: {len(messages)}",
            color=discord.Color.blue()
        )
        
        for msg_id, channel_id, message, scheduled_time, created_by in messages[:10]:
            channel = ctx.guild.get_channel(channel_id)
            channel_name = channel.mention if channel else f"Deleted Channel ({channel_id})"
            
            try:
                dt = datetime.datetime.fromisoformat(scheduled_time)
                time_str = f"<t:{int(dt.timestamp())}:R>"
            except (ValueError, TypeError):
                time_str = "Unknown"
            
            embed.add_field(
                name=f"ID: {msg_id}",
                value=f"**Channel:** {channel_name}\n**Time:** {time_str}\n**Message:** {message[:50]}...",
                inline=False
            )
        
        if len(messages) > 10:
            embed.set_footer(text=f"Showing 10 of {len(messages)} scheduled messages")
        
        await ctx.send(embed=embed)
    
    @schedule_group.command(name="cancel", description="Cancel a scheduled message.")
    @commands.has_permissions(manage_messages=True)
    async def schedule_cancel(self, ctx, message_id: int):
        """
        Cancel a scheduled message by its ID.
        """
        result = await self.bot.db.fetch(
            "SELECT id FROM scheduled_messages WHERE id = ? AND guild_id = ?",
            message_id, ctx.guild.id
        )
        
        if not result:
            await ctx.send(f"❌ No scheduled message found with ID `{message_id}`.")
            return
        
        await self.bot.db.execute(
            "DELETE FROM scheduled_messages WHERE id = ?",
            message_id
        )
        
        await ctx.send(f"✅ Cancelled scheduled message `{message_id}`.")

    # -------------------------------------------------------------------------
    # Recordatorios personales: /recordatorio crear y /recordatorio lista
    # (antes /recordar y /recordatorios; agrupados por el límite de 100 comandos)
    # -------------------------------------------------------------------------

    recordatorio = discord.app_commands.Group(name="recordatorio", description="Recordatorios personales por MD o en el canal.")

    @recordatorio.command(name="crear", description="Programa un recordatorio personal (por mensaje directo o en el canal).")
    @discord.app_commands.describe(
        tiempo="¿Cuándo recordártelo? Ejemplos: 10m, 1h, 2d, 30s, 1h30m",
        mensaje="¿Qué quieres que te recuerde?",
        por_dm="Si es True te avisa por mensaje privado. Si es False te etiqueta en este canal.",
    )
    async def slash_recordar(
        self,
        interaction: discord.Interaction,
        tiempo: str,
        mensaje: str,
        por_dm: bool = True,
    ):
        import re
        total_seconds = 0
        matches = re.findall(r"(\d+)\s*([smhd])", tiempo.lower())
        if not matches:
            await interaction.response.send_message(
                "❌ Formato de tiempo no reconocido. Usa por ejemplo: `10m`, `2h`, `1d`, `30s` o combinaciones como `1h30m`.",
                ephemeral=True
            )
            return

        unit_multipliers = {"s": 1, "m": 60, "h": 3600, "d": 86400}
        for val, unit in matches:
            total_seconds += int(val) * unit_multipliers[unit]

        if total_seconds < 5:
            await interaction.response.send_message("❌ El tiempo mínimo para un recordatorio es de 5 segundos.", ephemeral=True)
            return
        if total_seconds > 86400 * 365:
            await interaction.response.send_message("❌ El tiempo máximo es de 1 año.", ephemeral=True)
            return

        now_dt = datetime.datetime.utcnow()
        remind_dt = now_dt + datetime.timedelta(seconds=total_seconds)
        remind_ts = int(remind_dt.replace(tzinfo=datetime.timezone.utc).timestamp())

        await self.bot.db.execute(
            """INSERT INTO reminders (user_id, channel_id, guild_id, message, remind_at, is_dm, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            interaction.user.id,
            interaction.channel_id,
            interaction.guild_id,
            mensaje,
            remind_dt.isoformat(),
            1 if por_dm else 0,
            now_dt.isoformat(),
        )

        via_str = "mensaje directo (MD)" if por_dm else f"mención en <#{interaction.channel_id}>"
        embed = discord.Embed(
            title="⏰ Recordatorio Programado",
            description=(
                f"Te avisaré <t:{remind_ts}:R> (<t:{remind_ts}:F>) mediante {via_str}.\n\n"
                f"📝 **Nota:** {mensaje}"
            ),
            color=discord.Color.from_rgb(0, 255, 136),
        )
        embed.set_footer(text="Dabot · Usa /recordatorio lista para ver tus avisos pendientes")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @recordatorio.command(name="lista", description="Consulta y gestiona tus recordatorios activos.")
    async def slash_recordatorios(self, interaction: discord.Interaction):
        rows = await self.bot.db.fetch_all(
            "SELECT id, message, remind_at, is_dm, channel_id FROM reminders WHERE user_id = ? ORDER BY remind_at ASC LIMIT 15",
            interaction.user.id
        )

        if not rows:
            await interaction.response.send_message("ℹ️ No tienes ningún recordatorio programado actualmente.", ephemeral=True)
            return

        embed = discord.Embed(
            title="⏰ Tus Recordatorios Activos",
            description=f"Tienes **{len(rows)}** recordatorio(s) pendiente(s):",
            color=discord.Color.from_rgb(0, 255, 136),
        )

        view = discord.ui.View(timeout=180)
        options = []

        for r_id, msg, r_at, is_dm, ch_id in rows:
            try:
                dt = datetime.datetime.fromisoformat(r_at).replace(tzinfo=datetime.timezone.utc)
                ts = int(dt.timestamp())
                time_display = f"<t:{ts}:R> (<t:{ts}:t>)"
            except Exception:
                time_display = r_at

            target_str = "📬 Privado" if is_dm else f"📍 <#{ch_id}>"
            embed.add_field(
                name=f"🆔 #{r_id} · {target_str}",
                value=f"• **Cuándo:** {time_display}\n• **Mensaje:** {msg[:100]}",
                inline=False
            )
            options.append(discord.SelectOption(
                label=f"Cancelar #{r_id}",
                value=str(r_id),
                description=msg[:80],
                emoji="🗑️"
            ))

        if options:
            select = discord.ui.Select(placeholder="Selecciona un recordatorio para cancelarlo...", options=options[:25])
            async def select_callback(inter: discord.Interaction):
                cancel_id = int(select.values[0])
                await self.bot.db.execute("DELETE FROM reminders WHERE id = ? AND user_id = ?", cancel_id, inter.user.id)
                await inter.response.send_message(f"✅ Recordatorio `#{cancel_id}` cancelado.", ephemeral=True)
            select.callback = select_callback
            view.add_item(select)

        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Scheduler(bot))
