"""
cogs/policia.py - Law Enforcement, Police Hierarchy, Bounties, and Desertion Discipline.
Migrated from Nexo TypeScript source with full feature parity.
"""

from __future__ import annotations

import time

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy_db import EconomyDB
from utils.economy.cog_guards import EconomyCogMixin

def n(amount: int | float) -> str:
    return f"🪙 **{int(amount):,}** nexocoin"


POLICE_COOLDOWN_MS = 3 * 24 * 60 * 60 * 1000  # 3 days in ms

POLICE_RANKS = [
    {"minIntercepts": 0, "rank": "Cadete de Policía", "badge": "👮‍♂️", "bonusPay": 0.0},
    {"minIntercepts": 3, "rank": "Oficial de Patrulla", "badge": "🚔", "bonusPay": 0.05},
    {"minIntercepts": 8, "rank": "Inspector de Homicidios", "badge": "🕵️‍♂️", "bonusPay": 0.10},
    {"minIntercepts": 15, "rank": "Capitán del SWAT", "badge": "🛡️", "bonusPay": 0.15},
    {"minIntercepts": 25, "rank": "Comisario General", "badge": "⭐", "bonusPay": 0.25},
]


def get_rank_for_intercepts(intercepts: int) -> dict:
    res = POLICE_RANKS[0]
    for r in POLICE_RANKS:
        if intercepts >= r["minIntercepts"]:
            res = r
    return res


