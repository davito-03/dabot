"""
cogs/logros.py - Sistema de logros MMO de economía, minería, casino y comunidad.
Paridad completa con /opt/nexo/src/commands/economy/logros.ts y /opt/nexo/src/modules/economy/achievements.ts
"""

from __future__ import annotations

import time
import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy_db import EconomyDB
from utils.slash_roots import attach_subcommand, detach_subcommand

logger = logging.getLogger("Dabot.Logros")

COLOR_PRIMARY = 0x5865F2
COLOR_SUCCESS = 0x57F287


def fmt_num(amount: int) -> str:
    """Formatea números al estilo es-ES con separador de miles."""
    return f"{amount:,}".replace(",", ".") + " 🪙"


ACHIEVEMENT_DEFINITIONS = [
    {
        "id": "ahorrador_1",
        "name": "Primer Millón",
        "emoji": "🪙",
        "description": "Alcanza un balance total de 1.000.000 NexoCoins (cartera + banco).",
        "titleReward": "🪙 Millonario",
        "coinReward": 5000,
        "category": "riqueza",
    },
    {
        "id": "ahorrador_2",
        "name": "Magnate Financiero",
        "emoji": "💎",
        "description": "Alcanza un balance total de 100.000.000 NexoCoins.",
        "titleReward": "💎 Magnate",
        "coinReward": 50000,
        "category": "riqueza",
    },
    {
        "id": "ahorrador_3",
        "name": "Rey Midas",
        "emoji": "👑",
        "description": "Alcanza un balance total de 1.000.000.000 NexoCoins.",
        "titleReward": "👑 Billonario",
        "coinReward": 250000,
        "category": "riqueza",
    },
    {
        "id": "trabajador_incansable",
        "name": "Obrero del Mes",
        "emoji": "🔨",
        "description": "Mantén una racha diaria de /eco daily de al menos 7 días.",
        "titleReward": "🔨 Incansable",
        "coinReward": 10000,
        "category": "actividad",
    },
    {
        "id": "minero_iniciado",
        "name": "Fiebre Minera",
        "emoji": "⛏️",
        "description": "Mejora tu estación de criptominería hasta Nivel 5.",
        "titleReward": "⛏️ Minero",
        "coinReward": 5000,
        "category": "mineria",
    },
    {
        "id": "minero_maestro",
        "name": "Poder Cuántico",
        "emoji": "🔮",
        "description": "Mejora tu estación de criptominería hasta Nivel 15.",
        "titleReward": "🔮 Cuántico",
        "coinReward": 25000,
        "category": "mineria",
    },
    {
        "id": "minero_dios",
        "name": "Génesis Absoluto",
        "emoji": "♾️",
        "description": "Alcanza la cima absoluta: Nivel 30 de criptominería.",
        "titleReward": "♾️ Génesis",
        "coinReward": 100000,
        "category": "mineria",
    },
    {
        "id": "lobo_de_wallstreet",
        "name": "Inversor Audaz",
        "emoji": "📈",
        "description": "Posee más de 50.000 NexoCoins invertidos en el mercado de trading.",
        "titleReward": "📈 Trader Pro",
        "coinReward": 15000,
        "category": "riqueza",
    },
    {
        "id": "temerario",
        "name": "Superviviente del Gatillo",
        "emoji": "🎯",
        "description": "Sobrevive y cobra beneficios en la ruleta rusa contra la casa.",
        "titleReward": "🎯 Temerario",
        "coinReward": 15000,
        "category": "casino",
    },
    {
        "id": "pescador_legendario",
        "name": "Monstruo del Abismo",
        "emoji": "🎣",
        "description": "Captura un ejemplar legendario o mítico en pesca o caza.",
        "titleReward": "🎣 Pescador Mítico",
        "coinReward": 20000,
        "category": "actividad",
    },
    {
        "id": "guardian_contador",
        "name": "Héroe del Servidor",
        "emoji": "🛟",
        "description": "Salva el conteo del servidor o compra un salvavidas.",
        "titleReward": "🛟 Héroe de Nexo",
        "coinReward": 25000,
        "category": "comunidad",
    },
    {
        "id": "noctambulo_voz",
        "name": "Amo del Micrófono",
        "emoji": "🎙️",
        "description": "Consigue una racha de voz de al menos 3 días en llamadas de Nexo.",
        "titleReward": "🎙️ Locutor",
        "coinReward": 10000,
        "category": "actividad",
    },
]


