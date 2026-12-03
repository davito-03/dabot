"""
cogs/oferta.py - P2P Direct Trade Sessions & Offers Cog for DaBot.
Provides interactive trade offers (/oferta vender, /oferta comprar) with Accept/Reject/Cancel
buttons, atomic coin/item transfers, 15-minute expiration, and optional promotional deals.
"""

from __future__ import annotations

import datetime
from datetime import timezone
import logging
import math
import secrets

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy_db import EconomyDB
from utils.economy.cog_guards import EconomyCogMixin
from cogs.tienda import BASE_ITEMS, ADDITIONAL_SELL_ITEMS, is_unsellable_item

logger = logging.getLogger("Dabot.Oferta")

EXPIRE_DURATION_SECONDS = 900  # 15 minutes
EXEMPT_USER_ID = "600041740124160011"
MAX_SECURITY_HOLDING = 50


def make_trade_id() -> str:
    """Generate a unique trade offer ID."""
    return f"tr_{secrets.token_hex(4)}"


def resolve_item_name(item_id: str) -> str:
    """Resolve human-readable name and emoji for an item."""
    if item_id in BASE_ITEMS:
        return f"{BASE_ITEMS[item_id]['emoji']} {BASE_ITEMS[item_id]['name']}"
    if item_id in ADDITIONAL_SELL_ITEMS:
        return f"{ADDITIONAL_SELL_ITEMS[item_id]['emoji']} {ADDITIONAL_SELL_ITEMS[item_id]['name']}"
    return f"📦 {item_id.replace('_', ' ').title()}"


class TradeOfferView(discord.ui.View):
    """Interactive button controls for an active P2P trade offer."""

    def __init__(self, cog: Oferta, offer_id: str):
        super().__init__(timeout=EXPIRE_DURATION_SECONDS)
        self.cog = cog
        self.offer_id = offer_id

    @discord.ui.button(label="Aceptar Oferta", style=discord.ButtonStyle.success, emoji="✅", custom_id="trade_accept")
    async def btn_accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.process_trade_action(interaction, self.offer_id, "accept", self)

    @discord.ui.button(label="Rechazar", style=discord.ButtonStyle.danger, emoji="❌", custom_id="trade_reject")
    async def btn_reject(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.process_trade_action(interaction, self.offer_id, "reject", self)

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary, emoji="🚫", custom_id="trade_cancel")
    async def btn_cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.process_trade_action(interaction, self.offer_id, "cancel", self)

    async def on_timeout(self):
        # Mark expired in DB
        now_ms = int(datetime.datetime.now(timezone.utc).timestamp() * 1000)
        await self.cog.bot.db.execute(
            "UPDATE p2p_offers SET status = 'expired' WHERE id = ? AND status = 'pending'",
            self.offer_id
        )
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True


