"""
cogs/asalto.py - Tactical Cooperative Heists, QTE Crisis Events, Relics, and Black Market.
Migrated from Nexo TypeScript source with full feature parity.
"""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy_db import EconomyDB
from utils.economy.cog_guards import EconomyCogMixin

def n(amount: int | float) -> str:
    return f"🪙 **{int(amount):,}** nexocoin"


HEIST_COOLDOWN_MS = 30 * 60 * 1000  # 30 min cooldown per target

# ── 7 Tactical Roles ──
HEIST_ROLES = {
    "hacker": {
        "id": "hacker",
        "name": "Hacker Cibernético",
        "emoji": "🧠",
        "desc": "+5% éxito base (+1.5%/lvl) y anula defensas electrónicas.",
        "winBonus": 0.05,
        "winPerLvl": 0.015,
        "lootBonus": 0.0,
    },
    "demoliciones": {
        "id": "demoliciones",
        "name": "Experto en Demoliciones",
        "emoji": "💣",
        "desc": "+15% botín (+3%/lvl) y brecha de bóvedas acorazadas.",
        "winBonus": 0.0,
        "winPerLvl": 0.0,
        "lootBonus": 0.15,
        "lootPerLvl": 0.03,
    },
    "conductor": {
        "id": "conductor",
        "name": "Piloto de Fuga",
        "emoji": "🚗",
        "desc": "35% rescate de arrestos (+4%/lvl) ante fallos.",
        "winBonus": 0.04,
        "winPerLvl": 0.01,
        "lootBonus": 0.0,
        "rescueChance": 0.35,
        "rescuePerLvl": 0.04,
    },
    "tirador": {
        "id": "tirador",
        "name": "Tirador / Enforcer",
        "emoji": "🔫",
        "desc": "+6% éxito base (+1.5%/lvl) y contención de guardias.",
        "winBonus": 0.06,
        "winPerLvl": 0.015,
        "lootBonus": 0.0,
    },
    "infiltrador": {
        "id": "infiltrador",
        "name": "Infiltrador Silencioso",
        "emoji": "🕵️",
        "desc": "+5% éxito (+1.5%/lvl), anula trampas y aporta botín sigiloso.",
        "winBonus": 0.05,
        "winPerLvl": 0.015,
        "lootBonus": 0.05,
    },
    "medico": {
        "id": "medico",
        "name": "Médico de Combate",
        "emoji": "🩺",
        "desc": "+4% éxito (+1%/lvl), -40% tiempo en calabozo y soporte vital.",
        "winBonus": 0.04,
        "winPerLvl": 0.01,
        "lootBonus": 0.0,
        "jailReduction": 0.40,
    },
    "negociador": {
        "id": "negociador",
        "name": "Negociador / Mente Maestra",
        "emoji": "🎙️",
        "desc": "+4% éxito (+1%/lvl) y -30% multas judiciales ante capturas.",
        "winBonus": 0.04,
        "winPerLvl": 0.01,
        "lootBonus": 0.0,
        "fineReduction": 0.30,
    },
}

# ── 8 Standard Targets + 1 Secret Target ──
HEIST_TARGETS = {
    "banco": {
        "id": "banco",
        "name": "Banco Central de Nexo",
        "emoji": "🏛️",
        "desc": "Bóveda acorazada subterránea del tesoro estatal.",
        "minCrew": 1,
        "baseLootMin": 35_000,
        "baseLootMax": 65_000,
        "baseSuccess": 75,
        "isSecret": False,
    },
    "casino": {
        "id": "casino",
        "name": "Gran Casino Royal Nexo",
        "emoji": "🎰",
        "desc": "Cámara de conteo y recaudación de las salas VIP y ruletas de diamantes.",
        "minCrew": 2,
        "baseLootMin": 50_000,
        "baseLootMax": 90_000,
        "baseSuccess": 70,
        "isSecret": False,
    },
    "mansion": {
        "id": "mansion",
        "name": "Mansión del Magnate de la Colina",
        "emoji": "🏰",
        "desc": "Residencia fortificada con joyas, obras de arte y cámaras antipánico.",
        "minCrew": 2,
        "baseLootMin": 70_000,
        "baseLootMax": 125_000,
        "baseSuccess": 65,
        "isSecret": False,
    },
    "museo": {
        "id": "museo",
        "name": "Museo Imperial de Antigüedades Arcanas",
        "emoji": "🏛️",
        "desc": "Galería imperial fortificada con joyas dinásticas y coronas de oro.",
        "minCrew": 2,
        "baseLootMin": 60_000,
        "baseLootMax": 110_000,
        "baseSuccess": 68,
        "isSecret": False,
    },
    "tren_blindado": {
        "id": "tren_blindado",
        "name": "Tren Blindado Transcontinental",
        "emoji": "🚂",
        "desc": "Convoy ferroviario armado en marcha con lingotes de oro y platino.",
        "minCrew": 3,
        "baseLootMin": 85_000,
        "baseLootMax": 150_000,
        "baseSuccess": 60,
        "isSecret": False,
    },
    "empresa": {
        "id": "empresa",
        "name": "Sede Cuántica de Nexo Corp",
        "emoji": "🏢",
        "desc": "Complejo corporativo con servidores fríos de criptos y patentes cuánticas.",
        "minCrew": 3,
        "baseLootMin": 100_000,
        "baseLootMax": 180_000,
        "baseSuccess": 58,
        "isSecret": False,
    },
    "submarino": {
        "id": "submarino",
        "name": "Submarino Nuclear 'Leviathan'",
        "emoji": "⚓",
        "desc": "Coloso nuclear sumergido en aguas abisales con reactores de fusión.",
        "minCrew": 4,
        "baseLootMin": 130_000,
        "baseLootMax": 220_000,
        "baseSuccess": 52,
        "isSecret": False,
    },
    "estacion_espacial": {
        "id": "estacion_espacial",
        "name": "Estación Orbital Quantum Nexo",
        "emoji": "🛰️",
        "desc": "Estación en órbita terrestre con depósitos de antimateria pura.",
        "minCrew": 4,
        "baseLootMin": 180_000,
        "baseLootMax": 320_000,
        "baseSuccess": 48,
        "isSecret": False,
    },
    "davito": {
        "id": "davito",
        "name": "Fortaleza Inexpugnable de Davito",
        "emoji": "👑",
        "desc": "El bastión definitivo prohibido. Dificultad extrema (<1% base).",
        "minCrew": 5,
        "baseLootMin": 100_000_000,
        "baseLootMax": 100_000_000,
        "baseSuccess": 35,
        "isSecret": True,
    },
}

STANDARD_TARGETS = [
    "banco", "casino", "mansion", "museo", "tren_blindado",
    "empresa", "submarino", "estacion_espacial",
]

