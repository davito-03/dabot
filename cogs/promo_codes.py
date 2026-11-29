"""
cogs/promo_codes.py - Sistema de Códigos Promocionales y Recompensas para Dabot.
Permite al staff crear códigos canjeables por dinero, XP, roles o cartas, con límites de uso y caducidad.
"""

from __future__ import annotations

import logging
import time
from typing import Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy_db import EconomyDB

logger = logging.getLogger("Dabot.PromoCodes")

COLOR_PRIMARY = 0x5865F2
COLOR_SUCCESS = 0x57F287
COLOR_DANGER = 0xED4245
COLOR_WARN = 0xFEE75C
COLOR_GOLD = 0xF1C40F


def fmt_num(amount: int) -> str:
    return f"{amount:,}".replace(",", ".") + " 🪙"


class PromoCodes(commands.Cog):
    """Cog para gestión y canje de códigos promocionales en el servidor."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.eco = EconomyDB(bot.db)

    async def cog_load(self):
        await self._ensure_tables()

    @commands.Cog.listener()
    async def on_ready(self):
        await self._ensure_tables()
        logger.info("PromoCodes cog cargado y tablas aseguradas.")

    async def _ensure_tables(self):
        await self.bot.db.execute("""
            CREATE TABLE IF NOT EXISTS promo_codes (
                code TEXT NOT NULL,
                guild_id TEXT NOT NULL,
                reward_type TEXT NOT NULL,
                reward_value TEXT NOT NULL,
                max_uses INTEGER DEFAULT 1,
                current_uses INTEGER DEFAULT 0,
                expires_at REAL,
                created_by INTEGER,
                created_at REAL NOT NULL,
                PRIMARY KEY (code, guild_id)
            )
        """)
        await self.bot.db.execute("""
            CREATE TABLE IF NOT EXISTS promo_redemptions (
                code TEXT NOT NULL,
                guild_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                redeemed_at REAL NOT NULL,
                PRIMARY KEY (code, guild_id, user_id)
            )
        """)

    # ══════════════════════════════════════════════════════════════════
    #  Grupo de Comandos Slash: /codigo
    # ══════════════════════════════════════════════════════════════════

    codigo_group = app_commands.Group(
        name="codigo",
        description="Sistema de códigos promocionales y recompensas."
    )

    @codigo_group.command(name="canjear", description="Canjea un código promocional por una recompensa.")
    @app_commands.describe(codigo="El código promocional que deseas canjear")
    async def canjear(self, interaction: discord.Interaction, codigo: str):
        if not interaction.guild:
            await interaction.response.send_message("❌ Este comando solo puede usarse en un servidor.", ephemeral=True)
            return

        await self._ensure_tables()
        code_clean = codigo.strip().upper()
        gid = str(interaction.guild.id)
        uid = interaction.user.id
        now = time.time()

        # 1. Buscar código
        row = await self.bot.db.fetch(
            "SELECT reward_type, reward_value, max_uses, current_uses, expires_at FROM promo_codes WHERE code = ? AND guild_id = ?",
            code_clean, gid
        )

        if not row:
            await interaction.response.send_message("❌ El código promocional introducido no existe o no pertenece a este servidor.", ephemeral=True)
            return

        reward_type, reward_value, max_uses, current_uses, expires_at = row

        # 2. Comprobar caducidad
        if expires_at and now > expires_at:
            await interaction.response.send_message("⌛ Este código promocional ha caducado.", ephemeral=True)
            return

        # 3. Comprobar límite de usos
        if max_uses > 0 and current_uses >= max_uses:
            await interaction.response.send_message("❌ Este código ha alcanzado el límite máximo de canjes disponibles.", ephemeral=True)
            return

        # 4. Comprobar si el usuario ya lo canjeó
        claimed = await self.bot.db.fetch(
            "SELECT 1 FROM promo_redemptions WHERE code = ? AND guild_id = ? AND user_id = ?",
            code_clean, gid, uid
        )
        if claimed:
            await interaction.response.send_message("❌ Ya has canjeado este código promocional anteriormente.", ephemeral=True)
            return

        # 5. Aplicar recompensa
        recompensa_desc = ""
        try:
            if reward_type == "dinero":
                cantidad = int(reward_value)
                await self.eco.modify_balance(gid, uid, cash_delta=cantidad, source="promo_code")
                recompensa_desc = f"💰 **{fmt_num(cantidad)}** añadidos a tu cartera."

            elif reward_type == "xp":
                xp_ganada = int(reward_value)
                lvl_row = await self.bot.db.fetch(
                    "SELECT xp, weekly_xp, level FROM guild_levels WHERE user_id = ? AND guild_id = ?",
                    uid, interaction.guild.id
                )
                if lvl_row:
                    await self.bot.db.execute(
                        "UPDATE guild_levels SET xp = xp + ?, weekly_xp = weekly_xp + ? WHERE user_id = ? AND guild_id = ?",
                        xp_ganada, xp_ganada, uid, interaction.guild.id
                    )
                else:
                    await self.bot.db.execute(
                        "INSERT INTO guild_levels (user_id, guild_id, xp, weekly_xp, level) VALUES (?, ?, ?, ?, 1)",
                        uid, interaction.guild.id, xp_ganada, xp_ganada
                    )
                recompensa_desc = f"⭐ **{xp_ganada:,} XP** otorgados para tu nivel."

            elif reward_type == "rol":
                role_id = int(reward_value)
                role = interaction.guild.get_role(role_id)
                if not role:
                    await interaction.response.send_message("❌ El rol asociado a este código ya no existe en el servidor.", ephemeral=True)
                    return
                member = interaction.guild.get_member(uid) or interaction.user
                await member.add_roles(role, reason=f"Canje de código promocional {code_clean}")
                recompensa_desc = f"🎭 Rol exclusivo otorgado: {role.mention}"

            elif reward_type == "carta":
                card_id = reward_value
                card_row = await self.bot.db.fetch(
                    "SELECT quantity FROM user_cards WHERE guild_id = ? AND user_id = ? AND card_id = ?",
                    gid, uid, card_id
                )
                if card_row:
                    await self.bot.db.execute(
                        "UPDATE user_cards SET quantity = quantity + 1 WHERE guild_id = ? AND user_id = ? AND card_id = ?",
                        gid, uid, card_id
                    )
                else:
                    await self.bot.db.execute(
                        "INSERT INTO user_cards (guild_id, user_id, card_id, quantity, obtained_at) VALUES (?, ?, ?, 1, ?)",
                        gid, uid, card_id, int(now)
                    )
                recompensa_desc = f"🃏 Carta coleccionable recibida: **{card_id}**"

            else:
                await interaction.response.send_message("❌ Tipo de recompensa desconocido.", ephemeral=True)
                return

        except Exception as e:
            logger.error(f"Error otorgando recompensa de código {code_clean}: {e}")
            await interaction.response.send_message(f"❌ Error al entregar la recompensa: {e}", ephemeral=True)
            return

        # 6. Registrar canje e incrementar usos
        await self.bot.db.execute(
            "INSERT INTO promo_redemptions (code, guild_id, user_id, redeemed_at) VALUES (?, ?, ?, ?)",
            code_clean, gid, uid, now
        )
        await self.bot.db.execute(
            "UPDATE promo_codes SET current_uses = current_uses + 1 WHERE code = ? AND guild_id = ?",
            code_clean, gid
        )

        embed = discord.Embed(
            title="🎉 ¡CÓDIGO CANJEADO CON ÉXITO!",
            description=(
                f"¡Felicidades {interaction.user.mention}!\n\n"
                f"Has canjeado el código **`{code_clean}`**.\n\n"
                f"🎁 **Recompensa:**\n{recompensa_desc}"
            ),
            color=COLOR_SUCCESS,
        )
        embed.set_thumbnail(url=interaction.user.display_avatar.url)
        embed.set_footer(text="¡Disfruta de tu recompensa en Dabot!")
        await interaction.response.send_message(embed=embed)

    @codigo_group.command(name="crear", description="Crea un nuevo código promocional (Solo Staff).")
    @app_commands.describe(
        codigo="Palabra clave del código (ej: BIENVENIDO2026)",
        tipo="Tipo de premio: dinero, xp, rol o carta",
        valor="Cantidad de dinero/XP, ID o mención de rol, o ID de carta",
        usos_max="Número máximo de canjes en el servidor (0 = ilimitado, defecto 1)",
        duracion_dias="Días de validez del código antes de expirar (opcional)"
    )
    @app_commands.default_permissions(administrator=True)
    async def crear(
        self,
        interaction: discord.Interaction,
        codigo: str,
        tipo: Literal["dinero", "xp", "rol", "carta"],
        valor: str,
        usos_max: int = 1,
        duracion_dias: Optional[int] = None,
    ):
        if not interaction.guild:
            await interaction.response.send_message("❌ Este comando solo puede usarse en un servidor.", ephemeral=True)
            return

        await self._ensure_tables()
        code_clean = codigo.strip().upper()
        gid = str(interaction.guild.id)
        now = time.time()
        expires_at = (now + (duracion_dias * 86400)) if duracion_dias and duracion_dias > 0 else None

        # Validaciones de valor
        clean_val = valor.strip()
        if tipo in ("dinero", "xp"):
            if not clean_val.isdigit() or int(clean_val) <= 0:
                await interaction.response.send_message("❌ El valor para dinero o XP debe ser un número entero positivo.", ephemeral=True)
                return
        elif tipo == "rol":
            role_id_clean = clean_val.replace("<@&", "").replace(">", "")
            if not role_id_clean.isdigit() or not interaction.guild.get_role(int(role_id_clean)):
                await interaction.response.send_message("❌ Rol no válido. Introduce el ID o la mención del rol.", ephemeral=True)
                return
            clean_val = role_id_clean

        # Guardar en base de datos
        await self.bot.db.execute(
            """INSERT OR REPLACE INTO promo_codes 
               (code, guild_id, reward_type, reward_value, max_uses, current_uses, expires_at, created_by, created_at)
               VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)""",
            code_clean, gid, tipo, clean_val, max(0, usos_max), expires_at, interaction.user.id, now
        )

        tipo_display = {
            "dinero": f"{fmt_num(int(clean_val))}",
            "xp": f"{int(clean_val):,} XP",
            "rol": f"<@&{clean_val}>",
            "carta": f"Carta `{clean_val}`"
        }.get(tipo, clean_val)

        embed = discord.Embed(
            title="✨ Código Promocional Creado",
            description=(
                f"El código promocional **`{code_clean}`** ha sido creado exitosamente.\n\n"
                f"🎁 **Recompensa:** {tipo_display} ({tipo.upper()})\n"
                f"👥 **Usos máximos:** {'Ilimitados' if usos_max == 0 else f'{usos_max} usuarios'}\n"
                f"⏳ **Caducidad:** {f'<t:{int(expires_at)}:R>' if expires_at else 'Sin fecha de caducidad'}\n"
                f"👤 **Creado por:** {interaction.user.mention}"
            ),
            color=COLOR_SUCCESS,
        )
        embed.set_footer(text="Los miembros pueden canjearlo usando /codigo canjear " + code_clean)
        await interaction.response.send_message(embed=embed)

    @codigo_group.command(name="lista", description="Lista los códigos promocionales activos del servidor (Solo Staff).")
    @app_commands.default_permissions(administrator=True)
    async def lista(self, interaction: discord.Interaction):
        if not interaction.guild:
            await interaction.response.send_message("❌ Comando disponible solo en un servidor.", ephemeral=True)
            return

        await self._ensure_tables()
        gid = str(interaction.guild.id)
        rows = await self.bot.db.fetch_all(
            "SELECT code, reward_type, reward_value, max_uses, current_uses, expires_at FROM promo_codes WHERE guild_id = ? ORDER BY created_at DESC",
            gid
        )

        if not rows:
            await interaction.response.send_message("ℹ️ No hay códigos promocionales creados en este servidor.", ephemeral=True)
            return

        embed = discord.Embed(
            title="🎁 Códigos Promocionales del Servidor",
            color=COLOR_PRIMARY,
        )

        for code, r_type, r_val, max_u, curr_u, exp in rows:
            limit_str = f"{curr_u}/{max_u}" if max_u > 0 else f"{curr_u}/∞"
            exp_str = f"<t:{int(exp)}:d>" if exp else "Permanente"
            val_str = f"<@&{r_val}>" if r_type == "rol" else (fmt_num(int(r_val)) if r_type == "dinero" else r_val)
            embed.add_field(
                name=f"🏷️ `{code}` ({r_type.upper()})",
                value=f"**Premio:** {val_str}\n**Usos:** {limit_str}\n**Expira:** {exp_str}",
                inline=True
            )

        await interaction.response.send_message(embed=embed, ephemeral=True)

    @codigo_group.command(name="borrar", description="Elimina un código promocional existente (Solo Staff).")
    @app_commands.describe(codigo="El código que deseas eliminar")
    @app_commands.default_permissions(administrator=True)
    async def borrar(self, interaction: discord.Interaction, codigo: str):
        if not interaction.guild:
            await interaction.response.send_message("❌ Comando disponible solo en un servidor.", ephemeral=True)
            return

        await self._ensure_tables()
        code_clean = codigo.strip().upper()
        gid = str(interaction.guild.id)

        existing = await self.bot.db.fetch(
            "SELECT 1 FROM promo_codes WHERE code = ? AND guild_id = ?",
            code_clean, gid
        )
        if not existing:
            await interaction.response.send_message("❌ El código especificado no existe.", ephemeral=True)
            return

        await self.bot.db.execute("DELETE FROM promo_codes WHERE code = ? AND guild_id = ?", code_clean, gid)
        await self.bot.db.execute("DELETE FROM promo_redemptions WHERE code = ? AND guild_id = ?", code_clean, gid)

        embed = discord.Embed(
            title="🗑️ Código Eliminado",
            description=f"El código promocional **`{code_clean}`** y sus registros de canje han sido eliminados correctamente.",
            color=COLOR_DANGER,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(PromoCodes(bot))
