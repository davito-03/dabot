"""
cogs/eco.py - Core Economy, Banking, Daily Activities, and Market Mechanics.
Migrated from Nexo TypeScript source with full feature parity.
"""

from __future__ import annotations

import asyncio
import datetime
import math
import random
import time
from typing import Any, Optional

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy_db import (
    EconomyDB,
    InsufficientFundsError,
    CooldownActiveError,
)

from utils.economy.config import (
    get_guild_config,
    format_coin,
)

# Currency and constants
DEFAULT_CURRENCY_NAME = "langostitas"
DEFAULT_CURRENCY_EMOJI = "🦞"
CURRENCY_NAME = DEFAULT_CURRENCY_NAME
CURRENCY_EMOJI = DEFAULT_CURRENCY_EMOJI

def n(amount: int | float, guild_id: Optional[int | str] = None, cfg: Optional[Any] = None) -> str:
    """Format coins with thousands separator, symbol, and dynamic currency name."""
    if cfg is not None and hasattr(cfg, "format_n"):
        return cfg.format_n(amount)
    if guild_id is not None:
        try:
            return format_coin(amount, guild_id=guild_id)
        except Exception:
            pass
    return f"{DEFAULT_CURRENCY_EMOJI} **{int(amount):,}** {DEFAULT_CURRENCY_NAME}"


# Standard Job Activities for /eco work
JOBS_LIST = [
    {"name": "cuidar gatos del VC", "min": 80, "max": 180, "emoji": "🐱"},
    {"name": "DJ en Dabot FM", "min": 100, "max": 220, "emoji": "🎧"},
    {"name": "repartir merch anime", "min": 70, "max": 160, "emoji": "📦"},
    {"name": "moderar el chat 5 minutos", "min": 90, "max": 200, "emoji": "🛡️"},
    {"name": "clippear un clutch", "min": 110, "max": 260, "emoji": "🎬"},
    {"name": "boostear el ánimo del server", "min": 60, "max": 140, "emoji": "🚀"},
    {"name": "limpiar el canal de memes", "min": 75, "max": 170, "emoji": "🧹"},
    {"name": "pasear al gato del dueño", "min": 120, "max": 280, "emoji": "🐾"},
    {"name": "testear un parche de Fortnite", "min": 95, "max": 240, "emoji": "🎮"},
    {"name": "subir emotes nuevos", "min": 85, "max": 190, "emoji": "✨"},
]

# Fixed Deposit Plans
FIXED_DEPOSIT_PLANS = {
    3: {
        "days": 3,
        "name": "Depósito Bronce (3 Días)",
        "emoji": "🥉",
        "rate": 0.06,
        "min": 100,
        "desc": "Rentabilidad rápida del +6% tras 72 horas.",
    },
    7: {
        "days": 7,
        "name": "Depósito Plata (7 Días)",
        "emoji": "🥈",
        "rate": 0.15,
        "min": 500,
        "desc": "Excelente rendimiento del +15% tras una semana.",
    },
    14: {
        "days": 14,
        "name": "Depósito Oro (14 Días)",
        "emoji": "🥇",
        "rate": 0.35,
        "min": 1500,
        "desc": "Alto retorno quincenal del +35% garantizado.",
    },
    30: {
        "days": 30,
        "name": "Depósito Platino (30 Días)",
        "emoji": "💎",
        "rate": 0.80,
        "min": 5000,
        "desc": "Máxima rentabilidad mensual: multiplica con un +80%.",
    },
}

# Item Registry with metadata & sell prices
ITEM_CATALOG = {
    # Herramientas y Consumibles
    "candado": {"name": "Candado de Seguridad", "emoji": "🔒", "category": "herramienta", "sell": 340},
    "vpn": {"name": "VPN Encriptada", "emoji": "🕵️", "category": "herramienta", "sell": 510},
    "amuleto": {"name": "Amuleto de la Suerte", "emoji": "🍀", "category": "consumible", "sell": 640},
    "ganzua": {"name": "Ganzúa de Maestro", "emoji": "🗝️", "category": "consumible", "sell": 390},
    "kit": {"name": "Kit Hacker Avanzado", "emoji": "💻", "category": "consumible", "sell": 600},
    "cafe": {"name": "Café Caliente Expreso", "emoji": "☕", "category": "consumible", "sell": 100},
    "seguro": {"name": "Seguro Jurídico", "emoji": "📋", "category": "consumible", "sell": 475},
    "chicle": {"name": "Chicle Energético", "emoji": "🍬", "category": "consumible", "sell": 300},
    "pasta_termica": {"name": "Pasta Térmica Criogénica", "emoji": "❄️", "category": "consumible", "sell": 1250},
    # Pesca
    "cana_carbono": {"name": "Caña de Carbono", "emoji": "🎣", "category": "herramienta", "sell": 1200},
    "cana_legendaria": {"name": "Caña de Profundidades", "emoji": "✨", "category": "herramienta", "sell": 4500},
    "cebo": {"name": "Cebo Estándar", "emoji": "🪱", "category": "consumible", "sell": 40},
    "cebo_dorado": {"name": "Cebo Dorado", "emoji": "✨", "category": "consumible", "sell": 180},
    "red_pesca": {"name": "Red Marina", "emoji": "🕸️", "category": "consumible", "sell": 250},
    "pez_sardina": {"name": "Sardina Común", "emoji": "🐟", "category": "pesca", "sell": 35},
    "pez_trucha": {"name": "Trucha de Río", "emoji": "🐟", "category": "pesca", "sell": 80},
    "pez_salmon": {"name": "Salmón Plateado", "emoji": "🍣", "category": "pesca", "sell": 160},
    "pez_globo": {"name": "Pez Globo Espinoso", "emoji": "🐡", "category": "pesca", "sell": 320},
    "pez_pulpo": {"name": "Pulpo Moteado", "emoji": "🐙", "category": "pesca", "sell": 550},
    "objeto_perla": {"name": "Perla Ostraria", "emoji": "🦪", "category": "pesca", "sell": 900},
    "pez_tiburon": {"name": "Tiburón Martillo", "emoji": "🦈", "category": "pesca", "sell": 1400},
    "objeto_cofre_mar": {"name": "Cofre Sumergido", "emoji": "🪙", "category": "pesca", "sell": 2200},
    "pez_calamar_gigante": {"name": "Calamar Colosal", "emoji": "🦑", "category": "pesca", "sell": 4000},
    "objeto_bota": {"name": "Bota Vieja del Mar", "emoji": "👢", "category": "pesca", "sell": 5},
    # Caza
    "rifle": {"name": "Rifle de Caza", "emoji": "🎯", "category": "caza", "sell": 1400},
    "rifle_precision": {"name": "Rifle AWP de Precisión", "emoji": "🎯", "category": "caza", "sell": 5200},
    "camuflaje": {"name": "Traje de Camuflaje", "emoji": "🌿", "category": "caza", "sell": 1100},
    "senuelo": {"name": "Señuelo Acústico", "emoji": "🪈", "category": "consumible", "sell": 150},
    "trampa_osos": {"name": "Trampa Reforzada", "emoji": "🪤", "category": "consumible", "sell": 350},
    "presa_conejo": {"name": "Conejo Silvestre", "emoji": "🐇", "category": "caza", "sell": 45},
    "presa_pato": {"name": "Pato Salvaje", "emoji": "🦆", "category": "caza", "sell": 95},
    "presa_zorro": {"name": "Zorro Rojo", "emoji": "🦊", "category": "caza", "sell": 210},
    "presa_ciervo": {"name": "Ciervo de Montaña", "emoji": "🦌", "category": "caza", "sell": 420},
    "presa_jabali": {"name": "Jabalí Acorazado", "emoji": "🐗", "category": "caza", "sell": 750},
    "presa_oso": {"name": "Oso Pardo Feroz", "emoji": "🐻", "category": "caza", "sell": 1300},
    "presa_lobo": {"name": "Lobo Alfa", "emoji": "🐺", "category": "caza", "sell": 2100},
    "presa_fenix": {"name": "Pluma de Fénix Imperial", "emoji": "🔥", "category": "caza", "sell": 4800},
    # Táctico Asalto
    "c4": {"name": "C4 Plástico Militar", "emoji": "🧨", "category": "tactico", "sell": 6000},
    "inhibidor_emp": {"name": "Inhibidor EMP", "emoji": "📡", "category": "tactico", "sell": 5000},
    "taladro_termico": {"name": "Taladro Térmico", "emoji": "🔥", "category": "tactico", "sell": 7500},
    "furgon_blindado": {"name": "Furgón Blindado de Escape", "emoji": "🚐", "category": "tactico", "sell": 9000},
    "mascara_balistica": {"name": "Máscara Balística", "emoji": "🎭", "category": "tactico", "sell": 4000},
    "adrenalina": {"name": "Inyección de Adrenalina", "emoji": "💉", "category": "tactico", "sell": 3500},
    # Coleccionables
    "col_figura_neko": {"name": "Figura Neko Nendoroid", "emoji": "🐱", "category": "coleccion", "sell": 1200},
    "col_poster_anime": {"name": "Póster Vintage", "emoji": "🖼️", "category": "coleccion", "sell": 1000},
    "col_katana": {"name": "Katana Decorativa", "emoji": "🗡️", "category": "coleccion", "sell": 2500},
    "col_ramen_oro": {"name": "Tazón de Ramen Dorado", "emoji": "🍜", "category": "coleccion", "sell": 3000},
    "col_orejas_gato": {"name": "Diadema Orejas de Gato", "emoji": "🎀", "category": "coleccion", "sell": 1500},
    "col_peluche": {"name": "Peluche Gigante", "emoji": "🧸", "category": "coleccion", "sell": 1800},
    "corona": {"name": "Corona Real", "emoji": "👑", "category": "cosmetico", "sell": 50000},
}

# Collectibles pool for 4.5% random activity drop
COLLECTIBLES_LIST = [
    {"id": "col_figura_neko", "name": "Figura Neko Nendoroid", "emoji": "🐱"},
    {"id": "col_poster_anime", "name": "Póster Vintage", "emoji": "🖼️"},
    {"id": "col_katana", "name": "Katana Decorativa", "emoji": "🗡️"},
    {"id": "col_ramen_oro", "name": "Tazón de Ramen Dorado", "emoji": "🍜"},
    {"id": "col_orejas_gato", "name": "Diadema Orejas de Gato", "emoji": "🎀"},
    {"id": "col_peluche", "name": "Peluche Gigante", "emoji": "🧸"},
]


