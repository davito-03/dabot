"""
cogs/cartas.py - Sistema de Colección de Cartas coleccionables, sobres gacha, álbum y trades P2P.
Paridad completa con /opt/nexo/src/commands/economy/cartas.ts y /opt/nexo/src/modules/economy/cards.ts
"""

from __future__ import annotations

import json
import random
import time
import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy_db import EconomyDB
from utils.economy.cog_guards import EconomyCogMixin

logger = logging.getLogger("Dabot.Cartas")

COLOR_PRIMARY = 0x5865F2
COLOR_SUCCESS = 0x57F287
COLOR_DANGER = 0xED4245
COLOR_INFO = 0x3498DB
CURRENCY_EMOJI = "🪙"

PACK_TYPES = [
    {"id": "basico", "name": "📦 Sobre Básico", "price": 1500, "cards": 3, "minRarity": "poco_comun"},
    {"id": "premium", "name": "🎁 Sobre Premium", "price": 5000, "cards": 5, "minRarity": "raro"},
    {"id": "legendario", "name": "💎 Sobre Legendario", "price": 15000, "cards": 5, "minRarity": "epico"},
    {"id": "mitico", "name": "👑 Sobre Mítico", "price": 50000, "cards": 7, "minRarity": "legendario"},
]

RARITY_INFO = {
    "comun": {"emoji": "⚪", "value": 50, "weight": 50},
    "poco_comun": {"emoji": "🟢", "value": 150, "weight": 25},
    "raro": {"emoji": "🔵", "value": 400, "weight": 14},
    "epico": {"emoji": "🟣", "value": 1000, "weight": 7},
    "legendario": {"emoji": "🟡", "value": 3000, "weight": 3},
    "mitico": {"emoji": "🔴", "value": 8000, "weight": 1},
}

RARITY_ORDER = ["comun", "poco_comun", "raro", "epico", "legendario", "mitico"]

