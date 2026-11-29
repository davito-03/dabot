"""
cogs/tienda.py - Server and Official Item Shop Cog for DaBot.
Provides catalog browsing, category filtering via UI select menus,
purchasing with daily limits, selling with bulk shortcuts, and staff administration.
"""

from __future__ import annotations

import datetime
from datetime import timezone
import logging
import math
import re
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy_db import (
    EconomyDB,
)
from utils.economy.config import get_guild_config

logger = logging.getLogger("Dabot.Tienda")

EXEMPT_USER_ID = "600041740124160011"
MAX_SECURITY_DAILY = 10
MAX_SECURITY_HOLDING = 50

# Canonical catalog of base items
BASE_ITEMS: dict[str, dict] = {
    "candado": {
        "id": "candado",
        "name": "Candado de Seguridad",
        "price": 680,
        "sell_price": 340,
        "emoji": "🔒",
        "category": "herramienta",
        "description": "Bloquea el próximo intento de robo contra tu cartera. (Máx. 10/día · Límite 50 en inventario)",
        "unique": False,
    },
    "vpn": {
        "id": "vpn",
        "name": "VPN Encriptada",
        "price": 1020,
        "sell_price": 510,
        "emoji": "🕵️",
        "category": "herramienta",
        "description": "Bloquea el próximo intento de hackeo contra tu cuenta bancaria. (Máx. 10/día · Límite 50 en inventario)",
        "unique": False,
    },
    "amuleto": {
        "id": "amuleto",
        "name": "Amuleto de la Suerte",
        "price": 1280,
        "sell_price": 640,
        "emoji": "🍀",
        "category": "consumible",
        "description": "Otorga un +12% de ventaja en tu próxima apuesta de casino.",
        "unique": False,
    },
    "ganzua": {
        "id": "ganzua",
        "name": "Ganzúa de Maestro",
        "price": 780,
        "sell_price": 390,
        "emoji": "🗝️",
        "category": "consumible",
        "description": "+18% de probabilidad de éxito al robar a otro usuario (1 uso).",
        "unique": False,
    },
    "kit": {
        "id": "kit",
        "name": "Kit Hacker Avanzado",
        "price": 1200,
        "sell_price": 600,
        "emoji": "💻",
        "category": "consumible",
        "description": "+18% de probabilidad de éxito al hackear bancos (1 uso).",
        "unique": False,
    },
    "cafe": {
        "id": "cafe",
        "name": "Café Caliente Expreso",
        "price": 200,
        "sell_price": 100,
        "emoji": "☕",
        "category": "consumible",
        "description": "Te espabila y te saca del calabozo de inmediato.",
        "unique": False,
    },
    "seguro": {
        "id": "seguro",
        "name": "Seguro Jurídico",
        "price": 950,
        "sell_price": 475,
        "emoji": "📋",
        "category": "consumible",
        "description": "Si tu próximo crimen falla, tus abogados evitan que vayas al calabozo.",
        "unique": False,
    },
    "chicle": {
        "id": "chicle",
        "name": "Chicle Energético",
        "price": 520,
        "sell_price": 260,
        "emoji": "🍬",
        "category": "consumible",
        "description": "Salta el cooldown de /eco work para trabajar inmediatamente.",
        "unique": False,
    },
    "pasta_termica": {
        "id": "pasta_termica",
        "name": "Pasta Térmica Criogénica",
        "price": 360,
        "sell_price": 180,
        "emoji": "❄️",
        "category": "consumible",
        "description": "Refrigera al máximo tu rig minero y activa el Overclock (+25% de velocidad durante 24 horas).",
        "unique": False,
    },
    "c4": {
        "id": "c4",
        "name": "Carga C4 de Demolición",
        "price": 4500,
        "sell_price": 2250,
        "emoji": "💣",
        "category": "consumible",
        "description": "Explosivo plástico de grado militar para la cámara acorazada (+30% de botín en el asalto).",
        "unique": False,
    },
    "inhibidor_emp": {
        "id": "inhibidor_emp",
        "name": "Inhibidor de Frecuencia EMP",
        "price": 5000,
        "sell_price": 2500,
        "emoji": "📟",
        "category": "consumible",
        "description": "Inutiliza cámaras y cortafuegos durante el golpe (+12% probabilidad de éxito en el asalto).",
        "unique": False,
    },
    "taladro_termico": {
        "id": "taladro_termico",
        "name": "Taladro Térmico de Titanio",
        "price": 6500,
        "sell_price": 3250,
        "emoji": "🔥",
        "category": "consumible",
        "description": "Perfora en silencio las cajas de seguridad secretas (+40% botín adicional en asaltos exitosos).",
        "unique": False,
    },
    "furgon_blindado": {
        "id": "furgon_blindado",
        "name": "Furgón Blindado Modificado",
        "price": 7500,
        "sell_price": 3750,
        "emoji": "🚗",
        "category": "consumible",
        "description": "Garantiza un 60% de probabilidad de rescatar a toda la banda si el asalto fracasa.",
        "unique": False,
    },
    "mascara_balistica": {
        "id": "mascara_balistica",
        "name": "Máscara Balística Táctica",
        "price": 3500,
        "sell_price": 1750,
        "emoji": "🎭",
        "category": "herramienta",
        "description": "Oculta tu identidad y mitiga condenas a 3 minutos si eres arrestado.",
        "unique": False,
    },
    "adrenalina": {
        "id": "adrenalina",
        "name": "Inyección de Adrenalina",
        "price": 4000,
        "sell_price": 2000,
        "emoji": "💉",
        "category": "consumible",
        "description": "Si la tirada del asalto falla por poco, concede una segunda oportunidad con +20%.",
        "unique": False,
    },
    "cebo": {
        "id": "cebo",
        "name": "Cebo Estándar",
        "price": 340,
        "sell_price": 170,
        "emoji": "🪱",
        "category": "pesca",
        "description": "+25% de probabilidad de pesca exitosa (1 uso).",
        "unique": False,
    },
    "cebo_dorado": {
        "id": "cebo_dorado",
        "name": "Cebo Dorado Luminiscente",
        "price": 720,
        "sell_price": 360,
        "emoji": "✨",
        "category": "pesca",
        "description": "+60% de éxito en pesca y atrae peces raros o tesoros (1 uso).",
        "unique": False,
    },
    "red_pesca": {
        "id": "red_pesca",
        "name": "Red de Pesca Marina",
        "price": 1020,
        "sell_price": 510,
        "emoji": "🕸️",
        "category": "pesca",
        "description": "Permite atrapar entre 2 y 4 capturas en una sola salida de pesca (1 uso).",
        "unique": False,
    },
    "cana_carbono": {
        "id": "cana_carbono",
        "name": "Caña de Carbono",
        "price": 2700,
        "sell_price": 1350,
        "emoji": "🎋",
        "category": "pesca",
        "description": "Caña profesional resistente. Aumenta permanentemente la calidad de tus capturas.",
        "unique": True,
    },
    "cana_legendaria": {
        "id": "cana_legendaria",
        "name": "Caña de Poseidón",
        "price": 7200,
        "sell_price": 3600,
        "emoji": "🌟",
        "category": "pesca",
        "description": "Caña mítica bañada en oro. Desbloquea la posibilidad de pescar criaturas marinas legendarias.",
        "unique": True,
    },
    "rifle": {
        "id": "rifle",
        "name": "Rifle de Caza",
        "price": 1380,
        "sell_price": 690,
        "emoji": "🎯",
        "category": "caza",
        "description": "+25% de probabilidad de caza exitosa (1 uso).",
        "unique": False,
    },
    "senuelo": {
        "id": "senuelo",
        "name": "Señuelo Acústico",
        "price": 420,
        "sell_price": 210,
        "emoji": "🪈",
        "category": "caza",
        "description": "Atrae presas más confiadas. +40% de éxito en la próxima cacería.",
        "unique": False,
    },
    "trampa_osos": {
        "id": "trampa_osos",
        "name": "Trampa de Bosque Reforzada",
        "price": 950,
        "sell_price": 475,
        "emoji": "🪤",
        "category": "caza",
        "description": "Inmoviliza a la presa garantizando una captura segura (1 uso).",
        "unique": False,
    },
    "camuflaje": {
        "id": "camuflaje",
        "name": "Traje Ghillie de Camuflaje",
        "price": 2050,
        "sell_price": 1025,
        "emoji": "🌿",
        "category": "caza",
        "description": "Permite acercarte a bestias legendarias sin ser detectado.",
        "unique": True,
    },
    "corona": {
        "id": "corona",
        "name": "Corona Imperial",
        "price": 10000000,
        "sell_price": 5000000,
        "emoji": "👑",
        "category": "cosmetico",
        "description": "Distintivo cosmético permanente y trofeo legendario de riqueza absoluta.",
        "unique": True,
    },
}

