"""Persistent Discord UI Views and Modals for Ticket lifecycle management."""

from __future__ import annotations

import asyncio
import datetime
import re

import discord

from utils.helpers import DASHBOARD_URL
from utils.tickets_helpers import (
    TICKET_CATEGORIES,
    _chunks,
    _select_option,
    guild_ticket_categories,
    is_ticket_staff_member,
    parse_embed_color,
    ticket_category,
    ticket_panel_payloads,
)


def make_ticket_panel(bot, guild_id, *, title: str | None = None, extra: str | None = None):
    """Build `(embeds, TicketLauncher)` tuple for posting ticket panels."""
    try:
        cfg = bot.config.get(int(guild_id), "tickets") or {}
    except Exception:
        cfg = {}
    payloads = ticket_panel_payloads(cfg, extra=extra)
    if title:
        payloads[0]["title"] = title[:256]
    from utils.template_posts import embed_from_payload

    embeds = [embed_from_payload(p) for p in payloads]
    cats = guild_ticket_categories(bot, guild_id)
    return embeds, TicketLauncher(bot, cats)


def register_ticket_views(bot):
    """Register persistent ticket launcher views on startup."""
    dummy = [TICKET_CATEGORIES[0]]
    bot.add_view(TicketLauncher(bot, dummy, persist_pages=5))
    bot.add_view(LegacyOpenTicketButton(bot))


class TicketCategorySelect(discord.ui.Select):
    def __init__(self, bot, options: list[dict], page: int = 0, total_pages: int = 1):
        self.bot = bot
        placeholder = "Elige el tipo de ticket…"
        if total_pages > 1:
            placeholder = f"Elige el tipo de ticket… ({page + 1}/{total_pages})"
        custom_id = "dabot:ticket_category" if page == 0 else f"dabot:ticket_category:{page}"
        super().__init__(
            placeholder=placeholder[:150],
            min_values=1,
            max_values=1,
            options=[_select_option(item) for item in options],
            custom_id=custom_id,
        )

    async def callback(self, interaction: discord.Interaction):
        parent: TicketLauncher = self.view  # type: ignore
        await parent.open_ticket(interaction, self.values[0])