class Logros(commands.Cog):
    """Cog para consultar logros conseguidos, progreso y reclamar títulos."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.eco = EconomyDB(bot.db)

    async def cog_load(self):
        attach_subcommand(self.bot, self, self.vitrina_slash, root_name="misiones")

    async def cog_unload(self):
        detach_subcommand(self.bot, "misiones", "vitrina")

    async def get_user_unlocked_achievements(
        self, guild_id: str | int, user_id: str | int
    ) -> dict[str, int]:
        """Devuelve un mapa de {achievement_id: unlocked_at} para el usuario."""
        rows = await self.bot.db.fetch_all(
            "SELECT achievement_id, unlocked_at FROM user_achievements WHERE guild_id = ? AND user_id = ?",
            str(guild_id),
            str(user_id),
        )
        return {r[0]: (r[1] or 0) for r in rows} if rows else {}

    async def grant_achievement(
        self, guild_id: str | int, user_id: str | int, achievement_id: str
    ) -> bool:
        """Otorga un logro, título asociado y recompensa en monedas de forma atómica."""
        gid, uid = str(guild_id), str(user_id)
        ach_def = next((a for a in ACHIEVEMENT_DEFINITIONS if a["id"] == achievement_id), None)
        if not ach_def:
            return False

        existing = await self.bot.db.fetch(
            "SELECT 1 FROM user_achievements WHERE guild_id = ? AND user_id = ? AND achievement_id = ?",
            gid,
            uid,
            achievement_id,
        )
        if existing:
            return False

        now_ms = int(time.time() * 1000)
        now_str = time.strftime("%Y-%m-%d %H:%M:%S")

        # 1. Registrar logro
        await self.bot.db.execute(
            """INSERT INTO user_achievements (guild_id, user_id, achievement_id, unlocked_at, earned_at)
               VALUES (?, ?, ?, ?, ?)""",
            gid,
            uid,
            achievement_id,
            now_ms,
            now_str,
        )

        # 2. Desbloquear título asociado
        title = ach_def.get("titleReward")
        if title:
            await self.bot.db.execute(
                """INSERT OR IGNORE INTO user_titles (guild_id, user_id, title_id, unlocked_at)
                   VALUES (?, ?, ?, ?)""",
                gid,
                uid,
                title,
                now_ms,
            )

        # 3. Otorgar recompensa de monedas
        coin_reward = ach_def.get("coinReward", 0)
        if coin_reward > 0:
            await self.eco.modify_balance(
                guild_id=gid,
                user_id=uid,
                cash_delta=coin_reward,
                source=f"achievement:{achievement_id}",
            )

        logger.info(f"Logro otorgado: {achievement_id} a {uid} en {gid}")
        return True

    async def check_user_achievements(
        self, guild_id: str | int, user_id: str | int, extra: Optional[dict] = None
    ) -> list[dict]:
        """Comprueba criterios automáticos y otorga logros pendientes."""
        gid, uid = str(guild_id), str(user_id)
        extra = extra or {}
        unlocked_now = []

        # Obtener balance y datos de economía
        eco_data = await self.eco.get_balance(gid, uid)
        total_balance = eco_data["wallet"] + eco_data["bank"]
        daily_streak = eco_data.get("daily_streak", 0)

        # Consultas de fuentes secundarias solo si son necesarias
        miner_tier = extra.get("miner_tier")
        if miner_tier is None:
            m_row = await self.bot.db.fetch(
                "SELECT rig_tier FROM crypto_miners WHERE guild_id = ? AND user_id = ?",
                gid,
                uid,
            )
            miner_tier = m_row[0] if m_row and m_row[0] is not None else 0

        trading_invested = extra.get("trading_invested")
        if trading_invested is None:
            t_row = await self.bot.db.fetch(
                "SELECT SUM(invested) FROM user_portfolio WHERE guild_id = ? AND user_id = ?",
                gid,
                uid,
            )
            trading_invested = t_row[0] if t_row and t_row[0] is not None else 0

        voice_streak = extra.get("voice_streak", 0)

        for ach in ACHIEVEMENT_DEFINITIONS:
            ach_id = ach["id"]
            condition_met = False

            if ach_id == "ahorrador_1" and total_balance >= 1_000_000:
                condition_met = True
            elif ach_id == "ahorrador_2" and total_balance >= 100_000_000:
                condition_met = True
            elif ach_id == "ahorrador_3" and total_balance >= 1_000_000_000:
                condition_met = True
            elif ach_id == "trabajador_incansable" and daily_streak >= 7:
                condition_met = True
            elif ach_id == "minero_iniciado" and miner_tier >= 5:
                condition_met = True
            elif ach_id == "minero_maestro" and miner_tier >= 15:
                condition_met = True
            elif ach_id == "minero_dios" and miner_tier >= 30:
                condition_met = True
            elif ach_id == "lobo_de_wallstreet" and trading_invested >= 50_000:
                condition_met = True
            elif ach_id == "temerario" and extra.get("action") == "rusa_survived":
                condition_met = True
            elif ach_id == "pescador_legendario" and extra.get("rarity") in ("legendario", "mitico"):
                condition_met = True
            elif ach_id == "guardian_contador" and extra.get("action") in ("saved_count", "bought_save"):
                condition_met = True
            elif ach_id == "noctambulo_voz" and voice_streak >= 3:
                condition_met = True

            if condition_met:
                granted = await self.grant_achievement(gid, uid, ach_id)
                if granted:
                    unlocked_now.append(ach)

        return unlocked_now

    async def _send_logros(self, target_ctx_or_int, usuario: Optional[discord.Member] = None):
        is_interaction = isinstance(target_ctx_or_int, discord.Interaction)
        guild = target_ctx_or_int.guild
        author = target_ctx_or_int.user if is_interaction else target_ctx_or_int.author

        async def _reply(content=None, *, embed=None, ephemeral=False):
            if is_interaction:
                if target_ctx_or_int.response.is_done():
                    await target_ctx_or_int.followup.send(content=content, embed=embed, ephemeral=ephemeral)
                else:
                    await target_ctx_or_int.response.send_message(content=content, embed=embed, ephemeral=ephemeral)
            else:
                await target_ctx_or_int.send(content=content, embed=embed)

        if not guild:
            await _reply("Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        target = usuario or author
        gid, uid = str(guild.id), str(target.id)

        # Verificar y conceder logros pendientes de forma automática
        await self.check_user_achievements(gid, uid)

        unlocked_map = await self.get_user_unlocked_achievements(gid, uid)
        total_count = len(ACHIEVEMENT_DEFINITIONS)
        unlocked_count = len(unlocked_map)
        pct = round((unlocked_count / total_count) * 100) if total_count > 0 else 0

        # Título activo
        eq_row = await self.bot.db.fetch(
            "SELECT equipped_title FROM user_title_equipped WHERE guild_id = ? AND user_id = ?",
            gid,
            uid,
        )
        equipped = eq_row[0] if eq_row and eq_row[0] else None

        embed = discord.Embed(
            title=f"🏆 Vitrina de Logros · {target.display_name}",
            color=COLOR_PRIMARY,
        )
        if target.display_avatar:
            embed.set_thumbnail(url=target.display_avatar.url)

        embed.description = (
            f"Progreso: **{unlocked_count}/{total_count}** ({pct}%)\n"
            f"Título activo: **{equipped or '*(Ninguno equipado - usa /titulos)*'}**\n\n"
            "Completa hazañas de economía, minería, casino y comunidad para ganar títulos y recompensas."
        )

        for ach in ACHIEVEMENT_DEFINITIONS:
            unlocked_at = unlocked_map.get(ach["id"])
            is_done = unlocked_at is not None
            status_emoji = "✅" if is_done else "🔒"
            date_str = f" · Desbloqueado <t:{unlocked_at // 1000}:R>" if unlocked_at else ""

            field_name = f"{status_emoji} {ach['emoji']} {ach['name']}{date_str}"
            field_val = (
                f"> *{ach['description']}*\n"
                f"> Título: `{ach['titleReward']}` · Premio: {fmt_num(ach['coinReward'])}"
            )
            embed.add_field(name=field_name, value=field_val, inline=False)

        await _reply(embed=embed)

    @commands.command(name="logros")
    async def logros(self, ctx: commands.Context, usuario: Optional[discord.Member] = None):
        """Muestra la vitrina de logros conseguidos y el progreso general."""
        await self._send_logros(ctx, usuario)

    @app_commands.command(
        name="vitrina",
        description="Consulta tus logros conseguidos y títulos cosméticos desbloqueados",
    )
    @app_commands.describe(usuario="Ver logros de otro miembro")
    async def vitrina_slash(self, interaction: discord.Interaction, usuario: Optional[discord.Member] = None):
        await self._send_logros(interaction, usuario)


async def setup(bot: commands.Bot):
    await bot.add_cog(Logros(bot))