# Fish, hunt prey, and collection items for selling
ADDITIONAL_SELL_ITEMS: dict[str, dict] = {
    # Fish catches
    "pez_sardina": {"name": "Sardina Plateada", "sell_price": 60, "emoji": "🐟", "category": "pesca"},
    "pez_trucha": {"name": "Trucha de Río", "sell_price": 140, "emoji": "🐟", "category": "pesca"},
    "pez_salmon": {"name": "Salmón Real", "sell_price": 320, "emoji": "🍣", "category": "pesca"},
    "pez_globo": {"name": "Pez Globo Venenoso", "sell_price": 650, "emoji": "🐡", "category": "pesca"},
    "pez_pulpo": {"name": "Pulpo Abisal", "sell_price": 1200, "emoji": "🐙", "category": "pesca"},
    "pez_tiburon": {"name": "Tiburón Blanco", "sell_price": 3200, "emoji": "🦈", "category": "pesca"},
    "pez_calamar_gigante": {"name": "Calamar Colosal", "sell_price": 7500, "emoji": "🦑", "category": "pesca"},
    "objeto_bota": {"name": "Bota Vieja Enlodada", "sell_price": 15, "emoji": "👢", "category": "pesca"},
    "objeto_perla": {"name": "Perla Negra Marina", "sell_price": 2500, "emoji": "🦪", "category": "pesca"},
    "objeto_cofre_mar": {"name": "Cofre Hundido del Naufragio", "sell_price": 8000, "emoji": "💎", "category": "pesca"},
    # Hunt preys
    "presa_conejo": {"name": "Conejo Silvestre", "sell_price": 80, "emoji": "🐇", "category": "caza"},
    "presa_pato": {"name": "Pato Real", "sell_price": 160, "emoji": "🦆", "category": "caza"},
    "presa_zorro": {"name": "Zorro Rojo", "sell_price": 350, "emoji": "🦊", "category": "caza"},
    "presa_ciervo": {"name": "Ciervo de Montaña", "sell_price": 800, "emoji": "🦌", "category": "caza"},
    "presa_jabali": {"name": "Jabalí Colmilludo", "sell_price": 1400, "emoji": "🐗", "category": "caza"},
    "presa_oso": {"name": "Oso Pardo Feroz", "sell_price": 3600, "emoji": "🐻", "category": "caza"},
    "presa_lobo": {"name": "Lobo Alfa del Norte", "sell_price": 4200, "emoji": "🐺", "category": "caza"},
    "presa_fenix": {"name": "Ave Fénix Legendaria", "sell_price": 12000, "emoji": "🪶", "category": "caza"},
}

