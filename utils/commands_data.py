"""
Dabot Commands Catalog Data
Centralized structured metadata of all Dabot commands for help page, API, and dashboard.
"""
from __future__ import annotations

CATEGORIES = [
    {"id": "all", "name": "Todos", "icon": "fa-layer-group", "color": "#00ff88", "description": "Catálogo completo de todos los comandos de Dabot"},
    {"id": "langosta", "name": "Economía Langosta", "icon": "fa-shrimp", "color": "#fb923c", "description": "Sistema económico nativo con billetera, banco, mercado P2P, subastas y bandas"},
    {"id": "musica", "name": "Música & Hi-Fi", "icon": "fa-music", "color": "#1DB954", "description": "Reproductor de audio de alta fidelidad (384kbps), letras sincronizadas LRCLIB y Multi-Bot"},
    {"id": "ia", "name": "Inteligencia Artificial", "icon": "fa-brain", "color": "#a855f7", "description": "Chatbot conversacional con Gemini 2.5 Flash, Groq, generación de imágenes y resúmenes"},
    {"id": "moderacion", "name": "Seguridad & Anti-Raid", "icon": "fa-shield-halved", "color": "#ef4444", "description": "Protocolos de pánico, cuarentena, detección de cuentas hackeadas y moderación"},
    {"id": "tickets", "name": "Tickets & Soporte", "icon": "fa-ticket", "color": "#06b6d4", "description": "Canales de soporte privados, paneles con botones y transcripciones web"},
    {"id": "onboarding", "name": "Verificación & Roles", "icon": "fa-user-check", "color": "#3b82f6", "description": "Filtro web anti-multicuentas, roles por reacción y tarjetas de bienvenida"},
    {"id": "niveles", "name": "Niveles & Social", "icon": "fa-trophy", "color": "#eab308", "description": "XP por texto y voz, tarjetas de rango personalizadas, perfiles y logros"},
    {"id": "juegos", "name": "Arcade & Minijuegos", "icon": "fa-gamepad", "color": "#ec4899", "description": "Tragaperras, 21 blackjack, ruleta, dados, carreras, crash globo, cartas y duelos"},
    {"id": "utilidad", "name": "Servidor & Utilidad", "icon": "fa-wrench", "color": "#64748b", "description": "Copias de seguridad del servidor, estadísticas, avatares y herramientas útiles"},
]