class TicketLauncher(discord.ui.View):
    """Persistent category dropdown launcher for opening support tickets."""

    def __init__(self, bot, categories: list[dict] | None = None, persist_pages: int = 0):
        super().__init__(timeout=None)
        self.bot = bot
        cats = categories or TICKET_CATEGORIES
        pages = list(_chunks(cats, 25))
        total = max(len(pages), 1)
        if persist_pages:
            dummy = cats[:1] or TICKET_CATEGORIES[:1]
            for page in range(persist_pages):
                chunk = pages[page][1] if page < len(pages) else dummy
                self.add_item(TicketCategorySelect(bot, chunk, page, persist_pages))
            return
        for page, chunk in pages:
            self.add_item(TicketCategorySelect(bot, chunk, page, total))

    async def open_ticket(self, interaction: discord.Interaction, category_id: str = "other"):
        guild = interaction.guild
        user = interaction.user
        cat = ticket_category(category_id, self.bot, guild.id if guild else None)

        config = self.bot.config.get(guild.id, "tickets") or {}
        category_name = cat["category"] or config.get("category_name", "Tickets")

        category = discord.utils.get(guild.categories, name=category_name)
        if not category:
            try:
                category = await guild.create_category(
                    category_name,
                    reason="Dabot — Categoría de tickets creada automáticamente",
                )
            except discord.Forbidden:
                return await interaction.response.send_message("❌ No tengo permisos para crear categorías.", ephemeral=True)

        existing = None
        for parent in guild.categories:
            if not parent.name.lower().startswith("ticket"):
                continue
            for ch in parent.channels:
                if isinstance(ch, discord.TextChannel) and ch.topic and str(user.id) in ch.topic:
                    existing = ch
                    break
            if existing:
                break
        if not existing:
            for ch in guild.text_channels:
                if ch.name.startswith("ticket-") and ch.topic and str(user.id) in ch.topic:
                    existing = ch
                    break
        if existing:
            return await interaction.response.send_message(f"⚠️ Ya tienes un ticket abierto: {existing.mention}", ephemeral=True)

        staff_roles = config.get("staff_roles", ["Staff", "Moderator", "Support"])
        staff_role_ids = config.get("staff_role_ids") or []
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            user: discord.PermissionOverwrite(
                read_messages=True, send_messages=True, attach_files=True, embed_links=True, read_message_history=True
            ),
            guild.me: discord.PermissionOverwrite(
                read_messages=True, send_messages=True, manage_channels=True, manage_messages=True, embed_links=True
            ),
        }
        staff_overwrite = discord.PermissionOverwrite(
            read_messages=True, send_messages=True, manage_messages=True, attach_files=True, embed_links=True, read_message_history=True
        )
        for role_name in staff_roles:
            role = discord.utils.get(guild.roles, name=role_name)
            if role:
                overwrites[role] = staff_overwrite
        for rid in staff_role_ids:
            try:
                role = guild.get_role(int(rid))
            except (TypeError, ValueError):
                role = None
            if role:
                overwrites[role] = staff_overwrite

        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        safe = re.sub(r"[^a-z0-9-]", "", (user.name or "user").lower())[:16] or "user"
        channel_name = f"ticket-{cat['id']}-{safe}-{str(user.id)[-4:]}"
        try:
            channel = await guild.create_text_channel(
                channel_name,
                category=category,
                overwrites=overwrites,
                topic=f"Ticket de {user} ({user.id}) — {datetime.datetime.utcnow().strftime('%Y-%m-%d %H:%M')} UTC",
                reason=f"Ticket abierto por {user}",
            )
        except discord.Forbidden:
            msg = "❌ No tengo permisos suficientes para crear el canal de ticket."
            if interaction.response.is_done():
                return await interaction.followup.send(msg, ephemeral=True)
            return await interaction.response.send_message(msg, ephemeral=True)

        tickets_cog = self.bot.get_cog("Tickets")
        ticket_id = None
        if tickets_cog:
            ticket_id = await tickets_cog.open_ticket_log(channel, user, reason=f"{cat['label']}", category=cat["id"])
        web_url = f"{DASHBOARD_URL}/dashboard?guild={guild.id}&ticket={ticket_id or ''}"
        product_bits = []
        if cat.get("price"):
            product_bits.append(f"**Precio:** {cat['price']}")
        if cat.get("details"):
            product_bits.append(cat["details"])
        product_txt = ("\n".join(product_bits) + "\n\n") if product_bits else ""
        embed = discord.Embed(
            title=f"{cat.get('emoji') or '📩'} Ticket · {cat['label']}",
            description=(
                f"Hola {user.mention}, el staff te atenderá lo antes posible.\n\n"
                f"{product_txt}"
                "Describe tu consulta con el mayor detalle posible. Puedes mencionar usuarios, adjuntar fotos y editar mensajes: todo queda en el registro.\n"
                f"**Registro web:** [abrir ticket]({web_url})\n"
                "Pulsa 🔒 **Cerrar Ticket** cuando tu problema esté resuelto."
            )[:4096],
            color=parse_embed_color(cat.get("color")),
            timestamp=datetime.datetime.utcnow(),
        )
        embed.set_author(name=user.display_name, icon_url=str(user.display_avatar.url))
        embed.set_footer(text=f"Usuario `{user.id}` · categoría {cat['id']}")
        if str(cat.get("image") or "").startswith("https://"):
            try:
                embed.set_image(url=cat["image"])
            except Exception:
                pass

        await channel.send(content=f"{user.mention}", embed=embed, view=TicketControls(self.bot, tickets_cog))
        done = f"✅ Ticket **{cat['label']}** creado: {channel.mention}\n🔗 {web_url}"
        if interaction.response.is_done():
            await interaction.followup.send(done, ephemeral=True)
        else:
            await interaction.response.send_message(done, ephemeral=True)


class LegacyOpenTicketButton(discord.ui.View):
    """Legacy single-button view retained for backwards compatibility with older panels."""

    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot

    @discord.ui.button(label="Abrir Ticket", style=discord.ButtonStyle.green, emoji="📩", custom_id="dabot:create_ticket")
    async def create_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        cats = guild_ticket_categories(self.bot, interaction.guild.id) if interaction.guild else TICKET_CATEGORIES
        launcher = TicketLauncher(self.bot, cats)
        await launcher.open_ticket(interaction, cats[0]["id"] if cats else "other")


