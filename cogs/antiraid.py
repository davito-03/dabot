import discord
from discord.ext import commands
from discord import app_commands
import logging
import datetime
import asyncio
import re
import unicodedata
from collections import defaultdict
from typing import Optional
from utils.slash_roots import PermissionGroup, attach_security_subgroup, detach_subgroup

class AntiRaid(commands.Cog):
    """
    Detects join floods and automatically locks down the server.
    Tracks joins in a time window and triggers protection when threshold is exceeded.
    """
    def __init__(self, bot):
        self.bot = bot
        self.logger = logging.getLogger('Dabot.AntiRaid')
        # {guild_id: [join_timestamps]}
        self.join_tracker: dict[int, list[float]] = defaultdict(list)
        # {guild_id: [join_profile_dicts]}
        self.join_profiles: dict[int, list[dict]] = defaultdict(list)
        # {guild_id: True} — currently in lockdown
        self.active_lockdowns: dict[int, bool] = {}

    async def cog_load(self):
        attach_security_subgroup(self.bot, self, self.antiraid_group)
        try:
            await self.bot.db.execute("ALTER TABLE antiraid_config ADD COLUMN dehoist_enabled INTEGER DEFAULT 0")
        except Exception:
            pass

    async def cog_unload(self):
        detach_subgroup(self.bot, "security", "antiraid")

    antiraid_group = PermissionGroup(
        name="antiraid",
        description="Anti-raid protection system.",
        required_perms={"manage_guild": True},
    )

    @antiraid_group.command(name="setup", description="Configure anti-raid protection.")
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.describe(
        threshold="Number of joins to trigger raid detection (default: 10)",
        window="Time window in seconds (default: 10)",
        channel="Channel for raid alerts",
        lockdown_minutes="Auto-unlock after X minutes (default: 5)"
    )
    async def antiraid_setup(self, interaction: discord.Interaction,
                              channel: discord.TextChannel,
                              threshold: int = 10,
                              window: int = 10,
                              lockdown_minutes: int = 5):
        await interaction.response.defer(ephemeral=True)

        await self.bot.db.execute(
            """INSERT OR REPLACE INTO antiraid_config 
               (guild_id, enabled, join_threshold, window_seconds, alert_channel_id, lockdown_minutes) 
               VALUES (?, 1, ?, ?, ?, ?)""",
            interaction.guild.id, threshold, window, channel.id, lockdown_minutes
        )

        embed = discord.Embed(
            title="🛡️ Anti-Raid Configured",
            description=(
                f"**Threshold:** {threshold} joins in {window}s\n"
                f"**Alert Channel:** {channel.mention}\n"
                f"**Auto-unlock:** {lockdown_minutes} minutes"
            ),
            color=discord.Color.green()
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @antiraid_group.command(name="disable", description="Disable anti-raid protection.")
    @app_commands.checks.has_permissions(administrator=True)
    async def antiraid_disable(self, interaction: discord.Interaction):
        await self.bot.db.execute(
            "UPDATE antiraid_config SET enabled = 0 WHERE guild_id = ?",
            interaction.guild.id
        )
        await interaction.response.send_message("✅ Anti-raid disabled.", ephemeral=True)

    @antiraid_group.command(name="dehoist", description="Activa o desactiva la moderación y renombrado automático de apodos (por defecto desactivado).")
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.describe(activar="True para activar moderación de apodos, False para desactivar")
    async def antiraid_dehoist(self, interaction: discord.Interaction, activar: bool):
        await self.bot.db.execute(
            """INSERT INTO antiraid_config (guild_id, enabled, dehoist_enabled)
               VALUES (?, 0, ?)
               ON CONFLICT(guild_id) DO UPDATE SET dehoist_enabled = excluded.dehoist_enabled""",
            interaction.guild.id, 1 if activar else 0
        )
        estado = "activada" if activar else "desactivada"
        await interaction.response.send_message(
            f"✅ Moderación automática de apodos (dehoist) **{estado}** para este servidor.",
            ephemeral=True
        )

    @antiraid_group.command(name="simulate", description="☢️ SUPER OWNER: simula un raid de mensajes.")
    @app_commands.describe(amount="Cantidad de mensajes (máx 50)", content="Texto de la simulación")
    async def antiraid_simulate(self, interaction: discord.Interaction, amount: int = 10, content: str = "🚨 **RAID SIMULATION** 🚨"):
        if interaction.user.id != getattr(self.bot, "super_owner_id", 0):
            await interaction.response.send_message("❌ Solo el superusuario puede simular un raid.", ephemeral=True)
            return
        amount = min(amount, 50)
        await interaction.response.send_message(f"⚠️ Simulación de raid ({amount} mensajes)...", ephemeral=True)
        channel = interaction.channel
        for i in range(amount):
            try:
                await channel.send(f"{content} `#{i+1}`")
                await asyncio.sleep(0.5)
            except Exception as e:
                await interaction.followup.send(f"❌ Raid detenido: {e}", ephemeral=True)
                break

    @antiraid_group.command(name="status", description="Check current anti-raid status.")
    async def antiraid_status(self, interaction: discord.Interaction):
        config = await self.bot.db.fetch(
            "SELECT enabled, join_threshold, window_seconds, alert_channel_id, lockdown_minutes, dehoist_enabled FROM antiraid_config WHERE guild_id = ?",
            interaction.guild.id
        )
        if not config:
            await interaction.response.send_message("❌ Anti-raid not configured. Use `/security antiraid setup`.", ephemeral=True)
            return

        enabled = bool(config[0])
        threshold = config[1]
        window = config[2]
        channel_id = config[3]
        lockdown_min = config[4]
        dehoist_enabled = bool(config[5]) if len(config) > 5 and config[5] is not None else False
        is_locked = self.active_lockdowns.get(interaction.guild.id, False)
        channel = interaction.guild.get_channel(channel_id)

        embed = discord.Embed(
            title="🛡️ Anti-Raid Status",
            color=discord.Color.red() if is_locked else (discord.Color.green() if enabled else discord.Color.greyple())
        )
        embed.add_field(name="Enabled", value="✅ Yes" if enabled else "❌ No", inline=True)
        embed.add_field(name="Lockdown Active", value="🔒 YES" if is_locked else "🔓 No", inline=True)
        embed.add_field(name="Auto-dehoist", value="✅ Enabled" if dehoist_enabled else "❌ Disabled", inline=True)
        embed.add_field(name="Threshold", value=f"{threshold} joins / {window}s", inline=True)
        embed.add_field(name="Alert Channel", value=channel.mention if channel else "Not set", inline=True)
        embed.add_field(name="Auto-unlock", value=f"{lockdown_min} minutes", inline=True)

        await interaction.response.send_message(embed=embed, ephemeral=True)

    def _is_super(self, user_id: int) -> bool:
        return int(user_id) == int(getattr(self.bot, "super_owner_id", 0) or 0)

    @commands.command(name="raid", aliases=["raidtest"])
    @commands.cooldown(1, 45, commands.BucketType.user)
    async def raid_prefix(self, ctx: commands.Context, guild_id: str, *, extra: str = None):
        """Superuser only. !raid <id> [veces] [texto] — drill anti-raid; spam text N times per public channel."""
        if not self._is_super(ctx.author.id):
            await ctx.send("⛔ Solo el superusuario puede usar `!raid`.")
            return
        try:
            gid = int(guild_id.strip())
        except ValueError:
            await ctx.send("❌ Uso: `!raid <id>` · `!raid <id> texto` · `!raid <id> 10 texto`")
            return
        guild = self.bot.get_guild(gid)
        if not guild:
            await ctx.send(f"❌ El bot no está en `{gid}` (o el ID es incorrecto).")
            return

        copies = 3
        texto = None
        if extra and extra.strip():
            parts = extra.strip().split(None, 1)
            if parts[0].isdigit():
                copies = int(parts[0])
                texto = parts[1].strip() if len(parts) > 1 else None
            else:
                texto = extra.strip()
        copies = max(1, copies)

        await ctx.send(f"☢️ Drill sobre **{guild.name}** (`{guild.id}`)…")
        report = await self.run_raid_drill(guild, tester=ctx.author)
        spam = {"sent": 0, "channels": 0, "skipped": 0, "errors": 0, "copies": copies}
        if texto:
            spam = await self._spam_raid_text(guild, texto, copies=copies)

        embed = discord.Embed(
            title="☢️ Raid drill",
            description=(
                f"Lanzado desde **{ctx.guild.name if ctx.guild else 'MD'}** hacia "
                f"**{guild.name}** (`{guild.id}`)."
            ),
            color=discord.Color.orange() if report.get("triggered") else discord.Color.gold(),
            timestamp=datetime.datetime.now(),
        )
        embed.add_field(name="Anti-raid", value="activo" if report.get("enabled") else "apagado / sin setup", inline=True)
        embed.add_field(
            name="Umbral",
            value=f"{report.get('threshold')} joins / {report.get('window')}s" if report.get("threshold") else "—",
            inline=True,
        )
        embed.add_field(name="Lockdown", value="sí, disparado" if report.get("triggered") else "no", inline=True)
        embed.add_field(name="Alerta en destino", value="enviada" if report.get("alerted") else "no hay canal / falló", inline=True)
        embed.add_field(name="Joins inyectados", value=str(report.get("injected") or 0), inline=True)
        if texto:
            embed.add_field(
                name="Spam de texto",
                value=(
                    f"**{spam.get('copies', copies)}×** por canal · "
                    f"{spam.get('sent', 0)} msgs en {spam.get('channels', 0)} canales · "
                    f"omitidos {spam.get('skipped', 0)} · errores {spam.get('errors', 0)}"
                ),
                inline=False,
            )
        embed.add_field(name="Notas", value=report.get("note") or "—", inline=False)
        embed.set_footer(text="Prueba de integridad Dabot · las repeticiones son las que indiques × hasta 20 canales públicos")
        await ctx.send(embed=embed)

    def _raid_spam_skip_channel(self, ch: discord.abc.GuildChannel) -> bool:
        if not isinstance(ch, discord.TextChannel):
            return True
        name = (ch.name or "").lower()
        cat = (ch.category.name.lower() if ch.category else "")
        skip_names = (
            "logs-", "log-", "staff", "sanciones", "ticket-", "abre-ticket",
            "verificacion", "verify", "reglas", "rules", "anuncios", "announcements",
        )
        if name.startswith(skip_names) or name in ("reglas", "rules", "anuncios", "announcements", "bienvenida", "welcome"):
            return True
        skip_cats = ("log", "staff", "ticket", "información", "information", "mod")
        if any(s in cat for s in skip_cats):
            return True
        return False

    async def _spam_raid_text(self, guild: discord.Guild, text: str, copies: int = 3) -> dict:
        payload = text[:1900]
        copies = max(1, int(copies or 3))
        targets = []
        skipped = 0
        for ch in sorted(guild.text_channels, key=lambda c: (c.position, c.id)):
            if self._raid_spam_skip_channel(ch):
                skipped += 1
                continue
            perms = ch.permissions_for(guild.me) if guild.me else None
            if not perms or not perms.send_messages:
                skipped += 1
                continue
            targets.append(ch)
            if len(targets) >= 20:
                break
        sent = 0
        errors = 0
        for ch in targets:
            for _n in range(copies):
                try:
                    await ch.send(payload, allowed_mentions=discord.AllowedMentions.none())
                    sent += 1
                except Exception:
                    errors += 1
                    break
                await asyncio.sleep(0.25)
        return {"sent": sent, "channels": len(targets), "skipped": skipped, "errors": errors, "copies": copies}

    async def run_raid_drill(self, guild: discord.Guild, *, tester: discord.abc.User) -> dict:
        """Inject a join-flood into the same path as on_member_join and report what anti-raid did."""
        config = await self.bot.db.fetch(
            "SELECT enabled, join_threshold, window_seconds, alert_channel_id, lockdown_minutes FROM antiraid_config WHERE guild_id = ?",
            guild.id,
        )
        out = {
            "enabled": False,
            "threshold": None,
            "window": None,
            "injected": 0,
            "triggered": False,
            "alerted": False,
            "note": "",
        }
        if not config:
            out["note"] = "No hay `/security antiraid setup` en ese servidor. El drill no puede disparar lockdown."
            await self._post_drill_notice(guild, tester, triggered=False, extra=out["note"])
            return out

        enabled, threshold, window, channel_id, lockdown_min = config
        out["enabled"] = bool(enabled)
        out["threshold"] = int(threshold or 10)
        out["window"] = int(window or 10)
        n = max(int(threshold or 10), 1)
        now = datetime.datetime.now().timestamp()
        self.join_tracker[guild.id] = [now] * n
        out["injected"] = n

        if not enabled:
            out["note"] = f"Anti-raid está DESACTIVADO. Con umbral {n}/{window}s SÍ se habría disparado. Actívalo con `/security antiraid setup`."
            await self._post_drill_notice(guild, tester, triggered=False, extra=out["note"])
            self.join_tracker[guild.id].clear()
            return out

        fired = await self._trip_lockdown(guild, count=n, window=window, channel_id=channel_id, lockdown_min=lockdown_min, test=True, tester=tester)
        out["triggered"] = bool(fired)
        out["alerted"] = bool(fired)
        out["note"] = "Lockdown del anti-raid de Dabot disparado (sube verification_level)." if fired else "No se disparó (¿ya estaba en lockdown?)."
        return out

    async def _post_drill_notice(self, guild: discord.Guild, tester, *, triggered: bool, extra: str = ""):
        config = await self.bot.db.fetch(
            "SELECT alert_channel_id FROM antiraid_config WHERE guild_id = ?", guild.id
        )
        channel = None
        if config and config[0]:
            channel = guild.get_channel(config[0])
        if not channel:
            logs = (self.bot.config.get(guild.id) or {}).get("logs") or {}
            for key in ("moderation", "joins", "hijack"):
                raw = logs.get(key)
                if raw:
                    try:
                        channel = guild.get_channel(int(raw))
                    except (TypeError, ValueError):
                        channel = None
                    if channel:
                        break
        if not channel:
            return
        embed = discord.Embed(
            title="☢️ Raid drill (superusuario)",
            description=(
                f"Prueba de integridad lanzada por <@{tester.id}> (`{tester.id}`).\n"
                f"{'Lockdown activado.' if triggered else 'Lockdown no activado.'}\n"
                f"{extra}"
            )[:4000],
            color=discord.Color.orange(),
            timestamp=datetime.datetime.now(),
        )
        try:
            await channel.send(embed=embed)
        except Exception:
            pass

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return

        # Auditar nombre contra trolls/zalgo/dehoist/suplantación
        try:
            await self._audit_member_name(member)
        except Exception as e:
            self.logger.debug(f"Error auditando nombre de {member.id}: {e}")

        guild_id = member.guild.id
        config = await self.bot.db.fetch(
            "SELECT enabled, join_threshold, window_seconds, alert_channel_id, lockdown_minutes FROM antiraid_config WHERE guild_id = ?",
            guild_id
        )
        if not config or not config[0]:
            return

        _, threshold, window, channel_id, lockdown_min = config
        now = datetime.datetime.now().timestamp()
        now_dt = datetime.datetime.now(datetime.timezone.utc)
        created_dt = getattr(member, "created_at", now_dt)
        age_hours = max(0.0, (now_dt - created_dt).total_seconds() / 3600.0)

        profile = {
            "time": now,
            "user_id": member.id,
            "age_hours": age_hours,
            "has_avatar": bool(member.avatar),
            "name": (member.name or "").lower(),
        }

        self.join_tracker[guild_id].append(now)
        self.join_profiles[guild_id].append(profile)
        cutoff = now - window
        self.join_tracker[guild_id] = [t for t in self.join_tracker[guild_id] if t > cutoff]
        self.join_profiles[guild_id] = [p for p in self.join_profiles[guild_id] if p["time"] > cutoff]

        recent_joins = self.join_profiles[guild_id]
        total_joins = len(recent_joins)

        # Análisis de riesgo por entropía
        risk_points = 0.0
        suspicious_reasons = []

        fresh_accounts = sum(1 for p in recent_joins if p["age_hours"] < 24)
        if fresh_accounts >= 2:
            risk_points += fresh_accounts * 2.0
            suspicious_reasons.append(f"{fresh_accounts} cuentas creadas hace < 24h")

        default_avatars = sum(1 for p in recent_joins if not p["has_avatar"])
        if default_avatars >= 2:
            risk_points += default_avatars * 1.5
            suspicious_reasons.append(f"{default_avatars} cuentas con avatar por defecto")

        names = [p["name"] for p in recent_joins]
        if len(names) >= 3:
            base_prefixes = [re.sub(r"\d+", "", n) for n in names]
            from collections import Counter
            common_prefix, prefix_count = Counter(base_prefixes).most_common(1)[0]
            if len(common_prefix) >= 3 and prefix_count >= 3:
                risk_points += prefix_count * 2.5
                suspicious_reasons.append(f"Patrón de nombres repetido ({prefix_count} similares)")

        effective_threshold = max(2, threshold - int(risk_points / 2.5))
        triggered = (total_joins >= threshold) or (total_joins >= effective_threshold and risk_points >= 4.0)

        if triggered:
            await self._trip_lockdown(
                member.guild,
                count=total_joins,
                window=window,
                channel_id=channel_id,
                lockdown_min=lockdown_min,
                suspicious_reasons=suspicious_reasons,
                risk_points=round(risk_points, 1),
            )

    async def _trip_lockdown(self, guild, *, count, window, channel_id, lockdown_min, test=False, tester=None, suspicious_reasons=None, risk_points=0.0):
        if self.active_lockdowns.get(guild.id):
            return False
        self.logger.warning(
            "RAID %s in %s (%s) — %s joins / %ss (Risk Score: %s)",
            "DRILL" if test else "DETECTED",
            guild.name, guild.id, count, window, risk_points
        )
        await self._activate_lockdown(guild, manual=test)
        if channel_id:
            channel = guild.get_channel(channel_id)
            if channel:
                title = "☢️ RAID DRILL — LOCKDOWN" if test else "🚨 RAID DETECTED — AUTO-LOCKDOWN ACTIVATED"
                desc = (
                    f"**{count} joins** en **{window} s**.\n"
                    f"Nivel de verificación subido al máximo (Discord + Web Estricta).\n"
                    f"Auto-unlock en **{lockdown_min} minutos**."
                )
                if suspicious_reasons:
                    desc += f"\n\n🧠 **Entropía Predictiva (Riesgo {risk_points}):**\n• " + "\n• ".join(suspicious_reasons)
                if test and tester:
                    desc = f"Prueba del superusuario <@{tester.id}>.\n" + desc
                embed = discord.Embed(
                    title=title,
                    description=desc,
                    color=discord.Color.orange() if test else discord.Color.red(),
                    timestamp=datetime.datetime.now(),
                )
                embed.set_footer(text="Use /security antiraid unlock to manually unlock")
                try:
                    await channel.send(embed=embed)
                except Exception:
                    pass
        self.bot.loop.create_task(self._auto_unlock(guild, lockdown_min))
        self.join_tracker[guild.id].clear()
        self.join_profiles[guild.id].clear()
        return True

    async def _activate_lockdown(self, guild: discord.Guild, manual=False):
        """Raise verification, mute @everyone in text channels."""
        self.active_lockdowns[guild.id] = True
        try:
            self._previous_verification = getattr(self, '_previous_verification', {})
            self._previous_verification[guild.id] = guild.verification_level
            await guild.edit(verification_level=discord.VerificationLevel.highest,
                           reason="Anti-Raid: Lockdown activated")
            try:
                await self.bot.db.execute(
                    "UPDATE verification_config SET security_level = 'strict' WHERE guild_id = ?",
                    guild.id
                )
            except Exception:
                pass
        except discord.Forbidden:
            self.logger.error(f"Cannot raise verification for {guild.name}: Missing permissions")
        except Exception as e:
            self.logger.error(f"Lockdown error for {guild.name}: {e}")

        saved = {}
        everyone = guild.default_role
        for ch in list(guild.text_channels)[:80]:
            try:
                ow = ch.overwrites_for(everyone)
                saved[ch.id] = ow.send_messages
                if ow.send_messages is not False:
                    ow.send_messages = False
                    await ch.set_permissions(everyone, overwrite=ow, reason="Dabot raid panic")
                    await asyncio.sleep(0.2)
            except Exception:
                continue
        self._saved_sends = getattr(self, "_saved_sends", {})
        self._saved_sends[guild.id] = saved
        self.logger.info(f"🔒 Lockdown activated for {guild.name} (muted {len(saved)} channels)")

    async def _deactivate_lockdown(self, guild: discord.Guild):
        """Restore verification level and channel send perms."""
        self.active_lockdowns.pop(guild.id, None)
        saved = getattr(self, "_saved_sends", {}).pop(guild.id, {})
        everyone = guild.default_role
        for ch_id, prev in list(saved.items())[:80]:
            ch = guild.get_channel(ch_id)
            if not ch:
                continue
            try:
                ow = ch.overwrites_for(everyone)
                ow.send_messages = prev
                await ch.set_permissions(everyone, overwrite=ow, reason="Dabot raid unlock")
                await asyncio.sleep(0.2)
            except Exception:
                continue
        try:
            previous = getattr(self, '_previous_verification', {}).get(guild.id, discord.VerificationLevel.medium)
            await guild.edit(verification_level=previous,
                           reason="Anti-Raid: Lockdown deactivated")
            try:
                await self.bot.db.execute(
                    "UPDATE verification_config SET security_level = 'normal' WHERE guild_id = ?",
                    guild.id
                )
            except Exception:
                pass
            self.logger.info(f"🔓 Lockdown deactivated for {guild.name}")

            # Notify alert channel
            config = await self.bot.db.fetch(
                "SELECT alert_channel_id FROM antiraid_config WHERE guild_id = ?", guild.id
            )
            if config and config[0]:
                channel = guild.get_channel(config[0])
                if channel:
                    embed = discord.Embed(
                        title="🔓 Lockdown Deactivated",
                        description="Server verification level has been restored.",
                        color=discord.Color.green(),
                        timestamp=datetime.datetime.now()
                    )
                    await channel.send(embed=embed)
        except Exception as e:
            self.logger.error(f"Unlock error for {guild.name}: {e}")

    async def _auto_unlock(self, guild: discord.Guild, minutes: int):
        """Auto-unlock after X minutes."""
        await asyncio.sleep(minutes * 60)
        live_guild = self.bot.get_guild(guild.id)
        if not live_guild:
            self.active_lockdowns.pop(guild.id, None)
            self.logger.info("Auto-unlock omitido: el bot ya no está en el servidor %s", getattr(guild, 'id', '?'))
            return
        if self.active_lockdowns.get(live_guild.id):
            await self._deactivate_lockdown(live_guild)

    # ══════════════════════════════════════════════════════════════════
    #  Auditoría de Nombres Troll / Dehoist / Suplantación
    # ══════════════════════════════════════════════════════════════════
    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if after.bot or not after.guild:
            return
        if before.display_name != after.display_name:
            try:
                await self._audit_member_name(after)
            except Exception as e:
                self.logger.debug(f"Error auditando cambio de apodo de {after.id}: {e}")

    async def _audit_member_name(self, member: discord.Member) -> bool:
        """Audita el nombre/apodo del miembro para evitar nombres troll, invisibles, dehoist y suplantación."""
        if member.bot or not member.guild:
            return False

        # Si el miembro es administrador o moderador legítimo, no auditar
        if member.guild_permissions.administrator or member.guild_permissions.manage_guild:
            return False

        # Solo auditar y renombrar si el servidor tiene activado explícitamente tanto el anti-raid como el dehoist (por defecto desactivados)
        try:
            cfg = await self.bot.db.fetch(
                "SELECT enabled, dehoist_enabled FROM antiraid_config WHERE guild_id = ?", member.guild.id
            )
            if not cfg:
                return False
            antiraid_enabled = bool(cfg[0])
            dehoist_enabled = bool(cfg[1]) if len(cfg) > 1 and cfg[1] is not None else False
            if not antiraid_enabled or not dehoist_enabled:
                return False
        except Exception as e:
            self.logger.debug(f"Error comprobando configuración antiraid para {member.guild.id}: {e}")
            return False

        name = member.display_name
        is_troll = False
        reason = ""

        # 1. Caracteres invisibles o espacios cero
        invisible_chars = ['\u200b', '\u200c', '\u200d', '\ufeff', '\u200e', '\u200f', '\u2800']
        if any(c in name for c in invisible_chars) or not name.strip():
            is_troll = True
            reason = "Nombre invisible o caracteres de ancho cero"

        # 2. Dehoist (caracteres especiales al inicio para posicionarse arriba en la lista)
        # Excluimos '.', '-', '_', '\'' ya que son caracteres comunes y habituales en nombres de Discord
        hoist_chars = set("!\"#$%&()*+,/:;<=>?@[\\]^`{|}~")
        if name and name[0] in hoist_chars:
            is_troll = True
            reason = f"Caracter dehoist al inicio ('{name[0]}')"

        # 3. Zalgo extremo (exceso de acentos/marcas diacríticas)
        if not is_troll:
            combining_count = sum(1 for c in name if unicodedata.combining(c))
            if combining_count > 4 or (len(name) > 0 and (combining_count / len(name)) > 0.3):
                is_troll = True
                reason = "Texto Zalgo / caracteres distorsionados"

        # 4. Suplantación de Staff / Dabot
        if not is_troll:
            lower = name.lower()
            impersonation_keywords = ["admin", "administrator", "moderador", "moderator", "staff", "dueño", "owner", "dabot", "nexo", "soporte", "support"]
            for kw in impersonation_keywords:
                if re.search(rf"\b{kw}\b", lower):
                    is_troll = True
                    reason = f"Posible suplantación de staff ('{kw}')"
                    break

        if is_troll:
            new_nick = f"Miembro-{member.id % 10000:04d}"
            try:
                await member.edit(nick=new_nick, reason=f"Seguridad Dabot: {reason}")
                self.logger.info(f"🛡️ Apodo moderado para {member} ({member.id}) -> {new_nick} ({reason})")

                try:
                    await member.send(
                        f"⚠️ Tu apodo en **{member.guild.name}** ha sido cambiado automáticamente a `{new_nick}`.\n"
                        f"**Motivo:** {reason}."
                    )
                except Exception:
                    pass

                config = await self.bot.db.fetch(
                    "SELECT alert_channel_id FROM antiraid_config WHERE guild_id = ?", member.guild.id
                )
                if config and config[0]:
                    channel = member.guild.get_channel(config[0])
                    if channel:
                        embed = discord.Embed(
                            title="🛡️ Moderación Automática de Nombre Troll",
                            description=(
                                f"**Usuario:** {member.mention} (`{member.id}`)\n"
                                f"**Nombre detectado:** `{name}`\n"
                                f"**Nuevo apodo:** `{new_nick}`\n"
                                f"**Motivo:** {reason}"
                            ),
                            color=discord.Color.gold(),
                            timestamp=datetime.datetime.now()
                        )
                        await channel.send(embed=embed)
                return True
            except discord.Forbidden:
                self.logger.debug(f"Permisos insuficientes para cambiar apodo a {member.id}")
            except Exception as e:
                self.logger.debug(f"Error moderando apodo de {member.id}: {e}")
        return False

    # ══════════════════════════════════════════════════════════════════
    #  Comandos Top-Level: /security antiraid lockdown, /security antiraid panic, /security antiraid unlock
    # ══════════════════════════════════════════════════════════════════
    @antiraid_group.command(name="lockdown", description="Bloquea de emergencia los canales de texto del servidor.")
    @app_commands.describe(
        tiempo="Tiempo en minutos (ej: 10) o con unidad (ej: 15m, 1h). Opcional.",
        motivo="Motivo del estado de emergencia"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def slash_lockdown(
        self,
        interaction: discord.Interaction,
        tiempo: Optional[str] = None,
        motivo: Optional[str] = "Alerta de seguridad / Raid"
    ):
        if not interaction.guild:
            await interaction.response.send_message("❌ Comando disponible solo en un servidor.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=False)
        minutes = 0
        if tiempo:
            t = tiempo.strip().lower()
            if t.endswith("m"):
                minutes = int(t[:-1]) if t[:-1].isdigit() else 0
            elif t.endswith("h"):
                minutes = int(t[:-1]) * 60 if t[:-1].isdigit() else 0
            elif t.isdigit():
                minutes = int(t)

        await self._activate_lockdown(interaction.guild, manual=True)

        desc = f"🔒 **Servidor puesto en estado de LOCKDOWN de emergencia.**\n\n**Motivo:** {motivo}"
        if minutes > 0:
            desc += f"\n**Desbloqueo automático en:** {minutes} minutos."
            self.bot.loop.create_task(self._auto_unlock(interaction.guild, minutes))

        embed = discord.Embed(
            title="🚨 ESTADO DE EMERGENCIA: LOCKDOWN ACTIVADO",
            description=desc,
            color=discord.Color.red(),
            timestamp=datetime.datetime.now()
        )
        embed.set_footer(text=f"Activado por {interaction.user.display_name} • Usa /security antiraid unlock para desbloquear")
        await interaction.followup.send(embed=embed)

    @antiraid_group.command(name="panic", description="¡MODO PÁNICO! Silencia y bloquea inmediatamente el servidor completo.")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def slash_panic(self, interaction: discord.Interaction):
        await self.slash_lockdown.callback(self, interaction, tiempo="10", motivo="MODO PÁNICO ACTIVADO")

    @antiraid_group.command(name="unlock", description="Desbloquea los canales y levanta el estado de emergencia.")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def slash_unlock(self, interaction: discord.Interaction):
        if not interaction.guild:
            await interaction.response.send_message("❌ Comando disponible solo en un servidor.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=False)
        await self._deactivate_lockdown(interaction.guild)
        embed = discord.Embed(
            title="🔓 ESTADO DE EMERGENCIA FINALIZADO",
            description="El servidor ha sido desbloqueado y los permisos han sido restaurados con éxito.",
            color=discord.Color.green(),
            timestamp=datetime.datetime.now()
        )
        await interaction.followup.send(embed=embed)


async def setup(bot):
    await bot.add_cog(AntiRaid(bot))

