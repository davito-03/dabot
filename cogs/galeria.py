"""
cogs/galeria.py - Vitrina de coleccionista y trofeos de Nexo.
Paridad completa con /opt/nexo/src/commands/economy/galeria.ts
"""

from __future__ import annotations

import time
import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from utils.economy_db import EconomyDB
from utils.economy.cog_guards import EconomyCogMixin
from utils.slash_roots import attach_subcommand, detach_subcommand

logger = logging.getLogger("Dabot.Galeria")

COLOR_LEVEL = 0x9B59B6
COLLECTION_REWARD_AMOUNT = 10000

# Definición de las 28 colecciones temáticas y sus objetos
COLLECTIONS = [
    {
        "id": "col_nexo",
        "name": "Cultura Nexo & Anime",
        "emoji": "🐾",
        "description": "Tesoros, recuerdos y estética icónica del servidor Nexo.",
        "items": [
            {"id": "col_figura_neko", "name": "Figura Neko de Resina", "emoji": "🐱"},
            {"id": "col_poster_anime", "name": "Póster Anime Clásico", "emoji": "🖼️"},
            {"id": "col_katana", "name": "Katana Decorativa", "emoji": "⚔️"},
            {"id": "col_ramen_oro", "name": "Cuenco de Ramen de Oro", "emoji": "🍜"},
            {"id": "col_orejas_gato", "name": "Orejas de Gato Neón", "emoji": "😸"},
            {"id": "col_peluche", "name": "Peluche Gigante de Nexo", "emoji": "🧸"},
        ],
    },
    {
        "id": "col_gemas",
        "name": "Joyería & Gemas Preciosas",
        "emoji": "💎",
        "description": "Minerales pulidos de alto valor y brillo singular.",
        "items": [
            {"id": "col_zafiro", "name": "Zafiro Brillante", "emoji": "🔷"},
            {"id": "col_rubi", "name": "Rubí Sangriento", "emoji": "🔻"},
            {"id": "col_esmeralda", "name": "Esmeralda Noble", "emoji": "🟢"},
            {"id": "col_diamante", "name": "Diamante Puro", "emoji": "💎"},
        ],
    },
    {
        "id": "col_reliquias",
        "name": "Reliquias Arcanas",
        "emoji": "📜",
        "description": "Artefactos antiguos de eras olvidadas.",
        "items": [
            {"id": "col_moneda_anciana", "name": "Moneda del Primer Siglo", "emoji": "🪙"},
            {"id": "col_reloj", "name": "Reloj de Bolsillo Antiguo", "emoji": "⏰"},
            {"id": "col_caliz", "name": "Cáliz Dorado Ceremonial", "emoji": "🏆"},
            {"id": "col_pergamino", "name": "Pergamino de los Reyes", "emoji": "📜"},
        ],
    },
    {
        "id": "col_pesca",
        "name": "Ictiología (Trofeos de Pesca)",
        "emoji": "🎣",
        "description": "Capturas marinas de ríos, costas y profundidades abisales.",
        "items": [
            {"id": "pez_sardina", "name": "Sardina Plateada", "emoji": "🐟"},
            {"id": "pez_trucha", "name": "Trucha de Río", "emoji": "🐟"},
            {"id": "pez_salmon", "name": "Salmón Rosado", "emoji": "🐟"},
            {"id": "pez_globo", "name": "Pez Globo Espinosa", "emoji": "🐡"},
            {"id": "pez_pulpo", "name": "Pulpo Moteado", "emoji": "🐙"},
            {"id": "pez_tiburon", "name": "Tiburón Cazador", "emoji": "🦈"},
            {"id": "pez_calamar_gigante", "name": "Calamar Gigante", "emoji": "🦑"},
            {"id": "objeto_perla", "name": "Perla Marina", "emoji": "🦪"},
            {"id": "objeto_cofre_mar", "name": "Cofre Hundido del Mar", "emoji": "📦"},
        ],
    },
    {
        "id": "col_caza",
        "name": "Fauna Salvaje (Trofeos de Caza)",
        "emoji": "🏹",
        "description": "Bestias y presas del bosque, tundra y cumbres.",
        "items": [
            {"id": "presa_conejo", "name": "Conejo Veloz", "emoji": "🐇"},
            {"id": "presa_pato", "name": "Pato Silvestre", "emoji": "🦆"},
            {"id": "presa_zorro", "name": "Zorro Astuto", "emoji": "🦊"},
            {"id": "presa_ciervo", "name": "Ciervo Real", "emoji": "🦌"},
            {"id": "presa_jabali", "name": "Jabalí Furioso", "emoji": "🐗"},
            {"id": "presa_oso", "name": "Oso Pardo Imponente", "emoji": "🐻"},
            {"id": "presa_lobo", "name": "Lobo Solitario", "emoji": "🐺"},
            {"id": "presa_fenix", "name": "Fénix Dorado", "emoji": "🦅"},
        ],
    },
    {
        "id": "col_mitologia",
        "name": "Mitología & Leyendas",
        "emoji": "⚡",
        "description": "Tesoros y artefactos sagrados de civilizaciones antiguas.",
        "items": [
            {"id": "col_ojo_horus", "name": "Ojo de Horus Tallado", "emoji": "👁️"},
            {"id": "col_martillo_thor", "name": "Martillo de Tormenta", "emoji": "🔨"},
            {"id": "col_espejo_shinto", "name": "Espejo de Bronce Sagrado", "emoji": "🪞"},
            {"id": "col_anillo_atlantida", "name": "Anillo de la Atlántida", "emoji": "💍"},
        ],
    },
    {
        "id": "col_gaming",
        "name": "Nostalgia Gamer & Arcade",
        "emoji": "🕹️",
        "description": "Iconos clásicos, consolas retro y piezas de coleccionista gamer.",
        "items": [
            {"id": "col_cartucho_retro", "name": "Cartucho Dorado 64-bit", "emoji": "💾"},
            {"id": "col_moneda_arcade", "name": "Ficha de Recreativa Nexo", "emoji": "🪙"},
            {"id": "col_consola_portatil", "name": "Consola Portátil Transparente", "emoji": "🎮"},
            {"id": "col_mando_dorado", "name": "Mando de Torneo Chapado en Oro", "emoji": "🕹️"},
        ],
    },
    {
        "id": "col_espacio",
        "name": "Reliquias del Cosmos",
        "emoji": "🌌",
        "description": "Fragmentos estelares y maravillas del universo profundo.",
        "items": [
            {"id": "col_fragmento_meteorito", "name": "Fragmento de Meteorito Brillante", "emoji": "☄️"},
            {"id": "col_polvo_estelar", "name": "Frasco de Polvo Estelar", "emoji": "✨"},
            {"id": "col_telescopio_cristal", "name": "Telescopio de Lente de Cristal", "emoji": "🔭"},
            {"id": "col_reliquia_alien", "name": "Cilindro con Código Alienígena", "emoji": "🛸"},
        ],
    },
    {
        "id": "col_vehiculos",
        "name": "Vehículos Legendarios",
        "emoji": "🏎️",
        "description": "Máquinas, motores y vehículos imposibles de olvidar.",
        "items": [
            {"id": "col_coche_clasico", "name": "Miniatura del Coche Clásico", "emoji": "🚗"},
            {"id": "col_moto_rayo", "name": "Moto Rayo de Nexo", "emoji": "🏍️"},
            {"id": "col_avion_oro", "name": "Avión de Oro del Capitán", "emoji": "✈️"},
            {"id": "col_submarino", "name": "Submarino Abisal", "emoji": "🚢"},
        ],
    },
    {
        "id": "col_musica",
        "name": "Instrumentos & Música",
        "emoji": "🎵",
        "description": "Piezas únicas de músicos, escenarios y noches inolvidables.",
        "items": [
            {"id": "col_vinilo_neon", "name": "Vinilo de Neón", "emoji": "💿"},
            {"id": "col_guitarra_fuego", "name": "Guitarra Llama Roja", "emoji": "🎸"},
            {"id": "col_sintetizador", "name": "Sintetizador Cósmico", "emoji": "🎹"},
            {"id": "col_microfono_oro", "name": "Micrófono Dorado del Escenario", "emoji": "🎙️"},
        ],
    },
    {
        "id": "col_botanica",
        "name": "Botánica Extraordinaria",
        "emoji": "🌿",
        "description": "Plantas imposibles, semillas antiguas y flores de otros mundos.",
        "items": [
            {"id": "col_orquidea_lunar", "name": "Orquídea Lunar", "emoji": "🌙"},
            {"id": "col_bonsai_carmesi", "name": "Bonsái Carmesí", "emoji": "🌳"},
            {"id": "col_semilla_eterna", "name": "Semilla de la Eternidad", "emoji": "🌱"},
            {"id": "col_hongo_luminoso", "name": "Hongo del Bosque Luminoso", "emoji": "🍄"},
        ],
    },
    {
        "id": "col_cocina",
        "name": "Alta Cocina de Nexo",
        "emoji": "🍳",
        "description": "Utensilios, recetas y sabores reservados para grandes chefs.",
        "items": [
            {"id": "col_cuchillo_chef", "name": "Cuchillo del Chef Real", "emoji": "🔪"},
            {"id": "col_sarten_dragon", "name": "Sartén de Hierro de Dragón", "emoji": "🍳"},
            {"id": "col_te_azul", "name": "Tetera del Té Azul", "emoji": "🫖"},
            {"id": "col_postre_cristal", "name": "Postre de Cristal Comestible", "emoji": "🍰"},
        ],
    },
    {
        "id": "col_arquitectura",
        "name": "Arquitectura Imposible",
        "emoji": "🏛️",
        "description": "Maquetas y llaves de las construcciones más extraordinarias.",
        "items": [
            {"id": "col_maqueta_torre", "name": "Maqueta de la Torre Infinita", "emoji": "🗼"},
            {"id": "col_arco_marfil", "name": "Arco de Marfil del Norte", "emoji": "🚪"},
            {"id": "col_cupula_cobre", "name": "Cúpula de Cobre Celeste", "emoji": "🏰"},
            {"id": "col_llave_ciudad", "name": "Llave de la Ciudad Perdida", "emoji": "🗝️"},
        ],
    },
    {
        "id": "col_cartografia",
        "name": "Mapas & Navegación",
        "emoji": "🧭",
        "description": "Instrumentos para encontrar rutas, tesoros y lugares olvidados.",
        "items": [
            {"id": "col_mapa_estelar", "name": "Mapa de las Constelaciones Perdidas", "emoji": "🗺️"},
            {"id": "col_brujula_norte", "name": "Brújula del Norte Verdadero", "emoji": "🧭"},
            {"id": "col_globo_antiguo", "name": "Globo Terráqueo de los Antiguos", "emoji": "🌍"},
            {"id": "col_compas_navegante", "name": "Compás del Navegante Eterno", "emoji": "📐"},
        ],
    },
    {
        "id": "col_piratas",
        "name": "Piratas & Tesoros",
        "emoji": "🏴‍☠️",
        "description": "Botines de capitanes, mapas secretos y aventuras de alta mar.",
        "items": [
            {"id": "col_cofre_capitan", "name": "Cofre del Capitán Rojo", "emoji": "📦"},
            {"id": "col_parche_esmeralda", "name": "Parche de Esmeralda", "emoji": "🏴"},
            {"id": "col_catalejo", "name": "Catalejo de Siete Mares", "emoji": "🔭"},
            {"id": "col_moneda_pirata", "name": "Doblón del Kraken", "emoji": "🪙"},
        ],
    },
    {
        "id": "col_steampunk",
        "name": "Steampunk & Engranajes",
        "emoji": "⚙️",
        "description": "Tecnología de vapor, cobre y relojería imposible.",
        "items": [
            {"id": "col_reloj_engranajes", "name": "Reloj de Engranajes Azules", "emoji": "🕰️"},
            {"id": "col_mascara_vapor", "name": "Máscara del Ingeniero de Vapor", "emoji": "🎭"},
            {"id": "col_guante_cobre", "name": "Guante de Cobre Tesla", "emoji": "🧤"},
            {"id": "col_dirigible_miniatura", "name": "Dirigible Imperial en Miniatura", "emoji": "🎈"},
        ],
    },
    {
        "id": "col_robotica",
        "name": "Robótica & Inteligencia Artificial",
        "emoji": "🤖",
        "description": "Prototipos, circuitos y núcleos de máquinas extraordinarias.",
        "items": [
            {"id": "col_chip_neural", "name": "Chip Neural Nexo-1", "emoji": "💾"},
            {"id": "col_ojo_robot", "name": "Ojo Óptico de Centinela", "emoji": "👁️"},
            {"id": "col_dron_abeja", "name": "Dron Abeja de Reconocimiento", "emoji": "🐝"},
            {"id": "col_nucleo_robot", "name": "Núcleo de Robot Sentiente", "emoji": "🔋"},
        ],
    },
    {
        "id": "col_cyberpunk",
        "name": "Cyberpunk & Neón",
        "emoji": "🌃",
        "description": "Recuerdos de una ciudad nocturna bañada en luces y datos.",
        "items": [
            {"id": "col_visera_neon", "name": "Visera de Neón Violeta", "emoji": "🕶️"},
            {"id": "col_implante_holografico", "name": "Implante Holográfico", "emoji": "💡"},
            {"id": "col_cassette_futuro", "name": "Cassette de la Megaciudad", "emoji": "📼"},
            {"id": "col_grafiti_laser", "name": "Lata de Grafiti Láser", "emoji": "🎨"},
        ],
    },
    {
        "id": "col_fantasia",
        "name": "Fantasía & Magia",
        "emoji": "🧙",
        "description": "Objetos encantados de bosques, torres y reinos imposibles.",
        "items": [
            {"id": "col_varita_cristal", "name": "Varita de Cristal Lunar", "emoji": "🪄"},
            {"id": "col_grimorio", "name": "Grimorio de las Mil Runas", "emoji": "📖"},
            {"id": "col_capa_elven", "name": "Capa de los Elfos del Alba", "emoji": "🧥"},
            {"id": "col_corona_fae", "name": "Corona de la Reina Feérica", "emoji": "👑"},
        ],
    },
    {
        "id": "col_dragones",
        "name": "Dragones & Escamas",
        "emoji": "🐉",
        "description": "Vestigios de criaturas aladas que dominaron los cielos antiguos.",
        "items": [
            {"id": "col_huevo_dragon", "name": "Huevo de Dragón Dormido", "emoji": "🥚"},
            {"id": "col_escama_rubi", "name": "Escama de Dragón Rubí", "emoji": "🔴"},
            {"id": "col_diente_dragon", "name": "Colmillo del Dragón Antiguo", "emoji": "🦷"},
            {"id": "col_aliento_fuego", "name": "Frasco de Aliento de Fuego", "emoji": "🔥"},
        ],
    },
    {
        "id": "col_halloween",
        "name": "Halloween & Misterio",
        "emoji": "🎃",
        "description": "Reliquias de noches oscuras, disfraces y casas encantadas.",
        "items": [
            {"id": "col_calabaza_rey", "name": "Calabaza del Rey de la Noche", "emoji": "🎃"},
            {"id": "col_mascara_espanto", "name": "Máscara del Espanto Original", "emoji": "👺"},
            {"id": "col_vela_azul", "name": "Vela Azul de los Espíritus", "emoji": "🕯️"},
            {"id": "col_capa_noche", "name": "Capa de la Noche sin Luna", "emoji": "🦇"},
        ],
    },
    {
        "id": "col_invierno",
        "name": "Invierno & Hielo",
        "emoji": "❄️",
        "description": "Recuerdos de montañas heladas, nieve y festividades invernales.",
        "items": [
            {"id": "col_copo_cristal", "name": "Copo de Cristal Perfecto", "emoji": "❄️"},
            {"id": "col_trineo_plata", "name": "Trineo de Plata del Norte", "emoji": "🛷"},
            {"id": "col_bola_nieve", "name": "Bola de Nieve de la Aurora", "emoji": "⛄"},
            {"id": "col_cascabel_hielo", "name": "Cascabel de Hielo Eterno", "emoji": "🔔"},
        ],
    },
    {
        "id": "col_desierto",
        "name": "Desierto & Dunas",
        "emoji": "🏜️",
        "description": "Tesoros descubiertos bajo la arena y caravanas de leyenda.",
        "items": [
            {"id": "col_escarabajo_oro", "name": "Escarabajo de Oro Solar", "emoji": "🪲"},
            {"id": "col_alfombra_voladora", "name": "Alfombra Voladora en Miniatura", "emoji": "🧶"},
            {"id": "col_frasco_arena", "name": "Frasco de Arena Cantora", "emoji": "🏺"},
            {"id": "col_turbante_zafiro", "name": "Turbante del Zafiro del Sur", "emoji": "🧿"},
        ],
    },
    {
        "id": "col_jungla",
        "name": "Jungla & Expedición",
        "emoji": "🌴",
        "description": "Objetos de exploradores, templos verdes y selvas inexploradas.",
        "items": [
            {"id": "col_mascara_jaguar", "name": "Máscara del Jaguar Verde", "emoji": "🐆"},
            {"id": "col_liana_dorada", "name": "Liana Dorada del Templo", "emoji": "🌿"},
            {"id": "col_tambor_selva", "name": "Tambor de la Selva Profunda", "emoji": "🥁"},
            {"id": "col_idolo_verde", "name": "Ídolo Esmeralda de la Tribu Perdida", "emoji": "🗿"},
        ],
    },
    {
        "id": "col_oceanos",
        "name": "Océanos & Abismos",
        "emoji": "🌊",
        "description": "Hallazgos de naufragios, arrecifes y profundidades imposibles.",
        "items": [
            {"id": "col_concha_perla", "name": "Concha de la Perla Azul", "emoji": "🐚"},
            {"id": "col_ancla_coral", "name": "Ancla de Coral Rojo", "emoji": "⚓"},
            {"id": "col_kraken_mini", "name": "Tentáculo del Kraken", "emoji": "🐙"},
            {"id": "col_farol_abismo", "name": "Farol del Abismo", "emoji": "🏮"},
        ],
    },
    {
        "id": "col_alquimia",
        "name": "Alquimia & Elixires",
        "emoji": "⚗️",
        "description": "Frascos, fórmulas y secretos de los laboratorios antiguos.",
        "items": [
            {"id": "col_frasko_elixir", "name": "Frasco de Elixir Verde", "emoji": "🧪"},
            {"id": "col_piedra_filosofal", "name": "Fragmento de Piedra Filosofal", "emoji": "🔮"},
            {"id": "col_retorta", "name": "Retorta del Maestro Alquimista", "emoji": "⚗️"},
            {"id": "col_homunculo", "name": "Homúnculo de Mercurio", "emoji": "🧬"},
        ],
    },
    {
        "id": "col_futuro",
        "name": "Tecnología del Futuro",
        "emoji": "🚀",
        "description": "Prototipos de una era en la que el tiempo y la gravedad son opcionales.",
        "items": [
            {"id": "col_nucleo_ia", "name": "Núcleo de IA Doméstica", "emoji": "💻"},
            {"id": "col_guante_gravedad", "name": "Guante de Control Gravitatorio", "emoji": "🧤"},
            {"id": "col_holograma", "name": "Proyector Holográfico 5D", "emoji": "📡"},
            {"id": "col_reloj_tiempo", "name": "Reloj de Bolsillo Temporal", "emoji": "⌚"},
        ],
    },
    {
        "id": "col_deportes",
        "name": "Deportes & Campeones",
        "emoji": "🏆",
        "description": "Trofeos y recuerdos de las grandes gestas deportivas de Nexo.",
        "items": [
            {"id": "col_copa_nexo", "name": "Copa del Primer Campeón", "emoji": "🏆"},
            {"id": "col_balon_fuego", "name": "Balón de Fuego del Estadio", "emoji": "⚽"},
            {"id": "col_medalla_oro", "name": "Medalla de Oro Perfecta", "emoji": "🥇"},
            {"id": "col_zapatilla_velocidad", "name": "Zapatilla de la Velocidad", "emoji": "👟"},
        ],
    },
]


