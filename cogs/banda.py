"""
cogs/banda.py - Criminal Syndicates, Gang Warfare, Lairs, and Vault Management.

Migrated with feature parity from Nexo TypeScript source:
- /opt/nexo/src/commands/economy/banda.ts
- /opt/nexo/src/modules/economy/gangs.ts
"""

from __future__ import annotations

import logging
import math
import time
import uuid
from typing import Any, Optional

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy_db import EconomyDB
from utils.economy.cog_guards import EconomyCogMixin
from utils.economy.config import get_currency_name

logger = logging.getLogger("dabot.cogs.banda")

GANG_CREATION_COST: int = 50_000
POLICE_COOLDOWN_MS: int = 3 * 24 * 60 * 60 * 1000  # 3 days

GANG_ROLES_INFO: dict[str, dict[str, Any]] = {
    "leader": {"name": "Capo / Padrino", "badge": "👑", "rankLevel": 5},
    "co_leader": {"name": "Lugarteniente", "badge": "🎖️", "rankLevel": 4},
    "sicario": {"name": "Sicario", "badge": "💀", "rankLevel": 3},
    "member": {"name": "Soldado", "badge": "🔫", "rankLevel": 2},
    "recluta": {"name": "Recluta", "badge": "🔰", "rankLevel": 1},
}

GANG_UPGRADES: dict[str, dict[str, Any]] = {
    "taller": {
        "id": "taller",
        "name": "Taller Mecánico Clandestino",
        "emoji": "🚗",
        "description": "Modifica furgones con nitro y blindaje para facilitar la huida ante fallos.",
        "maxLevel": 5,
        "costs": [150_000, 350_000, 750_000, 1_500_000, 3_000_000],
        "bonuses": [
            "+2.5% de probabilidad de huida en furgón de escape",
            "+5.0% de probabilidad de huida en furgón de escape",
            "+7.5% de probabilidad de huida en furgón de escape",
            "+10.0% de probabilidad de huida en furgón de escape",
            "+12.0% de probabilidad de huida en furgón de escape",
        ],
    },
    "clinica": {
        "id": "clinica",
        "name": "Clínica Clandestina de Campaña",
        "emoji": "🏥",
        "description": "Atención médica subterránea que agiliza la recuperación de los miembros detenidos.",
        "maxLevel": 5,
        "costs": [120_000, 300_000, 650_000, 1_300_000, 2_600_000],
        "bonuses": [
            "-10% de tiempo en el calabozo tras una captura policial",
            "-20% de tiempo en el calabozo tras una captura policial",
            "-30% de tiempo en el calabozo tras una captura policial",
            "-40% de tiempo en el calabozo tras una captura policial",
            "-50% de tiempo en el calabozo tras una captura policial",
        ],
    },
    "antena": {
        "id": "antena",
        "name": "Antena de Escucha Policial",
        "emoji": "📡",
        "description": "Interpreta las transmisiones de la policía para anticipar reaperturas de objetivos.",
        "maxLevel": 5,
        "costs": [180_000, 420_000, 900_000, 1_800_000, 3_500_000],
        "bonuses": [
            "Reduce 3 minutos el enfriamiento de objetivos asaltados",
            "Reduce 6 minutos el enfriamiento de objetivos asaltados",
            "Reduce 9 minutos el enfriamiento de objetivos asaltados",
            "Reduce 12 minutos el enfriamiento de objetivos asaltados",
            "Reduce 15 minutos el enfriamiento de objetivos asaltados",
        ],
    },
    "abogados": {
        "id": "abogados",
        "name": "Bufete de Abogados Corruptos",
        "emoji": "💼",
        "description": "Tramitación de recursos y sobornos legales para rebajar multas judiciales.",
        "maxLevel": 5,
        "costs": [200_000, 480_000, 1_000_000, 2_200_000, 4_500_000],
        "bonuses": [
            "-7% en las multas judiciales de los miembros capturados",
            "-14% en las multas judiciales de los miembros capturados",
            "-21% en las multas judiciales de los miembros capturados",
            "-28% en las multas judiciales de los miembros capturados",
            "-35% en las multas judiciales de los miembros capturados",
        ],
    },
    "polvorin": {
        "id": "polvorin",
        "name": "Polvorín del Inframundo",
        "emoji": "💣",
        "description": "Almacén subterráneo con cargas térmicas y dinamita militar para abrir más cajas fuertes.",
        "maxLevel": 5,
        "costs": [250_000, 600_000, 1_300_000, 2_600_000, 5_200_000],
        "bonuses": [
            "+3% de botín adicional en asaltos exitosos",
            "+6% de botín adicional en asaltos exitosos",
            "+9% de botín adicional en asaltos exitosos",
            "+12% de botín adicional en asaltos exitosos",
            "+15% de botín adicional en asaltos exitosos",
        ],
    },
    "garito": {
        "id": "garito",
        "name": "Garito Clandestino de Apuestas",
        "emoji": "🎲",
        "description": "Genera dividendos ilegales diarios automáticos para la caja fuerte de la banda.",
        "maxLevel": 5,
        "costs": [180_000, 420_000, 950_000, 1_900_000, 3_800_000],
        "bonuses": [
            "+15.000 🪙 de ingresos pasivos diarios a la caja de la banda",
            "+30.000 🪙 de ingresos pasivos diarios a la caja de la banda",
            "+45.000 🪙 de ingresos pasivos diarios a la caja de la banda",
            "+60.000 🪙 de ingresos pasivos diarios a la caja de la banda",
            "+80.000 🪙 de ingresos pasivos diarios a la caja de la banda",
        ],
    },
    "blanqueo": {
        "id": "blanqueo",
        "name": "Red de Empresas Fantasma",
        "emoji": "🧼",
        "description": "Blanquea capitales ilícitos otorgando un bono porcentual extra sobre los depósitos a la caja.",
        "maxLevel": 5,
        "costs": [150_000, 380_000, 850_000, 1_700_000, 3_400_000],
        "bonuses": [
            "+4% de saldo extra sobre cada depósito en la caja",
            "+8% de saldo extra sobre cada depósito en la caja",
            "+12% de saldo extra sobre cada depósito en la caja",
            "+16% de saldo extra sobre cada depósito en la caja",
            "+20% de saldo extra sobre cada depósito en la caja",
        ],
    },
}

METROPOLITAN_DISTRICTS: dict[str, dict[str, Any]] = {
    "financiero": {
        "id": "financiero",
        "name": "Distrito Financiero Central",
        "emoji": "🏦",
        "description": "Rascacielos bancarios, casas de bolsa y casinos de alta alcurnia.",
        "associatedTargets": ["banco", "joyeria", "casino"],
        "buffDescription": "+6% botín en golpes al Banco Central, Joyería y Casino",
        "dailyTributeCoins": 30_000,
    },
    "lujo": {
        "id": "lujo",
        "name": "Barrio de Lujo & Alta Sociedad",
        "emoji": "💎",
        "description": "Mansiones de multimillonarios, galerías exclusivas y el Museo Nacional.",
        "associatedTargets": ["mansion", "museo"],
        "buffDescription": "+6% botín en golpes a la Mansión y Museo",
        "dailyTributeCoins": 25_000,
    },
    "industrial": {
        "id": "industrial",
        "name": "Complejo Industrial & Logístico",
        "emoji": "🏭",
        "description": "Parques tecnológicos de alta seguridad, hangares y vías del convoy blindado.",
        "associatedTargets": ["empresa", "tren_blindado"],
        "buffDescription": "+6% botín en golpes a la Empresa y Tren Blindado",
        "dailyTributeCoins": 25_000,
    },
    "puerto": {
        "id": "puerto",
        "name": "Dársenas Portuarias & Base Orbital",
        "emoji": "🚢",
        "description": "Muelles clandestinos y lanzaderas orbitales de contrabando.",
        "associatedTargets": ["estacion_espacial"],
        "buffDescription": "+6% botín en golpes a la Estación Espacial",
        "dailyTributeCoins": 35_000,
    },
}

SYNDICATE_CONTRACTS: list[dict[str, Any]] = [
    {
        "id": "heist_runs",
        "title": "Operación Relámpago",
        "emoji": "⚡",
        "description": "Completar 5 asaltos colectivos exitosos con miembros de la banda",
        "targetValue": 5,
        "rewardCoins": 45_000,
    },
    {
        "id": "loot_haul",
        "title": "Saqueo Masivo",
        "emoji": "💰",
        "description": "Acumular 250.000 monedas en botines de asalto exitosos",
        "targetValue": 250_000,
        "rewardCoins": 60_000,
    },
    {
        "id": "qte_reflex",
        "title": "Reflejos de Acero",
        "emoji": "🎯",
        "description": "Superar 5 eventos de QTE con éxito durante los asaltos",
        "targetValue": 5,
        "rewardCoins": 35_000,
    },
    {
        "id": "vault_deposits",
        "title": "Lavado de Activos",
        "emoji": "🧼",
        "description": "Depositar un acumulado de 100.000 monedas en la caja fuerte",
        "targetValue": 100_000,
        "rewardCoins": 40_000,
    },
]