class DesertConfirmView(discord.ui.View):
    """Interactive confirmation view for police desertion."""

    def __init__(self, cog: Policia, guild_id: int, user_id: int) -> None:
        super().__init__(timeout=30.0)
        self.cog = cog
        self.guild_id = guild_id
        self.user_id = user_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("No puedes responder a esta confirmación.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="🚨 Renunciar a la Placa y Desertar", style=discord.ButtonStyle.danger)
    async def confirm_desert(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        now_ms = int(time.time() * 1000)
        cooldown_until = now_ms + POLICE_COOLDOWN_MS

        await self.cog.bot.db.execute(
            """INSERT INTO police_officers (guild_id, user_id, rank, joined_at, intercepts_won, total_fines_collected, cooldown_until)
               VALUES (?, ?, 'Desertor', ?, 0, 0, ?)
               ON CONFLICT(guild_id, user_id) DO UPDATE SET
                   rank = 'Desertor',
                   cooldown_until = excluded.cooldown_until""",
            str(self.guild_id), str(self.user_id), now_ms, cooldown_until
        )

        ready_ts = int(cooldown_until / 1000)
        embed = discord.Embed(
            title="🚨 Deserción Confirmada",
            description=f"Has entregado tu placa y tu arma reglamentaria.\n"
                        f"Ahora eres un civil libre para unirte a bandas y asaltos.\n\n"
                        f"⏳ No podrás volver a solicitar ingreso en la policía hasta <t:{ready_ts}:R> (<t:{ready_ts}:f>).",
            color=discord.Color.dark_red(),
        )
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(embed=embed, view=self)
        self.stop()

    @discord.ui.button(label="❌ Cancelar y Seguir en el Cuerpo", style=discord.ButtonStyle.secondary)
    async def cancel_desert(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        embed = discord.Embed(
            title="🚓 Operación Cancelada",
            description="Has decidido conservar tu placa. Continúas en servicio activo en el Cuerpo de Policía.",
            color=discord.Color.blue(),
        )
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(embed=embed, view=self)
        self.stop()


class Policia(EconomyCogMixin, commands.Cog):
    """Cog para el Cuerpo de Policía, rangos, estado y lucha contra el crimen organizado."""

    economy_module_label = "policía"

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @property
    def economy_db(self) -> EconomyDB:
        if not hasattr(self.bot, "economy_db") or self.bot.economy_db is None:
            self.bot.economy_db = EconomyDB(self.bot.db)
        return self.bot.economy_db

    policia_group = app_commands.Group(
        name="policia",
        description="Sistema del Cuerpo de Policía de Nexo, intercepciones y defensa de la ley",
        guild_only=True,
    )

    # -------------------------------------------------------------------------
    # Public helper methods
    # -------------------------------------------------------------------------
    async def is_user_police(self, guild_id: int, user_id: int) -> bool:
        """Return True if user is an active police officer without active desertion cooldown."""
        now_ms = int(time.time() * 1000)
        row = await self.bot.db.fetch(
            "SELECT rank, cooldown_until FROM police_officers WHERE guild_id = ? AND user_id = ?",
            str(guild_id), str(user_id)
        )
        if not row:
            return False
        rank, cd = row[0], row[1]
        if cd and cd > now_ms:
            return False
        if rank == "Desertor":
            return False
        return True

    async def record_police_intercept(self, guild_id: int, police_user_ids: list[int | str], total_fine_pool: int) -> None:
        """Reward police officers with 50% of judicial fines collected after a failed heist."""
        if not police_user_ids or total_fine_pool <= 0:
            return

        reward_share = int((total_fine_pool * 0.5) / len(police_user_ids))
        for uid in police_user_ids:
            row = await self.bot.db.fetch(
                "SELECT intercepts_won, total_fines_collected FROM police_officers WHERE guild_id = ? AND user_id = ?",
                str(guild_id), str(uid)
            )
            if not row:
                continue

            new_intercepts = row[0] + 1
            rank_info = get_rank_for_intercepts(new_intercepts)
            final_reward = int(reward_share * (1.0 + rank_info["bonusPay"]))

            await self.economy_db.modify_balance(
                guild_id, uid, cash_delta=0, bank_delta=final_reward, source="police_intercept_bounty"
            )

            await self.bot.db.execute(
                """UPDATE police_officers
                   SET intercepts_won = ?, total_fines_collected = total_fines_collected + ?, rank = ?
                   WHERE guild_id = ? AND user_id = ?""",
                new_intercepts, final_reward, rank_info["rank"], str(guild_id), str(uid)
            )

    # -------------------------------------------------------------------------
    # 1. /policia alistarse
    # -------------------------------------------------------------------------
    @policia_group.command(name="alistarse", description="Solicita tu ingreso en el Cuerpo de Policía como cadete")
    async def alistarse(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id
        now_ms = int(time.time() * 1000)

        # 1. Check if user is in any gang
        gang_row = await self.bot.db.fetch(
            "SELECT gang_id FROM gang_members WHERE guild_id = ? AND user_id = ?",
            str(gid), str(uid)
        )
        if gang_row:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="❌ Solicitud Denegada",
                    description="No puedes ingresar al Cuerpo de Policía mientras pertenezcas a una banda criminal.\nDebes abandonar tu sindicato primero con `/banda salir`.",
                    color=discord.Color.red(),
                ),
                ephemeral=True,
            )
            return

        # 2. Check desertion cooldown
        existing = await self.bot.db.fetch(
            "SELECT rank, cooldown_until FROM police_officers WHERE guild_id = ? AND user_id = ?",
            str(gid), str(uid)
        )
        if existing:
            rank, cd = existing[0], existing[1]
            if cd and cd > now_ms:
                rem_ts = int(cd / 1000)
                await interaction.response.send_message(
                    embed=discord.Embed(
                        title="⏳ Sanción Disciplinaria Activa",
                        description=f"Tienes un veto disciplinario por deserción criminal activa hasta <t:{rem_ts}:R> (<t:{rem_ts}:f>).",
                        color=discord.Color.orange(),
                    ),
                    ephemeral=True,
                )
                return

            if rank != "Desertor" and await self.is_user_police(gid, uid):
                await interaction.response.send_message(
                    embed=discord.Embed(
                        title="👮 Ya eres Policía",
                        description=f"Ya eres un oficial de policía en servicio activo con el rango de **{rank}**.",
                        color=discord.Color.blue(),
                    ),
                    ephemeral=True,
                )
                return

            # Re-enlist
            await self.bot.db.execute(
                """UPDATE police_officers
                   SET rank = 'Cadete de Policía', joined_at = ?, cooldown_until = 0
                   WHERE guild_id = ? AND user_id = ?""",
                now_ms, str(gid), str(uid)
            )
        else:
            await self.bot.db.execute(
                """INSERT INTO police_officers (guild_id, user_id, rank, joined_at, intercepts_won, total_fines_collected, cooldown_until)
                   VALUES (?, ?, 'Cadete de Policía', ?, 0, 0, 0)""",
                str(gid), str(uid), now_ms
            )

        embed = discord.Embed(
            title="👮‍♂️ ¡Bienvenido al Cuerpo de Policía de Nexo!",
            description=(
                "Has jurado servir y proteger el orden en el servidor.\n\n"
                "▸ **Rango Asignado:** `Cadete de Policía`\n"
                "▸ **Placa:** Activa\n\n"
                "⚠️ **REGLAMENTO DISCIPLINARIO ESTRICTO:**\n"
                "• Tienes prohibido participar en asaltos o afiliarte a bandas criminales.\n"
                "• Podrás responder a despachos de código rojo en asaltos de Nivel 6+ para interceptar bandas y cobrar el 50% de las multas.\n"
                "• Si decides desertar para volver al crimen, se te impondrá un **COOLDOWN DE 3 DÍAS** antes de poder reingresar."
            ),
            color=discord.Color.blue(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 2. /policia estado
    # -------------------------------------------------------------------------
    @policia_group.command(name="estado", description="Consulta tu placa policial, rango, arrestos y recompensas")
    async def estado(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id
        now_ms = int(time.time() * 1000)

        row = await self.bot.db.fetch(
            "SELECT rank, joined_at, intercepts_won, total_fines_collected, cooldown_until FROM police_officers WHERE guild_id = ? AND user_id = ?",
            str(gid), str(uid)
        )
        if not row or (row[4] and row[4] > now_ms) or row[0] == "Desertor":
            cd_msg = ""
            if row and row[4] and row[4] > now_ms:
                cd_msg = f"\n\n⏳ Tienes un veto disciplinario por deserción activa hasta <t:{int(row[4]/1000)}:R>."
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="👮 Sin Placa Policial",
                    description=f"No formas parte del Cuerpo de Policía de Nexo actualmente.{cd_msg}\nPuedes solicitar ingreso con `/policia alistarse`.",
                    color=discord.Color.dark_grey(),
                ),
                ephemeral=True,
            )
            return

        rank, joined_at, intercepts, fines = row[0], row[1], row[2], row[3]
        rank_info = get_rank_for_intercepts(intercepts)

        embed = discord.Embed(
            title=f"{rank_info['badge']} Expediente Policial · {interaction.user.display_name}",
            color=discord.Color.blue(),
        )
        embed.set_thumbnail(url=interaction.user.display_avatar.url)
        embed.add_field(name="Rango Actual", value=f"**{rank}**", inline=True)
        embed.add_field(name="Bonus de Paga", value=f"+{int(rank_info['bonusPay']*100)}%", inline=True)
        embed.add_field(name="Fecha de Ingreso", value=f"<t:{int(joined_at/1000)}:D>", inline=True)
        embed.add_field(name="Intercepciones Exitosas", value=f"🛡️ **{intercepts}** golpes frustrados", inline=True)
        embed.add_field(name="Multas Recaudadas", value=n(fines), inline=True)
        embed.set_footer(text="Tu unidad responderá automáticamente en asaltos de Nivel 6 o superior.")

        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 3. /policia desertar
    # -------------------------------------------------------------------------
    @policia_group.command(name="desertar", description="Abandona el cuerpo policial para pasarte al bando criminal (Cooldown 3 días)")
    async def desertar(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        is_officer = await self.is_user_police(gid, uid)
        if not is_officer:
            await interaction.response.send_message(
                embed=discord.Embed(title="❌ No eres Policía", description="No eres un oficial de policía en servicio activo.", color=discord.Color.red()),
                ephemeral=True,
            )
            return

        view = DesertConfirmView(self, gid, uid)
        embed = discord.Embed(
            title="⚠️ AVISO DEL ALTO MANDO POLICIAL",
            description=(
                "¿Estás completamente seguro de que deseas abandonar el Cuerpo de Policía de Nexo?\n\n"
                "Si renuncias a tu placa:\n"
                "• Podrás volver a participar en asaltos armados y afiliarte a bandas criminales.\n"
                "• **Se te aplicará un COOLDOWN OBLIGATORIO DE 3 DÍAS** en el que no podrás volver a alistarte en la policía."
            ),
            color=discord.Color.orange(),
        )
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    # -------------------------------------------------------------------------
    # 4. /policia ranking
    # -------------------------------------------------------------------------
    @policia_group.command(name="ranking", description="Cuadro de honor de los oficiales más condecorados de la comisaría")
    async def ranking(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        now_ms = int(time.time() * 1000)

        rows = await self.bot.db.fetch_all(
            """SELECT user_id, rank, intercepts_won, total_fines_collected
               FROM police_officers
               WHERE guild_id = ? AND cooldown_until <= ? AND rank != 'Desertor'
               ORDER BY intercepts_won DESC, total_fines_collected DESC
               LIMIT 10""",
            str(gid), now_ms
        )

        if not rows:
            await interaction.response.send_message(
                embed=discord.Embed(title="🚔 Cuadro de Honor Policial", description="Aún no hay oficiales de policía registrados en la comisaría. ¡Aliste con `/policia alistarse`!", color=discord.Color.blue())
            )
            return

        medals = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
        lines = []
        for idx, r in enumerate(rows):
            medal = medals[idx] if idx < len(medals) else f"**{idx+1}.**"
            lines.append(
                f"{medal} <@{r[0]}> — **{r[1]}**\n"
                f"   └ 🛡️ {r[2]} golpes frustrados · 💰 Multas: `{r[3]:,} 🪙`"
            )

        embed = discord.Embed(
            title="🚔 Cuadro de Honor del Cuerpo de Policía",
            description="\n\n".join(lines),
            color=discord.Color.blue(),
        )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 5. /policia info
    # -------------------------------------------------------------------------
    @policia_group.command(name="info", description="Reglamento, despacho de intercepciones y escala de rangos policiales")
    async def info(self, interaction: discord.Interaction) -> None:
        rank_lines = [
            f"▸ {r['badge']} **{r['rank']}** (A partir de {r['minIntercepts']} intercepciones) — `+{int(r['bonusPay']*100)}%` de paga"
            for r in POLICE_RANKS
        ]

        embed = discord.Embed(
            title="🚓 Guía Oficial del Cuerpo de Policía de Nexo",
            description=(
                "El Cuerpo de Policía defiende las reservas estatales, las bóvedas bancarias y el orden público frente a las bandas criminales.\n\n"
                "**🛡️ Deberes y Restricciones:**\n"
                "• Los policías **no pueden unirse a bandas ni planificar asaltos**.\n"
                "• Si intentas unirte a un asalto o banda, recibirás una advertencia para desertar.\n"
                "• Al desertar, se aplica un **cooldown obligatorio de 3 días** antes de poder volver a ingresar.\n\n"
                "**🚨 Intervención en Golpes de Alto Nivel:**\n"
                "• En asaltos de **Nivel 6 a 10**, durante la alarma sonará un despacho de radio policial en el chat.\n"
                "• Los oficiales desplegados reducen las probabilidades de huida de la banda criminal.\n"
                "• Si la banda es arrestada, los policías se reparten el **50% de las multas recaudadas** como bonificación estatal.\n\n"
                "**🎖️ Escala de Rangos:**\n" + "\n".join(rank_lines)
            ),
            color=discord.Color.blue(),
        )
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Policia(bot))