# Black Market Contraband Gear
BLACK_MARKET_ITEMS = [
    {"id": "c4", "name": "Carga C4 de Demolición", "price": 4500, "emoji": "💣", "desc": "+25% botín saqueado en el asalto."},
    {"id": "inhibidor_emp", "name": "Inhibidor EMP", "price": 5000, "emoji": "📟", "desc": "+8% probabilidad de éxito en el asalto."},
    {"id": "taladro_termico", "name": "Taladro Térmico", "price": 6500, "emoji": "🔥", "desc": "+35% botín adicional en asaltos exitosos."},
    {"id": "furgon_blindado", "name": "Furgón Blindado Modificado", "price": 7500, "emoji": "🚗", "desc": "60% rescate de banda si falla el asalto."},
    {"id": "mascara_balistica", "name": "Máscara Balística", "price": 3500, "emoji": "🎭", "desc": "Reduce a 3 min el calabozo si eres arrestado."},
    {"id": "adrenalina", "name": "Inyección de Adrenalina", "price": 4000, "emoji": "💉", "desc": "Segunda oportunidad (+20%) si falla por poco."},
]

# Relics Catalogue
HEIST_RELICS = {
    "banco_bono_1929": {"name": "Bono al Portador de 1929", "target": "banco", "emoji": "📜", "rarity": "Rara", "pawn": 120_000},
    "banco_placa_oro": {"name": "Placa de Oro de la Reserva", "target": "banco", "emoji": "🏛️", "rarity": "Épica", "pawn": 200_000},
    "banco_llave_titanio": {"name": "Llave Maestra de Titanio", "target": "banco", "emoji": "🗝️", "rarity": "Mítica", "pawn": 450_000},
    "casino_mazo_dorado": {"name": "Mazo Dorado del Tahúr", "target": "casino", "emoji": "🃏", "rarity": "Rara", "pawn": 150_000},
    "casino_ficha_platino": {"name": "Ficha de Platino VIP", "target": "casino", "emoji": "🪙", "rarity": "Épica", "pawn": 350_000},
    "casino_diamante_azul": {"name": "Diamante Azul de la Ruleta", "target": "casino", "emoji": "💎", "rarity": "Mítica", "pawn": 600_000},
    "mansion_reloj_patek": {"name": "Reloj de Bolsillo Patek Oro", "target": "mansion", "emoji": "⌚", "rarity": "Rara", "pawn": 180_000},
    "mansion_oleo_barroco": {"name": "Óleo sobre Lienzo Barroco", "target": "mansion", "emoji": "🖼️", "rarity": "Épica", "pawn": 400_000},
    "museo_daga_obsidiana": {"name": "Daga Ceremonial Obsidiana", "target": "museo", "emoji": "🗡️", "rarity": "Épica", "pawn": 500_000},
    "museo_sarcofago_dorado": {"name": "Sarcófago Dorado del Faraón", "target": "museo", "emoji": "👑", "rarity": "Legendaria", "pawn": 1_200_000},
    "tren_lingote_zar": {"name": "Lingote de Oro del Zar", "target": "tren_blindado", "emoji": "🚂", "rarity": "Épica", "pawn": 450_000},
    "empresa_chip_cuantico": {"name": "Prototipo de Chip Cuántico", "target": "empresa", "emoji": "💻", "rarity": "Legendaria", "pawn": 1_500_000},
    "submarino_torpedo_fusion": {"name": "Núcleo de Torpedo de Fusión", "target": "submarino", "emoji": "⚓", "rarity": "Legendaria", "pawn": 1_800_000},
    "estacion_cristal_antimateria": {"name": "Cápsula de Antimateria Pura", "target": "estacion_espacial", "emoji": "🌌", "rarity": "Legendaria", "pawn": 2_500_000},
    "davito_corona_absoluta": {"name": "Corona Absoluta de Davito", "target": "davito", "emoji": "👑", "rarity": "Trascendente", "pawn": 25_000_000},
}