# Catálogo completo de 80 cartas coleccionables de Nexo
CARDS = [
    # Nexo
    {"id": "nexo_1", "name": "Neko Novato", "emoji": "🐱", "rarity": "comun", "theme": "nexo", "description": "Un gatito recién llegado a la comunidad.", "value": 50},
    {"id": "nexo_2", "name": "Gatito Curioso", "emoji": "🐈", "rarity": "comun", "theme": "nexo", "description": "Siempre fisgando por los canales.", "value": 50},
    {"id": "nexo_3", "name": "Nexo Chat", "emoji": "💬", "rarity": "poco_comun", "theme": "nexo", "description": "El alma de las conversaciones.", "value": 150},
    {"id": "nexo_4", "name": "Neko Jugador", "emoji": "🎮", "rarity": "poco_comun", "theme": "nexo", "description": "Gatito adicto a los minijuegos.", "value": 150},
    {"id": "nexo_5", "name": "Nexo Helper", "emoji": "🤝", "rarity": "raro", "theme": "nexo", "description": "Siempre dispuesto a ayudar.", "value": 400},
    {"id": "nexo_6", "name": "Gatito Cósmico", "emoji": "🌌", "rarity": "raro", "theme": "nexo", "description": "Viene de las estrellas de Nexo.", "value": 400},
    {"id": "nexo_7", "name": "Nexo Creador", "emoji": "🎨", "rarity": "epico", "theme": "nexo", "description": "Diseña y crea contenido increíble.", "value": 1000},
    {"id": "nexo_8", "name": "Neko Mágico", "emoji": "✨", "rarity": "epico", "theme": "nexo", "description": "Otorga buena suerte en los pulls.", "value": 1000},
    {"id": "nexo_9", "name": "Nexo Admin", "emoji": "🔨", "rarity": "legendario", "theme": "nexo", "description": "Controla el flujo de la comunidad.", "value": 3000},
    {"id": "nexo_10", "name": "El Gran Nexo", "emoji": "👑", "rarity": "mitico", "theme": "nexo", "description": "La esencia pura del servidor.", "value": 8000},

    # Anime
    {"id": "ani_1", "name": "Espadachín Negro", "emoji": "⚔️", "rarity": "comun", "theme": "anime", "description": "Un guerrero solitario.", "value": 50},
    {"id": "ani_2", "name": "Ninja de la Hoja", "emoji": "🥷", "rarity": "comun", "theme": "anime", "description": "Sueña con ser el líder de su aldea.", "value": 50},
    {"id": "ani_3", "name": "Pirata de Goma", "emoji": "☠️", "rarity": "poco_comun", "theme": "anime", "description": "Busca el tesoro más grande.", "value": 150},
    {"id": "ani_4", "name": "Cazador de Demonios", "emoji": "👹", "rarity": "poco_comun", "theme": "anime", "description": "Usa técnicas de respiración.", "value": 150},
    {"id": "ani_5", "name": "Alquimista de Acero", "emoji": "⚕️", "rarity": "raro", "theme": "anime", "description": "Perdió un brazo buscando la verdad.", "value": 400},
    {"id": "ani_6", "name": "Saiyan Legendario", "emoji": "💥", "rarity": "raro", "theme": "anime", "description": "Su poder de pelea es inmenso.", "value": 400},
    {"id": "ani_7", "name": "Titán Colosal", "emoji": "🥩", "rarity": "epico", "theme": "anime", "description": "Destruye murallas de una patada.", "value": 1000},
    {"id": "ani_8", "name": "Stand del Tiempo", "emoji": "⏳", "rarity": "epico", "theme": "anime", "description": "Puede detener el tiempo unos segundos.", "value": 1000},
    {"id": "ani_9", "name": "Chica Mágica", "emoji": "🌟", "rarity": "legendario", "theme": "anime", "description": "Salva el mundo con esperanza.", "value": 3000},
    {"id": "ani_10", "name": "El Calvo con Capa", "emoji": "👊", "rarity": "mitico", "theme": "anime", "description": "Derrota a todos de un golpe.", "value": 8000},

    # Mitologia
    {"id": "mit_1", "name": "Sátiro", "emoji": "🐐", "rarity": "comun", "theme": "mitologia", "description": "Toca la flauta en los bosques.", "value": 50},
    {"id": "mit_2", "name": "Centauro", "emoji": "🏹", "rarity": "comun", "theme": "mitologia", "description": "Arquero veloz de las llanuras.", "value": 50},
    {"id": "mit_3", "name": "Minotauro", "emoji": "🐂", "rarity": "poco_comun", "theme": "mitologia", "description": "Guardián del laberinto.", "value": 150},
    {"id": "mit_4", "name": "Medusa", "emoji": "🐍", "rarity": "poco_comun", "theme": "mitologia", "description": "Petrifica con su mirada.", "value": 150},
    {"id": "mit_5", "name": "Valquiria", "emoji": "🕊️", "rarity": "raro", "theme": "mitologia", "description": "Lleva a los caídos al Valhalla.", "value": 400},
    {"id": "mit_6", "name": "Anubis", "emoji": "⚖️", "rarity": "raro", "theme": "mitologia", "description": "Dios de los muertos en Egipto.", "value": 400},
    {"id": "mit_7", "name": "Thor", "emoji": "🔨", "rarity": "epico", "theme": "mitologia", "description": "Dios del trueno y el relámpago.", "value": 1000},
    {"id": "mit_8", "name": "Atenea", "emoji": "🦉", "rarity": "epico", "theme": "mitologia", "description": "Diosa de la sabiduría y la guerra justa.", "value": 1000},
    {"id": "mit_9", "name": "Odín", "emoji": "👁️", "rarity": "legendario", "theme": "mitologia", "description": "El padre de todos.", "value": 3000},
    {"id": "mit_10", "name": "Zeus", "emoji": "⚡", "rarity": "mitico", "theme": "mitologia", "description": "Rey de los dioses del Olimpo.", "value": 8000},

    # Gaming
    {"id": "gam_1", "name": "Goomba", "emoji": "🍄", "rarity": "comun", "theme": "gaming", "description": "El primer enemigo de todos.", "value": 50},
    {"id": "gam_2", "name": "Creeper", "emoji": "🟩", "rarity": "comun", "theme": "gaming", "description": "Explota si te acercas.", "value": 50},
    {"id": "gam_3", "name": "Plomero Saltarín", "emoji": "🛠️", "rarity": "poco_comun", "theme": "gaming", "description": "Rescata princesas constantemente.", "value": 150},
    {"id": "gam_4", "name": "Erizo Veloz", "emoji": "🦔", "rarity": "poco_comun", "theme": "gaming", "description": "Colecciona anillos de oro.", "value": 150},
    {"id": "gam_5", "name": "Cazatesoros", "emoji": "🧭", "rarity": "raro", "theme": "gaming", "description": "Explora tumbas antiguas.", "value": 400},
    {"id": "gam_6", "name": "Cazador de Monstruos", "emoji": "🗡️", "rarity": "raro", "theme": "gaming", "description": "Forja armaduras con escamas gigantes.", "value": 400},
    {"id": "gam_7", "name": "Héroe del Tiempo", "emoji": "🛡️", "rarity": "epico", "theme": "gaming", "description": "Porta la espada maestra.", "value": 1000},
    {"id": "gam_8", "name": "Jefe Maestro", "emoji": "🦾", "rarity": "epico", "theme": "gaming", "description": "Super soldado de élite.", "value": 1000},
    {"id": "gam_9", "name": "Dios de la Guerra", "emoji": "🪓", "rarity": "legendario", "theme": "gaming", "description": "Exiliado, vengativo y letal.", "value": 3000},
    {"id": "gam_10", "name": "La Entidad", "emoji": "🕸️", "rarity": "mitico", "theme": "gaming", "description": "Controla el universo del juego.", "value": 8000},

    # Cosmos
    {"id": "cos_1", "name": "Meteorito", "emoji": "☄️", "rarity": "comun", "theme": "cosmos", "description": "Roca volando por el espacio.", "value": 50},
    {"id": "cos_2", "name": "Satélite", "emoji": "🛰️", "rarity": "comun", "theme": "cosmos", "description": "Orbita la tierra silenciosamente.", "value": 50},
    {"id": "cos_3", "name": "Luna", "emoji": "🌕", "rarity": "poco_comun", "theme": "cosmos", "description": "Nuestro satélite natural.", "value": 150},
    {"id": "cos_4", "name": "Planeta Rojo", "emoji": "🔴", "rarity": "poco_comun", "theme": "cosmos", "description": "Próximo destino de la humanidad.", "value": 150},
    {"id": "cos_5", "name": "Estrella Fugaz", "emoji": "🌠", "rarity": "raro", "theme": "cosmos", "description": "Pide un deseo rápido.", "value": 400},
    {"id": "cos_6", "name": "Gigante Gaseoso", "emoji": "🪐", "rarity": "raro", "theme": "cosmos", "description": "Tiene anillos impresionantes.", "value": 400},
    {"id": "cos_7", "name": "Supernova", "emoji": "💥", "rarity": "epico", "theme": "cosmos", "description": "La explosión más brillante.", "value": 1000},
    {"id": "cos_8", "name": "Pulsar", "emoji": "📡", "rarity": "epico", "theme": "cosmos", "description": "Estrella de neutrones rotando.", "value": 1000},
    {"id": "cos_9", "name": "Agujero Negro", "emoji": "🕳️", "rarity": "legendario", "theme": "cosmos", "description": "Nada escapa a su gravedad.", "value": 3000},
    {"id": "cos_10", "name": "El Multiverso", "emoji": "🌌", "rarity": "mitico", "theme": "cosmos", "description": "Todas las realidades posibles.", "value": 8000},

    # Dragones
    {"id": "dra_1", "name": "Cría de Dragón", "emoji": "🦎", "rarity": "comun", "theme": "dragones", "description": "Aún no sabe escupir fuego.", "value": 50},
    {"id": "dra_2", "name": "Dragón de Tierra", "emoji": "🪨", "rarity": "comun", "theme": "dragones", "description": "Fuerte pero no puede volar.", "value": 50},
    {"id": "dra_3", "name": "Dragón de Agua", "emoji": "💧", "rarity": "poco_comun", "theme": "dragones", "description": "Nada en las profundidades del océano.", "value": 150},
    {"id": "dra_4", "name": "Dragón de Viento", "emoji": "🌪️", "rarity": "poco_comun", "theme": "dragones", "description": "Vuela más rápido que un huracán.", "value": 150},
    {"id": "dra_5", "name": "Dragón de Fuego", "emoji": "🔥", "rarity": "raro", "theme": "dragones", "description": "Clásico dragón escupefuego.", "value": 400},
    {"id": "dra_6", "name": "Dragón de Hielo", "emoji": "❄️", "rarity": "raro", "theme": "dragones", "description": "Congela a sus enemigos al instante.", "value": 400},
    {"id": "dra_7", "name": "Dragón de Tormenta", "emoji": "🌩️", "rarity": "epico", "theme": "dragones", "description": "Atrae los rayos con sus alas.", "value": 1000},
    {"id": "dra_8", "name": "Dragón de Sombras", "emoji": "🌑", "rarity": "epico", "theme": "dragones", "description": "Se oculta en la oscuridad pura.", "value": 1000},
    {"id": "dra_9", "name": "Dragón Celestial", "emoji": "🌟", "rarity": "legendario", "theme": "dragones", "description": "Brilla como una constelación.", "value": 3000},
    {"id": "dra_10", "name": "Dragón Primordial", "emoji": "🐉", "rarity": "mitico", "theme": "dragones", "description": "El primero de su especie.", "value": 8000},

    # Criaturas
    {"id": "cri_1", "name": "Slime", "emoji": "💧", "rarity": "comun", "theme": "criaturas", "description": "Gelatina viviente inofensiva.", "value": 50},
    {"id": "cri_2", "name": "Duende", "emoji": "🧝‍♂️", "rarity": "comun", "theme": "criaturas", "description": "Travieso y roba objetos brillantes.", "value": 50},
    {"id": "cri_3", "name": "Trol de Cueva", "emoji": "🧌", "rarity": "poco_comun", "theme": "criaturas", "description": "Grande, lento y muy fuerte.", "value": 150},
    {"id": "cri_4", "name": "Hada del Bosque", "emoji": "🧚", "rarity": "poco_comun", "theme": "criaturas", "description": "Otorga pequeñas bendiciones mágicas.", "value": 150},
    {"id": "cri_5", "name": "Unicornio", "emoji": "🦄", "rarity": "raro", "theme": "criaturas", "description": "Caballo puro y mágico.", "value": 400},
    {"id": "cri_6", "name": "Gárgola", "emoji": "🦇", "rarity": "raro", "theme": "criaturas", "description": "Piedra de día, monstruo de noche.", "value": 400},
    {"id": "cri_7", "name": "Fénix", "emoji": "🦅", "rarity": "epico", "theme": "criaturas", "description": "Renace de sus propias cenizas.", "value": 1000},
    {"id": "cri_8", "name": "Quimera", "emoji": "🦁", "rarity": "epico", "theme": "criaturas", "description": "Mezcla aterradora de bestias.", "value": 1000},
    {"id": "cri_9", "name": "Kraken", "emoji": "🦑", "rarity": "legendario", "theme": "criaturas", "description": "Hunde navíos enteros.", "value": 3000},
    {"id": "cri_10", "name": "Leviatán", "emoji": "🐋", "rarity": "mitico", "theme": "criaturas", "description": "La bestia más grande del abismo.", "value": 8000},

    # Leyendas
    {"id": "ley_1", "name": "Escudero", "emoji": "🛡️", "rarity": "comun", "theme": "leyendas", "description": "Aprendiz con grandes sueños.", "value": 50},
    {"id": "ley_2", "name": "Bardo", "emoji": "🪕", "rarity": "comun", "theme": "leyendas", "description": "Canta historias de batallas pasadas.", "value": 50},
    {"id": "ley_3", "name": "Caballero Errante", "emoji": "🏇", "rarity": "poco_comun", "theme": "leyendas", "description": "Busca un propósito noble.", "value": 150},
    {"id": "ley_4", "name": "Arquero Silvano", "emoji": "🏹", "rarity": "poco_comun", "theme": "leyendas", "description": "Nunca falla un tiro.", "value": 150},
    {"id": "ley_5", "name": "Mago Ermitaño", "emoji": "🧙‍♂️", "rarity": "raro", "theme": "leyendas", "description": "Conoce secretos antiguos.", "value": 400},
    {"id": "ley_6", "name": "Paladín", "emoji": "⚔️", "rarity": "raro", "theme": "leyendas", "description": "Defensor de la luz y la justicia.", "value": 400},
    {"id": "ley_7", "name": "Señor Oscuro", "emoji": "🧛‍♂️", "rarity": "epico", "theme": "leyendas", "description": "Controla hordas de no-muertos.", "value": 1000},
    {"id": "ley_8", "name": "Rey Olvidado", "emoji": "👑", "rarity": "epico", "theme": "leyendas", "description": "Gobernó en la primera era.", "value": 1000},
    {"id": "ley_9", "name": "Héroe Legendario", "emoji": "🌟", "rarity": "legendario", "theme": "leyendas", "description": "Su nombre inspira valor a todos.", "value": 3000},
    {"id": "ley_10", "name": "El Elegido", "emoji": "✨", "rarity": "mitico", "theme": "leyendas", "description": "Aquel destinado a traer equilibrio.", "value": 8000},
]

