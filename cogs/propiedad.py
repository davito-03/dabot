"""
cogs/propiedad.py - Real Estate Investments, Property Upgrades, and Rental Income.

Migrated with feature parity from Nexo TypeScript source:
- /opt/nexo/src/commands/economy/propiedad.ts
- /opt/nexo/src/modules/economy/properties.ts
"""

from __future__ import annotations

import logging
import math
import time
from typing import Any, Optional

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy_db import EconomyDB
from utils.economy.config import get_guild_config

logger = logging.getLogger("dabot.cogs.propiedad")

CYCLE_MS: int = 28_800_000  # 8 hours in milliseconds

PROPERTY_CATALOG: list[dict[str, Any]] = [
    {"id": "cobertizo", "name": "🏚️ Cobertizo", "price": 5_000, "income8h": 120, "maxLevel": 5},
    {"id": "casa", "name": "🏠 Casa Modesta", "price": 20_000, "income8h": 400, "maxLevel": 5},
    {"id": "apartamento", "name": "🏢 Apartamento", "price": 50_000, "income8h": 900, "maxLevel": 5},
    {"id": "tienda", "name": "🏪 Tienda Local", "price": 100_000, "income8h": 1_800, "maxLevel": 5},
    {"id": "hotel", "name": "🏨 Hotel", "price": 250_000, "income8h": 4_000, "maxLevel": 5},
    {"id": "mansion", "name": "🏰 Mansión", "price": 500_000, "income8h": 7_500, "maxLevel": 5},
    {"id": "rascacielos", "name": "🏙️ Rascacielos", "price": 1_500_000, "income8h": 18_000, "maxLevel": 5},
]


def get_property_def(prop_id: str) -> Optional[dict[str, Any]]:
    """Fetch property specification by its ID."""
    clean = prop_id.lower().strip()
    for p in PROPERTY_CATALOG:
        if p["id"] == clean:
            return p
    return None