def progress_bar(pct: int, length: int = 10) -> str:
    """Genera una barra de progreso visual: ▰ y ▱."""
    filled = min(length, max(0, round((pct / 100) * length)))
    return "▰" * filled + "▱" * (length - filled)


class GalleryPaginationView(discord.ui.View):
    """Vista con botones interactivos para paginar las colecciones de la galería."""

    def __init__(self, author_id: int, pages: list[str], target_name: str, avatar_url: Optional[str]):
        super().__init__(timeout=180)
        self.author_id = author_id
        self.pages = pages
        self.current_page = 0
        self.target_name = target_name
        self.avatar_url = avatar_url
        self.update_buttons()

    def update_buttons(self):
        self.prev_btn.disabled = (self.current_page <= 0)
        self.next_btn.disabled = (self.current_page >= len(self.pages) - 1)
        self.page_indicator.label = f"Página {self.current_page + 1}/{len(self.pages)}"

    def build_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title=f"🏛️ Galería & Vitrina de {self.target_name} · Página {self.current_page + 1}/{len(self.pages)}",
            description=self.pages[self.current_page] if self.pages else "No hay colecciones disponibles.",
            color=COLOR_LEVEL,
        )
        if self.avatar_url:
            embed.set_thumbnail(url=self.avatar_url)
        embed.set_footer(
            text="Completar cada colección otorga 10.000 🪙 · Consigue piezas en tienda, pesca, caza, robos, etc."
        )
        return embed

    @discord.ui.button(label="Anterior", emoji="◀️", style=discord.ButtonStyle.secondary)
    async def prev_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Esta vitrina pertenece a otra persona.", ephemeral=True)
            return
        if self.current_page > 0:
            self.current_page -= 1
            self.update_buttons()
            await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="Página 1/1", style=discord.ButtonStyle.secondary, disabled=True)
    async def page_indicator(self, interaction: discord.Interaction, button: discord.ui.Button):
        pass

    @discord.ui.button(label="Siguiente", emoji="▶️", style=discord.ButtonStyle.primary)
    async def next_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("Esta vitrina pertenece a otra persona.", ephemeral=True)
            return
        if self.current_page < len(self.pages) - 1:
            self.current_page += 1
            self.update_buttons()
            await interaction.response.edit_message(embed=self.build_embed(), view=self)


