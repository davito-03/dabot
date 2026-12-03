"""
cogs/crimen.py - Underworld Crime, Theft, Extortion, and Bank Cyberattacks.
Migrated from Nexo TypeScript source with full feature parity.
"""

from __future__ import annotations

import math
import random
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy_db import EconomyDB
from utils.economy.cog_guards import EconomyCogMixin

def n(amount: int | float, guild_id: Optional[int | str] = None) -> str:
    if guild_id is not None:
        try:
            from utils.economy.config import format_coin
            return format_coin(amount, guild_id=guild_id)
        except Exception:
            pass
    return f"🦞 **{int(amount):,}** langostitas"


CRIMES_LIST = [
    {"name": "vaciar la máquina de snacks", "min": 120, "max": 400},
    {"name": "piratear nitro de cartón", "min": 150, "max": 500},
    {"name": "vender emotes falsos", "min": 100, "max": 350},
    {"name": "estafar un giveaway", "min": 200, "max": 650},
    {"name": "colar un raid de 3 amigos", "min": 180, "max": 520},
    {"name": "clonar un canal de voz", "min": 160, "max": 480},
    {"name": "hackear el bot de música", "min": 220, "max": 700},
]

IMMUNE_USER_ID = "600041740124160011"


class Crimen(EconomyCogMixin, commands.Cog):
    """Cog para delitos menores, carterismo, ciberataques bancarios y extorsión."""

    economy_module_label = "crimen"

    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @property
    def economy_db(self) -> EconomyDB:
        if not hasattr(self.bot, "economy_db") or self.bot.economy_db is None:
            self.bot.economy_db = EconomyDB(self.bot.db)
        return self.bot.economy_db

    crimen_group = app_commands.Group(
        name="crimen",
        description="Actividades de pillería y minijuegos del servidor",
        guild_only=True,
    )

    async def _check_activity_drop(self, guild_id: int, user_id: int) -> Optional[dict]:
        """4.5% chance to find a collectible item during crime."""
        if random.random() * 100 < 4.5:
            items = [
                {"id": "col_figura_neko", "name": "Figura Neko Nendoroid", "emoji": "🐱"},
                {"id": "col_katana", "name": "Katana Decorativa", "emoji": "🗡️"},
                {"id": "col_ramen_oro", "name": "Tazón de Ramen Dorado", "emoji": "🍜"},
                {"id": "col_peluche", "name": "Peluche Gigante", "emoji": "🧸"},
            ]
            item = random.choice(items)
            await self.economy_db.give_item(guild_id, user_id, item["id"], 1)
            return item
        return None

    # -------------------------------------------------------------------------
    # 1. /crimen hacer
    # -------------------------------------------------------------------------
    @crimen_group.command(name="hacer", description="Comete un delito aleatorio contra el servidor (8 min de cooldown)")
    async def hacer(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        is_jailed, rem = await self.economy_db.check_jail(gid, uid)
        if is_jailed:
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="🚨 Estás en el Calabozo",
                    description=f"Cumples condena penitenciaria. Te restan **{int(rem)}s**.\nUsa `/eco usar item:cafe` para fugarte.",
                    color=discord.Color.red(),
                ),
                ephemeral=True,
            )
            return

        ready, rem_cd = await self.economy_db.check_cooldown(gid, uid, "crime", 480)
        if not ready:
            mins = math.ceil(rem_cd / 60)
            await interaction.response.send_message(
                embed=discord.Embed(title="👮 La policía patrulla la zona", description=f"Espera **{mins} minuto(s)** antes de volver a actuar.", color=discord.Color.orange()),
                ephemeral=True,
            )
            return

        await self.economy_db.set_cooldown(gid, uid, "crime", duration_seconds=480)
        crime = random.choice(CRIMES_LIST)
        is_immune = str(uid) == IMMUNE_USER_ID

        if random.random() * 100 < 42:
            # Éxito
            gain = random.randint(crime["min"], crime["max"])
            bal = await self.economy_db.modify_balance(gid, uid, cash_delta=gain, bank_delta=0, source="crime_success")
            drop = await self._check_activity_drop(gid, uid)

            embed = discord.Embed(
                title="🔫 Crimen Exitoso",
                description=f"Has logrado **{crime['name']}** sin levantar sospechas.",
                color=discord.Color.green(),
            )
            embed.add_field(name="Botín Obtenido", value=n(gain, gid), inline=True)
            embed.add_field(name="Cartera", value=n(bal["wallet"], gid), inline=True)
            if drop:
                embed.add_field(name="✨ ¡Coleccionable encontrado!", value=f"{drop['emoji']} **{drop['name']}**", inline=False)

            await interaction.response.send_message(embed=embed)
        else:
            # Fracaso
            fine = random.randint(80, 250)
            if not is_immune:
                await self.economy_db.modify_balance(gid, uid, cash_delta=-fine, bank_delta=0, source="crime_fine", allow_negative=False)

            insured = await self.economy_db.take_item(gid, uid, "seguro", 1)
            jail_mins = random.randint(2, 6)

            if not insured and not is_immune:
                await self.economy_db.apply_jail(gid, uid, jail_mins * 60)

            desc = f"Has sido interceptado intentando **{crime['name']}**.\n\n• **Multa Judicial:** {n(fine, gid)}"
            if is_immune:
                desc += "\n🛡️ *Tu rango te otorga inmunidad diplomática frente a la cárcel.*"
            elif insured:
                desc += "\n📋 *¡Tu Seguro Jurídico ha intervenido y evita tu encarcelamiento!*"
            else:
                desc += f"\n🚨 *Has sido enviado al calabozo durante **{jail_mins} minutos** (puedes salir con café).*"

            embed = discord.Embed(
                title="🚨 ¡Operación Frustrada!",
                description=desc,
                color=discord.Color.red(),
            )
            await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 2. /crimen buscar
    # -------------------------------------------------------------------------
    @crimen_group.command(name="buscar", description="Rebusca en los vertederos y callejones oscuros del servidor")
    async def buscar(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        is_jailed, rem = await self.economy_db.check_jail(gid, uid)
        if is_jailed:
            await interaction.response.send_message(embed=discord.Embed(title="🚨 Calabozo", description="Estás encarcelado.", color=discord.Color.red()), ephemeral=True)
            return

        ready, rem_cd = await self.economy_db.check_cooldown(gid, uid, "scavenge", 300)
        if not ready:
            mins = math.ceil(rem_cd / 60)
            await interaction.response.send_message(embed=discord.Embed(title="⏳ Espera", description=f"Los basureros están vacíos. Vuelve en **{mins} minuto(s)**.", color=discord.Color.orange()), ephemeral=True)
            return

        await self.economy_db.set_cooldown(gid, uid, "scavenge", duration_seconds=300)

        if random.random() * 100 < 55:
            gain = random.randint(20, 120)
            bal = await self.economy_db.modify_balance(gid, uid, cash_delta=gain, bank_delta=0, source="scavenge")
            embed = discord.Embed(
                title="🗑️ Hallazgo Callejero",
                description=f"Has encontrado {n(gain, gid)} entre cables viejos y latas oxidadas.\nCartera: {n(bal['wallet'], gid)}",
                color=discord.Color.green(),
            )
        else:
            embed = discord.Embed(
                title="🗑️ Nada que merezca la pena",
                description="Solo has sacado un calcetín húmedo y cáscaras de plátano.",
                color=discord.Color.dark_grey(),
            )
        await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 3. /crimen robar
    # -------------------------------------------------------------------------
    @crimen_group.command(name="robar", description="Intenta sustraer dinero de la cartera de otro usuario")
    @app_commands.describe(usuario="Víctima objetivo")
    async def robar(self, interaction: discord.Interaction, usuario: discord.Member) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        is_jailed, rem = await self.economy_db.check_jail(gid, uid)
        if is_jailed:
            await interaction.response.send_message(embed=discord.Embed(title="🚨 Calabozo", description="Los reclusos no pueden hurtar carteras.", color=discord.Color.red()), ephemeral=True)
            return

        if usuario.id == uid or usuario.bot:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Objetivo Inválido", description="Elige a otra persona válida.", color=discord.Color.red()), ephemeral=True)
            return

        ready, rem_cd = await self.economy_db.check_cooldown(gid, uid, "rob", 720)
        if not ready:
            mins = math.ceil(rem_cd / 60)
            await interaction.response.send_message(embed=discord.Embed(title="⏳ Espera", description=f"Debes aguardar **{mins} minuto(s)** para volver a robar.", color=discord.Color.orange()), ephemeral=True)
            return

        victim_bal = await self.economy_db.get_balance(gid, usuario.id)
        if victim_bal["wallet"] < 80:
            await interaction.response.send_message(
                embed=discord.Embed(title="💨 Bolsillos Vacíos", description="Ese usuario no lleva suficiente dinero en efectivo para que valga la pena el riesgo (mínimo 80 🪙).", color=discord.Color.orange()),
                ephemeral=True,
            )
            return

        await self.economy_db.set_cooldown(gid, uid, "rob", duration_seconds=720)

        # Target protection: Candado
        has_candado = await self.economy_db.take_item(gid, usuario.id, "candado", 1)
        if has_candado:
            embed = discord.Embed(
                title="🔒 Cartera Bloqueada",
                description=f"{usuario.mention} llevaba un **Candado de Seguridad**. Se ha roto en el intento y te has quedado con las manos vacías.",
                color=discord.Color.dark_grey(),
            )
            await interaction.response.send_message(embed=embed)
            return

        # Thief tool: Ganzua
        success_chance = 45.0
        used_ganzua = await self.economy_db.take_item(gid, uid, "ganzua", 1)
        if used_ganzua:
            success_chance += 18.0

        if random.random() * 100 < success_chance:
            # Robo con éxito
            pct = random.randint(12, 35) / 100.0
            steal = max(20, int(victim_bal["wallet"] * pct))

            await self.economy_db.modify_balance(gid, usuario.id, cash_delta=-steal, bank_delta=0, source=f"robbed_by:{uid}", allow_negative=False)
            thief_bal = await self.economy_db.modify_balance(gid, uid, cash_delta=steal, bank_delta=0, source=f"rob_steal:{usuario.id}")
            drop = await self._check_activity_drop(gid, uid)

            embed = discord.Embed(
                title="🥷 Robo Impecable",
                description=f"Le has sacado sigilosamente {n(steal, gid)} de la cartera a {usuario.mention}.\nCartera actual: {n(thief_bal['wallet'], gid)}",
                color=discord.Color.green(),
            )
            if used_ganzua:
                embed.set_footer(text="Consumiste 1x Ganzúa de Maestro (+18% de éxito).")
            if drop:
                embed.add_field(name="✨ ¡Coleccionable encontrado!", value=f"{drop['emoji']} **{drop['name']}**", inline=False)

            await interaction.response.send_message(embed=embed)
        else:
            # Pillado
            thief_bal = await self.economy_db.get_balance(gid, uid)
            fine = max(40, int(thief_bal["wallet"] * 0.12))
            is_immune = str(uid) == IMMUNE_USER_ID

            if not is_immune:
                await self.economy_db.modify_balance(gid, uid, cash_delta=-fine, bank_delta=0, source="rob_failed_fine", allow_negative=False)

            insured = await self.economy_db.take_item(gid, uid, "seguro", 1)
            if not insured and not is_immune:
                await self.economy_db.apply_jail(gid, uid, 180)  # 3 min

            desc = f"Has sido sorprendido in fraganti intentando meter la mano en los bolsillos de {usuario.mention}.\n\n• **Multa:** {n(fine, gid)}"
            if insured:
                desc += "\n📋 *Tu seguro jurídico te salva de entrar en el calabozo.*"
            elif not is_immune:
                desc += "\n🚨 *Pasarás **3 minutos** en el calabozo.*"

            embed = discord.Embed(
                title="🚨 ¡Te Han Pillado!",
                description=desc,
                color=discord.Color.red(),
            )
            await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 4. /crimen hackear
    # -------------------------------------------------------------------------
    @crimen_group.command(name="hackear", description="Lanza un ciberataque contra la cuenta bancaria de otro usuario")
    @app_commands.describe(usuario="Víctima objetivo")
    async def hackear(self, interaction: discord.Interaction, usuario: discord.Member) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        is_jailed, rem = await self.economy_db.check_jail(gid, uid)
        if is_jailed:
            await interaction.response.send_message(embed=discord.Embed(title="🚨 Calabozo", description="En el calabozo no hay terminales con conexión a internet.", color=discord.Color.red()), ephemeral=True)
            return

        if usuario.id == uid or usuario.bot:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Objetivo Inválido", description="No puedes hackear a ti mismo ni a un bot.", color=discord.Color.red()), ephemeral=True)
            return

        ready, rem_cd = await self.economy_db.check_cooldown(gid, uid, "hack", 900)
        if not ready:
            mins = math.ceil(rem_cd / 60)
            await interaction.response.send_message(embed=discord.Embed(title="⏳ Enfriamiento de Servidores", description=f"Tus proxys están sobrecalentados. Espera **{mins} minuto(s)**.", color=discord.Color.orange()), ephemeral=True)
            return

        victim_bal = await self.economy_db.get_balance(gid, usuario.id)
        pool = victim_bal["bank"] + int(victim_bal["wallet"] * 0.3)
        if pool < 150:
            await interaction.response.send_message(
                embed=discord.Embed(title="🛡️ Cuenta Vacía", description="El saldo de este usuario no justifica el consumo de ancho de banda (mínimo 150 🪙 en total).", color=discord.Color.orange()),
                ephemeral=True,
            )
            return

        await self.economy_db.set_cooldown(gid, uid, "hack", duration_seconds=900)

        # Target protection: VPN
        has_vpn = await self.economy_db.take_item(gid, usuario.id, "vpn", 1)
        if has_vpn:
            embed = discord.Embed(
                title="🛡️ Conexión Encriptada por VPN",
                description=f"{usuario.mention} tenía una **VPN Encriptada**. Los paquetes de ataque han sido repelidos hacia tus propios servidores.",
                color=discord.Color.blue(),
            )
            await interaction.response.send_message(embed=embed)
            return

        # Hacker tools and career perks
        success_chance = 32.0
        used_kit = await self.economy_db.take_item(gid, uid, "kit", 1)
        if used_kit:
            success_chance += 18.0

        job_rec = await self.economy_db.get_user_job(gid, uid)
        if job_rec and job_rec["job_id"] == "programador":
            success_chance += 10.0

        if random.random() * 100 < success_chance:
            # Hack exitoso
            pct = random.randint(15, 40) / 100.0
            steal = max(50, int(victim_bal["bank"] * pct))

            await self.economy_db.modify_balance(gid, usuario.id, cash_delta=0, bank_delta=-steal, source=f"hacked_by:{uid}", allow_negative=False)
            hacker_bal = await self.economy_db.modify_balance(gid, uid, cash_delta=steal, bank_delta=0, source=f"hack_steal:{usuario.id}")
            drop = await self._check_activity_drop(gid, uid)

            embed = discord.Embed(
                title="💻 Brecha de Seguridad Cibernética",
                description=f"Has vulnerado el cortafuegos de {usuario.mention} y drenado {n(steal, gid)} directamente a tu cartera.\nCartera: {n(hacker_bal['wallet'], gid)}",
                color=discord.Color.green(),
            )
            if used_kit:
                embed.set_footer(text="Consumiste 1x Kit Hacker Avanzado (+18% de éxito).")
            if drop:
                embed.add_field(name="✨ ¡Coleccionable encontrado!", value=f"{drop['emoji']} **{drop['name']}**", inline=False)

            await interaction.response.send_message(embed=embed)
        else:
            # Rastreado por el sistema bancario
            thief_bal = await self.economy_db.get_balance(gid, uid)
            fine = max(80, int(thief_bal["wallet"] * 0.18))
            is_immune = str(uid) == IMMUNE_USER_ID

            if not is_immune:
                await self.economy_db.modify_balance(gid, uid, cash_delta=-fine, bank_delta=0, source="hack_failed_fine", allow_negative=False)

            insured = await self.economy_db.take_item(gid, uid, "seguro", 1)
            if not insured and not is_immune:
                await self.economy_db.apply_jail(gid, uid, 300)  # 5 min

            desc = f"El cortafuegos bancario ha triangulado tu IP fija.\n\n• **Sanción Judicial:** {n(fine, gid)}"
            if insured:
                desc += "\n📋 *Tus abogados evitaron tu ingreso al calabozo gracias al Seguro.*"
            elif not is_immune:
                desc += "\n🚨 *Sentenciado a **5 minutos** de calabozo.*"

            embed = discord.Embed(
                title="🚨 ¡Traceback Completo!",
                description=desc,
                color=discord.Color.red(),
            )
            await interaction.response.send_message(embed=embed)

    # -------------------------------------------------------------------------
    # 5. /crimen extorsionar
    # -------------------------------------------------------------------------
    @crimen_group.command(name="extorsionar", description="Presiona a un rival del servidor para exigirle monedas de rescate")
    @app_commands.describe(usuario="Rival objetivo")
    async def extorsionar(self, interaction: discord.Interaction, usuario: discord.Member) -> None:
        gid = interaction.guild_id
        uid = interaction.user.id

        is_jailed, rem = await self.economy_db.check_jail(gid, uid)
        if is_jailed:
            await interaction.response.send_message(embed=discord.Embed(title="🚨 Calabozo", description="Estás en el calabozo.", color=discord.Color.red()), ephemeral=True)
            return

        if usuario.id == uid or usuario.bot:
            await interaction.response.send_message(embed=discord.Embed(title="❌ Error", description="Elige a otro miembro del servidor.", color=discord.Color.red()), ephemeral=True)
            return

        ready, rem_cd = await self.economy_db.check_cooldown(gid, uid, "extort", 900)
        if not ready:
            mins = math.ceil(rem_cd / 60)
            await interaction.response.send_message(embed=discord.Embed(title="⏳ Espera", description=f"Vuelve a intentarlo en **{mins} minuto(s)**.", color=discord.Color.orange()), ephemeral=True)
            return

        victim_bal = await self.economy_db.get_balance(gid, usuario.id)
        if victim_bal["bank"] < 200:
            await interaction.response.send_message(embed=discord.Embed(title="💨 Sin fondos", description="Ese usuario no tiene suficientes fondos bancarios (mínimo 200 🪙).", color=discord.Color.orange()), ephemeral=True)
            return

        await self.economy_db.set_cooldown(gid, uid, "extort", duration_seconds=900)

        if random.random() * 100 < 28:
            pct = random.randint(8, 18) / 100.0
            steal = max(40, int(victim_bal["bank"] * pct))

            await self.economy_db.modify_balance(gid, usuario.id, cash_delta=0, bank_delta=-steal, source=f"extorted_by:{uid}", allow_negative=False)
            my_bal = await self.economy_db.modify_balance(gid, uid, cash_delta=steal, bank_delta=0, source=f"extort_gain:{usuario.id}")

            embed = discord.Embed(
                title="🕶️ Chantaje Exitoso",
                description=f"{usuario.mention} ha cedido a la presión y transferido {n(steal, gid)} para evitar filtraciones.\nCartera: {n(my_bal['wallet'], gid)}",
                color=discord.Color.green(),
            )
            await interaction.response.send_message(embed=embed)
        else:
            fine = random.randint(60, 200)
            is_immune = str(uid) == IMMUNE_USER_ID
            if not is_immune:
                await self.economy_db.modify_balance(gid, uid, cash_delta=-fine, bank_delta=0, source="extort_fine", allow_negative=False)

            embed = discord.Embed(
                title="⚖️ Denuncia Penal",
                description=f"{usuario.mention} no se ha dejado intimidar y ha presentado una querella ante las autoridades.\nMulta impuesta: {n(fine, gid)}",
                color=discord.Color.red(),
            )
            await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Crimen(bot))