class GangPoliceDesertView(discord.ui.View):
    """Prompt for active police officers attempting to found a criminal gang."""

    def __init__(self, cog: "Banda", guild_id: int, user_id: int, name: str, tag: str) -> None:
        super().__init__(timeout=45.0)
        self.cog = cog
        self.guild_id = guild_id
        self.user_id = user_id
        self.name = name
        self.tag = tag

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("No puedes interactuar con esta confirmación.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="🚨 Desertar de la Policía y Fundar Banda", style=discord.ButtonStyle.danger)
    async def confirm_desert_and_create(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        now_ms = int(time.time() * 1000)
        cooldown_until = now_ms + POLICE_COOLDOWN_MS

        # Record desertion
        await self.cog.bot.db.execute(
            """INSERT INTO police_officers (guild_id, user_id, rank, joined_at, intercepts_won, total_fines_collected, cooldown_until)
               VALUES (?, ?, 'Desertor', ?, 0, 0, ?)
               ON CONFLICT(guild_id, user_id) DO UPDATE SET
                   rank = 'Desertor',
                   cooldown_until = excluded.cooldown_until""",
            str(self.guild_id), str(self.user_id), now_ms, cooldown_until,
        )

        for child in self.children:
            child.disabled = True

        # Now execute gang creation
        res = await self.cog._create_gang_logic(interaction.guild, self.user_id, self.name, self.tag)
        if not res["success"]:
            await interaction.response.edit_message(
                embed=discord.Embed(
                    title="❌ Error al Fundar Banda",
                    description=f"Has desertado de la policía pero ocurrió un error al fundar la banda: {res['error']}",
                    color=discord.Color.red(),
                ),
                view=self,
            )
            return

        gang = res["gang"]
        role_mention = f"<@&{gang['role_id']}>" if gang.get("role_id") else f"`[{gang['tag']}] {gang['name']}`"
        embed = discord.Embed(
            title="🏴‍☠️ ¡Banda Criminal Fundada con Éxito!",
            description=(
                f"Has renunciado a tu placa policial (cooldown de 3 días) y registrado oficialmente a "
                f"**[{gang['tag']}] {gang['name']}** en el inframundo de Nexo.\n\n"
                f"▸ **Líder Supremo:** <@{self.user_id}>\n"
                f"▸ **Sigla / Tag:** `[{gang['tag']}]`\n"
                f"▸ **Rol Oficial:** {role_mention}\n"
                f"▸ **Caja Fuerte:** `0 🪙`\n"
                f"▸ **Coste Abonado:** `{GANG_CREATION_COST:,} 🪙`\n\n"
                f"💡 *Menciona el rol de tu banda para avisar a tus compañeros, deposita fondos con `/banda depositar` "
                f"y desbloquea mejoras con `/banda mejoras`.*"
            ),
            color=discord.Color.gold(),
        )
        await interaction.response.edit_message(embed=embed, view=self)
        self.stop()

    @discord.ui.button(label="❌ Cancelar y Seguir en la Policía", style=discord.ButtonStyle.secondary)
    async def cancel_desert(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        for child in self.children:
            child.disabled = True
        embed = discord.Embed(
            title="🚓 Operación Cancelada",
            description="Has decidido mantener tu juramento y permanecer en el Cuerpo de Policía.",
            color=discord.Color.blue(),
        )
        await interaction.response.edit_message(embed=embed, view=self)
        self.stop()


class LairUpgradeButton(discord.ui.Button):
    """Button to upgrade a specific lair facility."""

    def __init__(self, upgrade_id: str, u_def: dict[str, Any], cur_lvl: int, is_officer: bool) -> None:
        is_max = cur_lvl >= u_def["maxLevel"]
        label = f"{u_def['name'][:14]} ({cur_lvl}/{u_def['maxLevel']})"
        style = discord.ButtonStyle.secondary if is_max else discord.ButtonStyle.primary
        disabled = (not is_officer) or is_max
        super().__init__(style=style, label=label, emoji=u_def["emoji"], custom_id=f"gang_up_{upgrade_id}", disabled=disabled)
        self.upgrade_id = upgrade_id


class LairUpgradesView(discord.ui.View):
    """Interactive management view for gang lair facilities."""

    def __init__(self, cog: "Banda", guild_id: int, gang_id: str, user_id: int, is_officer: bool) -> None:
        super().__init__(timeout=90.0)
        self.cog = cog
        self.guild_id = guild_id
        self.gang_id = gang_id
        self.user_id = user_id
        self.is_officer = is_officer

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Solo quien solicitó el panel de mejoras puede interactuar.", ephemeral=True)
            return False
        return True

    async def build_embed(self, gang: dict[str, Any], upgrades: dict[str, int]) -> discord.Embed:
        desc_lines = []
        for u_id, u in GANG_UPGRADES.items():
            cur_lvl = upgrades.get(u_id, 0)
            is_max = cur_lvl >= u["maxLevel"]
            next_cost = u["costs"][cur_lvl] if not is_max else 0
            cur_bonus = u["bonuses"][cur_lvl - 1] if cur_lvl > 0 else "Sin mejoras"
            next_bonus = u["bonuses"][cur_lvl] if not is_max else "Máximo alcanzado"

            cost_str = f"(Coste: `{next_cost:,} 🪙`)" if not is_max else "✅ (MÁXIMO)"
            desc_lines.append(
                f"{u['emoji']} **{u['name']} (Nv. {cur_lvl}/{u['maxLevel']})**\n"
                f"▸ Efecto actual: *{cur_bonus}*\n"
                f"▸ Siguiente nivel: *{next_bonus}* {cost_str}\n"
            )

        instructions = (
            "Pulsa un botón para subir de nivel la instalación con los fondos de la caja fuerte."
            if self.is_officer
            else "Solo el Líder o los Lugartenientes pueden autorizar reformas en la guarida."
        )

        embed = discord.Embed(
            title=f"🛠️ Guarida Clandestina: [{gang['tag']}] {gang['name']}",
            description=(
                f"💰 **Fondos en la Caja Fuerte:** `{gang['balance']:,} 🪙`\n"
                f"*{instructions}*\n\n" + "\n".join(desc_lines)
            ),
            color=discord.Color.gold(),
        )
        return embed

    def refresh_buttons(self, upgrades: dict[str, int]) -> None:
        self.clear_items()
        for u_id, u_def in GANG_UPGRADES.items():
            cur_lvl = upgrades.get(u_id, 0)
            btn = LairUpgradeButton(u_id, u_def, cur_lvl, self.is_officer)
            btn.callback = self.make_callback(u_id)
            self.add_item(btn)

    def make_callback(self, u_id: str):
        async def callback(interaction: discord.Interaction) -> None:
            if not self.is_officer:
                await interaction.response.send_message("No tienes rango de oficial para adquirir reformas.", ephemeral=True)
                return

            res = await self.cog._upgrade_gang_lair_logic(self.guild_id, self.user_id, self.gang_id, u_id)
            if not res["success"]:
                await interaction.response.send_message(
                    embed=discord.Embed(title="❌ Reforma Denegada", description=res["error"], color=discord.Color.red()),
                    ephemeral=True,
                )
                return

            gang = await self.cog.economy_db.get_gang_by_id(self.guild_id, self.gang_id)
            upgrades = await self.cog.economy_db.get_gang_upgrades(self.guild_id, self.gang_id)
            self.refresh_buttons(upgrades)
            new_embed = await self.build_embed(gang, upgrades)
            await interaction.response.edit_message(embed=new_embed, view=self)

        return callback


class Banda(EconomyCogMixin, commands.Cog):
    """Cog para Sindicatos del Crimen, Bandas, Guaridas, Territorios y Contratos."""

    economy_module_label = "bandas"

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @property
    def economy_db(self) -> EconomyDB:
        if not hasattr(self.bot, "economy_db") or self.bot.economy_db is None:
            self.bot.economy_db = EconomyDB(self.bot.db)
        return self.bot.economy_db

    banda_group = app_commands.Group(
        name="banda",
        description="Sistema de bandas criminales, sindicatos del crimen, guaridas y caja fuerte",
        guild_only=True,
    )

    # -------------------------------------------------------------------------
    # Helper Database Functions
    # -------------------------------------------------------------------------
    async def is_user_police(self, guild_id: int | str, user_id: int | str) -> bool:
        """Check if user is currently an active police officer."""
        now_ms = int(time.time() * 1000)
        row = await self.bot.db.fetch(
            "SELECT rank, cooldown_until FROM police_officers WHERE guild_id = ? AND user_id = ?",
            str(guild_id), str(user_id),
        )
        if not row:
            return False
        rank, cd = row[0], row[1]
        if cd and cd > now_ms:
            return False
        if rank == "Desertor":
            return False
        return True

    async def ensure_gang_role(self, guild: Optional[discord.Guild], gang: dict[str, Any]) -> Optional[discord.Role]:
        """Ensure the Discord role for the gang exists in the server and return it."""
        if not guild:
            return None
        if not guild.me.guild_permissions.manage_roles:
            return None

        expected_name = f"[{gang['tag']}] {gang['name']}"
        role_id = gang.get("role_id")
        if role_id:
            try:
                role = guild.get_role(int(role_id))
                if not role:
                    role = await guild.fetch_role(int(role_id))
                if role:
                    if not role.mentionable or role.name != expected_name:
                        await role.edit(name=expected_name, mentionable=True, reason="Actualización rol banda")
                    return role
            except Exception as e:
                logger.debug("Error fetching role %s: %s", role_id, e)

        # Check existing role by name
        existing = discord.utils.get(guild.roles, name=expected_name)
        if existing:
            await self.bot.db.execute(
                "UPDATE gangs SET role_id = ? WHERE guild_id = ? AND id = ?",
                str(existing.id), str(guild.id), gang["id"],
            )
            return existing

        try:
            created_role = await guild.create_role(
                name=expected_name,
                mentionable=True,
                reason=f"Rol oficial de la banda [{gang['tag']}] {gang['name']}",
            )
            await self.bot.db.execute(
                "UPDATE gangs SET role_id = ? WHERE guild_id = ? AND id = ?",
                str(created_role.id), str(guild.id), gang["id"],
            )
            return created_role
        except Exception as e:
            logger.warning("Could not create gang role: %s", e)
            return None

    async def assign_gang_role(self, guild: Optional[discord.Guild], user_id: int | str, gang: dict[str, Any]) -> None:
        """Safely assign the gang role to a member."""
        if not guild or not guild.me.guild_permissions.manage_roles:
            return
        role = await self.ensure_gang_role(guild, gang)
        if not role:
            return
        try:
            member = guild.get_member(int(user_id)) or await guild.fetch_member(int(user_id))
            if member and role not in member.roles:
                await member.add_roles(role, reason=f"Miembro de [{gang['tag']}]")
        except Exception as e:
            logger.debug("Could not assign gang role to user %s: %s", user_id, e)

    async def remove_gang_role(self, guild: Optional[discord.Guild], user_id: int | str, gang: dict[str, Any]) -> None:
        """Safely remove the gang role from a user."""
        if not guild or not guild.me.guild_permissions.manage_roles:
            return
        role_id = gang.get("role_id")
        if not role_id:
            return
        try:
            role = guild.get_role(int(role_id))
            member = guild.get_member(int(user_id)) or await guild.fetch_member(int(user_id))
            if member and role and role in member.roles:
                await member.remove_roles(role, reason=f"Abandonó o expulsado de [{gang['tag']}]")
        except Exception as e:
            logger.debug("Could not remove gang role from user %s: %s", user_id, e)

    async def delete_gang_role(self, guild: Optional[discord.Guild], gang: dict[str, Any]) -> None:
        """Safely delete the gang role on dissolution."""
        if not guild or not guild.me.guild_permissions.manage_roles:
            return
        role_id = gang.get("role_id")
        if not role_id:
            return
        try:
            role = guild.get_role(int(role_id))
            if role:
                await role.delete(reason=f"Banda [{gang['tag']}] disuelta")
        except Exception as e:
            logger.debug("Could not delete gang role %s: %s", role_id, e)

    async def _create_gang_logic(
        self, guild: Optional[discord.Guild], user_id: int, name: str, tag: str
    ) -> dict[str, Any]:
        """Core atomic gang creation logic."""
        gid = str(guild.id) if guild else "0"
        uid = str(user_id)
        clean_name = name.strip()
        clean_tag = "".join(c for c in tag.strip().upper() if c.isalnum())

        if len(clean_name) < 3 or len(clean_name) > 30:
            return {"success": False, "error": "El nombre de la banda debe tener entre 3 y 30 caracteres."}
        if len(clean_tag) < 2 or len(clean_tag) > 5:
            return {"success": False, "error": "El tag o sigla de la banda debe tener entre 2 y 5 caracteres alfanuméricos."}

        existing_gang = await self.economy_db.get_gang(gid, uid)
        if existing_gang:
            return {
                "success": False,
                "error": f"Ya perteneces a la banda **[{existing_gang['tag']}] {existing_gang['name']}**. Debes abandonarla primero con `/banda salir`.",
            }

        duplicate = await self.economy_db.get_gang_by_name_or_tag(gid, clean_name) or await self.economy_db.get_gang_by_name_or_tag(gid, clean_tag)
        if duplicate:
            return {"success": False, "error": "Ya existe una banda criminal registrada con ese mismo nombre o tag."}

        # Check balance
        bal = await self.economy_db.get_balance(gid, uid)
        wallet = bal.get("wallet", bal.get("cash", 0))
        if wallet < GANG_CREATION_COST:
            c_name = get_currency_name(gid)
            return {
                "success": False,
                "error": f"Se requieren **{GANG_CREATION_COST:,} {c_name}** en efectivo para sobornar intermediarios y fundar la banda.",
            }

        # Deduct wallet funds
        await self.economy_db.modify_balance(
            gid, uid, cash_delta=-GANG_CREATION_COST, bank_delta=0, source=f"gang_create:{clean_tag}", allow_negative=False
        )

        gang_id = f"gang_{uuid.uuid4().hex[:8]}"
        now_ms = int(time.time() * 1000)

        await self.bot.db.execute(
            """INSERT INTO gangs (id, guild_id, name, tag, leader_id, description, balance, total_loot_earned, level, role_id, created_at)
               VALUES (?, ?, ?, ?, ?, '', 0, 0, 1, '', ?)""",
            gang_id, gid, clean_name, clean_tag, uid, now_ms,
        )
        await self.bot.db.execute(
            """INSERT INTO gang_members (guild_id, gang_id, user_id, role, joined_at, contribution)
               VALUES (?, ?, ?, 'leader', ?, ?)""",
            gid, gang_id, uid, now_ms, GANG_CREATION_COST,
        )

        gang_data = await self.economy_db.get_gang_by_id(gid, gang_id)
        if guild:
            role = await self.ensure_gang_role(guild, gang_data)
            if role:
                gang_data["role_id"] = str(role.id)
                await self.assign_gang_role(guild, uid, gang_data)

        return {"success": True, "gang": gang_data}

    async def _upgrade_gang_lair_logic(
        self, guild_id: int | str, user_id: int | str, gang_id: str, upgrade_id: str
    ) -> dict[str, Any]:
        """Process lair facility upgrade."""
        u_def = GANG_UPGRADES.get(upgrade_id)
        if not u_def:
            return {"success": False, "error": "Esa mejora de guarida no existe."}

        upgrades = await self.economy_db.get_gang_upgrades(guild_id, gang_id)
        cur_lvl = upgrades.get(upgrade_id, 0)
        if cur_lvl >= u_def["maxLevel"]:
            return {"success": False, "error": f"La instalación **{u_def['name']}** ya está al nivel máximo ({u_def['maxLevel']})."}

        cost = u_def["costs"][cur_lvl]
        gang = await self.economy_db.get_gang_by_id(guild_id, gang_id)
        if not gang or gang["balance"] < cost:
            cur_vault = gang["balance"] if gang else 0
            return {
                "success": False,
                "error": f"La caja fuerte necesita **{cost:,} 🪙**. Actualmente hay **{cur_vault:,} 🪙**. ¡Deposita fondos con `/banda depositar`!",
            }

        # Deduct from vault and increment level
        await self.economy_db.modify_gang_vault(guild_id, gang_id, -cost, allow_negative=False)
        await self.bot.db.execute(
            """INSERT INTO gang_upgrades (guild_id, gang_id, upgrade_id, level)
               VALUES (?, ?, ?, 1)
               ON CONFLICT(guild_id, gang_id, upgrade_id) DO UPDATE SET level = level + 1""",
            str(guild_id), gang_id, upgrade_id,
        )

        return {"success": True, "new_level": cur_lvl + 1}

    async def get_or_renew_contracts(self, guild_id: str, gang_id: str) -> list[dict[str, Any]]:
        """Fetch active weekly syndicate contracts, renewing if expired."""
        now_ms = int(time.time() * 1000)
        week_ms = 7 * 24 * 60 * 60 * 1000

        rows = await self.bot.db.fetch_all(
            """SELECT contract_id, progress, target_value, completed, reward_coins, expires_at
               FROM gang_contracts WHERE guild_id = ? AND gang_id = ?""",
            guild_id, gang_id,
        )
        existing_map = {r[0]: {"progress": r[1], "target_value": r[2], "completed": r[3], "reward_coins": r[4], "expires_at": r[5]} for r in rows}

        results = []
        for c_def in SYNDICATE_CONTRACTS:
            cid = c_def["id"]
            existing = existing_map.get(cid)
            if not existing or existing["expires_at"] < now_ms:
                expires_at = now_ms + week_ms
                await self.bot.db.execute(
                    """INSERT INTO gang_contracts (guild_id, gang_id, contract_id, progress, target_value, completed, reward_coins, expires_at)
                       VALUES (?, ?, ?, 0, ?, 0, ?, ?)
                       ON CONFLICT(guild_id, gang_id, contract_id) DO UPDATE SET
                           progress = 0,
                           target_value = excluded.target_value,
                           completed = 0,
                           reward_coins = excluded.reward_coins,
                           expires_at = excluded.expires_at""",
                    guild_id, gang_id, cid, c_def["targetValue"], c_def["rewardCoins"], expires_at,
                )
                results.append({
                    "contract_id": cid,
                    "progress": 0,
                    "target_value": c_def["targetValue"],
                    "completed": 0,
                    "reward_coins": c_def["rewardCoins"],
                    "expires_at": expires_at,
                    "def": c_def,
                })
            else:
                results.append({
                    "contract_id": cid,
                    "progress": existing["progress"],
                    "target_value": existing["target_value"],
                    "completed": existing["completed"],
                    "reward_coins": existing["reward_coins"],
                    "expires_at": existing["expires_at"],
                    "def": c_def,
                })

        return results

    # -------------------------------------------------------------------------
    # 1. /banda crear
    # -------------------------------------------------------------------------
    @banda_group.command(name="crear", description="Funda una banda criminal permanente (Coste: 50,000 monedas)")
    @app_commands.describe(nombre="Nombre de la banda (3 a 30 caracteres)", tag="Sigla o tag identificativo (2 a 5 letras/números)")
    async def crear(self, interaction: discord.Interaction, nombre: str, tag: str) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        if await self.is_user_police(gid, uid):
            view = GangPoliceDesertView(self, gid, uid, nombre, tag)
            embed = discord.Embed(
                title="⚠️ Incompatibilidad: Oficial del Cuerpo de Policía",
                description=(
                    "Eres un oficial en activo del Cuerpo de Policía de Nexo.\n\n"
                    "Tienes terminantemente prohibido participar en el crimen organizado o fundar bandas criminales.\n"
                    "Si decides desertar para fundar este sindicato, **perderás tu placa policial y se te aplicará un COOLDOWN DE 3 DÍAS** antes de poder volver a alistarte en la policía."
                ),
                color=discord.Color.red(),
            )
            await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
            return

        res = await self._create_gang_logic(interaction.guild, uid, nombre, tag)
        if not res["success"]:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Error al Fundar la Banda", description=res["error"], color=discord.Color.red()),
                ephemeral=True,
            )
            return

        gang = res["gang"]
        role_mention = f"<@&{gang['role_id']}>" if gang.get("role_id") else f"`[{gang['tag']}] {gang['name']}`"
        embed = discord.Embed(
            title="🏴‍☠️ ¡Banda Criminal Fundada con Éxito!",
            description=(
                f"Has registrado oficialmente a **[{gang['tag']}] {gang['name']}** en el inframundo de Nexo.\n\n"
                f"▸ **Líder Supremo:** <@{uid}>\n"
                f"▸ **Sigla / Tag:** `[{gang['tag']}]`\n"
                f"▸ **Rol Oficial:** {role_mention}\n"
                f"▸ **Caja Fuerte:** `0 🪙`\n"
                f"▸ **Coste Abonado:** `{GANG_CREATION_COST:,} 🪙`\n\n"
                f"💡 *Menciona el rol de tu banda para avisar a tus compañeros, deposita fondos con `/banda depositar` "
                f"y desbloquea mejoras con `/banda mejoras`.*"
            ),
            color=discord.Color.gold(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 2. /banda info
    # -------------------------------------------------------------------------
    @banda_group.command(name="info", description="Consulta la ficha, guarida, fondos y estadísticas de una banda")
    @app_commands.describe(banda="Nombre o tag de la banda a inspeccionar (opcional)")
    async def info(self, interaction: discord.Interaction, banda: Optional[str] = None) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)

        if banda:
            gang_info = await self.economy_db.get_gang_by_name_or_tag(gid, banda)
            if not gang_info:
                await interaction.response.send_message(
                    embed=discord.Embed(title="❌ Banda No Encontrada", description="No se encontró ninguna banda con ese nombre o sigla.", color=discord.Color.red()),
                    ephemeral=True,
                )
                return
        else:
            user_gang = await self.economy_db.get_gang(gid, uid)
            if not user_gang:
                await interaction.response.send_message(
                    embed=discord.Embed(
                        title="❌ Sin Banda Asignada",
                        description="No perteneces a ninguna banda criminal. Puedes fundar una con `/banda crear` o consultar otra banda con `/banda info <nombre>`.",
                        color=discord.Color.red(),
                    ),
                    ephemeral=True,
                )
                return
            gang_info = await self.economy_db.get_gang_by_id(gid, user_gang["id"])

        members = await self.economy_db.get_gang_members(gid, gang_info["id"])
        upgrades = await self.economy_db.get_gang_upgrades(gid, gang_info["id"])

        # Territory control
        terr_rows = await self.bot.db.fetch_all(
            "SELECT district_id FROM gang_territories WHERE guild_id = ? AND controlling_gang_id = ?",
            gid, gang_info["id"],
        )
        controlled = [METROPOLITAN_DISTRICTS[r[0]]["name"] for r in terr_rows if r[0] in METROPOLITAN_DISTRICTS]
        controlled_str = ", ".join(f"**{c}**" for c in controlled) if controlled else "Ninguno *(Disputa distritos con `/banda disputar`)*"

        role_str = f"<@&{gang_info['role_id']}>" if gang_info.get("role_id") else "*(Sin rol)*"
        motto_str = f"*«{gang_info['description']}»*\n\n" if gang_info.get("description") else ""
        created_ts = int(gang_info["created_at"] / 1000)

        c_name = get_currency_name(gid)
        embed = discord.Embed(
            title=f"🏴‍☠️ [{gang_info['tag']}] {gang_info['name']}",
            description=(
                f"{motto_str}"
                f"Sindicato del crimen registrado <t:{created_ts}:R>.\n"
                f"👑 **Capo / Padrino:** <@{gang_info['leader_id']}>\n"
                f"🏷️ **Rol de Banda:** {role_str}\n\n"
                f"💰 **Caja Fuerte:** `{gang_info['balance']:,} {c_name}`\n"
                f"🏆 **Botín Total Saqueado:** `{gang_info['total_loot_earned']:,} {c_name}`\n"
                f"👥 **Integrantes:** `{len(members)} / 20 miembros`\n"
                f"🏴‍☠️ **Territorios Dominados:** {controlled_str}"
            ),
            color=discord.Color.gold(),
        )

        # Upgrades field
        upgrade_lines = []
        for u_id, u_def in GANG_UPGRADES.items():
            lvl = upgrades.get(u_id, 0)
            bonus_str = u_def["bonuses"][lvl - 1] if lvl > 0 else "Sin mejoras"
            upgrade_lines.append(f"▸ {u_def['emoji']} **{u_def['name'].split()[0]}:** Nv. {lvl}/5 ({bonus_str})")
        embed.add_field(name="🛠️ Instalaciones de la Guarida", value="\n".join(upgrade_lines), inline=False)

        # Members field (top 10)
        # Order members by role hierarchy then contribution
        role_order = {"leader": 5, "co_leader": 4, "sicario": 3, "member": 2, "recluta": 1}
        sorted_members = sorted(members, key=lambda m: (role_order.get(m["role"], 0), m["contribution"]), reverse=True)
        member_lines = []
        for m in sorted_members[:10]:
            r_info = GANG_ROLES_INFO.get(m["role"], GANG_ROLES_INFO["recluta"])
            member_lines.append(f"▸ <@{m['user_id']}> — {r_info['badge']} **{r_info['name']}** (Aporte: `{m['contribution']:,} 🪙`)")

        embed.add_field(name="📋 Miembros del Sindicato", value="\n".join(member_lines) if member_lines else "Sin miembros.", inline=False)
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 3. /banda unirse
    # -------------------------------------------------------------------------
    @banda_group.command(name="unirse", description="Únete a una banda criminal existente")
    @app_commands.describe(banda="Nombre o tag de la banda a la que deseas unirte")
    async def unirse(self, interaction: discord.Interaction, banda: str) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)

        if await self.is_user_police(gid, uid):
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="⚠️ Oficial de Policía en Activo",
                    description="Los oficiales de policía no pueden unirse a bandas criminales.\nDebes desertar primero con `/policia desertar`.",
                    color=discord.Color.red(),
                ),
                ephemeral=True,
            )
            return

        existing = await self.economy_db.get_gang(gid, uid)
        if existing:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="❌ Ya Perteneces a una Banda",
                    description=f"Ya perteneces a **[{existing['tag']}] {existing['name']}**. Debes abandonarla primero con `/banda salir`.",
                    color=discord.Color.red(),
                ),
                ephemeral=True,
            )
            return

        target_gang = await self.economy_db.get_gang_by_name_or_tag(gid, banda)
        if not target_gang:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Banda No Encontrada", description="No se encontró ninguna banda con ese nombre o sigla.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        members = await self.economy_db.get_gang_members(gid, target_gang["id"])
        if len(members) >= 20:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Banda Completa", description="Esta banda ya ha alcanzado el límite máximo de 20 miembros.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        now_ms = int(time.time() * 1000)
        await self.bot.db.execute(
            """INSERT INTO gang_members (guild_id, gang_id, user_id, role, joined_at, contribution)
               VALUES (?, ?, ?, 'recluta', ?, 0)""",
            gid, target_gang["id"], uid, now_ms,
        )

        await self.assign_gang_role(interaction.guild, uid, target_gang)

        role_notice = f"\n🏷️ Se te ha concedido el rol oficial <@&{target_gang['role_id']}>." if target_gang.get("role_id") else ""
        embed = discord.Embed(
            title="🏴‍☠️ ¡Bienvenido a la Banda!",
            description=f"Te has incorporado con éxito a las filas de **[{target_gang['tag']}] {target_gang['name']}**.{role_notice}\n¡Coordina tus asaltos y haz prosperar a tu sindicato!",
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 4. /banda salir
    # -------------------------------------------------------------------------
    @banda_group.command(name="salir", description="Abandona tu banda criminal actual")
    async def salir(self, interaction: discord.Interaction) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)

        user_gang = await self.economy_db.get_gang(gid, uid)
        if not user_gang:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Sin Banda", description="No perteneces a ninguna banda criminal.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        gang_id = user_gang["id"]
        members = await self.economy_db.get_gang_members(gid, gang_id)
        other_members = [m for m in members if str(m["user_id"]) != uid]

        if user_gang["user_role"] == "leader":
            if not other_members:
                # Disband gang completely
                await self.bot.db.execute("DELETE FROM gang_contracts WHERE guild_id = ? AND gang_id = ?", gid, gang_id)
                await self.bot.db.execute("DELETE FROM gang_territory_influence WHERE guild_id = ? AND gang_id = ?", gid, gang_id)
                await self.bot.db.execute("UPDATE gang_territories SET controlling_gang_id = NULL WHERE guild_id = ? AND controlling_gang_id = ?", gid, gang_id)
                await self.bot.db.execute("DELETE FROM gang_upgrades WHERE guild_id = ? AND gang_id = ?", gid, gang_id)
                await self.bot.db.execute("DELETE FROM gang_members WHERE guild_id = ? AND gang_id = ?", gid, gang_id)
                await self.bot.db.execute("DELETE FROM gangs WHERE guild_id = ? AND id = ?", gid, gang_id)

                await self.delete_gang_role(interaction.guild, user_gang)
                await interaction.response.send_message(
                    embed=discord.Embed(
                        title="💥 Banda Disuelta",
                        description=f"Al no quedar más miembros, la banda criminal **[{user_gang['tag']}] {user_gang['name']}** ha sido disuelta permanentemente.",
                        color=discord.Color.dark_red(),
                    )
                )
                return

            # Transfer leadership to highest contributing member
            sorted_others = sorted(other_members, key=lambda m: m["contribution"], reverse=True)
            new_leader = sorted_others[0]

            await self.bot.db.execute(
                "UPDATE gang_members SET role = 'leader' WHERE guild_id = ? AND gang_id = ? AND user_id = ?",
                gid, gang_id, str(new_leader["user_id"]),
            )
            await self.bot.db.execute(
                "UPDATE gangs SET leader_id = ? WHERE guild_id = ? AND id = ?",
                str(new_leader["user_id"]), gid, gang_id,
            )
            await self.bot.db.execute(
                "DELETE FROM gang_members WHERE guild_id = ? AND user_id = ?",
                gid, uid,
            )
            await self.remove_gang_role(interaction.guild, uid, user_gang)

            await interaction.response.send_message(
                embed=discord.Embed(
                    title="🏴‍☠️ Liderazgo Traspasado y Salida",
                    description=f"Has abandonado **[{user_gang['tag']}] {user_gang['name']}**. El liderazgo supremo ha sido transferido a <@{new_leader['user_id']}>.",
                    color=discord.Color.gold(),
                )
            )
            return

        # Ordinary member leaving
        await self.bot.db.execute("DELETE FROM gang_members WHERE guild_id = ? AND user_id = ?", gid, uid)
        await self.remove_gang_role(interaction.guild, uid, user_gang)

        await interaction.response.send_message(
            embed=discord.Embed(
                title="👋 Banda Abandonada",
                description=f"Has abandonado las filas de **[{user_gang['tag']}] {user_gang['name']}**.",
                color=discord.Color.blue(),
            )
        )

    # -------------------------------------------------------------------------
    # 5. /banda depositar
    # -------------------------------------------------------------------------
    @banda_group.command(name="depositar", description="Deposita fondos en la caja fuerte de tu banda criminal")
    @app_commands.describe(cantidad="Cantidad a transferir a la caja fuerte")
    async def depositar(self, interaction: discord.Interaction, cantidad: int) -> None:
        if cantidad <= 0:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Monto Inválido", description="El monto a depositar debe ser mayor a 0.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)

        user_gang = await self.economy_db.get_gang(gid, uid)
        if not user_gang:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Sin Banda", description="No perteneces a ninguna banda criminal actualmente.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        bal = await self.economy_db.get_balance(gid, uid)
        wallet = bal.get("wallet", bal.get("cash", 0))
        if wallet < cantidad:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Fondos Insuficientes", description=f"No dispones de **{cantidad:,} 🪙** en efectivo.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        # Deduct wallet funds
        await self.economy_db.modify_balance(
            gid, uid, cash_delta=-cantidad, bank_delta=0, source=f"gang_deposit:{user_gang['tag']}", allow_negative=False
        )

        # Calculate Blanqueo bonus
        upgrades = await self.economy_db.get_gang_upgrades(gid, user_gang["id"])
        blanqueo_lvl = upgrades.get("blanqueo", 0)
        bonus_pct = blanqueo_lvl * 0.04
        bonus_coins = int(cantidad * bonus_pct)
        total_vault_credit = cantidad + bonus_coins

        # Update gang balance and member contribution
        await self.economy_db.modify_gang_vault(gid, user_gang["id"], total_vault_credit)
        await self.bot.db.execute(
            "UPDATE gang_members SET contribution = contribution + ? WHERE guild_id = ? AND gang_id = ? AND user_id = ?",
            cantidad, gid, user_gang["id"], uid,
        )

        # Increment syndicate contract progress for vault deposits
        await self.bot.db.execute(
            """UPDATE gang_contracts
               SET progress = MIN(target_value, progress + ?),
                   completed = CASE WHEN progress + ? >= target_value AND completed = 0 THEN 1 ELSE completed END
               WHERE guild_id = ? AND gang_id = ? AND contract_id = 'vault_deposits' AND completed = 0""",
            cantidad, cantidad, gid, user_gang["id"],
        )

        refreshed_gang = await self.economy_db.get_gang_by_id(gid, user_gang["id"])
        bonus_text = f" *(incluye +{bonus_coins:,} 🪙 por bonificación de Blanqueo)*" if bonus_coins > 0 else ""

        c_name = get_currency_name(gid)
        embed = discord.Embed(
            title="💰 Depósito Confirmado en la Caja Fuerte",
            description=(
                f"Has transferido **{cantidad:,} {c_name}** a la caja de la banda{bonus_text}.\n"
                f"Nuevo saldo disponible en la bóveda: **{refreshed_gang['balance']:,} {c_name}**."
            ),
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 6. /banda expulsar
    # -------------------------------------------------------------------------
    @banda_group.command(name="expulsar", description="Expulsa a un miembro de tu banda criminal (Solo Líder o Colíder)")
    @app_commands.describe(usuario="Miembro a expulsar")
    async def expulsar(self, interaction: discord.Interaction, usuario: discord.Member) -> None:
        gid = str(interaction.guild_id)
        caller_id = str(interaction.user.id)
        target_id = str(usuario.id)

        caller_gang = await self.economy_db.get_gang(gid, caller_id)
        if not caller_gang or caller_gang["user_role"] not in ("leader", "co_leader"):
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Permiso Denegado", description="Solo el Capo o los Lugartenientes pueden expulsar miembros.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        target_gang = await self.economy_db.get_gang(gid, target_id)
        if not target_gang or target_gang["id"] != caller_gang["id"]:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Miembro Ajeno", description="El usuario indicado no pertenece a tu banda criminal.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        caller_rank = GANG_ROLES_INFO[caller_gang["user_role"]]["rankLevel"]
        target_rank = GANG_ROLES_INFO[target_gang["user_role"]]["rankLevel"]

        if target_rank >= caller_rank:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Jerarquía Insuficiente", description="No puedes expulsar a un miembro de rango igual o superior al tuyo.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        await self.bot.db.execute("DELETE FROM gang_members WHERE guild_id = ? AND user_id = ?", gid, target_id)
        await self.remove_gang_role(interaction.guild, target_id, caller_gang)

        embed = discord.Embed(
            title="🚫 Expulsión Disciplinaria Ejecutada",
            description=f"El miembro <@{target_id}> ha sido expulsado de las filas de **[{caller_gang['tag']}] {caller_gang['name']}**.",
            color=discord.Color.orange(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 7. /banda mejoras
    # -------------------------------------------------------------------------
    @banda_group.command(name="mejoras", description="Inspecciona o mejora las instalaciones de la guarida clandestina")
    async def mejoras(self, interaction: discord.Interaction) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)

        user_gang = await self.economy_db.get_gang(gid, uid)
        if not user_gang:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Sin Banda", description="Debes pertenecer a una banda para gestionar o ver las mejoras de la guarida.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        gang = await self.economy_db.get_gang_by_id(gid, user_gang["id"])
        upgrades = await self.economy_db.get_gang_upgrades(gid, user_gang["id"])
        is_officer = user_gang["user_role"] in ("leader", "co_leader")

        view = LairUpgradesView(self, int(gid), gang["id"], int(uid), is_officer)
        view.refresh_buttons(upgrades)
        embed = await view.build_embed(gang, upgrades)

        await interaction.response.send_message(embed=embed, view=view)

    # -------------------------------------------------------------------------
    # 8. /banda top
    # -------------------------------------------------------------------------
    @banda_group.command(name="top", description="Ranking de los sindicatos y bandas criminales más poderosos de Nexo")
    async def top(self, interaction: discord.Interaction) -> None:
        gid = str(interaction.guild_id)
        rows = await self.bot.db.fetch_all(
            """SELECT tag, name, total_loot_earned, balance, leader_id
               FROM gangs
               WHERE guild_id = ?
               ORDER BY total_loot_earned DESC, balance DESC
               LIMIT 10""",
            gid,
        )

        if not rows:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="🏆 Top Sindicatos Criminales",
                    description="Aún no se han fundado sindicatos en este servidor. ¡Funda el primero con `/banda crear`!",
                    color=discord.Color.gold(),
                )
            )
            return

        medals = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
        lines = []
        for idx, r in enumerate(rows):
            medal = medals[idx] if idx < len(medals) else "▪️"
            lines.append(
                f"{medal} **[{r[0]}] {r[1]}**\n"
                f"   └ 🏆 Botín: `{r[2]:,} 🪙` · 💰 Bóveda: `{r[3]:,} 🪙` · Capo: <@{r[4]}>"
            )

        embed = discord.Embed(
            title="🏆 Top Bandas Criminales & Sindicatos del Crimen",
            description="\n\n".join(lines),
            color=discord.Color.gold(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 9. /banda territorios
    # -------------------------------------------------------------------------
    @banda_group.command(name="territorios", description="Mapa de distritos metropolitanos, bandas controladoras y bonificaciones")
    async def territorios(self, interaction: discord.Interaction) -> None:
        gid = str(interaction.guild_id)

        embed = discord.Embed(
            title="🗺️ Mapa de Dominio Territorial Metropolitano",
            description=(
                "El control de los distritos metropolitanos otorga **+6% de botín adicional** en los asaltos asociados "
                "e ingresos diarios a la caja fuerte mediante `/banda tributo`.\n\n"
                "⚡ **Cómo disputar territorios:**\n"
                "▸ Supera asaltos vinculados con tu banda (+15 PI por miembro en el golpe).\n"
                "▸ Invierte fondos comunales de la caja fuerte con `/banda disputar <distrito> <inversión>`."
            ),
            color=discord.Color.gold(),
        )

        for d_id, d in METROPOLITAN_DISTRICTS.items():
            terr_row = await self.bot.db.fetch(
                "SELECT controlling_gang_id, influence_points FROM gang_territories WHERE guild_id = ? AND district_id = ?",
                gid, d_id,
            )
            controller_str = "🏳️ Territorio neutral sin control absoluto (mín. 50 PI)\n"
            if terr_row and terr_row[0]:
                gang = await self.economy_db.get_gang_by_id(gid, terr_row[0])
                if gang:
                    controller_str = f"👑 Banda Dominante: **[{gang['tag']}] {gang['name']}** (`{terr_row[1]} PI`)\n"

            inf_rows = await self.bot.db.fetch_all(
                """SELECT gang_id, points FROM gang_territory_influence
                   WHERE guild_id = ? AND district_id = ?
                   ORDER BY points DESC LIMIT 3""",
                gid, d_id,
            )
            contenders = []
            for idx, r in enumerate(inf_rows):
                g = await self.economy_db.get_gang_by_id(gid, r[0])
                if g:
                    contenders.append(f"  {idx + 1}. **[{g['tag']}] {g['name']}**: `{r[1]} PI`")

            contenders_str = "Pujas de influencia:\n" + "\n".join(contenders) if contenders else "  *Sin presencia criminal activa.*"

            c_name = get_currency_name(gid)
            field_val = (
                f"*{d['description']}*\n"
                f"▸ **Efecto de Dominio:** {d['buffDescription']}\n"
                f"▸ **Tributo Diario:** `{d['dailyTributeCoins']:,} {c_name}/día`\n"
                f"{controller_str}"
                f"{contenders_str}"
            )
            embed.add_field(name=f"{d['emoji']} {d['name']}", value=field_val, inline=False)

        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 10. /banda disputar
    # -------------------------------------------------------------------------
    @banda_group.command(name="disputar", description="Invierte fondos de la caja fuerte para desplegar influencia y disputar un distrito")
    @app_commands.describe(
        distrito="Distrito metropolitano a disputar",
        inversion="Fondos a invertir de la caja fuerte (mínimo 25,000 monedas = 25 PI)",
    )
    @app_commands.choices(distrito=[
        app_commands.Choice(name="🏦 Distrito Financiero Central (+6% Banco, Joyería, Casino)", value="financiero"),
        app_commands.Choice(name="💎 Barrio de Lujo & Alta Sociedad (+6% Mansión, Museo)", value="lujo"),
        app_commands.Choice(name="🏭 Complejo Industrial & Logístico (+6% Empresa, Tren)", value="industrial"),
        app_commands.Choice(name="🚢 Dársenas Portuarias & Base Orbital (+6% Estación Espacial)", value="puerto"),
    ])
    async def disputar(self, interaction: discord.Interaction, distrito: app_commands.Choice[str], inversion: int) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)

        if inversion < 25_000:
            c_name = get_currency_name(gid)
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Inversión Mínima", description=f"La inversión mínima en operaciones territoriales es de **25.000 {c_name}** (25 PI).", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        user_gang = await self.economy_db.get_gang(gid, uid)
        if not user_gang:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Sin Banda", description="Debes pertenecer a una banda criminal para disputar territorios.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        if user_gang["user_role"] not in ("leader", "co_leader"):
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Permiso Denegado", description="Solo el Capo o los Lugartenientes pueden autorizar operaciones territoriales.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        gang = await self.economy_db.get_gang_by_id(gid, user_gang["id"])
        if gang["balance"] < inversion:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="❌ Fondos Insuficientes en Caja",
                    description=f"La caja fuerte dispone de **{gang['balance']:,} 🪙**. ¡Deposita fondos con `/banda depositar`!",
                    color=discord.Color.red(),
                ),
                ephemeral=True,
            )
            return

        # Deduct from gang vault
        await self.economy_db.modify_gang_vault(gid, user_gang["id"], -inversion, allow_negative=False)

        points_to_add = int(inversion // 1_000)
        now_ms = int(time.time() * 1000)
        dist_id = distrito.value
        d_def = METROPOLITAN_DISTRICTS[dist_id]

        await self.bot.db.execute(
            """INSERT INTO gang_territory_influence (guild_id, district_id, gang_id, points, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(guild_id, district_id, gang_id) DO UPDATE SET
                   points = points + excluded.points,
                   updated_at = excluded.updated_at""",
            gid, dist_id, user_gang["id"], points_to_add, now_ms,
        )

        my_points_row = await self.bot.db.fetch(
            "SELECT points FROM gang_territory_influence WHERE guild_id = ? AND district_id = ? AND gang_id = ?",
            gid, dist_id, user_gang["id"],
        )
        my_total_points = my_points_row[0] if my_points_row else points_to_add

        top_row = await self.bot.db.fetch(
            "SELECT gang_id, points FROM gang_territory_influence WHERE guild_id = ? AND district_id = ? ORDER BY points DESC LIMIT 1",
            gid, dist_id,
        )
        current_terr = await self.bot.db.fetch(
            "SELECT controlling_gang_id FROM gang_territories WHERE guild_id = ? AND district_id = ?",
            gid, dist_id,
        )

        took_control = False
        if top_row and top_row[0] == user_gang["id"] and top_row[1] >= 50:
            if not current_terr or current_terr[0] != user_gang["id"]:
                took_control = True
                await self.bot.db.execute(
                    """INSERT INTO gang_territories (guild_id, district_id, controlling_gang_id, influence_points, updated_at)
                       VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(guild_id, district_id) DO UPDATE SET
                           controlling_gang_id = excluded.controlling_gang_id,
                           influence_points = excluded.influence_points,
                           updated_at = excluded.updated_at""",
                    gid, dist_id, user_gang["id"], top_row[1], now_ms,
                )
            else:
                await self.bot.db.execute(
                    "UPDATE gang_territories SET influence_points = ?, updated_at = ? WHERE guild_id = ? AND district_id = ?",
                    top_row[1], now_ms, gid, dist_id,
                )

        c_name = get_currency_name(gid)
        if took_control:
            embed = discord.Embed(
                title=f"🏴‍☠️ ¡Toma de Control Territorial: {d_def['name']}!",
                description=(
                    f"Tu sindicato ha invertido **{inversion:,} {c_name}** (+{points_to_add} PI).\n\n"
                    f"👑 ¡Habéis alcanzado la cúspide de influencia criminal y **ahora domináis este distrito**!\n"
                    f"▸ Bono activo: *{d_def['buffDescription']}*\n"
                    f"▸ Tributo diario disponible: `{d_def['dailyTributeCoins']:,} {c_name}` con `/banda tributo`."
                ),
                color=discord.Color.gold(),
            )
        else:
            embed = discord.Embed(
                title=f"🗡️ Influencia Desplegada en {d_def['name']}",
                description=(
                    f"Se han invertido **{inversion:,} {c_name}** de la caja de la banda.\n"
                    f"▸ Puntos de influencia sumados: **+{points_to_add} PI**\n"
                    f"▸ Influencia acumulada en este distrito: **{my_total_points} PI**.\n\n"
                    f"*Continúa realizando asaltos en este distrito o invierte más fondos para reclamar el control hegemónico (mín. 50 PI).*"
                ),
                color=discord.Color.green(),
            )

        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 11. /banda tributo
    # -------------------------------------------------------------------------
    @banda_group.command(name="tributo", description="Recauda el tributo diario de los distritos dominados por la banda")
    async def tributo(self, interaction: discord.Interaction) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)

        user_gang = await self.economy_db.get_gang(gid, uid)
        if not user_gang:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Sin Banda", description="No perteneces a ninguna banda criminal.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        if user_gang["user_role"] not in ("leader", "co_leader"):
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Permiso Denegado", description="Solo el Capo o los Lugartenientes pueden recaudar el tributo diario.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        gang_row = await self.bot.db.fetch("SELECT last_tribute_at FROM gangs WHERE guild_id = ? AND id = ?", gid, user_gang["id"])
        last_tribute = gang_row[0] if gang_row and gang_row[0] else 0
        now_ms = int(time.time() * 1000)
        cooldown_ms = 24 * 60 * 60 * 1000

        if (now_ms - last_tribute) < cooldown_ms:
            rem_hours = math.ceil((cooldown_ms - (now_ms - last_tribute)) / (3600 * 1000))
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="⏳ Tributo en Enfriamiento",
                    description=f"El tributo criminal ya fue recaudado hoy. Los recaudadores regresarán en unas **{rem_hours} horas**.",
                    color=discord.Color.orange(),
                ),
                ephemeral=True,
            )
            return

        # Calculate district income
        terr_rows = await self.bot.db.fetch_all(
            "SELECT district_id FROM gang_territories WHERE guild_id = ? AND controlling_gang_id = ?",
            gid, user_gang["id"],
        )
        controlled_districts = [METROPOLITAN_DISTRICTS[r[0]] for r in terr_rows if r[0] in METROPOLITAN_DISTRICTS]
        district_income = sum(d["dailyTributeCoins"] for d in controlled_districts)

        # Calculate garito passive income
        upgrades = await self.economy_db.get_gang_upgrades(gid, user_gang["id"])
        garito_lvl = upgrades.get("garito", 0)
        garito_payouts = {1: 15_000, 2: 30_000, 3: 45_000, 4: 60_000, 5: 80_000}
        garito_income = garito_payouts.get(garito_lvl, 0)

        total_collected = district_income + garito_income
        if total_collected <= 0:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="❌ Sin Ingresos de Tributo",
                    description=(
                        "Tu banda no controla ningún distrito metropolitano ni dispone de un Garito Clandestino de Apuestas para recaudar dividendos.\n"
                        "¡Conquista distritos en los asaltos o adquiere la mejora en `/banda mejoras`!"
                    ),
                    color=discord.Color.red(),
                ),
                ephemeral=True,
            )
            return

        # Credit gang vault and update last_tribute_at
        await self.economy_db.modify_gang_vault(gid, user_gang["id"], total_collected)
        await self.bot.db.execute(
            "UPDATE gangs SET last_tribute_at = ? WHERE guild_id = ? AND id = ?",
            now_ms, gid, user_gang["id"],
        )

        desc_lines = ["Los recaudadores del sindicato han asegurado los pagos de extorsión y dividendos:\n"]
        if district_income > 0:
            names = ", ".join(d["name"] for d in controlled_districts)
            desc_lines.append(f"▸ 🏴‍☠️ **Distritos Dominados:** `+{district_income:,} 🪙` ({names})")
        if garito_income > 0:
            desc_lines.append(f"▸ 🎲 **Garito Clandestino de Apuestas (Nv. {garito_lvl}):** `+{garito_income:,} 🪙`")
        c_name = get_currency_name(gid)
        desc_lines.append(f"\n💰 **Total Ingresado a la Caja Fuerte:** `+{total_collected:,} {c_name}`")

        embed = discord.Embed(
            title="💰 Tributo Diario Recaudado con Éxito",
            description="\n".join(desc_lines),
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 12. /banda contratos
    # -------------------------------------------------------------------------
    @banda_group.command(name="contratos", description="Inspecciona o cobra recompensas de los contratos semanales del sindicato")
    @app_commands.describe(reclamar="ID del contrato completado a reclamar (opcional)")
    @app_commands.choices(reclamar=[
        app_commands.Choice(name="⚡ Operación Relámpago (Asaltos)", value="heist_runs"),
        app_commands.Choice(name="💰 Saqueo Masivo (Botín)", value="loot_haul"),
        app_commands.Choice(name="🎯 Reflejos de Acero (QTE)", value="qte_reflex"),
        app_commands.Choice(name="🧼 Lavado de Activos (Depósitos)", value="vault_deposits"),
    ])
    async def contratos(self, interaction: discord.Interaction, reclamar: Optional[app_commands.Choice[str]] = None) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)

        user_gang = await self.economy_db.get_gang(gid, uid)
        if not user_gang:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Sin Banda", description="Debes pertenecer a un sindicato para ver o cobrar contratos.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        contracts = await self.get_or_renew_contracts(gid, user_gang["id"])

        if reclamar:
            cid = reclamar.value
            if user_gang["user_role"] not in ("leader", "co_leader"):
                await interaction.response.send_message(
                    embed=discord.Embed(title="❌ Permiso Denegado", description="Solo el Capo o los Lugartenientes pueden cobrar contratos.", color=discord.Color.red()),
                    ephemeral=True,
                )
                return

            contract = next((c for c in contracts if c["contract_id"] == cid), None)
            if not contract:
                await interaction.response.send_message(
                    embed=discord.Embed(title="❌ Contrato No Encontrado", description="No se encontró el contrato especificado.", color=discord.Color.red()),
                    ephemeral=True,
                )
                return

            if contract["completed"] == 2:
                await interaction.response.send_message(
                    embed=discord.Embed(title="❌ Ya Cobrado", description="La recompensa de este contrato ya fue cobrada para este ciclo semanal.", color=discord.Color.orange()),
                    ephemeral=True,
                )
                return

            if contract["progress"] < contract["target_value"]:
                await interaction.response.send_message(
                    embed=discord.Embed(
                        title="❌ Contrato Incompleto",
                        description=f"Este contrato aún está en curso (Progreso: **{contract['progress']:,} / {contract['target_value']:,}**).",
                        color=discord.Color.red(),
                    ),
                    ephemeral=True,
                )
                return

            # Claim reward
            await self.economy_db.modify_gang_vault(gid, user_gang["id"], contract["reward_coins"])
            await self.bot.db.execute(
                "UPDATE gang_contracts SET completed = 2 WHERE guild_id = ? AND gang_id = ? AND contract_id = ?",
                gid, user_gang["id"], cid,
            )

            c_name = get_currency_name(gid)
            embed = discord.Embed(
                title="💵 Recompensa de Contrato Cobrada",
                description=(
                    f"¡Has cobrado con éxito la recompensa del sindicato!\n"
                    f"Se han ingresado **{contract['reward_coins']:,} {c_name}** a la caja fuerte de tu banda."
                ),
                color=discord.Color.green(),
            )
            await interaction.response.send_message(embed=embed)
            return

        # Display list of contracts
        lines = []
        for c in contracts:
            pct = min(100, int((c["progress"] / c["target_value"]) * 100))
            filled = min(10, int(pct / 10))
            bar = "█" * filled + "░" * (10 - filled)

            status_str = f"`[{bar}]` **{c['progress']:,} / {c['target_value']:,}** ({pct}%)"
            if c["completed"] == 2:
                status_str += " — ✅ *(Cobrado esta semana)*"
            elif c["completed"] == 1 or c["progress"] >= c["target_value"]:
                status_str += f" — 🎁 **¡COMPLETADO!** Reclámalo con `/banda contratos reclamar:{c['contract_id']}`"
            else:
                status_str += " — ⏳ *En curso*"

            c_def = c["def"]
            lines.append(
                f"{c_def['emoji']} **{c_def['title']}** (Recompensa: `{c_def['rewardCoins']:,} 🪙` a la caja)\n"
                f"*{c_def['description']}*\n"
                f"{status_str}\n"
            )

        embed = discord.Embed(
            title=f"📜 Contratos Semanales: [{user_gang['tag']}] {user_gang['name']}",
            description=(
                "El mercado negro encomienda misiones criminales semanales a los sindicatos de la ciudad.\n"
                "Todos los miembros contribuyen conjuntamente al realizar asaltos, superar QTEs o depositar fondos.\n\n"
                + "\n".join(lines)
            ),
            color=discord.Color.gold(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 13. /banda ascender
    # -------------------------------------------------------------------------
    @banda_group.command(name="ascender", description="Asciende a un integrante de tu banda (Recluta -> Soldado -> Sicario -> Lugarteniente)")
    @app_commands.describe(usuario="Miembro a ascender")
    async def ascender(self, interaction: discord.Interaction, usuario: discord.Member) -> None:
        gid = str(interaction.guild_id)
        caller_id = str(interaction.user.id)
        target_id = str(usuario.id)

        if caller_id == target_id:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Operación Denegada", description="No puedes ascenderte a ti mismo.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        caller_gang = await self.economy_db.get_gang(gid, caller_id)
        if not caller_gang or caller_gang["user_role"] not in ("leader", "co_leader"):
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Permiso Denegado", description="Solo el Capo o los Lugartenientes pueden otorgar ascensos.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        target_gang = await self.economy_db.get_gang(gid, target_id)
        if not target_gang or target_gang["id"] != caller_gang["id"]:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Miembro Ajeno", description="El usuario especificado no pertenece a tu banda criminal.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        caller_rank = GANG_ROLES_INFO[caller_gang["user_role"]]["rankLevel"]
        target_rank = GANG_ROLES_INFO[target_gang["user_role"]]["rankLevel"]

        if target_rank >= caller_rank:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Jerarquía Insuficiente", description="No tienes autoridad jerárquica para ascender a este miembro.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        # Determine next role
        next_role_map = {
            "recluta": "member",
            "member": "sicario",
            "sicario": "co_leader",
        }
        next_role = next_role_map.get(target_gang["user_role"])
        if not next_role:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Rango Máximo", description="Este miembro ya ostenta el rango máximo ascendible.", color=discord.Color.orange()),
                ephemeral=True,
            )
            return

        if next_role == "co_leader" and caller_gang["user_role"] != "leader":
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Solo el Capo", description="Solo el Capo supremo puede nombrar a un nuevo Lugarteniente (Colíder).", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        await self.bot.db.execute(
            "UPDATE gang_members SET role = ? WHERE guild_id = ? AND gang_id = ? AND user_id = ?",
            next_role, gid, caller_gang["id"], target_id,
        )

        r_info = GANG_ROLES_INFO[next_role]
        embed = discord.Embed(
            title="🎖️ Ascenso Jerárquico Otorgado",
            description=f"El miembro <@{target_id}> ha ascendido de rango a {r_info['badge']} **{r_info['name']}**.\n¡Que su lealtad continúe enriqueciendo a la familia!",
            color=discord.Color.gold(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 14. /banda degradar
    # -------------------------------------------------------------------------
    @banda_group.command(name="degradar", description="Degrada de rango a un integrante de tu banda")
    @app_commands.describe(usuario="Miembro a degradar")
    async def degradar(self, interaction: discord.Interaction, usuario: discord.Member) -> None:
        gid = str(interaction.guild_id)
        caller_id = str(interaction.user.id)
        target_id = str(usuario.id)

        if caller_id == target_id:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Operación Denegada", description="No puedes degradarte a ti mismo.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        caller_gang = await self.economy_db.get_gang(gid, caller_id)
        if not caller_gang or caller_gang["user_role"] not in ("leader", "co_leader"):
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Permiso Denegado", description="Solo el Capo o los Lugartenientes pueden degradar miembros.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        target_gang = await self.economy_db.get_gang(gid, target_id)
        if not target_gang or target_gang["id"] != caller_gang["id"]:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Miembro Ajeno", description="El usuario especificado no pertenece a tu banda criminal.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        caller_rank = GANG_ROLES_INFO[caller_gang["user_role"]]["rankLevel"]
        target_rank = GANG_ROLES_INFO[target_gang["user_role"]]["rankLevel"]

        if target_rank >= caller_rank:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Jerarquía Insuficiente", description="No tienes autoridad jerárquica sobre este miembro.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        demote_map = {
            "co_leader": "sicario",
            "sicario": "member",
            "member": "recluta",
        }
        lower_role = demote_map.get(target_gang["user_role"])
        if not lower_role:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Rango Mínimo", description="El miembro ya ostenta el rango más bajo de la organización (Recluta).", color=discord.Color.orange()),
                ephemeral=True,
            )
            return

        if target_gang["user_role"] == "co_leader" and caller_gang["user_role"] != "leader":
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Solo el Capo", description="Solo el Capo supremo puede degradar a un Lugarteniente.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        await self.bot.db.execute(
            "UPDATE gang_members SET role = ? WHERE guild_id = ? AND gang_id = ? AND user_id = ?",
            lower_role, gid, caller_gang["id"], target_id,
        )

        r_info = GANG_ROLES_INFO[lower_role]
        embed = discord.Embed(
            title="🔻 Rango Degradado",
            description=f"El miembro <@{target_id}> ha sido degradado disciplinariamente a {r_info['badge']} **{r_info['name']}**.",
            color=discord.Color.dark_red(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 15. /banda lema
    # -------------------------------------------------------------------------
    @banda_group.command(name="lema", description="Establece o edita el lema público o filosofía de tu sindicato criminal")
    @app_commands.describe(texto="Nuevo lema de la banda (3 a 120 caracteres)")
    async def lema(self, interaction: discord.Interaction, texto: str) -> None:
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)
        clean = texto.strip()

        if len(clean) < 3 or len(clean) > 120:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Longitud Inválida", description="El lema debe contener entre 3 y 120 caracteres.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        user_gang = await self.economy_db.get_gang(gid, uid)
        if not user_gang or user_gang["user_role"] not in ("leader", "co_leader"):
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Permiso Denegado", description="Solo el Capo o los Lugartenientes pueden cambiar el lema de la banda.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        await self.bot.db.execute(
            "UPDATE gangs SET description = ? WHERE guild_id = ? AND id = ?",
            clean, gid, user_gang["id"],
        )

        embed = discord.Embed(
            title="📜 Lema de la Banda Actualizado",
            description=f"El nuevo lema oficial de tu sindicato criminal es:\n\n*«{clean}»*",
            color=discord.Color.gold(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 16. /banda asaltobanco (Cross-Server Bank Heist)
    # -------------------------------------------------------------------------
    @banda_group.command(name="asaltobanco", description="Organiza una incursión cooperativa a la cámara acorazada interservidor")
    async def asaltobanco(self, interaction: discord.Interaction) -> None:
        """Golpe maestro cooperativo de la banda contra la reserva federal interservidor."""
        gid = str(interaction.guild_id)
        uid = str(interaction.user.id)

        user_gang = await self.economy_db.get_gang(gid, uid)
        if not user_gang:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="❌ Sin Sindicato",
                    description="Debes pertenecer a una banda para participar en atracos bancarios organizados.",
                    color=discord.Color.red(),
                ),
                ephemeral=True,
            )
            return

        now_ms = int(time.time() * 1000)
        gang_id = user_gang["id"]

        # Comprobar enfriamiento de atraco bancario de la banda (1 hora)
        cd_row = await self.bot.db.fetch(
            "SELECT last_heist_at FROM gangs WHERE guild_id = ? AND id = ?",
            gid, gang_id,
        )
        last_heist = cd_row[0] if cd_row and cd_row[0] else 0
        cd_duration = 3600 * 1000  # 1 hora
        if (now_ms - last_heist) < cd_duration:
            rem_sec = int((cd_duration - (now_ms - last_heist)) / 1000)
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="⏳ Alerta Policial Máxima",
                    description=f"Las reservas bancarias están hipervigiladas tras vuestro último golpe.\n"
                                f"Podréis atacar de nuevo en `{rem_sec // 60}m {rem_sec % 60}s`.",
                    color=discord.Color.orange(),
                ),
                ephemeral=True,
            )
            return

        # Calcular miembros activos y bonus de mejoras de la banda
        members = await self.bot.db.fetch_all(
            "SELECT user_id FROM gang_members WHERE guild_id = ? AND gang_id = ?",
            gid, gang_id,
        )
        crew_size = len(members) if members else 1

        upgrades = await self.bot.db.fetch_all(
            "SELECT upgrade_id, level FROM gang_upgrades WHERE guild_id = ? AND gang_id = ?",
            gid, gang_id,
        )
        upg_dict = {r[0]: r[1] for r in upgrades} if upgrades else {}

        # Probabilidad de éxito base: 60% + 2% por miembro (hasta +15%) + bonus de antena policial
        base_win = 0.60 + min(0.15, crew_size * 0.02) + (upg_dict.get("antena", 0) * 0.02)
        roll = time.time() % 1.0  # pseudorandom roll

        # Actualizar last_heist_at en la banda
        await self.bot.db.execute(
            "UPDATE gangs SET last_heist_at = ? WHERE guild_id = ? AND id = ?",
            now_ms, gid, gang_id,
        )

        if roll <= base_win:
            # Éxito: Botín escalado según tamaño y polvorín de la banda
            base_loot = 75_000 + (crew_size * 25_000)
            taller_bonus = upg_dict.get("polvorin", 0) * 0.10
            total_loot = int(base_loot * (1.0 + taller_bonus))
            cut_per_member = total_loot // max(1, crew_size)

            # Sumar al banco de la banda y repartir una tajada directa al ejecutor
            await self.bot.db.execute(
                "UPDATE gangs SET bank = bank + ?, total_loot_earned = total_loot_earned + ? WHERE guild_id = ? AND id = ?",
                total_loot - cut_per_member, total_loot, gid, gang_id,
            )
            await self.economy_db.modify_balance(gid, uid, cash_delta=cut_per_member, bank_delta=0, source="cross_server_bank_heist")

            embed = discord.Embed(
                title="🏦 ¡GOLPE MAESTRO A LA RESERVA BANCARIA!",
                description=(
                    f"La banda **{user_gang['name']}** ha infiltrado con éxito la cámara acorazada de la Reserva Central.\n\n"
                    f"💰 **Botín Total Saqueado:** `{total_loot:,} 🦞`\n"
                    f"🏛️ **Ingresado a la Caja Fuerte de la Banda:** `{(total_loot - cut_per_member):,} 🦞`\n"
                    f"💵 **Tajada del Ejecutor (<@{uid}>):** `{cut_per_member:,} 🦞`\n"
                    f"👥 **Operativos de Banda Implicados:** `{crew_size}` miembros\n"
                ),
                color=discord.Color.green(),
            )
            embed.set_footer(text="¡El botín ha sido asegurado sin bajas ni arrestos!")
            await interaction.response.send_message(embed=embed)
        else:
            # Fracaso: Fuga o Multa policial
            escape_chance = 0.35 + (upg_dict.get("taller", 0) * 0.05)
            if (time.time() * 10 % 1.0) <= escape_chance:
                embed = discord.Embed(
                    title="🚨 ALERTA ROJA — ¡HUIDA AL LÍMITE!",
                    description=(
                        f"Los sistemas de seguridad activaron las esclusas acorazadas, pero los pilotos de **{user_gang['name']}** "
                        f"consiguieron evacuar a la cuadrilla a tiempo en los furgones clandestinos.\n"
                        f"¡No hubo detenciones, pero la reserva se mantiene bloqueada!"
                    ),
                    color=discord.Color.orange(),
                )
            else:
                fine = 10_000
                await self.economy_db.modify_balance(gid, uid, cash_delta=-fine, bank_delta=0, source="bank_heist_fail_fine", allow_negative=False)
                await self.economy_db.apply_jail(gid, uid, 180)  # 3 min calabozo
                embed = discord.Embed(
                    title="🚔 ¡OPERACIÓN POLICIAL CONTRA LA BANDA!",
                    description=(
                        f"Las fuerzas especiales del SWAT interceptaron a los asaltantes de **{user_gang['name']}** en la bóveda.\n\n"
                        f"👮 <@{uid}> ha sido detenido y trasladado al calabozo (3 minutos).\n"
                        f"⚖️ **Multa Judicial aplicada:** `{fine:,} 🦞`"
                    ),
                    color=discord.Color.red(),
                )
            await interaction.response.send_message(embed=embed)