CARD_MAP = {c["id"]: c for c in CARDS}


def get_card(card_id: str) -> Optional[dict]:
    return CARD_MAP.get(card_id)


def roll_rarity(min_rarity: Optional[str] = None) -> str:
    valid_rarities = RARITY_ORDER
    if min_rarity and min_rarity in RARITY_ORDER:
        idx = RARITY_ORDER.index(min_rarity)
        valid_rarities = RARITY_ORDER[idx:]

    weights = [RARITY_INFO[r]["weight"] for r in valid_rarities]
    return random.choices(valid_rarities, weights=weights, k=1)[0]


class CardTradeView(discord.ui.View):
    """Vista interactiva para aceptar o rechazar un intercambio P2P de cartas."""

    def __init__(self, cog: Cartas, trade_id: int, sender_id: int, receiver_id: int):
        super().__init__(timeout=900)
        self.cog = cog
        self.trade_id = trade_id
        self.sender_id = sender_id
        self.receiver_id = receiver_id

    @discord.ui.button(label="Aceptar", emoji="✅", style=discord.ButtonStyle.success)
    async def accept_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.receiver_id:
            await interaction.response.send_message(
                "Solo la persona a quien va dirigida la oferta puede aceptarla.", ephemeral=True
            )
            return

        success, err = await self.cog.process_trade_acceptance(self.trade_id)
        self.stop()
        for child in self.children:
            child.disabled = True

        if success:
            embed = discord.Embed(
                title="Intercambio Completado",
                description="El intercambio de cartas se ha realizado con éxito.",
                color=COLOR_SUCCESS,
            )
            await interaction.response.edit_message(embed=embed, view=self)
        else:
            embed = discord.Embed(
                title="Intercambio Fallido",
                description=err or "Una de las partes ya no tiene las cartas requeridas.",
                color=COLOR_DANGER,
            )
            await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Rechazar", emoji="❌", style=discord.ButtonStyle.danger)
    async def reject_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.receiver_id and interaction.user.id != self.sender_id:
            await interaction.response.send_message("No formas parte de este intercambio.", ephemeral=True)
            return

        await self.cog.bot.db.execute(
            "UPDATE card_trades SET status = 'rejected' WHERE id = ?", self.trade_id
        )
        self.stop()
        for child in self.children:
            child.disabled = True

        embed = discord.Embed(
            title="Intercambio Rechazado",
            description="El intercambio fue rechazado o cancelado.",
            color=COLOR_INFO,
        )
        await interaction.response.edit_message(embed=embed, view=self)