class CloseConfirmView(discord.ui.View):
    def __init__(self, bot, cog, opener=None):
        super().__init__(timeout=60.0)
        self.bot = bot
        self.cog = cog
        self.opener = opener

    @discord.ui.button(label="Confirmar Cierre", style=discord.ButtonStyle.green, emoji="✅")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        for child in self.children:
            child.disabled = True
        try:
            await interaction.response.edit_message(content="✅ Cerrando ticket...", embed=None, view=None)
        except Exception:
            pass

        channel = interaction.channel
        if not channel:
            return
        embed = discord.Embed(
            description=f"🔒 Ticket cerrado por **{interaction.user.display_name}**. Se eliminará en 10 segundos.",
            color=0xFF4444,
        )
        try:
            await channel.send(embed=embed)
        except Exception:
            pass

        if self.cog:
            await self.cog.close_ticket_log(channel, interaction.user, self.opener)

        await asyncio.sleep(10)
        try:
            await channel.delete(reason=f"Ticket cerrado por {interaction.user}")
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.grey, emoji="❌")
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            await interaction.response.edit_message(content="❌ Cierre cancelado.", embed=None, view=None)
        except Exception:
            pass

    async def on_timeout(self):
        for child in self.children:
            child.disabled = True


class TicketControls(discord.ui.View):
    def __init__(self, bot, cog):
        super().__init__(timeout=None)
        self.bot = bot
        self.cog = cog

    @discord.ui.button(label="Cerrar Ticket", style=discord.ButtonStyle.red, emoji="🔒", custom_id="dabot:close_ticket")
    async def close_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel, guild = interaction.channel, interaction.guild
        if not guild or not channel:
            return
        tickets_cfg = self.bot.config.get(guild.id, "tickets") or {}
        if str(tickets_cfg.get("close_permission") or "everyone").lower() in ("staff_only", "staff"):
            member = interaction.user if isinstance(interaction.user, discord.Member) else guild.get_member(interaction.user.id)
            if not member or not is_ticket_staff_member(member, self.bot, guild.id):
                await interaction.response.send_message(
                    "❌ Solo los miembros del staff pueden cerrar este ticket según la configuración del servidor.",
                    ephemeral=True,
                )
                return

        opener = None
        if getattr(channel, "topic", None):
            match = re.search(r"\((\d+)\)", channel.topic)
            if match:
                try:
                    opener = guild.get_member(int(match.group(1)))
                except Exception:
                    pass

        embed_conf = discord.Embed(description="¿Seguro que quieres cerrar este ticket?", color=0xFFAA00)
        await interaction.response.send_message(
            embed=embed_conf, view=CloseConfirmView(self.bot, self.cog, opener), ephemeral=True
        )

    @discord.ui.button(label="Reclamar", style=discord.ButtonStyle.blurple, emoji="🙋", custom_id="dabot:claim_ticket")
    async def claim_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = interaction.channel
        await channel.set_permissions(interaction.user, read_messages=True, send_messages=True, manage_messages=True)
        embed = discord.Embed(description=f"✋ {interaction.user.mention} ha reclamado este ticket.", color=0x6366F1)
        await interaction.response.send_message(embed=embed)

        if self.cog:
            tid = await self.cog._web_ticket_id(channel.id)
            if tid:
                try:
                    await self.bot.db.execute(
                        "UPDATE tickets SET claimed_by = ?, claimed_name = ? WHERE id = ?",
                        interaction.user.id,
                        str(interaction.user),
                        tid,
                    )
                except Exception:
                    pass
            thread_id = self.cog._ticket_threads.get(channel.id)
            if thread_id:
                log_channel = await self.cog._get_log_channel(interaction.guild)
                if log_channel:
                    thread = await self.cog._resolve_thread(log_channel, thread_id)
                    if thread:
                        claim_embed = discord.Embed(
                            description=f"✋ **{interaction.user.display_name}** (`{interaction.user.id}`) ha reclamado el ticket.",
                            color=0x6366F1,
                            timestamp=datetime.datetime.utcnow(),
                        )
                        try:
                            wh = await self.cog._get_webhook(log_channel)
                            await wh.send(
                                username=f"[CLAIM] {interaction.user.display_name}",
                                avatar_url=str(interaction.user.display_avatar.url),
                                embed=claim_embed,
                                thread=thread,
                            )
                        except Exception:
                            pass

    @discord.ui.button(label="Añadir Usuario", style=discord.ButtonStyle.grey, emoji="➕", custom_id="dabot:add_user_ticket")
    async def add_user(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AddUserModal(self.bot, self.cog))


