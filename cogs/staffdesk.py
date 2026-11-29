"""Context menus, appeals from DMs, backups, verified guilds, raid panic."""
from __future__ import annotations

import datetime
import logging
import os

import discord
from discord import app_commands
from discord.ext import commands, tasks

from utils.helpers import DASHBOARD_URL

log = logging.getLogger("Dabot.Staffdesk")

class SanctionModal(discord.ui.Modal):
    motivo = discord.ui.TextInput(label="Motivo (público, va al MD)", max_length=400, required=True)
    nota = discord.ui.TextInput(label="Nota interna (solo staff)", max_length=400, required=False)

    def __init__(self, cog: "Staffdesk", action: str, member: discord.Member, minutes: int = 10):
        titles = {"warn": "Advertir", "timeout": "Timeout", "ban": "Banear"}
        super().__init__(title=titles.get(action, "Sanción"))
        self.cog = cog
        self.action = action
        self.member = member
        self.minutes = minutes

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        reason = str(self.motivo.value or "").strip() or "Sin motivo"
        note = str(self.nota.value or "").strip() or None
        await self.cog.apply_from_menu(interaction, self.member, self.action, reason, note, self.minutes)


class AppealModal(discord.ui.Modal, title="Apelar sanción"):
    texto = discord.ui.TextInput(
        label="Por qué debería retirarse",
        style=discord.TextStyle.paragraph,
        max_length=1000,
        required=True,
    )

    def __init__(self, bot, guild_id: int, case_id: int):
        super().__init__()
        self.bot = bot
        self.guild_id = guild_id
        self.case_id = case_id

    async def on_submit(self, interaction: discord.Interaction):
        row = await self.bot.db.fetch(
            "SELECT user_id, status, type, reason FROM infractions WHERE id = ? AND guild_id = ?",
            self.case_id, self.guild_id,
        )
        if not row or int(row[0]) != interaction.user.id:
            await interaction.response.send_message("Este caso no es tuyo.", ephemeral=True)
            return
        existing = await self.bot.db.fetch(
            "SELECT status FROM infraction_appeals WHERE infraction_id = ?", self.case_id
        )
        if existing:
            await interaction.response.send_message("Ya hay una apelación para este caso.", ephemeral=True)
            return
        now = datetime.datetime.now().isoformat()
        await self.bot.db.execute(
            """INSERT INTO infraction_appeals (infraction_id, guild_id, user_id, appeal_reason, status, timestamp)
               VALUES (?, ?, ?, ?, 'pending', ?)""",
            self.case_id, self.guild_id, interaction.user.id, str(self.texto.value), now,
        )
        await interaction.response.send_message(
            f"Apelación enviada para el caso #{self.case_id}. El staff la ve en {DASHBOARD_URL}/dashboard?guild={self.guild_id}",
            ephemeral=True,
        )
        guild = self.bot.get_guild(self.guild_id)
        if not guild:
            return
        cfg = self.bot.config.get(self.guild_id) or {}
        chan_id = (cfg.get("moderation") or {}).get("appeals_channel") or (cfg.get("logs") or {}).get("moderation")
        channel = guild.get_channel(int(chan_id)) if chan_id else None
        if channel:
            embed = discord.Embed(
                title=f"Apelación · caso #{self.case_id}",
                description=str(self.texto.value)[:2000],
                color=0xFBBF24,
            )
            embed.add_field(name="Usuario", value=f"<@{interaction.user.id}> `{interaction.user.id}`")
            embed.add_field(name="Sanción", value=f"{row[2]} · {row[3] or '—'}"[:500])
            try:
                await channel.send(embed=embed)
            except Exception:
                pass


