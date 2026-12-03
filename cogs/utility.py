import logging
import discord
from discord import app_commands
from discord.ext import commands, tasks
import datetime
import re
import aiohttp
import socket
import asyncio
import ssl
import time
from urllib.parse import urlparse

class Utility(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.logger = logging.getLogger('Dabot')
        self.reminder_loop.start()

    def cog_unload(self):
        self.reminder_loop.cancel()

    @commands.Cog.listener()
    async def on_ready(self):
        self.logger.info('Utility Cog loaded.')

    # ══════════════════════════════════════════════════════════════════════
    #  /help — Paginated help with updated categories
    # ══════════════════════════════════════════════════════════════════════
    @commands.hybrid_command(name="help", description="Show the help menu.")
    async def help(self, ctx):
        await ctx.defer()
        try:
            guild_id = ctx.guild.id if ctx.guild else None
            from utils.helpers import guild_lang
            lang = guild_lang(self.bot, guild_id)

            view = HelpSelectView(self.bot, ctx.author)

            ping = round(self.bot.latency * 1000)
            cogs_count = len([c for c in self.bot.cogs if c not in HIDDEN_COGS])

            embed = discord.Embed(
                title=self.bot.i18n.get("help.title", lang) or "Ayuda Dabot",
                description=self.bot.i18n.get("help.description", lang) or "Elige una categoría en el menú.",
                color=discord.Color.from_rgb(43, 45, 49)
            )

            if lang == 'es':
                embed.add_field(
                    name="Cómo usarlo",
                    value=(
                        "Elige una categoría abajo. Los **nombres slash van en inglés** (Discord no acepta tildes en el nombre).\n"
                        "`/start` configura el servidor · `/util panel` abre el panel."
                    ),
                    inline=False
                )
                embed.add_field(
                    name="Web — dabot.davito.es",
                    value=(
                        "• Panel: módulos, Discord, sanciones, backups, plantillas\n"
                        "• Verificación: `/verify` + rastreo de multicuentas\n"
                        "• **Tickets**: el historial se guarda en la web, no hace falta canal de transcripciones\n"
                        "• Admin global (creador): todos los servidores y casos de alts\n"
                        "• Premium: [dabot.davito.es/premium](https://dabot.davito.es/premium)"
                    ),
                    inline=False
                )
                embed.add_field(
                    name="Seguridad",
                    value=(
                        "• `/security radar status` — cuentas hackeadas (MrBeast / Nitro). Clic derecho → **Hijack check**\n"
                        "• Clic derecho en un usuario → **Warn / Timeout / Ban**\n"
                        "• `/sugerencia dabot` — ideas para Dabot (owners/admins). Te responden por MD\n"
                        "• `/panic` — lockdown inmediato · `/mod timeleft` · `/mod appeal`\n"
                        "• `/recovered` — si te silenciaron por secuestro y ya cambiaste la contraseña\n"
                        "• `/verification setup` — verificación por navegador\n"
                        "• `/security antiraid setup` · AutoMod en el panel"
                    ),
                    inline=False
                )
                embed.add_field(
                    name="Premium",
                    value=(
                        "Gratis: tickets, niveles, economía, automod, radar, logs, panel.\n"
                        "**De pago** (mensual / anual / vitalicio): IA al mencionar a Dabot, `/tldr`, backups completos, comandos custom, cartas a medida.\n"
                        "`/premium status` · el creador activa con `/premium grant`"
                    ),
                    inline=False
                )
                embed.add_field(
                    name="Estado",
                    value=f"Latencia `{ping}ms` · {cogs_count} módulos · {len(self.bot.guilds)} servidores",
                    inline=False
                )
            else:
                embed.add_field(
                    name="How to use it",
                    value=(
                        "Pick a category below. **Slash names stay in English** (Discord rejects accented names).\n"
                        "`/start` sets the server up · `/util panel` opens the panel."
                    ),
                    inline=False
                )
                embed.add_field(
                    name="Web — dabot.davito.es",
                    value=(
                        "• Dashboard: modules, Discord, sanctions, backups, templates\n"
                        "• Verification: `/verify` + multi-account tracking\n"
                        "• **Tickets**: transcripts live on the website\n"
                        "• Global admin (creator): every server and alt cases\n"
                        "• Premium: [dabot.davito.es/premium](https://dabot.davito.es/premium)"
                    ),
                    inline=False
                )
                embed.add_field(
                    name="Safety",
                    value=(
                        "• `/security radar status` — hijacked accounts (MrBeast / Nitro). Right-click → **Hijack check**\n"
                        "• `/recovered` — after a hijack timeout, once you changed your password\n"
                        "• `/verification setup` — browser verification\n"
                        "• `/security antiraid setup` · AutoMod in the dashboard"
                    ),
                    inline=False
                )
                embed.add_field(
                    name="Premium",
                    value=(
                        "Free: tickets, levels, economy, automod, radar, logs, dashboard.\n"
                        "**Paid** (monthly / yearly / lifetime): AI when you mention Dabot, `/tldr`, full backups, custom commands, custom cards.\n"
                        "`/premium status` · the creator enables it with `/premium grant`"
                    ),
                    inline=False
                )
                embed.add_field(
                    name="Status",
                    value=f"Latency `{ping}ms` · {cogs_count} modules · {len(self.bot.guilds)} servers",
                    inline=False
                )

            embed.set_thumbnail(url=self.bot.user.avatar.url if self.bot.user.avatar else None)
            footer = self.bot.i18n.get("help.footer", lang)
            if isinstance(footer, str):
                embed.set_footer(text=footer)
            try:
                await ctx.send(embed=embed, view=view)
            except discord.HTTPException as e:
                self.logger.error("Help view rejected by Discord: %s", e)
                await ctx.send(embed=embed)
        except Exception as e:
            self.logger.error(f"Help command error: {e}", exc_info=True)
            try:
                await ctx.send("❌ No pude montar el menú de ayuda. Prueba `/start` o dabot.davito.es/help")
            except Exception:
                pass

    util = app_commands.Group(name="util", description="Utilidades de Dabot")

    # ══════════════════════════════════════════════════════════════════════
    #  Standalone user commands (these stay as top-level)
    # ══════════════════════════════════════════════════════════════════════
    # Prefijo: !ping. Slash: /util ping (fuera del nivel superior por el límite de 100 comandos).
    @commands.command(name="ping", description="Check the bot's latency.")
    async def ping(self, ctx):
        from utils.helpers import guild_lang
        lang = guild_lang(self.bot, ctx.guild.id if ctx.guild else None)
        latency = round(self.bot.latency * 1000)
        embed = discord.Embed(
            title=self.bot.i18n.get("ping.title", lang),
            description=self.bot.i18n.get("ping.description", lang, latency=latency),
            color=discord.Color.green()
        )
        await ctx.send(embed=embed)

    @commands.command(name="invitar", aliases=["invite"], description="Invita a Dabot a tu servidor de Discord.")
    async def invitar(self, ctx):
        """Muestra el enlace de invitación de Dabot con botones a la web y soporte."""
        from utils.helpers import invite_url, DASHBOARD_URL, SUPPORT_URL
        client_id = str(self.bot.user.id if self.bot.user else "1413169797759238244")
        inv_url = invite_url(client_id)

        guild_count = len(self.bot.guilds)
        user_count = sum(g.member_count or 0 for g in self.bot.guilds)

        embed = discord.Embed(
            title="🦞 ¡Invita a Dabot a tu servidor!",
            description=(
                "**Dabot** es el bot multifunción definitivo para comunidades hispanas:\n\n"
                "• 🎫 **Tickets Profesionales:** Con visor web HTML, fotos/vídeos en base64 y CSAT.\n"
                "• 🎙️ **Salas de Voz Temporales:** Canales dinámicos con panel de control por botones (`/voz`).\n"
                "• 🛡️ **Seguridad Avanzada:** Modo pánico (`/lockdown`), anti-raid y detección de nombres troll.\n"
                "• 🎂 **Tablón de Cumpleaños:** Tarjeta gráfica personalizada y rol especial de 24h (`/cumpleaños`).\n"
                "• 💰 **Economía MMO y Duelos PvP:** Apuestas de Dados, RPS y Ruleta Rusa con fondos protegidos (`/apostar`).\n"
                "• 🎁 **Códigos Promocionales:** Canje de dinero, XP, cartas y roles (`/codigo`).\n"
                "• 🌐 **Dashboard Web Completa:** Administra todo sin comandos raros desde la web.\n\n"
                f"📊 Actualmente en **{guild_count} servidores** protegiendo a **{user_count:,} miembros**."
            ),
            color=discord.Color.from_rgb(0, 255, 136)
        )
        if self.bot.user and self.bot.user.avatar:
            embed.set_thumbnail(url=self.bot.user.avatar.url)
        embed.set_footer(text="Dabot • dabot.davito.es • Desarrollado con 💖 por davito")

        view = discord.ui.View()
        view.add_item(discord.ui.Button(label="Añadir a mi Servidor", url=inv_url, style=discord.ButtonStyle.link, emoji="🦞"))
        view.add_item(discord.ui.Button(label="Dashboard Web", url=DASHBOARD_URL, style=discord.ButtonStyle.link, emoji="🌐"))
        view.add_item(discord.ui.Button(label="Comunidad / Soporte", url=SUPPORT_URL, style=discord.ButtonStyle.link, emoji="💬"))

        await ctx.send(embed=embed, view=view)

    @commands.hybrid_command(name="votar", aliases=["vote"], description="Apoya a Dabot votando en listas de bots y recibe recompensas.", with_app_command=False)
    async def votar(self, ctx):
        """Muestra cómo votar por Dabot en Top.gg y ganar recompensas."""
        from utils.helpers import DASHBOARD_URL
        client_id = str(self.bot.user.id if self.bot.user else "1413169797759238244")
        topgg_url = f"https://top.gg/bot/{client_id}/vote"

        embed = discord.Embed(
            title="⭐ ¡Vota por Dabot y apoya el proyecto!",
            description=(
                "¡Tu voto ayuda a que más comunidades hispanas descubran Dabot en Discord!\n\n"
                "🗳️ **¿Dónde votar?**\n"
                "Haz clic en el botón de abajo para votar en Top.gg.\n\n"
                "🎁 **Recompensas:**\n"
                "Votar ayuda a subir en los rankings y desbloquea ventajas exclusivas en la economía y eventos del bot."
            ),
            color=discord.Color.gold()
        )
        if self.bot.user and self.bot.user.avatar:
            embed.set_thumbnail(url=self.bot.user.avatar.url)
        embed.set_footer(text="Dabot • dabot.davito.es • ¡Muchas gracias por tu apoyo!")

        view = discord.ui.View()
        view.add_item(discord.ui.Button(label="Votar en Top.gg", url=topgg_url, style=discord.ButtonStyle.link, emoji="⭐"))
        view.add_item(discord.ui.Button(label="Dashboard Web", url=DASHBOARD_URL, style=discord.ButtonStyle.link, emoji="🌐"))

        await ctx.send(embed=embed, view=view)

    def _can_say(self, member) -> bool:
        if member is None:
            return False
        if member.id == getattr(self.bot, "super_owner_id", 0):
            return True
        perms = getattr(member, "guild_permissions", None)
        return bool(perms and (perms.administrator or perms.manage_guild))

    @util.command(name="say", description="Envía un mensaje como Dabot. El canal no ve quién lo mandó.")
    @app_commands.describe(mensaje="Texto que enviará el bot", canal="Canal de destino (este, si no eliges otro)")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def say(self, interaction: discord.Interaction, mensaje: str, canal: discord.TextChannel = None):
        if not self._can_say(interaction.user):
            await interaction.response.send_message("⛔ Solo administradores.", ephemeral=True)
            return
        dest = canal or interaction.channel
        if dest is None or not hasattr(dest, "send"):
            await interaction.response.send_message("❌ No puedo enviar ahí.", ephemeral=True)
            return
        me = interaction.guild.me if interaction.guild else None
        if me and not dest.permissions_for(me).send_messages:
            await interaction.response.send_message("❌ No tengo permiso para hablar en ese canal.", ephemeral=True)
            return
        text = (mensaje or "").strip()[:2000]
        if not text:
            await interaction.response.send_message("❌ El mensaje está vacío.", ephemeral=True)
            return
        try:
            await dest.send(text)
        except Exception as e:
            await interaction.response.send_message(f"❌ No pude enviar el mensaje: {e}", ephemeral=True)
            return
        await interaction.response.send_message("✅ Enviado.", ephemeral=True)

    @commands.command(name="say", aliases=["decir"])
    @commands.guild_only()
    async def say_prefix(self, ctx, *, mensaje: str):
        if not self._can_say(ctx.author):
            await ctx.send("⛔ Solo administradores.", delete_after=8)
            return
        text = (mensaje or "").strip()[:2000]
        if not text:
            return
        try:
            await ctx.message.delete()
        except Exception:
            pass
        await ctx.send(text)

    @commands.hybrid_command(name="checkweb", description="Extract comprehensive public info from a website.", with_app_command=False)
    async def checkweb(self, ctx, url: str):
        await ctx.defer()
        if not url.startswith("http"):
            url = "https://" + url

        try:
            parsed_url = urlparse(url)
            hostname = parsed_url.netloc or parsed_url.path
            domain = hostname.replace("www.", "")

            # SSRF Protection: Block private/internal IPs
            import ipaddress
            loop = asyncio.get_event_loop()
            try:
                ip_str = await asyncio.wait_for(
                    loop.run_in_executor(None, socket.gethostbyname, hostname),
                    timeout=4,
                )
                ip_obj = ipaddress.ip_address(ip_str)
                if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
                    await ctx.send("❌ Cannot scan private, internal, or reserved IP addresses.")
                    return
            except (socket.gaierror, ValueError):
                pass

            # Resolve IP
            try:
                ip_addr = await asyncio.wait_for(
                    loop.run_in_executor(None, socket.gethostbyname, hostname),
                    timeout=4,
                )
            except Exception:
                ip_addr = "Unknown"

            # Get IP Info
            isp = "Unknown"
            country = "Unknown"
            if ip_addr != "Unknown":
                try:
                    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
                        async with session.get(f"http://ip-api.com/json/{ip_addr}") as resp:
                            if resp.status == 200:
                                data = await resp.json()
                                isp = data.get("isp", "Unknown")
                                country = data.get("country", "Unknown")
                except Exception:
                    pass

            # Fetch DNS Records
            dns_records = []
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
                    async with session.get(f"https://cloudflare-dns.com/dns-query?name={domain}&type=A", headers={"accept": "application/dns-json"}, timeout=3) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            ips = [ans["data"] for ans in data.get("Answer", []) if ans["type"] == 1]
                            if ips: dns_records.append(f"A: {', '.join(ips[:2])}")
                    async with session.get(f"https://cloudflare-dns.com/dns-query?name={domain}&type=MX", headers={"accept": "application/dns-json"}, timeout=3) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            mxs = [ans["data"] for ans in data.get("Answer", []) if ans["type"] == 15]
                            if mxs: dns_records.append(f"MX: {mxs[0]}")
                    async with session.get(f"https://cloudflare-dns.com/dns-query?name={domain}&type=NS", headers={"accept": "application/dns-json"}, timeout=3) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            nss = [ans["data"] for ans in data.get("Answer", []) if ans["type"] == 2]
                            if nss: dns_records.append(f"NS: {nss[0]}")
            except Exception:
                pass

            dns_info = "\n".join(dns_records) if dns_records else "None resolved"

            # Fetch SSL Info
            ssl_info = "Not HTTPS"
            if url.startswith("https"):
                ssl_info = "Unknown / Invalid"
                try:
                    def get_ssl_cert(host):
                        context = ssl.create_default_context()
                        with socket.create_connection((host, 443), timeout=3) as sock:
                            with context.wrap_socket(sock, server_hostname=host) as ssock:
                                return ssock.getpeercert()

                    cert = await loop.run_in_executor(None, get_ssl_cert, hostname)
                    if cert:
                        issuer = dict(x[0] for x in cert.get('issuer', [])).get('organizationName', 'Unknown')
                        not_after = cert.get('notAfter', '')
                        if not_after:
                            expiry_date = datetime.datetime.strptime(not_after, '%b %d %H:%M:%S %Y %Z')
                            days_left = (expiry_date - datetime.datetime.utcnow()).days
                            ssl_info = f"Issuer: {issuer[:20]}\nExpires in: {days_left} days"
                except Exception:
                    pass

            # Perform HTTP request
            start_time = time.time()
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
                async with session.get(url) as resp:
                    resp_time = round((time.time() - start_time) * 1000)
                    status = resp.status

                    headers = resp.headers
                    server = headers.get("Server", "Unknown")
                    powered_by = headers.get("X-Powered-By", "Unknown")

                    security_headers = []
                    for h in ["Strict-Transport-Security", "X-Frame-Options", "Content-Security-Policy", "X-XSS-Protection"]:
                        if h in headers: security_headers.append(h.replace("-", ""))
                    sec_info = ", ".join(security_headers) if security_headers else "None found"

                    raw = await resp.content.read(200_000)
                    html = raw.decode(errors="ignore")
                    title_match = re.search(r'<title>(.*?)</title>', html, re.IGNORECASE)
                    title = title_match.group(1).strip() if title_match else "No title"
                    if len(title) > 40: title = title[:37] + "..."

                    gen_match = re.search(r'<meta\s+name=["\']generator["\']\s+content=["\'](.*?)["\']', html, re.IGNORECASE)
                    generator = gen_match.group(1).strip() if gen_match else "Unknown"

            embed = discord.Embed(
                title=f"🌐 Web Check: {hostname}",
                description=f"**{title}**\nHTTP Status: {status} {'✅' if status == 200 else '⚠️'}",
                color=discord.Color.green() if status == 200 else discord.Color.orange()
            )
            embed.add_field(name="🔗 URL", value=url, inline=False)
            embed.add_field(name="🌍 IP Address", value=f"{ip_addr} ({country})", inline=True)
            embed.add_field(name="🏢 ISP", value=isp[:25] if isp else "Unknown", inline=True)
            embed.add_field(name="⏱️ Ping", value=f"{resp_time}ms", inline=True)
            tech_str = f"**Server:** {server[:30]}\n"
            if powered_by != "Unknown": tech_str += f"**Powered By:** {powered_by[:30]}\n"
            if generator != "Unknown": tech_str += f"**Generator:** {generator[:30]}"
            embed.add_field(name="🖥️ Technology", value=tech_str, inline=False)
            embed.add_field(name="🔒 SSL/TLS", value=ssl_info, inline=True)
            embed.add_field(name="🛡️ Sec Headers", value=sec_info, inline=True)
            embed.add_field(name="🔍 DNS Records", value=dns_info, inline=False)
            await ctx.send(embed=embed)
        except Exception as e:
            await ctx.send(f"❌ Failed to reach website or invalid URL: {str(e)[:100]}")

    @util.command(name="web", description="Info pública de una web")
    async def util_web(self, interaction: discord.Interaction, url: str):
        await self.checkweb(await commands.Context.from_interaction(interaction), url)

    @util.command(name="userinfo", description="Información detallada de un usuario")
    async def userinfo(self, interaction: discord.Interaction, user: discord.Member = None):
        user = user or interaction.user
        await interaction.response.defer()
        
        embed = discord.Embed(title=f"👤 Información de {user.display_name}", color=user.color)
        embed.set_thumbnail(url=user.display_avatar.url)
        
        embed.add_field(name="📛 Usuario", value=f"{user.name} ({user.id})", inline=False)
        embed.add_field(name="📅 Cuenta Creada", value=discord.utils.format_dt(user.created_at, "F"), inline=True)
        if user.joined_at:
            embed.add_field(name="📥 Se Unió", value=discord.utils.format_dt(user.joined_at, "F"), inline=True)
        
        roles = [r.mention for r in user.roles if r.name != "@everyone"]
        if roles:
            roles_str = " ".join(roles[:15]) + ("..." if len(roles) > 15 else "")
            embed.add_field(name=f"🎭 Roles ({len(roles)})", value=roles_str, inline=False)
        
        if user.premium_since:
            embed.add_field(name="💎 Mejorando desde", value=discord.utils.format_dt(user.premium_since, "R"), inline=True)
        
        dabot_info = []
        try:
            level_data = await self.bot.db.fetch_row(
                "SELECT level, xp FROM guild_levels WHERE user_id = ? AND guild_id = ?",
                user.id, interaction.guild_id
            )
            if level_data:
                dabot_info.append(f"**Nivel:** {level_data[0]} ({level_data[1]} XP)")
            
            eco_data = await self.bot.db.fetch_row(
                "SELECT wallet, bank FROM economy WHERE user_id = ? AND guild_id = ?",
                str(user.id), str(interaction.guild_id)
            )
            if eco_data:
                dabot_info.append(f"**Economía:** 💵 {eco_data[0]:,} | 🏦 {eco_data[1]:,}")
                
            infractions = await self.bot.db.fetch_val(
                "SELECT COUNT(*) FROM infractions WHERE user_id = ? AND guild_id = ? AND status = 'active'",
                user.id, interaction.guild_id
            )
            if infractions and infractions > 0:
                dabot_info.append(f"**Sanciones activas:** ⚠️ {infractions}")
                
            lastfm = await self.bot.db.fetch_val(
                "SELECT lastfm_username FROM user_lastfm WHERE user_id = ?",
                user.id
            )
            if lastfm:
                dabot_info.append(f"**Last.fm:** 🎵 [{lastfm}](https://last.fm/user/{lastfm})")
                
            tickets = await self.bot.db.fetch_val(
                "SELECT COUNT(*) FROM tickets WHERE opener_id = ? AND guild_id = ?",
                user.id, interaction.guild_id
            )
            if tickets and tickets > 0:
                dabot_info.append(f"**Tickets abiertos (histórico):** 🎫 {tickets}")
                
        except Exception as e:
            self.logger.error(f"Error fetching userinfo db stats: {e}")
            
        if dabot_info:
            embed.add_field(name="🤖 Estadísticas de Dabot", value="\n".join(dabot_info), inline=False)
            
        await interaction.followup.send(embed=embed)

    @util.command(name="serverinfo", description="Información detallada del servidor")
    async def serverinfo(self, interaction: discord.Interaction):
        guild = interaction.guild
        await interaction.response.defer()
        
        embed = discord.Embed(title=f"🏢 Información de {guild.name}", color=discord.Color.blurple())
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)
            
        embed.add_field(name="👑 Dueño", value=f"<@{guild.owner_id}>", inline=True)
        embed.add_field(name="📅 Creado", value=discord.utils.format_dt(guild.created_at, "d"), inline=True)
        embed.add_field(name="👥 Miembros", value=f"{guild.member_count}", inline=True)
        
        embed.add_field(name="📊 Canales", value=str(len(guild.channels)), inline=True)
        embed.add_field(name="🎭 Roles", value=str(len(guild.roles)), inline=True)
        embed.add_field(name="💎 Mejoras (Boosts)", value=f"Nivel {guild.premium_tier} ({guild.premium_subscription_count} boosts)", inline=True)
        
        dabot_stats = []
        try:
            total_xp = await self.bot.db.fetch_val(
                "SELECT SUM(xp) FROM guild_levels WHERE guild_id = ?",
                guild.id
            )
            if total_xp:
                dabot_stats.append(f"**XP Total:** ⭐ {total_xp:,}")
                
            eco_users = await self.bot.db.fetch_val(
                "SELECT COUNT(*) FROM economy WHERE guild_id = ? AND (wallet > 0 OR bank > 0)",
                str(guild.id)
            )
            eco_total = await self.bot.db.fetch_val(
                "SELECT SUM(wallet + bank) FROM economy WHERE guild_id = ?",
                str(guild.id)
            )
            if eco_users and eco_users > 0:
                dabot_stats.append(f"**Economía:** {eco_users} usuarios | 💰 {eco_total or 0:,} en circulación")
                
            tickets_open = await self.bot.db.fetch_val(
                "SELECT COUNT(*) FROM tickets WHERE guild_id = ? AND status = 'open'",
                guild.id
            )
            tickets_closed = await self.bot.db.fetch_val(
                "SELECT COUNT(*) FROM tickets WHERE guild_id = ? AND status != 'open'",
                guild.id
            )
            if tickets_open or tickets_closed:
                dabot_stats.append(f"**Tickets:** 🎫 {tickets_open or 0} abiertos | 🔒 {tickets_closed or 0} cerrados")
                
            giveaways_active = await self.bot.db.fetch_val(
                "SELECT COUNT(*) FROM giveaways WHERE guild_id = ? AND ended = 0",
                guild.id
            )
            if giveaways_active and giveaways_active > 0:
                dabot_stats.append(f"**Sorteos activos:** 🎉 {giveaways_active}")
                
        except Exception as e:
            self.logger.error(f"Error fetching serverinfo db stats: {e}")
            
        if dabot_stats:
            embed.add_field(name="🤖 Estadísticas de Dabot", value="\n".join(dabot_stats), inline=False)
            
        modules = ["Leveling", "Economy", "Tickets", "Moderation", "Giveaways"]
        active_modules = [mod for mod in modules if self.bot.get_cog(mod)]
        if active_modules:
            embed.add_field(name="⚙️ Módulos Activos", value=", ".join(active_modules), inline=False)
            
        await interaction.followup.send(embed=embed)

    @commands.command(name="diagnostico", aliases=["healthcheck", "salud"], description="Auditoría y diagnóstico de configuración y permisos del servidor.")
    @commands.has_permissions(administrator=True)
    async def diagnostico(self, ctx: commands.Context):
        """Comprueba permisos de Discord, jerarquía de roles y estado de canales configurados."""
        if not ctx.guild:
            await ctx.send("❌ Este comando solo puede utilizarse dentro de un servidor.", ephemeral=True)
            return

        await ctx.defer(ephemeral=True)
        guild = ctx.guild
        me = guild.me
        perms = me.guild_permissions

        # 1. Permisos clave
        checks = [
            ("Administrador", perms.administrator),
            ("Gestionar Canales", perms.manage_channels),
            ("Gestionar Roles", perms.manage_roles),
            ("Moderar Miembros", perms.moderate_members),
            ("Expulsar Miembros", perms.kick_members),
            ("Banear Miembros", perms.ban_members),
            ("Ver Registro Auditoría", perms.view_audit_log),
            ("Gestionar Mensajes", perms.manage_messages),
            ("Insertar Enlaces", perms.embed_links),
            ("Adjuntar Archivos", perms.attach_files),
        ]

        crit_missing = []
        perm_lines = []
        for name, ok in checks:
            if ok or perms.administrator:
                perm_lines.append(f"✅ `{name}`")
            else:
                perm_lines.append(f"❌ `{name}`")
                crit_missing.append(name)

        # 2. Jerarquía de roles
        top_role = me.top_role
        roles_above = [r.name for r in guild.roles if r.position > top_role.position and not r.managed and r != guild.default_role]
        hierarchy_ok = top_role.position >= max(1, len(guild.roles) - 5)

        # 3. Canales configurados
        cfg = getattr(self.bot, "config", None)
        g_cfg = cfg.get(guild.id) if cfg and hasattr(cfg, "get") else {}
        configured_channels = []
        if isinstance(g_cfg, dict):
            for k, v in g_cfg.items():
                if "channel" in str(k).lower() and isinstance(v, (int, str)) and str(v).isdigit():
                    ch = guild.get_channel(int(v))
                    if ch:
                        ch_perms = ch.permissions_for(me)
                        can_write = ch_perms.send_messages and ch_perms.view_channel
                        configured_channels.append(f"• {ch.mention} (`{k}`): {'✅ Acceso OK' if can_write else '⚠️ Sin permisos de envío'}")
                    else:
                        configured_channels.append(f"• ID `{v}` (`{k}`): ❌ Canal no encontrado (eliminado)")

        # 4. Estado de salud general
        if (not crit_missing or perms.administrator) and hierarchy_ok:
            status_badge = "🟢 **100% Operativo — Configuración Óptima**"
            status_desc = "Dabot cuenta con todos los permisos necesarios y jerarquía adecuada para proteger y gestionar tu servidor."
            color = discord.Color.green()
        elif crit_missing and not perms.administrator:
            status_badge = f"🟡 **Atención Requerida — Faltan {len(crit_missing)} permisos**"
            status_desc = "Dabot puede presentar fallos en funciones automáticas si no cuenta con los permisos marcados."
            color = discord.Color.gold()
        else:
            status_badge = "🟠 **Aviso de Jerarquía de Roles**"
            status_desc = "El rol de Dabot está por debajo de varios roles del servidor, lo que le impide sancionar o moderar a esos miembros."
            color = discord.Color.orange()

        embed = discord.Embed(
            title=f"🩺 Diagnóstico del Servidor · {guild.name}",
            description=f"{status_badge}\n{status_desc}",
            color=color,
            timestamp=datetime.datetime.now(datetime.timezone.utc)
        )
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)

        embed.add_field(name="📋 Permisos Clave de Dabot", value=" · ".join(perm_lines[:5]) + "\n" + " · ".join(perm_lines[5:]), inline=False)
        embed.add_field(
            name="👑 Jerarquía de Roles",
            value=f"Rol más alto: `{top_role.name}` (Posición {top_role.position}/{len(guild.roles)})\n" +
                  (f"⚠️ *{len(roles_above)} roles por encima de Dabot que no podrá moderar.*" if roles_above else "✅ *Dabot se encuentra en la cima de roles del servidor.*"),
            inline=False
        )
        if configured_channels:
            embed.add_field(name="📡 Canales de Integración", value="\n".join(configured_channels[:6]), inline=False)

        view = discord.ui.View()
        from utils.helpers import DASHBOARD_URL
        view.add_item(discord.ui.Button(
            label="Panel Web",
            url=f"{DASHBOARD_URL}/dashboard?guild={guild.id}",
            style=discord.ButtonStyle.link,
            emoji="🌐"
        ))
        view.add_item(discord.ui.Button(
            label="Soporte Técnico",
            url="https://discord.gg/C7xP5eJ8h9",
            style=discord.ButtonStyle.link,
            emoji="💬"
        ))

        embed.set_footer(text="Dabot Server Shield • Auditoría ejecutada bajo demanda")
        await ctx.send(embed=embed, view=view, ephemeral=True)

    @commands.command(name="permisos", aliases=["permissions", "perms"], description="Auditoría visual de permisos y jerarquía de Dabot en este servidor.")
    @commands.has_permissions(manage_guild=True)
    async def permisos_check(self, ctx: commands.Context):
        """Audita detalladamente si Dabot tiene Administrador, permisos clave y su jerarquía de roles."""
        if not ctx.guild:
            await ctx.send("❌ Este comando solo puede utilizarse dentro de un servidor.", ephemeral=True)
            return

        if getattr(ctx, "interaction", None):
            await ctx.defer(ephemeral=True)

        guild = ctx.guild
        me = guild.me
        perms = me.guild_permissions
        is_admin = perms.administrator

        # Essential bot permissions
        checks = [
            ("👑 Administrador", is_admin, "Control total sin bloqueos"),
            ("🔨 Banear Miembros", perms.ban_members or is_admin, "Requerido para /mod ban y /mod tempban"),
            ("👢 Expulsar Miembros", perms.kick_members or is_admin, "Requerido para /mod kick"),
            ("⏳ Moderar / Aislar", perms.moderate_members or is_admin, "Requerido para timeouts y anti-raid"),
            ("🛡️ Gestionar Roles", perms.manage_roles or is_admin, "Requerido para autoroles, rangos y verificación"),
            ("💬 Gestionar Mensajes", perms.manage_messages or is_admin, "Requerido para /mod purge y filtros automáticos"),
            ("📁 Gestionar Canales", perms.manage_channels or is_admin, "Requerido para tickets, voz temporal y estadísticas"),
            ("📜 Ver Registro Auditoría", perms.view_audit_log or is_admin, "Requerido para logs de seguridad y anti-nuke"),
        ]

        # Role hierarchy check
        top_role = me.top_role
        roles_above = [r for r in guild.roles if r.position > top_role.position and not r.managed and r != guild.default_role]
        bot_has_roles = len(me.roles) > 1  # More than just @everyone

        embed = discord.Embed(
            title=f"🛡️ Auditoría de Permisos de Dabot · {guild.name}",
            color=discord.Color.from_str("#00FF88") if is_admin else discord.Color.gold(),
            timestamp=datetime.datetime.now(datetime.timezone.utc)
        )
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)

        # Status indicator
        if is_admin:
            status_text = "🟢 **Excelente — Dabot tiene el permiso de Administrador.**\nTodas las funciones de moderación, tickets, economía, bienvenida y seguridad están 100% operativas."
        elif not bot_has_roles:
            status_text = "🔴 **Crítico — Dabot no tiene ningún rol asignado en este servidor.**\nSolo dispone de los permisos básicos de `@everyone`. Asigna a Dabot un rol con Administrador en Ajustes del Servidor."
        else:
            missing_count = sum(1 for _, ok, _ in checks if not ok)
            status_text = f"🟡 **Atención — Faltan {missing_count} permisos clave.**\nPara evitar errores en comandos de moderación o tickets, asigna a Dabot el rol de Administrador."

        embed.description = status_text

        # Permission checklist
        perm_lines = []
        for name, ok, desc in checks:
            icon = "✅" if ok else "❌"
            perm_lines.append(f"{icon} **{name}** — *{desc}*")

        embed.add_field(name="📋 Estado de Permisos", value="\n".join(perm_lines), inline=False)

        # Hierarchy report
        hierarchy_val = f"• **Rol más alto de Dabot:** `{top_role.name}` (Posición {top_role.position} de {len(guild.roles)})\n"
        if not bot_has_roles:
            hierarchy_val += "• ⚠️ **Sin roles:** Colocado al nivel más bajo (`@everyone`).\n"
        elif roles_above:
            sample_roles = ", ".join(f"`{r.name}`" for r in roles_above[:4])
            hierarchy_val += f"• ⚠️ **Hay {len(roles_above)} roles por encima:** Dabot no podrá banear ni modificar roles de miembros con esos rangos ({sample_roles}).\n"
        else:
            hierarchy_val += "• ✅ **Jerarquía perfecta:** Dabot está en la posición más alta de roles no gestionados.\n"

        embed.add_field(name="👑 Jerarquía en el Servidor", value=hierarchy_val, inline=False)

        # Solution steps
        if not is_admin or roles_above:
            embed.add_field(
                name="🔧 Cómo solucionar cualquier problema",
                value=(
                    "1. Ve a **Ajustes del Servidor ➔ Roles**.\n"
                    "2. Asigna a Dabot un rol con el permiso **Administrador** activado.\n"
                    "3. Arrastra el rol de Dabot **lo más arriba posible** en la lista de roles."
                ),
                inline=False
            )

        from utils.helpers import DASHBOARD_URL
        view = discord.ui.View()
        view.add_item(discord.ui.Button(
            label="Panel de Control Web",
            url=f"{DASHBOARD_URL}/dashboard?guild={guild.id}",
            style=discord.ButtonStyle.link,
            emoji="🌐"
        ))

        embed.set_footer(text="Dabot Security Shield • Auditoría ejecutada bajo demanda")
        await ctx.send(embed=embed, view=view, ephemeral=True)

    @commands.hybrid_command(name="remind", description="Set a reminder.", with_app_command=False)
    async def remind(self, ctx, time: str, *, message: str):
        """Set a reminder. Time format: 10s, 5m, 2h, 1d"""
        time_units = {'s': 1, 'm': 60, 'h': 3600, 'd': 86400}
        match = re.match(r'(\d+)([smhd])', time.lower())
        if not match:
            await ctx.send("Invalid time format. Use: 10s, 5m, 2h, 1d")
            return
        amount, unit = match.groups()
        seconds = int(amount) * time_units[unit]
        expires_at = datetime.datetime.now() + datetime.timedelta(seconds=seconds)
        created_at = datetime.datetime.now()
        await self.bot.db.execute(
            "INSERT INTO reminders (user_id, guild_id, channel_id, message, expires_at, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            ctx.author.id, ctx.guild.id if ctx.guild else None, ctx.channel.id, message,
            expires_at.isoformat(), created_at.isoformat()
        )
        await ctx.send(f"⏰ Reminder set for **{time}** from now!")

    @tasks.loop(minutes=1)
    async def reminder_loop(self):
        """Check for expired reminders every minute"""
        now = datetime.datetime.now().isoformat()
        reminders = await self.bot.db.fetch_all(
            "SELECT id, user_id, guild_id, channel_id, message FROM reminders WHERE expires_at <= ?",
            now
        )
        for reminder in reminders:
            reminder_id, user_id, guild_id, channel_id, message = reminder
            try:
                channel = self.bot.get_channel(channel_id)
                if channel:
                    user = self.bot.get_user(user_id)
                    mention = user.mention if user else f"<@{user_id}>"
                    embed = discord.Embed(title="⏰ Reminder", description=message, color=discord.Color.blue())
                    await channel.send(f"{mention}", embed=embed)
            except Exception:
                pass
            await self.bot.db.execute("DELETE FROM reminders WHERE id = ?", reminder_id)

    @reminder_loop.before_loop
    async def before_reminder_loop(self):
        await self.bot.wait_until_ready()

    @commands.hybrid_command(name="color", description="Show info about a hex color.", with_app_command=False)
    async def color(self, ctx, hex_color: str):
        """Display color swatch with hex, RGB, and HSL values."""
        import colorsys
        hex_color = hex_color.lstrip("#")
        if len(hex_color) not in (3, 6) or not all(c in "0123456789abcdefABCDEF" for c in hex_color):
            await ctx.send("❌ Invalid hex color. Example: `/color #FF5733`")
            return
        if len(hex_color) == 3:
            hex_color = "".join(c * 2 for c in hex_color)
        r, g, b = int(hex_color[0:2], 16), int(hex_color[2:4], 16), int(hex_color[4:6], 16)
        h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
        color_int = int(hex_color, 16)
        embed = discord.Embed(title=f"🎨 Color #{hex_color.upper()}", color=color_int)
        embed.add_field(name="HEX", value=f"`#{hex_color.upper()}`", inline=True)
        embed.add_field(name="RGB", value=f"`rgb({r}, {g}, {b})`", inline=True)
        embed.add_field(name="HSL", value=f"`hsl({round(h*360)}°, {round(s*100)}%, {round(l*100)}%)`", inline=True)
        embed.set_thumbnail(url=f"https://singlecolorimage.com/get/{hex_color}/100x100")
        await ctx.send(embed=embed)

    @commands.hybrid_command(name="qr", description="Generate a QR code from text or URL.", with_app_command=False)
    async def qr(self, ctx, *, text: str):
        """Generate a QR code image."""
        await ctx.defer()
        try:
            import qrcode
            import io
            qr = qrcode.QRCode(border=2)
            qr.add_data(text)
            qr.make(fit=True)
            img = qr.make_image(fill_color="black", back_color="white")
            buffer = io.BytesIO()
            img.save(buffer, format="PNG")
            buffer.seek(0)
            file = discord.File(buffer, filename="qr.png")
            embed = discord.Embed(title="📱 QR Code", description=f"`{text[:100]}`", color=discord.Color.dark_grey())
            embed.set_image(url="attachment://qr.png")
            await ctx.send(embed=embed, file=file)
        except ImportError:
            await ctx.send("❌ QR code generation is not available (`qrcode` not installed).")
        except Exception as e:
            await ctx.send(f"❌ Error generating QR: {e}")

    @util.command(name="qr", description="Genera un código QR")
    async def util_qr(self, interaction: discord.Interaction, text: str):
        await self.qr(await commands.Context.from_interaction(interaction), text=text)

    @commands.hybrid_command(name="price", description="Get the current price of a crypto or stock.", with_app_command=False)
    async def price(self, ctx, symbol: str):
        """Fetch live crypto price via CoinGecko."""
        await ctx.defer()
        symbol = symbol.lower().strip()
        coingecko_ids = {
            "btc": "bitcoin", "eth": "ethereum", "sol": "solana",
            "ada": "cardano", "doge": "dogecoin", "xrp": "ripple",
            "bnb": "binancecoin", "matic": "matic-network", "dot": "polkadot",
            "avax": "avalanche-2", "link": "chainlink", "ltc": "litecoin",
            "shib": "shiba-inu", "uni": "uniswap", "atom": "cosmos",
        }
        coin_id = coingecko_ids.get(symbol, symbol)
        try:
            url = f"https://api.coingecko.com/api/v3/simple/price?ids={coin_id}&vs_currencies=usd&include_24hr_change=true&include_market_cap=true"
            async with self.bot.session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                if resp.status != 200:
                    raise ValueError("Not found")
                data = await resp.json()
            if coin_id not in data:
                await ctx.send(f"❌ `{symbol.upper()}` not found on CoinGecko.")
                return
            info = data[coin_id]
            price_usd = info.get("usd", 0)
            change_24h = info.get("usd_24h_change", 0)
            market_cap = info.get("usd_market_cap", 0)
            change_emoji = "📈" if change_24h >= 0 else "📉"
            change_color = discord.Color.green() if change_24h >= 0 else discord.Color.red()
            embed = discord.Embed(title=f"{change_emoji} {symbol.upper()} Price", color=change_color, timestamp=datetime.datetime.now())
            embed.add_field(name="💵 Price (USD)", value=f"**${price_usd:,.4f}**", inline=True)
            embed.add_field(name="24h Change", value=f"{change_24h:+.2f}%", inline=True)
            if market_cap:
                embed.add_field(name="Market Cap", value=f"${market_cap:,.0f}", inline=True)
            embed.set_footer(text="Source: CoinGecko")
            await ctx.send(embed=embed)
        except Exception:
            await ctx.send(f"❌ Could not retrieve price for `{symbol.upper()}`.")

    @util.command(name="price", description="Precio de crypto o acción")
    async def util_price(self, interaction: discord.Interaction, symbol: str):
        await self.price(await commands.Context.from_interaction(interaction), symbol)

    # ══════════════════════════════════════════════════════════════════════
    #  /util ping · invitar · panel · diagnostico · permisos · djs
    #  Antes eran comandos sueltos; agrupados para no pasar de 100 comandos
    #  slash globales. Las versiones con prefijo (!ping, !invitar…) siguen igual.
    # ══════════════════════════════════════════════════════════════════════
    async def _ctx(self, interaction: discord.Interaction) -> commands.Context:
        return await commands.Context.from_interaction(interaction)

    @util.command(name="ping", description="Latencia de Dabot.")
    async def util_ping(self, interaction: discord.Interaction):
        await self.ping(await self._ctx(interaction))

    @util.command(name="invitar", description="Invita a Dabot a tu servidor de Discord.")
    async def util_invitar(self, interaction: discord.Interaction):
        await self.invitar(await self._ctx(interaction))

    @util.command(name="panel", description="Enlace al panel web de Dabot.")
    async def util_panel(self, interaction: discord.Interaction):
        from utils.helpers import DASHBOARD_URL
        view = discord.ui.View()
        view.add_item(discord.ui.Button(label="dabot.davito.es", url=DASHBOARD_URL, style=discord.ButtonStyle.link))
        await interaction.response.send_message(
            f"Panel de control: **{DASHBOARD_URL}**\nInicia sesión con Discord para gestionar este servidor.",
            view=view,
            ephemeral=True,
        )

    @util.command(name="diagnostico", description="Auditoría de configuración y permisos del servidor (administradores).")
    async def util_diagnostico(self, interaction: discord.Interaction):
        # Los subcomandos no admiten permisos por defecto propios: se comprueban aquí.
        perms = getattr(interaction.user, "guild_permissions", None)
        if not interaction.guild or not perms or not perms.administrator:
            await interaction.response.send_message("⛔ Solo los administradores del servidor pueden usar este comando.", ephemeral=True)
            return
        await self.diagnostico(await self._ctx(interaction))

    @util.command(name="permisos", description="Auditoría de permisos y jerarquía de Dabot (gestionar servidor).")
    async def util_permisos(self, interaction: discord.Interaction):
        perms = getattr(interaction.user, "guild_permissions", None)
        if not interaction.guild or not perms or not (perms.manage_guild or perms.administrator):
            await interaction.response.send_message("⛔ Necesitas el permiso **Gestionar servidor** para usar este comando.", ephemeral=True)
            return
        await self.permisos_check(await self._ctx(interaction))

    @util.command(name="djs", description="Muestra e invita a los 4 bots de música de Dabot.")
    async def util_djs(self, interaction: discord.Interaction):
        music = self.bot.get_cog("Music")
        if music is None:
            await interaction.response.send_message("❌ El módulo de música no está disponible ahora mismo.", ephemeral=True)
            return
        await music.send_djs_panel(interaction)