class Galeria(EconomyCogMixin, commands.Cog):
    """Cog para mostrar la galería y vitrina de colecciones de objetos."""

    economy_module_label = "galería"

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.eco = EconomyDB(bot.db)

    async def cog_load(self):
        attach_subcommand(self.bot, self, self.galeria_slash, root_name="misiones")

    async def cog_unload(self):
        detach_subcommand(self.bot, "misiones", "galeria")

    async def claim_completed_collections(
        self, guild_id: str | int, user_id: str | int
    ) -> tuple[list[str], int]:
        """Comprueba si el usuario completó alguna colección y abona 10,000 monedas por cada una."""
        gid, uid = str(guild_id), str(user_id)
        inventory = await self.eco.get_inventory(gid, uid)
        now_ms = int(time.time() * 1000)

        # Consultar colecciones ya reclamadas
        claimed_rows = await self.bot.db.fetch_all(
            "SELECT collection_id FROM collection_claims WHERE guild_id = ? AND user_id = ?",
            gid,
            uid,
        )
        claimed_ids = {r[0] for r in claimed_rows} if claimed_rows else set()

        newly_claimed = []
        reward_total = 0

        for col in COLLECTIONS:
            if col["id"] in claimed_ids:
                continue
            # Comprobar si posee todos los objetos de la colección
            has_all = all(inventory.get(item["id"], 0) > 0 for item in col["items"])
            if has_all:
                await self.bot.db.execute(
                    """INSERT INTO collection_claims
                       (guild_id, user_id, collection_id, reward_amount, claimed_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    gid,
                    uid,
                    col["id"],
                    COLLECTION_REWARD_AMOUNT,
                    now_ms,
                )
                reward_total += COLLECTION_REWARD_AMOUNT
                newly_claimed.append(col["name"])

        if reward_total > 0:
            await self.eco.modify_balance(
                guild_id=gid,
                user_id=uid,
                cash_delta=reward_total,
                source="collection_reward",
            )

        return newly_claimed, reward_total

    async def build_gallery_pages(
        self, guild_id: str | int, user_id: str | int, notice: str = ""
    ) -> list[str]:
        """Genera el contenido de las páginas de la galería con formato idéntico a Nexo."""
        gid, uid = str(guild_id), str(user_id)
        inventory = await self.eco.get_inventory(gid, uid)

        claimed_rows = await self.bot.db.fetch_all(
            "SELECT collection_id FROM collection_claims WHERE guild_id = ? AND user_id = ?",
            gid,
            uid,
        )
        claimed_ids = {r[0] for r in claimed_rows} if claimed_rows else set()

        total_possible = 0
        total_owned = 0
        sections = []

        for col in COLLECTIONS:
            items_spec = col["items"]
            total_items = len(items_spec)
            owned_items = 0
            item_parts = []

            for it in items_spec:
                count = inventory.get(it["id"], 0)
                if count > 0:
                    owned_items += 1
                    item_parts.append(f"{it['emoji']} **{it['name']}** ×{count}")
                else:
                    item_parts.append(f"~~{it['emoji']} {it['name']}~~")

            total_possible += total_items
            total_owned += owned_items
            pct = round((owned_items / total_items) * 100) if total_items > 0 else 0

            claimed = col["id"] in claimed_ids
            if pct == 100:
                if claimed:
                    status_tag = " ✅ *(Recompensa 10.000 🪙 cobrada)*"
                else:
                    status_tag = " 🎁 *(¡Completa! +10.000 🪙)*"
            else:
                status_tag = f" *(Recompensa: {COLLECTION_REWARD_AMOUNT:,} 🪙)*".replace(",", ".")

            items_line = " · ".join(item_parts)
            sec = (
                f"**{col['emoji']} {col['name']}** ({owned_items}/{total_items}){status_tag}\n"
                f"`{progress_bar(pct)}` **{pct}%**\n"
                f"{items_line}\n"
            )
            sections.append(sec)

        global_pct = round((total_owned / total_possible) * 100) if total_possible > 0 else 0
        if global_pct >= 80:
            badge = "Maestro Coleccionista 🏆"
        elif global_pct >= 50:
            badge = "Coleccionista Veterano 🌟"
        elif global_pct >= 25:
            badge = "Aficionado Curioso 🧭"
        else:
            badge = "Novato 🔰"

        header = (
            f"Progreso de coleccionista: **{total_owned}/{total_possible} objetos** ({global_pct}%)\n"
            f"Rango: **{badge}**\n\n"
        )
        if notice:
            header = f"{notice}\n\n{header}"

        # Agrupar secciones respetando el límite de longitud de discord
        pages = []
        current_page = header
        for sec in sections:
            if len(current_page) + len(sec) + 2 > 3500 and current_page != header:
                pages.append(current_page)
                current_page = sec
            else:
                current_page += sec + "\n"
        pages.append(current_page)
        return pages

    async def _send_galeria(self, target_ctx_or_int, usuario: Optional[discord.Member] = None):
        is_interaction = isinstance(target_ctx_or_int, discord.Interaction)
        guild = target_ctx_or_int.guild
        author = target_ctx_or_int.user if is_interaction else target_ctx_or_int.author

        async def _reply(content=None, *, embed=None, view=None, ephemeral=False):
            if is_interaction:
                if target_ctx_or_int.response.is_done():
                    await target_ctx_or_int.followup.send(content=content, embed=embed, view=view, ephemeral=ephemeral)
                else:
                    await target_ctx_or_int.response.send_message(content=content, embed=embed, view=view, ephemeral=ephemeral)
            else:
                await target_ctx_or_int.send(content=content, embed=embed, view=view)

        if not guild:
            await _reply("Este comando solo se puede usar en un servidor.", ephemeral=True)
            return

        target = usuario or author
        gid, uid = str(guild.id), str(target.id)

        notice = ""
        if target.id == author.id:
            newly_claimed, reward_total = await self.claim_completed_collections(gid, uid)
            if reward_total > 0:
                col_names = ", ".join(newly_claimed)
                reward_fmt = f"{reward_total:,}".replace(",", ".")
                notice = (
                    f"🎉 **¡Felicidades!** Has completado: **{col_names}**.\n"
                    f"Has recibido **{reward_fmt} 🪙 nexocoins**."
                )

        pages = await self.build_gallery_pages(gid, uid, notice)
        avatar_url = target.display_avatar.url if target.display_avatar else None
        view = GalleryPaginationView(author.id, pages, target.display_name, avatar_url)
        await _reply(embed=view.build_embed(), view=view)

    @commands.command(name="galeria")
    async def galeria(self, ctx: commands.Context, usuario: Optional[discord.Member] = None):
        """Muestra la vitrina de coleccionista y trofeos."""
        await self._send_galeria(ctx, usuario)

    @app_commands.command(
        name="galeria",
        description="Vitrina de coleccionista y trofeos de Nexo",
    )
    @app_commands.describe(usuario="Ver la vitrina de otro miembro")
    async def galeria_slash(self, interaction: discord.Interaction, usuario: Optional[discord.Member] = None):
        await self._send_galeria(interaction, usuario)


async def setup(bot: commands.Bot):
    await bot.add_cog(Galeria(bot))