COMMANDS = [
    # ══════════════════════════════════════════════════════════════════════
    #  ECONOMÍA LANGOSTA 🦞
    # ══════════════════════════════════════════════════════════════════════
    {
        "id": "eco-balance",
        "name": "/eco balance",
        "aliases": ["!balance", "!dinero", "!bal"],
        "category": "langosta",
        "type": "Híbrido",
        "badge": "🦞 Langosta",
        "short": "Consulta tu saldo de langostitas y patrimonio neto",
        "description": "Muestra tu balance económico desglosado: langostitas en billetera (mano), fondos depositados en el banco, patrimonio neto total y posición en el ranking del servidor.",
        "syntax": "/eco balance [usuario]",
        "params": [
            {"name": "usuario", "type": "Usuario", "required": False, "desc": "Miembro a consultar (por defecto tu propio saldo)"}
        ],
        "examples": ["/eco balance", "/eco balance usuario:@Davito"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "eco-daily",
        "name": "/eco daily",
        "aliases": ["!daily"],
        "category": "langosta",
        "type": "Híbrido",
        "badge": "🦞 Langosta",
        "short": "Reclama tu recompensa diaria de langostitas",
        "description": "Otorga tu sueldo diario de langostitas cada 24 horas. Los servidores con Dabot Premium activo reciben un +25% de bonus automático en cada recolección.",
        "syntax": "/eco daily",
        "params": [],
        "examples": ["/eco daily"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "eco-work",
        "name": "/eco work",
        "aliases": ["!work", "!trabajar"],
        "category": "langosta",
        "type": "Híbrido",
        "badge": "🦞 Langosta",
        "short": "Trabaja en tu empleo para ganar langostitas",
        "description": "Ejecuta una jornada laboral en tu profesión asignada. A mayor nivel de empleo y constancia, mayor será la remuneración obtenida. Incluye +25% de bonus en servidores Premium.",
        "syntax": "/eco work",
        "params": [],
        "examples": ["/eco work"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "eco-pay",
        "name": "/eco pay",
        "aliases": ["!pay", "!transferir"],
        "category": "langosta",
        "type": "Híbrido",
        "badge": "🦞 Langosta",
        "short": "Transfiere langostitas de tu saldo a otro miembro",
        "description": "Envía una suma de langostitas directamente desde tu billetera a la mano de otro miembro del servidor de forma instantánea y segura.",
        "syntax": "/eco pay <usuario> <cantidad>",
        "params": [
            {"name": "usuario", "type": "Usuario", "required": True, "desc": "Destinatario de la transferencia"},
            {"name": "cantidad", "type": "Número", "required": True, "desc": "Número de langostitas a enviar (mínimo 1)"}
        ],
        "examples": ["/eco pay usuario:@Amigo cantidad:500"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "eco-deposit",
        "name": "/eco deposit",
        "aliases": ["!dep", "!depositar"],
        "category": "langosta",
        "type": "Híbrido",
        "badge": "🦞 Langosta",
        "short": "Ingresa langostitas en tu cuenta bancaria protegida",
        "description": "Guarda tus langostitas en el banco de Dabot. Las langostitas depositadas están 100% protegidas contra asaltos y robos de otros usuarios.",
        "syntax": "/eco deposit <cantidad|all>",
        "params": [
            {"name": "cantidad", "type": "Número o 'all'", "required": True, "desc": "Cantidad exacta o 'all' para depositar todo"}
        ],
        "examples": ["/eco deposit cantidad:1000", "/eco deposit cantidad:all"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "eco-withdraw",
        "name": "/eco withdraw",
        "aliases": ["!with", "!retirar"],
        "category": "langosta",
        "type": "Híbrido",
        "badge": "🦞 Langosta",
        "short": "Retira fondos de tu cuenta bancaria a tu mano",
        "description": "Saca langostitas de tu banco para poder utilizarlas en compras de la tienda, juegos arcade o transferencias a otros usuarios.",
        "syntax": "/eco withdraw <cantidad|all>",
        "params": [
            {"name": "cantidad", "type": "Número o 'all'", "required": True, "desc": "Cantidad a retirar a la mano"}
        ],
        "examples": ["/eco withdraw cantidad:250", "/eco withdraw cantidad:all"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "eco-leaderboard",
        "name": "/eco leaderboard",
        "aliases": ["!rich", "!baltop", "!topdinero"],
        "category": "langosta",
        "type": "Híbrido",
        "badge": "🦞 Langosta",
        "short": "Clasificación de los magnates del servidor",
        "description": "Muestra el Top 10 de miembros con mayor capital económico acumulado en el servidor y tu posición personal en el ranking.",
        "syntax": "/eco leaderboard",
        "params": [],
        "examples": ["/eco leaderboard"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "mercado",
        "name": "/mercado",
        "aliases": ["!market"],
        "category": "langosta",
        "type": "Slash",
        "badge": "🦞 Langosta",
        "short": "Mercado P2P entre usuarios de la comunidad",
        "description": "Portal de compra y venta libre entre miembros. Permite publicar ofertas de ítems, objetos consumibles y cartas coleccionables fijando tu propio precio.",
        "syntax": "/mercado <ver|vender|comprar>",
        "params": [
            {"name": "accion", "type": "Subcomando", "required": True, "desc": "Acción a realizar en el mercado"}
        ],
        "examples": ["/mercado ver", "/mercado vender item:Pico_Diamante precio:2500"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "tienda",
        "name": "/tienda",
        "aliases": ["!shop"],
        "category": "langosta",
        "type": "Slash",
        "badge": "🦞 Langosta",
        "short": "Tienda oficial comunitaria de artículos",
        "description": "Catálogo de artículos oficiales configurados por el servidor: multiplicadores de XP, potenciadores de trabajo, escudos contra asaltos y cosméticos.",
        "syntax": "/tienda <ver|comprar>",
        "params": [
            {"name": "item", "type": "Texto", "required": False, "desc": "Nombre o ID del artículo a adquirir"}
        ],
        "examples": ["/tienda ver", "/tienda comprar item:Escudo_Titanio"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "roleshop",
        "name": "/roles tienda",
        "aliases": ["/roleshop", "!roleshop"],
        "category": "langosta",
        "type": "Slash",
        "badge": "🦞 Langosta",
        "short": "Tienda de roles comprables con langostitas",
        "description": "Permite a los miembros canjear roles de Discord cosméticos o de estatus a cambio de langostitas conseguidas participando en la comunidad.",
        "syntax": "/roles tienda <list|buy|add|remove>",
        "params": [
            {"name": "role", "type": "Rol", "required": False, "desc": "Rol a comprar o gestionar en la tienda"}
        ],
        "examples": ["/roles tienda list", "/roles tienda buy role:@VIP"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "subasta",
        "name": "/subasta",
        "aliases": ["!subasta"],
        "category": "langosta",
        "type": "Slash",
        "badge": "🦞 Langosta",
        "short": "Subastas de ítems y cartas en tiempo real",
        "description": "Inicia una puja abierta de un artículo de tu inventario durante un tiempo fijado o puja langostitas por lotes activos de otros jugadores.",
        "syntax": "/subasta <crear|pujar|ver>",
        "params": [
            {"name": "subcomando", "type": "Subcomando", "required": True, "desc": "crear, pujar o ver"}
        ],
        "examples": ["/subasta ver", "/subasta pujar id:4 monto:1200"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "trading",
        "name": "/trading",
        "aliases": ["!trade"],
        "category": "langosta",
        "type": "Slash",
        "badge": "🦞 Langosta",
        "short": "Bolsa de valores y criptoactivos simulados",
        "description": "Mercado bursátil dinámico con precios fluctuantes. Invierte langostitas comprando acciones o criptodivisas virtuales y véndelas en el momento oportuno.",
        "syntax": "/trading <buy|sell|portfolio|market>",
        "params": [
            {"name": "simbolo", "type": "Texto", "required": False, "desc": "Símbolo del activo (ej: BTC, ETH, LANG)"},
            {"name": "cantidad", "type": "Número", "required": False, "desc": "Unidades a comprar o vender"}
        ],
        "examples": ["/trading market", "/trading buy simbolo:LANG cantidad:5"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "mineria",
        "name": "/mineria",
        "aliases": ["!minar"],
        "category": "langosta",
        "type": "Slash",
        "badge": "🦞 Langosta",
        "short": "Minería virtual de langostitas y criptomonedas",
        "description": "Extrae recursos minerales y langostitas. Mejora tu equipo minero con tarjetas gráficas virtuales y fuentes de energía para maximizar la tasa de extracción.",
        "syntax": "/mineria <minar|mejorar|stats>",
        "params": [],
        "examples": ["/mineria minar", "/mineria mejorar"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "asalto",
        "name": "/asalto",
        "aliases": ["!robar", "!rob"],
        "category": "langosta",
        "type": "Slash",
        "badge": "🦞 Langosta",
        "short": "Intenta robar langostitas de otro usuario",
        "description": "Planifica un asalto a la billetera de un miembro. Si tiene éxito obtendrás un porcentaje de sus langostitas en mano; si fracasa pagarás una multa o serás detenido por la policía.",
        "syntax": "/asalto <usuario>",
        "params": [
            {"name": "usuario", "type": "Usuario", "required": True, "desc": "Víctima objetivo del asalto"}
        ],
        "examples": ["/asalto usuario:@Victima"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "crimen",
        "name": "/crimen",
        "aliases": ["!crime"],
        "category": "langosta",
        "type": "Slash",
        "badge": "🦞 Langosta",
        "short": "Comete delitos clandestinos de alto riesgo",
        "description": "Realiza acciones fuera de la ley en el submundo de Dabot. Recompensas mayores que el trabajo tradicional pero con probabilidad de multas considerables.",
        "syntax": "/crimen",
        "params": [],
        "examples": ["/crimen"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "policia",
        "name": "/policia",
        "aliases": ["!policia"],
        "category": "langosta",
        "type": "Slash",
        "badge": "🦞 Langosta",
        "short": "Cuerpo de policía y seguridad ciudadana",
        "description": "Patrulla el servidor para frustrar asaltos ilegales, arrestar a criminales con recompensa por su captura y recibir salario oficial.",
        "syntax": "/policia <patrullar|arrestar>",
        "params": [],
        "examples": ["/policia patrullar"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "banda",
        "name": "/banda",
        "aliases": ["!gang"],
        "category": "langosta",
        "type": "Slash",
        "badge": "🦞 Langosta",
        "short": "Crea y gestiona una banda criminal organizada",
        "description": "Funda tu propia organización criminal con amigos, recluta integrantes, acumula fondos en la caja fuerte compartida y disputa el control de territorios del servidor.",
        "syntax": "/banda <crear|unirse|miembros|territorio>",
        "params": [
            {"name": "accion", "type": "Subcomando", "required": True, "desc": "crear, unirse, miembros, territorio"}
        ],
        "examples": ["/banda crear nombre:Los_Langostas", "/banda territorio"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "codigo-canjear",
        "name": "/codigo canjear",
        "aliases": ["!canjear", "/canjear"],
        "category": "langosta",
        "type": "Slash",
        "badge": "🎁 Promo",
        "short": "Canjea un código promocional por recompensas",
        "description": "Introduce una clave promocional creada por el staff del servidor para recibir langostitas, roles o ventajas especiales al instante.",
        "syntax": "/codigo canjear <codigo>",
        "params": [
            {"name": "codigo", "type": "Texto", "required": True, "desc": "Código alfanumérico a canjear"}
        ],
        "examples": ["/codigo canjear codigo:LANGOSTA2026"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "eco-propiedad",
        "name": "/propiedad",
        "aliases": ["/property", "!propiedad"],
        "category": "langosta",
        "type": "Slash",
        "badge": "🏠 Bienes Raíces",
        "short": "Compra, vende y gestiona propiedades con rentas pasivas",
        "description": "Adquiere apartamentos, locales comerciales o mansiones en el mercado inmobiliario de la comunidad para recolectar dividendos y rentas de langostitas cada día.",
        "syntax": "/propiedad <comprar|vender|lista|renta>",
        "params": [],
        "examples": ["/propiedad lista", "/propiedad renta"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "eco-banda",
        "name": "/banda",
        "aliases": ["/gang", "!banda"],
        "category": "langosta",
        "type": "Slash",
        "badge": "👥 Bandas",
        "short": "Crea o lidera tu propia organización delictiva",
        "description": "Funda una banda criminal, recluta miembros de tu servidor, gestiona la bóveda común y disputa el control de territorios y reputación urbana.",
        "syntax": "/banda <crear|info|miembros|depositar>",
        "params": [
            {"name": "accion", "type": "Subcomando", "required": True, "desc": "crear, info, invitar, depositar"}
        ],
        "examples": ["/banda crear nombre:LosLobos", "/banda info"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "eco-asalto",
        "name": "/asalto",
        "aliases": ["/heist", "!asalto"],
        "category": "langosta",
        "type": "Slash",
        "badge": "🔫 Atracos",
        "short": "Inicia un atraco multitudinario coordinado",
        "description": "Organiza a tu banda o tripulación para asaltar el banco central del servidor. Los participantes comparten el botín en caso de éxito o sufren multas y prisión si la policía interviene.",
        "syntax": "/asalto banco",
        "params": [],
        "examples": ["/asalto banco"],
        "permissions": "Todos (Banda activa)",
        "premium": False
    },
    {
        "id": "eco-policia",
        "name": "/policia",
        "aliases": ["/police"],
        "category": "langosta",
        "type": "Slash",
        "badge": "👮 Policía",
        "short": "Trabaja como oficial de policía protegiendo la economía",
        "description": "Alístate en las fuerzas del orden para patrullar las calles, arrestar a miembros que cometan crímenes o asaltos y cobrar recompensas oficiales por ley.",
        "syntax": "/policia <patrullar|arrestar|placa>",
        "params": [],
        "examples": ["/policia patrullar"],
        "permissions": "Todos",
        "premium": False
    },

    # ══════════════════════════════════════════════════════════════════════
    #  MÚSICA & HI-FI 🎵
    # ══════════════════════════════════════════════════════════════════════
    {
        "id": "play",
        "name": "/play",
        "aliases": ["!play", "!p", "!reproducir"],
        "category": "musica",
        "type": "Híbrido",
        "badge": "⚡ Hi-Fi 384k",
        "short": "Reproduce música con audio de estudio y autocompletado",
        "description": "Reproduce canciones o playlists desde YouTube, Spotify, SoundCloud, Apple Music o búsqueda por texto. Utiliza transcodificación SoX de 28 bits, reloj estabilizador de jitter y soporte de hasta 384 kbps.",
        "syntax": "/play <cancion>",
        "params": [
            {"name": "cancion", "type": "Texto o Enlace", "required": True, "desc": "Nombre de la pista, artista o URL (YouTube, Spotify, etc.)"}
        ],
        "examples": ["/play cancion:Bohemian Rhapsody Queen", "/play cancion:https://open.spotify.com/track/..."],
        "permissions": "Conectado a voz",
        "premium": False
    },
    {
        "id": "musica-letra",
        "name": "/musica letra",
        "aliases": ["!letra", "!lyrics", "/lyrics"],
        "category": "musica",
        "type": "Híbrido",
        "badge": "📜 LRCLIB",
        "short": "Muestra letras sincronizadas y completas con paginador",
        "description": "Proveedor nativo conectado a la base de datos de LRCLIB (con fallback a Lyrics.ovh). Sanitiza nombres de YouTube automáticamente y despliega la letra en un embed interactivo con paginador táctil.",
        "syntax": "/musica letra [cancion]",
        "params": [
            {"name": "cancion", "type": "Texto", "required": False, "desc": "Canción a consultar (por defecto la que está sonando)"}
        ],
        "examples": ["/musica letra", "/musica letra cancion:Numb Linkin Park"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "musica-queue",
        "name": "/musica queue",
        "aliases": ["!queue", "!q", "!cola"],
        "category": "musica",
        "type": "Híbrido",
        "badge": "🎵 Audio",
        "short": "Muestra la lista de espera de reproducción",
        "description": "Muestra las canciones añadidas a la cola con sus respectivas duraciones, título del artista y el usuario que las solicitó.",
        "syntax": "/musica queue",
        "params": [],
        "examples": ["/musica queue"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "musica-skip",
        "name": "/musica skip",
        "aliases": ["!skip", "!s", "!next"],
        "category": "musica",
        "type": "Híbrido",
        "badge": "🎵 Audio",
        "short": "Salta a la siguiente canción de la cola",
        "description": "Pasa inmediatamente a la siguiente pista disponible en la cola de reproducción.",
        "syntax": "/musica skip",
        "params": [],
        "examples": ["/musica skip"],
        "permissions": "Mismo canal de voz",
        "premium": False
    },
    {
        "id": "musica-pause",
        "name": "/musica pause",
        "aliases": ["!pause", "!pausar"],
        "category": "musica",
        "type": "Híbrido",
        "badge": "🎵 Audio",
        "short": "Pausa la reproducción en curso",
        "description": "Pausa momentáneamente la pista actual manteniendo el punto de reproducción exacto sin desconectar el bot.",
        "syntax": "/musica pause",
        "params": [],
        "examples": ["/musica pause"],
        "permissions": "Mismo canal de voz",
        "premium": False
    },
    {
        "id": "musica-resume",
        "name": "/musica resume",
        "aliases": ["!resume", "!reanudar"],
        "category": "musica",
        "type": "Híbrido",
        "badge": "🎵 Audio",
        "short": "Reanuda la pista que estaba pausada",
        "description": "Continúa la reproducción desde el segundo en el que se pausó.",
        "syntax": "/musica resume",
        "params": [],
        "examples": ["/musica resume"],
        "permissions": "Mismo canal de voz",
        "premium": False
    },
    {
        "id": "musica-stop",
        "name": "/musica stop",
        "aliases": ["!stop", "!parar"],
        "category": "musica",
        "type": "Híbrido",
        "badge": "🎵 Audio",
        "short": "Detiene la música, vacía la cola y sale del canal",
        "description": "Finaliza por completo la sesión de audio en el canal de voz actual y resetea la cola de pistas.",
        "syntax": "/musica stop",
        "params": [],
        "examples": ["/musica stop"],
        "permissions": "Mismo canal de voz",
        "premium": False
    },
    {
        "id": "musica-loop",
        "name": "/musica loop",
        "aliases": ["!loop", "!repetir"],
        "category": "musica",
        "type": "Híbrido",
        "badge": "🎵 Audio",
        "short": "Repite la canción actual o la cola entera",
        "description": "Conmuta entre modo sin repetición ('off'), repetición en bucle de la pista en curso ('track') o bucle continuo de toda la cola ('queue').",
        "syntax": "/musica loop <off|track|queue>",
        "params": [
            {"name": "modo", "type": "Elección", "required": True, "desc": "off, track o queue"}
        ],
        "examples": ["/musica loop modo:track", "/musica loop modo:queue"],
        "permissions": "Mismo canal de voz",
        "premium": False
    },
    {
        "id": "musica-shuffle",
        "name": "/musica shuffle",
        "aliases": ["!shuffle", "!mezclar"],
        "category": "musica",
        "type": "Híbrido",
        "badge": "🎵 Audio",
        "short": "Mezcla aleatoriamente las canciones de la cola",
        "description": "Reordena de forma pseudoaleatoria todas las pistas que se encuentran en espera para una experiencia variada.",
        "syntax": "/musica shuffle",
        "params": [],
        "examples": ["/musica shuffle"],
        "permissions": "Mismo canal de voz",
        "premium": False
    },
    {
        "id": "musica-np",
        "name": "/musica nowplaying",
        "aliases": ["!np", "/fm np"],
        "category": "musica",
        "type": "Híbrido",
        "badge": "🎵 Audio",
        "short": "Tarjeta Now Playing interactiva con controles táctiles",
        "description": "Envía una tarjeta con el título actual, artista, barra de progreso en vivo y botones Discord para pausar, saltar, letra y bucle sin escribir comandos.",
        "syntax": "/musica nowplaying",
        "params": [],
        "examples": ["/musica nowplaying", "/fm np"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "multi-bot-dj",
        "name": "Dabot's DJ Multi-Bot",
        "aliases": ["Delegación IPC"],
        "category": "musica",
        "type": "Automático",
        "badge": "🤖 Multi-Bot",
        "short": "Reproducción simultánea en múltiples canales de voz",
        "description": "Si Dabot normal ya está sonando en un canal de voz y otro usuario pide música en un canal diferente, Dabot delega la petición automáticamente al bot alternativo Dabot's DJ sin interrumpir nada.",
        "syntax": "Automático al usar /play en un segundo canal",
        "params": [],
        "examples": ["Pedir /play mientras Dabot suena en otra sala"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "music-djs",
        "name": "/util djs",
        "aliases": ["/util djs fleet"],
        "category": "musica",
        "type": "Slash",
        "badge": "🎧 Multi-Bot DJ",
        "short": "Consulta el estado y disponibilidad de los bots Dabot DJ",
        "description": "Muestra el estado de la flota de bots auxiliares de música (Dabot DJ 1, 2, 3 y 4), indicando qué canales de voz están ocupando o si están libres para reproducir en múltiples salas simultáneamente.",
        "syntax": "/util djs",
        "params": [],
        "examples": ["/util djs"],
        "permissions": "Todos",
        "premium": False
    },

    # ══════════════════════════════════════════════════════════════════════
    #  INTELIGENCIA ARTIFICIAL 🧠
    # ══════════════════════════════════════════════════════════════════════
    {
        "id": "ai-mention",
        "name": "@Dabot <mensaje>",
        "aliases": ["Mención directa", "Responder a Dabot"],
        "category": "ia",
        "type": "Mención",
        "badge": "🧠 Gemini 2.5",
        "short": "Habla con Dabot con memoria conversacional continua",
        "description": "Menciona a Dabot o responde a cualquiera de sus mensajes para interactuar con la IA de última generación. Conserva memoria a largo plazo de tus gustos, contexto de canales y búsqueda en internet.",
        "syntax": "@Dabot <tu consulta o mensaje>",
        "params": [
            {"name": "mensaje", "type": "Texto", "required": True, "desc": "Lo que quieras preguntar o hablar"}
        ],
        "examples": ["@Dabot ¿qué opinas de la inteligencia artificial?", "@Dabot recuérdame que mañana tengo examen"],
        "permissions": "Todos (Requiere IA activa)",
        "premium": True
    },
    {
        "id": "ai-chat",
        "name": "/ai chat",
        "aliases": ["/chat"],
        "category": "ia",
        "type": "Slash",
        "badge": "🧠 IA",
        "short": "Consulta conversacional estructurada a la IA",
        "description": "Formula preguntas complejas, traducciones o resolución de dudas técnicas directamente mediante comando slash.",
        "syntax": "/ai chat <mensaje>",
        "params": [
            {"name": "mensaje", "type": "Texto", "required": True, "desc": "Pregunta o instrucción para la IA"}
        ],
        "examples": ["/ai chat mensaje:Explícame la teoría de la relatividad de forma sencilla"],
        "permissions": "Todos (IA activa)",
        "premium": True
    },
    {
        "id": "ai-draw",
        "name": "/ai draw",
        "aliases": ["/ai imagine", "!dibujar"],
        "category": "ia",
        "type": "Slash",
        "badge": "🎨 Imagen IA",
        "short": "Genera ilustraciones artísticas en alta definición",
        "description": "Transforma descripciones en texto en ilustraciones digitales generadas por inteligencia artificial artística.",
        "syntax": "/ai draw <prompt>",
        "params": [
            {"name": "prompt", "type": "Texto", "required": True, "desc": "Descripción detallada de la imagen a crear"}
        ],
        "examples": ["/ai draw prompt:Una langosta astronauta con traje espacial explorando Marte, estilo anime cyberpunk"],
        "permissions": "Todos (IA activa)",
        "premium": True
    },
    {
        "id": "ai-memory",
        "name": "/ai memory",
        "aliases": ["!memoria"],
        "category": "ia",
        "type": "Slash",
        "badge": "🧠 Memoria",
        "short": "Consulta o borra los recuerdos aprendidos por la IA",
        "description": "Permite inspeccionar qué hechos o preferencias tuyas ha aprendido Dabot para responderte mejor, o reiniciar tu historial de recuerdos cuando desees.",
        "syntax": "/ai memory <ver|olvidar>",
        "params": [
            {"name": "accion", "type": "Subcomando", "required": True, "desc": "ver u olvidar"}
        ],
        "examples": ["/ai memory ver", "/ai memory olvidar"],
        "permissions": "Todos",
        "premium": True
    },
    {
        "id": "resumen",
        "name": "/ai recap",
        "aliases": ["/ai tldr", "!resumen"],
        "category": "ia",
        "type": "Slash",
        "badge": "📝 Resumen IA",
        "short": "Resume los últimos mensajes del canal en puntos clave",
        "description": "Lee el historial reciente del canal de texto y sintetiza las discusiones en un resumen ejecutivo claro y fácil de leer.",
        "syntax": "/ai recap [horas] [mensajes] [privado]",
        "params": [
            {"name": "mensajes", "type": "Número (10-200)", "required": False, "desc": "Número de mensajes a analizar (por defecto 60)"}
        ],
        "examples": ["/ai recap", "/ai recap mensajes:100"],
        "permissions": "Todos",
        "premium": True
    },
    {
        "id": "aimod-scan",
        "name": "/security aimod",
        "aliases": ["/aimod", "!aimod"],
        "category": "ia",
        "type": "Slash",
        "badge": "🛡️ Moderación IA",
        "short": "Moderación predictiva de toxicidad con inteligencia artificial",
        "description": "Configura y supervisa la detección de toxicidad, enlaces sospechosos y conflictos mediante inteligencia artificial.",
        "syntax": "/security aimod <enable|disable|status>",
        "params": [],
        "examples": ["/security aimod status", "/security aimod enable channel:#mod-logs"],
        "permissions": "Administrador",
        "premium": True
    },

    # ══════════════════════════════════════════════════════════════════════
    #  SEGURIDAD, MODERACIÓN & ANTI-RAID 🛡️
    # ══════════════════════════════════════════════════════════════════════
    {
        "id": "panic",
        "name": "/security antiraid panic",
        "aliases": ["/security antiraid", "!panic"],
        "category": "moderacion",
        "type": "Slash",
        "badge": "🚨 Anti-Raid",
        "short": "Protocolo de pánico instantáneo ante ataques masivos",
        "description": "Blindaje de emergencia ante raids: bloquea canales vulnerables y activa el modo de contención inmediatamente.",
        "syntax": "/security antiraid panic",
        "params": [],
        "examples": ["/security antiraid panic"],
        "permissions": "Gestionar Servidor",
        "premium": False
    },
    {
        "id": "lockdown",
        "name": "/security antiraid lockdown",
        "aliases": ["!lockdown", "!cerrarcanal"],
        "category": "moderacion",
        "type": "Slash",
        "badge": "🛡️ Mod",
        "short": "Bloquea el envío de mensajes en el servidor",
        "description": "Revoca de inmediato el permiso de escritura para contener spam masivo o incursiones.",
        "syntax": "/security antiraid lockdown [tiempo] [motivo]",
        "params": [
            {"name": "tiempo", "type": "Texto", "required": False, "desc": "Duración del bloqueo (ej. 10, 15m, 1h)"}
        ],
        "examples": ["/security antiraid lockdown tiempo:15m"],
        "permissions": "Gestionar Servidor",
        "premium": False
    },
    {
        "id": "unlock",
        "name": "/security antiraid unlock",
        "aliases": ["!unlock", "!abrircanal"],
        "category": "moderacion",
        "type": "Slash",
        "badge": "🛡️ Mod",
        "short": "Desbloquea canales previamente cerrados",
        "description": "Restaura los permisos normales de escritura para los miembros una vez controlada la situación de emergencia.",
        "syntax": "/security antiraid unlock",
        "params": [],
        "examples": ["/security antiraid unlock"],
        "permissions": "Gestionar Servidor",
        "premium": False
    },
    {
        "id": "quarantine",
        "name": "/security quarantine",
        "aliases": ["!cuarentena"],
        "category": "moderacion",
        "type": "Slash",
        "badge": "🛡️ Mod",
        "short": "Aísla a un usuario en cuarentena preventiva",
        "description": "Configura la cuarentena automática por antigüedad de cuenta o libera miembros manualmente.",
        "syntax": "/security quarantine <setup|disable|release>",
        "params": [
            {"name": "role", "type": "Rol", "required": False, "desc": "Rol de cuarentena"},
            {"name": "min_age_days", "type": "Número", "required": False, "desc": "Antigüedad mínima en días"}
        ],
        "examples": ["/security quarantine setup role:@Cuarentena min_age_days:7"],
        "permissions": "Administrador",
        "premium": False
    },
    {
        "id": "radar",
        "name": "/security radar",
        "aliases": ["!radar"],
        "category": "moderacion",
        "type": "Slash",
        "badge": "🛡️ Seguridad",
        "short": "Detección de cuentas hackeadas y enlaces Nitro trampa",
        "description": "Monitoriza la base de datos comunitaria de estafas de phishing conocidas (Nitro gratis, MrBeast, Steam scams) y neutraliza el envío de enlaces fraudulentos.",
        "syntax": "/security radar <status|stats|toggle|inspect|block_domain>",
        "params": [],
        "examples": ["/security radar status"],
        "permissions": "Gestionar Servidor",
        "premium": False
    },
    {
        "id": "mod-ban",
        "name": "/mod ban",
        "aliases": ["!ban"],
        "category": "moderacion",
        "type": "Slash",
        "badge": "🛡️ Mod",
        "short": "Banea permanentemente a un infractor con registro",
        "description": "Expulsa a un usuario de forma permanente, borra sus mensajes recientes opcionalmente y crea un caso oficial en la mesa de moderación web.",
        "syntax": "/mod ban <usuario> <razon> [borrar_dias]",
        "params": [
            {"name": "usuario", "type": "Usuario o ID", "required": True, "desc": "Miembro o ID a banear"},
            {"name": "razon", "type": "Texto", "required": True, "desc": "Motivo obligatorio para el caso"},
            {"name": "borrar_dias", "type": "Número (0-7)", "required": False, "desc": "Días de historial a eliminar"}
        ],
        "examples": ["/mod ban usuario:@Troll razon:Incursión e insultos graves borrar_dias:1"],
        "permissions": "Banear Miembros",
        "premium": False
    },
    {
        "id": "mod-kick",
        "name": "/mod kick",
        "aliases": ["!kick"],
        "category": "moderacion",
        "type": "Slash",
        "badge": "🛡️ Mod",
        "short": "Expulsa a un miembro del servidor",
        "description": "Expulsa a un usuario del servidor registrando la sanción formal. El usuario podrá volver a unirse mediante una invitación válida.",
        "syntax": "/mod kick <usuario> <razon>",
        "params": [
            {"name": "usuario", "type": "Usuario", "required": True, "desc": "Miembro a expulsar"},
            {"name": "razon", "type": "Texto", "required": True, "desc": "Motivo de la expulsión"}
        ],
        "examples": ["/mod kick usuario:@Usuario razon:Conducta inapropiada reiterada"],
        "permissions": "Expulsar Miembros",
        "premium": False
    },
    {
        "id": "mod-timeout",
        "name": "/mod timeout",
        "aliases": ["!timeout", "!mute", "!aislar"],
        "category": "moderacion",
        "type": "Slash",
        "badge": "🛡️ Mod",
        "short": "Aísla y silencia temporalmente a un miembro",
        "description": "Impide que el usuario envíe mensajes en canales de texto o hable en canales de voz por el tiempo estipulado (desde 60 segundos hasta 28 días).",
        "syntax": "/mod timeout <usuario> <duracion> <razon>",
        "params": [
            {"name": "usuario", "type": "Usuario", "required": True, "desc": "Miembro a silenciar"},
            {"name": "duracion", "type": "Tiempo (ej: 10m, 1h, 1d)", "required": True, "desc": "Duración del aislamiento"},
            {"name": "razon", "type": "Texto", "required": True, "desc": "Motivo de la sanción"}
        ],
        "examples": ["/mod timeout usuario:@Spammer duracion:30m razon:Spam continuo en general"],
        "permissions": "Moderar Miembros",
        "premium": False
    },
    {
        "id": "mod-warn",
        "name": "/mod warn",
        "aliases": ["!warn", "!advertir"],
        "category": "moderacion",
        "type": "Slash",
        "badge": "🛡️ Mod",
        "short": "Aplica una advertencia formal con escalado",
        "description": "Registra una sanción de advertencia en el historial del usuario. El sistema de escalado aplica timeouts automáticos al alcanzar el umbral configurado (ej: 3 advertencias).",
        "syntax": "/mod warn <usuario> <razon>",
        "params": [
            {"name": "usuario", "type": "Usuario", "required": True, "desc": "Miembro a advertir"},
            {"name": "razon", "type": "Texto", "required": True, "desc": "Motivo de la advertencia"}
        ],
        "examples": ["/mod warn usuario:@Miembro razon:Uso de mayúsculas excesivas tras aviso verbal"],
        "permissions": "Moderar Miembros",
        "premium": False
    },
    {
        "id": "mod-clear",
        "name": "/mod clear",
        "aliases": ["!clear", "!purge"],
        "category": "moderacion",
        "type": "Slash",
        "badge": "🛡️ Mod",
        "short": "Eliminación masiva de mensajes con filtros",
        "description": "Elimina entre 1 y 100 mensajes recientes del canal de texto. Puede filtrarse opcionalmente por usuario específico, solo bots o solo mensajes con enlaces.",
        "syntax": "/mod clear <cantidad> [usuario]",
        "params": [
            {"name": "cantidad", "type": "Número (1-100)", "required": True, "desc": "Cantidad de mensajes a suprimir"},
            {"name": "usuario", "type": "Usuario", "required": False, "desc": "Filtrar únicamente mensajes de este autor"}
        ],
        "examples": ["/mod clear cantidad:25", "/mod clear cantidad:50 usuario:@Spammer"],
        "permissions": "Gestionar Mensajes",
        "premium": False
    },
    {
        "id": "snipe",
        "name": "/snipe",
        "aliases": ["!snipe"],
        "category": "moderacion",
        "type": "Slash",
        "badge": "🛡️ Auditoría",
        "short": "Recupera el último mensaje eliminado en el canal",
        "description": "Muestra el texto, autor y fecha del mensaje borrado más reciente en el canal para facilitar la labor de los moderadores ante eliminaciones rápidas.",
        "syntax": "/snipe",
        "params": [],
        "examples": ["/snipe"],
        "permissions": "Gestionar Mensajes",
        "premium": False
    },
    {
        "id": "antinuke",
        "name": "/security antinuke",
        "aliases": ["!antinuke"],
        "category": "moderacion",
        "type": "Slash",
        "badge": "🛡️ Protección",
        "short": "Protección contra destrucción masiva del servidor",
        "description": "Establece límites de velocidad por minuto para la creación o eliminación de roles, canales, webhooks o expulsiones masivas.",
        "syntax": "/security antinuke <setup|toggle|status|logs>",
        "params": [],
        "examples": ["/security antinuke status"],
        "permissions": "Administrador",
        "premium": False
    },
    {
        "id": "mod-apelar",
        "name": "/apelar",
        "aliases": ["/appeal"],
        "category": "moderacion",
        "type": "Slash",
        "badge": "🛡️ Moderación",
        "short": "Envía una apelación formal sobre una sanción activa",
        "description": "Abre un formulario guiado para presentar tu apelación sobre un baneo, expulsión, warn o aislamiento. El equipo de staff revisa tu solicitud y recibirás una notificación privada cuando sea resuelta.",
        "syntax": "/apelar [caso]",
        "params": [
            {"name": "caso", "type": "Número", "required": False, "desc": "ID de la infracción a apelar"}
        ],
        "examples": ["/apelar", "/apelar caso:42"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "mod-sanciones",
        "name": "/sanciones",
        "aliases": ["/infractions"],
        "category": "moderacion",
        "type": "Slash",
        "badge": "🛡️ Moderación",
        "short": "Consulta el historial de sanciones y su estado",
        "description": "Lista las sanciones recibidas (advertencias, aislamientos, expulsiones) en los servidores donde está Dabot, con el motivo, moderador responsable y si han sido apeladas o resueltas.",
        "syntax": "/sanciones [usuario]",
        "params": [
            {"name": "usuario", "type": "Usuario", "required": False, "desc": "Usuario a consultar (solo staff para otros usuarios)"}
        ],
        "examples": ["/sanciones", "/sanciones usuario:@Davito"],
        "permissions": "Todos (propias) / Moderadores",
        "premium": False
    },
    {
        "id": "mod-appeals-list",
        "name": "/mod appeals",
        "aliases": ["/mod apelaciones"],
        "category": "moderacion",
        "type": "Slash",
        "badge": "🛡️ Moderación",
        "short": "Muestra la cola de apelaciones pendientes para el staff",
        "description": "Lista de forma efímera para los moderadores las solicitudes de apelación pendientes de revisión en el servidor, con el caso, usuario, motivo y tiempo transcurrido.",
        "syntax": "/mod appeals",
        "params": [],
        "examples": ["/mod appeals", "/mod apelaciones"],
        "permissions": "Expulsar Miembros / Administrador",
        "premium": False
    },

    # ══════════════════════════════════════════════════════════════════════
    #  TICKETS & SOPORTE 🎫
    # ══════════════════════════════════════════════════════════════════════
    {
        "id": "ticket-setup",
        "name": "/ticket setup",
        "aliases": ["!ticketsetup"],
        "category": "tickets",
        "type": "Slash",
        "badge": "🎫 Tickets",
        "short": "Despliega el panel interactivo de tickets con botones",
        "description": "Publica un embed personalizable con botones táctiles o menús de categorías (Soporte, Reportes, Dudas, Compras) para que los miembros abran tickets privados con 1 clic.",
        "syntax": "/ticket setup [canal]",
        "params": [
            {"name": "canal", "type": "Canal", "required": False, "desc": "Canal donde publicar el panel"}
        ],
        "examples": ["/ticket setup canal:#abrir-ticket"],
        "permissions": "Administrador",
        "premium": False
    },
    {
        "id": "ticket-close",
        "name": "/ticket close",
        "aliases": ["!close"],
        "category": "tickets",
        "type": "Slash",
        "badge": "🎫 Tickets",
        "short": "Cierra el ticket y genera una transcripción web",
        "description": "Cierra el canal de soporte actual, solicita confirmación, genera un archivo HTML con todos los mensajes y adjuntos, y lo envía al canal de logs del staff.",
        "syntax": "/ticket close [razon]",
        "params": [
            {"name": "razon", "type": "Texto", "required": False, "desc": "Motivo del cierre o resolución"}
        ],
        "examples": ["/ticket close razon:Consulta resuelta satisfactoriamente"],
        "permissions": "Creador o Staff",
        "premium": False
    },
    {
        "id": "ticket-transcript",
        "name": "/ticket transcript",
        "aliases": ["!transcript"],
        "category": "tickets",
        "type": "Slash",
        "badge": "🎫 Tickets",
        "short": "Genera el enlace web permanente de la conversación",
        "description": "Exporta la conversación completa del ticket a un documento web visual alojado de forma segura en Dabot para futuras consultas de auditoría.",
        "syntax": "/ticket transcript",
        "params": [],
        "examples": ["/ticket transcript"],
        "permissions": "Staff de Tickets",
        "premium": False
    },
    {
        "id": "ticket-add",
        "name": "/ticket add",
        "aliases": ["!add"],
        "category": "tickets",
        "type": "Slash",
        "badge": "🎫 Tickets",
        "short": "Añade a un miembro o rol al ticket actual",
        "description": "Concede permisos de lectura y escritura a un miembro o rol adicional dentro del canal de soporte privado.",
        "syntax": "/ticket add <usuario_o_rol>",
        "params": [
            {"name": "objetivo", "type": "Usuario o Rol", "required": True, "desc": "Miembro o rol a invitar al ticket"}
        ],
        "examples": ["/ticket add objetivo:@SoporteTecnico"],
        "permissions": "Staff de Tickets",
        "premium": False
    },

    # ══════════════════════════════════════════════════════════════════════
    #  VERIFICACIÓN & ONBOARDING ✅
    # ══════════════════════════════════════════════════════════════════════
    {
        "id": "verification-setup",
        "name": "/verification setup",
        "aliases": ["!verifysetup"],
        "category": "onboarding",
        "type": "Slash",
        "badge": "✅ Verificación",
        "short": "Configura el panel de verificación web con captcha",
        "description": "Publica el portal de verificación interactivo. Puede configurarse como verificación instantánea con botón o portal web con detección de proxies y multicuentas.",
        "syntax": "/verification setup [canal] [rol]",
        "params": [
            {"name": "canal", "type": "Canal", "required": False, "desc": "Canal de verificación"},
            {"name": "rol", "type": "Rol", "required": False, "desc": "Rol otorgado tras verificarse"}
        ],
        "examples": ["/verification setup canal:#verificate rol:@Miembro"],
        "permissions": "Administrador",
        "premium": False
    },
    {
        "id": "autoroles",
        "name": "/roles autoroles",
        "aliases": ["/rr", "!rr"],
        "category": "onboarding",
        "type": "Slash",
        "badge": "🎭 Roles",
        "short": "Crea paneles de auto-asignación de roles por botón o menú",
        "description": "Publica menús con botones o desplegables para que los miembros se asignen roles por sí mismos (género, edad, juegos, notificaciones o regiones).",
        "syntax": "/roles autoroles <botones|menu>",
        "params": [],
        "examples": ["/roles autoroles botones"],
        "permissions": "Gestionar Roles",
        "premium": False
    },
    {
        "id": "welcome",
        "name": "/welcome",
        "aliases": ["!bienvenida"],
        "category": "onboarding",
        "type": "Slash",
        "badge": "🖼️ Tarjetas",
        "short": "Configuración de tarjetas dinámicas de bienvenida",
        "description": "Activa y previsualiza las tarjetas gráficas generadas al entrar un usuario con su avatar recortado en círculo, nombre, contador de miembros y colores personalizados.",
        "syntax": "/welcome <test|canal|config>",
        "params": [],
        "examples": ["/welcome test", "/welcome canal:#bienvenidas"],
        "permissions": "Administrador",
        "premium": False
    },

    # ══════════════════════════════════════════════════════════════════════
    #  NIVELES & SOCIAL 📈
    # ══════════════════════════════════════════════════════════════════════
    {
        "id": "level-rank",
        "name": "/level rank",
        "aliases": ["!rank", "!nivel"],
        "category": "niveles",
        "type": "Híbrido",
        "badge": "📈 Niveles",
        "short": "Tarjeta gráfica con tu nivel, XP y progreso",
        "description": "Genera una tarjeta visual de alta calidad que ilustra tu nivel actual de actividad, experiencia acumulada en canales de texto y canales de voz, y el porcentaje hacia tu próximo rango.",
        "syntax": "/level rank [usuario]",
        "params": [
            {"name": "usuario", "type": "Usuario", "required": False, "desc": "Miembro a consultar"}
        ],
        "examples": ["/level rank", "/level rank usuario:@Davito"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "level-top",
        "name": "/level top",
        "aliases": ["!top", "!leaderboard", "/niveles"],
        "category": "niveles",
        "type": "Híbrido",
        "badge": "📈 Niveles",
        "short": "Tabla de clasificación de miembros más activos",
        "description": "Muestra el ranking Top de miembros con mayor nivel de experiencia global y del servidor, disponible tanto en Discord como en la web https://dabot.davito.es/niveles.",
        "syntax": "/level top",
        "params": [],
        "examples": ["/level top"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "profile",
        "name": "/profile",
        "aliases": ["!perfil"],
        "category": "niveles",
        "type": "Slash",
        "badge": "👤 Social",
        "short": "Ficha social completa con títulos e insignias",
        "description": "Consulta tu perfil social en Dabot: títulos honoríficos equipados, medallas de logros, nivel, reputación y saldo de langostitas.",
        "syntax": "/profile [usuario]",
        "params": [
            {"name": "usuario", "type": "Usuario", "required": False, "desc": "Usuario a consultar"}
        ],
        "examples": ["/profile", "/profile usuario:@Amigo"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "logros",
        "name": "/misiones vitrina",
        "aliases": ["!logros", "!achievements", "/misiones logros"],
        "category": "niveles",
        "type": "Slash",
        "badge": "🏆 Logros",
        "short": "Lista de logros y metas comunitarias desbloqueadas",
        "description": "Muestra todos los logros que has completado interactuando en la comunidad (economía, minería, casino, juegos y asistencia) junto con tus próximas metas.",
        "syntax": "/misiones vitrina [usuario]",
        "params": [
            {"name": "usuario", "type": "Usuario", "required": False, "desc": "Miembro a consultar"}
        ],
        "examples": ["/misiones vitrina", "/misiones logros"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "reputation",
        "name": "/reputation",
        "aliases": ["!rep", "+rep"],
        "category": "niveles",
        "type": "Slash",
        "badge": "⭐ Social",
        "short": "Otorga un punto de reputación diaria a otro usuario",
        "description": "Premia a otro miembro del servidor por su amabilidad, ayuda en soporte o aportes a la comunidad con un punto de reputación permanente.",
        "syntax": "/reputation <usuario>",
        "params": [
            {"name": "usuario", "type": "Usuario", "required": True, "desc": "Miembro a felicitar"}
        ],
        "examples": ["/reputation usuario:@Ayudante"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "birthday",
        "name": "/birthday",
        "aliases": ["/cumpleaños", "!cumple"],
        "category": "niveles",
        "type": "Slash",
        "badge": "🎂 Social",
        "short": "Registra tu cumpleaños para felicitaciones y rol",
        "description": "Guarda tu fecha de cumpleaños. En tu día especial, Dabot te felicitará automáticamente en el canal configurado y te otorgará un rol festivo temporal.",
        "syntax": "/birthday set <dia> <mes>",
        "params": [
            {"name": "dia", "type": "Número (1-31)", "required": True, "desc": "Día del mes"},
            {"name": "mes", "type": "Número (1-12)", "required": True, "desc": "Mes de nacimiento"}
        ],
        "examples": ["/birthday set dia:15 mes:8"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "afk",
        "name": "/afk",
        "aliases": ["!afk"],
        "category": "niveles",
        "type": "Slash",
        "badge": "💤 Social",
        "short": "Marca tu estado ausente con aviso a menciones",
        "description": "Establece tu estado como ausente (AFK). Si alguien te menciona en cualquier canal, Dabot avisará educadamente con tu motivo. Se desactiva al volver a escribir.",
        "syntax": "/afk [motivo]",
        "params": [
            {"name": "motivo", "type": "Texto", "required": False, "desc": "Razón de tu ausencia (ej: Estudiando, comiendo)"}
        ],
        "examples": ["/afk motivo:Almorzando, vuelvo en 1 hora"],
        "permissions": "Todos",
        "premium": False
    },

    # ══════════════════════════════════════════════════════════════════════
    #  ARCADE & MINIJUEGOS 🎮
    # ══════════════════════════════════════════════════════════════════════
    {
        "id": "arcade-slots",
        "name": "/arcade slots",
        "aliases": ["!slots", "/casino slots"],
        "category": "juegos",
        "type": "Slash",
        "badge": "🎰 Slots",
        "short": "Tragaperras clásica con multiplicadores de hasta x50 y jackpot",
        "description": "Apuesta langostitas y haz girar los rodillos gatunos. Conecta 3 símbolos iguales (🍒, 🍋, 💎, 🦞) para ganar botes proporcionales a la rareza y acumular para el Jackpot.",
        "syntax": "/arcade slots <apuesta>",
        "params": [
            {"name": "apuesta", "type": "Número", "required": True, "desc": "Cantidad de langostitas a apostar"}
        ],
        "examples": ["/arcade slots apuesta:100"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "arcade-blackjack",
        "name": "/arcade blackjack",
        "aliases": ["!blackjack", "!bj", "/casino blackjack"],
        "category": "juegos",
        "type": "Slash",
        "badge": "🃏 21",
        "short": "Juego interactivo de 21 Blackjack contra la banca",
        "description": "Mesa de Blackjack interactiva contra Neko con botones Discord de 'Pedir Carta', 'Plantarse' o 'Doblar'. Permite split con cartas de igual valor.",
        "syntax": "/arcade blackjack <apuesta>",
        "params": [
            {"name": "apuesta", "type": "Número", "required": True, "desc": "Monto de langostitas a apostar"}
        ],
        "examples": ["/arcade blackjack apuesta:200"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "arcade-ruleta",
        "name": "/arcade ruleta",
        "aliases": ["!ruleta", "/casino ruleta", "/arcade roulette"],
        "category": "juegos",
        "type": "Slash",
        "badge": "🎡 Ruleta",
        "short": "Ruleta: rojo x2, negro x2 o verde x14",
        "description": "Apuesta tus langostitas a un color del tapete: rojo (multiplicador x2), negro (multiplicador x2) o verde (multiplicador x14).",
        "syntax": "/arcade ruleta <apuesta> <color>",
        "params": [
            {"name": "apuesta", "type": "Número", "required": True, "desc": "Langostitas a apostar"},
            {"name": "color", "type": "Elección", "required": True, "desc": "rojo, negro o verde"}
        ],
        "examples": ["/arcade ruleta apuesta:500 color:rojo", "/arcade ruleta apuesta:100 color:verde"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "arcade-coinflip",
        "name": "/arcade coinflip",
        "aliases": ["!coinflip", "!cf", "!caraocruz", "/apostar"],
        "category": "juegos",
        "type": "Slash",
        "badge": "🪙 Azar",
        "short": "Lanzamiento de moneda: duplica tu dinero o piérdelo",
        "description": "Elige cara o cruz y apuesta langostitas en un cara o cruz al 50% de probabilidad con resolución inmediata.",
        "syntax": "/arcade coinflip <eleccion> <apuesta>",
        "params": [
            {"name": "eleccion", "type": "cara o cruz", "required": True, "desc": "Lado de la moneda a elegir"},
            {"name": "apuesta", "type": "Número", "required": True, "desc": "Cantidad de langostitas a apostar"}
        ],
        "examples": ["/arcade coinflip eleccion:cara apuesta:300"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "arcade-dados",
        "name": "/arcade dados",
        "aliases": ["!dados", "/dados"],
        "category": "juegos",
        "type": "Slash",
        "badge": "🎲 Dados",
        "short": "Lanza el dado de 6 caras y duplica tu apuesta con 4, 5 o 6",
        "description": "Tira el dado tradicional de 6 caras. Si sacas 4, 5 o 6 ganas el doble de tu apuesta de langostitas.",
        "syntax": "/arcade dados <apuesta>",
        "params": [
            {"name": "apuesta", "type": "Número", "required": True, "desc": "Cantidad a apostar"}
        ],
        "examples": ["/arcade dados apuesta:150"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "arcade-carrera",
        "name": "/arcade carrera",
        "aliases": ["!carrera"],
        "category": "juegos",
        "type": "Slash",
        "badge": "🏇 Carrera",
        "short": "Carrera de caballos multijugador en tiempo real",
        "description": "Abre una carrera de caballos multijugador en el canal. Los participantes eligen su caballo y apuestan langostitas con animación en directo.",
        "syntax": "/arcade carrera <apuesta>",
        "params": [
            {"name": "apuesta", "type": "Número", "required": True, "desc": "Coste de entrada para los apostadores"}
        ],
        "examples": ["/arcade carrera apuesta:200"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "arcade-globo",
        "name": "/arcade globo",
        "aliases": ["!globo", "!crash"],
        "category": "juegos",
        "type": "Slash",
        "badge": "🎈 Crash",
        "short": "Crash compartido: salta del globo antes de que explote",
        "description": "Modalidad de juego Crash interactivo donde el multiplicador sube progresivamente segundo a segundo. Pulsa saltar para asegurar tus ganancias antes de que el globo estalle.",
        "syntax": "/arcade globo <apuesta>",
        "params": [
            {"name": "apuesta", "type": "Número", "required": True, "desc": "Apuesta de inicio en el globo"}
        ],
        "examples": ["/arcade globo apuesta:250"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "arcade-jackpot",
        "name": "/arcade jackpot-global",
        "aliases": ["!jackpot"],
        "category": "juegos",
        "type": "Slash",
        "badge": "🏆 Jackpot",
        "short": "Consulta el Jackpot Global Progresivo acumulado",
        "description": "Muestra el bote acumulado interservidor de langostitas que alimenta todos los juegos arcade y tragaperras de Dabot.",
        "syntax": "/arcade jackpot-global",
        "params": [],
        "examples": ["/arcade jackpot-global"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "trivia",
        "name": "/trivia",
        "aliases": ["!trivia"],
        "category": "juegos",
        "type": "Slash",
        "badge": "🎯 Trivia",
        "short": "Concurso multijugador de preguntas y respuestas",
        "description": "Inicia una ronda de preguntas de cultura general, cine, ciencia, historia, anime o videojuegos con botones de respuesta rápida y cronómetro.",
        "syntax": "/trivia [categoria]",
        "params": [
            {"name": "categoria", "type": "Elección", "required": False, "desc": "Cultura, Cine, Ciencia, Anime, etc."}
        ],
        "examples": ["/trivia", "/trivia categoria:Anime"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "cartas",
        "name": "/cartas",
        "aliases": ["!cards", "!cartas"],
        "category": "juegos",
        "type": "Slash",
        "badge": "🎴 Colección",
        "short": "Colecciona, abre sobres e intercambia cartas",
        "description": "Abre sobres diarios de cartas de diferentes rarezas (Común, Rara, Épica, Legendaria), completa álbumes temáticos y negocia intercambios con otros miembros.",
        "syntax": "/cartas <sobre|coleccion|trade>",
        "params": [
            {"name": "accion", "type": "Subcomando", "required": True, "desc": "sobre, coleccion o trade"}
        ],
        "examples": ["/cartas sobre", "/cartas coleccion"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "mascotas",
        "name": "/mascotas",
        "aliases": ["!pet", "!mascota"],
        "category": "juegos",
        "type": "Slash",
        "badge": "🐾 Mascotas",
        "short": "Adopta, alimenta y entrena a tu mascota virtual",
        "description": "Adopta una mascota virtual (perro, gato, dragón, langosta), dale de comer, mejórale el nivel de afecto y hazla competir en duelos amistosos contra las de tus amigos.",
        "syntax": "/mascotas <adopta|alimentar|status>",
        "params": [],
        "examples": ["/mascotas adopta nombre:Pinchitos", "/mascotas alimentar"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "encuesta",
        "name": "/encuesta",
        "aliases": ["/poll", "!poll"],
        "category": "juegos",
        "type": "Slash",
        "badge": "📊 Votaciones",
        "short": "Crea votaciones comunitarias con recuento en vivo",
        "description": "Publica encuestas con gráficos de barras automáticos y botones interactivos para tomar decisiones en la comunidad sin desorden.",
        "syntax": "/encuesta <pregunta> <opcion1> <opcion2> [opcion3] [opcion4]",
        "params": [
            {"name": "pregunta", "type": "Texto", "required": True, "desc": "Tema de la votación"},
            {"name": "opcion1", "type": "Texto", "required": True, "desc": "Primera opción"},
            {"name": "opcion2", "type": "Texto", "required": True, "desc": "Segunda opción"}
        ],
        "examples": ["/encuesta pregunta:¿Qué juego jugamos hoy? opcion1:Minecraft opcion2:Valorant"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "giveaway",
        "name": "/giveaway",
        "aliases": ["!sorteo"],
        "category": "juegos",
        "type": "Slash",
        "badge": "🎉 Sorteos",
        "short": "Organiza sorteos automáticos con botón de ingreso",
        "description": "Lanza un sorteo con cuenta regresiva interactiva. Los miembros participan haciendo clic en el botón 🎉 y Dabot elige automáticamente a los ganadores al expirar el tiempo.",
        "syntax": "/giveaway start <duracion> <ganadores> <premio>",
        "params": [
            {"name": "duracion", "type": "Tiempo (ej: 24h, 3d)", "required": True, "desc": "Duración del sorteo"},
            {"name": "ganadores", "type": "Número", "required": True, "desc": "Número de ganadores"},
            {"name": "premio", "type": "Texto", "required": True, "desc": "Descripción del premio sorteado"}
        ],
        "examples": ["/giveaway start duracion:24h ganadores:2 premio:1 Mes de Discord Nitro"],
        "permissions": "Gestionar Servidor",
        "premium": False
    },
    {
        "id": "game-duelo",
        "name": "/game duelo",
        "aliases": ["!apostar", "!duelo"],
        "category": "juegos",
        "type": "Slash",
        "badge": "⚔️ PvP",
        "short": "Desafía a otro miembro a un duelo con apuestas de langostitas",
        "description": "Reta a un compañero a un duelo directo de Dados, Piedra-Papel-Tijera o Supervivencia con fondos protegidos en depósito de garantía hasta que se declare el ganador.",
        "syntax": "/game duelo <usuario> <cantidad> [juego]",
        "params": [
            {"name": "usuario", "type": "Usuario", "required": True, "desc": "Rival a desafiar"},
            {"name": "cantidad", "type": "Número", "required": True, "desc": "Cantidad de langostitas a apostar"},
            {"name": "juego", "type": "Choice", "required": False, "desc": "dados, rps, supervivencia, moneda"}
        ],
        "examples": ["/game duelo usuario:@Davito cantidad:500 juego:dados"],
        "permissions": "Todos",
        "premium": False
    },

    # ══════════════════════════════════════════════════════════════════════
    #  SERVIDOR & UTILIDAD ⚙️
    # ══════════════════════════════════════════════════════════════════════
    {
        "id": "serverbackup",
        "name": "/serverbackup",
        "aliases": ["!backup"],
        "category": "utilidad",
        "type": "Slash",
        "badge": "💾 Backups",
        "short": "Copia de seguridad completa de roles, canales y permisos",
        "description": "Crea una copia cifrada de toda la estructura del servidor (canales de texto y voz, categorías, jerarquía de roles y permisos configurados) para restaurarla ante cualquier incidente.",
        "syntax": "/serverbackup <crear|cargar|listar|info>",
        "params": [
            {"name": "accion", "type": "Subcomando", "required": True, "desc": "crear, cargar, listar o info"}
        ],
        "examples": ["/serverbackup crear", "/serverbackup listar"],
        "permissions": "Administrador",
        "premium": True
    },
    {
        "id": "stats",
        "name": "/stats",
        "aliases": ["!stats", "!servidor"],
        "category": "utilidad",
        "type": "Slash",
        "badge": "📊 Métricas",
        "short": "Métricas completas de actividad y miembros del servidor",
        "description": "Muestra un informe estadístico del servidor: miembros totales, humanos vs bots, recuento de canales, roles, actividad y estado técnico del bot.",
        "syntax": "/stats",
        "params": [],
        "examples": ["/stats"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "user",
        "name": "/user",
        "aliases": ["!userinfo", "!whois"],
        "category": "utilidad",
        "type": "Slash",
        "badge": "👤 Utilidad",
        "short": "Información técnica de cuenta, fechas y roles",
        "description": "Muestra la ficha detallada de un miembro con su ID numérico, fecha de creación de la cuenta en Discord, fecha en que se unió al servidor, rol más alto y permisos clave.",
        "syntax": "/user [usuario]",
        "params": [
            {"name": "usuario", "type": "Usuario", "required": False, "desc": "Miembro a consultar"}
        ],
        "examples": ["/user", "/user usuario:@Davito"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "avatar",
        "name": "/avatar",
        "aliases": ["!av", "!pfp"],
        "category": "utilidad",
        "type": "Slash",
        "badge": "🖼️ Utilidad",
        "short": "Descarga y visualización de avatares en máxima calidad",
        "description": "Obtén la imagen de avatar global y del servidor de cualquier miembro en su resolución original con enlaces directos para descargar en PNG, JPG o GIF.",
        "syntax": "/avatar [usuario]",
        "params": [
            {"name": "usuario", "type": "Usuario", "required": False, "desc": "Usuario a consultar"}
        ],
        "examples": ["/avatar", "/avatar usuario:@Davito"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "ping",
        "name": "/util ping",
        "aliases": ["!ping"],
        "category": "utilidad",
        "type": "Slash",
        "badge": "⚡ Latencia",
        "short": "Mide la latencia con Discord Gateway y base de datos",
        "description": "Comprueba el tiempo de ida y vuelta con los servidores de Discord (WebSocket) y el tiempo de respuesta de las consultas SQLite en producción.",
        "syntax": "/util ping",
        "params": [],
        "examples": ["/util ping"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "dashboard",
        "name": "/util panel",
        "aliases": ["!panel"],
        "category": "utilidad",
        "type": "Slash",
        "badge": "🌐 Web",
        "short": "Enlace directo autenticado a la dashboard web de Dabot",
        "description": "Envía el enlace oficial a la plataforma web https://dabot.davito.es/dashboard para configurar módulos, ver logs en vivo y gestionar la comunidad desde el navegador.",
        "syntax": "/util panel",
        "params": [],
        "examples": ["/util panel"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "promo",
        "name": "/promo",
        "aliases": ["/promo now", "/bump", "!promo", "!bump"],
        "category": "utilidad",
        "type": "Híbrido",
        "badge": "🚀 Discovery",
        "short": "Promociona este servidor en la lista pública de dabot.davito.es/servers",
        "description": "Impulsa tu servidor a las primeras posiciones de la lista pública de descubrimiento cada 2 horas. Otorga recompensas de +50 XP y +100 langostitas a quien ejecute la promoción.",
        "syntax": "/promo",
        "params": [],
        "examples": ["/promo", "/promo_setup visible:True"],
        "permissions": "Todos",
        "premium": False
    },
    {
        "id": "util-voz",
        "name": "/voz",
        "aliases": ["/voz panel", "/voice"],
        "category": "utilidad",
        "type": "Slash",
        "badge": "🎙️ Voz Temporal",
        "short": "Genera salas de voz dinámicas con panel de control",
        "description": "Configura y administra canales de voz temporales dinámicos. Incluye panel de control táctil para bloquear sala, limitar cupo, cambiar nombre, silenciar o transferir la propiedad al entrar a la sala principal.",
        "syntax": "/voz <panel|lock|unlock|limite|claim>",
        "params": [],
        "examples": ["/voz panel", "/voz lock", "/voz limite cantidad:5"],
        "permissions": "Todos (en su sala) / Administrador",
        "premium": False
    },
    {
        "id": "util-template",
        "name": "/template",
        "aliases": ["/template apply", "/template nuke"],
        "category": "utilidad",
        "type": "Slash",
        "badge": "📐 Plantillas",
        "short": "Construye canales, roles y módulos desde una plantilla",
        "description": "Monta una estructura completa de servidor desde plantillas de comunidad prediseñadas (Gaming, Social, Streamer, Tienda, Estudio, Clan, Música). Configura automáticamente logs, bienvenida, verificación, tickets y normas.",
        "syntax": "/template apply <plantilla> [idioma]",
        "params": [
            {"name": "plantilla", "type": "Choice", "required": True, "desc": "gaming, social, streamer, shop, study, clan, music"},
            {"name": "idioma", "type": "Choice", "required": False, "desc": "Español o English"}
        ],
        "examples": ["/template apply plantilla:Gaming", "/template apply plantilla:Social idioma:Español"],
        "permissions": "Administrador",
        "premium": False
    },
    {
        "id": "util-diagnostico",
        "name": "/util diagnostico",
        "aliases": ["/healthcheck", "/salud"],
        "category": "utilidad",
        "type": "Slash",
        "badge": "🩺 Diagnóstico",
        "short": "Auditoría en vivo de permisos, roles y canales de Dabot",
        "description": "Comprueba en tiempo real la salud de Dabot en el servidor: permisos de Discord, posición jerárquica de su rol frente a otros miembros, y accesibilidad a los canales configurados con un semáforo interactivo y recomendaciones.",
        "syntax": "/util diagnostico",
        "params": [],
        "examples": ["/util diagnostico"],
        "permissions": "Administrador",
        "premium": False
    }
]