# ══════════════════════════════════════════════════════════════════════════
#  Dynamic Help System — Updated with all cog categories
# ══════════════════════════════════════════════════════════════════════════

COG_EMOJIS = {
    "Economy": "💰", "Games": "🎮", "GamesExtra": "🎯", "Moderation": "🛡️",
    "Voice": "🔊", "Leveling": "⭐", "Management": "⚙️",
    "Utility": "🛠️", "Chatbot": "🤖", "Tickets": "🎫", "Giveaways": "🎉",
    "Social": "🌐", "Starboard": "🌟", "Reputation": "📈", "Admin": "🔒",
    "Roles": "🎭", "Stats": "📊", "Casino": "🎰", "Fun": "🎈",
    "Scheduler": "⏰", "Birthdays": "🎂", "AFK": "💤", "Polls": "📋",
    "Suggestions": "💡", "Interactions": "🤝", "Autoreact": "🔁",
    "Chat": "💬", "Logging": "📜", "Quarantine": "🔒", "Translator": "🌍",
    "NotesPrivate": "📝", "CustomCommands": "🔧", "Achievements": "🏆",
    # New cogs
    "AntiRaid": "🛡️", "Streams": "📡", "RSS": "📰",
    "GitHubHooks": "🐙", "AITools": "🎨", "AIModeration": "🔍",
    "HijackGuard": "🦞",
    "Verification": "🛡️", "Onboarding": "🚀", "ServerTemplates": "📐",
    "WelcomeCards": "👋", "TTS": "🔊", "RoleShop": "🛒", "Colors": "🎨",
    "WebhooksMgr": "🪝", "AutoMod": "🚫", "AutoResponse": "💬",
    "EmbedBuilder": "🖼️", "Digest": "📅",
    "InviteTracker": "📨",
    "AntiNuke": "🛡️", "Asalto": "🔫", "Banda": "👥", "Promo": "🎁", "Crimen": "🦹",
    "DiscordAutoMod": "🤖", "Eco": "🦞", "Forums": "📑", "LastFM": "🎵",
    "NowPlayingTopCommand": "🎶", "Mascotas": "🐾", "Misiones": "🎯", "Music": "🎧",
    "PrivateNotes": "🗒️", "Policia": "👮", "Privacy": "🔒", "Propiedad": "🏠",
    "ReactionRoles": "🔘", "Recap": "⏪", "ServerBackup": "💾", "Staffdesk": "📋",
    "TicketExtras": "🏷️", "Titulos": "👑", "Trabajo": "💼", "Trivia": "❓",
    "UserInstall": "📲", "VoiceStats": "🎙️", "WebhooksManager": "🪝",
}