class HeistRoleSelect(discord.ui.Select):
    """Select menu to pick active role during lobby phase."""

    def __init__(self, lobby_view: HeistLobbyView) -> None:
        self.lobby_view = lobby_view
        options = [
            discord.SelectOption(
                label=r["name"],
                value=r["id"],
                emoji=r["emoji"],
                description=r["desc"][:100],
            )
            for r in HEIST_ROLES.values()
        ]
        super().__init__(placeholder="Elige tu rol táctico para este asalto...", options=options, min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        uid = interaction.user.id
        if uid not in self.lobby_view.crew:
            await interaction.response.send_message("Primero debes unirte a la banda del golpe.", ephemeral=True)
            return

        role_id = self.values[0]
        self.lobby_view.crew[uid]["role"] = role_id
        await self.lobby_view.update_message(interaction)


class HeistLobbyView(discord.ui.View):
    """Interactive lobby view for crew assembly and role configuration."""

    def __init__(self, cog: Asalto, target_key: str, leader: discord.Member, message: Optional[discord.Message] = None) -> None:
        super().__init__(timeout=60.0)
        self.cog = cog
        self.target_key = target_key
        self.target_def = HEIST_TARGETS[target_key]
        self.leader = leader
        self.message = message
        self.crew: dict[int, dict] = {
            leader.id: {"user": leader, "role": "tirador"}
        }
        self.started = False
        self.add_item(HeistRoleSelect(self))

    async def update_message(self, interaction: Optional[discord.Interaction] = None) -> None:
        embed = self.build_lobby_embed()
        if interaction and not interaction.response.is_done():
            await interaction.response.edit_message(embed=embed, view=self)
        elif self.message:
            await self.message.edit(embed=embed, view=self)

    def build_lobby_embed(self) -> discord.Embed:
        target = self.target_def
        max_crew = 24 if target.get("isSecret") else 12
        crew_count = len(self.crew)

        embed = discord.Embed(
            title=f"🚨 Planificación de Asalto: {target['name']}",
            description=f"*{target['desc']}*\n\n"
                        f"Líder de la banda: {self.leader.mention}\n"
                        f"Capacidad de la banda: **{crew_count}/{max_crew}** operativos\n"
                        f"Mínimo requerido: **{target['minCrew']}** miembros",
            color=discord.Color.dark_red(),
        )

        crew_lines = []
        for uid, member_data in self.crew.items():
            user = member_data["user"]
            role_id = member_data["role"]
            role_def = HEIST_ROLES.get(role_id, HEIST_ROLES["tirador"])
            crew_lines.append(f"• {role_def['emoji']} **{user.display_name}** — *{role_def['name']}*")

        embed.add_field(name="Operativos alistados en la banda", value="\n".join(crew_lines) if crew_lines else "Nadie alistado aún.", inline=False)
        embed.set_footer(text="Haz clic en 'Unirse al Golpe' y selecciona tu rol táctico en el menú.")
        return embed

    @discord.ui.button(label="Unirse al Golpe", style=discord.ButtonStyle.primary, emoji="🔫")
    async def join_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        uid = interaction.user.id
        gid = interaction.guild_id

        # Jail check
        is_jailed, rem = await self.cog.economy_db.check_jail(gid, uid)
        if is_jailed:
            await interaction.response.send_message("No puedes unirte al asalto: estás en el calabozo.", ephemeral=True)
            return

        # Police check
        policia_cog = self.cog.bot.get_cog("Policia")
        if policia_cog and hasattr(policia_cog, "is_user_police"):
            if await policia_cog.is_user_police(gid, uid):
                await interaction.response.send_message("Eres un oficial de policía activo. Debes desertar con `/policia desertar` para unirte a asaltos.", ephemeral=True)
                return

        max_crew = 24 if self.target_def.get("isSecret") else 12
        if len(self.crew) >= max_crew:
            await interaction.response.send_message("La banda de asalto ha alcanzado la capacidad máxima.", ephemeral=True)
            return

        if uid in self.crew:
            await interaction.response.send_message("Ya formas parte de la banda de asalto.", ephemeral=True)
            return

        # Assign user active role from profile or default
        prof = await self.cog.bot.db.fetch(
            "SELECT active_role FROM user_heist_profiles WHERE guild_id = ? AND user_id = ?",
            str(gid), str(uid)
        )
        def_role = prof[0] if prof and prof[0] in HEIST_ROLES else "tirador"

        self.crew[uid] = {"user": interaction.user, "role": def_role}
        await self.update_message(interaction)

    @discord.ui.button(label="Iniciar Ahora", style=discord.ButtonStyle.success, emoji="💥")
    async def start_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.leader.id:
            await interaction.response.send_message("Solo el líder de la banda puede dar la orden de asalto.", ephemeral=True)
            return

        if len(self.crew) < self.target_def["minCrew"]:
            await interaction.response.send_message(f"Se requieren al menos **{self.target_def['minCrew']}** miembros para asaltar este objetivo.", ephemeral=True)
            return

        self.started = True
        self.stop()
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(view=self)
        await self.cog.execute_heist(interaction.channel, self)

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.danger, emoji="❌")
    async def cancel_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if interaction.user.id != self.leader.id:
            await interaction.response.send_message("Solo el líder puede cancelar el asalto.", ephemeral=True)
            return

        self.stop()
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(
            embed=discord.Embed(title="❌ Asalto Abortado", description=f"El golpe a **{self.target_def['name']}** ha sido cancelado por el líder.", color=discord.Color.dark_grey()),
            view=self
        )

    async def on_timeout(self) -> None:
        if not self.started and self.message:
            for child in self.children:
                child.disabled = True
            try:
                if len(self.crew) >= self.target_def["minCrew"]:
                    await self.message.edit(view=self)
                    # Automatically execute heist on lobby timeout if minimum crew reached
                    channel = self.message.channel
                    await self.cog.execute_heist(channel, self)
                else:
                    await self.message.edit(
                        embed=discord.Embed(title="⏳ Convocatoria Expirada", description=f"No se reunió el equipo mínimo de {self.target_def['minCrew']} miembros para el golpe.", color=discord.Color.dark_grey()),
                        view=self
                    )
            except Exception:
                pass