# -----------------------------------------------------------------------------
# Module Helper Functions for Cross-Cog Integration
# -----------------------------------------------------------------------------
async def record_gang_heist_loot(bot: commands.Bot, guild_id: int | str, gang_id: str, loot: int) -> None:
    """Record heist loot for the gang and increment total loot earned."""
    if loot <= 0:
        return
    await bot.db.execute(
        "UPDATE gangs SET total_loot_earned = total_loot_earned + ? WHERE guild_id = ? AND id = ?",
        loot, str(guild_id), gang_id,
    )


async def record_heist_territory_influence(
    bot: commands.Bot, guild_id: int | str, target_id: str, gang_id: str, participant_count: int = 1
) -> dict[str, Any]:
    """Award influence points to a gang after a successful heist in a target's district."""
    district = next((d for d in METROPOLITAN_DISTRICTS.values() if target_id in d["associatedTargets"]), None)
    if not district:
        return {"changed_owner": False}

    gid = str(guild_id)
    dist_id = district["id"]
    points_earned = 15 * max(1, participant_count)
    now_ms = int(time.time() * 1000)

    await bot.db.execute(
        """INSERT INTO gang_territory_influence (guild_id, district_id, gang_id, points, updated_at)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(guild_id, district_id, gang_id) DO UPDATE SET
               points = points + excluded.points,
               updated_at = excluded.updated_at""",
        gid, dist_id, gang_id, points_earned, now_ms,
    )

    top = await bot.db.fetch(
        "SELECT gang_id, points FROM gang_territory_influence WHERE guild_id = ? AND district_id = ? ORDER BY points DESC LIMIT 1",
        gid, dist_id,
    )
    if not top:
        return {"changed_owner": False}

    current = await bot.db.fetch(
        "SELECT controlling_gang_id FROM gang_territories WHERE guild_id = ? AND district_id = ?",
        gid, dist_id,
    )

    if top[1] >= 50 and (not current or current[0] != top[0]):
        await bot.db.execute(
            """INSERT INTO gang_territories (guild_id, district_id, controlling_gang_id, influence_points, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(guild_id, district_id) DO UPDATE SET
                   controlling_gang_id = excluded.controlling_gang_id,
                   influence_points = excluded.influence_points,
                   updated_at = excluded.updated_at""",
            gid, dist_id, top[0], top[1], now_ms,
        )
        return {"changed_owner": True, "district_name": district["name"], "controlling_gang_id": top[0]}

    if current and current[0] == top[0]:
        await bot.db.execute(
            "UPDATE gang_territories SET influence_points = ?, updated_at = ? WHERE guild_id = ? AND district_id = ?",
            top[1], now_ms, gid, dist_id,
        )

    return {"changed_owner": False}


async def increment_gang_contract_progress(
    bot: commands.Bot, guild_id: int | str, gang_id: str, contract_id: str, amount: int
) -> None:
    """Increment progress for a gang's weekly syndicate contract."""
    if amount <= 0:
        return
    await bot.db.execute(
        """UPDATE gang_contracts
           SET progress = MIN(target_value, progress + ?),
               completed = CASE WHEN progress + ? >= target_value AND completed = 0 THEN 1 ELSE completed END
           WHERE guild_id = ? AND gang_id = ? AND contract_id = ? AND completed = 0""",
        amount, amount, str(guild_id), gang_id, contract_id,
    )


async def setup(bot: commands.Bot) -> None:
    """Discord.py cog setup entrypoint."""
    await bot.add_cog(Banda(bot))