SHOP_CATEGORIES = [
    {"id": "todas", "label": "Catálogo Completo", "emoji": "🛒", "desc": "Todos los artículos disponibles en Dabot"},
    {"id": "herramienta", "label": "Herramientas & Seguridad", "emoji": "🔧", "desc": "Candados, VPNs y utilidades de protección"},
    {"id": "consumible", "label": "Consumibles & Pociones", "emoji": "🧪", "desc": "Amuletos, ganzúas, cafés y potenciadores"},
    {"id": "pesca", "label": "Equipo de Pesca", "emoji": "🎣", "desc": "Cañas, cebos dorados y redes marinas"},
    {"id": "caza", "label": "Equipo de Caza", "emoji": "🏹", "desc": "Rifles, miras, camuflajes y trampas"},
    {"id": "coleccion", "label": "Joyería & Coleccionables", "emoji": "💎", "desc": "Gemas preciosas, reliquias arcanas y mitología"},
    {"id": "cosmetico", "label": "Cosméticos & Roles", "emoji": "👑", "desc": "Coronas y roles exclusivos de servidor"},
]


def is_unsellable_item(guild_id: int | str, item_id: str) -> bool:
    """Check if an item is strictly unsellable (e.g. exclusive role)."""
    if not item_id:
        return True
    lower = item_id.lower()
    if (
        lower in ("multimillonario", "ludopata-enfermo", "flexeo-de-los-10-millones")
        or "millonario" in lower
        or "multimillonario" in lower
    ):
        return True
    return False


class ShopCategorySelect(discord.ui.Select):
    def __init__(self, cog: Tienda, guild_id: int, current_cat: str = "todas"):
        self.cog = cog
        self.guild_id = guild_id
        options = [
            discord.SelectOption(
                label=cat["label"],
                value=cat["id"],
                emoji=cat["emoji"],
                description=cat["desc"],
                default=(cat["id"] == current_cat),
            )
            for cat in SHOP_CATEGORIES
        ]
        super().__init__(
            placeholder="Filtrar catálogo por sección...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="shop:category",
        )

    async def callback(self, interaction: discord.Interaction):
        cat = self.values[0]
        embed = await self.cog.build_shop_embed(self.guild_id, cat)
        view = ShopView(self.cog, self.guild_id, cat)
        await interaction.response.edit_message(embed=embed, view=view)


class ShopView(discord.ui.View):
    def __init__(self, cog: Tienda, guild_id: int, current_cat: str = "todas"):
        super().__init__(timeout=300)
        self.add_item(ShopCategorySelect(cog, guild_id, current_cat))


