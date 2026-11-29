"""
cogs/birthdays.py - Tablón y Sistema Interactivo de Cumpleaños para Dabot.
Incluye felicitaciones automáticas con tarjeta gráfica personalizada, rol temporal de Cumpleañero por 24 horas,
y comandos completos en español e inglés (/cumpleaños y /birthday).
"""

import datetime
import logging
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from utils.images import create_birthday_card

logger = logging.getLogger("Dabot.Birthdays")

COLOR_BIRTHDAY = 0xFF69B4
COLOR_SUCCESS = 0x57F287
COLOR_INFO = 0x5865F2


def parse_date_str(date_str: str) -> tuple[int, int, Optional[int]]:
    """Parsea formatos tipo DD/MM o DD/MM/AAAA o DD-MM."""
    clean = date_str.strip().replace("-", "/").replace(".", "/")
    parts = clean.split("/")
    if len(parts) == 2:
        d, m = int(parts[0]), int(parts[1])
        y = None
    elif len(parts) == 3:
        d, m = int(parts[0]), int(parts[1])
        y = int(parts[2])
    else:
        raise ValueError("Formato de fecha inválido")

    # Validar fecha
    test_year = y if y else 2000
    datetime.date(test_year, m, d)
    return d, m, y


class Birthdays(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.logger = logging.getLogger("Dabot.Birthdays")
        self.check_birthdays.start()
        self.role_cleanup_loop.start()

    def cog_unload(self):
        self.check_birthdays.cancel()
        self.role_cleanup_loop.cancel()

    async def cog_load(self):
        await self._ensure_tables()

    @commands.Cog.listener()
    async def on_ready(self):
        await self._ensure_tables()
        self.logger.info("Birthdays Cog cargado con tarjetas y roles temporales.")

    async def _ensure_tables(self):
        await self.bot.db.execute("""
            CREATE TABLE IF NOT EXISTS birthdays (
                user_id INTEGER PRIMARY KEY,
                day INTEGER NOT NULL,
                month INTEGER NOT NULL,
                year INTEGER
            )
        """)
        await self.bot.db.execute("""
            CREATE TABLE IF NOT EXISTS birthday_roles_assigned (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                role_id INTEGER NOT NULL,
                assigned_at REAL NOT NULL,
                PRIMARY KEY (guild_id, user_id)
            )
        """)

    # ══════════════════════════════════════════════════════════════════
    #  Grupo en Español: /cumpleaños
    # ══════════════════════════════════════════════════════════════════

    cumple_group = app_commands.Group(
        name="cumpleaños",
        description="Tablón de cumpleaños, tarjetas y rol de cumpleañero."
    )

    @cumple_group.command(name="set", description="Registra tu fecha de cumpleaños.")
    @app_commands.describe(
        fecha="Tu cumpleaños en formato DD/MM o DD/MM/AAAA (ej: 15/08 o 15/08/2000)"
    )
    async def cumple_set(self, interaction: discord.Interaction, fecha: str):
        await self._ensure_tables()
        try:
            day, month, year = parse_date_str(fecha)
        except Exception:
            await interaction.response.send_message(
                "❌ Fecha no válida. Usa el formato `DD/MM` (ej: `25/12`) o `DD/MM/AAAA` (ej: `25/12/2002`).",
                ephemeral=True
            )
            return

        await self.bot.db.execute(
            "INSERT OR REPLACE INTO birthdays (user_id, day, month, year) VALUES (?, ?, ?, ?)",
            interaction.user.id, day, month, year
        )

        display_date = f"{day:02d}/{month:02d}" + (f"/{year}" if year else "")
        embed = discord.Embed(
            title="🎂 ¡Cumpleaños Guardado!",
            description=(
                f"Tu fecha de cumpleaños se ha registrado correctamente como **{display_date}**.\n\n"
                f"El día de tu cumpleaños recibirás una tarjeta gráfica personalizada en el canal configurado "
                f"y el rol especial de Cumpleañero por 24 horas. 🎉"
            ),
            color=COLOR_SUCCESS
        )
        await interaction.response.send_message(embed=embed)

    @cumple_group.command(name="ver", description="Consulta el cumpleaños de un usuario.")
    @app_commands.describe(usuario="El usuario cuyo cumpleaños quieres ver (opcional)")
    async def cumple_ver(self, interaction: discord.Interaction, usuario: Optional[discord.Member] = None):
        user = usuario or interaction.user
        data = await self.bot.db.fetch("SELECT day, month, year FROM birthdays WHERE user_id = ?", user.id)

        if not data:
            msg = f"{user.display_name} aún no ha registrado su cumpleaños."
            await interaction.response.send_message(f"ℹ️ {msg}", ephemeral=True)
            return

        day, month, year = data
        desc = f"📅 Fecha: **{day:02d}/{month:02d}**"
        if year:
            desc += f"/{year}"
            today = datetime.date.today()
            age = today.year - year - ((today.month, today.day) < (month, day))
            desc += f" ({age} años)"

        embed = discord.Embed(
            title=f"🎂 Cumpleaños de {user.display_name}",
            description=desc,
            color=COLOR_BIRTHDAY
        )
        embed.set_thumbnail(url=user.display_avatar.url)
        await interaction.response.send_message(embed=embed)

    @cumple_group.command(name="proximos", description="Muestra los próximos cumpleaños en este servidor.")
    async def cumple_proximos(self, interaction: discord.Interaction):
        if not interaction.guild:
            await interaction.response.send_message("❌ Comando disponible solo en un servidor.", ephemeral=True)
            return

        birthdays = await self.bot.db.fetch_all("SELECT user_id, day, month FROM birthdays ORDER BY month, day")
        if not birthdays:
            await interaction.response.send_message("ℹ️ No hay cumpleaños registrados.", ephemeral=True)
            return

        today = datetime.date.today()
        upcoming = []

        for uid, day, month in birthdays:
            member = interaction.guild.get_member(uid)
            if not member:
                continue

            bday = datetime.date(today.year, month, day)
            if bday < today:
                bday = datetime.date(today.year + 1, month, day)

            diff = (bday - today).days
            if 0 <= diff <= 30:
                upcoming.append((diff, member, f"{day:02d}/{month:02d}"))

        upcoming.sort(key=lambda x: x[0])
        if not upcoming:
            await interaction.response.send_message("ℹ️ No hay cumpleaños en los próximos 30 días.", ephemeral=True)
            return

        embed = discord.Embed(title="🎂 Próximos Cumpleaños (Próximos 30 días)", color=COLOR_BIRTHDAY)
        lines = []
        for diff, member, d_str in upcoming[:25]:
            if diff == 0:
                when = "**¡HOY! 🎉**"
            elif diff == 1:
                when = "Mañana"
            else:
                when = f"en {diff} días"
            lines.append(f"• {member.mention} — `{d_str}` ({when})")

        embed.description = "\n".join(lines)
        if len(upcoming) > 25:
            embed.set_footer(text=f"Mostrando los primeros 25 de {len(upcoming)} cumpleaños.")
        await interaction.response.send_message(embed=embed)

    @cumple_group.command(name="borrar", description="Elimina tu fecha de cumpleaños.")
    async def cumple_borrar(self, interaction: discord.Interaction):
        await self.bot.db.execute("DELETE FROM birthdays WHERE user_id = ?", interaction.user.id)
        await interaction.response.send_message("✅ Tu cumpleaños ha sido eliminado del sistema.", ephemeral=True)

    @cumple_group.command(name="canal", description="Configura el canal para anuncios de cumpleaños.")
    @app_commands.describe(canal="Canal donde se publicarán las tarjetas de felicitación")
    @app_commands.default_permissions(administrator=True)
    async def cumple_canal(self, interaction: discord.Interaction, canal: discord.TextChannel):
        self.bot.config.set_config(interaction.guild.id, "birthdays.channel_id", canal.id)
        await interaction.response.send_message(f"✅ Las felicitaciones de cumpleaños se anunciarán en {canal.mention}.")

    @cumple_group.command(name="rol", description="Configura el rol temporal de Cumpleañero (24h).")
    @app_commands.describe(rol="Rol a asignar durante 24 horas al cumpleañero (opcional: si se omite, se crea uno)")
    @app_commands.default_permissions(administrator=True)
    async def cumple_rol(self, interaction: discord.Interaction, rol: Optional[discord.Role] = None):
        target_role = rol
        if not target_role:
            # Buscar o crear rol "🎂 Cumpleañero"
            target_role = discord.utils.get(interaction.guild.roles, name="🎂 Cumpleañero")
            if not target_role:
                try:
                    target_role = await interaction.guild.create_role(
                        name="🎂 Cumpleañero",
                        color=discord.Color.from_rgb(255, 105, 180),
                        hoist=True,
                        reason="Rol temporal de cumpleaños creado por Dabot"
                    )
                except Exception as e:
                    await interaction.response.send_message(f"❌ No pude crear el rol automáticamente: {e}", ephemeral=True)
                    return

        self.bot.config.set_config(interaction.guild.id, "birthdays.role_id", target_role.id)
        await interaction.response.send_message(
            f"✅ El rol de cumpleañero temporal (24h) ha sido configurado como {target_role.mention}."
        )

    @cumple_group.command(name="test", description="Envía una tarjeta de prueba de felicitación.")
    @app_commands.default_permissions(administrator=True)
    async def cumple_test(self, interaction: discord.Interaction):
        await interaction.response.defer()
        member = interaction.user
        card_buf = await create_birthday_card(member.display_avatar.url, member.display_name, age=20)
        file = discord.File(card_buf, filename="cumpleanos_test.png")

        embed = discord.Embed(
            title="🎂 ¡Feliz Cumpleaños!",
            description=f"¡Hoy es un día muy especial para {member.mention}! ¡Felicidades! 🎉✨",
            color=COLOR_BIRTHDAY
        )
        embed.set_image(url="attachment://cumpleanos_test.png")
        embed.set_footer(text="Vista previa del sistema interactivo de cumpleaños Dabot")
        await interaction.followup.send(file=file, embed=embed)

    # ══════════════════════════════════════════════════════════════════
    #  Compatibilidad con comando híbrido clásico: /birthday
    # ══════════════════════════════════════════════════════════════════

    @commands.group(name="birthday", aliases=["cumple"], description="Manage birthdays.")
    async def birthday(self, ctx):
        if ctx.invoked_subcommand is None:
            await self.show_birthday(ctx, ctx.author)

    @birthday.command(name="set")
    async def set_birthday(self, ctx, day: int, month: int, year: int = None):
        try:
            test_year = year if year else 2000
            datetime.date(test_year, month, day)
        except ValueError:
            await ctx.send("❌ Fecha no válida.")
            return

        await self.bot.db.execute(
            "INSERT OR REPLACE INTO birthdays (user_id, day, month, year) VALUES (?, ?, ?, ?)",
            ctx.author.id, day, month, year
        )
        await ctx.send(f"✅ Cumpleaños configurado para el **{day:02d}/{month:02d}**" + (f"/{year}" if year else "") + ".")

    @birthday.command(name="remove")
    async def remove_birthday(self, ctx):
        await self.bot.db.execute("DELETE FROM birthdays WHERE user_id = ?", ctx.author.id)
        await ctx.send("✅ Cumpleaños eliminado.")

    @birthday.command(name="show")
    async def show_birthday_cmd(self, ctx, user: discord.Member = None):
        user = user or ctx.author
        await self.show_birthday(ctx, user)

    async def show_birthday(self, ctx, user):
        data = await self.bot.db.fetch("SELECT day, month, year FROM birthdays WHERE user_id = ?", user.id)
        if not data:
            await ctx.send(f"{user.display_name} hasn't set their birthday.")
            return
        day, month, year = data
        msg = f"🎂 **{user.display_name}'s Birthday:** {day}/{month}"
        if year:
            today = datetime.date.today()
            age = today.year - year - ((today.month, today.day) < (month, day))
            msg += f"/{year} ({age} years old)"
        await ctx.send(msg)

    @birthday.command(name="upcoming")
    async def upcoming(self, ctx):
        await self.cumple_proximos.callback(self, ctx.interaction if getattr(ctx, "interaction", None) else ctx)

    @birthday.command(name="channel")
    @commands.has_permissions(administrator=True)
    async def set_birthday_channel(self, ctx, channel: discord.TextChannel):
        self.bot.config.set_config(ctx.guild.id, "birthdays.channel_id", channel.id)
        await ctx.send(f"✅ Birthday announcements will be sent to {channel.mention}")

    # ══════════════════════════════════════════════════════════════════
    #  Tareas Periódicas: Sorteo de Cumpleaños y Limpieza de Roles 24h
    # ══════════════════════════════════════════════════════════════════

    @tasks.loop(time=datetime.time(hour=0, minute=0, tzinfo=datetime.timezone.utc))
    async def check_birthdays(self):
        """Revisa a medianoche UTC qué usuarios cumplen años hoy y publica tarjeta + rol."""
        await self._run_birthday_announcements()

    async def _run_birthday_announcements(self):
        today = datetime.date.today()
        matches = await self.bot.db.fetch_all(
            "SELECT user_id, year FROM birthdays WHERE day = ? AND month = ?",
            today.day, today.month
        )

        if not matches:
            return

        for user_id, year in matches:
            for guild in self.bot.guilds:
                member = guild.get_member(user_id)
                if not member:
                    continue

                config = self.bot.config.get(guild.id, 'birthdays') or {}
                channel_id = config.get('channel_id')
                role_id = config.get('role_id')

                age = (today.year - year) if year else None

                # 1. Asignar rol de cumpleañero temporal (24 horas)
                if role_id:
                    role = guild.get_role(role_id)
                    if role and role not in member.roles:
                        try:
                            await member.add_roles(role, reason="Rol de cumpleaños (24 horas)")
                            await self.bot.db.execute(
                                "INSERT OR REPLACE INTO birthday_roles_assigned (guild_id, user_id, role_id, assigned_at) VALUES (?, ?, ?, ?)",
                                guild.id, member.id, role.id, time.time()
                            )
                        except Exception as e:
                            self.logger.debug(f"No se pudo asignar rol de cumpleaños en {guild.id}: {e}")

                # 2. Enviar anuncio con tarjeta gráfica
                if channel_id:
                    channel = guild.get_channel(channel_id)
                    if channel:
                        try:
                            card_buf = await create_birthday_card(member.display_avatar.url, member.display_name, age=age)
                            file = discord.File(card_buf, filename="cumpleanos.png")
                            age_text = f" ¡Cumple **{age}** años!" if age else ""
                            embed = discord.Embed(
                                title="🎂 ¡¡¡HOY ES UN DÍA MUY ESPECIAL!!! 🎉",
                                description=(
                                    f"¡Toda la comunidad le desea un muy feliz cumpleaños a {member.mention}!{age_text}\n\n"
                                    f"¡Disfruta mucho de tu día y de tu rol especial de Cumpleañero! 🥳✨"
                                ),
                                color=COLOR_BIRTHDAY
                            )
                            embed.set_image(url="attachment://cumpleanos.png")
                            await channel.send(content=f"🎉 {member.mention}", file=file, embed=embed)
                        except Exception as e:
                            self.logger.error(f"Error enviando tarjeta de cumpleaños a {channel.id}: {e}")

    @tasks.loop(hours=1)
    async def role_cleanup_loop(self):
        """Elimina el rol de cumpleañero a aquellos que lo recibieron hace más de 24 horas."""
        await self._ensure_tables()
        now = time.time()
        one_day_ago = now - 86400

        expired = await self.bot.db.fetch_all(
            "SELECT guild_id, user_id, role_id FROM birthday_roles_assigned WHERE assigned_at <= ?",
            one_day_ago
        )

        for gid, uid, rid in expired:
            guild = self.bot.get_guild(gid)
            if guild:
                member = guild.get_member(uid)
                role = guild.get_role(rid)
                if member and role and role in member.roles:
                    try:
                        await member.remove_roles(role, reason="Expiración de rol de cumpleaños (24 horas transcurridas)")
                    except Exception as e:
                        self.logger.debug(f"Error retirando rol de cumpleaños de {uid}: {e}")

            await self.bot.db.execute(
                "DELETE FROM birthday_roles_assigned WHERE guild_id = ? AND user_id = ?",
                gid, uid
            )

    @check_birthdays.before_loop
    async def before_check_birthdays(self):
        await self.bot.wait_until_ready()

    @role_cleanup_loop.before_loop
    async def before_role_cleanup(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Birthdays(bot))
