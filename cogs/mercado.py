"""
cogs/mercado.py - P2P Player Marketplace Cog for DaBot.
Provides player listing creation, marketplace browsing, purchasing with 5% transaction tax,
cancellations, holding limits, and audit channel logging.
"""

from __future__ import annotations

import datetime
from datetime import timezone
import logging
import math

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy_db import EconomyDB
from utils.economy.cog_guards import EconomyCogMixin
from cogs.tienda import BASE_ITEMS, ADDITIONAL_SELL_ITEMS, is_unsellable_item

logger = logging.getLogger("Dabot.Mercado")

MAX_LISTINGS = 6
FEE_PERCENT = 0.05
MIN_PRICE = 10
MAX_PRICE = 1_000_000
EXEMPT_USER_ID = "600041740124160011"
MAX_SECURITY_HOLDING = 50


class Mercado(EconomyCogMixin, commands.Cog):
    """P2P Player Marketplace for buying and selling items among members."""

    economy_module_label = "mercado"

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.eco = EconomyDB(bot.db)

    def _get_item_name(self, item_id: str) -> str:
        """Resolve readable item name from base items or additional items."""
        if item_id in BASE_ITEMS:
            return f"{BASE_ITEMS[item_id]['emoji']} {BASE_ITEMS[item_id]['name']}"
        if item_id in ADDITIONAL_SELL_ITEMS:
            return f"{ADDITIONAL_SELL_ITEMS[item_id]['emoji']} {ADDITIONAL_SELL_ITEMS[item_id]['name']}"
        return f"📦 {item_id.replace('_', ' ').title()}"

    async def _log_market(self, guild: discord.Guild, text: str):
        """Send market audit message to configured logging channel."""
        try:
            log_ch_id = None
            if hasattr(self.bot, "config"):
                log_ch_id = self.bot.config.get(guild.id, "logs.market")
            if not log_ch_id:
                # Check guild_config table directly if needed
                row = await self.bot.db.fetch("SELECT config_json FROM guild_configs WHERE guild_id = ?", guild.id)
                if row and row[0]:
                    import json
                    cfg = json.loads(row[0])
                    log_ch_id = cfg.get("logs", {}).get("market")

            if log_ch_id:
                ch = guild.get_channel(int(log_ch_id))
                if ch and isinstance(ch, discord.TextChannel):
                    embed = discord.Embed(
                        title="🏛️ Registro de Mercado",
                        description=text,
                        color=discord.Color.gold(),
                        timestamp=datetime.datetime.now(timezone.utc),
                    )
                    await ch.send(embed=embed)
        except Exception as e:
            logger.debug(f"Could not log market transaction: {e}")

    # =========================================================================
    # Slash / Hybrid Group: /mercado
    # =========================================================================

    @commands.hybrid_group(name="mercado", description="🏛️ Mercado de compra y venta de objetos entre usuarios.")
    async def mercado(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            await self.mercado_ver(ctx)

    # -------------------------------------------------------------------------
    # 1. /mercado ver
    # -------------------------------------------------------------------------
    @mercado.command(name="ver", description="Ver anuncios y listados activos en el mercado.")
    async def mercado_ver(self, ctx: commands.Context):
        gid = ctx.guild.id
        rows = await self.bot.db.fetch_all(
            """SELECT id, seller_id, item_id, qty, price, created_at
               FROM market_listings WHERE guild_id = ?
               ORDER BY created_at DESC LIMIT 25""",
            gid
        )

        embed = discord.Embed(
            title="🏛️ Mercado de Usuarios · Dabot",
            color=discord.Color.gold(),
            timestamp=datetime.datetime.now(timezone.utc),
        )

        if not rows:
            embed.description = "El mercado está vacío actualmente.\nPon un objeto a la venta con `/mercado vender <item> <precio>`."
            embed.set_footer(text="Comisión de venta: 5% · Máx 6 anuncios por usuario")
            await ctx.send(embed=embed)
            return

        lines = []
        for r in rows:
            l_id, seller_id, item_id, qty, price, created_at = r
            item_display = self._get_item_name(item_id)
            lines.append(
                f"**#{l_id}** • {qty}× **{item_display}** — **{price:,} 🪙** · Vendedor: <@{seller_id}>"
            )

        embed.description = "\n".join(lines)[:4000]
        embed.set_footer(text="Compre un anuncio con /mercado comprar <id> · Comisión de venta: 5%")
        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # 2. /mercado vender
    # -------------------------------------------------------------------------
    @mercado.command(name="vender", description="Poner un objeto de tu inventario a la venta en el mercado.")
    @app_commands.describe(
        item="Objeto de tu inventario a vender",
        precio="Precio total en monedas (10 a 1.000.000)",
        cantidad="Cantidad de unidades (por defecto 1)",
    )
    async def mercado_vender(self, ctx: commands.Context, item: str, precio: int, cantidad: int = 1):
        gid = ctx.guild.id
        uid = ctx.author.id

        if precio < MIN_PRICE or precio > MAX_PRICE:
            await ctx.send(f"❌ El precio debe estar entre {MIN_PRICE:,} 🪙 y {MAX_PRICE:,} 🪙.", ephemeral=True)
            return

        if cantidad < 1:
            await ctx.send("❌ La cantidad debe ser al menos 1 unidad.", ephemeral=True)
            return

        clean_item = item.strip().lower()
        if is_unsellable_item(gid, clean_item):
            await ctx.send("❌ Los roles exclusivos y artículos especiales no se pueden vender en el mercado.", ephemeral=True)
            return

        # Check max active listings
        row = await self.bot.db.fetch(
            "SELECT COUNT(*) FROM market_listings WHERE guild_id = ? AND seller_id = ?", gid, uid
        )
        active_count = row[0] if row else 0
        if active_count >= MAX_LISTINGS:
            await ctx.send(f"❌ Ya tienes el máximo de **{MAX_LISTINGS} anuncios activos** a la vez. Cancela alguno para publicar más.", ephemeral=True)
            return

        # Verify inventory
        inv = await self.eco.get_inventory(gid, uid)
        owned = inv.get(clean_item, 0)
        if owned < cantidad:
            await ctx.send(f"❌ No tienes suficientes unidades de **{clean_item}** (tienes ×{owned}, intentas vender ×{cantidad}).", ephemeral=True)
            return

        # Atomically take item from inventory
        await self.eco.take_item(gid, uid, clean_item, count=cantidad)

        # Insert listing
        now_ms = int(datetime.datetime.now(timezone.utc).timestamp() * 1000)
        cursor = await self.bot.db.execute(
            """INSERT INTO market_listings (guild_id, seller_id, item_id, qty, price, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            gid, uid, clean_item, cantidad, precio, now_ms
        )
        listing_id = cursor if isinstance(cursor, int) else None
        if not listing_id:
            # Query last inserted id
            id_row = await self.bot.db.fetch(
                "SELECT id FROM market_listings WHERE guild_id = ? AND seller_id = ? ORDER BY id DESC LIMIT 1",
                gid, uid
            )
            listing_id = id_row[0] if id_row else "?"

        item_display = self._get_item_name(clean_item)
        embed = discord.Embed(
            title="📤 Objeto Publicado en el Mercado",
            description=(
                f"Has puesto a la venta el anuncio **#{listing_id}**.\n\n"
                f"📦 **Artículo:** {cantidad}× {item_display}\n"
                f"💰 **Precio total:** **{precio:,} 🪙**\n"
                f"ℹ️ *Se aplicará una comisión del 5% al concretarse la venta.*"
            ),
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed)
        await self._log_market(
            ctx.guild,
            f"📤 <@{uid}> publicó el anuncio **#{listing_id}**: {cantidad}× **{item_display}** por **{precio:,} 🪙**."
        )

    @mercado_vender.autocomplete("item")
    async def mercado_vender_autocomplete(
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
            name = self._get_item_name(item_id)
            label = f"{name} (tienes ×{count})"[:100]
            if not q or q in label.lower() or q in item_id.lower():
                options.append(app_commands.Choice(name=label, value=item_id))

        return options[:25]

    # -------------------------------------------------------------------------
    # 3. /mercado comprar
    # -------------------------------------------------------------------------
    @mercado.command(name="comprar", description="Comprar un anuncio del mercado por su ID.")
    @app_commands.describe(id="Número identificador del anuncio (#ID)")
    async def mercado_comprar(self, ctx: commands.Context, id: int):
        gid = ctx.guild.id
        buyer_id = ctx.author.id

        row = await self.bot.db.fetch(
            "SELECT id, seller_id, item_id, qty, price FROM market_listings WHERE id = ? AND guild_id = ?",
            id, gid
        )
        if not row:
            await ctx.send(f"❌ El anuncio **#{id}** no existe o ya fue adquirido.", ephemeral=True)
            return

        listing_id, seller_id, item_id, qty, price = row

        if seller_id == buyer_id:
            await ctx.send("❌ No puedes comprar tu propio anuncio. Usa `/mercado cancelar <id>` para retirarlo.", ephemeral=True)
            return

        # Check holding cap for security items
        is_security = item_id in ("candado", "vpn")
        is_exempt = str(buyer_id) == EXEMPT_USER_ID

        buyer_inv = await self.eco.get_inventory(gid, buyer_id)
        if is_security and not is_exempt:
            current_holding = buyer_inv.get(item_id, 0)
            if current_holding + qty > MAX_SECURITY_HOLDING:
                await ctx.send(
                    f"❌ Límite de posesión alcanzado. No puedes almacenar más de {MAX_SECURITY_HOLDING} unidades de {item_id} (tienes {current_holding}).",
                    ephemeral=True,
                )
                return

        # Check buyer funds
        bal = await self.eco.get_balance(gid, buyer_id)
        total_funds = bal["wallet"] + bal["bank"]
        if total_funds < price:
            await ctx.send(
                f"❌ Fondos insuficientes. Cuesta **{price:,} 🪙** y tienes **{total_funds:,} 🪙** (Cartera: {bal['wallet']:,} | Banco: {bal['bank']:,}).",
                ephemeral=True,
            )
            return

        # Deduct funds from buyer
        cash_deduct = min(bal["wallet"], price)
        bank_deduct = price - cash_deduct
        await self.eco.modify_balance(
            gid, buyer_id, cash_delta=-cash_deduct, bank_delta=-bank_deduct, source=f"market_buy:#{listing_id}"
        )

        # Give items to buyer
        await self.eco.give_item(gid, buyer_id, item_id, count=qty)

        # Calculate 5% fee and credit seller wallet
        fee = math.floor(price * FEE_PERCENT)
        net_to_seller = price - fee
        await self.eco.modify_balance(
            gid, seller_id, cash_delta=net_to_seller, source=f"market_sold:#{listing_id}"
        )

        # Delete listing
        await self.bot.db.execute("DELETE FROM market_listings WHERE id = ?", listing_id)

        item_display = self._get_item_name(item_id)
        embed = discord.Embed(
            title="📥 Compra en Mercado Completada",
            description=(
                f"Has comprado **{qty}× {item_display}** del anuncio **#{listing_id}**.\n\n"
                f"💰 **Precio pagado:** **{price:,} 🪙**\n"
                f"🏛️ **Comisión retenida (5%):** **{fee:,} 🪙**\n"
                f"👤 **Vendedor:** <@{seller_id}> (recibió **{net_to_seller:,} 🪙**)"
            ),
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed)
        await self._log_market(
            ctx.guild,
            f"📥 <@{buyer_id}> compró **#{listing_id}** ({qty}× **{item_display}**) a <@{seller_id}> por **{price:,} 🪙** (Comisión: {fee:,} 🪙)."
        )

    # -------------------------------------------------------------------------
    # 4. /mercado cancelar
    # -------------------------------------------------------------------------
    @mercado.command(name="cancelar", description="Retirar un anuncio que hayas publicado en el mercado.")
    @app_commands.describe(id="Número identificador del anuncio (#ID)")
    async def mercado_cancelar(self, ctx: commands.Context, id: int):
        gid = ctx.guild.id
        uid = ctx.author.id

        row = await self.bot.db.fetch(
            "SELECT id, seller_id, item_id, qty, price FROM market_listings WHERE id = ? AND guild_id = ?",
            id, gid
        )
        if not row:
            await ctx.send(f"❌ El anuncio **#{id}** no existe o ya no está disponible.", ephemeral=True)
            return

        listing_id, seller_id, item_id, qty, price = row

        is_staff = ctx.author.guild_permissions.manage_guild or ctx.author.guild_permissions.administrator
        if seller_id != uid and not is_staff:
            await ctx.send("❌ Este anuncio no te pertenece.", ephemeral=True)
            return

        # Restore items to seller inventory
        await self.eco.give_item(gid, seller_id, item_id, count=qty)

        # Delete listing
        await self.bot.db.execute("DELETE FROM market_listings WHERE id = ?", listing_id)

        item_display = self._get_item_name(item_id)
        embed = discord.Embed(
            title="🚫 Anuncio Cancelado",
            description=(
                f"El anuncio **#{listing_id}** ha sido retirado del mercado.\n"
                f"Se han devuelto **{qty}× {item_display}** al inventario de <@{seller_id}>."
            ),
            color=discord.Color.orange(),
        )
        await ctx.send(embed=embed)
        await self._log_market(
            ctx.guild,
            f"🚫 Anuncio **#{listing_id}** ({qty}× **{item_display}**) cancelado por <@{uid}>. Ítems devueltos."
        )

    # -------------------------------------------------------------------------
    # 5. /mercado logs (Staff)
    # -------------------------------------------------------------------------
    @mercado.command(name="logs", description="Staff: Configurar canal de registro de transacciones del mercado.")
    @commands.has_permissions(manage_guild=True)
    @app_commands.describe(canal="Canal de texto para auditoría de mercado")
    async def mercado_logs(self, ctx: commands.Context, canal: discord.TextChannel):
        gid = ctx.guild.id
        if hasattr(self.bot, "config"):
            self.bot.config.set(gid, "logs.market", str(canal.id))

        # Also persist into guild_configs table
        row = await self.bot.db.fetch("SELECT config_json FROM guild_configs WHERE guild_id = ?", gid)
        import json
        cfg = json.loads(row[0]) if row and row[0] else {}
        if "logs" not in cfg:
            cfg["logs"] = {}
        cfg["logs"]["market"] = str(canal.id)
        await self.bot.db.execute(
            """INSERT INTO guild_configs (guild_id, config_json) VALUES (?, ?)
               ON CONFLICT(guild_id) DO UPDATE SET config_json = excluded.config_json""",
            gid, json.dumps(cfg)
        )

        embed = discord.Embed(
            title="⚙️ Canal de Logs de Mercado Configurado",
            description=f"Las publicaciones y compras del mercado se registrarán en {canal.mention}.",
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Mercado(bot))
