"""
cogs/subasta.py - Sistema de subastas comunitarias de objetos con anti-snipe y depósito en garantía.
Paridad completa con /opt/nexo/src/commands/economy/subasta.ts y /opt/nexo/src/modules/economy/auctions.ts
"""

from __future__ import annotations

import math
import time
import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from utils.economy_db import EconomyDB
from utils.economy.cog_guards import EconomyCogMixin

logger = logging.getLogger("Dabot.Subasta")

COLOR_PRIMARY = 0x5865F2
COLOR_SUCCESS = 0x57F287
COLOR_DANGER = 0xED4245
COLOR_DARK = 0x2C2F33


def fmt_num(amount: int) -> str:
    """Formatea números al estilo es-ES con separador de miles."""
    return f"{amount:,}".replace(",", ".") + " 🪙"


def format_duration(ms: int) -> str:
    """Convierte milisegundos a una cadena legible (ej: '2h 15m' o '45s')."""
    seconds = max(0, ms // 1000)
    if seconds >= 3600:
        h = seconds // 3600
        m = (seconds % 3600) // 60
        return f"{h}h {m}m"
    if seconds >= 60:
        m = seconds // 60
        s = seconds % 60
        return f"{m}m {s}s"
    return f"{seconds}s"


class Subasta(EconomyCogMixin, commands.Cog):
    """Cog para subastas públicas de objetos comunitarios."""

    economy_module_label = "subastas"

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.eco = EconomyDB(bot.db)
        self.auction_tick_task.start()

    def cog_unload(self):
        self.auction_tick_task.cancel()

    async def get_auction(self, auction_id: int) -> Optional[dict]:
        """Recupera la fila de una subasta por su ID."""
        row = await self.bot.db.fetch("SELECT * FROM auctions WHERE id = ?", auction_id)
        if not row:
            return None
        return {
            "id": row[0],
            "guild_id": str(row[1]),
            "seller_id": str(row[2]),
            "seller_tag": row[3],
            "item_id": row[4],
            "item_name": row[5],
            "quantity": row[6],
            "starting_bid": row[7],
            "current_bid": row[8],
            "highest_bidder_id": str(row[9]) if row[9] else None,
            "highest_bidder_tag": row[10],
            "channel_id": str(row[11]) if row[11] else None,
            "message_id": str(row[12]) if row[12] else None,
            "ends_at": row[13],
            "closed": bool(row[14]),
            "created_at": row[15],
        }

    async def list_active_auctions(self, guild_id: str | int) -> list[dict]:
        """Lista todas las subastas activas de un servidor ordenadas por tiempo restante."""
        gid = str(guild_id)
        now_ms = int(time.time() * 1000)
        rows = await self.bot.db.fetch_all(
            """SELECT id, guild_id, seller_id, seller_tag, item_id, item_name, quantity,
                      starting_bid, current_bid, highest_bidder_id, highest_bidder_tag,
                      channel_id, message_id, ends_at, closed, created_at
               FROM auctions
               WHERE guild_id = ? AND closed = 0 AND ends_at > ?
               ORDER BY ends_at ASC""",
            gid,
            now_ms,
        )
        auctions = []
        for r in rows:
            auctions.append({
                "id": r[0],
                "guild_id": str(r[1]),
                "seller_id": str(r[2]),
                "seller_tag": r[3],
                "item_id": r[4],
                "item_name": r[5],
                "quantity": r[6],
                "starting_bid": r[7],
                "current_bid": r[8],
                "highest_bidder_id": str(r[9]) if r[9] else None,
                "highest_bidder_tag": r[10],
                "channel_id": str(r[11]) if r[11] else None,
                "message_id": str(r[12]) if r[12] else None,
                "ends_at": r[13],
                "closed": bool(r[14]),
                "created_at": r[15],
            })
        return auctions

    @commands.hybrid_group(
        name="subasta",
        description="Sistema de subastas comunitarias de objetos",
    )
    async def subasta_group(self, ctx: commands.Context):
        """Comando base: consulta subastas activas."""
        await self.ver(ctx)

    @subasta_group.command(
        name="ver",
        description="Ver subastas activas o los detalles de una subasta",
    )
    @app_commands.describe(id="ID de la subasta a consultar")
    async def ver(self, ctx: commands.Context, id: Optional[int] = None):
        """Consulta subastas activas o inspecciona una subasta concreta."""
        if not ctx.guild:
            await ctx.send("Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        gid = str(ctx.guild.id)
        now_ms = int(time.time() * 1000)

        if id is not None:
            auc = await self.get_auction(id)
            if not auc or auc["guild_id"] != gid:
                embed = discord.Embed(
                    title="No encontrada",
                    description="Esa subasta no existe en este servidor.",
                    color=COLOR_DANGER,
                )
                await ctx.send(embed=embed, ephemeral=True)
                return

            left = max(0, auc["ends_at"] - now_ms)
            is_closed = auc["closed"] or left <= 0
            embed = discord.Embed(
                title=f"🔨 Subasta #{auc['id']} · {auc['item_name']}",
                description=f"Lote de **{auc['quantity']}× {auc['item_name']}** subastado por <@{auc['seller_id']}>.",
                color=COLOR_DARK if is_closed else COLOR_PRIMARY,
            )
            embed.add_field(name="Puja actual", value=fmt_num(auc["current_bid"]), inline=True)
            embed.add_field(name="Salida", value=fmt_num(auc["starting_bid"]), inline=True)
            bidder_val = f"<@{auc['highest_bidder_id']}>" if auc["highest_bidder_id"] else "*Sin pujas aún*"
            embed.add_field(name="Mayor postor", value=bidder_val, inline=True)
            status_val = "🔴 Cerrada" if is_closed else f"🟢 Activa (cierra en **{format_duration(left)}**)"
            embed.add_field(name="Estado", value=status_val, inline=True)
            embed.add_field(name="Cierre", value=f"<t:{auc['ends_at'] // 1000}:R>", inline=True)
            embed.set_footer(text=f"Usa /subasta pujar id:{auc['id']} para superar la puja")
            await ctx.send(embed=embed)
            return

        # Listar subastas activas
        active = await self.list_active_auctions(gid)
        if not active:
            embed = discord.Embed(
                title="Subastas de Nexo",
                description="No hay subastas activas en este momento.\nCrea una con `/subasta crear`.",
                color=COLOR_PRIMARY,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        embed = discord.Embed(
            title="🔨 Subastas activas",
            description="Lotes actualmente disponibles. Puedes pujar usando `/subasta pujar id:<número>`.",
            color=COLOR_PRIMARY,
        )
        for a in active[:10]:
            left = max(0, a["ends_at"] - now_ms)
            bidder = f"<@{a['highest_bidder_id']}>" if a["highest_bidder_id"] else "Nadie"
            field_name = f"#{a['id']} — {a['quantity']}× {a['item_name']}"
            field_val = (
                f"Puja actual: **{fmt_num(a['current_bid'])}** ({bidder})\n"
                f"Cierra en: **{format_duration(left)}** · Vende: <@{a['seller_id']}>"
            )
            embed.add_field(name=field_name, value=field_val, inline=False)

        await ctx.send(embed=embed)

    @subasta_group.command(
        name="crear",
        description="Poner un objeto de tu inventario en subasta pública",
    )
    @app_commands.describe(
        item="ID del objeto a subastar",
        precio_salida="Puja inicial (mínimo 10)",
        horas="Duración en horas (1 a 72)",
        cantidad="Unidades del objeto (por defecto 1)",
    )
    async def crear(
        self,
        ctx: commands.Context,
        item: str,
        precio_salida: int,
        horas: int,
        cantidad: Optional[int] = 1,
    ):
        """Crea una nueva subasta reteniendo el objeto en garantía."""
        if not ctx.guild:
            await ctx.send("Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        gid, uid = str(ctx.guild.id), str(ctx.author.id)
        qty = max(1, cantidad or 1)
        start_bid = max(10, precio_salida)
        duration_hours = min(72, max(1, horas))

        inv = await self.eco.get_inventory(gid, uid)
        owned_qty = inv.get(item, 0)
        if owned_qty < qty:
            embed = discord.Embed(
                title="❌ Error",
                description=f"No tienes suficientes unidades de `{item}` en tu inventario (tienes {owned_qty}).",
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        # Deducir el objeto del inventario en custodia
        await self.eco.take_item(gid, uid, item, qty)

        now_ms = int(time.time() * 1000)
        ends_at = now_ms + duration_hours * 3600 * 1000
        item_name = item.replace("_", " ").title()

        await self.bot.db.execute(
            """INSERT INTO auctions
               (guild_id, seller_id, seller_tag, item_id, item_name, quantity,
                starting_bid, current_bid, channel_id, ends_at, closed, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)""",
            gid,
            uid,
            str(ctx.author),
            item,
            item_name,
            qty,
            start_bid,
            start_bid,
            str(ctx.channel.id) if ctx.channel else None,
            ends_at,
            now_ms,
        )

        last_row = await self.bot.db.fetch(
            "SELECT id FROM auctions WHERE guild_id = ? AND seller_id = ? ORDER BY id DESC LIMIT 1",
            gid,
            uid,
        )
        auc_id = last_row[0] if last_row else "?"

        embed = discord.Embed(
            title="¡Nueva subasta abierta!",
            description=f"Se ha puesto a subasta **{qty}× {item_name}**.",
            color=COLOR_SUCCESS,
        )
        embed.add_field(name="ID de Subasta", value=f"#{auc_id}", inline=True)
        embed.add_field(name="Puja inicial", value=fmt_num(start_bid), inline=True)
        embed.add_field(
            name="Duración",
            value=f"{duration_hours}h (finaliza <t:{ends_at // 1000}:R>)",
            inline=True,
        )
        embed.set_footer(text=f"Para pujar usa: /subasta pujar id:{auc_id} cantidad:<valor>")
        await ctx.send(embed=embed)

    @crear.autocomplete("item")
    async def crear_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        if not interaction.guild:
            return []
        inv = await self.eco.get_inventory(interaction.guild.id, interaction.user.id)
        query = current.lower().strip()
        choices = []
        for item_id, count in inv.items():
            if count > 0 and (not query or query in item_id.lower()):
                choices.append(app_commands.Choice(name=f"{item_id} (x{count})", value=item_id))
        return choices[:25]

    @subasta_group.command(
        name="pujar",
        description="Pujar por un lote en subasta",
    )
    @app_commands.describe(
        id="ID de la subasta",
        cantidad="Cantidad a pujar en nexocoins",
    )
    async def pujar(self, ctx: commands.Context, id: int, cantidad: int):
        """Puja por un lote, reembolsando al postor anterior y extendiendo por anti-snipe si es necesario."""
        if not ctx.guild:
            await ctx.send("Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        gid, uid = str(ctx.guild.id), str(ctx.author.id)
        now_ms = int(time.time() * 1000)

        auc = await self.get_auction(id)
        if not auc or auc["guild_id"] != gid:
            embed = discord.Embed(
                title="Puja rechazada",
                description="La subasta especificada no existe.",
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        if auc["closed"] or auc["ends_at"] <= now_ms:
            embed = discord.Embed(
                title="Puja rechazada",
                description="Esta subasta ya ha finalizado o ha sido cerrada.",
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        if auc["seller_id"] == uid:
            embed = discord.Embed(
                title="Puja rechazada",
                description="No puedes pujar en tu propia subasta.",
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        if auc["highest_bidder_id"] == uid:
            embed = discord.Embed(
                title="Puja rechazada",
                description="Ya eres el mayor postor actual de esta subasta.",
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        # Calcular puja mínima requerida
        if auc["highest_bidder_id"]:
            min_required = max(auc["current_bid"] + 20, int(math.ceil(auc["current_bid"] * 1.05)))
        else:
            min_required = auc["starting_bid"]

        if cantidad < min_required:
            embed = discord.Embed(
                title="Puja rechazada",
                description=f"La puja mínima actual para esta subasta es de **{fmt_num(min_required)}**.",
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        # Comprobar balance del nuevo postor
        balance = await self.eco.get_balance(gid, uid)
        if balance["wallet"] < cantidad:
            embed = discord.Embed(
                title="Puja rechazada",
                description=(
                    f"No tienes suficientes nexocoins en cartera. "
                    f"Necesitas **{fmt_num(cantidad)}** y tienes **{fmt_num(balance['wallet'])}**."
                ),
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        # 1. Reembolsar al postor anterior si existía
        if auc["highest_bidder_id"]:
            await self.eco.modify_balance(
                guild_id=gid,
                user_id=auc["highest_bidder_id"],
                cash_delta=auc["current_bid"],
                source="auction_outbid_refund",
            )

        # 2. Cobrar al nuevo postor
        await self.eco.modify_balance(
            guild_id=gid,
            user_id=uid,
            cash_delta=-cantidad,
            source="auction_bid",
        )

        # 3. Anti-snipe: si quedan menos de 120 segundos, extender a 120 segundos
        new_ends_at = auc["ends_at"]
        if auc["ends_at"] - now_ms < 120_000:
            new_ends_at = now_ms + 120_000

        await self.bot.db.execute(
            """UPDATE auctions
               SET current_bid = ?, highest_bidder_id = ?, highest_bidder_tag = ?, ends_at = ?
               WHERE id = ?""",
            cantidad,
            uid,
            str(ctx.author),
            new_ends_at,
            auc["id"],
        )

        embed = discord.Embed(
            title="¡Puja aceptada!",
            description=f"Has tomado la delantera en la subasta **#{auc['id']}** (**{auc['item_name']}**).",
            color=COLOR_SUCCESS,
        )
        embed.add_field(name="Tu puja", value=fmt_num(cantidad), inline=True)
        embed.add_field(name="Finaliza", value=f"<t:{new_ends_at // 1000}:R>", inline=True)
        await ctx.send(embed=embed)

    @subasta_group.command(
        name="cancelar",
        description="Cancelar una subasta sin pujas (o por moderación)",
    )
    @app_commands.describe(id="ID de la subasta a cancelar")
    async def cancelar(self, ctx: commands.Context, id: int):
        """Cancela una subasta devolviendo el objeto retenido y reembolsando si es moderación."""
        if not ctx.guild:
            await ctx.send("Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        gid, uid = str(ctx.guild.id), str(ctx.author.id)
        auc = await self.get_auction(id)
        if not auc or auc["guild_id"] != gid:
            embed = discord.Embed(
                title="No encontrada",
                description="Subasta no encontrada.",
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        if auc["closed"]:
            embed = discord.Embed(
                title="Error",
                description="La subasta ya está cerrada.",
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        is_staff = ctx.author.guild_permissions.manage_guild or ctx.author.guild_permissions.administrator
        if not is_staff and auc["seller_id"] != uid:
            embed = discord.Embed(
                title="Error",
                description="Solo el creador de la subasta o el Staff pueden cancelarla.",
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        if auc["highest_bidder_id"] and not is_staff:
            embed = discord.Embed(
                title="Error",
                description="No puedes cancelar una subasta que ya tiene pujas activas de otros usuarios.",
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        # Si hay postor y cancela staff: reembolsar dinero
        if auc["highest_bidder_id"]:
            await self.eco.modify_balance(
                guild_id=gid,
                user_id=auc["highest_bidder_id"],
                cash_delta=auc["current_bid"],
                source="auction_cancel_refund",
            )

        # Devolver el objeto retenido al vendedor
        await self.eco.give_item(gid, auc["seller_id"], auc["item_id"], auc["quantity"])

        await self.bot.db.execute("UPDATE auctions SET closed = 1 WHERE id = ?", auc["id"])

        embed = discord.Embed(
            title="Subasta cancelada",
            description=f"La subasta #{id} ha sido cerrada y el lote devuelto a su dueño.",
            color=COLOR_SUCCESS,
        )
        await ctx.send(embed=embed)

    @tasks.loop(seconds=30)
    async def auction_tick_task(self):
        """Liquidación periódica automática de subastas finalizadas."""
        if self.bot.is_closed():
            return
        now_ms = int(time.time() * 1000)
        try:
            expired_rows = await self.bot.db.fetch_all(
                "SELECT id FROM auctions WHERE closed = 0 AND ends_at <= ?",
                now_ms,
            )
            if not expired_rows:
                return

            for (auc_id,) in expired_rows:
                auc = await self.get_auction(auc_id)
                if not auc or auc["closed"]:
                    continue

                # Marcar cerrada atómicamente
                await self.bot.db.execute(
                    "UPDATE auctions SET closed = 1 WHERE id = ? AND closed = 0",
                    auc_id,
                )

                gid = auc["guild_id"]
                guild = self.bot.get_guild(int(gid))

                if auc["highest_bidder_id"]:
                    # Entregar objeto al ganador
                    await self.eco.give_item(
                        gid,
                        auc["highest_bidder_id"],
                        auc["item_id"],
                        auc["quantity"],
                    )
                    # Cobrar comisión de la casa (2%) y abonar al vendedor
                    fee = math.floor(auc["current_bid"] * 0.02)
                    seller_payout = auc["current_bid"] - fee
                    await self.eco.modify_balance(
                        guild_id=gid,
                        user_id=auc["seller_id"],
                        cash_delta=seller_payout,
                        source="auction_settlement_payout",
                    )
                    msg = (
                        f"🔨 **¡Subasta finalizada!**\n"
                        f"El lote **{auc['quantity']}× {auc['item_name']}** ha sido ganado por "
                        f"<@{auc['highest_bidder_id']}> por **{fmt_num(auc['current_bid'])}**."
                    )
                else:
                    # Sin pujas: devolver objeto al vendedor
                    await self.eco.give_item(
                        gid,
                        auc["seller_id"],
                        auc["item_id"],
                        auc["quantity"],
                    )
                    msg = (
                        f"🔨 **Subasta #{auc['id']} cerrada:** No hubo pujas y el objeto ha sido "
                        f"devuelto a <@{auc['seller_id']}>."
                    )

                logger.info(f"Subasta #{auc_id} liquidada.")

                # Enviar notificación al canal
                if guild and auc["channel_id"]:
                    channel = guild.get_channel(int(auc["channel_id"]))
                    if channel and channel.permissions_for(guild.me).send_messages:
                        try:
                            await channel.send(msg)
                        except Exception:
                            pass

        except Exception as e:
            if not self.bot.is_closed():
                logger.error(f"Error en liquidación de subastas: {e}")

    @auction_tick_task.before_loop
    async def before_auction_tick_task(self):
        try:
            await self.bot.wait_until_ready()
        except RuntimeError:
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(Subasta(bot))
