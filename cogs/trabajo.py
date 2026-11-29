"""
cogs/trabajo.py - Career Professions, Shift Work, Promotions, and Specialization Perks.
Migrated from Nexo TypeScript source with full feature parity.
"""

from __future__ import annotations

import math
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy_db import EconomyDB

def n(amount: int | float) -> str:
    return f"🪙 **{int(amount):,}** nexocoin"


JOB_CATALOG = [
    {
        "id": "granjero",
        "name": "🌾 Granjero",
        "desc": "+15% sueldo de trabajo, +20% caza",
        "minLevel": 0,
        "workBonus": 0.15,
        "extras": {"huntBonus": 0.20},
    },
    {
        "id": "minero",
        "name": "⛏️ Minero",
        "desc": "+20% minería, -10% coste mejora rig",
        "minLevel": 0,
        "workBonus": 0.0,
        "extras": {"miningBonus": 0.20, "rigDiscount": 0.10},
    },
    {
        "id": "pescador",
        "name": "🎣 Pescador",
        "desc": "+25% pesca, red gratis cada 5 turnos",
        "minLevel": 0,
        "workBonus": 0.0,
        "extras": {"fishBonus": 0.25},
    },
    {
        "id": "cocinero",
        "name": "🍳 Cocinero",
        "desc": "+15% trabajo, capturas valen x1.5",
        "minLevel": 2,
        "workBonus": 0.15,
        "extras": {"captureBonus": 0.50},
    },
    {
        "id": "programador",
        "name": "💻 Programador",
        "desc": "+20% trabajo, +10% hackeo",
        "minLevel": 3,
        "workBonus": 0.20,
        "extras": {"hackBonus": 0.10},
    },
    {
        "id": "banquero",
        "name": "🏦 Banquero",
        "desc": "+0.5% interés extra, -5% comisión mercado",
        "minLevel": 4,
        "workBonus": 0.0,
        "extras": {"interestBonus": 0.005, "marketFeeDiscount": 0.05},
    },
    {
        "id": "crupier",
        "name": "🎰 Crupier",
        "desc": "+5% casino, -20% cooldown casino",
        "minLevel": 5,
        "workBonus": 0.0,
        "extras": {"casinoBonus": 0.05, "casinoCdReduction": 0.20},
    },
    {
        "id": "arquitecto",
        "name": "🏗️ Arquitecto",
        "desc": "-15% coste propiedades, +25% ingresos",
        "minLevel": 6,
        "workBonus": 0.0,
        "extras": {"propertyDiscount": 0.15, "propertyIncomeBonus": 0.25},
    },
    {
        "id": "magnate",
        "name": "👑 Magnate",
        "desc": "+10% a todos los rendimientos económicos",
        "minLevel": 8,
        "workBonus": 0.10,
        "extras": {"globalBonus": 0.10},
    },
]


def get_job_def(job_id: str) -> Optional[dict]:
    for j in JOB_CATALOG:
        if j["id"] == job_id:
            return j
    return None