class Eco(commands.Cog):
    """Cog principal para el sistema de economía, finanzas y actividades."""

    __cog_name__ = "Economy"

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._transfer_cooldowns: dict[int, float] = {}

    def _check_langosta_watchdog(self, interaction: discord.Interaction, target: discord.Member, amount: int) -> Optional[str]:
        """Langosta Financial Watchdog: Detects multi-click race conditions, alts, and anomalous transfers."""
        now = time.time()
        uid = interaction.user.id

        # 1. Anti-spam / Cooldown anti-carrera (3.5s entre transferencias del mismo usuario)
        last_tx = self._transfer_cooldowns.get(uid, 0)
        if now - last_tx < 3.5:
            remaining = round(3.5 - (now - last_tx), 1)
            return f"⏳ **Langosta Watchdog:** Por favor espera **{remaining}s** antes de realizar otra transferencia (protección anti-carrera)."

        # 2. Protección contra multicuentas recientes (alts)
        sender_created = getattr(interaction.user, "created_at", None)
        if sender_created:
            now_dt = datetime.datetime.now(datetime.timezone.utc)
            age_days = (now_dt - sender_created).days
            if age_days < 3 and amount > 50000:
                return (
                    "🛡️ **Langosta Watchdog — Alerta de Seguridad:**\n"
                    "Tu cuenta de Discord fue creada hace menos de 3 días. Por motivos de seguridad y prevención de multicuentas abusivas, "
                    "las transferencias están limitadas a un máximo de **50.000 🪙** por operación."
                )

        sender_joined = getattr(interaction.user, "joined_at", None)
        if sender_joined:
            now_dt = datetime.datetime.now(datetime.timezone.utc)
            join_hours = (now_dt - sender_joined).total_seconds() / 3600.0
            if join_hours < 1.0 and amount > 100000:
                return (
                    "🛡️ **Langosta Watchdog — Alerta de Seguridad:**\n"
                    "Te has unido a este servidor hace menos de 1 hora. Las transferencias grandes están restringidas temporalmente."
                )

        # Update last tx timestamp
        self._transfer_cooldowns[uid] = now
        return None

    @property
    def economy_db(self) -> EconomyDB:
        if not hasattr(self.bot, "economy_db") or self.bot.economy_db is None:
            self.bot.economy_db = EconomyDB(self.bot.db)
        return self.bot.economy_db

    async def get_balance(self, user_id: int, guild_id: int) -> tuple[int, int]:
        balance = await self.economy_db.get_balance(guild_id, user_id)
        return int(balance["wallet"]), int(balance["bank"])

    async def update_balance(
        self, user_id: int, amount: int, mode: str = "wallet", guild_id: int | None = None
    ) -> None:
        if guild_id is None:
            return
        if mode == "wallet":
            await self.economy_db.modify_balance(
                guild_id, user_id, cash_delta=amount, source="legacy_compat"
            )
        elif mode == "bank":
            await self.economy_db.modify_balance(
                guild_id, user_id, bank_delta=amount, source="legacy_compat"
            )
        else:
            raise ValueError(f"Unsupported balance mode: {mode}")

    # Slash command group /eco
    eco_group = app_commands.Group(
        name="eco",
        description="Sistema económico Langosta: fondos, trabajos, cosecha y banca",
        guild_only=True,
    )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not interaction.guild_id:
            return True
        cmd_name = interaction.command.name if interaction.command else ""
        if cmd_name == "config":
            return True
        gid = str(interaction.guild_id)
        cfg = get_guild_config(guild_id=gid)
        if not cfg.enabled:
            embed = discord.Embed(
                title="🔴 Sistema Económico Desactivado",
                description=(
                    "El sistema de **economía** está desactivado en este servidor.\n\n"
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
    # Helper Methods
    # -------------------------------------------------------------------------

    async def _is_staff(self, interaction: discord.Interaction) -> bool:
        """Check if caller has Administrator, Manage Guild or is super owner."""
        if interaction.user.id == getattr(self.bot, "super_owner_id", 0):
            return True
        perms = interaction.permissions
        if perms.administrator or perms.manage_guild:
            return True
        return False

    async def _collect_loan_if_overdue(self, guild_id: int, user_id: int) -> dict:
        """Auto-seize available funds if a loan is overdue."""
        now_ms = int(time.time() * 1000)
        row = await self.bot.db.fetch(
            "SELECT principal, owed, rate, due_at, last_penalty_at FROM loans WHERE guild_id = ? AND user_id = ?",
            str(guild_id), str(user_id)
        )
        if not row:
            return {"paid": 0, "owed": 0, "overdue": False}

        principal, owed, rate, due_at, last_penalty = row[0], row[1], row[2], row[3], row[4]
        if now_ms <= due_at:
            return {"paid": 0, "owed": owed, "overdue": False}

        # Compound interest every 12 hours overdue (+8%, max 3x principal)
        period_ms = 12 * 3600 * 1000
        from_ms = max(last_penalty, due_at)
        periods = (now_ms - from_ms) // period_ms
        if periods > 0:
            cap = principal * 3
            for _ in range(int(periods)):
                if owed < cap:
                    owed = min(cap, math.ceil(owed * 1.08))
            last_penalty = from_ms + periods * period_ms
            await self.bot.db.execute(
                "UPDATE loans SET owed = ?, last_penalty_at = ? WHERE guild_id = ? AND user_id = ?",
                owed, last_penalty, str(guild_id), str(user_id)
            )

        # Seize available funds
        bal = await self.economy_db.get_balance(guild_id, user_id)
        available = bal["wallet"] + bal["bank"]
        if available <= 0:
            return {"paid": 0, "owed": owed, "overdue": True}

        seized = min(available, owed)
        from_wallet = min(bal["wallet"], seized)
        from_bank = seized - from_wallet

        await self.economy_db.modify_balance(
            guild_id, user_id,
            cash_delta=-from_wallet,
            bank_delta=-from_bank,
            source="loan_auto_seizure",
            allow_negative=False
        )

        new_owed = owed - seized
        if new_owed <= 0:
            await self.bot.db.execute(
                "DELETE FROM loans WHERE guild_id = ? AND user_id = ?",
                str(guild_id), str(user_id)
            )
        else:
            await self.bot.db.execute(
                "UPDATE loans SET owed = ? WHERE guild_id = ? AND user_id = ?",
                new_owed, str(guild_id), str(user_id)
            )

        return {"paid": seized, "owed": max(0, new_owed), "overdue": True}

    async def _check_activity_drop(self, guild_id: int, user_id: int) -> Optional[dict]:
        """4.5% chance to find a collectible item during work, daily, fishing, etc."""
        if random.random() * 100 < 4.5:
            item = random.choice(COLLECTIBLES_LIST)
            await self.economy_db.give_item(guild_id, user_id, item["id"], 1)
            return item
        return None

    # -------------------------------------------------------------------------
    # 1. /eco bal
    # -------------------------------------------------------------------------
    @eco_group.command(name="bal", description="Consulta el saldo de cartera y banco")
    @app_commands.describe(usuario="Usuario a consultar (por defecto tú)")
    async def bal(self, interaction: discord.Interaction, usuario: Optional[discord.Member] = None) -> None:
        target = usuario or interaction.user
        gid = interaction.guild_id

        # Loan auto-seizure check on caller
        seized_info = await self._collect_loan_if_overdue(gid, interaction.user.id)

        bal = await self.economy_db.get_balance(gid, target.id)

        # Check fixed deposits
        dep_row = await self.bot.db.fetch(
            "SELECT COALESCE(SUM(amount), 0) FROM bank_fixed_deposits WHERE guild_id = ? AND user_id = ? AND claimed = 0",
            str(gid), str(target.id)
        )
        locked_deposits = dep_row[0] if dep_row else 0

        # Check cosmetic title
        title_row = await self.bot.db.fetch(
            "SELECT equipped_title FROM user_title_equipped WHERE guild_id = ? AND user_id = ?",
            str(gid), str(target.id)
        )
        title_prefix = f"[{title_row[0]}] " if title_row and title_row[0] else ""

        # Check crown item
        has_crown = await self.economy_db.has_item(gid, target.id, "corona")
        crown_str = " 👑" if has_crown else ""

        cfg = get_guild_config(guild_id=gid)
        c_name = cfg.currency_name

        embed = discord.Embed(
            title=f"{title_prefix}{c_name.capitalize()} de {target.display_name}{crown_str}",
            color=discord.Color.gold(),
        )
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(name="Cartera", value=n(bal["wallet"], gid, cfg), inline=True)
        embed.add_field(name="Banco", value=n(bal["bank"], gid, cfg), inline=True)
        embed.add_field(name="Total", value=n(bal["total"], gid, cfg), inline=True)

        if locked_deposits > 0:
            embed.add_field(name="🔒 Plazo Fijo", value=n(locked_deposits, gid, cfg), inline=True)

        if seized_info["paid"] > 0 and target.id == interaction.user.id:
            embed.set_footer(text=f"El banco cobró {seized_info['paid']:,} {c_name} de un préstamo impagado.")

        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 2. /eco perfil
    # -------------------------------------------------------------------------
    @eco_group.command(name="perfil", description="Perfil económico, estadísticas y rachas")
    @app_commands.describe(usuario="Usuario a consultar")
    async def perfil(self, interaction: discord.Interaction, usuario: Optional[discord.Member] = None) -> None:
        target = usuario or interaction.user
        gid = interaction.guild_id

        seized_info = await self._collect_loan_if_overdue(gid, interaction.user.id)
        bal = await self.economy_db.get_balance(gid, target.id)

        # Get earned and lost
        row = await self.bot.db.fetch(
            "SELECT earned, lost, daily_streak, jailed_until FROM economy WHERE guild_id = ? AND user_id = ?",
            str(gid), str(target.id)
        )
        earned = row[0] if row else 0
        lost = row[1] if row else 0
        streak = row[2] if row else 0
        jailed_until = row[3] if row else 0

        # Fixed deposits
        dep_row = await self.bot.db.fetch(
            "SELECT COALESCE(SUM(amount), 0) FROM bank_fixed_deposits WHERE guild_id = ? AND user_id = ? AND claimed = 0",
            str(gid), str(target.id)
        )
        locked_deposits = dep_row[0] if dep_row else 0

        # Title
        title_row = await self.bot.db.fetch(
            "SELECT equipped_title FROM user_title_equipped WHERE guild_id = ? AND user_id = ?",
            str(gid), str(target.id)
        )
        title_str = title_row[0] if title_row and title_row[0] else None

        is_premium = await self.bot.db.is_guild_premium(interaction.guild, self.bot)
        embed = discord.Embed(
            title=f"Perfil Económico · {target.display_name}",
            color=discord.Color.gold() if is_premium else discord.Color.blue(),
        )
        if is_premium:
            embed.description = "⭐ **Servidor Premium** · +25% de XP y Ganancias de Economía"
        embed.set_thumbnail(url=target.display_avatar.url)
        if title_str:
            embed.add_field(name="🎖️ Título Cosmético", value=f"**{title_str}**", inline=False)

        cfg = get_guild_config(guild_id=gid)
        c_name = cfg.currency_name

        embed.add_field(name="Cartera", value=n(bal["wallet"], gid, cfg), inline=True)
        embed.add_field(name="Banco", value=n(bal["bank"], gid, cfg), inline=True)
        embed.add_field(name="Total", value=n(bal["total"], gid, cfg), inline=True)
        embed.add_field(name="Ganado Total", value=n(earned, gid, cfg), inline=True)
        embed.add_field(name="Perdido Total", value=n(lost, gid, cfg), inline=True)
        embed.add_field(name="Racha Daily", value=f"🔥 **{streak}** días", inline=True)

        if locked_deposits > 0:
            embed.add_field(name="🔒 Plazo Fijo", value=n(locked_deposits, gid, cfg), inline=True)

        # Crypto miner rig
        miner_row = await self.bot.db.fetch(
            "SELECT rig_tier FROM crypto_miners WHERE guild_id = ? AND user_id = ?",
            str(gid), str(target.id)
        )
        if miner_row:
            embed.add_field(name="⛏️ Rig Minero", value=f"Tier {miner_row[0]}", inline=True)

        # Jail
        now_ms = int(time.time() * 1000)
        if jailed_until > now_ms:
            rem_sec = int((jailed_until - now_ms) / 1000)
            embed.add_field(name="🚨 Calabozo", value=f"<t:{int(jailed_until/1000)}:R> ({rem_sec}s)", inline=False)

        # Active Loan
        loan_row = await self.bot.db.fetch(
            "SELECT principal, owed, due_at FROM loans WHERE guild_id = ? AND user_id = ?",
            str(gid), str(target.id)
        )
        if loan_row:
            owed = loan_row[1]
            due_at = loan_row[2]
            overdue = now_ms > due_at
            status = "⚠️ IMPAGADO" if overdue else f"Vence <t:{int(due_at/1000)}:R>"
            embed.add_field(name="Préstamo Bancario", value=f"Debe {n(owed, gid, cfg)} · {status}", inline=False)

        if seized_info["paid"] > 0 and target.id == interaction.user.id:
            embed.set_footer(text=f"El banco cobró {seized_info['paid']:,} {c_name} de un préstamo impagado.")

        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 3. /eco work
    # -------------------------------------------------------------------------
    @eco_group.command(name="work", description="Trabaja en un oficio del servidor (~30 min de cooldown)")
    async def work(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        # Jail check
        is_jailed, rem = await self.economy_db.check_jail(gid, uid)
        if is_jailed:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="🚨 Calabozo",
                    description=f"Estás bajo arresto por actividades ilícitas. Quedan **{int(rem)}s**.\nUsa `/eco usar item:cafe` para salir.",
                    color=discord.Color.red(),
                ),
                ephemeral=True,
            )
            return

        # Check if chicle in inventory allows bypass
        has_chicle = await self.economy_db.take_item(gid, uid, "chicle", 1)
        if not has_chicle:
            ready, rem_cd = await self.economy_db.check_cooldown(gid, uid, "work", 1800)
            if not ready:
                mins = math.ceil(rem_cd / 60)
                await interaction.response.send_message(
                    embed=discord.Embed(
                        title="⏳ Tómate un descanso",
                        description=f"Ya has trabajado hace poco. Podrás volver a trabajar en **{mins} minuto(s)**.",
                        color=discord.Color.orange(),
                    ),
                    ephemeral=True,
                )
                return
        else:
            await self.economy_db.set_cooldown(gid, uid, "work", 0)

        job = random.choice(JOBS_LIST)
        base_pay = random.randint(job["min"], job["max"])

        # Career bonus from user_jobs
        bonus_mult = 1.0
        job_record = await self.economy_db.get_user_job(gid, uid)
        if job_record:
            jid = job_record["job_id"]
            if jid == "granjero":
                bonus_mult += 0.15
            elif jid == "programador":
                bonus_mult += 0.20
            elif jid == "cocinero":
                bonus_mult += 0.15
            elif jid == "magnate":
                bonus_mult += 0.10

        # Work boost until check
        now_ms = int(time.time() * 1000)
        boost_row = await self.bot.db.fetch(
            "SELECT work_boost_until FROM economy WHERE guild_id = ? AND user_id = ?",
            str(gid), str(uid)
        )
        if boost_row and boost_row[0] and boost_row[0] > now_ms:
            bonus_mult += 0.35

        # Premium guild bonus
        is_premium = await self.bot.db.is_guild_premium(interaction.guild, self.bot)
        if is_premium:
            bonus_mult += 0.25

        final_pay = int(base_pay * bonus_mult)

        await self.economy_db.set_cooldown(gid, uid, "work", 1800)
        bal = await self.economy_db.modify_balance(gid, uid, cash_delta=final_pay, bank_delta=0, source="work")

        drop = await self._check_activity_drop(gid, uid)

        embed = discord.Embed(
            title="💼 Jornada Laboral",
            description=f"{job['emoji']} Has trabajado de **{job['name']}**.",
            color=discord.Color.green(),
        )
        embed.add_field(name="Cobro", value=n(final_pay, gid), inline=True)
        embed.add_field(name="Cartera", value=n(bal["wallet"], gid), inline=True)

        if drop:
            embed.add_field(
                name="✨ ¡Coleccionable encontrado!",
                value=f"¡Has conseguido: {drop['emoji']} **{drop['name']}**!",
                inline=False,
            )

        if has_chicle:
            embed.set_footer(text="Consumiste 1x Chicle Energético para saltarte el descanso.")
        elif is_premium:
            embed.set_footer(text="⭐ Servidor Premium: +25% de bonus salarial activo")

        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 4. /eco extra
    # -------------------------------------------------------------------------
    @eco_group.command(name="extra", description="Horas extras de trabajo remuneradas (~10 min de cooldown)")
    async def extra(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        is_jailed, rem = await self.economy_db.check_jail(gid, uid)
        if is_jailed:
            await interaction.response.send_message(
                embed=discord.Embed(title="🚨 Calabozo", description=f"Estás en el calabozo ({int(rem)}s).", color=discord.Color.red()),
                ephemeral=True
            )
            return

        ready, rem_cd = await self.economy_db.check_cooldown(gid, uid, "overtime", 600)
        if not ready:
            mins = math.ceil(rem_cd / 60)
            await interaction.response.send_message(
                embed=discord.Embed(title="⏳ Espera", description=f"Debes esperar **{mins} minuto(s)** para otro turno extra.", color=discord.Color.orange()),
                ephemeral=True
            )
            return

        job = random.choice(JOBS_LIST)
        pay = int(random.randint(job["min"], job["max"]) * 0.45)

        await self.economy_db.set_cooldown(gid, uid, "overtime", 600)
        bal = await self.economy_db.modify_balance(gid, uid, cash_delta=pay, bank_delta=0, source="work_extra")
        drop = await self._check_activity_drop(gid, uid)

        embed = discord.Embed(
            title="⏱️ Horas Extraordinarias",
            description=f"{job['emoji']} Turno extra de **{job['name']}**.",
            color=discord.Color.green(),
        )
        embed.add_field(name="Cobro", value=n(pay, gid), inline=True)
        embed.add_field(name="Cartera", value=n(bal["wallet"], gid), inline=True)
        if drop:
            embed.add_field(name="✨ ¡Coleccionable encontrado!", value=f"{drop['emoji']} **{drop['name']}**", inline=False)

        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 5. /eco daily
    # -------------------------------------------------------------------------
    @eco_group.command(name="daily", description="Reclama tu recompensa diaria e intereses bancarios")
    async def daily(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        is_jailed, rem = await self.economy_db.check_jail(gid, uid)
        if is_jailed:
            await interaction.response.send_message(
                embed=discord.Embed(title="🚨 Calabozo", description="Los presos no pueden cobrar recompensas diarias.", color=discord.Color.red()),
                ephemeral=True
            )
            return

        try:
            streak_res = await self.economy_db.check_and_update_daily_streak(gid, uid)
        except CooldownActiveError as e:
            hours = math.ceil(e.remaining_seconds / 3600)
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="⏳ Ya has cobrado hoy",
                    description=f"Vuelve en aproximadamente **{hours} hora(s)** para tu próximo diario.",
                    color=discord.Color.orange(),
                ),
                ephemeral=True,
            )
            return

        if isinstance(streak_res, (tuple, list)):
            can_claim, remaining, streak = streak_res
            if not can_claim:
                hours = math.ceil(remaining / 3600)
                await interaction.response.send_message(
                    embed=discord.Embed(
                        title="⏳ Ya has cobrado hoy",
                        description=f"Vuelve en aproximadamente **{hours} hora(s)** para tu próximo diario.",
                        color=discord.Color.orange(),
                    ),
                    ephemeral=True,
                )
                return
        elif isinstance(streak_res, dict):
            streak = streak_res.get("streak", 1)
        else:
            streak = 1
        pay = 400 + streak * 40 + random.randint(0, 120)
        is_premium = await self.bot.db.is_guild_premium(interaction.guild, self.bot)
        if is_premium:
            pay = int(pay * 1.25)

        bal = await self.economy_db.get_balance(gid, uid)
        interest = int(bal["bank"] * 0.02)

        new_bal = await self.economy_db.modify_balance(
            gid, uid,
            cash_delta=pay,
            bank_delta=interest,
            source="daily_reward"
        )
        drop = await self._check_activity_drop(gid, uid)

        embed = discord.Embed(
            title="🌅 Recompensa Diaria",
            description=f"¡Racha de **{streak}** día(s) consecutivos!",
            color=discord.Color.gold(),
        )
        embed.add_field(name="Paga", value=n(pay, gid), inline=True)
        embed.add_field(name="Interés Banco (+2%)", value=n(interest, gid) if interest > 0 else "—", inline=True)
        embed.add_field(name="Cartera", value=n(new_bal["wallet"], gid), inline=True)
        if drop:
            embed.add_field(name="✨ ¡Coleccionable encontrado!", value=f"{drop['emoji']} **{drop['name']}**", inline=False)
        if is_premium:
            embed.set_footer(text="⭐ Servidor Premium: +25% de bonus en tu recompensa diaria")

        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 6. /eco weekly
    # -------------------------------------------------------------------------
    @eco_group.command(name="weekly", description="Reclama tu subsidio semanal del servidor (cada 6 días)")
    async def weekly(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        is_jailed, rem = await self.economy_db.check_jail(gid, uid)
        if is_jailed:
            await interaction.response.send_message(embed=discord.Embed(title="🚨 Calabozo", description="Estás en el calabozo.", color=discord.Color.red()), ephemeral=True)
            return

        ready, rem_cd = await self.economy_db.check_cooldown(gid, uid, "weekly", 518400)
        if not ready:
            days = math.ceil(rem_cd / 86400)
            await interaction.response.send_message(
                embed=discord.Embed(title="⏳ Subsidio Semanal", description=f"Disponible en **{days} día(s)**.", color=discord.Color.orange()),
                ephemeral=True
            )
            return

        pay = 1800 + random.randint(0, 700)
        await self.economy_db.set_cooldown(gid, uid, "weekly", 518400)
        bal = await self.economy_db.modify_balance(gid, uid, cash_delta=pay, bank_delta=0, source="weekly_reward")
        drop = await self._check_activity_drop(gid, uid)

        embed = discord.Embed(title="📅 Paga Semanal", color=discord.Color.purple())
        embed.add_field(name="Cobro", value=n(pay, gid), inline=True)
        embed.add_field(name="Cartera", value=n(bal["wallet"], gid), inline=True)
        if drop:
            embed.add_field(name="✨ ¡Coleccionable encontrado!", value=f"{drop['emoji']} **{drop['name']}**", inline=False)

        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 7. /eco pescar
    # -------------------------------------------------------------------------
    @eco_group.command(name="pescar", description="Lanza la caña para pescar peces, perlas y tesoros submarinos")
    @app_commands.describe(cana="Caña de pescar a utilizar", cebo="Cebo o red marina para aumentar la suerte")
    async def pescar(
        self,
        interaction: discord.Interaction,
        cana: Optional[str] = None,
        cebo: Optional[str] = None,
    ) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        is_jailed, rem = await self.economy_db.check_jail(gid, uid)
        if is_jailed:
            await interaction.response.send_message(embed=discord.Embed(title="🚨 Calabozo", description="No puedes pescar desde el calabozo.", color=discord.Color.red()), ephemeral=True)
            return

        ready, rem_cd = await self.economy_db.check_cooldown(gid, uid, "fish", 900)
        if not ready:
            mins = math.ceil(rem_cd / 60)
            await interaction.response.send_message(
                embed=discord.Embed(title="🎣 Aguas en calma", description=f"Los peces están asustados. Vuelve en **{mins} minuto(s)**.", color=discord.Color.orange()),
                ephemeral=True
            )
            return

        bonus_luck = 0
        used_notes = []

        # Validate or auto-select rod
        chosen_rod = cana
        if chosen_rod and chosen_rod != "basica":
            has_rod = await self.economy_db.has_item(gid, uid, chosen_rod)
            if not has_rod:
                await interaction.response.send_message(embed=discord.Embed(title="❌ Sin caña", description=f"No posees **{chosen_rod}** en tu inventario.", color=discord.Color.red()), ephemeral=True)
                return
            if chosen_rod == "cana_legendaria":
                bonus_luck += 32
                used_notes.append("Caña de Profundidades (+32)")
            elif chosen_rod == "cana_carbono":
                bonus_luck += 16
                used_notes.append("Caña de Carbono (+16)")
        elif not chosen_rod:
            if await self.economy_db.has_item(gid, uid, "cana_legendaria"):
                bonus_luck += 32
                used_notes.append("Caña de Profundidades (+32)")
            elif await self.economy_db.has_item(gid, uid, "cana_carbono"):
                bonus_luck += 16
                used_notes.append("Caña de Carbono (+16)")

        # Validate or auto-select bait
        has_net = False
        chosen_bait = cebo
        if chosen_bait and chosen_bait != "ninguno":
            has_b = await self.economy_db.take_item(gid, uid, chosen_bait, 1)
            if not has_b:
                await interaction.response.send_message(embed=discord.Embed(title="❌ Sin cebo", description=f"No tienes **{chosen_bait}**.", color=discord.Color.red()), ephemeral=True)
                return
            if chosen_bait == "cebo_dorado":
                bonus_luck += 40
                used_notes.append("Cebo Dorado (+40)")
            elif chosen_bait == "cebo":
                bonus_luck += 18
                used_notes.append("Cebo Estándar (+18)")
            elif chosen_bait == "red_pesca":
                has_net = True
                used_notes.append("Red Marina (x2-4 capturas)")
        elif not chosen_bait:
            if await self.economy_db.take_item(gid, uid, "red_pesca", 1):
                has_net = True
                used_notes.append("Red Marina (x2-4 capturas)")
            elif await self.economy_db.take_item(gid, uid, "cebo_dorado", 1):
                bonus_luck += 40
                used_notes.append("Cebo Dorado (+40)")
            elif await self.economy_db.take_item(gid, uid, "cebo", 1):
                bonus_luck += 18
                used_notes.append("Cebo Estándar (+18)")

        # Career Pescador bonus (+25% luck)
        job_rec = await self.economy_db.get_user_job(gid, uid)
        if job_rec and job_rec["job_id"] == "pescador":
            bonus_luck += 25
            used_notes.append("Oficio Pescador (+25)")

        await self.economy_db.set_cooldown(gid, uid, "fish", 900)

        num_catches = random.randint(2, 4) if has_net else 1
        catches = []

        for _ in range(num_catches):
            if random.random() * 100 < min(50, bonus_luck):
                roll = random.randint(70, 115) + (bonus_luck // 4)
            else:
                roll = random.randint(1, 80)

            drop_id = "pez_sardina"
            if roll >= 115:
                drop_id = "pez_calamar_gigante"
            elif roll >= 102:
                drop_id = "objeto_cofre_mar"
            elif roll >= 90:
                drop_id = "pez_tiburon"
            elif roll >= 78:
                drop_id = "objeto_perla"
            elif roll >= 65:
                drop_id = "pez_pulpo"
            elif roll >= 50:
                drop_id = "pez_globo"
            elif roll >= 35:
                drop_id = "pez_salmon"
            elif roll >= 18:
                drop_id = "pez_trucha"
            elif roll < 8:
                drop_id = "objeto_bota"

            await self.economy_db.give_item(gid, uid, drop_id, 1)
            item_def = ITEM_CATALOG.get(drop_id, {"name": drop_id, "emoji": "🐟", "sell": 10})
            catches.append(item_def)

        extra_coins = random.randint(15, 45)
        bal = await self.economy_db.modify_balance(gid, uid, cash_delta=extra_coins, bank_delta=0, source="fish")
        drop = await self._check_activity_drop(gid, uid)

        lines = [f"• {c['emoji']} **{c['name']}** (Venta: {c['sell']} 🪙)" for c in catches]
        gear_txt = f"\n*Equipo: {', '.join(used_notes)}*" if used_notes else ""

        embed = discord.Embed(
            title="🎣 Salida de Pesca",
            description=f"¡Has lanzado el sedal al agua!{gear_txt}\n\n" + "\n".join(lines),
            color=discord.Color.teal(),
        )
        embed.add_field(name="Recompensa Extra", value=n(extra_coins), inline=True)
        embed.add_field(name="Cartera", value=n(bal["wallet"]), inline=True)
        if drop:
            embed.add_field(name="✨ ¡Coleccionable encontrado!", value=f"{drop['emoji']} **{drop['name']}**", inline=False)

        await interaction.response.send_message(embed=embed)

    @pescar.autocomplete("cana")
    async def pescar_cana_ac(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        inv = await self.economy_db.get_inventory(interaction.guild_id, interaction.user.id)
        choices = [app_commands.Choice(name="🎣 Caña Básica (Estándar)", value="basica")]
        if inv.get("cana_carbono", 0) > 0:
            choices.append(app_commands.Choice(name="🎣 Caña de Carbono (+16 suerte)", value="cana_carbono"))
        if inv.get("cana_legendaria", 0) > 0:
            choices.append(app_commands.Choice(name="✨ Caña de Profundidades (+32 suerte)", value="cana_legendaria"))
        return [c for c in choices if current.lower() in c.name.lower()]

    @pescar.autocomplete("cebo")
    async def pescar_cebo_ac(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        inv = await self.economy_db.get_inventory(interaction.guild_id, interaction.user.id)
        choices = [app_commands.Choice(name="🚫 Sin cebo extra", value="ninguno")]
        if inv.get("cebo", 0) > 0:
            choices.append(app_commands.Choice(name=f"🪱 Cebo Estándar (x{inv['cebo']})", value="cebo"))
        if inv.get("cebo_dorado", 0) > 0:
            choices.append(app_commands.Choice(name=f"✨ Cebo Dorado (x{inv['cebo_dorado']})", value="cebo_dorado"))
        if inv.get("red_pesca", 0) > 0:
            choices.append(app_commands.Choice(name=f"🕸️ Red Marina (x{inv['red_pesca']})", value="red_pesca"))
        return [c for c in choices if current.lower() in c.name.lower()]

    # -------------------------------------------------------------------------
    # 8. /eco cazar
    # -------------------------------------------------------------------------
    @eco_group.command(name="cazar", description="Adéntrate en los arrecifes marinos para cazar presas y fieras")
    @app_commands.describe(arma="Arma de caza", trampa="Trampa o señuelo acústico")
    async def cazar(
        self,
        interaction: discord.Interaction,
        arma: Optional[str] = None,
        trampa: Optional[str] = None,
    ) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        is_jailed, rem = await self.economy_db.check_jail(gid, uid)
        if is_jailed:
            await interaction.response.send_message(embed=discord.Embed(title="🚨 Calabozo", description="No puedes cazar desde la celda.", color=discord.Color.red()), ephemeral=True)
            return

        ready, rem_cd = await self.economy_db.check_cooldown(gid, uid, "hunt", 1200)
        if not ready:
            mins = math.ceil(rem_cd / 60)
            await interaction.response.send_message(embed=discord.Embed(title="🌲 Bosque en silencio", description=f"Vuelve en **{mins} minuto(s)**.", color=discord.Color.orange()), ephemeral=True)
            return

        bonus_luck = 0
        used_notes = []

        chosen_weapon = arma
        if chosen_weapon and chosen_weapon != "basica":
            has_w = await self.economy_db.has_item(gid, uid, chosen_weapon)
            if not has_w:
                await interaction.response.send_message(embed=discord.Embed(title="❌ Sin arma", description=f"No tienes **{chosen_weapon}**.", color=discord.Color.red()), ephemeral=True)
                return
            if chosen_weapon == "rifle_precision":
                bonus_luck += 32
                used_notes.append("Rifle de Precisión (+32)")
            elif chosen_weapon == "rifle":
                bonus_luck += 16
                used_notes.append("Rifle de Caza (+16)")
        elif not chosen_weapon:
            if await self.economy_db.has_item(gid, uid, "rifle_precision"):
                bonus_luck += 32
                used_notes.append("Rifle de Precisión (+32)")
            elif await self.economy_db.has_item(gid, uid, "rifle"):
                bonus_luck += 16
                used_notes.append("Rifle de Caza (+16)")

        if await self.economy_db.has_item(gid, uid, "camuflaje"):
            bonus_luck += 14
            used_notes.append("Camuflaje (+14)")

        chosen_trap = trampa
        if chosen_trap and chosen_trap != "ninguna":
            has_t = await self.economy_db.take_item(gid, uid, chosen_trap, 1)
            if not has_t:
                await interaction.response.send_message(embed=discord.Embed(title="❌ Sin trampa", description=f"No tienes **{chosen_trap}**.", color=discord.Color.red()), ephemeral=True)
                return
            if chosen_trap == "trampa_osos":
                bonus_luck += 45
                used_notes.append("Trampa Reforzada (+45)")
            elif chosen_trap == "senuelo":
                bonus_luck += 25
                used_notes.append("Señuelo Acústico (+25)")
        elif not chosen_trap:
            if await self.economy_db.take_item(gid, uid, "trampa_osos", 1):
                bonus_luck += 45
                used_notes.append("Trampa Reforzada (+45)")
            elif await self.economy_db.take_item(gid, uid, "senuelo", 1):
                bonus_luck += 25
                used_notes.append("Señuelo Acústico (+25)")

        # Career Granjero bonus (+20% hunt)
        job_rec = await self.economy_db.get_user_job(gid, uid)
        if job_rec and job_rec["job_id"] == "granjero":
            bonus_luck += 20
            used_notes.append("Oficio Granjero (+20)")

        await self.economy_db.set_cooldown(gid, uid, "hunt", 1200)

        if random.random() * 100 < min(50, bonus_luck):
            roll = random.randint(65, 115) + (bonus_luck // 4)
        else:
            roll = random.randint(1, 80)

        drop_id = "presa_conejo"
        if roll >= 115:
            drop_id = "presa_fenix"
        elif roll >= 100:
            drop_id = "presa_lobo"
        elif roll >= 85:
            drop_id = "presa_oso"
        elif roll >= 70:
            drop_id = "presa_jabali"
        elif roll >= 50:
            drop_id = "presa_ciervo"
        elif roll >= 30:
            drop_id = "presa_zorro"
        elif roll >= 15:
            drop_id = "presa_pato"

        await self.economy_db.give_item(gid, uid, drop_id, 1)
        item_def = ITEM_CATALOG.get(drop_id, {"name": drop_id, "emoji": "🏹", "sell": 20})

        extra_coins = random.randint(20, 60)
        bal = await self.economy_db.modify_balance(gid, uid, cash_delta=extra_coins, bank_delta=0, source="hunt")
        drop = await self._check_activity_drop(gid, uid)

        gear_txt = f"\n*Equipo: {', '.join(used_notes)}*" if used_notes else ""
        embed = discord.Embed(
            title="🏹 Expedición de Caza",
            description=f"¡Has rastreado el bosque salvaje!{gear_txt}\n\n• {item_def['emoji']} **{item_def['name']}** (Venta: {item_def['sell']} 🪙)",
            color=discord.Color.dark_green(),
        )
        embed.add_field(name="Recompensa Extra", value=n(extra_coins), inline=True)
        embed.add_field(name="Cartera", value=n(bal["wallet"]), inline=True)
        if drop:
            embed.add_field(name="✨ ¡Coleccionable encontrado!", value=f"{drop['emoji']} **{drop['name']}**", inline=False)

        await interaction.response.send_message(embed=embed)

    @cazar.autocomplete("arma")
    async def cazar_arma_ac(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        inv = await self.economy_db.get_inventory(interaction.guild_id, interaction.user.id)
        choices = [app_commands.Choice(name="🏹 Caza Tradicional (Básica)", value="basica")]
        if inv.get("rifle", 0) > 0:
            choices.append(app_commands.Choice(name="🎯 Rifle de Caza (+16)", value="rifle"))
        if inv.get("rifle_precision", 0) > 0:
            choices.append(app_commands.Choice(name="🎯 Rifle AWP de Precisión (+32)", value="rifle_precision"))
        return [c for c in choices if current.lower() in c.name.lower()]

    @cazar.autocomplete("trampa")
    async def cazar_trampa_ac(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        inv = await self.economy_db.get_inventory(interaction.guild_id, interaction.user.id)
        choices = [app_commands.Choice(name="🚫 Sin trampa ni señuelo", value="ninguna")]
        if inv.get("senuelo", 0) > 0:
            choices.append(app_commands.Choice(name=f"🪈 Señuelo Acústico (x{inv['senuelo']})", value="senuelo"))
        if inv.get("trampa_osos", 0) > 0:
            choices.append(app_commands.Choice(name=f"🪤 Trampa Reforzada (x{inv['trampa_osos']})", value="trampa_osos"))
        return [c for c in choices if current.lower() in c.name.lower()]

    # -------------------------------------------------------------------------
    # 9. /eco mendigar
    # -------------------------------------------------------------------------
    @eco_group.command(name="mendigar", description="Pide limosna a los miembros del servidor (~5 min de cooldown)")
    async def mendigar(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        is_jailed, rem = await self.economy_db.check_jail(gid, uid)
        if is_jailed:
            await interaction.response.send_message(embed=discord.Embed(title="🚨 Calabozo", description="Estás bajo arresto.", color=discord.Color.red()), ephemeral=True)
            return

        ready, rem_cd = await self.economy_db.check_cooldown(gid, uid, "beg", 300)
        if not ready:
            mins = math.ceil(rem_cd / 60)
            await interaction.response.send_message(embed=discord.Embed(title="⏳ Espera", description=f"Vuelve a pedir en **{mins} minuto(s)**.", color=discord.Color.orange()), ephemeral=True)
            return

        await self.economy_db.set_cooldown(gid, uid, "beg", 300)

        if random.random() * 100 < 35:
            pay = random.randint(15, 80)
            bal = await self.economy_db.modify_balance(gid, uid, cash_delta=pay, bank_delta=0, source="beg")
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="🙏 Caridad recibida",
                    description=f"Un transeúnte generoso te ha dado {n(pay)}.\nCartera: {n(bal['wallet'])}",
                    color=discord.Color.green(),
                )
            )
        else:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="💨 Nadie se detiene",
                    description="Te han mirado con indiferencia y han seguido de largo.",
                    color=discord.Color.dark_grey(),
                )
            )

    # -------------------------------------------------------------------------
    # 10. /eco pagar
    # -------------------------------------------------------------------------
    @eco_group.command(name="pagar", description="Transfiere fondos o monedas a otro usuario")
    @app_commands.describe(usuario="Destinatario de la transferencia", cantidad="Cantidad de monedas")
    async def pagar(self, interaction: discord.Interaction, usuario: discord.Member, cantidad: int) -> None:
        gid = interaction.guild_id
        if usuario.id == interaction.user.id or usuario.bot:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Error", description="No puedes transferir fondos a ti mismo ni a un bot.", color=discord.Color.red()), ephemeral=True)
            return

        if cantidad <= 0:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Error", description="La cantidad debe ser mayor que 0.", color=discord.Color.red()), ephemeral=True)
            return

        watchdog_err = self._check_langosta_watchdog(interaction, usuario, cantidad)
        if watchdog_err:
            await interaction.response.send_message(
                embed=discord.Embed(title="🛡️ Langosta Watchdog", description=watchdog_err, color=discord.Color.orange()),
                ephemeral=True
            )
            return

        try:
            res = await self.economy_db.transfer(gid, interaction.user.id, usuario.id, cantidad)
            embed = discord.Embed(title="💸 Transferencia Exitosa", color=discord.Color.green())
            embed.description = f"{interaction.user.mention} ➔ {usuario.mention}"
            embed.add_field(name="Cantidad Enviada", value=n(cantidad, gid), inline=True)
            embed.add_field(name="Tu Cartera", value=n(res["sender"]["wallet"], gid), inline=True)
            await interaction.response.send_message(embed=embed)
        except InsufficientFundsError:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Fondos Insuficientes", description=f"No tienes suficientes monedas en cartera para enviar {n(cantidad, gid)}.", color=discord.Color.red()), ephemeral=True)

    # -------------------------------------------------------------------------
    # 11. /eco depositar
    # -------------------------------------------------------------------------
    @eco_group.command(name="depositar", description="Ingresa fondos de tu cartera al banco (-1 para todo)")
    @app_commands.describe(cantidad="Cantidad a ingresar (-1 o total para todo)")
    async def depositar(self, interaction: discord.Interaction, cantidad: int) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        bal = await self.economy_db.get_balance(gid, uid)
        amt = bal["wallet"] if cantidad < 0 else cantidad

        if amt <= 0 or bal["wallet"] < amt:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Error", description=f"No dispones de suficientes fondos en cartera ({n(bal['wallet'], gid)}).", color=discord.Color.red()), ephemeral=True)
            return

        res = await self.economy_db.deposit(gid, uid, amt)
        embed = discord.Embed(title="🏦 Depósito Bancario", description=f"Has ingresado {n(amt, gid)} en el banco.", color=discord.Color.green())
        embed.add_field(name="Cartera", value=n(res["wallet"], gid), inline=True)
        embed.add_field(name="Banco", value=n(res["bank"], gid), inline=True)
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 12. /eco retirar
    # -------------------------------------------------------------------------
    @eco_group.command(name="retirar", description="Retira fondos del banco a tu cartera (-1 para todo)")
    @app_commands.describe(cantidad="Cantidad a retirar (-1 para todo)")
    async def retirar(self, interaction: discord.Interaction, cantidad: int) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        bal = await self.economy_db.get_balance(gid, uid)
        amt = bal["bank"] if cantidad < 0 else cantidad

        if amt <= 0 or bal["bank"] < amt:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Error", description=f"No dispones de suficientes fondos en el banco ({n(bal['bank'], gid)}).", color=discord.Color.red()), ephemeral=True)
            return

        res = await self.economy_db.withdraw(gid, uid, amt)
        embed = discord.Embed(title="🏧 Retiro Bancario", description=f"Has retirado {n(amt, gid)} del banco.", color=discord.Color.green())
        embed.add_field(name="Cartera", value=n(res["wallet"], gid), inline=True)
        embed.add_field(name="Banco", value=n(res["bank"], gid), inline=True)
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 13. /eco top
    # -------------------------------------------------------------------------
    @eco_group.command(name="top", description="Ranking de las mayores fortunas del servidor")
    @app_commands.describe(tipo="Tipo de ranking a consultar")
    @app_commands.choices(tipo=[
        app_commands.Choice(name="Global (Cartera + Banco)", value="total"),
        app_commands.Choice(name="Efectivo (Cartera)", value="wallet"),
        app_commands.Choice(name="Banco", value="bank"),
        app_commands.Choice(name="Semanal (Ganancias de la semana)", value="weekly"),
    ])
    async def top(self, interaction: discord.Interaction, tipo: str = "global") -> None:
        gid = interaction.guild_id
        mode_map = {"global": "total", "efectivo": "wallet", "banco": "bank", "semanal": "weekly"}
        lb_mode = mode_map.get(tipo, "total")

        rows = await self.economy_db.get_leaderboard(gid, mode=lb_mode, limit=10)
        if not rows:
            await interaction.response.send_message(embed=discord.Embed(title="🏆 Ranking Económico", description="Aún no hay datos registrados.", color=discord.Color.gold()))
            return

        medals = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
        lines = []
        for i, r in enumerate(rows):
            medal = medals[i] if i < len(medals) else f"**{i+1}.**"
            amt = r["total"] if lb_mode == "total" else r["wallet"] if lb_mode == "wallet" else r["bank"] if lb_mode == "bank" else r["week_earned"]
            lines.append(f"{medal} <@{r['user_id']}> — {n(amt, gid)}")

        titles = {
            "global": "Top Global · Cartera + Banco",
            "efectivo": "Top Efectivo · Cartera",
            "banco": "Top Cuentas Bancarias",
            "semanal": "Top Semanal · Ganado esta semana",
        }
        embed = discord.Embed(
            title=f"🏆 {titles.get(tipo, 'Top Economía')}",
            description="\n".join(lines),
            color=discord.Color.gold(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 14. /eco dar (Staff)
    # -------------------------------------------------------------------------
    @eco_group.command(name="dar", description="Añade fondos a un usuario (Staff)")
    @app_commands.describe(usuario="Usuario beneficiario", cantidad="Cantidad", donde="Destino de los fondos")
    @app_commands.choices(donde=[
        app_commands.Choice(name="Cartera", value="wallet"),
        app_commands.Choice(name="Banco", value="bank"),
    ])
    async def dar(self, interaction: discord.Interaction, usuario: discord.Member, cantidad: int, donde: str = "wallet") -> None:
        if not await self._is_staff(interaction):
            await interaction.response.send_message(embed=discord.Embed(title="❌ Acceso Denegado", description="Comando exclusivo para Staff.", color=discord.Color.red()), ephemeral=True)
            return

        if cantidad <= 0:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Error", description="Cantidad inválida.", color=discord.Color.red()), ephemeral=True)
            return

        gid = interaction.guild_id
        cash_delta = cantidad if donde == "wallet" else 0
        bank_delta = cantidad if donde == "bank" else 0

        bal = await self.economy_db.modify_balance(gid, usuario.id, cash_delta, bank_delta, source=f"admin_grant:{interaction.user.id}")
        embed = discord.Embed(
            title="✅ Fondos Concedidos",
            description=f"Se han otorgado {n(cantidad, gid)} a {usuario.mention} ({donde}).\nCartera: {n(bal['wallet'], gid)} · Banco: {n(bal['bank'], gid)}",
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 15. /eco quitar (Staff)
    # -------------------------------------------------------------------------
    @eco_group.command(name="quitar", description="Retira fondos a un usuario (Staff)")
    @app_commands.describe(usuario="Usuario sancionado", cantidad="Cantidad a retirar")
    async def quitar(self, interaction: discord.Interaction, usuario: discord.Member, cantidad: int) -> None:
        if not await self._is_staff(interaction):
            await interaction.response.send_message(embed=discord.Embed(title="❌ Acceso Denegado", description="Comando exclusivo para Staff.", color=discord.Color.red()), ephemeral=True)
            return

        if cantidad <= 0:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Error", description="Cantidad inválida.", color=discord.Color.red()), ephemeral=True)
            return

        gid = interaction.guild_id
        bal = await self.economy_db.get_balance(gid, usuario.id)

        take_wallet = min(bal["wallet"], cantidad)
        remain = cantidad - take_wallet
        take_bank = min(bal["bank"], remain)
        taken_total = take_wallet + take_bank

        new_bal = await self.economy_db.modify_balance(
            gid, usuario.id,
            cash_delta=-take_wallet,
            bank_delta=-take_bank,
            source=f"admin_deduct:{interaction.user.id}"
        )

        embed = discord.Embed(
            title="⚠️ Fondos Retirados",
            description=f"Se han deducido {n(taken_total, gid)} a {usuario.mention}.\nCartera: {n(new_bal['wallet'], gid)} · Banco: {n(new_bal['bank'], gid)}",
            color=discord.Color.orange(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # /eco config (Staff)
    # -------------------------------------------------------------------------
    @eco_group.command(name="config", description="Configura los parámetros de la economía de este servidor (Staff)")
    @app_commands.describe(
        moneda_nombre="Nombre de la moneda en plural (ej: langostitas, créditos, perlas)",
        moneda_singular="Nombre en singular (ej: langostita, crédito, perla)",
        moneda_simbolo="Emoji o símbolo de la moneda (ej: 🦞, 🪙, 💎)",
        recompensa_diaria="Cantidad base de monedas otorgada por /eco daily",
        activado="Activar (True) o desactivar (False) la economía en este servidor"
    )
    async def config(
        self,
        interaction: discord.Interaction,
        moneda_nombre: Optional[str] = None,
        moneda_singular: Optional[str] = None,
        moneda_simbolo: Optional[str] = None,
        recompensa_diaria: Optional[int] = None,
        activado: Optional[bool] = None,
    ) -> None:
        if not await self._is_staff(interaction):
            await interaction.response.send_message(embed=discord.Embed(title="❌ Acceso Denegado", description="Solo administradores o moderadores pueden cambiar la configuración económica.", color=discord.Color.red()), ephemeral=True)
            return

        gid = str(interaction.guild_id)

        # Check premium when customizing currency name or symbol
        if any(x is not None for x in (moneda_nombre, moneda_singular, moneda_simbolo)):
            is_premium = await self.bot.db.is_guild_premium(interaction.guild, self.bot)
            if not is_premium:
                embed_prem = discord.Embed(
                    title="💎 Ventaja Dabot Premium",
                    description=(
                        "Personalizar el nombre y símbolo de la moneda (`/eco config`) es una función para servidores con **Dabot Premium** activo.\n\n"
                        "Con Dabot Premium puedes personalizar el nombre oficial de la moneda y su emoji según la temática de tu comunidad, "
                        "además de desbloquear ventajas como +25% de bonus en recompensas diarias, backups completos e IA ilimitada.\n\n"
                        "👉 Activa Premium para este servidor en: https://dabot.davito.es/premium"
                    ),
                    color=discord.Color.gold()
                )
                await interaction.response.send_message(embed=embed_prem, ephemeral=True)
                return

        import sqlite3
        from utils.economy.config import get_guild_config, update_guild_config

        db_path = getattr(self.bot.db, "db_name", "dabot.db")

        def _sync_config():
            con = sqlite3.connect(db_path)
            try:
                updates = {}
                if moneda_nombre is not None:
                    updates["currency_name"] = moneda_nombre.strip()
                if moneda_singular is not None:
                    updates["currency_singular"] = moneda_singular.strip()
                if moneda_simbolo is not None:
                    updates["currency_symbol"] = moneda_simbolo.strip()
                if recompensa_diaria is not None and recompensa_diaria > 0:
                    updates["daily_reward"] = recompensa_diaria
                if activado is not None:
                    updates["enabled"] = activado

                if updates:
                    return update_guild_config(con, gid, **updates)
                return get_guild_config(con, gid)
            finally:
                con.close()

        cfg = await asyncio.to_thread(_sync_config)

        embed = discord.Embed(
            title=f"⚙️ Configuración Económica de {interaction.guild.name}",
            description="Parámetros personalizados para la economía de esta comunidad:",
            color=discord.Color.blue()
        )
        embed.add_field(name="Estado", value="🟢 Activado" if cfg.enabled else "🔴 Desactivado", inline=True)
        embed.add_field(name="Moneda (Plural)", value=f"`{cfg.currency_name}`", inline=True)
        embed.add_field(name="Moneda (Singular)", value=f"`{cfg.currency_singular}`", inline=True)
        embed.add_field(name="Símbolo / Emoji", value=cfg.currency_symbol, inline=True)
        embed.add_field(name="Daily Base", value=f"{cfg.daily_reward:,} {cfg.currency_symbol}", inline=True)
        embed.add_field(name="Apuesta Máx. Casino", value=f"{cfg.max_casino_bet:,} {cfg.currency_symbol}", inline=True)
        await interaction.response.send_message(embed=embed)


    # -------------------------------------------------------------------------
    # 16. /eco prestamo
    # -------------------------------------------------------------------------
    @eco_group.command(name="prestamo", description="Solicita un préstamo bancario o consulta tu oferta crediticia")
    @app_commands.describe(cantidad="Cantidad a solicitar (deja vacío para consultar oferta)")
    async def prestamo(self, interaction: discord.Interaction, cantidad: Optional[int] = None) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        now_ms = int(time.time() * 1000)
        existing = await self.bot.db.fetch(
            "SELECT principal, owed, rate, due_at, last_penalty_at FROM loans WHERE guild_id = ? AND user_id = ?",
            str(gid), str(uid)
        )

        cfg = get_guild_config(guild_id=gid)

        if existing:
            owed = existing[1]
            due_at = existing[3]
            overdue = now_ms > due_at
            desc = (
                f"Principal: {n(existing[0], gid, cfg)} · Interés: **{int(existing[2]*100)}%**\n"
                f"A devolver: **{n(owed, gid, cfg)}**\n"
            )
            if overdue:
                desc += f"⚠️ **IMPAGO**: Venció <t:{int(due_at/1000)}:R>. Deuda aumenta +8% cada 12h."
            else:
                desc += f"Vence <t:{int(due_at/1000)}:R> (<t:{int(due_at/1000)}:f>)."
            desc += "\nPaga con `/eco deuda`."
            await interaction.response.send_message(embed=discord.Embed(title="🏦 Préstamo Abierto", description=desc, color=discord.Color.gold()))
            return

        bal = await self.economy_db.get_balance(gid, uid)
        net = max(0, bal["wallet"] + bal["bank"])
        max_loan = 500 if net < 200 else min(40000, max(400, int(net * 0.65)))
        rate = 0.15 if net >= 8000 else 0.20

        if cantidad is None:
            desc = (
                f"Según tu patrimonio líquido ({n(net, gid, cfg)}) puedes solicitar hasta **{n(max_loan, gid, cfg)}**.\n"
                f"Interés: **{int(rate * 100)}%** · Plazo: **48 horas**.\n"
                f"Si vence sin pagar, sube +8% cada 12h y el banco se cobra solo de tus cuentas.\n\n"
                f"Pide con `/eco prestamo cantidad:{max_loan}`."
            )
            await interaction.response.send_message(embed=discord.Embed(title="📋 Oferta de Préstamo", description=desc, color=discord.Color.blue()))
            return

        if cantidad < 50:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Error", description=f"El mínimo para un préstamo es de 50 {cfg.currency_name}.", color=discord.Color.red()), ephemeral=True)
            return
        if cantidad > max_loan:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Error", description=f"Tu límite de crédito es {n(max_loan)}.", color=discord.Color.red()), ephemeral=True)
            return

        owed = math.ceil(cantidad * (1 + rate))
        due_at = now_ms + (48 * 3600 * 1000)

        await self.bot.db.execute(
            """INSERT INTO loans (guild_id, user_id, principal, owed, rate, taken_at, due_at, last_penalty_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            str(gid), str(uid), cantidad, owed, rate, now_ms, due_at, 0
        )
        await self.economy_db.modify_balance(gid, uid, cash_delta=cantidad, bank_delta=0, source="loan_taken")

        embed = discord.Embed(
            title="✅ Préstamo Concedido",
            description=f"Has recibido {n(cantidad)} en tu cartera.\nTotal a devolver: {n(owed)} (vence <t:{int(due_at/1000)}:R>).\nPaga con `/eco deuda`.",
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 17. /eco deuda
    # -------------------------------------------------------------------------
    @eco_group.command(name="deuda", description="Consulta o amortiza tu deuda bancaria (-1 para todo)")
    @app_commands.describe(cantidad="Cantidad a amortizar (-1 para liquidar)")
    async def deuda(self, interaction: discord.Interaction, cantidad: Optional[int] = None) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        now_ms = int(time.time() * 1000)
        loan = await self.bot.db.fetch(
            "SELECT principal, owed, rate, due_at, last_penalty_at FROM loans WHERE guild_id = ? AND user_id = ?",
            str(gid), str(uid)
        )
        if not loan:
            await interaction.response.send_message(embed=discord.Embed(title="🏦 Sin Deudas", description="No tienes ningún préstamo abierto. Revisa `/eco prestamo`.", color=discord.Color.green()), ephemeral=True)
            return

        owed = loan[1]
        due_at = loan[3]

        if cantidad is None:
            overdue = now_ms > due_at
            desc = (
                f"Principal original: {n(loan[0])}\n"
                f"Total pendiente: **{n(owed)}**\n"
                f"Estado: {'⚠️ Impagado' if overdue else f'Vence <t:{int(due_at/1000)}:R>'}\n\n"
                f"Paga con `/eco deuda cantidad:<monto>` o `/eco deuda cantidad:-1`."
            )
            await interaction.response.send_message(embed=discord.Embed(title="📊 Estado de tu Deuda", description=desc, color=discord.Color.gold()))
            return

        pay_amt = owed if cantidad < 0 else min(cantidad, owed)
        if pay_amt <= 0:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Error", description="Cantidad inválida.", color=discord.Color.red()), ephemeral=True)
            return

        bal = await self.economy_db.get_balance(gid, uid)
        available = bal["wallet"] + bal["bank"]
        if available < pay_amt:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Fondos Insuficientes", description=f"Necesitas {n(pay_amt)} pero solo dispones de {n(available)} entre cartera y banco.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        from_w = min(bal["wallet"], pay_amt)
        from_b = pay_amt - from_w
        await self.economy_db.modify_balance(gid, uid, cash_delta=-from_w, bank_delta=-from_b, source="loan_repay")

        new_owed = owed - pay_amt
        if new_owed <= 0:
            await self.bot.db.execute("DELETE FROM loans WHERE guild_id = ? AND user_id = ?", str(gid), str(uid))
            msg = f"Has liquidado los {n(pay_amt)}. ¡Deuda completamente saldada!"
        else:
            await self.bot.db.execute("UPDATE loans SET owed = ? WHERE guild_id = ? AND user_id = ?", new_owed, str(gid), str(uid))
            msg = f"Has amortizado {n(pay_amt)}. Quedan pendientes {n(new_owed)}."

        await interaction.response.send_message(embed=discord.Embed(title="✅ Pago Registrado", description=msg, color=discord.Color.green()))

    # -------------------------------------------------------------------------
    # 18. /eco inv
    # -------------------------------------------------------------------------
    @eco_group.command(name="inv", description="Visualiza tu inventario clasificado o el de otro usuario")
    @app_commands.describe(usuario="Usuario a consultar")
    async def inv(self, interaction: discord.Interaction, usuario: Optional[discord.Member] = None) -> None:
        target = usuario or interaction.user
        gid = interaction.guild_id

        if target.bot:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Error", description="Los bots no participan en la economía.", color=discord.Color.red()), ephemeral=True)
            return

        inventory = await self.economy_db.get_inventory(gid, target.id)
        if not inventory:
            await interaction.response.send_message(
                embed=discord.Embed(title=f"Inventario de {target.display_name}", description="Inventario vacío. Consigue objetos en `/tienda`, pescando o cazando.", color=discord.Color.light_grey()),
                ephemeral=True
            )
            return

        tools = []
        fish = []
        hunt = []
        collectibles = []

        total_items = 0
        for item_id, qty in inventory.items():
            if qty <= 0:
                continue
            total_items += qty
            item_def = ITEM_CATALOG.get(item_id, {"name": item_id, "emoji": "📦", "category": "otro", "sell": 10})
            line = f"• {item_def['emoji']} **{item_def['name']}** ×{qty} (Venta: {item_def['sell']} 🪙)"

            cat = item_def.get("category", "")
            if cat in ("herramienta", "consumible", "tactico"):
                tools.append(line)
            elif cat == "pesca" or item_id.startswith("pez_") or "mar" in item_id or "perla" in item_id:
                fish.append(line)
            elif cat == "caza" or item_id.startswith("presa_"):
                hunt.append(line)
            else:
                collectibles.append(line)

        embed = discord.Embed(
            title=f"📦 Inventario de {target.display_name}",
            description=f"**{total_items}** objetos en total ({len(inventory)} tipos distintos)",
            color=discord.Color.blue(),
        )
        embed.set_thumbnail(url=target.display_avatar.url)

        if tools:
            embed.add_field(name="🛠️ Herramientas, Táctico y Consumibles", value="\n".join(tools[:15]), inline=False)
        if fish:
            embed.add_field(name="🎣 Pesca y Océano", value="\n".join(fish[:15]), inline=False)
        if hunt:
            embed.add_field(name="🏹 Caza y Bosque", value="\n".join(hunt[:15]), inline=False)
        if collectibles:
            embed.add_field(name="🏛️ Coleccionables y Joyas", value="\n".join(collectibles[:15]), inline=False)

        embed.set_footer(text="Vende objetos con /eco vender · Usa consumibles con /eco usar")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # -------------------------------------------------------------------------
    # 19. /eco usar
    # -------------------------------------------------------------------------
    @eco_group.command(name="usar", description="Usa un consumible de tu inventario")
    @app_commands.describe(item="Objeto a consumir")
    @app_commands.choices(item=[
        app_commands.Choice(name="☕ Café Caliente (Libera del Calabozo)", value="cafe"),
        app_commands.Choice(name="🍬 Chicle Energético (Resetea Cooldown de Work)", value="chicle"),
        app_commands.Choice(name="❄️ Pasta Térmica Criogénica (Overclock 24h minero)", value="pasta_termica"),
    ])
    async def usar(self, interaction: discord.Interaction, item: str) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        has_item = await self.economy_db.take_item(gid, uid, item, 1)
        if not has_item:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Sin objeto", description=f"No posees **{item}** en tu inventario.", color=discord.Color.red()), ephemeral=True)
            return

        if item == "cafe":
            await self.economy_db.release_jail(gid, uid)
            await interaction.response.send_message(embed=discord.Embed(title="☕ Café Expreso", description="Te has tomado un café bien cargado. ¡Has salido del calabozo!", color=discord.Color.green()))
        elif item == "chicle":
            await self.economy_db.set_cooldown(gid, uid, "work", 0)
            await interaction.response.send_message(embed=discord.Embed(title="🍬 Chicle Energético", description="¡Tu energía está renovada! El cooldown de `/eco work` ha sido reseteado.", color=discord.Color.green()))
        elif item == "pasta_termica":
            now_ms = int(time.time() * 1000)
            oc_until = now_ms + (24 * 3600 * 1000)
            await self.bot.db.execute(
                """INSERT INTO crypto_miners (guild_id, user_id, rig_tier, overclock_until, created_at)
                   VALUES (?, ?, 0, ?, ?)
                   ON CONFLICT(guild_id, user_id) DO UPDATE SET overclock_until = excluded.overclock_until""",
                str(gid), str(uid), oc_until, now_ms
            )
            await interaction.response.send_message(embed=discord.Embed(title="❄️ Overclock Activado", description="Has aplicado Pasta Térmica a tu Rig. +25% de velocidad durante 24 horas.", color=discord.Color.blue()))

    # -------------------------------------------------------------------------
    # 20. /eco plazo-fijo
    # -------------------------------------------------------------------------
    @eco_group.command(name="plazo-fijo", description="Depósitos a plazo fijo garantizados por el Banco Central")
    @app_commands.describe(accion="Acción a realizar", cantidad="Monto a invertir (para abrir)", dias="Duración en días (3, 7, 14, 30)")
    @app_commands.choices(accion=[
        app_commands.Choice(name="Ver planes y depósitos activos", value="ver"),
        app_commands.Choice(name="Abrir nuevo depósito", value="abrir"),
        app_commands.Choice(name="Reclamar depósitos vencidos", value="reclamar"),
    ])
    async def plazo_fijo(
        self,
        interaction: discord.Interaction,
        accion: str,
        cantidad: Optional[int] = None,
        dias: Optional[int] = None,
    ) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id
        now_ms = int(time.time() * 1000)

        if accion == "ver":
            embed = discord.Embed(
                title="📈 Depósitos a Plazo Fijo · Banco Central",
                description="Congela fondos bancarios con intereses garantizados y **100% blindados contra robos y hackeos**.\nMáximo **3 depósitos simultáneos**.",
                color=discord.Color.gold(),
            )
            plans_text = "\n".join([f"{p['emoji']} **{p['name']}**: `+{int(p['rate']*100)}%` (Mín: {n(p['min'])})" for p in FIXED_DEPOSIT_PLANS.values()])
            embed.add_field(name="Planes Disponibles", value=plans_text, inline=False)

            active_deposits = await self.bot.db.fetch_all(
                "SELECT id, amount, plan_days, interest_rate, reward_amount, ends_at FROM bank_fixed_deposits WHERE guild_id = ? AND user_id = ? AND claimed = 0",
                str(gid), str(uid)
            )
            if active_deposits:
                lines = []
                for idx, d in enumerate(active_deposits):
                    plan = FIXED_DEPOSIT_PLANS.get(d[2], {"name": f"{d[2]} días", "emoji": "💰"})
                    ready = d[5] <= now_ms
                    status = "✅ **¡Listo para reclamar!**" if ready else f"Vence <t:{int(d[5]/1000)}:R>"
                    profit = d[4] - d[1]
                    lines.append(f"**#{idx+1}** {plan['emoji']} **{n(d[1])}** ➔ **{n(d[4])}** (+{n(profit)})\nEstado: {status}")
                embed.add_field(name=f"🔒 Tus Depósitos Activos ({len(active_deposits)}/3)", value="\n\n".join(lines), inline=False)
            else:
                embed.add_field(name="🔒 Tus Depósitos Activos", value="No tienes depósitos activos. Abre uno con `/eco plazo-fijo accion:abrir`.", inline=False)

            embed.set_footer(text="Usa /eco plazo-fijo accion:reclamar para cobrar los intereses vencidos.")
            await interaction.response.send_message(embed=embed)
            return

        if accion == "abrir":
            if cantidad is None or dias is None or dias not in FIXED_DEPOSIT_PLANS:
                await interaction.response.send_message(embed=discord.Embed(title="❌ Datos Requeridos", description="Debes especificar `cantidad` y `dias` válidos (3, 7, 14 o 30).", color=discord.Color.red()), ephemeral=True)
                return

            plan = FIXED_DEPOSIT_PLANS[dias]
            if cantidad < plan["min"]:
                await interaction.response.send_message(embed=discord.Embed(title="❌ Monto Insuficiente", description=f"La inversión mínima para el **{plan['name']}** es {n(plan['min'])}.", color=discord.Color.red()), ephemeral=True)
                return

            # Check maximum 3 active deposits
            active_count = await self.bot.db.fetch(
                "SELECT COUNT(*) FROM bank_fixed_deposits WHERE guild_id = ? AND user_id = ? AND claimed = 0",
                str(gid), str(uid)
            )
            if active_count and active_count[0] >= 3:
                await interaction.response.send_message(embed=discord.Embed(title="❌ Límite Alcanzado", description="Ya tienes 3 depósitos activos simultáneos.", color=discord.Color.red()), ephemeral=True)
                return

            bal = await self.economy_db.get_balance(gid, uid)
            if bal["bank"] < cantidad:
                await interaction.response.send_message(embed=discord.Embed(title="❌ Fondos Insuficientes", description=f"No tienes suficientes fondos en el banco ({n(bal['bank'])}).", color=discord.Color.red()), ephemeral=True)
                return

            # Deduct from bank
            await self.economy_db.modify_balance(gid, uid, cash_delta=0, bank_delta=-cantidad, source="fixed_deposit_open")
            profit = math.floor(cantidad * plan["rate"])
            reward_amount = cantidad + profit
            ends_at = now_ms + (dias * 24 * 3600 * 1000)

            await self.bot.db.execute(
                """INSERT INTO bank_fixed_deposits (guild_id, user_id, amount, plan_days, interest_rate, reward_amount, ends_at, claimed, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)""",
                str(gid), str(uid), cantidad, dias, plan["rate"], reward_amount, ends_at, now_ms
            )

            embed = discord.Embed(
                title="🔒 Depósito Constituido",
                description=f"Has invertido {n(cantidad)} de tu cuenta bancaria a plazo fijo.",
                color=discord.Color.green(),
            )
            embed.add_field(name="Plan", value=f"{plan['emoji']} **{plan['name']}**", inline=True)
            embed.add_field(name="Interés Garantizado", value=f"**+{int(plan['rate']*100)}%** (+{n(profit)})", inline=True)
            embed.add_field(name="Cobro Estimado", value=n(reward_amount), inline=True)
            embed.add_field(name="Vencimiento", value=f"<t:{int(ends_at/1000)}:f> (<t:{int(ends_at/1000)}:R>)", inline=False)
            await interaction.response.send_message(embed=embed)
            return

        if accion == "reclamar":
            matured = await self.bot.db.fetch_all(
                "SELECT id, amount, reward_amount FROM bank_fixed_deposits WHERE guild_id = ? AND user_id = ? AND claimed = 0 AND ends_at <= ?",
                str(gid), str(uid), now_ms
            )
            if not matured:
                await interaction.response.send_message(embed=discord.Embed(title="❌ Sin Depósitos Vencidos", description="No tienes depósitos listos para liquidar.", color=discord.Color.orange()), ephemeral=True)
                return

            total_received = sum(m[2] for m in matured)
            total_profit = sum(m[2] - m[1] for m in matured)

            for m in matured:
                await self.bot.db.execute("UPDATE bank_fixed_deposits SET claimed = 1 WHERE id = ?", m[0])

            await self.economy_db.modify_balance(gid, uid, cash_delta=0, bank_delta=total_received, source="fixed_deposit_claim")

            embed = discord.Embed(
                title="💸 ¡Depósitos Liquidados!",
                description=f"Has liquidado **{len(matured)}** depósito(s) vencido(s) con éxito.\n\n"
                            f"• **Ingresado a tu banco:** {n(total_received)}\n"
                            f"• **Beneficio neto ganado:** +{n(total_profit)} de intereses.",
                color=discord.Color.green(),
            )
            await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 21. /eco vender
    # -------------------------------------------------------------------------
    @eco_group.command(name="vender", description="Vende objetos de tu inventario para conseguir monedas")
    @app_commands.describe(item="Objeto a vender", cantidad="Cantidad a vender (por defecto 1)")
    async def vender(self, interaction: discord.Interaction, item: str, cantidad: Optional[int] = 1) -> None:
        qty = cantidad or 1
        if qty <= 0:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Error", description="Cantidad inválida.", color=discord.Color.red()), ephemeral=True)
            return

        gid = interaction.guild_id
        uid = interaction.user.id

        has_it = await self.economy_db.take_item(gid, uid, item, qty)
        if not has_it:
            await interaction.response.send_message(embed=discord.Embed(title="❌ No tienes suficiente", description=f"No posees {qty}x **{item}** en tu inventario.", color=discord.Color.red()), ephemeral=True)
            return

        item_def = ITEM_CATALOG.get(item, {"name": item, "emoji": "📦", "sell": 50})
        unit_price = item_def.get("sell", 50)
        total_rev = unit_price * qty

        bal = await self.economy_db.modify_balance(gid, uid, cash_delta=total_rev, bank_delta=0, source=f"sell_item:{item}x{qty}")

        embed = discord.Embed(
            title="🏷️ Venta Completada",
            description=f"Has vendido **{qty}x** {item_def['emoji']} **{item_def['name']}** por {n(total_rev)}.",
            color=discord.Color.green(),
        )
        embed.add_field(name="Cartera", value=n(bal["wallet"]), inline=True)
        await interaction.response.send_message(embed=embed)

    @vender.autocomplete("item")
    async def vender_item_ac(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        inv = await self.economy_db.get_inventory(interaction.guild_id, interaction.user.id)
        choices = []
        for i_id, count in inv.items():
            if count > 0:
                idef = ITEM_CATALOG.get(i_id, {"name": i_id, "emoji": "📦", "sell": 50})
                choices.append(app_commands.Choice(name=f"{idef['emoji']} {idef['name']} (x{count} · {idef['sell']} 🪙)", value=i_id))
        return [c for c in choices if current.lower() in c.name.lower()][:25]

    # -------------------------------------------------------------------------
    # 22. /eco asalto (Alias to heist initiation)
    # -------------------------------------------------------------------------
    @eco_group.command(name="asalto", description="Convoca un asalto cooperativo táctico")
    async def asalto(self, interaction: discord.Interaction) -> None:
        asalto_cog = self.bot.get_cog("Asalto")
        if asalto_cog and hasattr(asalto_cog, "start_heist_flow"):
            await asalto_cog.start_heist_flow(interaction, "banco")
        else:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="🏦 Asalto Táctico Cooperativo",
                    description="Organiza o únete a un asalto con `/asalto iniciar [objetivo]`.",
                    color=discord.Color.dark_red(),
                )
            )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Eco(bot))