class Cartas(EconomyCogMixin, commands.Cog):
    """Cog para colección de cartas, apertura de sobres, álbum y mercado P2P."""

    economy_module_label = "cartas"

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.eco = EconomyDB(bot.db)

    async def get_user_cards(self, guild_id: str | int, user_id: str | int) -> list[tuple[dict, int]]:
        """Obtiene la lista de cartas poseídas por un usuario junto con su cantidad."""
        rows = await self.bot.db.fetch_all(
            "SELECT card_id, quantity FROM user_cards WHERE guild_id = ? AND user_id = ?",
            str(guild_id),
            str(user_id),
        )
        res = []
        for r in rows:
            c = get_card(r[0])
            if c:
                res.append((c, r[1]))
        return res

    async def process_trade_acceptance(self, trade_id: int) -> tuple[bool, str]:
        """Ejecuta de forma atómica el intercambio de cartas entre ambos usuarios."""
        row = await self.bot.db.fetch("SELECT * FROM card_trades WHERE id = ?", trade_id)
        if not row:
            return False, "El intercambio no existe."

        gid = str(row[1])
        sender_id = str(row[2])
        receiver_id = str(row[3])
        offered = json.loads(row[4])
        requested = json.loads(row[5])
        status = row[6]
        expires_at = row[9]

        if status != "pending":
            return False, f"El intercambio ya está {status}."

        now_ms = int(time.time() * 1000)
        if now_ms > expires_at:
            await self.bot.db.execute("UPDATE card_trades SET status = 'expired' WHERE id = ?", trade_id)
            return False, "El tiempo para aceptar este intercambio ha terminado."

        # Verificar que el remitente tenga las cartas ofrecidas
        for card_id, qty in offered.items():
            r = await self.bot.db.fetch(
                "SELECT quantity FROM user_cards WHERE guild_id = ? AND user_id = ? AND card_id = ?",
                gid, sender_id, card_id,
            )
            if not r or r[0] < qty:
                await self.bot.db.execute("UPDATE card_trades SET status = 'failed' WHERE id = ?", trade_id)
                return False, f"El remitente ya no tiene suficientes copias de `{card_id}`."

        # Verificar que el receptor tenga las cartas solicitadas
        for card_id, qty in requested.items():
            r = await self.bot.db.fetch(
                "SELECT quantity FROM user_cards WHERE guild_id = ? AND user_id = ? AND card_id = ?",
                gid, receiver_id, card_id,
            )
            if not r or r[0] < qty:
                await self.bot.db.execute("UPDATE card_trades SET status = 'failed' WHERE id = ?", trade_id)
                return False, f"El receptor ya no tiene suficientes copias de `{card_id}`."

        # Ejecutar transferencias: retirar de remitente y dar a receptor
        for card_id, qty in offered.items():
            await self.bot.db.execute(
                "UPDATE user_cards SET quantity = quantity - ? WHERE guild_id = ? AND user_id = ? AND card_id = ?",
                qty, gid, sender_id, card_id,
            )
            has = await self.bot.db.fetch(
                "SELECT quantity FROM user_cards WHERE guild_id = ? AND user_id = ? AND card_id = ?",
                gid, receiver_id, card_id,
            )
            if has:
                await self.bot.db.execute(
                    "UPDATE user_cards SET quantity = quantity + ? WHERE guild_id = ? AND user_id = ? AND card_id = ?",
                    qty, gid, receiver_id, card_id,
                )
            else:
                await self.bot.db.execute(
                    "INSERT INTO user_cards (guild_id, user_id, card_id, quantity, obtained_at) VALUES (?, ?, ?, ?, ?)",
                    gid, receiver_id, card_id, qty, now_ms,
                )

        # Retirar de receptor y dar a remitente
        for card_id, qty in requested.items():
            await self.bot.db.execute(
                "UPDATE user_cards SET quantity = quantity - ? WHERE guild_id = ? AND user_id = ? AND card_id = ?",
                qty, gid, receiver_id, card_id,
            )
            has = await self.bot.db.fetch(
                "SELECT quantity FROM user_cards WHERE guild_id = ? AND user_id = ? AND card_id = ?",
                gid, sender_id, card_id,
            )
            if has:
                await self.bot.db.execute(
                    "UPDATE user_cards SET quantity = quantity + ? WHERE guild_id = ? AND user_id = ? AND card_id = ?",
                    qty, gid, sender_id, card_id,
                )
            else:
                await self.bot.db.execute(
                    "INSERT INTO user_cards (guild_id, user_id, card_id, quantity, obtained_at) VALUES (?, ?, ?, ?, ?)",
                    gid, sender_id, card_id, qty, now_ms,
                )

        # Limpiar registros con cantidad 0
        await self.bot.db.execute("DELETE FROM user_cards WHERE quantity <= 0")
        await self.bot.db.execute("UPDATE card_trades SET status = 'accepted' WHERE id = ?", trade_id)

        return True, ""

    @commands.hybrid_group(
        name="cartas",
        description="Sistema de Colección de Cartas de Nexo",
    )
    async def cartas_group(self, ctx: commands.Context):
        """Comando base: muestra el álbum."""
        await self.album(ctx)

    @cartas_group.command(
        name="abrir",
        description="Abre un sobre de cartas gacha",
    )
    @app_commands.describe(sobre="El tipo de sobre que deseas abrir")
    @app_commands.choices(
        sobre=[
            app_commands.Choice(name="📦 Sobre Básico - 1.500 🪙", value="basico"),
            app_commands.Choice(name="🎁 Sobre Premium - 5.000 🪙", value="premium"),
            app_commands.Choice(name="💎 Sobre Legendario - 15.000 🪙", value="legendario"),
            app_commands.Choice(name="👑 Sobre Mítico - 50.000 🪙", value="mitico"),
        ]
    )
    async def abrir(self, ctx: commands.Context, sobre: str):
        """Compra y abre un sobre gacha de cartas coleccionables."""
        if not ctx.guild:
            await ctx.send("Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        pack = next((p for p in PACK_TYPES if p["id"] == sobre), None)
        if not pack:
            await ctx.send("Sobre no válido.", ephemeral=True)
            return

        gid, uid = str(ctx.guild.id), str(ctx.author.id)
        balance = await self.eco.get_balance(gid, uid)
        cost = pack["price"]

        if balance["wallet"] < cost:
            embed = discord.Embed(
                title="Fondos insuficientes",
                description=f"No tienes suficientes fondos. Necesitas **{cost:,} {CURRENCY_EMOJI}** y tienes **{balance['wallet']:,}**.".replace(",", "."),
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        # Deducir coste
        await self.eco.modify_balance(gid, uid, cash_delta=-cost, source="card_pack_purchase")

        # Tirada de cartas con garantía de rareza
        pulled_cards = []
        for i in range(pack["cards"]):
            is_guaranteed = (i == 0)
            target_rarity = roll_rarity(pack["minRarity"] if is_guaranteed else None)
            available = [c for c in CARDS if c["rarity"] == target_rarity]
            pulled_cards.append(random.choice(available))

        # Almacenar cartas en BD e identificar cuáles son nuevas
        now_ms = int(time.time() * 1000)
        existing_rows = await self.bot.db.fetch_all(
            "SELECT card_id FROM user_cards WHERE guild_id = ? AND user_id = ?", gid, uid
        )
        owned_set = {r[0] for r in existing_rows} if existing_rows else set()
        new_cards = []

        for card in pulled_cards:
            cid = card["id"]
            if cid not in owned_set:
                new_cards.append(cid)
                owned_set.add(cid)

            has = await self.bot.db.fetch(
                "SELECT quantity FROM user_cards WHERE guild_id = ? AND user_id = ? AND card_id = ?",
                gid, uid, cid,
            )
            if has:
                await self.bot.db.execute(
                    "UPDATE user_cards SET quantity = quantity + 1 WHERE guild_id = ? AND user_id = ? AND card_id = ?",
                    gid, uid, cid,
                )
            else:
                await self.bot.db.execute(
                    "INSERT INTO user_cards (guild_id, user_id, card_id, quantity, obtained_at) VALUES (?, ?, ?, 1, ?)",
                    gid, uid, cid, now_ms,
                )

        # Construir embed de revelación
        embed = discord.Embed(
            title="¡Sobre Abierto!",
            color=COLOR_SUCCESS,
        )
        desc_lines = [
            f"Has comprado un **{pack['name']}** por **{cost:,}** {CURRENCY_EMOJI}.\n\n**¡Cartas Obtenidas!**".replace(",", "."),
        ]
        for card in pulled_cards:
            is_new = card["id"] in new_cards
            rarity_emoji = RARITY_INFO[card["rarity"]]["emoji"]
            rarity_label = card["rarity"].replace("_", " ").upper()
            new_tag = " ✨ **¡NUEVA!**" if is_new else ""
            desc_lines.append(f"{card['emoji']} **{card['name']}** - {rarity_emoji} {rarity_label}{new_tag}")

        embed.description = "\n".join(desc_lines)
        embed.set_thumbnail(url="https://cdn-icons-png.flaticon.com/512/3074/3074127.png")
        await ctx.send(embed=embed)

    @cartas_group.command(
        name="album",
        description="Mira tu colección de cartas o la de otro usuario",
    )
    @app_commands.describe(usuario="Usuario del que quieres ver el álbum")
    async def album(self, ctx: commands.Context, usuario: Optional[discord.Member] = None):
        """Muestra el progreso de colección por temáticas."""
        if not ctx.guild:
            await ctx.send("Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        target = usuario or ctx.author
        gid, uid = str(ctx.guild.id), str(target.id)

        user_cards = await self.get_user_cards(gid, uid)
        unique_owned = len(user_cards)
        total_cards = sum(count for _, count in user_cards)
        max_unique = len(CARDS)

        embed = discord.Embed(
            title=f"📖 Álbum de Colección: {target.display_name}",
            description=(
                f"Cartas Únicas: **{unique_owned}** / **{max_unique}**\n"
                f"Total de Cartas: **{total_cards}**\n\n"
                "**Progreso por Temáticas:**"
            ),
            color=COLOR_PRIMARY,
        )
        if target.display_avatar:
            embed.set_thumbnail(url=target.display_avatar.url)

        themes = sorted(list({c["theme"] for c in CARDS}))
        owned_card_ids = {c["id"] for c, _ in user_cards}

        for th in themes:
            theme_cards = [c for c in CARDS if c["theme"] == th]
            owned_in_theme = sum(1 for c in theme_cards if c["id"] in owned_card_ids)
            pct = round((owned_in_theme / len(theme_cards)) * 100) if theme_cards else 0
            filled = round((pct / 100) * 10)
            bar = "🟩" * filled + "⬛" * (10 - filled)

            embed.add_field(
                name=f"Tema: {th.upper()}",
                value=f"{bar} **{pct}%** ({owned_in_theme}/{len(theme_cards)})",
                inline=True,
            )

        await ctx.send(embed=embed)

    @cartas_group.command(
        name="ver",
        description="Muestra los detalles de una carta específica",
    )
    @app_commands.describe(carta="Nombre o ID de la carta")
    async def ver(self, ctx: commands.Context, carta: str):
        """Detalle completo de una carta coleccionable."""
        card = get_card(carta)
        if not card:
            # Buscar por nombre si no fue por ID
            card = next((c for c in CARDS if c["name"].lower() == carta.lower()), None)

        if not card:
            embed = discord.Embed(
                title="No encontrado",
                description="No se encontró la carta solicitada.",
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        rarity_info = RARITY_INFO[card["rarity"]]
        embed = discord.Embed(
            title=f"Detalle de Carta: {card['name']}",
            description=card["description"],
            color=COLOR_INFO,
        )
        embed.add_field(name="Emoji", value=card["emoji"], inline=True)
        embed.add_field(
            name="Rareza",
            value=f"{rarity_info['emoji']} {card['rarity'].replace('_', ' ').upper()}",
            inline=True,
        )
        embed.add_field(name="Temática", value=card["theme"].upper(), inline=True)
        embed.add_field(name="Valor de Reciclaje", value=f"{card['value']} {CURRENCY_EMOJI}", inline=True)
        await ctx.send(embed=embed)

    @ver.autocomplete("carta")
    async def ver_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        query = current.lower().strip()
        filtered = [
            c for c in CARDS
            if not query or query in c["name"].lower() or query in c["id"].lower()
        ]
        return [
            app_commands.Choice(
                name=f"{c['emoji']} {c['name']} ({c['rarity'].upper()})",
                value=c["id"],
            )
            for c in filtered[:25]
        ]

    @cartas_group.command(
        name="duplicadas",
        description="Muestra las cartas que tienes repetidas",
    )
    async def duplicadas(self, ctx: commands.Context):
        """Lista las cartas duplicadas que puedes reciclar o intercambiar."""
        if not ctx.guild:
            await ctx.send("Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        gid, uid = str(ctx.guild.id), str(ctx.author.id)
        user_cards = await self.get_user_cards(gid, uid)
        dups = [(c, qty) for c, qty in user_cards if qty > 1]

        if not dups:
            embed = discord.Embed(
                title="Duplicadas",
                description="No tienes cartas repetidas actualmente.",
                color=COLOR_INFO,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        lines = [
            f"{c['emoji']} **{c['name']}**: Tienes {qty} (Sobran {qty - 1}) · Valor: {c['value'] * (qty - 1)} {CURRENCY_EMOJI}"
            for c, qty in dups
        ]
        embed = discord.Embed(
            title=f"Cartas Duplicadas de {ctx.author.display_name}",
            description="\n".join(lines)[:4000],
            color=COLOR_INFO,
        )
        await ctx.send(embed=embed)

    @cartas_group.command(
        name="reciclar",
        description="Destruye cartas duplicadas a cambio de monedas",
    )
    @app_commands.describe(
        carta="La carta que quieres reciclar",
        cantidad="Cantidad a reciclar (por defecto: 1)",
    )
    async def reciclar(self, ctx: commands.Context, carta: str, cantidad: Optional[int] = 1):
        """Destruye cartas repetidas y las convierte en monedas."""
        if not ctx.guild:
            await ctx.send("Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        qty = max(1, cantidad or 1)
        card = get_card(carta)
        if not card:
            card = next((c for c in CARDS if c["name"].lower() == carta.lower()), None)
        if not card:
            embed = discord.Embed(title="Error", description="Carta no encontrada.", color=COLOR_DANGER)
            await ctx.send(embed=embed, ephemeral=True)
            return

        gid, uid = str(ctx.guild.id), str(ctx.author.id)
        row = await self.bot.db.fetch(
            "SELECT quantity FROM user_cards WHERE guild_id = ? AND user_id = ? AND card_id = ?",
            gid, uid, card["id"],
        )
        if not row or row[0] < qty:
            embed = discord.Embed(
                title="Error al reciclar",
                description=f"No tienes suficientes copias de **{card['name']}** para reciclar.",
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        if row[0] == qty:
            await self.bot.db.execute(
                "DELETE FROM user_cards WHERE guild_id = ? AND user_id = ? AND card_id = ?",
                gid, uid, card["id"],
            )
        else:
            await self.bot.db.execute(
                "UPDATE user_cards SET quantity = quantity - ? WHERE guild_id = ? AND user_id = ? AND card_id = ?",
                qty, gid, uid, card["id"],
            )

        coins_gained = card["value"] * qty
        await self.eco.modify_balance(gid, uid, cash_delta=coins_gained, source="card_recycle")

        embed = discord.Embed(
            title="Cartas Recicladas",
            description=f"Has reciclado **{qty}** copia(s) de **{card['name']}** y obtenido **{coins_gained:,}** {CURRENCY_EMOJI}.".replace(",", "."),
            color=COLOR_SUCCESS,
        )
        await ctx.send(embed=embed)

    @reciclar.autocomplete("carta")
    async def reciclar_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        if not interaction.guild:
            return []
        cards = await self.get_user_cards(interaction.guild.id, interaction.user.id)
        dups = [c for c, qty in cards if qty > 1]
        query = current.lower().strip()
        filtered = [c for c in dups if not query or query in c["name"].lower()]
        return [
            app_commands.Choice(name=f"{c['emoji']} {c['name']} (x{next(q for item, q in cards if item['id'] == c['id'])})", value=c["id"])
            for c in filtered[:25]
        ]

    @cartas_group.command(
        name="top",
        description="Muestra el top de coleccionistas de cartas",
    )
    async def top(self, ctx: commands.Context):
        """Ranking de los mayores coleccionistas del servidor."""
        if not ctx.guild:
            await ctx.send("Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        rows = await self.bot.db.fetch_all(
            """SELECT user_id, COUNT(card_id) as unique_c, SUM(quantity) as total_c
               FROM user_cards
               WHERE guild_id = ?
               GROUP BY user_id
               ORDER BY unique_c DESC, total_c DESC
               LIMIT 10""",
            str(ctx.guild.id),
        )
        if not rows:
            embed = discord.Embed(
                title="Top Coleccionistas",
                description="Nadie tiene cartas en este servidor aún.",
                color=COLOR_INFO,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        lines = []
        for i, r in enumerate(rows):
            uid, unique_c, total_c = r[0], r[1], r[2]
            lines.append(f"**{i + 1}.** <@{uid}> — **{unique_c}** únicas ({total_c} totales)")

        embed = discord.Embed(
            title="🏆 Top Coleccionistas de Cartas",
            description="\n".join(lines),
            color=COLOR_INFO,
        )
        await ctx.send(embed=embed)

    @cartas_group.command(
        name="intercambiar",
        description="Crea una oferta de intercambio con otro usuario",
    )
    @app_commands.describe(
        usuario="Usuario con el que quieres intercambiar",
        ofreces="Cartas que ofreces (ID:cantidad, ...)",
        pides="Cartas que pides a cambio (ID:cantidad, ...)",
    )
    async def intercambiar(
        self,
        ctx: commands.Context,
        usuario: discord.Member,
        ofreces: str,
        pides: str,
    ):
        """Propone un intercambio P2P interactivo con otro miembro."""
        if not ctx.guild:
            await ctx.send("Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        if usuario.bot or usuario.id == ctx.author.id:
            embed = discord.Embed(
                title="Inválido",
                description="No puedes intercambiar con un bot o contigo mismo.",
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        def parse_items(raw_str: str) -> Optional[dict[str, int]]:
            res = {}
            parts = [p.strip() for p in raw_str.split(",") if p.strip()]
            for p in parts:
                tokens = p.split(":")
                cid = tokens[0].strip()
                qty = int(tokens[1].strip()) if len(tokens) > 1 and tokens[1].strip().isdigit() else 1
                if qty < 1 or not get_card(cid):
                    return None
                res[cid] = res.get(cid, 0) + qty
            return res

        offered = parse_items(ofreces)
        requested = parse_items(pides)

        if not offered:
            embed = discord.Embed(
                title="Error de formato",
                description="Formato inválido o carta no existente en lo que OFRECES.\nUsa `id_carta:cantidad, id_carta2:cantidad`",
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        if not requested:
            embed = discord.Embed(
                title="Error de formato",
                description="Formato inválido o carta no existente en lo que PIDES.\nUsa `id_carta:cantidad, id_carta2:cantidad`",
                color=COLOR_DANGER,
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        gid = str(ctx.guild.id)
        now_ms = int(time.time() * 1000)
        expires_at = now_ms + 15 * 60 * 1000  # 15 minutos

        await self.bot.db.execute(
            """INSERT INTO card_trades
               (guild_id, sender_id, receiver_id, offered_cards, requested_cards, status, expires_at, created_at)
               VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)""",
            gid,
            str(ctx.author.id),
            str(usuario.id),
            json.dumps(offered),
            json.dumps(requested),
            expires_at,
            now_ms,
        )

        last_row = await self.bot.db.fetch(
            "SELECT id FROM card_trades WHERE guild_id = ? AND sender_id = ? ORDER BY id DESC LIMIT 1",
            gid, str(ctx.author.id),
        )
        trade_id = last_row[0] if last_row else 1

        ofreces_lines = [f"{get_card(cid)['emoji']} {get_card(cid)['name']} x{qty}" for cid, qty in offered.items()]
        pides_lines = [f"{get_card(cid)['emoji']} {get_card(cid)['name']} x{qty}" for cid, qty in requested.items()]

        embed = discord.Embed(
            title="🔄 Oferta de Intercambio de Cartas",
            description=f"<@{ctx.author.id}> ha propuesto un intercambio a <@{usuario.id}>.",
            color=COLOR_PRIMARY,
        )
        ofrece_val = "\n".join(ofreces_lines)
        if len(ofrece_val) > 1020:
            ofrece_val = ofrece_val[:1000] + "\n... y más cartas."
        pide_val = "\n".join(pides_lines)
        if len(pide_val) > 1020:
            pide_val = pide_val[:1000] + "\n... y más cartas."

        embed.add_field(name="Ofrece:", value=ofrece_val, inline=False)
        embed.add_field(name="Pide:", value=pide_val, inline=False)
        embed.set_footer(text="Esta oferta expira en 15 minutos.")

        view = CardTradeView(self, trade_id, ctx.author.id, usuario.id)
        msg = await ctx.send(content=f"<@{usuario.id}>, ¡tienes una nueva oferta de intercambio!", embed=embed, view=view)

        await self.bot.db.execute(
            "UPDATE card_trades SET message_id = ?, channel_id = ? WHERE id = ?",
            str(msg.id), str(ctx.channel.id), trade_id,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Cartas(bot))