# Internal-only. Premium slash lives on Admin but is listed on the landing embed.
HIDDEN_COGS = {"Admin", "Digest"}

HELP_COG_NOTES = {
    "Tickets": "Los tickets se **registran en dabot.davito.es** (panel → Tickets). El canal de transcripciones en Discord es opcional.",
    "HijackGuard": "Clic derecho en un mensaje → **Hijack check**. `/recovered` si te silenciaron por una cuenta hackeada y ya aseguraste Discord.",
    "Verification": "La gente se verifica en dabot.davito.es/verify. El staff decide multicuentas con botones o desde el panel.",
    "Onboarding": "`/start` enseña qué falta (logs, verify, automod). `/util panel` abre el panel.",
    "Chatbot": "**Premium** al mencionar a Dabot. Personalidad: `/setpersonality` (servidor premium).",
    "AITools": "**Premium:** `/tldr`, análisis e imágenes.",
    "Leveling": "XP por servidor y XP global. Cartas a medida: Premium.",
    "Interactions": "NSFW solo con prefijo en canales NSFW (no sale en Discovery).",
    "ServerTemplates": "`/template apply` monta roles, logs, verificación, bienvenida y niveles. `/nuke` solo dueño o superusuario.",
}


def _one_line(text: str, limit: int = 100) -> str:
    """Discord select descriptions cannot contain newlines and max out at 100 chars."""
    cleaned = " ".join((text or "").split())
    if len(cleaned) > limit:
        return cleaned[: limit - 1].rstrip() + "…"
    return cleaned