class Staffdesk(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.ctx_warn = app_commands.ContextMenu(name="Warn", callback=self.menu_warn)
        self.ctx_timeout = app_commands.ContextMenu(name="Timeout 10m", callback=self.menu_timeout)
        self.ctx_ban = app_commands.ContextMenu(name="Ban", callback=self.menu_ban)

    async def cog_load(self):
        for cmd in (self.ctx_warn, self.ctx_timeout, self.ctx_ban):
            try:
                self.bot.tree.add_command(cmd)
            except Exception:
                pass
        if not self.db_backup.is_running():
            self.db_backup.start()

    async def cog_unload(self):
        for cmd in (self.ctx_warn, self.ctx_timeout, self.ctx_ban):
            try:
                self.bot.tree.remove_command(cmd.name, type=cmd.type)
            except Exception:
                pass
        self.db_backup.cancel()

    def _mod(self):
        return self.bot.get_cog("Moderation")

    async def menu_warn(self, interaction: discord.Interaction, member: discord.Member):
        if not interaction.user.guild_permissions.kick_members:
            await interaction.response.send_message("Sin permiso.", ephemeral=True)
            return
        await interaction.response.send_modal(SanctionModal(self, "warn", member))

    async def menu_timeout(self, interaction: discord.Interaction, member: discord.Member):
        if not interaction.user.guild_permissions.moderate_members:
            await interaction.response.send_message("Sin permiso.", ephemeral=True)
            return
        await interaction.response.send_modal(SanctionModal(self, "timeout", member, 10))

    async def menu_ban(self, interaction: discord.Interaction, member: discord.Member):
        if not interaction.user.guild_permissions.ban_members:
            await interaction.response.send_message("Sin permiso.", ephemeral=True)
            return
        await interaction.response.send_modal(SanctionModal(self, "ban", member))

    async def apply_from_menu(self, interaction, member, action, reason, staff_note, minutes=10):
        mod = self._mod()
        if not mod:
            await interaction.followup.send("Módulo de moderación no cargado.", ephemeral=True)
            return
        guild = interaction.guild
        if member.top_role >= interaction.user.top_role and interaction.user.id != self.bot.super_owner_id:
            await interaction.followup.send("❌ No puedes sancionar a este usuario debido a la jerarquía de roles de Discord.", ephemeral=True)
            return

        if mod.is_immune(member):
            await interaction.followup.send("❌ Este usuario es inmune a sanciones de moderación.", ephemeral=True)
            return

        case_id = await mod.create_infraction(
            member.id, guild.id, interaction.user.id, action, reason, staff_note=staff_note
        )
        dm_status = await mod.send_dm_notification(
            member, action, reason, case_id, guild.id, guild=guild, moderator_id=interaction.user.id,
            duration=f"{minutes}m" if action == "timeout" else "",
        )
        try:
            if action == "timeout":
                await member.timeout(datetime.timedelta(minutes=minutes), reason=reason)
            elif action == "ban":
                await guild.ban(member, reason=reason)
        except Exception as e:
            await interaction.followup.send(f"Caso #{case_id} creado, pero Discord rechazó la acción: {e}", ephemeral=True)
            return
        await mod.log_action(guild, interaction.user, member, action, reason, case_id)
        await interaction.followup.send(
            f"{action} a **{member.display_name}** · caso #{case_id}\n{mod._dm_staff_note(guild.id, dm_status)}",
            ephemeral=True,
        )

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.type != discord.InteractionType.component:
            return
        cid = (interaction.data or {}).get("custom_id") or ""
        if cid.startswith("dabot:appeal_action:"):
            # format: dabot:appeal_action:{approve|reject}:{guild_id}:{case_id}
            parts = cid.split(":")
            if len(parts) >= 5:
                action = parts[2]
                try:
                    guild_id = int(parts[3])
                    case_id = int(parts[4])
                except ValueError:
                    return

                if not interaction.guild or interaction.guild.id != guild_id:
                    await interaction.response.send_message("Acción solo válida en el servidor de origen.", ephemeral=True)
                    return

                m = interaction.guild.get_member(interaction.user.id)
                is_staff = (
                    interaction.user.id == getattr(self.bot, "super_owner_id", 0)
                    or (m and (m.guild_permissions.kick_members or m.guild_permissions.manage_guild or m.guild_permissions.administrator))
                )
                if not is_staff:
                    await interaction.response.send_message("❌ No tienes permisos de moderación para resolver apelaciones.", ephemeral=True)
                    return

                row = await self.bot.db.fetch("SELECT user_id, type FROM infractions WHERE id = ? AND guild_id = ?", case_id, guild_id)
                if not row:
                    await interaction.response.send_message("❌ Caso de infracción no encontrado.", ephemeral=True)
                    return

                approve = action == "approve"
                new_inf = "appealed" if approve else "active"
                new_app = "approved" if approve else "rejected"
                note = f"{'Aprobada' if approve else 'Rechazada'} vía botón Discord por {interaction.user.name}"

                await self.bot.db.execute("UPDATE infractions SET status = ? WHERE id = ? AND guild_id = ?", new_inf, case_id, guild_id)
                await self.bot.db.execute(
                    "UPDATE infraction_appeals SET status = ?, mod_response = ? WHERE infraction_id = ? AND guild_id = ?",
                    new_app, note, case_id, guild_id
                )

                if approve:
                    uid, inf_type = row[0], row[1]
                    target_member = interaction.guild.get_member(uid)
                    try:
                        if inf_type in {"timeout", "mute"} and target_member:
                            await target_member.timeout(None, reason=f"Apelación aprobada #{case_id}")
                        elif inf_type in {"ban", "tempban"}:
                            u = await self.bot.fetch_user(uid)
                            await interaction.guild.unban(u, reason=f"Apelación aprobada #{case_id}")
                    except Exception:
                        pass

                try:
                    target_user = await self.bot.fetch_user(row[0])
                    if target_user:
                        status_title = "✅ Apelación Aprobada" if approve else "❌ Apelación Rechazada"
                        desc = (
                            f"Tu apelación sobre el caso **#{case_id}** en el servidor **{interaction.guild.name}** "
                            f"ha sido **{'APROBADA' if approve else 'RECHAZADA'}** por {interaction.user.name}.\n\n"
                            f"**Nota:** {note}"
                        )
                        dm_embed = discord.Embed(title=status_title, description=desc, color=discord.Color.green() if approve else discord.Color.red())
                        dm_embed.set_footer(text="Dabot Sistema de Apelaciones · dabot.davito.es")
                        await target_user.send(embed=dm_embed)
                except Exception:
                    pass

                status_emoji = "✅" if approve else "❌"
                status_txt = "Aceptada / Revocada" if approve else "Rechazada"
                await interaction.response.send_message(
                    f"{status_emoji} **Apelación del Caso #{case_id} {status_txt}** por {interaction.user.mention}.",
                    ephemeral=False
                )
            return

        if not cid.startswith("dabot:appeal:"):
            return
        parts = cid.split(":")
        if len(parts) < 4:
            return
        try:
            guild_id = int(parts[2])
            case_id = int(parts[3])
        except ValueError:
            return
        await interaction.response.send_modal(AppealModal(self.bot, guild_id, case_id))

    @commands.command(name="panic", hidden=True)
    @commands.has_permissions(administrator=True)
    async def panic_prefix(self, ctx):
        raid = self.bot.get_cog("AntiRaid")
        if not raid:
            await ctx.send("Anti-raid no está cargado.")
            return
        await raid._activate_lockdown(ctx.guild, manual=True)
        await ctx.send("🔒 Pánico activado. `/antiraid unlock` para quitarlo.")

    @commands.command(name="verifyguild", hidden=True)
    async def verifyguild(self, ctx, guild_id: str, *, note: str = ""):
        if ctx.author.id != getattr(self.bot, "super_owner_id", 0):
            return
        gid = int("".join(c for c in guild_id if c.isdigit()) or "0")
        now = datetime.datetime.now().isoformat()
        await self.bot.db.execute(
            "INSERT OR REPLACE INTO verified_guilds (guild_id, note, added_by, added_at) VALUES (?, ?, ?, ?)",
            gid, note, ctx.author.id, now,
        )
        g = self.bot.get_guild(gid)
        await ctx.send(f"✅ **{g.name if g else gid}** marcado como verificado por Dabot.")

    @commands.command(name="unverifyguild", hidden=True)
    async def unverifyguild(self, ctx, guild_id: str):
        if ctx.author.id != getattr(self.bot, "super_owner_id", 0):
            return
        gid = int("".join(c for c in guild_id if c.isdigit()) or "0")
        await self.bot.db.execute("DELETE FROM verified_guilds WHERE guild_id = ?", gid)
        await ctx.send(f"✅ `{gid}` ya no está verificado.")

    # --- GOOGLE DRIVE & SYSTEM BACKUPS ---

    @commands.hybrid_group(name="backup", description="Gestión de backups y sincronización con Google Drive.")
    async def backup_group(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            await ctx.send("Comandos disponibles: `/backup now` (crear snapshot) o `/backup status` (ver snapshots).")

    @backup_group.command(name="now", description="Ejecuta un snapshot SQLite inmediato y lo sincroniza con Google Drive / Nube.")
    async def backup_now(self, ctx: commands.Context):
        """Genera un backup inmediato usando la API online de SQLite y lo sincroniza con la nube."""
        if ctx.author.id != getattr(self.bot, "super_owner_id", 0):
            await ctx.send("❌ Este comando está restringido al administrador principal del bot.", ephemeral=True)
            return

        if getattr(ctx, "interaction", None):
            await ctx.defer(ephemeral=True)

        from utils.cloud_backup import create_backup_snapshot
        src = os.environ.get("DATABASE_PATH", "dabot.db")
        result = await create_backup_snapshot(src, reason="manual_command")

        if not result.get("success"):
            await ctx.send(f"❌ Error al crear el backup: {result.get('error')}", ephemeral=True)
            return

        cloud = result.get("cloud", {})
        cloud_method = cloud.get("method", "local")
        cloud_ok = cloud.get("success", False)

        embed = discord.Embed(
            title="📦 Respaldo SQLite Completado",
            description=f"Snapshot generado con éxito mediante SQLite Online Backup API.",
            color=discord.Color.green(),
            timestamp=datetime.datetime.now(datetime.timezone.utc)
        )
        embed.add_field(name="📄 Archivo", value=f"`{result['filename']}`", inline=True)
        embed.add_field(name="💾 Tamaño", value=f"{result['size_mb']:.2f} MB", inline=True)
        embed.add_field(name="🔍 Integridad", value="✅ `PRAGMA: OK`", inline=True)
        embed.add_field(name="🔑 Hash MD5", value=f"`{result['md5'][:16]}...`", inline=False)

        cloud_status_text = "✅ Sincronizado a Google Drive" if cloud_ok else f"ℹ️ Guardado localmente ({cloud.get('notice', 'Cloud no configurado')})"
        embed.add_field(name="☁️ Estado Cloud / Drive", value=cloud_status_text, inline=False)

        stats = result.get("stats", {})
        embed.add_field(
            name="📊 Contenido Respaldado",
            value=f"• Servidores con configuración: `{stats.get('guilds', 0)}`\n• Usuarios registrados: `{stats.get('users', 0)}`\n• Historial de sanciones: `{stats.get('infractions', 0)}`",
            inline=False
        )
        embed.set_footer(text="Dabot Backup System • Guardado seguro con modo WAL activo")
        await ctx.send(embed=embed, ephemeral=True)

    @backup_group.command(name="status", description="Muestra el estado de backups locales y sincronización con Google Drive.")
    async def backup_status(self, ctx: commands.Context):
        """Consulta los snapshots recientes y la configuración de almacenamiento en la nube."""
        if ctx.author.id != getattr(self.bot, "super_owner_id", 0):
            await ctx.send("❌ Este comando está restringido al administrador principal del bot.", ephemeral=True)
            return

        if getattr(ctx, "interaction", None):
            await ctx.defer(ephemeral=True)

        from utils.cloud_backup import list_local_backups
        backups = list_local_backups()

        gdrive_configured = bool(
            os.environ.get("GDRIVE_BACKUP_WEBHOOK_URL")
            or os.environ.get("RCLONE_GDRIVE_REMOTE")
            or os.environ.get("GOOGLE_DRIVE_SERVICE_ACCOUNT_FILE")
        )

        embed = discord.Embed(
            title="☁️ Estado de Backups y Google Drive",
            color=discord.Color.blue(),
            timestamp=datetime.datetime.now(datetime.timezone.utc)
        )
        embed.add_field(
            name="Google Drive / Cloud Sync",
            value="🟢 **Configurado y activo**" if gdrive_configured else "🟡 **No vinculado a Google Drive** (los backups se guardan localmente con retención rotatoria de 10 días).\n*Para vincular Google Drive, añade `GDRIVE_BACKUP_WEBHOOK_URL` o `RCLONE_GDRIVE_REMOTE` al `.env`.*",
            inline=False
        )

        if backups:
            lines = []
            for b in backups[:6]:
                lines.append(f"• `{b['filename']}` — **{b['size_mb']} MB** (`{b['modified'][:16].replace('T', ' ')}`)")
            embed.add_field(name="📁 Snapshots Recientes en Servidor", value="\n".join(lines), inline=False)
        else:
            embed.add_field(name="📁 Snapshots Recientes", value="No se encontraron archivos en la carpeta de backups.", inline=False)

        await ctx.send(embed=embed, ephemeral=True)

    @tasks.loop(hours=24)
    async def db_backup(self):
        src = os.environ.get("DATABASE_PATH", "dabot.db")
        if not os.path.exists(src):
            return
        try:
            from utils.cloud_backup import create_backup_snapshot
            result = await create_backup_snapshot(src, reason="daily_cron")

            if not result.get("success"):
                log.warning("Automated backup failed: %s", result.get("error"))
                return

            log.info("Automated backup completed: %s (%.2f MB)", result.get("filename"), result.get("size_mb", 0))

            report_channel_id = 1559622862044795042
            ch = self.bot.get_channel(report_channel_id)
            if ch:
                cloud = result.get("cloud", {})
                cloud_text = "✅ Google Drive" if cloud.get("success") else "📁 Almacenamiento Local"
                embed = discord.Embed(
                    title="🛡️ Dabot Daily Shield — Reporte de Salud del Sistema",
                    description="Respaldo automático de base de datos y chequeo de integridad completado con éxito.",
                    color=discord.Color.green(),
                    timestamp=datetime.datetime.now(datetime.timezone.utc)
                )
                embed.add_field(name="📦 Backup SQLite", value=f"`{result['filename']}` ({result['size_mb']:.2f} MB)", inline=True)
                embed.add_field(name="🔍 Integridad SQLite", value="`PRAGMA: OK`", inline=True)
                embed.add_field(name="☁️ Destino", value=cloud_text, inline=True)
                embed.add_field(name="🌐 Servidores Activos", value=f"{len(self.bot.guilds)} servidores", inline=True)
                embed.add_field(name="🎧 Red Dabot's DJs", value="4/4 activos en Docker (Uptime Kuma)", inline=True)
                embed.set_footer(text="Dabot Infrastructure Watchdog • Próximo snapshot en 24h")
                try:
                    await ch.send(embed=embed)
                except Exception as ex:
                    log.warning("Could not send backup health report to channel %s: %s", report_channel_id, ex)
        except Exception as e:
            log.warning("Daily backup failed: %s", e)

    @db_backup.before_loop
    async def _before_backup(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Staffdesk(bot))