class HeistQteView(discord.ui.View):
    """Interactive crisis incident decision buttons."""

    def __init__(self, crew_user_ids: list[int], recommended_role: str) -> None:
        super().__init__(timeout=15.0)
        self.crew_user_ids = crew_user_ids
        self.recommended_role = recommended_role
        self.chosen_id: Optional[str] = None
        self.solver: Optional[discord.Member] = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id not in self.crew_user_ids:
            await interaction.response.send_message("Solo los miembros de la banda de asalto pueden reaccionar a esta crisis.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Ataque Sigiloso / Neutralización", style=discord.ButtonStyle.primary, emoji="🥷")
    async def opt1(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.chosen_id = "stealth"
        self.solver = interaction.user
        self.stop()
        await interaction.response.defer()

    @discord.ui.button(label="Cortocircuito / Ciberintervención", style=discord.ButtonStyle.primary, emoji="💻")
    async def opt2(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.chosen_id = "hack"
        self.solver = interaction.user
        self.stop()
        await interaction.response.defer()

    @discord.ui.button(label="Brecha Explosiva Directa", style=discord.ButtonStyle.danger, emoji="💣")
    async def opt3(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.chosen_id = "demo"
        self.solver = interaction.user
        self.stop()
        await interaction.response.defer()


class Asalto(EconomyCogMixin, commands.Cog):
    """Cog para asaltos cooperativos tácticos, niveles de seguridad de objetivos y reliquias."""

    economy_module_label = "asaltos"

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self.active_lobbies: dict[int, HeistLobbyView] = {}

    @property
    def economy_db(self) -> EconomyDB:
        if not hasattr(self.bot, "economy_db") or self.bot.economy_db is None:
            self.bot.economy_db = EconomyDB(self.bot.db)
        return self.bot.economy_db

    asalto_group = app_commands.Group(
        name="asalto",
        description="Sistema de asaltos cooperativos, roles tácticos, QTEs y reliquias históricas",
        guild_only=True,
    )

    async def _is_staff(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == getattr(self.bot, "super_owner_id", 0):
            return True
        perms = interaction.permissions
        return perms.administrator or perms.manage_guild

    async def is_davito_unlocked(self, guild_id: int) -> bool:
        """Davito unlocks only when all 8 standard targets reach Level 10."""
        for tid in STANDARD_TARGETS:
            row = await self.bot.db.fetch(
                "SELECT security_level FROM heist_target_security WHERE guild_id = ? AND target_id = ?",
                str(guild_id), tid
            )
            lvl = row[0] if row else 1
            if lvl < 10:
                return False
        return True

    # -------------------------------------------------------------------------
    # Public method for start heist flow
    # -------------------------------------------------------------------------
    async def start_heist_flow(self, interaction: discord.Interaction, target_id: str = "banco") -> None:
        gid = interaction.guild_id
        leader = interaction.user
        target_key = target_id.lower().strip()

        if target_key not in HEIST_TARGETS:
            target_key = "banco"

        target_def = HEIST_TARGETS[target_key]

        # Check secret target
        if target_def.get("isSecret") and not await self.is_davito_unlocked(gid):
            await interaction.response.send_message(
                embed=discord.Embed(title="🔒 Objetivo Desconocido", description="La Fortaleza de Davito permanece oculta. Debes llevar los 8 objetivos estándar a Nivel 10.", color=discord.Color.red()),
                ephemeral=True
            )
            return

        # Check existing lobby
        if gid in self.active_lobbies:
            existing = self.active_lobbies[gid]
            if not existing.is_finished():
                await interaction.response.send_message(
                    embed=discord.Embed(title="⚠️ Asalto en curso", description="Ya hay una banda preparando un asalto en este servidor.", color=discord.Color.orange()),
                    ephemeral=True
                )
                return

        # Check target cooldown (reduced by gang upgrade antena)
        sec_row = await self.bot.db.fetch(
            "SELECT security_level, last_heist_at FROM heist_target_security WHERE guild_id = ? AND target_id = ?",
            str(gid), target_key
        )
        now_ms = int(time.time() * 1000)
        last_heist_at = sec_row[1] if sec_row else 0

        # Gang antenna bonus check
        gang_info = await self.economy_db.get_gang(gid, leader.id)
        reduction_ms = 0
        if gang_info:
            upgrades = await self.economy_db.get_gang_upgrades(gid, gang_info["id"])
            antena_lvl = upgrades.get("antena", 0)
            reduction_ms = min(15 * 60 * 1000, antena_lvl * 3 * 60 * 1000)

        effective_cd = max(15 * 60 * 1000, HEIST_COOLDOWN_MS - reduction_ms)

        if last_heist_at and (now_ms - last_heist_at) < effective_cd:
            rem_ts = int((last_heist_at + effective_cd) / 1000)
            await interaction.response.send_message(
                embed=discord.Embed(
                    title=f"🚨 Alerta Roja: {target_def['name']}",
                    description=f"Las defensas de este objetivo están en alerta máxima.\nEstará disponible <t:{rem_ts}:R> (<t:{rem_ts}:f>).",
                    color=discord.Color.red()
                ),
                ephemeral=True
            )
            return

        # Jail check
        is_jailed, rem = await self.economy_db.check_jail(gid, leader.id)
        if is_jailed:
            await interaction.response.send_message(embed=discord.Embed(title="🚨 Calabozo", description="Estás bajo arresto.", color=discord.Color.red()), ephemeral=True)
            return

        # Police check
        policia_cog = self.bot.get_cog("Policia")
        if policia_cog and hasattr(policia_cog, "is_user_police"):
            if await policia_cog.is_user_police(gid, leader.id):
                await interaction.response.send_message(
                    embed=discord.Embed(title="⚠️ Incompatibilidad", description="Eres un oficial de policía activo. Debes desertar con `/policia desertar` para organizar asaltos.", color=discord.Color.red()),
                    ephemeral=True
                )
                return

        lobby_view = HeistLobbyView(self, target_key, leader)
        self.active_lobbies[gid] = lobby_view

        embed = lobby_view.build_lobby_embed()
        await interaction.response.send_message(embed=embed, view=lobby_view)
        msg = await interaction.original_response()
        lobby_view.message = msg

    # -------------------------------------------------------------------------
    # Execution & Resolution Engine
    # -------------------------------------------------------------------------
    async def execute_heist(self, channel: discord.abc.Messageable, lobby: HeistLobbyView) -> None:
        gid = channel.guild.id
        target = lobby.target_def
        crew = lobby.crew
        crew_uids = list(crew.keys())
        now_ms = int(time.time() * 1000)

        # 1. Fetch current target security level
        sec_row = await self.bot.db.fetch(
            "SELECT security_level, consecutive_wins FROM heist_target_security WHERE guild_id = ? AND target_id = ?",
            str(gid), target["id"]
        )
        sec_lvl = sec_row[0] if sec_row else 1
        consec_wins = sec_row[1] if sec_row else 0

        # Maximum win rate cap for security level: 82 - (level - 1) * 3
        max_win_cap = 82 - (sec_lvl - 1) * 3

        # Police dispatch alert if security level >= 6
        if sec_lvl >= 6:
            police_rows = await self.bot.db.fetch_all(
                "SELECT user_id FROM police_officers WHERE guild_id = ? AND cooldown_until <= ? AND rank != 'Desertor'",
                str(gid), now_ms
            )
            if police_rows:
                police_pings = " ".join([f"<@{r[0]}>" for r in police_rows[:5]])
                await channel.send(f"🚨 **DESPACHO DE EMERGENCIA POLICIAL (CÓDIGO ROJO)**: ¡Intrusión armada detectada en **{target['name']}** (Nivel {sec_lvl})!\n{police_pings}")

        # 2. Crisis / QTE Minigame Phase
        crisis_embed = discord.Embed(
            title=f"⚠️ Crisis Táctica durante la Incursión: {target['name']}",
            description="¡Se ha activado una contingencia de seguridad en las compuertas principales!\n"
                        "Los operativos tienen **15 segundos** para actuar coordinadamente.",
            color=discord.Color.gold(),
        )
        qte_view = HeistQteView(crew_uids, "hacker")
        crisis_msg = await channel.send(embed=crisis_embed, view=qte_view)

        await qte_view.wait()

        qte_bonus = 0.0
        qte_loot_bonus = 0.0
        if qte_view.chosen_id:
            # Selected option
            success_roll = random.random() * 100
            # 85% success chance if crew has matching role, otherwise 50%
            has_matching = any(m["role"] in ("hacker", "infiltrador") for m in crew.values())
            threshold = 85.0 if has_matching else 50.0

            if success_roll < threshold:
                qte_bonus = 0.06
                qte_loot_bonus = 0.12
                await crisis_msg.edit(
                    embed=discord.Embed(title="✅ Crisis Resuelta con Éxito", description=f"{qte_view.solver.mention} neutralizó los sistemas defensivos a tiempo (+6% éxito, +12% botín).", color=discord.Color.green()),
                    view=None
                )
            else:
                qte_bonus = -0.05
                await crisis_msg.edit(
                    embed=discord.Embed(title="⚠️ Fallo en la Maniobra", description="La maniobra defensiva alertó a los guardias blindados (-5% éxito).", color=discord.Color.red()),
                    view=None
                )
        else:
            qte_bonus = -0.10
            await crisis_msg.edit(
                embed=discord.Embed(title="⏰ Tiempo Agotado", description="La banda dudó demasiado. Las alarmas ultrasónicas se dispararon (-10% éxito).", color=discord.Color.red()),
                view=None
            )

        await asyncio.sleep(2)

        # 3. Calculate Win Rate & Loot Multipliers
        base_win = target["baseSuccess"] / 100.0
        role_win_bonus = 0.0
        role_loot_bonus = 0.0
        rescue_chance = 0.0
        fine_reduction = 0.0
        jail_reduction = 0.0

        for uid, m in crew.items():
            r_id = m["role"]
            r_def = HEIST_ROLES.get(r_id, HEIST_ROLES["tirador"])

            # Role state level
            role_row = await self.bot.db.fetch(
                "SELECT level FROM user_heist_roles WHERE guild_id = ? AND user_id = ? AND role_id = ?",
                str(gid), str(uid), r_id
            )
            r_lvl = role_row[0] if role_row else 1

            role_win_bonus += r_def.get("winBonus", 0.0) + (r_lvl - 1) * r_def.get("winPerLvl", 0.0)
            role_loot_bonus += r_def.get("lootBonus", 0.0) + (r_lvl - 1) * r_def.get("lootPerLvl", 0.0)

            if "rescueChance" in r_def:
                rescue_chance += r_def["rescueChance"] + (r_lvl - 1) * r_def.get("rescuePerLvl", 0.0)
            if "fineReduction" in r_def:
                fine_reduction += r_def["fineReduction"]
            if "jailReduction" in r_def:
                jail_reduction += r_def["jailReduction"]

        # Role synergies
        roles_set = {m["role"] for m in crew.values()}
        if "hacker" in roles_set and "infiltrador" in roles_set:
            role_win_bonus += 0.025
            role_loot_bonus += 0.08
        if "demoliciones" in roles_set and "tirador" in roles_set:
            role_win_bonus += 0.025
            role_loot_bonus += 0.10
        if "conductor" in roles_set and "medico" in roles_set:
            role_win_bonus += 0.02
            jail_reduction += 0.25
        if len(roles_set) >= 5:
            role_win_bonus += 0.035
            role_loot_bonus += 0.12

        # Check gear from leader's inventory
        leader_id = lobby.leader.id
        if await self.economy_db.take_item(gid, leader_id, "inhibidor_emp", 1):
            role_win_bonus += 0.08
        if await self.economy_db.take_item(gid, leader_id, "c4", 1):
            role_loot_bonus += 0.25
        if await self.economy_db.take_item(gid, leader_id, "taladro_termico", 1):
            role_loot_bonus += 0.35
        if await self.economy_db.take_item(gid, leader_id, "furgon_blindado", 1):
            rescue_chance += 0.60
        if await self.economy_db.take_item(gid, leader_id, "mascara_balistica", 1):
            jail_reduction += 0.50

        # Total calculated probability
        calculated_prob = base_win + role_win_bonus + qte_bonus
        final_win_prob = min(max_win_cap / 100.0, max(0.10, calculated_prob))

        # Resolution roll
        roll = random.random()
        heist_success = roll < final_win_prob

        # Update target security cooldown & level
        new_sec_lvl = min(10, sec_lvl + 1) if heist_success else max(1, sec_lvl - 1)
        new_consec = (consec_wins + 1) if heist_success else 0

        await self.bot.db.execute(
            """INSERT INTO heist_target_security (guild_id, target_id, security_level, consecutive_wins, last_heist_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(guild_id, target_id) DO UPDATE SET
                   security_level = excluded.security_level,
                   consecutive_wins = excluded.consecutive_wins,
                   last_heist_at = excluded.last_heist_at,
                   updated_at = excluded.updated_at""",
            str(gid), target["id"], new_sec_lvl, new_consec, now_ms, now_ms
        )

        if heist_success:
            # --- VICTORY RESOLUTION ---
            base_loot = random.randint(target["baseLootMin"], target["baseLootMax"])
            security_mult = 1.0 + (sec_lvl - 1) * 0.45
            total_loot = int(base_loot * security_mult * (1.0 + role_loot_bonus + qte_loot_bonus))

            split_loot = total_loot // len(crew)

            # Award loot & XP to each member
            for uid, m in crew.items():
                await self.economy_db.modify_balance(gid, uid, cash_delta=split_loot, bank_delta=0, source=f"heist_win:{target['id']}")

                # Update user heist role XP (+40 XP)
                await self.bot.db.execute(
                    """INSERT INTO user_heist_roles (guild_id, user_id, role_id, level, xp)
                       VALUES (?, ?, ?, 1, 40)
                       ON CONFLICT(guild_id, user_id, role_id) DO UPDATE SET xp = xp + 40""",
                    str(gid), str(uid), m["role"]
                )

                # Update heist profile stats
                await self.bot.db.execute(
                    """INSERT INTO user_heist_profiles (guild_id, user_id, total_heists, heists_won, total_loot, reputation, active_role)
                       VALUES (?, ?, 1, 1, ?, 35, ?)
                       ON CONFLICT(guild_id, user_id) DO UPDATE SET
                           total_heists = total_heists + 1,
                           heists_won = heists_won + 1,
                           total_loot = total_loot + excluded.total_loot,
                           reputation = reputation + 35""",
                    str(gid), str(uid), split_loot, m["role"]
                )

            # Relic drop roll (10-25%, 100% on Davito)
            relic_dropped = None
            drop_chance = 100.0 if target.get("isSecret") else 20.0
            if random.random() * 100 < drop_chance:
                possible_relics = [r for r in HEIST_RELICS.values() if r["target"] == target["id"]]
                if possible_relics:
                    relic_dropped = random.choice(possible_relics)
                    relic_uuid = str(uuid.uuid4())
                    lucky_member = random.choice(list(crew.keys()))
                    await self.bot.db.execute(
                        """INSERT INTO user_heist_relics (id, guild_id, user_id, relic_id, target_id, obtained_at, is_displayed)
                           VALUES (?, ?, ?, ?, ?, ?, 1)""",
                        relic_uuid, str(gid), str(lucky_member), relic_dropped["name"], target["id"], now_ms
                    )

            # Gang tribute and territory progression
            leader_gang = await self.economy_db.get_gang(gid, leader_id)
            if leader_gang:
                gang_cut = int(total_loot * 0.05)
                await self.economy_db.modify_gang_vault(gid, leader_gang["id"], gang_cut)

            embed = discord.Embed(
                title=f"🏆 ¡GOLPE MAESTRO EN {target['name'].upper()}!",
                description=f"La banda ha quebrado las defensas acorazadas y extraído el botín intacto.\n\n"
                            f"• **Botín Total Saqueado:** {n(total_loot)}\n"
                            f"• **Reparto por Operativo ({len(crew)}):** {n(split_loot)}\n"
                            f"• **Nivel de Seguridad Futuro:** Nivel {new_sec_lvl} / 10\n"
                            f"• **Experiencia de Rol:** +40 XP para cada operativo",
                color=discord.Color.green(),
            )
            if relic_dropped:
                embed.add_field(
                    name="✨ ¡RELIQUIA HISTÓRICA EXTRAÍDA!",
                    value=f"{relic_dropped['emoji']} **{relic_dropped['name']}** (*{relic_dropped['rarity']}*)\nValor de empeño: {n(relic_dropped['pawn'])}",
                    inline=False,
                )

            await channel.send(embed=embed)
        else:
            # --- DEFEAT & CAPTURE RESOLUTION ---
            rescued = random.random() < min(0.90, rescue_chance)

            fine_pool = 0
            captured_names = []

            for uid, m in crew.items():
                # Profile update for loss
                await self.bot.db.execute(
                    """INSERT INTO user_heist_profiles (guild_id, user_id, total_heists, heists_won, total_loot, reputation, active_role)
                       VALUES (?, ?, 1, 0, 0, 5, ?)
                       ON CONFLICT(guild_id, user_id) DO UPDATE SET
                           total_heists = total_heists + 1,
                           reputation = reputation + 5""",
                    str(gid), str(uid), m["role"]
                )

                if rescued:
                    continue

                # Fine calculation
                bal = await self.economy_db.get_balance(gid, uid)
                fine = int(max(150, bal["wallet"] * 0.15) * (1.0 - fine_reduction))
                await self.economy_db.modify_balance(gid, uid, cash_delta=-fine, bank_delta=0, source="heist_failed_fine", allow_negative=False)
                fine_pool += fine

                # Jail sentence
                jail_duration = int(300 * (1.0 - jail_reduction))
                await self.economy_db.apply_jail(gid, uid, jail_duration)
                captured_names.append(m["user"].display_name)

            # Reward active police officers with 50% of the fine pool
            policia_cog = self.bot.get_cog("Policia")
            if policia_cog and hasattr(policia_cog, "record_police_intercept"):
                police_rows = await self.bot.db.fetch_all(
                    "SELECT user_id FROM police_officers WHERE guild_id = ? AND cooldown_until <= ? AND rank != 'Desertor'",
                    str(gid), now_ms
                )
                if police_rows:
                    p_uids = [r[0] for r in police_rows]
                    await policia_cog.record_police_intercept(gid, p_uids, fine_pool)

            if rescued:
                embed = discord.Embed(
                    title=f"🚨 GOLPE FALLIDO — ¡HUIDA MILAGROSA EN EL FURGÓN!",
                    description="Las alarmas sonaron y el convoy blindado fue interceptado, pero el **Piloto de Fuga** sorteó los bloqueos del SWAT.\n"
                                "¡La banda logró escapar sin detenciones ni multas judiciales!",
                    color=discord.Color.orange(),
                )
            else:
                embed = discord.Embed(
                    title=f"🚨 ¡ASALTO FRUSTRADO POR LAS FUERZAS DEL ORDEN!",
                    description=f"El equipo táctico del SWAT rodeó la bóveda de **{target['name']}**.\n\n"
                                f"• **Operativos Arrestados:** {', '.join(captured_names) if captured_names else 'Banda completa'}\n"
                                f"• **Multas Judiciales Recaudadas:** {n(fine_pool)}\n"
                                f"• **Destino:** Calabozo penitenciario (usa `/eco usar item:cafe` para salir).",
                    color=discord.Color.red(),
                )

            await channel.send(embed=embed)

    # -------------------------------------------------------------------------
    # 1. /asalto iniciar
    # -------------------------------------------------------------------------
    @asalto_group.command(name="iniciar", description="Convoca y organiza un asalto táctico cooperativo")
    @app_commands.describe(objetivo="Objetivo a asaltar")
    async def iniciar(self, interaction: discord.Interaction, objetivo: Optional[str] = "banco") -> None:
        await self.start_heist_flow(interaction, objetivo or "banco")

    @iniciar.autocomplete("objetivo")
    async def iniciar_objetivo_ac(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        unlocked_davito = await self.is_davito_unlocked(interaction.guild_id)
        choices = []
        for k, v in HEIST_TARGETS.items():
            if v.get("isSecret") and not unlocked_davito:
                continue
            if current.lower() in v["name"].lower() or current.lower() in k.lower():
                choices.append(app_commands.Choice(name=f"{v['emoji']} {v['name']}", value=k))
        return choices[:25]

    # -------------------------------------------------------------------------
    # 2. /asalto info & /asalto objetivos
    # -------------------------------------------------------------------------
    @asalto_group.command(name="info", description="Consulta información, nivel de blindaje y temporizadores de un objetivo")
    @app_commands.describe(objetivo="Objetivo a inspeccionar")
    async def info(self, interaction: discord.Interaction, objetivo: Optional[str] = None) -> None:
        gid = interaction.guild_id
        target_key = (objetivo or "banco").lower().strip()

        if target_key not in HEIST_TARGETS:
            target_key = "banco"

        target = HEIST_TARGETS[target_key]
        if target.get("isSecret") and not await self.is_davito_unlocked(gid):
            await interaction.response.send_message(embed=discord.Embed(title="🔒 Clasificado", description="Objetivo no revelado.", color=discord.Color.red()), ephemeral=True)
            return

        sec_row = await self.bot.db.fetch(
            "SELECT security_level, consecutive_wins, last_heist_at FROM heist_target_security WHERE guild_id = ? AND target_id = ?",
            str(gid), target_key
        )
        sec_lvl = sec_row[0] if sec_row else 1
        consec = sec_row[1] if sec_row else 0
        last_at = sec_row[2] if sec_row else 0

        now_ms = int(time.time() * 1000)
        on_cd = (now_ms - last_at) < HEIST_COOLDOWN_MS
        status_txt = f"🚨 **En Alerta Roja** (Disponible <t:{int((last_at+HEIST_COOLDOWN_MS)/1000)}:R>)" if on_cd else "🟢 **Vigilancia Normal** (¡Listo para asaltar!)"

        embed = discord.Embed(
            title=f"{target['emoji']} Estado de Seguridad: {target['name']}",
            description=f"*{target['desc']}*\n\n"
                        f"• **Estado de Alerta:** {status_txt}\n"
                        f"• **Nivel de Seguridad:** Nivel **{sec_lvl}** / 10\n"
                        f"• **Victorias Consecutivas:** {consec}\n"
                        f"• **Botín Estimado:** {n(target['baseLootMin'])} a {n(target['baseLootMax'])}\n"
                        f"• **Mínimo de Operativos:** {target['minCrew']} personas",
            color=discord.Color.dark_red(),
        )
        await interaction.response.send_message(embed=embed)

    @info.autocomplete("objetivo")
    async def info_ac(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        return await self.iniciar_objetivo_ac(interaction, current)

    @asalto_group.command(name="objetivos", description="Lista general de todos los objetivos de asalto disponibles")
    async def objetivos(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        unlocked_davito = await self.is_davito_unlocked(gid)

        embed = discord.Embed(
            title="🎯 Objetivos de Asalto Metropolitanos",
            description="Supera niveles de seguridad para aumentar el multiplicador de botín.",
            color=discord.Color.dark_red(),
        )

        for tid in STANDARD_TARGETS:
            t = HEIST_TARGETS[tid]
            sec = await self.bot.db.fetch("SELECT security_level FROM heist_target_security WHERE guild_id = ? AND target_id = ?", str(gid), tid)
            lvl = sec[0] if sec else 1
            embed.add_field(
                name=f"{t['emoji']} {t['name']} (`{tid}`)",
                value=f"• Seguridad: **Nivel {lvl}/10**\n• Botín Base: {n(t['baseLootMin'])} a {n(t['baseLootMax'])}\n• Mín: {t['minCrew']} miembros",
                inline=True,
            )

        if unlocked_davito:
            d = HEIST_TARGETS["davito"]
            embed.add_field(name=f"👑 {d['name']}", value="🔥 **¡DESBLOQUEADO!** 100M cada miembro.", inline=False)
        else:
            embed.set_footer(text="Lleva los 8 objetivos a Nivel 10 para desbloquear el objetivo secreto final.")

        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 3. /asalto perfil
    # -------------------------------------------------------------------------
    @asalto_group.command(name="perfil", description="Consulta tu expediente criminal, reputación y roles tácticos")
    @app_commands.describe(usuario="Usuario a consultar")
    async def perfil(self, interaction: discord.Interaction, usuario: Optional[discord.Member] = None) -> None:
        target = usuario or interaction.user
        gid = interaction.guild_id

        prof = await self.bot.db.fetch(
            "SELECT total_heists, heists_won, total_loot, reputation, active_role FROM user_heist_profiles WHERE guild_id = ? AND user_id = ?",
            str(gid), str(target.id)
        )
        total_heists = prof[0] if prof else 0
        heists_won = prof[1] if prof else 0
        total_loot = prof[2] if prof else 0
        reputation = prof[3] if prof else 0
        active_role = prof[4] if prof else "tirador"

        win_rate = (heists_won / total_heists * 100) if total_heists > 0 else 0.0

        embed = discord.Embed(
            title=f"🕶️ Expediente Criminal · {target.display_name}",
            color=discord.Color.dark_red(),
        )
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(name="Reputación ⭐", value=f"**{reputation:,}** pts", inline=True)
        embed.add_field(name="Efectividad", value=f"**{win_rate:.1f}%** ({heists_won}/{total_heists})", inline=True)
        embed.add_field(name="Botín Acumulado", value=n(total_loot), inline=True)
        embed.add_field(name="Rol Principal", value=f"**{HEIST_ROLES.get(active_role, {}).get('name', active_role)}**", inline=True)

        # Tactical gear owned
        inv = await self.economy_db.get_inventory(gid, target.id)
        gear_lines = []
        for item in BLACK_MARKET_ITEMS:
            cnt = inv.get(item["id"], 0)
            if cnt > 0:
                gear_lines.append(f"{item['emoji']} {item['name']} ×{cnt}")

        embed.add_field(name="🎒 Equipamiento Táctico", value="\n".join(gear_lines) if gear_lines else "Sin equipo de asalto.", inline=False)
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 4. /asalto vitrina & /asalto empeñar
    # -------------------------------------------------------------------------
    @asalto_group.command(name="vitrina", description="Vitrina de reliquias y tesoros históricos saqueados")
    @app_commands.describe(usuario="Usuario a consultar")
    async def vitrina(self, interaction: discord.Interaction, usuario: Optional[discord.Member] = None) -> None:
        target = usuario or interaction.user
        gid = interaction.guild_id

        relics = await self.bot.db.fetch_all(
            "SELECT id, relic_id, target_id, obtained_at FROM user_heist_relics WHERE guild_id = ? AND user_id = ?",
            str(gid), str(target.id)
        )
        if not relics:
            await interaction.response.send_message(
                embed=discord.Embed(title=f"🏛️ Vitrina de {target.display_name}", description="Aún no posee ninguna reliquia histórica en exhibición.", color=discord.Color.light_grey()),
                ephemeral=True
            )
            return

        lines = []
        for r in relics:
            r_name = r[1]
            r_def = next((x for x in HEIST_RELICS.values() if x["name"] == r_name), None)
            emoji = r_def["emoji"] if r_def else "🏺"
            rarity = r_def["rarity"] if r_def else "Mítica"
            val = r_def["pawn"] if r_def else 100_000
            lines.append(f"• {emoji} **{r_name}** (*{rarity}*) — Empeño: {n(val)}")

        embed = discord.Embed(
            title=f"🏛️ Vitrina de Reliquias Históricas · {target.display_name}",
            description="\n".join(lines),
            color=discord.Color.gold(),
        )
        embed.set_footer(text="Empeña tus reliquias por dinero líquido con /asalto empeñar <reliquia>")
        await interaction.response.send_message(embed=embed)

    @asalto_group.command(name="empeñar", description="Vende una reliquia histórica de tu vitrina por dinero en efectivo")
    @app_commands.describe(reliquia="Reliquia a empeñar")
    async def empenar(self, interaction: discord.Interaction, reliquia: str) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        row = await self.bot.db.fetch(
            "SELECT id, relic_id FROM user_heist_relics WHERE guild_id = ? AND user_id = ? AND relic_id = ? LIMIT 1",
            str(gid), str(uid), reliquia
        )
        if not row:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Error", description="No posees esa reliquia en tu vitrina.", color=discord.Color.red()), ephemeral=True)
            return

        relic_uuid, relic_name = row[0], row[1]
        r_def = next((x for x in HEIST_RELICS.values() if x["name"] == relic_name), None)
        pawn_val = r_def["pawn"] if r_def else 100_000

        await self.bot.db.execute("DELETE FROM user_heist_relics WHERE id = ?", relic_uuid)
        bal = await self.economy_db.modify_balance(gid, uid, cash_delta=pawn_val, bank_delta=0, source=f"relic_pawn:{relic_name}")

        embed = discord.Embed(
            title="🏷️ Reliquia Empeñada",
            description=f"Has empeñado **{relic_name}** por {n(pawn_val)} en efectivo.\nCartera: {n(bal['wallet'])}",
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed)

    @empenar.autocomplete("reliquia")
    async def empenar_ac(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        rows = await self.bot.db.fetch_all(
            "SELECT DISTINCT relic_id FROM user_heist_relics WHERE guild_id = ? AND user_id = ?",
            str(interaction.guild_id), str(interaction.user.id)
        )
        choices = []
        for r in rows:
            if current.lower() in r[0].lower():
                choices.append(app_commands.Choice(name=r[0], value=r[0]))
        return choices[:25]

    # -------------------------------------------------------------------------
    # 5. /asalto roles
    # -------------------------------------------------------------------------
    @asalto_group.command(name="roles", description="Guía táctica de los 7 roles y sinergias de asalto")
    async def roles(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="🎖️ Roles Tácticos del Sindicato Criminal",
            description="Cada miembro aporta pasivas únicas a la banda durante el golpe:",
            color=discord.Color.dark_red(),
        )
        for r in HEIST_ROLES.values():
            embed.add_field(name=f"{r['emoji']} {r['name']}", value=f"• {r['desc']}", inline=False)

        embed.add_field(
            name="🤝 Sinergias de Escuadrón",
            value="• **Infiltración Cibernética** (Hacker + Infiltrador): +2.5% éxito, +8% botín\n"
                  "• **Fuerza de Choque** (Demo + Tirador): +2.5% éxito, +10% botín\n"
                  "• **Soporte Vital** (Conductor + Médico): +2% éxito, -25% calabozo\n"
                  "• **Sindicato Mayor** (5+ roles distintos): +3.5% éxito, +12% botín",
            inline=False,
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 6. /asalto mercadonegro
    # -------------------------------------------------------------------------
    @asalto_group.command(name="mercadonegro", description="Adquiere equipamiento táctico especial")
    @app_commands.describe(articulo="Artículo a comprar", cantidad="Cantidad")
    async def mercadonegro(self, interaction: discord.Interaction, articulo: str, cantidad: Optional[int] = 1) -> None:
        qty = cantidad or 1
        item = next((it for it in BLACK_MARKET_ITEMS if it["id"] == articulo), None)
        if not item:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Error", description="Artículo no disponible.", color=discord.Color.red()), ephemeral=True)
            return

        cost = item["price"] * qty
        gid = interaction.guild_id
        uid = interaction.user.id

        bal = await self.economy_db.get_balance(gid, uid)
        if bal["wallet"] < cost:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Fondos Insuficientes", description=f"Necesitas {n(cost)} en cartera (tienes {n(bal['wallet'])}).", color=discord.Color.red()),
                ephemeral=True
            )
            return

        await self.economy_db.modify_balance(gid, uid, cash_delta=-cost, bank_delta=0, source=f"black_market:{item['id']}x{qty}")
        await self.economy_db.give_item(gid, uid, item["id"], qty)

        embed = discord.Embed(
            title="📦 Adquisición de Contrabando",
            description=f"Has comprado **{qty}x {item['emoji']} {item['name']}** por {n(cost)}.\n{item['desc']}",
            color=discord.Color.dark_purple(),
        )
        await interaction.response.send_message(embed=embed)

    @mercadonegro.autocomplete("articulo")
    async def mercadonegro_ac(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        choices = []
        for it in BLACK_MARKET_ITEMS:
            if current.lower() in it["name"].lower() or current.lower() in it["id"].lower():
                choices.append(app_commands.Choice(name=f"{it['emoji']} {it['name']} ({n(it['price'])})", value=it["id"]))
        return choices[:25]

    # -------------------------------------------------------------------------
    # 7. /asalto top
    # -------------------------------------------------------------------------
    @asalto_group.command(name="top", description="Ranking de las mayores mentes criminales del sindicato")
    async def top(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        rows = await self.bot.db.fetch_all(
            """SELECT user_id, reputation, heists_won, total_loot, active_role
               FROM user_heist_profiles
               WHERE guild_id = ?
               ORDER BY reputation DESC, total_loot DESC
               LIMIT 10""",
            str(gid)
        )
        if not rows:
            await interaction.response.send_message(embed=discord.Embed(title="🏆 Cuadro de Honor Criminal", description="Aún no hay asaltantes registrados.", color=discord.Color.dark_red()))
            return

        medals = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
        lines = []
        for idx, r in enumerate(rows):
            m = medals[idx] if idx < len(medals) else f"**{idx+1}.**"
            role_def = HEIST_ROLES.get(r[4], HEIST_ROLES["tirador"])
            lines.append(f"{m} <@{r[0]}> — ⭐ **{r[1]:,} pts** · {role_def['emoji']} {r[2]} golpes · {n(r[3])}")

        embed = discord.Embed(
            title="🏆 Élite Criminal de Nexo",
            description="\n".join(lines),
            color=discord.Color.dark_red(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 8. /asalto reiniciar
    # -------------------------------------------------------------------------
    @asalto_group.command(name="reiniciar", description="Desatasca o cancela forzosamente un lobby de asalto activo")
    async def reiniciar(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        if gid in self.active_lobbies:
            lobby = self.active_lobbies.pop(gid)
            lobby.stop()
            await interaction.response.send_message(embed=discord.Embed(title="♻️ Lobby Reiniciado", description="El lobby de asalto activo ha sido cancelado.", color=discord.Color.green()))
        else:
            await interaction.response.send_message(embed=discord.Embed(title="ℹ️ Sin Lobbies", description="No hay ningún lobby de asalto activo en este servidor.", color=discord.Color.blue()), ephemeral=True)

    # -------------------------------------------------------------------------
    # 9. /asalto admin-cooldown & admin-nivel (Staff)
    # -------------------------------------------------------------------------
    @asalto_group.command(name="admin-cooldown", description="Reinicia el cooldown de los asaltos (Staff)")
    @app_commands.describe(objetivo="Objetivo a reiniciar")
    async def admin_cooldown(self, interaction: discord.Interaction, objetivo: Optional[str] = "todos") -> None:
        if not await self._is_staff(interaction):
            await interaction.response.send_message(embed=discord.Embed(title="❌ Acceso Denegado", description="Solo Staff.", color=discord.Color.red()), ephemeral=True)
            return

        gid = interaction.guild_id
        if objetivo == "todos" or not objetivo:
            await self.bot.db.execute("UPDATE heist_target_security SET last_heist_at = 0 WHERE guild_id = ?", str(gid))
            msg = "Se ha reiniciado el cooldown de todos los objetivos de asalto."
        else:
            await self.bot.db.execute("UPDATE heist_target_security SET last_heist_at = 0 WHERE guild_id = ? AND target_id = ?", str(gid), objetivo)
            msg = f"Se ha reiniciado el cooldown de **{objetivo}**."

        await interaction.response.send_message(embed=discord.Embed(title="✅ Cooldown Reseteado", description=msg, color=discord.Color.green()))

    @asalto_group.command(name="admin-nivel", description="Fija el nivel de seguridad de un objetivo de asalto (Staff)")
    @app_commands.describe(objetivo="Objetivo", nivel="Nivel de seguridad (1 a 10)")
    async def admin_nivel(self, interaction: discord.Interaction, objetivo: str, nivel: int) -> None:
        if not await self._is_staff(interaction):
            await interaction.response.send_message(embed=discord.Embed(title="❌ Acceso Denegado", description="Solo Staff.", color=discord.Color.red()), ephemeral=True)
            return

        clamped = max(1, min(10, nivel))
        gid = interaction.guild_id
        now_ms = int(time.time() * 1000)

        await self.bot.db.execute(
            """INSERT INTO heist_target_security (guild_id, target_id, security_level, consecutive_wins, last_heist_at, updated_at)
               VALUES (?, ?, ?, 0, 0, ?)
               ON CONFLICT(guild_id, target_id) DO UPDATE SET security_level = excluded.security_level""",
            str(gid), objetivo, clamped, now_ms
        )

        await interaction.response.send_message(embed=discord.Embed(title="✅ Nivel Actualizado", description=f"La seguridad de **{objetivo}** se ha fijado en **Nivel {clamped}**.", color=discord.Color.green()))


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Asalto(bot))