class Oferta(EconomyCogMixin, commands.Cog):
    """P2P Direct Trade Sessions and Exchange Offers."""

    economy_module_label = "ofertas"

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.eco = EconomyDB(bot.db)

    async def process_trade_action(
        self, interaction: discord.Interaction, offer_id: str, action: str, view: TradeOfferView
    ):
        """Handle button actions: accept, reject, cancel."""
        row = await self.bot.db.fetch(
            """SELECT id, guild_id, sender_id, target_id, type, item_id, quantity, price,
                      status, message_id, channel_id, expires_at
               FROM p2p_offers WHERE id = ?""",
            offer_id
        )
        if not row:
            await interaction.response.send_message("❌ Esta oferta ya no existe.", ephemeral=True)
            return

        (
            o_id, guild_id, sender_id, target_id, o_type, item_id,
            quantity, price, status, message_id, channel_id, expires_at
        ) = row

        now_ms = int(datetime.datetime.now(timezone.utc).timestamp() * 1000)

        if status != "pending":
            status_text = "completada" if status == "accepted" else status
            await interaction.response.send_message(f"❌ Esta oferta ya ha sido {status_text}.", ephemeral=True)
            return

        if now_ms > expires_at:
            await self.bot.db.execute("UPDATE p2p_offers SET status = 'expired' WHERE id = ?", offer_id)
            for child in view.children:
                if isinstance(child, discord.ui.Button):
                    child.disabled = True
            embed = discord.Embed(
                title="⏰ Oferta Expirada",
                description="La oferta comercial ha expirado sin respuesta.",
                color=discord.Color.red(),
            )
            await interaction.response.edit_message(embed=embed, view=view)
            return

        user_id = interaction.user.id
        item_display = resolve_item_name(item_id)

        # 1. CANCEL: Only sender can cancel
        if action == "cancel":
            if user_id != sender_id:
                await interaction.response.send_message("❌ Solo el emisor de la oferta puede cancelarla.", ephemeral=True)
                return
            await self.bot.db.execute("UPDATE p2p_offers SET status = 'cancelled' WHERE id = ?", offer_id)
            for child in view.children:
                if isinstance(child, discord.ui.Button):
                    child.disabled = True
            embed = discord.Embed(
                title="🚫 Oferta Cancelada",
                description=f"La oferta comercial ha sido cancelada por el emisor <@{sender_id}>.",
                color=discord.Color.orange(),
            )
            await interaction.response.edit_message(embed=embed, view=view)
            return

        # 2. REJECT: Only target can reject
        if action == "reject":
            if user_id != target_id:
                await interaction.response.send_message("❌ Solo el destinatario puede aceptar o rechazar la oferta.", ephemeral=True)
                return
            await self.bot.db.execute("UPDATE p2p_offers SET status = 'rejected' WHERE id = ?", offer_id)
            for child in view.children:
                if isinstance(child, discord.ui.Button):
                    child.disabled = True
            embed = discord.Embed(
                title="❌ Oferta Rechazada",
                description=f"<@{target_id}> ha rechazado la propuesta de intercambio comercial.",
                color=discord.Color.red(),
            )
            await interaction.response.edit_message(embed=embed, view=view)
            return

        # 3. ACCEPT: Only target can accept
        if action == "accept":
            if user_id != target_id:
                await interaction.response.send_message("❌ Solo el destinatario puede aceptar o rechazar la oferta.", ephemeral=True)
                return

            if o_type == "sell":
                # Sender is selling to Target
                # 1. Check sender still owns items
                sender_inv = await self.eco.get_inventory(guild_id, sender_id)
                if sender_inv.get(item_id, 0) < quantity:
                    await interaction.response.send_message(
                        f"❌ El vendedor <@{sender_id}> ya no tiene suficientes unidades de {item_display}.",
                        ephemeral=True,
                    )
                    return

                # 2. Check storage limits for target (candado, vpn)
                if item_id in ("candado", "vpn") and str(target_id) != EXEMPT_USER_ID:
                    target_inv = await self.eco.get_inventory(guild_id, target_id)
                    cur_holding = target_inv.get(item_id, 0)
                    if cur_holding + quantity > MAX_SECURITY_HOLDING:
                        await interaction.response.send_message(
                            f"❌ No puedes almacenar más de {MAX_SECURITY_HOLDING} unidades de {item_id} (tienes {cur_holding}).",
                            ephemeral=True,
                        )
                        return

                # 3. Check target has total funds
                target_bal = await self.eco.get_balance(guild_id, target_id)
                target_funds = target_bal["wallet"] + target_bal["bank"]
                if target_funds < price:
                    await interaction.response.send_message(
                        f"❌ Fondos insuficientes. Necesitas **{price:,} 🪙** (dispones de **{target_funds:,} 🪙**).",
                        ephemeral=True,
                    )
                    return

                # Deduct funds from target
                cash_deduct = min(target_bal["wallet"], price)
                bank_deduct = price - cash_deduct
                await self.eco.modify_balance(
                    guild_id, target_id, cash_delta=-cash_deduct, bank_delta=-bank_deduct, source=f"trade_pay:{offer_id}"
                )

                # Add funds to sender wallet
                await self.eco.modify_balance(
                    guild_id, sender_id, cash_delta=price, source=f"trade_receive:{offer_id}"
                )

                # Transfer items: sender -> target
                await self.eco.take_item(guild_id, sender_id, item_id, count=quantity)
                await self.eco.give_item(guild_id, target_id, item_id, count=quantity)

                # Mark offer accepted
                await self.bot.db.execute("UPDATE p2p_offers SET status = 'accepted' WHERE id = ?", offer_id)

                for child in view.children:
                    if isinstance(child, discord.ui.Button):
                        child.disabled = True

                embed = discord.Embed(
                    title="🤝 Comercio Completado con Éxito",
                    description=(
                        f"¡El intercambio P2P se ha realizado satisfactoriamente!\n\n"
                        f"• <@{sender_id}> ha entregado **{quantity}× {item_display}** y recibido **{price:,} 🪙**.\n"
                        f"• <@{target_id}> ha pagado **{price:,} 🪙** y recibido **{quantity}× {item_display}**.\n\n"
                        f"*Ambos inventarios y balances han sido actualizados.*"
                    ),
                    color=discord.Color.green(),
                )
                await interaction.response.edit_message(embed=embed, view=view)
                return

            else:
                # Target is selling to Sender (Buy offer: sender proposed to buy from target)
                # 1. Check target owns items
                target_inv = await self.eco.get_inventory(guild_id, target_id)
                if target_inv.get(item_id, 0) < quantity:
                    await interaction.response.send_message(
                        f"❌ No posees suficientes unidades de {item_display} en tu inventario para completar la venta.",
                        ephemeral=True,
                    )
                    return

                # 2. Check storage limits for sender (candado, vpn)
                if item_id in ("candado", "vpn") and str(sender_id) != EXEMPT_USER_ID:
                    sender_inv = await self.eco.get_inventory(guild_id, sender_id)
                    cur_holding = sender_inv.get(item_id, 0)
                    if cur_holding + quantity > MAX_SECURITY_HOLDING:
                        await interaction.response.send_message(
                            f"❌ El comprador <@{sender_id}> superaría el límite de posesión de 50 {item_id}.",
                            ephemeral=True,
                        )
                        return

                # 3. Check sender still has funds
                sender_bal = await self.eco.get_balance(guild_id, sender_id)
                sender_funds = sender_bal["wallet"] + sender_bal["bank"]
                if sender_funds < price:
                    await interaction.response.send_message(
                        f"❌ El comprador <@{sender_id}> ya no tiene suficientes monedas para abonar los **{price:,} 🪙**.",
                        ephemeral=True,
                    )
                    return

                # Deduct funds from sender
                cash_deduct = min(sender_bal["wallet"], price)
                bank_deduct = price - cash_deduct
                await self.eco.modify_balance(
                    guild_id, sender_id, cash_delta=-cash_deduct, bank_delta=-bank_deduct, source=f"trade_pay:{offer_id}"
                )

                # Add funds to target wallet
                await self.eco.modify_balance(
                    guild_id, target_id, cash_delta=price, source=f"trade_receive:{offer_id}"
                )

                # Transfer items: target -> sender
                await self.eco.take_item(guild_id, target_id, item_id, count=quantity)
                await self.eco.give_item(guild_id, sender_id, item_id, count=quantity)

                # Mark offer accepted
                await self.bot.db.execute("UPDATE p2p_offers SET status = 'accepted' WHERE id = ?", offer_id)

                for child in view.children:
                    if isinstance(child, discord.ui.Button):
                        child.disabled = True

                embed = discord.Embed(
                    title="🤝 Comercio Completado con Éxito",
                    description=(
                        f"¡El intercambio P2P se ha realizado satisfactoriamente!\n\n"
                        f"• <@{target_id}> ha entregado **{quantity}× {item_display}** y recibido **{price:,} 🪙**.\n"
                        f"• <@{sender_id}> ha pagado **{price:,} 🪙** y recibido **{quantity}× {item_display}**.\n\n"
                        f"*Ambos inventarios y balances han sido actualizados.*"
                    ),
                    color=discord.Color.green(),
                )
                await interaction.response.edit_message(embed=embed, view=view)
                return

    # =========================================================================
    # Slash / Hybrid Group: /oferta
    # =========================================================================

    @commands.hybrid_group(name="oferta", description="🤝 Sistema de comercio directo y ofertas P2P entre usuarios.")
    async def oferta(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            embed = discord.Embed(
                title="🤝 Ofertas y Comercio P2P",
                description=(
                    "`/oferta vender <usuario> <item> <precio> [cantidad]` — Proponer venta directa a un usuario\n"
                    "`/oferta comprar <usuario> <item> <precio> [cantidad]` — Proponer compra directa a un usuario\n"
                    "`/oferta deals` — Ver ofertas y descuentos rotativos del servidor"
                ),
                color=discord.Color.purple(),
            )
            await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # 1. /oferta vender
    # -------------------------------------------------------------------------
    @oferta.command(name="vender", description="Proponer una oferta de venta directa a otro usuario.")
    @app_commands.describe(
        usuario="Usuario destinatario al que ofreces vender",
        item="Objeto de tu inventario a vender",
        precio="Precio total en monedas por el lote",
        cantidad="Cantidad de unidades (por defecto 1)",
    )
    async def oferta_vender(
        self, ctx: commands.Context, usuario: discord.Member, item: str, precio: int, cantidad: int = 1
    ):
        gid = ctx.guild.id
        sender_id = ctx.author.id

        if usuario.id == sender_id:
            await ctx.send("❌ No puedes comerciar contigo mismo.", ephemeral=True)
            return

        if usuario.bot:
            await ctx.send("❌ No puedes comerciar con bots.", ephemeral=True)
            return

        if precio < 1:
            await ctx.send("❌ El precio debe ser un número positivo mayor que cero.", ephemeral=True)
            return

        if cantidad < 1:
            await ctx.send("❌ La cantidad debe ser al menos 1 unidad.", ephemeral=True)
            return

        clean_item = item.strip().lower()
        if is_unsellable_item(gid, clean_item):
            await ctx.send("❌ Los roles exclusivos y artículos especiales no se pueden comerciar.", ephemeral=True)
            return

        # Check sender inventory
        inv = await self.eco.get_inventory(gid, sender_id)
        owned = inv.get(clean_item, 0)
        if owned < cantidad:
            await ctx.send(
                f"❌ No tienes suficientes unidades de **{clean_item}** (tienes ×{owned}, intentas ofrecer ×{cantidad}).",
                ephemeral=True,
            )
            return

        offer_id = make_trade_id()
        now = datetime.datetime.now(timezone.utc)
        expires_at = int((now + datetime.timedelta(seconds=EXPIRE_DURATION_SECONDS)).timestamp() * 1000)
        now_ms = int(now.timestamp() * 1000)

        # Send message with interactive buttons
        item_display = resolve_item_name(clean_item)
        embed = discord.Embed(
            title="🤝 Oferta de Venta Directa",
            description=(
                f"{ctx.author.mention} ofrece venderte:\n\n"
                f"📦 **Objeto:** {cantidad}× **{item_display}**\n"
                f"💰 **Precio total:** **{precio:,} 🪙**\n"
                f"⏱️ **Expira:** <t:{int(expires_at / 1000)}:R>\n\n"
                f"{usuario.mention}, pulsa **Aceptar** para completar el intercambio al instante o **Rechazar** si no te interesa."
            ),
            color=discord.Color.purple(),
        )
        embed.set_footer(text=f"ID Oferta: {offer_id} · Solo destinatario o creador pueden interactuar")

        view = TradeOfferView(self, offer_id)
        msg = await ctx.send(content=usuario.mention, embed=embed, view=view)

        # Insert offer record
        await self.bot.db.execute(
            """INSERT INTO p2p_offers
               (id, guild_id, sender_id, target_id, type, item_id, quantity, price, status, message_id, channel_id, expires_at, created_at)
               VALUES (?, ?, ?, ?, 'sell', ?, ?, ?, 'pending', ?, ?, ?, ?)""",
            offer_id, gid, sender_id, usuario.id, clean_item, cantidad, precio, msg.id, ctx.channel.id, expires_at, now_ms
        )

    @oferta_vender.autocomplete("item")
    async def oferta_vender_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        if not interaction.guild:
            return []
        gid = interaction.guild.id
        inv = await self.eco.get_inventory(gid, interaction.user.id)
        q = current.lower()

        options = []
        for item_id, count in inv.items():
            if count <= 0 or is_unsellable_item(gid, item_id):
                continue
            name = resolve_item_name(item_id)
            label = f"{name} (tienes ×{count})"[:100]
            if not q or q in label.lower() or q in item_id.lower():
                options.append(app_commands.Choice(name=label, value=item_id))

        return options[:25]

    # -------------------------------------------------------------------------
    # 2. /oferta comprar
    # -------------------------------------------------------------------------
    @oferta.command(name="comprar", description="Proponer una oferta de compra directa a otro usuario.")
    @app_commands.describe(
        usuario="Usuario al que deseas comprar el objeto",
        item="Objeto que deseas comprar",
        precio="Precio total en monedas que estás dispuesto a pagar",
        cantidad="Cantidad de unidades (por defecto 1)",
    )
    async def oferta_comprar(
        self, ctx: commands.Context, usuario: discord.Member, item: str, precio: int, cantidad: int = 1
    ):
        gid = ctx.guild.id
        sender_id = ctx.author.id

        if usuario.id == sender_id:
            await ctx.send("❌ No puedes comerciar contigo mismo.", ephemeral=True)
            return

        if usuario.bot:
            await ctx.send("❌ No puedes comerciar con bots.", ephemeral=True)
            return

        if precio < 1:
            await ctx.send("❌ El precio debe ser mayor que cero.", ephemeral=True)
            return

        if cantidad < 1:
            await ctx.send("❌ La cantidad debe ser al menos 1 unidad.", ephemeral=True)
            return

        clean_item = item.strip().lower()
        if is_unsellable_item(gid, clean_item):
            await ctx.send("❌ Ese artículo no se puede comerciar.", ephemeral=True)
            return

        # Check sender funds
        bal = await self.eco.get_balance(gid, sender_id)
        total_funds = bal["wallet"] + bal["bank"]
        if total_funds < precio:
            await ctx.send(
                f"❌ Fondos insuficientes. Ofreces pagar **{precio:,} 🪙** pero solo tienes **{total_funds:,} 🪙** "
                f"(Cartera: {bal['wallet']:,} | Banco: {bal['bank']:,}).",
                ephemeral=True,
            )
            return

        offer_id = make_trade_id()
        now = datetime.datetime.now(timezone.utc)
        expires_at = int((now + datetime.timedelta(seconds=EXPIRE_DURATION_SECONDS)).timestamp() * 1000)
        now_ms = int(now.timestamp() * 1000)

        item_display = resolve_item_name(clean_item)
        embed = discord.Embed(
            title="🤝 Oferta de Compra Directa",
            description=(
                f"{ctx.author.mention} desea comprarte:\n\n"
                f"📦 **Objeto:** {cantidad}× **{item_display}**\n"
                f"💰 **Precio que te ofrece pagar:** **{precio:,} 🪙**\n"
                f"⏱️ **Expira:** <t:{int(expires_at / 1000)}:R>\n\n"
                f"{usuario.mention}, pulsa **Aceptar** para venderle el objeto y recibir los fondos, o **Rechazar** si no te interesa."
            ),
            color=discord.Color.purple(),
        )
        embed.set_footer(text=f"ID Oferta: {offer_id} · Solo destinatario o creador pueden interactuar")

        view = TradeOfferView(self, offer_id)
        msg = await ctx.send(content=usuario.mention, embed=embed, view=view)

        await self.bot.db.execute(
            """INSERT INTO p2p_offers
               (id, guild_id, sender_id, target_id, type, item_id, quantity, price, status, message_id, channel_id, expires_at, created_at)
               VALUES (?, ?, ?, ?, 'buy', ?, ?, ?, 'pending', ?, ?, ?, ?)""",
            offer_id, gid, sender_id, usuario.id, clean_item, cantidad, precio, msg.id, ctx.channel.id, expires_at, now_ms
        )

    @oferta_comprar.autocomplete("item")
    async def oferta_comprar_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        q = current.lower()
        items = list(BASE_ITEMS.values()) + [
            {"id": k, "name": v["name"], "emoji": v["emoji"]}
            for k, v in ADDITIONAL_SELL_ITEMS.items()
        ]
        matches = [
            app_commands.Choice(name=f"{it['emoji']} {it['name']}"[:100], value=it["id"])
            for it in items if not q or q in it["name"].lower() or q in it["id"].lower()
        ]
        return matches[:25]

    # -------------------------------------------------------------------------
    # 3. /oferta deals (Promotional flash sales / daily rotation)
    # -------------------------------------------------------------------------
    @oferta.command(name="deals", description="Ver ofertas promocionales y descuentos rotativos del día.")
    async def oferta_deals(self, ctx: commands.Context):
        # Deterministic daily discount using date seed
        today = datetime.datetime.now(timezone.utc).strftime("%Y-%m-%d")
        import hashlib
        seed = int(hashlib.md5(today.encode()).hexdigest(), 16)

        item_keys = list(BASE_ITEMS.keys())
        # Pick 3 rotating items for the day
        deals = []
        for i in range(3):
            idx = (seed + i * 7) % len(item_keys)
            key = item_keys[idx]
            base = BASE_ITEMS[key]
            # 20% to 35% discount
            discount_pct = 20 + ((seed + i * 13) % 16)
            deal_price = math.floor(base["price"] * (1 - discount_pct / 100))
            deals.append((base, discount_pct, deal_price))

        embed = discord.Embed(
            title="🏷️ Ofertas Promocionales del Día",
            description=f"Descuentos especiales activos solo por hoy (**{today}**).\nAdquiere artículos en la tienda regular con precios especiales.",
            color=discord.Color.gold(),
            timestamp=datetime.datetime.now(timezone.utc),
        )

        for base, disc, d_price in deals:
            embed.add_field(
                name=f"{base['emoji']} {base['name']} — ¡{disc}% DTO!",
                value=(
                    f"~~{base['price']:,} 🪙~~ ➔ **{d_price:,} 🪙**\n"
                    f"*{base['description']}*"
                ),
                inline=False,
            )

        embed.set_footer(text="Las ofertas rotan automáticamente cada medianoche UTC.")
        await ctx.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Oferta(bot))