class AddUserModal(discord.ui.Modal, title="Añadir usuario al ticket"):
    user_id_input = discord.ui.TextInput(
        label="ID del usuario de Discord",
        placeholder="123456789012345678",
        min_length=15,
        max_length=21,
    )

    def __init__(self, bot, cog):
        super().__init__()
        self.bot = bot
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction):
        try:
            user_id = int(self.user_id_input.value.strip())
            member = interaction.guild.get_member(user_id) or await interaction.guild.fetch_member(user_id)
        except (ValueError, discord.NotFound):
            return await interaction.response.send_message("❌ No se encontró ningún usuario con ese ID.", ephemeral=True)

        await interaction.channel.set_permissions(
            member, read_messages=True, send_messages=True, attach_files=True, embed_links=True, read_message_history=True
        )
        embed = discord.Embed(description=f"➕ {member.mention} añadido al ticket por {interaction.user.mention}.", color=0x10B981)
        await interaction.response.send_message(embed=embed)

        if self.cog:
            thread_id = self.cog._ticket_threads.get(interaction.channel.id)
            if thread_id:
                log_channel = await self.cog._get_log_channel(interaction.guild)
                if log_channel:
                    thread = await self.cog._resolve_thread(log_channel, thread_id)
                    if thread:
                        add_embed = discord.Embed(
                            description=(
                                f"➕ **{member.display_name}** (`{member.id}`) "
                                f"añadido por **{interaction.user.display_name}** (`{interaction.user.id}`)."
                            ),
                            color=0x10B981,
                            timestamp=datetime.datetime.utcnow(),
                        )
                        try:
                            wh = await self.cog._get_webhook(log_channel)
                            await wh.send(
                                username="[SISTEMA]",
                                avatar_url=str(self.bot.user.display_avatar.url),
                                embed=add_embed,
                                thread=thread,
                            )
                        except Exception:
                            pass


class TicketTriageView(discord.ui.View):
    def __init__(self, bot, cog, ticket_channel_id: int):
        super().__init__(timeout=None)
        self.bot = bot
        self.cog = cog
        self.ticket_channel_id = ticket_channel_id

    @discord.ui.button(label="Mi duda está resuelta (Cerrar)", style=discord.ButtonStyle.green, emoji="✅", custom_id="dabot:triage_resolved")
    async def resolved(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel, guild = interaction.channel, interaction.guild
        if not guild or not channel:
            return
        opener = None
        if getattr(channel, "topic", None):
            match = re.search(r"\((\d+)\)", channel.topic)
            if match:
                try:
                    opener = guild.get_member(int(match.group(1)))
                except Exception:
                    pass
        embed_conf = discord.Embed(
            description="¿Confirmas que tu duda ha quedado resuelta y deseas cerrar este ticket?",
            color=0x10B981,
        )
        await interaction.response.send_message(
            embed=embed_conf, view=CloseConfirmView(self.bot, self.cog, opener or interaction.user), ephemeral=True
        )

    @discord.ui.button(label="Esperar a un Moderador", style=discord.ButtonStyle.secondary, emoji="👨‍💼", custom_id="dabot:triage_wait_staff")
    async def wait_staff(self, interaction: discord.Interaction, button: discord.ui.Button):
        for child in self.children:
            child.disabled = True
        try:
            await interaction.response.edit_message(view=self)
        except Exception:
            pass
        await interaction.followup.send(
            "🔔 Notificación recibida. El equipo de moderación ha sido alertado y te atenderá en breve.",
            ephemeral=False,
        )
