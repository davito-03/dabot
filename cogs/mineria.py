"""
cogs/mineria.py - Crypto Mining Station & Hardware Rigs Cog for DaBot.
Provides 31 hardware tiers, hashrates, overclocking (+25% yield), 24h buffer cap,
multi-asset yields, tiered taxes, interactive control panel, and catalog pagination.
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
from utils.economy.cog_guards import EconomyCogMixin, get_guild_economy_config_async

logger = logging.getLogger("Dabot.Mineria")

MAX_RIG_TIER = 30
MAX_ACCUMULATION_MS = 24 * 3600 * 1000  # 24 hours
OVERCLOCK_COST = 180  # 180 coins or 1 pasta_termica
OVERCLOCK_DURATION_MS = 24 * 3600 * 1000  # 24 hours

# 31 Hardware tiers (0 to 30)
RIG_TIERS = {
    0: {
        "tier": 0,
        "name": "Minero CPU Doméstico (Intel Core i5)",
        "emoji": "💻",
        "hashrate": "4 MH/s",
        "hourly_rate": 3,
        "upgrade_cost": 0,
        "description": "Procesamiento básico en tu ordenador personal. Rendimiento modesto pero constante.",
    },
    1: {
        "tier": 1,
        "name": "Rig GPU Básico (GTX 1660 Super)",
        "emoji": "📼",
        "hashrate": "30 MH/s",
        "hourly_rate": 10,
        "upgrade_cost": 1500,
        "description": "Equipo dedicado con tarjeta gráfica de gama media. Ideal para adentrarse en la minería.",
    },
    2: {
        "tier": 2,
        "name": "Granja Dual RTX (RTX 4070 Dual)",
        "emoji": "⚡",
        "hashrate": "95 MH/s",
        "hourly_rate": 32,
        "upgrade_cost": 5000,
        "description": "Doble tarjeta de última generación optimizada para algoritmos criptográficos pesados.",
    },
    3: {
        "tier": 3,
        "name": "Minero ASIC NexoAnt (S19 Pro)",
        "emoji": "🖥️",
        "hashrate": "280 MH/s",
        "hourly_rate": 110,
        "upgrade_cost": 18000,
        "description": "Hardware industrial especializado exclusivamente en cálculo de hashes por segundo.",
    },
    4: {
        "tier": 4,
        "name": "Granja Industrial NexoHash",
        "emoji": "🏭",
        "hashrate": "900 MH/s",
        "hourly_rate": 340,
        "upgrade_cost": 55000,
        "description": "Rack completo en contenedor climatizado con alimentación trifásica ininterrumpida.",
    },
    5: {
        "tier": 5,
        "name": "Clúster Cuántico NexoCloud",
        "emoji": "🔮",
        "hashrate": "3.2 GH/s",
        "hourly_rate": 950,
        "upgrade_cost": 160000,
        "description": "Supercomputación cuántica experimental con superconductores criogénicos.",
    },
    6: {
        "tier": 6,
        "name": "Centro de Datos NexoCore",
        "emoji": "🧱",
        "hashrate": "9 GH/s",
        "hourly_rate": 1400,
        "upgrade_cost": 350000,
        "description": "Primer centro de datos dedicado con refrigeración líquida y nodos redundantes.",
    },
    7: {
        "tier": 7,
        "name": "Granja GPU Nebula",
        "emoji": "🌌",
        "hashrate": "25 GH/s",
        "hourly_rate": 1900,
        "upgrade_cost": 650000,
        "description": "Red de tarjetas gráficas de alto rendimiento coordinadas como una sola máquina.",
    },
    8: {
        "tier": 8,
        "name": "Matriz ASIC HyperHash",
        "emoji": "⚙️",
        "hashrate": "70 GH/s",
        "hourly_rate": 2500,
        "upgrade_cost": 1100000,
        "description": "Matriz de ASIC especializados que maximiza cada ciclo de cálculo criptográfico.",
    },
    9: {
        "tier": 9,
        "name": "Megagranja NexoForge",
        "emoji": "🏗️",
        "hashrate": "190 GH/s",
        "hourly_rate": 3200,
        "upgrade_cost": 1800000,
        "description": "Complejo industrial automatizado con miles de procesadores trabajando sin pausa.",
    },
    10: {
        "tier": 10,
        "name": "Supernodo Titan",
        "emoji": "🛡️",
        "hashrate": "500 GH/s",
        "hourly_rate": 4000,
        "upgrade_cost": 2800000,
        "description": "Supernodo de décima generación blindado contra picos de consumo y fallos.",
    },
    11: {
        "tier": 11,
        "name": "Clúster Aurora Boreal",
        "emoji": "🌠",
        "hashrate": "1.2 TH/s",
        "hourly_rate": 4900,
        "upgrade_cost": 4200000,
        "description": "Clúster distribuido con refrigeración criogénica y gestión energética inteligente.",
    },
    12: {
        "tier": 12,
        "name": "Complejo Orbital Nexo",
        "emoji": "🛰️",
        "hashrate": "2.8 TH/s",
        "hourly_rate": 5900,
        "upgrade_cost": 6000000,
        "description": "Infraestructura orbital experimental que procesa bloques desde el espacio.",
    },
    13: {
        "tier": 13,
        "name": "Red Cuántica Prisma",
        "emoji": "💠",
        "hashrate": "6.5 TH/s",
        "hourly_rate": 7000,
        "upgrade_cost": 8200000,
        "description": "Qubits especializados y nodos fotónicos aceleran las operaciones más complejas.",
    },
    14: {
        "tier": 14,
        "name": "Mina Dimensional Nexo",
        "emoji": "🌀",
        "hashrate": "14 TH/s",
        "hourly_rate": 8200,
        "upgrade_cost": 11000000,
        "description": "Mina de datos que opera en paralelo en múltiples realidades.",
    },
    15: {
        "tier": 15,
        "name": "Reactor de Hashing Omega",
        "emoji": "☢️",
        "hashrate": "30 TH/s",
        "hourly_rate": 9500,
        "upgrade_cost": 14500000,
        "description": "Reactor energético de precisión diseñado para mantener un hashrate estable.",
    },
    16: {
        "tier": 16,
        "name": "Constelación NexoLink",
        "emoji": "✨",
        "hashrate": "65 TH/s",
        "hourly_rate": 11000,
        "upgrade_cost": 18500000,
        "description": "Constelación de satélites y estaciones que comparte trabajo en tiempo real.",
    },
    17: {
        "tier": 17,
        "name": "Nexo Singularity",
        "emoji": "🕳️",
        "hashrate": "140 TH/s",
        "hourly_rate": 12600,
        "upgrade_cost": 23500000,
        "description": "Motor de cálculo singular capaz de reorganizar sus recursos según la dificultad.",
    },
    18: {
        "tier": 18,
        "name": "Matriz Multiverso",
        "emoji": "🔷",
        "hashrate": "300 TH/s",
        "hourly_rate": 14400,
        "upgrade_cost": 29500000,
        "description": "Matriz de procesamiento paralelo que convierte cada nodo en potencia de minado.",
    },
    19: {
        "tier": 19,
        "name": "Nexo Megamente",
        "emoji": "🧠",
        "hashrate": "650 TH/s",
        "hourly_rate": 16400,
        "upgrade_cost": 36500000,
        "description": "Inteligencia de coordinación autónoma que optimiza rutas y rendimiento continuamente.",
    },
    20: {
        "tier": 20,
        "name": "Omnigranja Nexo Eternity",
        "emoji": "♾️",
        "hashrate": "1.4 PH/s",
        "hourly_rate": 18600,
        "upgrade_cost": 45000000,
        "description": "Red masiva de cálculo y energía que domina la potencia computacional global.",
    },
    21: {
        "tier": 21,
        "name": "Hipercomputador Taquiónico",
        "emoji": "⚡",
        "hashrate": "3.2 PH/s",
        "hourly_rate": 21000,
        "upgrade_cost": 55000000,
        "description": "Procesa hashes antes de ser emitidos con fluctuaciones cuántico-taquiónicas.",
    },
    22: {
        "tier": 22,
        "name": "Malla Gravitacional NexoPulse",
        "emoji": "🪐",
        "hashrate": "7.5 PH/s",
        "hourly_rate": 23600,
        "upgrade_cost": 67000000,
        "description": "Canaliza pozos gravitatorios planetarios para alimentar billones de microprocesadores.",
    },
    23: {
        "tier": 23,
        "name": "Enjambre de Dyson Primario",
        "emoji": "☀️",
        "hashrate": "18 PH/s",
        "hourly_rate": 26500,
        "upgrade_cost": 81000000,
        "description": "Megaestructura orbital que absorbe radiación solar directa para computación pura.",
    },
    24: {
        "tier": 24,
        "name": "Esfera de Dyson Nexo Stellar",
        "emoji": "🌟",
        "hashrate": "42 PH/s",
        "hourly_rate": 29700,
        "upgrade_cost": 98000000,
        "description": "La estrella entera es ahora un motor térmico de hashing continuo ininterrumpido.",
    },
    25: {
        "tier": 25,
        "name": "Matriz de Cuásar Galáctico",
        "emoji": "☄️",
        "hashrate": "100 PH/s",
        "hourly_rate": 33200,
        "upgrade_cost": 118000000,
        "description": "Aprovecha la radiación ultraenergética del disco de acreción de un cuásar.",
    },
    26: {
        "tier": 26,
        "name": "Horizonte de Sucesos Chronos",
        "emoji": "⏳",
        "hashrate": "240 PH/s",
        "hourly_rate": 37000,
        "upgrade_cost": 142000000,
        "description": "La dilatación temporal al borde de un agujero negro calcula millones de bloques.",
    },
    27: {
        "tier": 27,
        "name": "Supercúmulo Computacional Virgo",
        "emoji": "🌌",
        "hashrate": "580 PH/s",
        "hourly_rate": 41200,
        "upgrade_cost": 170000000,
        "description": "Enlaza galaxias enteras mediante filamentos de materia oscura.",
    },
    28: {
        "tier": 28,
        "name": "Motor de Entropía Negativa",
        "emoji": "🌀",
        "hashrate": "1.4 EH/s",
        "hourly_rate": 45800,
        "upgrade_cost": 205000000,
        "description": "Invierte la termodinámica para extraer potencia de cálculo sin calor.",
    },
    29: {
        "tier": 29,
        "name": "Omnipresencia Multiversal Nexo",
        "emoji": "👁️",
        "hashrate": "3.5 EH/s",
        "hourly_rate": 51000,
        "upgrade_cost": 248000000,
        "description": "Existe y mina en todos los planos de la realidad y líneas temporales.",
    },
    30: {
        "tier": 30,
        "name": "El Núcleo Génesis Absoluto",
        "emoji": "👑",
        "hashrate": "10 EH/s",
        "hourly_rate": 58000,
        "upgrade_cost": 300000000,
        "description": "La cúspide suprema: el propio tejido del espacio-tiempo transmutado en minería.",
    },
}

SUPPORTED_MINING_ASSETS = {
    "langostitas": {"id": "langostitas", "name": "Langostitas", "symbol": "🦞", "desc": "Moneda base directa a cartera"},
    "nexocoin": {"id": "langostitas", "name": "Langostitas", "symbol": "🦞", "desc": "Moneda base directa a cartera"},
    "btc": {"id": "btc", "name": "Bitcoin", "symbol": "BTC", "desc": "Depositado en tu cartera de trading"},
    "eth": {"id": "eth", "name": "Ethereum", "symbol": "ETH", "desc": "Depositado en tu cartera de trading"},
    "sol": {"id": "sol", "name": "Solana", "symbol": "SOL", "desc": "Depositado en tu cartera de trading"},
    "xrp": {"id": "xrp", "name": "XRP", "symbol": "XRP", "desc": "Depositado en tu cartera de trading"},
}


def get_mining_tax_rate(tier: int) -> float:
    """Return tiered network/electric tax rate for a rig tier."""
    if tier <= 2:
        return 0.05
    if tier <= 6:
        return 0.08
    if tier <= 12:
        return 0.12
    if tier <= 18:
        return 0.16
    if tier <= 24:
        return 0.20
    return 0.25


def render_progress_bar(pct: int, length: int = 12) -> str:
    """Render a visual ASCII progress bar."""
    filled = min(length, max(0, round((pct / 100.0) * length)))
    empty = length - filled
    return f"`[{'█' * filled}{'░' * empty}]` **{pct}%**"


def format_duration(ms: int) -> str:
    """Format milliseconds into a readable duration string."""
    total_secs = max(0, ms // 1000)
    hours = total_secs // 3600
    minutes = (total_secs % 3600) // 60
    if hours > 0:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


class MinerControlPanel(discord.ui.View):
    """Interactive control panel for crypto mining station."""

    def __init__(self, cog: Mineria, guild_id: int, user_id: int):
        super().__init__(timeout=180)
        self.cog = cog
        self.guild_id = guild_id
        self.user_id = user_id

    @discord.ui.button(label="Reclamar", style=discord.ButtonStyle.success, emoji="⛏️", custom_id="miner_claim")
    async def btn_claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ Este panel de control pertenece a otro usuario.", ephemeral=True)
            return
        res = await self.cog.claim_miner(self.guild_id, self.user_id)
        if not res["ok"]:
            await interaction.response.send_message(f"❌ {res['error']}", ephemeral=True)
            return

        embed = await self.cog.build_panel_embed(self.guild_id, self.user_id, interaction.user.display_name)
        await interaction.response.edit_message(embed=embed, view=self)
        await interaction.followup.send(
            f"✅ ¡Has cosechado **+{res['coins_claimed']:,} 🪙** netos ({res['target_asset']})! "
            f"(Bruto: {res['gross']:,} 🪙 | Tasa eléctrica: -{res['tax']:,} 🪙).",
            ephemeral=True,
        )

    @discord.ui.button(label="Mejorar Hardware", style=discord.ButtonStyle.primary, emoji="⚡", custom_id="miner_upgrade")
    async def btn_upgrade(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ Este panel pertenece a otro usuario.", ephemeral=True)
            return
        res = await self.cog.upgrade_rig(self.guild_id, self.user_id)
        if not res["ok"]:
            await interaction.response.send_message(f"❌ {res['error']}", ephemeral=True)
            return

        embed = await self.cog.build_panel_embed(self.guild_id, self.user_id, interaction.user.display_name)
        await interaction.response.edit_message(embed=embed, view=self)
        await interaction.followup.send(
            f"⚡ ¡Rig mejorado con éxito a **Nivel {res['new_tier']['tier']} ({res['new_tier']['name']})**! "
            f"Coste: **{res['cost']:,} 🪙**.",
            ephemeral=True,
        )

    @discord.ui.button(label="Overclock 24h", style=discord.ButtonStyle.secondary, emoji="❄️", custom_id="miner_overclock")
    async def btn_overclock(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ Este panel pertenece a otro usuario.", ephemeral=True)
            return
        res = await self.cog.activate_overclock_action(self.guild_id, self.user_id)
        if not res["ok"]:
            await interaction.response.send_message(f"❌ {res['error']}", ephemeral=True)
            return

        embed = await self.cog.build_panel_embed(self.guild_id, self.user_id, interaction.user.display_name)
        await interaction.response.edit_message(embed=embed, view=self)
        method_str = "1x Pasta Térmica Criogénica" if res["method"] == "item" else f"{OVERCLOCK_COST:,} 🪙"
        await interaction.followup.send(
            f"❄️ ¡Refrigeración líquida activada (+25% hashrate durante 24 horas)! Usado: **{method_str}**.",
            ephemeral=True,
        )

    @discord.ui.button(label="Cambiar Moneda", style=discord.ButtonStyle.secondary, emoji="🔄", custom_id="miner_asset")
    async def btn_switch_asset(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ Este panel pertenece a otro usuario.", ephemeral=True)
            return
        # Cycle to next target asset: nexocoin -> btc -> eth -> sol -> xrp -> nexocoin
        miner = await self.cog.get_or_create_miner_data(self.guild_id, self.user_id)
        asset_keys = list(SUPPORTED_MINING_ASSETS.keys())
        curr_idx = asset_keys.index(miner["target_asset"]) if miner["target_asset"] in asset_keys else 0
        next_asset = asset_keys[(curr_idx + 1) % len(asset_keys)]

        # Collect pending rewards before changing asset
        await self.cog.claim_miner(self.guild_id, self.user_id)
        now_ms = int(datetime.datetime.now(timezone.utc).timestamp() * 1000)
        await self.cog.bot.db.execute(
            "UPDATE crypto_miners SET target_asset = ?, last_claim = ? WHERE guild_id = ? AND user_id = ?",
            next_asset, now_ms, self.guild_id, self.user_id
        )

        embed = await self.cog.build_panel_embed(self.guild_id, self.user_id, interaction.user.display_name)
        await interaction.response.edit_message(embed=embed, view=self)
        asset_info = SUPPORTED_MINING_ASSETS[next_asset]
        await interaction.followup.send(
            f"🔄 Objetivo de minado cambiado a **{asset_info['symbol']} {asset_info['name']}**.",
            ephemeral=True,
        )


class Mineria(EconomyCogMixin, commands.Cog):
    """Crypto Mining Station, Hardware Rigs, Hashrates, Overclocking and Passive Yields."""

    economy_module_label = "minería"

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.eco = EconomyDB(bot.db)

    async def get_or_create_miner_data(self, guild_id: int | str, user_id: int | str) -> dict:
        """Fetch or initialize miner hardware record."""
        gid = int(guild_id)
        uid = int(user_id)
        now_ms = int(datetime.datetime.now(timezone.utc).timestamp() * 1000)

        row = await self.bot.db.fetch(
            """SELECT rig_tier, target_asset, last_claim, overclock_until, total_mined, created_at
               FROM crypto_miners WHERE guild_id = ? AND user_id = ?""",
            gid, uid
        )
        if not row:
            await self.bot.db.execute(
                """INSERT INTO crypto_miners
                   (guild_id, user_id, rig_tier, target_asset, last_claim, overclock_until, total_mined, created_at)
                   VALUES (?, ?, 0, 'nexocoin', ?, 0, 0, ?)""",
                gid, uid, now_ms, now_ms
            )
            return {
                "guild_id": gid,
                "user_id": uid,
                "rig_tier": 0,
                "target_asset": "nexocoin",
                "last_claim": now_ms,
                "overclock_until": 0,
                "total_mined": 0,
                "created_at": now_ms,
            }

        return {
            "guild_id": gid,
            "user_id": uid,
            "rig_tier": row[0],
            "target_asset": row[1] or "nexocoin",
            "last_claim": row[2],
            "overclock_until": row[3] or 0,
            "total_mined": row[4] or 0,
            "created_at": row[5],
        }

    def calculate_pending(self, miner: dict) -> dict:
        """Calculate unharvested accumulation, overclock status, and buffer saturation."""
        now_ms = int(datetime.datetime.now(timezone.utc).timestamp() * 1000)
        elapsed_ms = max(0, now_ms - miner["last_claim"])
        capped_ms = min(MAX_ACCUMULATION_MS, elapsed_ms)
        hours = capped_ms / 3600000.0

        tier = miner["rig_tier"]
        tier_info = RIG_TIERS.get(tier, RIG_TIERS[0])

        is_overclocked = miner["overclock_until"] > now_ms
        overclock_rem_ms = max(0, miner["overclock_until"] - now_ms) if is_overclocked else 0

        effective_hourly = math.floor(tier_info["hourly_rate"] * 1.25) if is_overclocked else tier_info["hourly_rate"]
        gross_coins = max(0, math.floor(hours * effective_hourly))

        tax_rate = get_mining_tax_rate(tier)
        tax = math.floor(gross_coins * tax_rate)
        net_coins = max(0, gross_coins - tax)

        progress_pct = min(100, int((capped_ms / MAX_ACCUMULATION_MS) * 100))
        is_capped = elapsed_ms >= MAX_ACCUMULATION_MS

        return {
            "elapsed_ms": elapsed_ms,
            "capped_ms": capped_ms,
            "hours": hours,
            "tier_info": tier_info,
            "is_overclocked": is_overclocked,
            "overclock_rem_ms": overclock_rem_ms,
            "effective_hourly": effective_hourly,
            "gross_coins": gross_coins,
            "tax_rate": tax_rate,
            "tax": tax,
            "net_coins": net_coins,
            "progress_pct": progress_pct,
            "is_capped": is_capped,
        }

    async def build_panel_embed(self, guild_id: int, user_id: int, username: str) -> discord.Embed:
        """Construct full station embed dashboard."""
        miner = await self.get_or_create_miner_data(guild_id, user_id)
        calc = self.calculate_pending(miner)
        tier = calc["tier_info"]
        asset = SUPPORTED_MINING_ASSETS.get(miner["target_asset"], SUPPORTED_MINING_ASSETS["nexocoin"]).copy()
        if miner["target_asset"] in ("langostitas", "nexocoin"):
            try:
                cfg = await get_guild_economy_config_async(self.bot, guild_id)
                asset["name"] = cfg.currency_name.capitalize()
                asset["symbol"] = cfg.currency_symbol
            except Exception:
                pass

        embed = discord.Embed(
            title=f"⛏️ Estación de Minería Cripto · {username}",
            description=(
                "Hardware de cálculo computacional pasivo. Genera ingresos continuos en segundo plano.\n"
                "*Capacidad máxima del depósito: 24 horas.*"
            ),
            color=discord.Color.from_rgb(241, 196, 15),
            timestamp=datetime.datetime.now(timezone.utc),
        )

        embed.add_field(
            name="🖥️ Hardware Instalado",
            value=f"**{tier['emoji']} {tier['name']}** (Nivel {miner['rig_tier']}/{MAX_RIG_TIER})\nPotencia: **{tier['hashrate']}**",
            inline=True,
        )
        embed.add_field(
            name="🎯 Moneda Minada",
            value=f"**{asset['symbol']} {asset['name']}**\n*{asset['desc']}*",
            inline=True,
        )
        embed.add_field(
            name="⚡ Rendimiento Bruto",
            value=f"**{calc['effective_hourly']:,} 🪙/h** (~**{calc['effective_hourly'] * 24:,} 🪙/día**)\n🏛️ Tasa eléctrica: `{int(calc['tax_rate'] * 100)}%`",
            inline=True,
        )

        overclock_str = (
            f"🟢 **Activo (+25% velocidad)**\nResta: `{format_duration(calc['overclock_rem_ms'])}`"
            if calc["is_overclocked"]
            else f"⚪ Inactivo (Actívalo por **{OVERCLOCK_COST:,} 🪙** o pasta térmica)"
        )
        embed.add_field(name="❄️ Refrigeración / Overclock", value=overclock_str, inline=True)

        embed.add_field(
            name="💰 Rendimientos Acumulados",
            value=(
                f"**+{calc['net_coins']:,} 🪙** netos a cobrar\n"
                f"*(Bruto: {calc['gross_coins']:,} | Tasa: -{calc['tax']:,})*\n"
                f"*Minado histórico:* `{miner['total_mined']:,} 🪙`"
            ),
            inline=True,
        )

        cap_warning = "\n⚠️ **¡Depósito saturado!** Reclama para que el hardware siga minando." if calc["is_capped"] else ""
        embed.add_field(
            name="⏳ Depósito de Acumulación (Tope 24h)",
            value=f"{render_progress_bar(calc['progress_pct'])} ({format_duration(calc['capped_ms'])} / 24h){cap_warning}",
            inline=False,
        )

        embed.set_footer(text="Usa los botones inferiores o comandos de /mineria para operar tu estación.")
        return embed

    async def claim_miner(self, guild_id: int, user_id: int) -> dict:
        """Claim unharvested mining yields and credit target currency."""
        miner = await self.get_or_create_miner_data(guild_id, user_id)
        calc = self.calculate_pending(miner)

        if calc["gross_coins"] < 1:
            return {"ok": False, "error": "Aún no has acumulado suficientes rendimientos de minado. Espera unos minutos."}

        now_ms = int(datetime.datetime.now(timezone.utc).timestamp() * 1000)
        net_coins = calc["net_coins"]
        target = miner["target_asset"]

        if target == "nexocoin":
            await self.eco.modify_balance(guild_id, user_id, cash_delta=net_coins, source="mining_claim")
        else:
            # Convert to crypto holding in user_portfolio
            asset = await self.eco.get_asset_price(target)
            if not asset or asset["current_price"] <= 0:
                # Fallback to coins if asset missing
                await self.eco.modify_balance(guild_id, user_id, cash_delta=net_coins, source="mining_claim")
            else:
                crypto_qty = net_coins / asset["current_price"]
                await self.bot.db.execute(
                    """INSERT INTO user_portfolio (guild_id, user_id, asset_id, amount, invested)
                       VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(guild_id, user_id, asset_id) DO UPDATE SET
                           amount = amount + excluded.amount,
                           invested = invested + excluded.invested""",
                    guild_id, user_id, target, crypto_qty, net_coins
                )

        # Update miner record
        await self.bot.db.execute(
            """UPDATE crypto_miners
               SET last_claim = ?, total_mined = total_mined + ?
               WHERE guild_id = ? AND user_id = ?""",
            now_ms, net_coins, guild_id, user_id
        )

        return {
            "ok": True,
            "coins_claimed": net_coins,
            "gross": calc["gross_coins"],
            "tax": calc["tax"],
            "target_asset": target,
        }

    async def upgrade_rig(self, guild_id: int, user_id: int) -> dict:
        """Upgrade hardware rig tier after checking funds and auto-claiming pending."""
        miner = await self.get_or_create_miner_data(guild_id, user_id)
        if miner["rig_tier"] >= MAX_RIG_TIER:
            return {"ok": False, "error": f"¡Tu rig ya está en el nivel máximo ({MAX_RIG_TIER})!"}

        next_tier = miner["rig_tier"] + 1
        tier_info = RIG_TIERS[next_tier]
        cost = tier_info["upgrade_cost"]

        bal = await self.eco.get_balance(guild_id, user_id)
        total_funds = bal["wallet"] + bal["bank"]
        if total_funds < cost:
            return {
                "ok": False,
                "error": f"Fondos insuficientes. Mejorar a **{tier_info['name']}** cuesta **{cost:,} 🪙** (dispones de {total_funds:,} 🪙).",
            }

        # Auto-claim existing pending earnings first
        await self.claim_miner(guild_id, user_id)

        # Deduct cost
        cash_deduct = min(bal["wallet"], cost)
        bank_deduct = cost - cash_deduct
        await self.eco.modify_balance(
            guild_id, user_id, cash_delta=-cash_deduct, bank_delta=-bank_deduct, source=f"miner_upgrade:{next_tier}"
        )

        now_ms = int(datetime.datetime.now(timezone.utc).timestamp() * 1000)
        await self.bot.db.execute(
            "UPDATE crypto_miners SET rig_tier = ?, last_claim = ? WHERE guild_id = ? AND user_id = ?",
            next_tier, now_ms, guild_id, user_id
        )

        return {"ok": True, "new_tier": tier_info, "cost": cost}

    async def activate_overclock_action(self, guild_id: int, user_id: int) -> dict:
        """Activate or extend 24h overclock cooling using pasta_termica or coins."""
        miner = await self.get_or_create_miner_data(guild_id, user_id)
        inv = await self.eco.get_inventory(guild_id, user_id)
        now_ms = int(datetime.datetime.now(timezone.utc).timestamp() * 1000)

        method = "coins"
        if inv.get("pasta_termica", 0) > 0:
            method = "item"
            await self.eco.take_item(guild_id, user_id, "pasta_termica", count=1)
        else:
            bal = await self.eco.get_balance(guild_id, user_id)
            total_funds = bal["wallet"] + bal["bank"]
            if total_funds < OVERCLOCK_COST:
                return {
                    "ok": False,
                    "error": f"Necesitas **{OVERCLOCK_COST:,} 🪙** o 1x **Pasta Térmica Criogénica** para refrigerar y activar el overclock.",
                }
            cash_deduct = min(bal["wallet"], OVERCLOCK_COST)
            bank_deduct = OVERCLOCK_COST - cash_deduct
            await self.eco.modify_balance(
                guild_id, user_id, cash_delta=-cash_deduct, bank_delta=-bank_deduct, source="miner_overclock"
            )

        base_time = miner["overclock_until"] if miner["overclock_until"] > now_ms else now_ms
        new_overclock = base_time + OVERCLOCK_DURATION_MS

        await self.bot.db.execute(
            "UPDATE crypto_miners SET overclock_until = ? WHERE guild_id = ? AND user_id = ?",
            new_overclock, guild_id, user_id
        )

        return {"ok": True, "method": method, "overclock_until": new_overclock}

    # =========================================================================
    # Slash / Hybrid Group: /mineria
    # =========================================================================

    @commands.hybrid_group(name="mineria", description="⛏️ Sistema de minería cripto: hardware, overclock e ingresos pasivos.")
    async def mineria(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            await self.mineria_panel(ctx)

    # -------------------------------------------------------------------------
    # 1. /mineria panel
    # -------------------------------------------------------------------------
    @mineria.command(name="panel", description="Ver tu estación de minería, hardware y dividendos acumulados.")
    async def mineria_panel(self, ctx: commands.Context):
        embed = await self.build_panel_embed(ctx.guild.id, ctx.author.id, ctx.author.display_name)
        view = MinerControlPanel(self, ctx.guild.id, ctx.author.id)
        await ctx.send(embed=embed, view=view)

    # -------------------------------------------------------------------------
    # 2. /mineria reclamar
    # -------------------------------------------------------------------------
    @mineria.command(name="reclamar", description="Reclamar las ganancias acumuladas en tu depósito de minado.")
    async def mineria_reclamar(self, ctx: commands.Context):
        res = await self.claim_miner(ctx.guild.id, ctx.author.id)
        if not res["ok"]:
            await ctx.send(f"❌ {res['error']}", ephemeral=True)
            return

        embed = discord.Embed(
            title="⛏️ Ganancias Cosechadas con Éxito",
            description=(
                f"Has recolectado **+{res['coins_claimed']:,} 🪙** netos ({res['target_asset']}).\n\n"
                f"• **Rendimiento bruto:** {res['gross']:,} 🪙\n"
                f"• **Tasa eléctrica de red:** -{res['tax']:,} 🪙\n"
                f"• **Ingreso neto:** **+{res['coins_claimed']:,} 🪙**"
            ),
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # 3. /mineria mejorar
    # -------------------------------------------------------------------------
    @mineria.command(name="mejorar", description="Mejorar el hardware y hashrate de tu rig minero.")
    async def mineria_mejorar(self, ctx: commands.Context):
        res = await self.upgrade_rig(ctx.guild.id, ctx.author.id)
        if not res["ok"]:
            await ctx.send(f"❌ {res['error']}", ephemeral=True)
            return

        tier = res["new_tier"]
        embed = discord.Embed(
            title="⚡ Hardware Minero Actualizado",
            description=(
                f"Has mejorado tu rig a **Nivel {tier['tier']}: {tier['emoji']} {tier['name']}**.\n\n"
                f"• **Potencia de cálculo:** **{tier['hashrate']}**\n"
                f"• **Producción bruta:** **{tier['hourly_rate']:,} 🪙/h** (~**{tier['hourly_rate'] * 24:,} 🪙/día**)\n"
                f"• **Inversión realizada:** **{res['cost']:,} 🪙**"
            ),
            color=discord.Color.gold(),
        )
        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # 4. /mineria moneda
    # -------------------------------------------------------------------------
    @mineria.command(name="moneda", description="Elegir qué criptomoneda minar con tu rig.")
    @app_commands.describe(activo="Moneda objetivo a extraer")
    @app_commands.choices(
        activo=[
            app_commands.Choice(name="🦞 Langostitas (Moneda base directa a cartera)", value="langostitas"),
            app_commands.Choice(name="₿ Bitcoin (BTC - Cartera de trading)", value="btc"),
            app_commands.Choice(name="🔷 Ethereum (ETH - Cartera de trading)", value="eth"),
            app_commands.Choice(name="🟣 Solana (SOL - Cartera de trading)", value="sol"),
            app_commands.Choice(name="✖️ XRP (XRP - Cartera de trading)", value="xrp"),
        ]
    )
    async def mineria_moneda(self, ctx: commands.Context, activo: str):
        if activo not in SUPPORTED_MINING_ASSETS:
            await ctx.send("❌ Moneda no soportada. Elige: `nexocoin`, `btc`, `eth`, `sol`, `xrp`.", ephemeral=True)
            return

        gid = ctx.guild.id
        uid = ctx.author.id
        miner = await self.get_or_create_miner_data(gid, uid)

        if miner["target_asset"] == activo:
            await ctx.send(f"ℹ️ Tu equipo ya está configurado para minar **{SUPPORTED_MINING_ASSETS[activo]['name']}**.", ephemeral=True)
            return

        # Auto-claim existing pending earnings before switching
        await self.claim_miner(gid, uid)

        now_ms = int(datetime.datetime.now(timezone.utc).timestamp() * 1000)
        await self.bot.db.execute(
            "UPDATE crypto_miners SET target_asset = ?, last_claim = ? WHERE guild_id = ? AND user_id = ?",
            activo, now_ms, gid, uid
        )

        asset_info = SUPPORTED_MINING_ASSETS[activo]
        embed = discord.Embed(
            title="🔄 Objetivo de Minado Actualizado",
            description=f"Tu rig ahora acumula **{asset_info['symbol']} {asset_info['name']}** ({asset_info['desc']}).",
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # 5. /mineria overclock
    # -------------------------------------------------------------------------
    @mineria.command(name="overclock", description="Aplicar refrigeración líquida por 24h (+25% de hashrate).")
    async def mineria_overclock(self, ctx: commands.Context):
        res = await self.activate_overclock_action(ctx.guild.id, ctx.author.id)
        if not res["ok"]:
            await ctx.send(f"❌ {res['error']}", ephemeral=True)
            return

        method_str = "1x Pasta Térmica Criogénica de tu inventario" if res["method"] == "item" else f"{OVERCLOCK_COST:,} 🪙"
        embed = discord.Embed(
            title="❄️ Overclock Criogénico Activado",
            description=(
                f"Has activado la refrigeración líquida en tu estación de minado.\n\n"
                f"• **Bono:** **+25% de velocidad de minado**\n"
                f"• **Duración:** 24 horas continuas\n"
                f"• **Recurso empleado:** {method_str}"
            ),
            color=discord.Color.blue(),
        )
        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # 6. /mineria catalogo
    # -------------------------------------------------------------------------
    @mineria.command(name="catalogo", description="Ver el catálogo completo de 31 tiers de hardware minero.")
    @app_commands.describe(pagina="Página del catálogo (1: Niveles 0-15 | 2: Niveles 16-30)")
    async def mineria_catalogo(self, ctx: commands.Context, pagina: int = 1):
        page = 1 if pagina <= 1 else 2
        embed = self._build_catalog_page_embed(page)
        view = CatalogPaginationView(self, ctx.author.id, page)
        await ctx.send(embed=embed, view=view)

    def _build_catalog_page_embed(self, page: int) -> discord.Embed:
        start = 0 if page == 1 else 16
        end = 15 if page == 1 else MAX_RIG_TIER

        embed = discord.Embed(
            title=f"🖥️ Catálogo de Hardware Minero (Página {page}/2)",
            description=(
                "El hardware de minería genera ingresos pasivos en segundo plano (máximo 24 horas por depósito).\n"
                f"*Mostrando niveles {start} al {end}.*"
            ),
            color=discord.Color.gold(),
        )

        for i in range(start, end + 1):
            tier = RIG_TIERS[i]
            cost_str = "Gratis (Hardware inicial)" if tier["upgrade_cost"] == 0 else f"{tier['upgrade_cost']:,} 🪙"
            tax_pct = int(get_mining_tax_rate(tier["tier"]) * 100)

            embed.add_field(
                name=f"{tier['emoji']} Nivel {tier['tier']}: {tier['name']}",
                value=(
                    f"• **Coste de mejora:** {cost_str}\n"
                    f"• **Potencia:** {tier['hashrate']}\n"
                    f"• **Producción bruta:** `{tier['hourly_rate']:,} 🪙/h` (~**{tier['hourly_rate'] * 24:,} 🪙/día**)\n"
                    f"• **Tasa eléctrica:** `{tax_pct}%`\n"
                    f"• *{tier['description']}*"
                ),
                inline=False,
            )

        embed.set_footer(text="Mejora tu rig con /mineria mejorar")
        return embed


class CatalogPaginationView(discord.ui.View):
    """Button pagination for the 31-tier mining catalog."""

    def __init__(self, cog: Mineria, author_id: int, current_page: int):
        super().__init__(timeout=120)
        self.cog = cog
        self.author_id = author_id
        self.current_page = current_page
        self._update_buttons()

    def _update_buttons(self):
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                if child.custom_id == "cat_p1":
                    child.disabled = (self.current_page == 1)
                elif child.custom_id == "cat_p2":
                    child.disabled = (self.current_page == 2)

    @discord.ui.button(label="Página 1 (Nvl 0-15)", style=discord.ButtonStyle.primary, custom_id="cat_p1")
    async def btn_p1(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("❌ Solo quien ejecutó el comando puede cambiar de página.", ephemeral=True)
            return
        self.current_page = 1
        self._update_buttons()
        embed = self.cog._build_catalog_page_embed(1)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Página 2 (Nvl 16-30)", style=discord.ButtonStyle.primary, custom_id="cat_p2")
    async def btn_p2(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("❌ Solo quien ejecutó el comando puede cambiar de página.", ephemeral=True)
            return
        self.current_page = 2
        self._update_buttons()
        embed = self.cog._build_catalog_page_embed(2)
        await interaction.response.edit_message(embed=embed, view=self)


async def setup(bot: commands.Bot):
    await bot.add_cog(Mineria(bot))