class Tienda(commands.Cog):
    """Server Shop, Items, Roles, and Marketplace Commerce."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.eco = EconomyDB(bot.db)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not interaction.guild_id:
            return True
        gid = str(interaction.guild_id)
        cfg = get_guild_config(guild_id=gid)
        if not cfg.enabled:
            embed = discord.Embed(
                title="🔴 Sistema de Tienda Desactivado",
                description=(
                    "El sistema de **economía y tienda** está desactivado en este servidor.\n\n"
                    "⭐ Un administrador puede activarlo usando `/eco config activado:True` "
                    "o desde el panel de control web en **[dabot.davito.es](https://dabot.davito.es)**."
                ),
                color=discord.Color.red()
            )
            embed.set_footer(text="Dabot Economía • dabot.davito.es")
            if not interaction.response.is_done():
                await interaction.response.send_message(embed=embed, ephemeral=True)
            return False
        return True

    async def get_shop_items(self, guild_id: int | str, include_hidden: bool = False) -> list[dict]:
        """Fetch unified shop catalog combining base items, overrides, and custom items."""
        gid = int(guild_id)
        # Fetch overrides
        rows = await self.bot.db.fetch_all(
            "SELECT item_id, price, hidden FROM shop_overrides WHERE guild_id = ?", gid
        )
        overrides = {r[0]: {"price": r[1], "hidden": bool(r[2])} for r in rows}

        catalog = []
        for item_id, base in BASE_ITEMS.items():
            ov = overrides.get(item_id)
            if ov and ov["hidden"] and not include_hidden:
                continue
            price = ov["price"] if (ov and ov["price"] is not None) else base["price"]
            catalog.append({
                "id": base["id"],
                "name": base["name"],
                "price": price,
                "sell_price": base.get("sell_price", math.floor(price * 0.5)),
                "emoji": base["emoji"],
                "category": base["category"],
                "description": base["description"],
                "type": "item" if base["category"] != "cosmetico" else "cosmetic",
                "role_id": None,
                "unique": base.get("unique", False),
                "custom": False,
            })

        # Fetch custom items from shop_items
        custom_rows = await self.bot.db.fetch_all(
            """SELECT item_id, name, price, description, type, role_id, unique_own, created_by
               FROM shop_items WHERE guild_id = ? ORDER BY price ASC""",
            gid
        )
        for r in custom_rows:
            catalog.append({
                "id": r[0],
                "name": r[1],
                "price": r[2],
                "sell_price": max(50, math.floor(r[2] * 0.5)),
                "emoji": "👑" if r[4] == "role" else "🏷️",
                "category": "cosmetico" if r[4] == "role" else "herramienta",
                "description": r[3] or "Artículo exclusivo del servidor.",
                "type": r[4],
                "role_id": r[5],
                "unique": bool(r[6]),
                "custom": True,
            })

        return catalog

    async def find_item(self, guild_id: int | str, query: str) -> Optional[dict]:
        """Find an item in the shop catalog by ID or name."""
        q = query.strip().lower()
        items = await self.get_shop_items(guild_id, include_hidden=True)
        for it in items:
            if it["id"].lower() == q or it["name"].lower() == q:
                return it
        return None

    def get_sell_info(self, guild_id: int | str, item_id: str, custom_items: list[dict]) -> dict:
        """Get pricing and category metadata for selling an item."""
        if is_unsellable_item(guild_id, item_id):
            return {
                "id": item_id,
                "name": item_id,
                "emoji": "👑",
                "sell_price": 0,
                "category": "rol",
                "can_sell": False,
            }

        if item_id in BASE_ITEMS:
            b = BASE_ITEMS[item_id]
            return {
                "id": b["id"],
                "name": b["name"],
                "emoji": b["emoji"],
                "sell_price": b["sell_price"],
                "category": b["category"],
                "can_sell": True,
            }

        if item_id in ADDITIONAL_SELL_ITEMS:
            a = ADDITIONAL_SELL_ITEMS[item_id]
            return {
                "id": item_id,
                "name": a["name"],
                "emoji": a["emoji"],
                "sell_price": a["sell_price"],
                "category": a["category"],
                "can_sell": True,
            }

        # Check custom items
        for c in custom_items:
            if c["id"].lower() == item_id.lower():
                is_role = c["type"] == "role" or bool(c["role_id"])
                return {
                    "id": item_id,
                    "name": c["name"],
                    "emoji": "👑" if is_role else "🏷️",
                    "sell_price": 0 if is_role else max(50, math.floor(c["price"] * 0.5)),
                    "category": "rol" if is_role else "custom",
                    "can_sell": not is_role,
                }

        # Fallback for generic inventory items
        return {
            "id": item_id,
            "name": item_id.replace("_", " ").title(),
            "emoji": "📦",
            "sell_price": 50,
            "category": "general",
            "can_sell": True,
        }

    async def build_shop_embed(self, guild_id: int, category: str = "todas") -> discord.Embed:
        """Build catalog embed filtered by category."""
        items = await self.get_shop_items(guild_id, include_hidden=False)
        cat_info = next((c for c in SHOP_CATEGORIES if c["id"] == category), SHOP_CATEGORIES[0])

        if category != "todas":
            if category == "cosmetico":
                filtered = [i for i in items if i["type"] == "role" or i["category"] == "cosmetico"]
            else:
                filtered = [i for i in items if i["category"] == category]
        else:
            filtered = items

        embed = discord.Embed(
            title=f"{cat_info['emoji']} Tienda Oficial Dabot — {cat_info['label']}",
            color=discord.Color.gold(),
            timestamp=datetime.datetime.now(timezone.utc),
        )

        sym = "🪙"
        try:
            from utils.economy.config import get_currency_symbol
            sym = get_currency_symbol(guild_id)
        except Exception:
            pass

        if not filtered:
            embed.description = "No hay artículos disponibles en esta categoría actualmente."
        else:
            lines = []
            for it in filtered:
                tag = f" · Rol <@&{it['role_id']}>" if it.get("role_id") else (" · *custom*" if it.get("custom") else "")
                lines.append(
                    f"• {it['emoji']} **{it['name']}** — **{it['price']:,} {sym}**{tag}\n> *{it['description']}*"
                )
            embed.description = "\n\n".join(lines)[:4000]

        embed.set_footer(text="Usa el menú inferior para filtrar · Compra con /tienda comprar <item>")
        return embed

    # =========================================================================
    # Slash / Hybrid Group: /tienda
    # =========================================================================

    @commands.hybrid_group(name="tienda", description="🛒 Tienda oficial del servidor: catálogo, compra y venta.")
    async def tienda(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            embed = await self.build_shop_embed(ctx.guild.id, "todas")
            view = ShopView(self, ctx.guild.id, "todas")
            await ctx.send(embed=embed, view=view)

    # -------------------------------------------------------------------------
    # 1. /tienda ver
    # -------------------------------------------------------------------------
    @tienda.command(name="ver", description="Ver catálogo oficial de la tienda por categorías.")
    @app_commands.describe(categoria="Sección de la tienda a explorar")
    @app_commands.choices(
        categoria=[
            app_commands.Choice(name="Catálogo Completo", value="todas"),
            app_commands.Choice(name="Herramientas & Seguridad", value="herramienta"),
            app_commands.Choice(name="Consumibles & Pociones", value="consumible"),
            app_commands.Choice(name="Equipo de Pesca", value="pesca"),
            app_commands.Choice(name="Equipo de Caza", value="caza"),
            app_commands.Choice(name="Joyería & Coleccionables", value="coleccion"),
            app_commands.Choice(name="Cosméticos & Roles", value="cosmetico"),
        ]
    )
    async def tienda_ver(self, ctx: commands.Context, categoria: str = "todas"):
        embed = await self.build_shop_embed(ctx.guild.id, categoria)
        view = ShopView(self, ctx.guild.id, categoria)
        await ctx.send(embed=embed, view=view)

    # -------------------------------------------------------------------------
    # 2. /tienda comprar
    # -------------------------------------------------------------------------
    @tienda.command(name="comprar", description="Comprar un artículo o rol del catálogo.")
    @app_commands.describe(
        item="Identificador o nombre del artículo",
        cantidad="Cantidad de unidades a comprar (1-25)",
    )
    async def tienda_comprar(self, ctx: commands.Context, item: str, cantidad: int = 1):
        if cantidad < 1 or cantidad > 25:
            await ctx.send("❌ La cantidad debe estar entre 1 y 25 unidades.", ephemeral=True)
            return

        gid = ctx.guild.id
        uid = ctx.author.id
        item_obj = await self.find_item(gid, item)

        if not item_obj:
            await ctx.send("❌ Ese artículo no existe en el catálogo de la tienda.", ephemeral=True)
            return

        # If role or unique item, force quantity 1
        is_role = item_obj["type"] == "role" or bool(item_obj.get("role_id"))
        is_unique = item_obj.get("unique", False) or is_role
        qty = 1 if is_unique else cantidad
        total_cost = item_obj["price"] * qty

        # Balance check
        bal = await self.eco.get_balance(gid, uid)
        total_funds = bal["wallet"] + bal["bank"]
        if total_funds < total_cost:
            await ctx.send(
                f"❌ Fondos insuficientes. Cuesta **{total_cost:,} 🪙** y tienes **{total_funds:,} 🪙** "
                f"(Cartera: {bal['wallet']:,} | Banco: {bal['bank']:,}).",
                ephemeral=True,
            )
            return

        # Check unique item ownership
        inv = await self.eco.get_inventory(gid, uid)
        if is_unique and not is_role and inv.get(item_obj["id"], 0) > 0:
            await ctx.send(f"❌ Ya posees **{item_obj['name']}**. Es un artículo único.", ephemeral=True)
            return

        # Role validation
        role = None
        if is_role and item_obj.get("role_id"):
            role = ctx.guild.get_role(int(item_obj["role_id"]))
            if not role:
                await ctx.send("❌ El rol asociado a este artículo ya no existe en el servidor.", ephemeral=True)
                return
            if role in ctx.author.roles:
                await ctx.send(f"❌ Ya tienes el rol {role.mention}.", ephemeral=True)
                return
            if role.managed:
                await ctx.send("❌ No se puede adquirir un rol administrado por integración.", ephemeral=True)
                return
            me = ctx.guild.me or ctx.guild.get_member(self.bot.user.id)
            if not me or not me.guild_permissions.manage_roles or role >= me.top_role:
                await ctx.send("❌ El rol del bot debe estar jerárquicamente por encima del rol que se vende.", ephemeral=True)
                return

        # Security item limits (candado, vpn)
        is_security = item_obj["id"] in ("candado", "vpn")
        is_exempt = str(uid) == EXEMPT_USER_ID

        if is_security and not is_exempt:
            current_holding = inv.get(item_obj["id"], 0)
            if current_holding + qty > MAX_SECURITY_HOLDING:
                can_buy = max(0, MAX_SECURITY_HOLDING - current_holding)
                await ctx.send(
                    f"❌ Límite de posesión excedido. Máximo {MAX_SECURITY_HOLDING} unidades en inventario. "
                    f"Tienes {current_holding}, solo puedes comprar hasta {can_buy} más.",
                    ephemeral=True,
                )
                return

            today_key = datetime.datetime.now(timezone.utc).strftime("%Y-%m-%d")
            row = await self.bot.db.fetch(
                "SELECT amount FROM item_daily_purchases WHERE guild_id = ? AND user_id = ? AND item_id = ? AND date_key = ?",
                gid, uid, item_obj["id"], today_key
            )
            purchased_today = row[0] if row else 0
            if purchased_today + qty > MAX_SECURITY_DAILY:
                can_buy_today = max(0, MAX_SECURITY_DAILY - purchased_today)
                await ctx.send(
                    f"❌ Límite diario alcanzado (máximo {MAX_SECURITY_DAILY}/día). Ya has comprado {purchased_today} hoy. "
                    f"Solo puedes comprar {can_buy_today} unidades más.",
                    ephemeral=True,
                )
                return

        # Deduct funds (cash first, then bank)
        cash_deduct = min(bal["wallet"], total_cost)
        bank_deduct = total_cost - cash_deduct
        await self.eco.modify_balance(
            gid, uid, cash_delta=-cash_deduct, bank_delta=-bank_deduct, source=f"shop_buy:{item_obj['id']}"
        )

        # Handle Role purchase
        if is_role and role:
            try:
                await ctx.author.add_roles(role, reason=f"Compra en tienda: {item_obj['name']}")
            except Exception as e:
                # Refund funds on role assignment failure
                await self.eco.modify_balance(
                    gid, uid, cash_delta=cash_deduct, bank_delta=bank_deduct, source="shop_refund"
                )
                await ctx.send(f"❌ Error al asignar el rol: {e}. Fondos reembolsados.", ephemeral=True)
                return

            sym = "🪙"
            try:
                from utils.economy.config import get_currency_symbol
                sym = get_currency_symbol(gid)
            except Exception:
                pass

            embed = discord.Embed(
                title="👑 Compra de Rol Exitosa",
                description=(
                    f"Has desbloqueado **{item_obj['name']}** y recibido el rol {role.mention}.\n"
                    f"Coste: **{total_cost:,} {sym}**"
                ),
                color=discord.Color.green(),
            )
            await ctx.send(embed=embed)
            return

        # Special item effect: cafe clears jail sentence immediately
        if item_obj["id"] == "cafe":
            await self.bot.db.execute("UPDATE economy SET jailed_until = 0 WHERE guild_id = ? AND user_id = ?", gid, uid)
            sym = "🪙"
            try:
                from utils.economy.config import get_currency_symbol
                sym = get_currency_symbol(gid)
            except Exception:
                pass
            embed = discord.Embed(
                title="☕ Café Expreso Caliente",
                description=(
                    f"Te tomas el café de un trago. El guardia sonríe y te abre la celda de inmediato.\n"
                    f"Coste: **{total_cost:,} {sym}**"
                ),
                color=discord.Color.gold(),
            )
            await ctx.send(embed=embed)
            return

        # Standard item grant
        await self.eco.give_item(gid, uid, item_obj["id"], count=qty)

        # Record daily limit for security items
        if is_security and not is_exempt:
            today_key = datetime.datetime.now(timezone.utc).strftime("%Y-%m-%d")
            now_ms = int(datetime.datetime.now(timezone.utc).timestamp() * 1000)
            await self.bot.db.execute(
                """INSERT INTO item_daily_purchases (guild_id, user_id, item_id, date_key, amount, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(guild_id, user_id, item_id, date_key) DO UPDATE SET
                       amount = amount + excluded.amount,
                       updated_at = excluded.updated_at""",
                gid, uid, item_obj["id"], today_key, qty, now_ms
            )

        sym = "🪙"
        try:
            from utils.economy.config import get_currency_symbol
            sym = get_currency_symbol(gid)
        except Exception:
            pass

        embed = discord.Embed(
            title="🛍️ Compra Realizada con Éxito",
            description=(
                f"Has adquirido **{qty}× {item_obj['emoji']} {item_obj['name']}**.\n"
                f"💰 Total pagado: **{total_cost:,} {sym}**\n"
                f"📦 Consulta tu inventario con `/eco inv`"
            ),
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed)

    @tienda_comprar.autocomplete("item")
    async def comprar_item_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        if not interaction.guild:
            return []
        items = await self.get_shop_items(interaction.guild.id, include_hidden=False)
        q = current.lower()
        matches = [
            i for i in items
            if not q or q in i["name"].lower() or q in i["id"].lower()
        ]
        return [
            app_commands.Choice(name=f"{it['emoji']} {it['name']} — {it['price']:,} 🪙"[:100], value=it["id"])
            for it in matches[:25]
        ]

    # -------------------------------------------------------------------------
    # 3. /tienda vender
    # -------------------------------------------------------------------------
    @tienda.command(name="vender", description="Vender cualquier objeto, captura o presa al bot.")
    @app_commands.describe(
        item="Objeto a vender o categoría masiva (todo_pesca, todo_caza, todo_capturas)",
        cantidad="Unidades a vender (-1 = vender todas)",
    )
    async def tienda_vender(self, ctx: commands.Context, item: str, cantidad: int = 1):
        gid = ctx.guild.id
        uid = ctx.author.id

        if is_unsellable_item(gid, item):
            await ctx.send("❌ Los roles exclusivos son intransferibles y no se pueden vender.", ephemeral=True)
            return

        inv = await self.eco.get_inventory(gid, uid)
        custom_items = await self.get_shop_items(gid, include_hidden=True)

        # Bulk shortcuts
        if item in ("todo_pesca", "todo_caza", "todo_capturas"):
            is_pesca = item in ("todo_pesca", "todo_capturas")
            is_caza = item in ("todo_caza", "todo_capturas")

            total_sold = 0
            total_coins = 0
            breakdown = []

            for inv_item_id, count in list(inv.items()):
                if count <= 0 or is_unsellable_item(gid, inv_item_id):
                    continue
                info = self.get_sell_info(gid, inv_item_id, custom_items)
                if not info["can_sell"] or info["sell_price"] <= 0:
                    continue

                matches = (is_pesca and info["category"] == "pesca") or (is_caza and info["category"] == "caza")
                if matches:
                    await self.eco.take_item(gid, uid, inv_item_id, count=count)
                    gain = info["sell_price"] * count
                    total_coins += gain
                    total_sold += count
                    breakdown.append(f"• {info['emoji']} **{info['name']}** ×{count} → +{gain:,} 🪙")

            if total_sold == 0:
                await ctx.send("❌ No tienes piezas o capturas que correspondan a esa categoría.", ephemeral=True)
                return

            await self.eco.modify_balance(gid, uid, cash_delta=total_coins, source=f"bulk_sell:{item}")
            embed = discord.Embed(
                title="📦 Venta Masiva Completada",
                description=(
                    f"Has vendido un total de **{total_sold}** piezas por **+{total_coins:,} 🪙**.\n\n"
                    + "\n".join(breakdown[:12])
                    + (f"\n*...y {len(breakdown) - 12} artículos más.*" if len(breakdown) > 12 else "")
                ),
                color=discord.Color.gold(),
            )
            await ctx.send(embed=embed)
            return

        # Specific item sale
        owned = inv.get(item, 0)
        if owned <= 0:
            await ctx.send("❌ No posees ese artículo en tu inventario.", ephemeral=True)
            return

        sell_info = self.get_sell_info(gid, item, custom_items)
        if not sell_info["can_sell"] or sell_info["sell_price"] <= 0:
            await ctx.send("❌ Este artículo no se puede vender.", ephemeral=True)
            return

        qty_to_sell = owned if cantidad == -1 else min(owned, cantidad)
        if qty_to_sell <= 0:
            await ctx.send("❌ Cantidad a vender no válida.", ephemeral=True)
            return

        revenue = sell_info["sell_price"] * qty_to_sell
        await self.eco.take_item(gid, uid, item, count=qty_to_sell)
        await self.eco.modify_balance(gid, uid, cash_delta=revenue, source=f"shop_sell:{item}")

        embed = discord.Embed(
            title="💰 Venta Completada",
            description=(
                f"Has vendido **{qty_to_sell}× {sell_info['emoji']} {sell_info['name']}**.\n"
                f"Ingreso obtenido: **+{revenue:,} 🪙**"
            ),
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed)

    @tienda_vender.autocomplete("item")
    async def vender_item_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        if not interaction.guild:
            return []
        gid = interaction.guild.id
        inv = await self.eco.get_inventory(gid, interaction.user.id)
        custom_items = await self.get_shop_items(gid, include_hidden=True)
        q = current.lower()

        options: list[app_commands.Choice[str]] = []
        fish_count, hunt_count = 0, 0

        for inv_id, count in inv.items():
            if count <= 0 or is_unsellable_item(gid, inv_id):
                continue
            info = self.get_sell_info(gid, inv_id, custom_items)
            if not info["can_sell"] or info["sell_price"] <= 0:
                continue
            if info["category"] == "pesca":
                fish_count += count
            elif info["category"] == "caza":
                hunt_count += count

            label = f"{info['emoji']} {info['name']} (tienes ×{count}) — {info['sell_price']:,} 🪙"[:100]
            if not q or q in label.lower() or q in inv_id.lower():
                options.append(app_commands.Choice(name=label, value=inv_id))

        bulk_choices = []
        if fish_count > 0:
            bulk_choices.append(app_commands.Choice(name=f"🐟 Vender TODA la pesca ({fish_count} piezas)"[:100], value="todo_pesca"))
        if hunt_count > 0:
            bulk_choices.append(app_commands.Choice(name=f"🏹 Vender TODA la caza ({hunt_count} presas)"[:100], value="todo_caza"))
        if fish_count > 0 and hunt_count > 0:
            bulk_choices.append(app_commands.Choice(name=f"🎣 Vender TODO (Pesca + Caza: {fish_count + hunt_count} piezas)"[:100], value="todo_capturas"))

        combined = [b for b in bulk_choices if not q or q in b.name.lower()] + options
        return combined[:25]

    # -------------------------------------------------------------------------
    # 4. /tienda crear (Admin)
    # -------------------------------------------------------------------------
    @tienda.command(name="crear", description="Admin: Añadir un nuevo artículo o rol vendible a la tienda.")
    @commands.has_permissions(administrator=True)
    @app_commands.describe(
        nombre="Nombre comercial del artículo",
        precio="Precio en monedas",
        descripcion="Descripción descriptiva",
        rol="Rol de Discord a otorgar (opcional)",
        unico="¿Solo se puede comprar una vez?",
    )
    async def tienda_crear(
        self,
        ctx: commands.Context,
        nombre: str,
        precio: int,
        descripcion: str = "Artículo exclusivo del servidor.",
        rol: Optional[discord.Role] = None,
        unico: bool = False,
    ):
        if precio <= 0:
            await ctx.send("❌ El precio debe ser un número positivo mayor que cero.", ephemeral=True)
            return

        if rol and rol.managed:
            await ctx.send("❌ No se puede vender un rol gestionado por una integración (bot/Nitro).", ephemeral=True)
            return

        gid = ctx.guild.id
        slug = re.sub(r"[^a-z0-9]+", "-", nombre.lower().strip()).strip("-")[:32]
        item_id = slug or f"item_{int(datetime.datetime.now().timestamp())}"

        # Ensure unique ID
        exists = await self.bot.db.fetch(
            "SELECT item_id FROM shop_items WHERE guild_id = ? AND item_id = ?", gid, item_id
        )
        if exists or item_id in BASE_ITEMS:
            item_id = f"{item_id}_{int(datetime.datetime.now().timestamp()) % 10000}"

        item_type = "role" if rol else "item"
        now_ms = int(datetime.datetime.now(timezone.utc).timestamp() * 1000)

        await self.bot.db.execute(
            """INSERT INTO shop_items (guild_id, item_id, name, price, description, type, role_id, unique_own, created_by, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            gid, item_id, nombre[:80], precio, descripcion[:200], item_type,
            rol.id if rol else None, 1 if unico or rol else 0, ctx.author.id, now_ms
        )

        embed = discord.Embed(
            title="✅ Artículo Creado",
            description=f"El artículo **{nombre}** ha sido añadido al catálogo de `/tienda ver`.",
            color=discord.Color.green(),
        )
        embed.add_field(name="🆔 ID", value=f"`{item_id}`", inline=True)
        embed.add_field(name="💰 Precio", value=f"{precio:,} 🪙", inline=True)
        embed.add_field(name="🏷️ Tipo", value=f"Rol {rol.mention}" if rol else "Objeto", inline=True)
        embed.set_footer(text="Asegúrate de colocar el rol del bot por encima del rol en venta.")
        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # 5. /tienda precio (Staff)
    # -------------------------------------------------------------------------
    @tienda.command(name="precio", description="Staff: Cambiar el precio de un artículo en la tienda.")
    @commands.has_permissions(manage_guild=True)
    @app_commands.describe(item="Artículo a modificar", precio="Nuevo precio en monedas")
    async def tienda_precio(self, ctx: commands.Context, item: str, precio: int):
        if precio <= 0:
            await ctx.send("❌ El precio debe ser mayor que cero.", ephemeral=True)
            return

        gid = ctx.guild.id
        item_obj = await self.find_item(gid, item)
        if not item_obj:
            await ctx.send("❌ Ese artículo no existe en la tienda.", ephemeral=True)
            return

        if item_obj.get("custom"):
            await self.bot.db.execute(
                "UPDATE shop_items SET price = ? WHERE guild_id = ? AND item_id = ?",
                precio, gid, item_obj["id"]
            )
        else:
            await self.bot.db.execute(
                """INSERT INTO shop_overrides (guild_id, item_id, price, hidden) VALUES (?, ?, ?, 0)
                   ON CONFLICT(guild_id, item_id) DO UPDATE SET price = excluded.price""",
                gid, item_obj["id"], precio
            )

        embed = discord.Embed(
            title="🏷️ Precio Actualizado",
            description=f"El artículo **{item_obj['name']}** ahora cuesta **{precio:,} 🪙**.",
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed)

    @tienda_precio.autocomplete("item")
    async def precio_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        if not interaction.guild:
            return []
        items = await self.get_shop_items(interaction.guild.id, include_hidden=True)
        q = current.lower()
        return [
            app_commands.Choice(name=f"{it['emoji']} {it['name']} ({it['price']:,} 🪙)"[:100], value=it["id"])
            for it in items if not q or q in it["name"].lower() or q in it["id"].lower()
        ][:25]

    # -------------------------------------------------------------------------
    # 6. /tienda quitar (Staff)
    # -------------------------------------------------------------------------
    @tienda.command(name="quitar", description="Staff: Retirar un artículo de la tienda.")
    @commands.has_permissions(manage_guild=True)
    @app_commands.describe(item="Artículo a retirar de la tienda")
    async def tienda_quitar(self, ctx: commands.Context, item: str):
        gid = ctx.guild.id
        item_obj = await self.find_item(gid, item)
        if not item_obj:
            await ctx.send("❌ Ese artículo no existe en la tienda.", ephemeral=True)
            return

        if item_obj.get("custom"):
            await self.bot.db.execute(
                "DELETE FROM shop_items WHERE guild_id = ? AND item_id = ?", gid, item_obj["id"]
            )
            extra = " (artículo personalizado eliminado)."
        else:
            await self.bot.db.execute(
                """INSERT INTO shop_overrides (guild_id, item_id, price, hidden) VALUES (?, ?, NULL, 1)
                   ON CONFLICT(guild_id, item_id) DO UPDATE SET hidden = 1""",
                gid, item_obj["id"]
            )
            extra = " (artículo base oculto. Puedes restaurarlo con `/tienda restaurar`)."

        embed = discord.Embed(
            title="🗑️ Artículo Retirado",
            description=f"**{item_obj['name']}** ha sido retirado de la tienda{extra}",
            color=discord.Color.orange(),
        )
        await ctx.send(embed=embed)

    @tienda_quitar.autocomplete("item")
    async def quitar_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        if not interaction.guild:
            return []
        items = await self.get_shop_items(interaction.guild.id, include_hidden=False)
        q = current.lower()
        return [
            app_commands.Choice(name=f"{it['emoji']} {it['name']}"[:100], value=it["id"])
            for it in items if not q or q in it["name"].lower() or q in it["id"].lower()
        ][:25]

    # -------------------------------------------------------------------------
    # 7. /tienda restaurar (Staff)
    # -------------------------------------------------------------------------
    @tienda.command(name="restaurar", description="Staff: Devolver al catálogo un artículo base retirado.")
    @commands.has_permissions(manage_guild=True)
    @app_commands.describe(item="Artículo base a restaurar")
    async def tienda_restaurar(self, ctx: commands.Context, item: str):
        gid = ctx.guild.id
        row = await self.bot.db.fetch(
            "SELECT item_id FROM shop_overrides WHERE guild_id = ? AND item_id = ? AND hidden = 1",
            gid, item
        )
        if not row:
            await ctx.send("❌ Ese artículo no está oculto o no es un artículo base restaurable.", ephemeral=True)
            return

        await self.bot.db.execute(
            "UPDATE shop_overrides SET hidden = 0 WHERE guild_id = ? AND item_id = ?", gid, item
        )
        base = BASE_ITEMS.get(item, {"name": item})
        embed = discord.Embed(
            title="✨ Artículo Restaurado",
            description=f"**{base['name']}** vuelve a estar disponible en `/tienda ver`.",
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed)

    @tienda_restaurar.autocomplete("item")
    async def restaurar_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        if not interaction.guild:
            return []
        rows = await self.bot.db.fetch_all(
            "SELECT item_id FROM shop_overrides WHERE guild_id = ? AND hidden = 1",
            interaction.guild.id
        )
        q = current.lower()
        hidden_ids = [r[0] for r in rows]
        matches = [
            i_id for i_id in hidden_ids
            if not q or q in i_id.lower() or (i_id in BASE_ITEMS and q in BASE_ITEMS[i_id]["name"].lower())
        ]
        return [
            app_commands.Choice(
                name=BASE_ITEMS.get(i_id, {}).get("name", i_id)[:100],
                value=i_id
            )
            for i_id in matches[:25]
        ]


async def setup(bot: commands.Bot):
    await bot.add_cog(Tienda(bot))