class Propiedad(commands.Cog):
    """Cog para compraventa de inmuebles, reformas y recaudación de rentas periódicas."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @property
    def economy_db(self) -> EconomyDB:
        if not hasattr(self.bot, "economy_db") or self.bot.economy_db is None:
            self.bot.economy_db = EconomyDB(self.bot.db)
        return self.bot.economy_db

    propiedad_group = app_commands.Group(
        name="propiedad",
        description="Sistema de propiedades e inversiones inmobiliarias",
        guild_only=True,
    )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not interaction.guild_id:
            return True
        gid = str(interaction.guild_id)
        cfg = get_guild_config(guild_id=gid)
        if not cfg.enabled:
            embed = discord.Embed(
                title="🔴 Sistema Inmobiliario Desactivado",
                description=(
                    "El sistema de **economía y propiedades** está desactivado en este servidor.\n\n"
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

    # -------------------------------------------------------------------------
    # Helper Career Bonus Calculation
    # -------------------------------------------------------------------------
    async def get_career_bonuses(self, guild_id: int | str, user_id: int | str) -> dict[str, float]:
        """Fetch discount and income bonuses from active user career (arquitecto / magnate)."""
        row = await self.bot.db.fetch(
            "SELECT job_id FROM user_jobs WHERE guild_id = ? AND user_id = ?",
            str(guild_id), str(user_id),
        )
        if not row or not row[0]:
            return {"discount": 0.0, "income_bonus": 0.0, "global_bonus": 0.0}

        job_id = row[0]
        discount = 0.15 if job_id == "arquitecto" else 0.0
        income_bonus = 0.25 if job_id == "arquitecto" else 0.0
        global_bonus = 0.10 if job_id == "magnate" else 0.0
        return {"discount": discount, "income_bonus": income_bonus, "global_bonus": global_bonus}

    async def calculate_pending_income(self, guild_id: int | str, user_id: int | str) -> int:
        """Calculate total uncollected rent pending across all user properties."""
        gid = str(guild_id)
        uid = str(user_id)
        rows = await self.bot.db.fetch_all(
            "SELECT property_id, level, last_collect FROM properties WHERE guild_id = ? AND user_id = ?",
            gid, uid,
        )
        if not rows:
            return 0

        now_ms = int(time.time() * 1000)
        total_raw = 0

        for r in rows:
            prop_def = get_property_def(r[0])
            if not prop_def:
                continue
            lvl = r[1]
            last_collect = r[2]
            elapsed = now_ms - last_collect
            cycles = elapsed // CYCLE_MS
            if cycles > 0:
                income_per_cycle = prop_def["income8h"] * (1 + 0.5 * (lvl - 1))
                total_raw += int(cycles * income_per_cycle)

        bonuses = await self.get_career_bonuses(gid, uid)
        multiplier = 1.0 + bonuses["income_bonus"] + bonuses["global_bonus"]
        return int(total_raw * multiplier)

    # -------------------------------------------------------------------------
    # 1. /propiedad catalogo
    # -------------------------------------------------------------------------
    @propiedad_group.command(name="catalogo", description="Muestra el catálogo de propiedades e inmuebles disponibles")
    async def catalogo(self, interaction: discord.Interaction) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)

        owned_rows = await self.bot.db.fetch_all(
            "SELECT property_id, level FROM properties WHERE guild_id = ? AND user_id = ?",
            gid, uid,
        )
        owned_map = {r[0]: r[1] for r in owned_rows}
        bonuses = await self.get_career_bonuses(gid, uid)

        desc_lines = []
        if bonuses["discount"] > 0:
            desc_lines.append(f"🏗️ *Bono de Arquitecto activo:* **-15% de descuento** en compra y reformas.\n")

        for p in PROPERTY_CATALOG:
            owned_str = f" ✅ *(En propiedad - Nv. {owned_map[p['id']]})*" if p["id"] in owned_map else ""
            discounted_price = int(p["price"] * (1.0 - bonuses["discount"]))
            price_str = f"`{discounted_price:,} 🪙`" if bonuses["discount"] > 0 else f"`{p['price']:,} 🪙`"

            desc_lines.append(
                f"**{p['name']}** (`{p['id']}`){owned_str}\n"
                f"▸ Precio: {price_str} | Renta base (8h): `{p['income8h']:,} 🪙` | Nivel máx: `{p['maxLevel']}`\n"
            )

        embed = discord.Embed(
            title="🏢 Catálogo del Mercado Inmobiliario",
            description="\n".join(desc_lines),
            color=discord.Color.gold(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 2. /propiedad comprar
    # -------------------------------------------------------------------------
    @propiedad_group.command(name="comprar", description="Compra una nueva propiedad inmobiliaria")
    @app_commands.describe(propiedad="ID de la propiedad que deseas adquirir")
    async def comprar(self, interaction: discord.Interaction, propiedad: str) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)

        p_def = get_property_def(propiedad)
        if not p_def:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Propiedad No Encontrada", description="Esa propiedad no existe en el catálogo.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        existing = await self.bot.db.fetch(
            "SELECT level FROM properties WHERE guild_id = ? AND user_id = ? AND property_id = ?",
            gid, uid, p_def["id"],
        )
        if existing:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="❌ Ya Posees Esta Propiedad",
                    description=f"Ya tienes en tu cartera **{p_def['name']}** (Nivel {existing[0]}). Puedes mejorarla con `/propiedad mejorar`.",
                    color=discord.Color.red(),
                ),
                ephemeral=True,
            )
            return

        bonuses = await self.get_career_bonuses(gid, uid)
        cost = int(p_def["price"] * (1.0 - bonuses["discount"]))

        cfg = get_guild_config(guild_id=gid)
        c_name = cfg.currency_name
        c_sym = cfg.currency_symbol

        bal = await self.economy_db.get_balance(gid, uid)
        wallet = bal.get("wallet", bal.get("cash", 0))
        if wallet < cost:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="❌ Fondos Insuficientes",
                    description=f"Necesitas **{cost:,} {c_name}** en efectivo para adquirir **{p_def['name']}**.",
                    color=discord.Color.red(),
                ),
                ephemeral=True,
            )
            return

        # Deduct wallet funds
        await self.economy_db.modify_balance(
            gid, uid, cash_delta=-cost, bank_delta=0, source=f"buy_property:{p_def['id']}", allow_negative=False
        )

        now_ms = int(time.time() * 1000)
        await self.bot.db.execute(
            """INSERT INTO properties (guild_id, user_id, property_id, level, last_collect, purchased_at)
               VALUES (?, ?, ?, 1, ?, ?)""",
            gid, uid, p_def["id"], now_ms, now_ms,
        )

        discount_notice = f" *(Descuento de Arquitecto aplicado: -15%)*" if bonuses["discount"] > 0 else ""
        embed = discord.Embed(
            title="🔑 ¡Escritura Inmobiliaria Otorgada!",
            description=(
                f"Has adquirido con éxito **{p_def['name']}** por **{cost:,} {c_name}**{discount_notice}.\n\n"
                f"▸ **Nivel Inicial:** `1 / {p_def['maxLevel']}`\n"
                f"▸ **Rendimiento:** `{p_def['income8h']:,} {c_sym}` cada 8 horas.\n"
                f"▸ **Cobro:** Recoge tus beneficios periódicamente con `/propiedad cobrar`."
            ),
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed)

    @comprar.autocomplete("propiedad")
    async def comprar_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)
        owned_rows = await self.bot.db.fetch_all(
            "SELECT property_id FROM properties WHERE guild_id = ? AND user_id = ?",
            gid, uid,
        )
        owned_ids = {r[0] for r in owned_rows}
        available = [p for p in PROPERTY_CATALOG if p["id"] not in owned_ids]
        filtered = [
            p for p in available
            if current.lower() in p["id"].lower() or current.lower() in p["name"].lower()
        ]
        return [
            app_commands.Choice(name=f"{p['name']} ({p['price']:,} 🪙)", value=p["id"])
            for p in filtered[:25]
        ]

    # -------------------------------------------------------------------------
    # 3. /propiedad mejorar
    # -------------------------------------------------------------------------
    @propiedad_group.command(name="mejorar", description="Sube el nivel de una de tus propiedades para aumentar su rendimiento")
    @app_commands.describe(propiedad="ID de la propiedad a reformar y subir de nivel")
    async def mejorar(self, interaction: discord.Interaction, propiedad: str) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)

        p_def = get_property_def(propiedad)
        if not p_def:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Propiedad No Encontrada", description="Esa propiedad no existe en el catálogo.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        row = await self.bot.db.fetch(
            "SELECT level FROM properties WHERE guild_id = ? AND user_id = ? AND property_id = ?",
            gid, uid, p_def["id"],
        )
        if not row:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Propiedad No Adquirida", description=f"No posees **{p_def['name']}**. Cómprala primero con `/propiedad comprar`.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        cur_level = row[0]
        if cur_level >= p_def["maxLevel"]:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="✅ Nivel Máximo Alcanzado",
                    description=f"Tu **{p_def['name']}** ya se encuentra al nivel máximo ({p_def['maxLevel']}).",
                    color=discord.Color.gold(),
                ),
                ephemeral=True,
            )
            return

        bonuses = await self.get_career_bonuses(gid, uid)
        upgrade_cost = int(p_def["price"] * cur_level * (1.0 - bonuses["discount"]))

        cfg = get_guild_config(guild_id=gid)
        c_name = cfg.currency_name
        c_sym = cfg.currency_symbol

        bal = await self.economy_db.get_balance(gid, uid)
        wallet = bal.get("wallet", bal.get("cash", 0))
        if wallet < upgrade_cost:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="❌ Fondos Insuficientes",
                    description=f"La reforma a Nivel {cur_level + 1} cuesta **{upgrade_cost:,} {c_name}** en efectivo.",
                    color=discord.Color.red(),
                ),
                ephemeral=True,
            )
            return

        # Deduct wallet funds
        await self.economy_db.modify_balance(
            gid, uid, cash_delta=-upgrade_cost, bank_delta=0, source=f"upgrade_property:{p_def['id']}", allow_negative=False
        )

        new_level = cur_level + 1
        await self.bot.db.execute(
            "UPDATE properties SET level = ? WHERE guild_id = ? AND user_id = ? AND property_id = ?",
            new_level, gid, uid, p_def["id"],
        )

        new_income = int(p_def["income8h"] * (1 + 0.5 * (new_level - 1)))
        discount_notice = f" *(Descuento de Arquitecto aplicado: -15%)*" if bonuses["discount"] > 0 else ""

        embed = discord.Embed(
            title="🔨 ¡Propiedad Reformada con Éxito!",
            description=(
                f"Has subido el nivel de tu **{p_def['name']}** por **{upgrade_cost:,} {c_name}**{discount_notice}.\n\n"
                f"▸ **Nuevo Nivel:** `{new_level} / {p_def['maxLevel']}`\n"
                f"▸ **Nuevo Rendimiento:** `{new_income:,} {c_sym}` cada 8 horas."
            ),
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed)

    @mejorar.autocomplete("propiedad")
    async def mejorar_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)
        owned_rows = await self.bot.db.fetch_all(
            "SELECT property_id, level FROM properties WHERE guild_id = ? AND user_id = ?",
            gid, uid,
        )
        owned_map = {r[0]: r[1] for r in owned_rows}
        choices = []
        for p in PROPERTY_CATALOG:
            pid = p["id"]
            if pid in owned_map:
                lvl = owned_map[pid]
                if lvl < p["maxLevel"]:
                    if current.lower() in pid.lower() or current.lower() in p["name"].lower():
                        choices.append(app_commands.Choice(name=f"{p['name']} (Nv. {lvl} -> {lvl+1})", value=pid))
        return choices[:25]

    # -------------------------------------------------------------------------
    # 4. /propiedad cobrar
    # -------------------------------------------------------------------------
    @propiedad_group.command(name="cobrar", description="Cobra los alquileres y dividendos acumulados de tus inmuebles")
    async def cobrar(self, interaction: discord.Interaction) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)

        rows = await self.bot.db.fetch_all(
            "SELECT property_id, level, last_collect FROM properties WHERE guild_id = ? AND user_id = ?",
            gid, uid,
        )
        if not rows:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Sin Propiedades", description="No tienes propiedades en tu cartera. Adquiere una con `/propiedad comprar`.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        now_ms = int(time.time() * 1000)
        total_raw = 0
        updated_count = 0
        breakdown_lines = []

        for r in rows:
            prop_def = get_property_def(r[0])
            if not prop_def:
                continue

            lvl = r[1]
            last_collect = r[2]
            elapsed = now_ms - last_collect
            cycles = elapsed // CYCLE_MS

            if cycles > 0:
                income_per_cycle = prop_def["income8h"] * (1 + 0.5 * (lvl - 1))
                prop_gain = int(cycles * income_per_cycle)
                total_raw += prop_gain

                rem = elapsed % CYCLE_MS
                new_collect = now_ms - rem

                await self.bot.db.execute(
                    "UPDATE properties SET last_collect = ? WHERE guild_id = ? AND user_id = ? AND property_id = ?",
                    new_collect, gid, uid, r[0],
                )
                updated_count += 1
                breakdown_lines.append(f"▸ **{prop_def['name']}** (Nv. {lvl}): `{prop_gain:,} 🪙` ({cycles} ciclo{'s' if cycles > 1 else ''})")

        if updated_count == 0 or total_raw <= 0:
            # Calculate time to next cycle
            min_remaining_ms = CYCLE_MS
            for r in rows:
                elapsed = now_ms - r[2]
                rem = CYCLE_MS - (elapsed % CYCLE_MS)
                if rem < min_remaining_ms:
                    min_remaining_ms = rem
            rem_hours = math.ceil(min_remaining_ms / (3600 * 1000))

            await interaction.response.send_message(
                embed=discord.Embed(
                    title="⏳ Sin Rentas Pendientes",
                    description=f"Aún no ha transcurrido el ciclo de 8 horas para generar ingresos.\nEl próximo dividendo estará disponible en aproximadamente **{rem_hours} horas**.",
                    color=discord.Color.orange(),
                ),
                ephemeral=True,
            )
            return

        bonuses = await self.get_career_bonuses(gid, uid)
        multiplier = 1.0 + bonuses["income_bonus"] + bonuses["global_bonus"]
        total_final = int(total_raw * multiplier)

        # Credit wallet funds
        await self.economy_db.modify_balance(
            gid, uid, cash_delta=total_final, bank_delta=0, source="property_rent_collection"
        )

        bonus_str = ""
        if bonuses["income_bonus"] > 0:
            bonus_str += f"\n🏗️ *Bono de Arquitecto:* **+25%**"
        if bonuses["global_bonus"] > 0:
            bonus_str += f"\n👑 *Bono de Magnate:* **+10%**"

        cfg = get_guild_config(guild_id=gid)
        c_name = cfg.currency_name
        c_sym = cfg.currency_symbol

        embed = discord.Embed(
            title="💵 Rentas y Dividendos Inmobiliarios Cobrados",
            description=(
                f"Has recaudado un total de **{total_final:,} {c_name}** de tus inmuebles.{bonus_str}\n\n"
                + "\n".join(breakdown_lines)
            ),
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 5. /propiedad ver
    # -------------------------------------------------------------------------
    @propiedad_group.command(name="ver", description="Mira tu portafolio de propiedades o el de otro usuario")
    @app_commands.describe(usuario="Usuario a inspeccionar (opcional)")
    async def ver(self, interaction: discord.Interaction, usuario: Optional[discord.User] = None) -> None:
        target = usuario or interaction.user
        gid = str(interaction.guild_id)
        uid = str(target.id)

        rows = await self.bot.db.fetch_all(
            "SELECT property_id, level, last_collect FROM properties WHERE guild_id = ? AND user_id = ?",
            gid, uid,
        )

        if not rows:
            msg = "No tienes ninguna propiedad en tu cartera." if target.id == interaction.user.id else "Este usuario no tiene propiedades registradas."
            await interaction.response.send_message(
                embed=discord.Embed(title="🏢 Portafolio Inmobiliario", description=msg, color=discord.Color.blue()),
                ephemeral=True,
            )
            return

        cfg = get_guild_config(guild_id=gid)
        c_name = cfg.currency_name
        c_sym = cfg.currency_symbol

        pending_header = ""
        if target.id == interaction.user.id:
            pending = await self.calculate_pending_income(gid, uid)
            if pending > 0:
                pending_header = f"💰 Tienes **{pending:,} {c_name}** listos para cobrar (`/propiedad cobrar`)\n\n"

        lines = []
        total_income_8h = 0

        for r in rows:
            prop_def = get_property_def(r[0])
            if not prop_def:
                continue
            lvl = r[1]
            income = int(prop_def["income8h"] * (1 + 0.5 * (lvl - 1)))
            total_income_8h += income
            lines.append(
                f"**{prop_def['name']}** (Nivel {lvl}/{prop_def['maxLevel']})\n"
                f"▸ Ingreso actual: **{income:,} {c_sym}** cada 8h\n"
            )

        bonuses = await self.get_career_bonuses(gid, uid)
        effective_8h = int(total_income_8h * (1.0 + bonuses["income_bonus"] + bonuses["global_bonus"]))

        embed = discord.Embed(
            title=f"🏢 Portafolio Inmobiliario de {target.display_name}",
            description=(
                f"{pending_header}"
                f"📊 **Rendimiento Global Bruto:** `{effective_8h:,} 🪙 / 8h`\n"
                f"🏠 **Total de Propiedades:** `{len(rows)}`\n\n"
                + "\n".join(lines)
            ),
            color=discord.Color.gold(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 6. /propiedad vender
    # -------------------------------------------------------------------------
    @propiedad_group.command(name="vender", description="Vende una propiedad por el 50% de lo invertido en ella")
    @app_commands.describe(propiedad="ID de la propiedad a vender")
    async def vender(self, interaction: discord.Interaction, propiedad: str) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)

        p_def = get_property_def(propiedad)
        if not p_def:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Propiedad No Encontrada", description="Esa propiedad no existe en el catálogo.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        row = await self.bot.db.fetch(
            "SELECT level FROM properties WHERE guild_id = ? AND user_id = ? AND property_id = ?",
            gid, uid, p_def["id"],
        )
        if not row:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Propiedad No Adquirida", description="No posees esta propiedad en tu cartera.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        cur_level = row[0]
        invested = p_def["price"]
        for i in range(1, cur_level):
            invested += p_def["price"] * i
        refund = int(invested * 0.5)

        # Delete property
        await self.bot.db.execute(
            "DELETE FROM properties WHERE guild_id = ? AND user_id = ? AND property_id = ?",
            gid, uid, p_def["id"],
        )

        # Credit refund to wallet
        await self.economy_db.modify_balance(
            gid, uid, cash_delta=refund, bank_delta=0, source=f"sell_property:{p_def['id']}"
        )

        cfg = get_guild_config(guild_id=gid)
        c_name = cfg.currency_name

        embed = discord.Embed(
            title="🏷️ Propiedad Liquidada",
            description=(
                f"Has vendido tu **{p_def['name']}** (Nivel {cur_level}).\n\n"
                f"▸ **Total Invertido:** `{invested:,} {c_name}`\n"
                f"▸ **Reembolso Recuperado (50%):** **{refund:,} {c_name}** (ingresados en tu efectivo)."
            ),
            color=discord.Color.orange(),
        )
        await interaction.response.send_message(embed=embed)

    @vender.autocomplete("propiedad")
    async def vender_autocomplete(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)
        owned_rows = await self.bot.db.fetch_all(
            "SELECT property_id, level FROM properties WHERE guild_id = ? AND user_id = ?",
            gid, uid,
        )
        owned_map = {r[0]: r[1] for r in owned_rows}
        choices = []
        for p in PROPERTY_CATALOG:
            pid = p["id"]
            if pid in owned_map:
                if current.lower() in pid.lower() or current.lower() in p["name"].lower():
                    choices.append(app_commands.Choice(name=f"{p['name']} (Nv. {owned_map[pid]})", value=pid))
        return choices[:25]


async def setup(bot: commands.Bot) -> None:
    """Discord.py cog setup entrypoint."""
    await bot.add_cog(Propiedad(bot))