class Trabajo(commands.Cog):
    """Cog para la gestión de empleos, turnos laborales y progresión profesional."""

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @property
    def economy_db(self) -> EconomyDB:
        if not hasattr(self.bot, "economy_db") or self.bot.economy_db is None:
            self.bot.economy_db = EconomyDB(self.bot.db)
        return self.bot.economy_db

    trabajo_group = app_commands.Group(
        name="trabajo",
        description="Sistema de empleos, profesiones y turnos laborales",
        guild_only=True,
    )

    # -------------------------------------------------------------------------
    # 1. /trabajo catalogo
    # -------------------------------------------------------------------------
    @trabajo_group.command(name="catalogo", description="Ver todos los oficios y carreras profesionales disponibles")
    async def catalogo(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="📜 Catálogo de Profesiones · Nexo",
            description="Elige una carrera profesional para desbloquear bonificaciones pasivas y salarios especiales.",
            color=discord.Color.blue(),
        )

        for j in JOB_CATALOG:
            req = f"Economía Nivel {j['minLevel']}" if j["minLevel"] > 0 else "Sin requisitos"
            embed.add_field(
                name=f"{j['name']} (`{j['id']}`)",
                value=f"• **Requisito:** {req}\n• **Beneficio:** *{j['desc']}*",
                inline=False,
            )

        embed.set_footer(text="Elige tu profesión con /trabajo elegir <profesion>")
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 2. /trabajo elegir
    # -------------------------------------------------------------------------
    @trabajo_group.command(name="elegir", description="Elige o cambia tu profesión actual")
    @app_commands.describe(profesion="Profesión a elegir")
    async def elegir(self, interaction: discord.Interaction, profesion: str) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id
        now_ms = int(time.time() * 1000)

        job = get_job_def(profesion.lower().strip())
        if not job:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Oficio No Encontrado", description="Esa profesión no existe en el catálogo.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        current = await self.economy_db.get_user_job(gid, uid)
        if current:
            if current["job_id"] == job["id"]:
                await interaction.response.send_message(
                    embed=discord.Embed(title="ℹ️ Mismo Oficio", description=f"Ya estás empleado como **{job['name']}**.", color=discord.Color.blue()),
                    ephemeral=True,
                )
                return

            if current["level"] < job["minLevel"]:
                await interaction.response.send_message(
                    embed=discord.Embed(
                        title="❌ Nivel Insuficiente",
                        description=f"Necesitas ser nivel **{job['minLevel']}** en tu profesión actual para aspirar a **{job['name']}**.",
                        color=discord.Color.red(),
                    ),
                    ephemeral=True,
                )
                return

            # 24h cooldown
            assigned_at = current["assigned_at"]
            elapsed = now_ms - assigned_at
            cooldown_ms = 86_400_000
            if elapsed < cooldown_ms:
                remaining_hours = math.ceil((cooldown_ms - elapsed) / 3_600_000)
                await interaction.response.send_message(
                    embed=discord.Embed(
                        title="⏳ Contrato Vigente",
                        description=f"Debes cumplir tu contrato actual. Podrás cambiar de oficio en **{remaining_hours} hora(s)**.",
                        color=discord.Color.orange(),
                    ),
                    ephemeral=True,
                )
                return
        elif job["minLevel"] > 0:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="❌ Experiencia Previa Requerida",
                    description=f"Para optar a **{job['name']}** necesitas al menos nivel **{job['minLevel']}** en un trabajo previo de iniciación.",
                    color=discord.Color.red(),
                ),
                ephemeral=True,
            )
            return

        await self.economy_db.assign_user_job(gid, uid, job["id"])

        embed = discord.Embed(
            title="🎉 Nuevo Empleo Adjudicado",
            description=f"Has firmado tu contrato como **{job['name']}**.\n\n"
                        f"• **Nivel Inicial:** 1 (0/200 XP)\n"
                        f"• **Ventajas Activas:** {job['desc']}\n\n"
                        f"Realiza turnos cada 45 minutos con `/trabajo turno` para ganar experiencia y ascender.",
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed)

    @elegir.autocomplete("profesion")
    async def elegir_profesion_ac(self, interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        choices = []
        for j in JOB_CATALOG:
            if current.lower() in j["name"].lower() or current.lower() in j["id"].lower():
                choices.append(app_commands.Choice(name=j["name"], value=j["id"]))
        return choices[:25]

    # -------------------------------------------------------------------------
    # 3. /trabajo perfil
    # -------------------------------------------------------------------------
    @trabajo_group.command(name="perfil", description="Muestra tu expediente laboral, rango y bonificaciones")
    async def perfil(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        current = await self.economy_db.get_user_job(gid, uid)
        if not current:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="👷 Desempleado",
                    description="Actualmente no tienes ninguna profesión. Consulta el catálogo con `/trabajo catalogo` y elige una con `/trabajo elegir`.",
                    color=discord.Color.orange(),
                ),
                ephemeral=True,
            )
            return

        job_def = get_job_def(current["job_id"]) or {"name": current["job_id"], "desc": "Sin descripción"}
        lvl = current["level"]
        xp = current["xp"]
        next_xp = lvl * 200 if lvl < 10 else "MAX"

        salary_bonus = int(job_def.get("workBonus", 0.0) * 100) + int(lvl * 10)

        embed = discord.Embed(
            title=f"Expediente Laboral · {interaction.user.display_name}",
            color=discord.Color.green(),
        )
        embed.set_thumbnail(url=interaction.user.display_avatar.url)
        embed.add_field(name="Profesión", value=f"**{job_def['name']}**", inline=True)
        embed.add_field(name="Rango / Nivel", value=f"Nivel **{lvl}** / 10", inline=True)
        embed.add_field(name="Progreso XP", value=f"`{xp} / {next_xp} XP`", inline=True)
        embed.add_field(name="Turnos Trabajados", value=f"**{current['shifts_worked']}** turnos", inline=True)
        embed.add_field(name="Bonus de Salario", value=f"+{salary_bonus}%", inline=True)
        embed.add_field(name="Beneficios Activos", value=f"*{job_def['desc']}*", inline=False)

        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 4. /trabajo turno
    # -------------------------------------------------------------------------
    @trabajo_group.command(name="turno", description="Realiza un turno especial de trabajo profesional (cada 45 min)")
    async def turno(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        current = await self.economy_db.get_user_job(gid, uid)
        if not current:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ Sin Profesión", description="No tienes empleo activo. Usa `/trabajo elegir`.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        # Cooldown check (45 minutes = 2700s)
        cooldown_info = await self.economy_db.get_job_cooldown(gid, uid)
        now_ms = int(time.time() * 1000)
        if cooldown_info:
            elapsed = now_ms - cooldown_info
            if elapsed < 45 * 60 * 1000:
                rem_mins = math.ceil((45 * 60 * 1000 - elapsed) / 60000)
                await interaction.response.send_message(
                    embed=discord.Embed(
                        title="⏳ Turno en Proceso",
                        description=f"Has terminado tu turno recientemente. Tu próximo turno estará disponible en **{rem_mins} minuto(s)**.",
                        color=discord.Color.orange(),
                    ),
                    ephemeral=True,
                )
                return

        base_pay = 100
        lvl = current["level"]
        earned = math.floor(base_pay * (1 + lvl * 0.1))
        xp_gain = 30

        # Record cooldown and shift
        await self.economy_db.record_job_shift(gid, uid)
        bal = await self.economy_db.modify_balance(gid, uid, cash_delta=earned, bank_delta=0, source="job_shift")

        # XP and Level Up
        leveled_up, new_level = await self.economy_db.add_job_xp(gid, uid, xp_gain)

        # Special perk check: Pescador receives free net every 5 shifts
        free_item_note = ""
        shifts_now = current["shifts_worked"] + 1
        if current["job_id"] == "pescador" and shifts_now % 5 == 0:
            await self.economy_db.give_item(gid, uid, "red_pesca", 1)
            free_item_note = "\n🎁 *¡Beneficio de Pescador! Recibes 1x Red Marina gratis por completar 5 turnos.*"

        job_def = get_job_def(current["job_id"])
        job_name = job_def["name"] if job_def else current["job_id"]

        desc = (
            f"Has completado tu turno de servicio como **{job_name}**.\n\n"
            f"• **Salario Percibido:** {n(earned)}\n"
            f"• **Experiencia Obtenida:** +{xp_gain} XP\n"
            f"• **Saldo en Cartera:** {n(bal['wallet'])}"
            f"{free_item_note}"
        )

        if leveled_up:
            desc += f"\n\n🎉 **¡ASCENSO LABORAL!** Has alcanzado el **Nivel {new_level}** en tu carrera."

        embed = discord.Embed(
            title="💼 Turno Profesional Concluido",
            description=desc,
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 5. /trabajo top
    # -------------------------------------------------------------------------
    @trabajo_group.command(name="top", description="Cuadro de honor de los trabajadores más experimentados")
    async def top(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id

        rows = await self.bot.db.fetch_all(
            """SELECT user_id, job_id, level, xp, shifts_worked
               FROM user_jobs
               WHERE guild_id = ?
               ORDER BY level DESC, xp DESC, shifts_worked DESC
               LIMIT 10""",
            str(gid),
        )

        if not rows:
            await interaction.response.send_message(
                embed=discord.Embed(title="🏆 Cuadro de Honor Laboral", description="Aún no hay trabajadores registrados en este servidor.", color=discord.Color.gold())
            )
            return

        medals = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
        lines = []
        for i, r in enumerate(rows):
            medal = medals[i] if i < len(medals) else f"**{i+1}.**"
            jdef = get_job_def(r[1])
            jname = jdef["name"] if jdef else r[1]
            lines.append(f"{medal} <@{r[0]}> — {jname} · **Nvl {r[2]}** (`{r[3]} XP`) · {r[4]} turnos")

        embed = discord.Embed(
            title="🏆 Cuadro de Honor · Mejores Trabajadores",
            description="\n".join(lines),
            color=discord.Color.gold(),
        )
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Trabajo(bot))