class HelpSelect(discord.ui.Select):
    def __init__(self, bot, author, options, placeholder):
        self.bot = bot
        self.author = author
        super().__init__(
            placeholder=_one_line(placeholder, 150),
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        from utils.helpers import guild_lang
        lang = guild_lang(self.bot, interaction.guild_id)

        if interaction.user.id != getattr(self.author, "id", 0):
            return await interaction.response.send_message(
                self.bot.i18n.get("help.not_for_you", lang) or "Este menú no es para ti.",
                ephemeral=True,
            )

        try:
            cog_name = self.values[0]
            cog = self.bot.get_cog(cog_name)
            if not cog:
                await interaction.response.send_message("Esa categoría ya no está cargada.", ephemeral=True)
                return
            emoji = COG_EMOJIS.get(cog_name, "📂")
            title_fmt = self.bot.i18n.get("help.commands_title", lang, emoji=emoji, cog=cog_name) or f"{emoji} {cog_name}"
            embed = discord.Embed(title=_one_line(str(title_fmt), 256), color=discord.Color.blurple())
            footer_text = self.bot.i18n.get("help.requested_by", lang, user=self.author.display_name) or ""
            if footer_text:
                embed.set_footer(text=_one_line(str(footer_text), 200), icon_url=self.author.display_avatar.url)

            commands_list = cog.get_commands()
            processed_text = []
            processed_names = set()

            def get_command_signature(cmd, parent_name=""):
                prefix = "/" if getattr(cmd, "app_command", None) is not None else "!"
                full_name = f"{parent_name} {cmd.name}".strip()
                if isinstance(cmd, commands.Group):
                    lines = []
                    for child in cmd.commands:
                        lines.extend(get_command_signature(child, full_name))
                    return lines
                desc = cmd.description or "—"
                if isinstance(desc, str) and self.bot.i18n:
                    mapped = self.bot.i18n.get(desc, lang)
                    if isinstance(mapped, str):
                        desc = mapped
                params = []
                try:
                    for name, param in cmd.clean_params.items():
                        params.append(f"<{name}>" if param.required else f"[{name}]")
                except Exception:
                    pass
                param_str = (" " + " ".join(params)) if params else ""
                return [f"`{prefix}{full_name}{param_str}`\n↳ *{desc}*"]

            for command in commands_list:
                if command.hidden:
                    continue
                try:
                    processed_text.extend(get_command_signature(command))
                    processed_names.add(command.name.lower())
                except Exception:
                    continue

            if hasattr(cog, "__cog_app_commands__"):
                for app_cmd in cog.__cog_app_commands__:
                    if app_cmd.name.lower() in processed_names:
                        continue
                    try:
                        if isinstance(app_cmd, discord.app_commands.Group):
                            for sub in app_cmd.commands:
                                desc = sub.description or "—"
                                params = []
                                for p in getattr(sub, "parameters", []) or []:
                                    params.append(f"<{p.name}>" if p.required else f"[{p.name}]")
                                param_str = (" " + " ".join(params)) if params else ""
                                processed_text.append(f"`/{app_cmd.name} {sub.name}{param_str}`\n↳ *{desc}*")
                        else:
                            desc = getattr(app_cmd, "description", None) or "—"
                            params = []
                            for p in getattr(app_cmd, "parameters", []) or []:
                                params.append(f"<{p.name}>" if p.required else f"[{p.name}]")
                            param_str = (" " + " ".join(params)) if params else ""
                            processed_text.append(f"`/{app_cmd.name}{param_str}`\n↳ *{desc}*")
                    except Exception:
                        continue

            extras = HELP_COG_NOTES.get(cog_name)
            if extras:
                processed_text.insert(0, extras)
            total_content = "\n\n".join(processed_text)
            if len(total_content) > 3900:
                total_content = total_content[:3900] + "\n\n… el resto está en dabot.davito.es/help"
            embed.description = total_content or "*No hay comandos en esta categoría.*"
            await interaction.response.edit_message(embed=embed)
        except Exception as e:
            logging.getLogger("Dabot").error("Help select failed: %s", e, exc_info=True)
            msg = "No pude abrir esa categoría. Prueba otra o mira dabot.davito.es/help"
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)


class HelpSelectView(discord.ui.View):
    def __init__(self, bot, author):
        super().__init__(timeout=180)
        from utils.helpers import guild_lang
        guild_id = getattr(getattr(author, "guild", None), "id", None)
        lang = guild_lang(bot, guild_id)

        options = []
        for cog_name, cog in sorted(bot.cogs.items()):
            if cog_name in HIDDEN_COGS:
                continue
            has_commands = bool(cog.get_commands())
            has_app_commands = bool(getattr(cog, "__cog_app_commands__", []))
            if not has_commands and not has_app_commands:
                continue
            emoji = COG_EMOJIS.get(cog_name, "📂")
            desc = _one_line(cog.description or cog_name, 100)
            try:
                options.append(discord.SelectOption(
                    label=_one_line(cog_name, 100),
                    value=cog_name,
                    description=desc,
                    emoji=emoji,
                ))
            except Exception:
                options.append(discord.SelectOption(
                    label=_one_line(cog_name, 100),
                    value=cog_name,
                    description=desc,
                ))

        if not options:
            return

        base_placeholder = bot.i18n.get("help.select_placeholder", lang)
        if not isinstance(base_placeholder, str):
            base_placeholder = "Elige una categoría"
        # Discord: max 5 rows total. 4 selects (max 100 options) + 1 button row.
        for i in range(0, min(len(options), 100), 25):
            chunk = options[i:i + 25]
            if len(options) > 25:
                placeholder = f"{base_placeholder} ({chunk[0].label[0]}–{chunk[-1].label[0]})"
            else:
                placeholder = base_placeholder
            self.add_item(HelpSelect(bot, author, chunk, placeholder))

        # Botones de autopromoción y enlaces oficiales
        from utils.helpers import invite_url, DASHBOARD_URL, SUPPORT_URL
        client_id = str(bot.user.id if bot.user else "1413169797759238244")
        self.add_item(discord.ui.Button(label="Añadir a mi Servidor", url=invite_url(client_id), style=discord.ButtonStyle.link, emoji="🦞"))
        self.add_item(discord.ui.Button(label="Dashboard Web", url=DASHBOARD_URL, style=discord.ButtonStyle.link, emoji="🌐"))
        self.add_item(discord.ui.Button(label="Comunidad / Soporte", url=SUPPORT_URL, style=discord.ButtonStyle.link, emoji="💬"))

    async def on_timeout(self):
        pass


async def setup(bot):
    await bot.add_cog(Utility(bot))
