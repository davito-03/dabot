"""Recomendaciones de música compartidas por Dabot y los Dabot's DJ.

Este fichero es la única copia del motor: Dabot lo importa como
``utils.music_reco`` y los DJ lo montan tal cual en ``/app/music_reco.py``.
Solo depende de la biblioteca estándar y de aiohttp.

Cómo decide la siguiente canción (parecido a la radio de Spotify):

1. Semillas: las últimas canciones que alguien pidió a mano. Las que puso el
   autoplay no cuentan salvo que se acaben las candidatas, así la sesión no se
   va desviando canción a canción.
2. Cada semilla se pasa a su pista de estudio en YouTube Music y se pide su
   radio. La radio trae título, artistas, álbum, año y el tipo de pista:
   ``ATV`` (audio oficial), ``OMV`` (videoclip oficial) o ``UGC`` (subida de un
   usuario, que es donde viven los remixes raros y los mixes).
3. Se descartan mixes, recopilaciones, directos, covers, karaokes, versiones
   aceleradas o lentas, 8D y la misma canción en otra subida.
4. Lo que queda se puntúa (cercanía a la semilla, coincidencia entre semillas,
   artista repetido, época, saltos) y se elige entre las mejores.

Si YouTube Music no responde, se usa la lista que dé ``legacy_fetch`` (el mix
de YouTube de siempre) con el filtro por título en modo estricto.
"""

from __future__ import annotations

import asyncio
import html as html_lib
import ipaddress
import json
import logging
import math
import os
import random
import re
import socket
import time
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Any, Awaitable, Callable, Iterable, Optional, Sequence

from urllib.parse import urlparse

import aiohttp

log = logging.getLogger("music_reco")

__all__ = [
    "BOT_STATE_DDL",
    "BOT_STATE_UPSERT",
    "Candidate",
    "LinkSong",
    "Played",
    "Quality",
    "Recommender",
    "classify",
    "fetch_link_songs",
    "get_engine",
    "is_public_http_url",
    "is_valid_music_track",
    "parse_track",
    "pick_bot_state",
    "same_song",
]

MIN_SECONDS = 50
MAX_SECONDS = 600
# Una pista oficial puede ser larga (rock progresivo, salsa). Un mix no baja de aquí.
MAX_SECONDS_OFFICIAL = 900

KIND_SONG = "ATV"
KIND_VIDEO = "OMV"
KIND_USER = "UGC"
_OFFICIAL_KINDS = {KIND_SONG, KIND_VIDEO, "OFFICIAL_SOURCE_MUSIC"}


# ───────────────────────────── texto ─────────────────────────────


def _fold(text: str) -> str:
    """Minúsculas y sin acentos, para comparar."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", _fold(text), flags=re.UNICODE)).strip()


_BRACKET = re.compile(r"[\(\[\{（【]([^\)\]\}）】]*)[\)\]\}）】]")
_DASH = re.compile(r"\s+[-–—]\s+")
_PIPE = re.compile(r"\s*[|｜•]\s*")
_FEAT_SPLIT = re.compile(r"\s+(?:feat\.?|ft\.?|featuring)\s+", re.I)
_ARTIST_SPLIT = re.compile(r"\s*[,&+;/]\s*|\s+(?:x|y|and|con|with|vs\.?|feat\.?|ft\.?|featuring)\s+", re.I)

# Añadidos que no cambian la grabación.
_NEUTRAL = re.compile(
    r"\b(?:official|oficial|officiel|video|videoclip|clip|audio|lyrics?|letra|visuali[sz]er|music video|"
    r"hd|hq|4k|8k|mv|m v|explicit|clean|radio edit|single version|album version|original mix|original version|"
    r"version original|remaster(?:ed|izado|izada)?|bonus track|deluxe|prod|premiere|estreno|subtitulado|sub espanol|"
    r"from|de la pelicula|soundtrack|ost|shot by|dir|directed by|video oficial|audio oficial|color coded)\b"
)

# Versiones que no son la grabación de estudio. Clave → patrón sobre texto sin acentos.
_FLAG_PATTERNS: dict[str, re.Pattern[str]] = {
    "remix": re.compile(r"\b(?:remix(?:ed|es)?|rmx|re-?mix|refix|rework|re-?edit|vip mix|vip)\b"),
    "bootleg": re.compile(r"\b(?:bootleg|mash-?up|flip|medley|megamix|mega mix|minimix|mini mix)\b"),
    "live": re.compile(
        r"\b(?:live|en vivo|en directo|directo|ao vivo|en concierto|concierto|concert|unplugged|tiny desk|"
        r"a colors show|colors show|live session|sesion en vivo|vevo presents|lollapalooza|coachella|"
        r"festival|world tour)\b"
    ),
    "cover": re.compile(
        r"\b(?:cover(?:ed)?(?: by)?|tribut[eo]|in the style of|made famous|originally performed|versionando)\b"
    ),
    "karaoke": re.compile(r"\b(?:karaoke|backing track|instrumental version|sin voz|playback|minus one|sing along)\b"),
    "instrumental": re.compile(r"\b(?:instrumental|type beat|off vocal|a ?cappella|acapella|vocals only|solo voz)\b"),
    "tempo": re.compile(
        r"\b(?:sped ?up|speed ?up|spedup|nightcore|slowed|reverb|daycore|chopped|screwed|tiktok|"
        r"fast version|slow version|x1 ?[.,]?\d+|perfectly slowed)\b"
    ),
    "fx": re.compile(
        r"\b(?:8d|16d|3d audio|bass ?boost(?:ed)?|earrape|432 ?hz|binaural|lo-?fi (?:remix|version|cover)|"
        r"8 ?bit|music box|lullaby|phonk (?:remix|version)|hardstyle (?:remix|version))\b"
    ),
    "acoustic": re.compile(r"\b(?:acoustic|acustic[oa]|stripped|piano version|version acustica|orchestral|sinfonic[oa])\b"),
    "extended": re.compile(r"\b(?:extended|club mix|dub mix|12 inch|long version|version larga|club edit)\b"),
    "demo": re.compile(r"\b(?:demo|snippet|preview|adelanto|leak(?:ed)?|unreleased|teaser|interlude|interludio|skit)\b"),
}
# Estas se reconocen también fuera de paréntesis: «Esclava Remix», «Tema slowed + reverb».
_STRONG_IN_TITLE = {
    "remix": re.compile(r"\b(?:remix|rmx)\b"),
    "bootleg": re.compile(r"\b(?:mash-?up|megamix|mega mix|bootleg)\b"),
    "live": re.compile(r"\b(?:en vivo|en directo|en concierto|live (?:at|from) |ao vivo)"),
    "karaoke": re.compile(r"\bkaraoke\b"),
    "instrumental": re.compile(r"\btype beat\b"),
    "tempo": re.compile(r"\b(?:sped ?up|speed ?up|nightcore|slowed|daycore)\b"),
    "fx": re.compile(r"\b(?:8d|16d|bass ?boost(?:ed)?|earrape)\b"),
}
_NAMED_MIX = re.compile(r"\b[\w&.' ]{2,40}\s(?:mix|edit|version|dub)\b")
_SINGLE_MIX_VARIANT = re.compile(r"\b(?:original|extended|radio|club|dub|acoustic|instrumental|vocal)\s+mix\b")

# Nunca se recomiendan salvo que la sesión sea de ese estilo.
_HARD_FLAGS = {"bootleg", "cover", "karaoke", "instrumental", "tempo", "fx", "demo"}
_SOFT_PENALTY = {"remix": 0.25, "live": 0.6, "acoustic": 0.3, "extended": 0.3}

# Varias canciones en un solo vídeo.
_MULTI_TRACK = re.compile(
    r"""
    \b\d+\s*(?:hours?|horas?|hrs?|h)\b
    | \bfull\s+(?:album|discography|ost|soundtrack|show|concert|set|mixtape|ep)\b
    | \b(?:album|disco|concierto|ep)\s+complet[oa]\b
    | \bdiscografia\b
    | \b(?:continuous|dj|party|summer|winter|spring|autumn|workout|gym|gaming|chill|lo-?fi|study|session|
          deep|techno|house|trap|reggaeton|dance|hits|best|super|mega|ultra|non-?stop|old\s+school|perreo|
          cumbia|salsa|bachata|rock|pop|rap|electro|edm|verano|fiesta|exitos)\s+mix\b
    | \bmix\s+(?:20\d\d|19\d\d|vol|de\s|del\s|para\s|reggaeton|perreo|fiesta|verano)
    | \b(?:20\d\d|19\d\d)\s+mix\b
    | \bmega\s*mix\b | \bnon-?stop\b | \bdj\s*set\b | \blive\s*set\b | \benganchados?\b
    | \b(?:greatest\s+hits|grandes\s+exitos|mejores\s+canciones|lo\s+mejor\s+de|top\s+\d+|best\s+of|
          the\s+best\s+songs)\b.*\b(?:album|playlist|mix|full|completo)\b
    | \b(?:top|las)\s+\d+\s+(?:canciones|songs|temas|hits|exitos)\b
    | \brecopilacion\b | \bcompilation\b | \bcompilado\b | \bplaylist\b | \bmixtape\s+complet[oa]\b
    | \b\d+\s*hour\s*loop\b | \b\d+\s*minutos\s+de\b | \b\d+\s*minutes\s+of\b | \bloop\s+\d+\s*(?:h|hour|min)
    | \ball\s+songs\b | \btodas\s+las\s+canciones\b | \btodos\s+los\s+temas\b
    | \bsesion\s+(?:completa|de\s+dj)\b | \bradio\s+(?:24\s*/?\s*7|en\s+vivo|live)\b | \b24\s*/\s*7\b
    """,
    re.VERBOSE,
)

# Vídeos que no son música. Solo se mira cuando no se sabe si la subida es oficial.
_NON_MUSIC = re.compile(
    r"""
    \b(?:reaction|reaccion(?:ando)?|reacts?\s+to|reacting)\b
    | \b(?:review|resena|critica|analisis|analizando)\b
    | \b(?:podcast|episodio|episode|capitulo)\b
    | \b(?:interview|entrevista)\b
    | \b(?:gameplay|walkthrough|playthrough|let'?s\s*play|stream\s+highlights?|twitch\s+clip)\b
    | \b(?:tutorial|how\s+to\s+(?:make|play|mix|produce|sing)|como\s+(?:hacer|mezclar|tocar|producir|cantar)|
          explained|explicacion|explicado)\b
    | \b(?:tier\s*list|ranking\s+de|ranking\s+every)\b
    | \b(?:behind\s+the\s+scenes|detras\s+de\s+camaras|making\s+of|bloopers?)\b
    | \b(?:unboxing|haul|vlog|noticias)\b
    | \b(?:audiobook|audiolibro|documentary|documental)\b
    | \b(?:trailer|avance\s+oficial)\b
    | \b(?:shitpost|tiktok\s+compilation|reels?\s+compilation|meme\s+compilation)\b
    """,
    re.VERBOSE,
)
# Nombres de «artista» que solo son palabras de género: sellos de versiones y recopilatorios.
_GENERIC_ARTIST_WORDS = frozenset(
    "reggaeton latino latina latin hits exitos music musica band kids party fiesta dj the best top covers cover "
    "tribute karaoke studio all stars unlimited salsa bachata cumbia pop rock urbano verano summer vibes mix "
    "various artists varios artistas ensemble orchestra players singers workout chill lounge cafe radio "
    "playlist beats instrumental para de y and del los las el la".split()
)
_BAD_CHANNEL = ("podcast", "react", "gaming", "gameplay", "walkthrough", "tutorial", "news", "clips")
_BAD_ALBUM = re.compile(
    r"\b(?:karaoke|tribute|tributo|in the style of|made famous|covers?|kids|lullab|8 ?bit|music box|"
    r"instrumental(?:es)?|backing tracks?|workout|para ninos|ringtones?)\b"
)


@dataclass
class Parsed:
    """Un título separado en artista, canción y qué versión es."""

    artist: str = ""
    song: str = ""
    flags: frozenset[str] = frozenset()
    artists: frozenset[str] = frozenset()
    core: str = ""
    # «A - B» sin saber qué lado es el artista: el otro lado, por si la canción es ese.
    alt: str = ""


@dataclass
class Quality:
    ok: bool
    reason: str = ""
    flags: frozenset[str] = frozenset()


def generic_artist(name: str) -> bool:
    """«Reggaeton Latino», «Latino Vibes», «Various Artists»: no es un artista de verdad."""
    words = _squash(name).split()
    return bool(words) and all(word in _GENERIC_ARTIST_WORDS for word in words)


def _is_topic(channel: str) -> bool:
    folded = _fold(channel)
    return folded.endswith("- topic") or "vevo" in folded.replace(" ", "")


def _artist_names(text: str) -> frozenset[str]:
    cleaned = re.sub(r"\s*-\s*topic$", "", text or "", flags=re.I)
    cleaned = re.sub(r"vevo$", "", cleaned, flags=re.I)
    names = {_squash(part) for part in _ARTIST_SPLIT.split(cleaned)}
    return frozenset(name for name in names if len(name) >= 2)


def _same_party(side: str, channel: str) -> bool:
    left, right = _squash(side), _squash(re.sub(r"\s*-\s*topic$|vevo$", "", channel or "", flags=re.I))
    left, right = left.replace(" ", ""), right.replace(" ", "")
    if not left or not right:
        return False
    if len(left) < 3 or len(right) < 3:
        return left == right
    return left == right or left in right or right in left


def _flags_in(text: str, *, strong_only: bool) -> set[str]:
    folded = _fold(text)
    patterns = _STRONG_IN_TITLE if strong_only else _FLAG_PATTERNS
    return {name for name, pattern in patterns.items() if pattern.search(folded)}


def parse_track(title: str, channel: str = "", *, artist: str | None = None) -> Parsed:
    """Separa un título de YouTube o de YouTube Music.

    Con ``artist`` (YouTube Music) el título ya viene sin el artista. Sin él se
    asume «Artista - Canción (añadidos)» y se usa el canal para saber qué lado
    es el artista.
    """
    raw = (title or "").strip()
    descriptors = [m.group(1).strip() for m in _BRACKET.finditer(raw) if m.group(1).strip()]
    main = _BRACKET.sub(" ", raw)
    pipe_parts = _PIPE.split(main)
    if len(pipe_parts) > 1:
        main = pipe_parts[0]
        descriptors.extend(part for part in pipe_parts[1:] if part.strip())
    parts = [part.strip() for part in _DASH.split(main) if part.strip()]

    found_artist = (artist or "").strip()
    song = main.strip()
    alt = ""
    if artist is not None:
        if len(parts) >= 2:
            song = parts[0]
            descriptors.extend(parts[1:])
    elif len(parts) >= 2:
        left, right = parts[0], parts[1]
        if channel and _same_party(right, channel) and not _same_party(left, channel):
            found_artist, song = right, left
        else:
            found_artist, song = left, right
            if not (channel and _same_party(left, channel)):
                alt = _squash(_FEAT_SPLIT.split(left, maxsplit=1)[0])
        descriptors.extend(parts[2:])
    else:
        found_artist = re.sub(r"\s*-\s*topic$", "", channel or "", flags=re.I).strip()

    featured: list[str] = []
    feat_parts = _FEAT_SPLIT.split(song, maxsplit=1)
    if len(feat_parts) == 2:
        song, extra = feat_parts[0].strip(), feat_parts[1].strip()
        featured.append(extra)
    flags: set[str] = set()
    for chunk in descriptors:
        chunk_flags = _flags_in(chunk, strong_only=False)
        flags |= chunk_flags
        folded = _fold(chunk)
        if re.match(r"^(?:feat|ft|featuring|con|with)\b", folded):
            featured.append(re.sub(r"^(?:feat\.?|ft\.?|featuring|con|with)\s+", "", chunk, flags=re.I))
        elif not chunk_flags and not _NEUTRAL.search(folded) and _NAMED_MIX.search(folded):
            # «Tiësto Mix», «Reggaeton Version»: otra versión con nombre propio.
            flags.add("remix")
    flags |= _flags_in(song, strong_only=True)
    if _fold(song).strip() in {"intro", "outro", "interlude", "interludio", "skit"}:
        flags.add("demo")

    core = _squash(song)
    core = re.sub(r"\b(?:remix|rmx)\b", " ", core)
    core = re.sub(r"\s+", " ", core).strip() or _squash(song)
    names = set(_artist_names(found_artist))
    for extra in featured:
        names |= _artist_names(extra)
    return Parsed(
        artist=found_artist,
        song=song.strip(" -–—"),
        flags=frozenset(flags),
        artists=frozenset(names),
        core=core,
        alt=alt,
    )


def _artists_overlap(left: frozenset[str], right: frozenset[str]) -> bool:
    if left & right:
        return True
    joined_left = {name.replace(" ", "") for name in left}
    joined_right = {name.replace(" ", "") for name in right}
    return any(a in b or b in a for a in joined_left for b in joined_right if len(a) >= 4 and len(b) >= 4)


def same_song(left: Parsed, right: Parsed) -> bool:
    """La misma canción aunque sea otra subida (vídeo, audio, letra, remaster)."""
    if not left.core or not right.core:
        return False
    if (left.alt and left.alt == right.core) or (right.alt and right.alt == left.core):
        return True
    if left.core != right.core:
        shorter, longer = sorted((left.core, right.core), key=len)
        if len(shorter) < 6 or not longer.startswith(shorter + " "):
            return False
    if not left.artists or not right.artists:
        return True
    return _artists_overlap(left.artists, right.artists)


def classify(
    title: str | None,
    duration: float | int | None = None,
    channel: str | None = None,
    *,
    kind: str | None = None,
    artist: str | None = None,
    album: str | None = None,
) -> Quality:
    """¿Es una canción suelta? Devuelve también qué versión es (remix, directo…)."""
    if not title or not title.strip():
        return Quality(False, "sin título")
    official = kind in _OFFICIAL_KINDS
    trusted = official or _is_topic(channel or "")
    seconds = float(duration) if duration else 0.0
    if seconds > 0:
        if seconds < MIN_SECONDS:
            return Quality(False, "demasiado corta")
        if seconds > (MAX_SECONDS_OFFICIAL if official else MAX_SECONDS):
            return Quality(False, "demasiado larga")
    folded = _fold(title)
    parsed = parse_track(title, channel or "", artist=artist)
    if _MULTI_TRACK.search(folded):
        return Quality(False, "mix o recopilación", parsed.flags)
    if re.search(r"\bmix\b", folded):
        variant = bool(_SINGLE_MIX_VARIANT.search(folded))
        if not official and not variant:
            return Quality(False, "mix", parsed.flags)
        if variant and seconds > 480 and not official:
            return Quality(False, "mix largo", parsed.flags)
    if not trusted:
        if _NON_MUSIC.search(folded):
            return Quality(False, "no es música", parsed.flags)
        channel_folded = _fold(channel or "")
        if any(word in channel_folded for word in _BAD_CHANNEL):
            return Quality(False, "canal que no es de música", parsed.flags)
    if album and _BAD_ALBUM.search(_fold(album)):
        return Quality(False, "álbum de versiones", parsed.flags | {"cover"})
    return Quality(True, "", parsed.flags)


def is_valid_music_track(
    title: str | None,
    duration: float | int | None = None,
    channel: str | None = None,
) -> bool:
    """Filtro mínimo: descarta mixes, recopilaciones y vídeos que no son música."""
    return classify(title, duration, channel).ok


# ─────────────────────────── enlaces ───────────────────────────


async def is_public_http_url(url: str) -> bool:
    """¿El enlace apunta a Internet y no a esta máquina o a la red interna?

    yt-dlp descarga cualquier URL que se le pase. Sin esta comprobación, un
    ``/play http://127.0.0.1:…`` hacía que el bot pidiera páginas de servicios
    internos y enseñara su título como nombre de la canción.
    """
    try:
        parsed = urlparse((url or "").strip())
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.strip("[]").lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".local", ".internal", ".lan", ".home.arpa")):
        return False
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            loop = asyncio.get_running_loop()
            found = await asyncio.wait_for(loop.getaddrinfo(host, None, type=socket.SOCK_STREAM), timeout=4)
        except (OSError, asyncio.TimeoutError):
            return False
        addresses = []
        for item in found:
            try:
                addresses.append(ipaddress.ip_address(item[4][0].split("%")[0]))
            except ValueError:
                return False
    if not addresses:
        return False
    for address in addresses:
        mapped = getattr(address, "ipv4_mapped", None)
        if mapped is not None:
            address = mapped
        if (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
        ):
            return False
    return True


# ─────────────── estado de cada bot para la web ───────────────

# Una fila por bot y servidor. Antes había una sola fila por servidor y, con dos bots
# sonando a la vez, la web enseñaba al último que hubiera escrito.
BOT_STATE_DDL = """
CREATE TABLE IF NOT EXISTS music_bot_state (
    guild_id INTEGER NOT NULL,
    bot_id TEXT NOT NULL,
    bot_name TEXT,
    channel_id INTEGER,
    voice_channel_id INTEGER,
    is_playing INTEGER DEFAULT 0,
    is_paused INTEGER DEFAULT 0,
    current_track TEXT,
    queue TEXT,
    volume INTEGER DEFAULT 100,
    loop_mode TEXT DEFAULT 'off',
    autoplay INTEGER DEFAULT 1,
    position REAL DEFAULT 0.0,
    is_247 INTEGER DEFAULT 0,
    radio_mode TEXT,
    listeners TEXT DEFAULT '[]',
    updated_at REAL,
    PRIMARY KEY (guild_id, bot_id)
)
"""

# Parámetros, en orden: guild_id, bot_id, bot_name, channel_id, voice_channel_id, is_playing,
# is_paused, current_track, queue, volume, loop_mode, autoplay, position, is_247, radio_mode,
# listeners, updated_at.
BOT_STATE_UPSERT = """
INSERT INTO music_bot_state (
    guild_id, bot_id, bot_name, channel_id, voice_channel_id, is_playing, is_paused,
    current_track, queue, volume, loop_mode, autoplay, position, is_247, radio_mode,
    listeners, updated_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(guild_id, bot_id) DO UPDATE SET
    bot_name = excluded.bot_name,
    channel_id = excluded.channel_id,
    voice_channel_id = excluded.voice_channel_id,
    is_playing = excluded.is_playing,
    is_paused = excluded.is_paused,
    current_track = excluded.current_track,
    queue = excluded.queue,
    volume = excluded.volume,
    loop_mode = excluded.loop_mode,
    autoplay = excluded.autoplay,
    position = excluded.position,
    is_247 = excluded.is_247,
    radio_mode = excluded.radio_mode,
    listeners = excluded.listeners,
    updated_at = excluded.updated_at
"""

# Los bots refrescan su fila cada pocos segundos mientras están en voz. Una fila más
# vieja que esto es de un bot que se cayó o se fue sin avisar.
BOT_STATE_FRESH_SECONDS = 45.0


def pick_bot_state(rows: Iterable[dict], user_id: Any, now: float | None = None) -> dict:
    """Qué bot de música enseña la web a este usuario en un servidor.

    - Si el usuario está en el canal de voz de un bot, ese bot y ninguno más.
    - Si no está con ninguno y solo hay un bot sonando, ese.
    - Si hay varios y no está con ninguno, ninguno: tiene que entrar al canal del que quiera llevar.

    Devuelve ``{"row", "in_channel", "active_bots"}``; ``row`` es None si no hay nada que enseñar.
    """
    moment = time.time() if now is None else now
    active = []
    for row in rows:
        if not row.get("voice_channel_id"):
            continue
        try:
            if moment - float(row.get("updated_at") or 0) > BOT_STATE_FRESH_SECONDS:
                continue
        except (TypeError, ValueError):
            continue
        active.append(row)

    def listeners(row: dict) -> set[str]:
        raw = row.get("listeners")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw or "[]")
            except ValueError:
                raw = []
        return {str(item) for item in raw or []}

    def weight(row: dict) -> tuple:
        return (1 if row.get("current_track") else 0, float(row.get("updated_at") or 0))

    mine = [row for row in active if str(user_id) in listeners(row)]
    if mine:
        return {"row": max(mine, key=weight), "in_channel": True, "active_bots": len(active)}
    if len(active) == 1:
        return {"row": active[0], "in_channel": False, "active_bots": 1}
    return {"row": None, "in_channel": False, "active_bots": len(active)}


# ───────────── enlaces de Spotify y Apple Music ─────────────

_SPOTIFY_LINK = re.compile(
    r"(?:https?://)?open\.spotify\.com/(?:intl-[a-zA-Z-]{2,5}/)?(?:embed/)?(track|album|playlist|artist|episode|show)/([A-Za-z0-9]+)"
    r"|spotify:(track|album|playlist|artist|episode|show):([A-Za-z0-9]+)",
    re.IGNORECASE,
)
_SPOTIFY_SHORT = re.compile(r"^https?://(?:spotify\.link|spotify\.app\.link)/", re.IGNORECASE)
_APPLE_LINK = re.compile(r"^https?://(?:geo\.)?music\.apple\.com/", re.IGNORECASE)
_NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.DOTALL)
_LD_JSON = re.compile(r'<script[^>]*type="?application/ld\+json"?[^>]*>(.*?)</script>', re.DOTALL)
_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
}


@dataclass
class LinkSong:
    """Una canción leída de un enlace de Spotify o Apple Music: de ahí no sale audio, solo qué canción es."""

    title: str
    artist: str = ""
    duration: int | None = None
    thumbnail: str | None = None
    url: str | None = None


def _iso_seconds(value: Any) -> int | None:
    match = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", str(value or ""))
    if not match:
        return None
    hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return hours * 3600 + minutes * 60 + seconds or None


def _clean_names(text: Any) -> str:
    return " ".join(str(text or "").replace("\xa0", " ").split())


def parse_spotify_embed(page: str) -> list[LinkSong]:
    """Canciones de la página pública «embed» de Spotify (canción, álbum, playlist o artista)."""
    match = _NEXT_DATA.search(page or "")
    if not match:
        return []
    try:
        entity = json.loads(match.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
    except (KeyError, TypeError, ValueError):
        return []
    if not isinstance(entity, dict):
        return []

    def art(node: dict) -> str | None:
        sources = (node.get("coverArt") or node.get("visualIdentity") or {}).get("sources") or (
            (node.get("visualIdentity") or {}).get("image") or []
        )
        best = None
        for item in sources if isinstance(sources, list) else []:
            if isinstance(item, dict) and item.get("url"):
                if best is None or int(item.get("maxWidth") or item.get("width") or 0) >= int(
                    best.get("maxWidth") or best.get("width") or 0
                ):
                    best = item
        return best.get("url") if best else None

    def names(node: dict) -> str:
        subtitle = _clean_names(node.get("subtitle"))
        if subtitle:
            return subtitle
        found = [str(a.get("name")) for a in node.get("artists") or [] if isinstance(a, dict) and a.get("name")]
        return ", ".join(found)

    def link(uri: Any) -> str | None:
        parts = str(uri or "").split(":")
        return f"https://open.spotify.com/{parts[1]}/{parts[2]}" if len(parts) == 3 and parts[0] == "spotify" else None

    cover = art(entity)
    songs: list[LinkSong] = []
    for item in entity.get("trackList") or []:
        if not isinstance(item, dict) or not item.get("title"):
            continue
        if item.get("isPlayable") is False and not item.get("duration"):
            continue
        millis = item.get("duration")
        songs.append(
            LinkSong(
                title=_clean_names(item.get("title")),
                artist=names(item) or names(entity),
                duration=int(millis / 1000) if isinstance(millis, (int, float)) and millis > 0 else None,
                thumbnail=cover,
                url=link(item.get("uri")),
            )
        )
    if songs:
        return songs
    title = entity.get("title") or entity.get("name")
    if title and str(entity.get("type") or "track") == "track":
        millis = entity.get("duration")
        return [
            LinkSong(
                title=_clean_names(title),
                artist=names(entity),
                duration=int(millis / 1000) if isinstance(millis, (int, float)) and millis > 0 else None,
                thumbnail=cover,
                url=link(entity.get("uri")),
            )
        ]
    return []


def parse_apple_music(page: str) -> list[LinkSong]:
    """Canciones de una página de Apple Music (álbum, playlist o canción) a partir de su JSON-LD."""
    songs: list[LinkSong] = []
    for block in _LD_JSON.findall(page or ""):
        try:
            data = json.loads(html_lib.unescape(block)) if "&quot;" in block else json.loads(block)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue

        def artist_of(node: dict, fallback: str = "") -> str:
            by = node.get("byArtist")
            if isinstance(by, dict):
                by = [by]
            found = [str(a.get("name")) for a in by or [] if isinstance(a, dict) and a.get("name")]
            return ", ".join(found) or fallback

        kind = str(data.get("@type") or "")
        image = data.get("image") if isinstance(data.get("image"), str) else None
        album_artist = artist_of(data)
        rows = data.get("tracks") or data.get("track") or []
        if isinstance(rows, dict):
            rows = rows.get("itemListElement") or []
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and isinstance(row.get("item"), dict):
                row = row["item"]
            if not isinstance(row, dict) or not row.get("name"):
                continue
            songs.append(
                LinkSong(
                    title=_clean_names(row.get("name")),
                    artist=artist_of(row, album_artist),
                    duration=_iso_seconds(row.get("duration")),
                    thumbnail=image,
                    url=row.get("url") if isinstance(row.get("url"), str) else None,
                )
            )
        if not songs and kind in {"MusicRecording", "MusicComposition"} and data.get("name"):
            in_album = data.get("inAlbum") if isinstance(data.get("inAlbum"), dict) else {}
            songs.append(
                LinkSong(
                    title=_clean_names(data.get("name")),
                    artist=artist_of(data, artist_of(in_album)),
                    duration=_iso_seconds(data.get("duration")),
                    thumbnail=image,
                    url=data.get("url") if isinstance(data.get("url"), str) else None,
                )
            )
        if songs:
            break
    return songs


async def fetch_link_songs(url: str, limit: int = 100) -> list[LinkSong] | None:
    """Las canciones de un enlace de Spotify o Apple Music.

    None si el enlace no es de esos servicios. Lista vacía si lo es pero no se pudo leer.
    """
    text = (url or "").strip()
    is_spotify = bool(_SPOTIFY_LINK.search(text)) or bool(_SPOTIFY_SHORT.match(text))
    is_apple = bool(_APPLE_LINK.match(text))
    if not is_spotify and not is_apple:
        return None
    timeout = aiohttp.ClientTimeout(total=10)
    try:
        async with aiohttp.ClientSession(timeout=timeout, headers=_BROWSER_HEADERS) as session:
            if _SPOTIFY_SHORT.match(text):
                async with session.get(text, allow_redirects=True) as response:
                    text = str(response.url)
            if is_spotify:
                match = _SPOTIFY_LINK.search(text)
                if not match:
                    return []
                kind = (match.group(1) or match.group(3)).lower()
                item_id = match.group(2) or match.group(4)
                if kind in {"episode", "show"}:
                    return []
                async with session.get(f"https://open.spotify.com/embed/{kind}/{item_id}") as response:
                    if response.status != 200:
                        return []
                    songs = parse_spotify_embed(await response.text())
            else:
                async with session.get(text) as response:
                    if response.status != 200:
                        return []
                    songs = parse_apple_music(await response.text())
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        log.info("No pude leer el enlace %s: %s", text[:80], exc)
        return []
    return [song for song in songs if song.title][: max(1, limit)]


# ───────────────────────────── datos ─────────────────────────────


@dataclass
class Played:
    """Una canción de la sesión, de la más antigua a la actual."""

    video_id: str
    title: str
    artist: str = ""
    duration: int | None = None
    requested: bool = True
    skipped: bool = False


@dataclass
class Candidate:
    video_id: str
    title: str
    artist: str = ""
    duration: int | None = None
    thumbnail: str | None = None
    kind: str | None = None
    album: str | None = None
    year: int | None = None
    source: str = "ytmusic"
    rank: int = 0
    # base: cercanía a la semilla. score: la nota final de la última clasificación.
    base: float = 0.0
    score: float = 0.0
    seeds: int = 1
    parsed: Parsed = field(default_factory=Parsed, repr=False)
    flags: frozenset[str] = frozenset()

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.video_id}"

    @property
    def label(self) -> str:
        return f"{self.artist} — {self.title}" if self.artist else self.title


class RecoUnavailable(Exception):
    pass


# ───────────────────────── YouTube Music ─────────────────────────

_YTM = "https://music.youtube.com/youtubei/v1/"
_YTM_CONTEXT = {
    "client": {
        "clientName": "WEB_REMIX",
        "clientVersion": "1.20250101.01.00",
        "hl": "en",
        "gl": (os.environ.get("MUSIC_RECO_REGION") or "ES").strip().upper()[:2] or "ES",
    }
}
_YTM_HEADERS = {
    "Content-Type": "application/json",
    "Origin": "https://music.youtube.com",
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,es;q=0.8",
}
_SONGS_FILTER = "EgWKAQIIAWoKEAkQBRAKEAMQBA%3D%3D"
_ID_OK = re.compile(r"^[A-Za-z0-9_-]{6,20}$")


def _runs_text(node: Any) -> str:
    if not isinstance(node, dict):
        return ""
    if isinstance(node.get("simpleText"), str):
        return node["simpleText"]
    return "".join(str(run.get("text") or "") for run in node.get("runs") or [] if isinstance(run, dict))


def _clock(text: str) -> int | None:
    parts = text.strip().split(":")
    if len(parts) not in (2, 3) or any(not part.isdigit() for part in parts):
        return None
    total = 0
    for part in parts:
        total = total * 60 + int(part)
    return total or None


def _byline(node: Any) -> tuple[str, str | None, int | None]:
    """«Artista, Otro • Álbum • 2016» → (artistas, álbum, año)."""
    text = _runs_text(node)
    sections = [part.strip() for part in text.split(" • ") if part.strip()]
    if not sections:
        return "", None, None
    artist = sections[0]
    album: str | None = None
    year: int | None = None
    for part in sections[1:]:
        if re.fullmatch(r"(?:19|20)\d\d", part):
            year = int(part)
        elif not re.search(r"\b(?:views?|likes?|plays?|visualizaciones|reproducciones|me gusta)\b", part, re.I):
            if _clock(part) is None and album is None:
                album = part
    return artist, album, year


def _best_thumbnail(node: Any) -> str | None:
    found: list[dict] = []

    def walk(item: Any, depth: int = 0) -> None:
        if depth > 4 or found:
            return
        if isinstance(item, dict):
            thumbs = item.get("thumbnails")
            if isinstance(thumbs, list) and thumbs:
                found.extend(t for t in thumbs if isinstance(t, dict) and t.get("url"))
                return
            for value in item.values():
                walk(value, depth + 1)

    walk(node)
    if not found:
        return None
    url = str(max(found, key=lambda t: int(t.get("width") or 0)).get("url"))
    # Las carátulas llevan el tamaño en la URL: se pide una que se vea bien en un embed.
    return re.sub(r"=w\d+-h\d+", "=w544-h544", url)


def _music_kind(node: Any) -> str | None:
    if isinstance(node, dict):
        value = node.get("musicVideoType")
        if isinstance(value, str):
            return value.replace("MUSIC_VIDEO_TYPE_", "")
        for child in node.values():
            found = _music_kind(child)
            if found:
                return found
    elif isinstance(node, list):
        for child in node:
            found = _music_kind(child)
            if found:
                return found
    return None


def _collect(node: Any, key: str, out: list[dict]) -> None:
    if isinstance(node, dict):
        value = node.get(key)
        if isinstance(value, dict):
            out.append(value)
        for child in node.values():
            _collect(child, key, out)
    elif isinstance(node, list):
        for child in node:
            _collect(child, key, out)


def _candidate(
    video_id: str,
    title: str,
    artist: str,
    *,
    duration: int | None,
    thumbnail: str | None,
    kind: str | None,
    album: str | None,
    year: int | None,
    rank: int,
    source: str,
    channel: str = "",
) -> Candidate:
    known_artist = artist if source == "ytmusic" else None
    parsed = parse_track(title, channel or artist, artist=known_artist)
    return Candidate(
        video_id=video_id,
        title=title,
        artist=artist or parsed.artist,
        duration=duration,
        thumbnail=thumbnail,
        kind=kind,
        album=album,
        year=year,
        source=source,
        rank=rank,
        parsed=parsed,
        flags=parsed.flags,
    )


def parse_radio(payload: Any) -> list[Candidate]:
    renderers: list[dict] = []
    _collect(payload, "playlistPanelVideoRenderer", renderers)
    rows: list[Candidate] = []
    seen: set[str] = set()
    for renderer in renderers:
        video_id = renderer.get("videoId")
        title = _runs_text(renderer.get("title"))
        if not isinstance(video_id, str) or not title or video_id in seen:
            continue
        seen.add(video_id)
        artist, album, year = _byline(renderer.get("longBylineText") or renderer.get("shortBylineText"))
        rows.append(
            _candidate(
                video_id,
                title,
                artist,
                duration=_clock(_runs_text(renderer.get("lengthText"))),
                thumbnail=_best_thumbnail(renderer.get("thumbnail")),
                kind=_music_kind(renderer.get("navigationEndpoint")),
                album=album,
                year=year,
                rank=len(rows),
                source="ytmusic",
            )
        )
    return rows


def parse_song_search(payload: Any) -> list[Candidate]:
    renderers: list[dict] = []
    _collect(payload, "musicResponsiveListItemRenderer", renderers)
    rows: list[Candidate] = []
    for renderer in renderers:
        video_id = (renderer.get("playlistItemData") or {}).get("videoId")
        columns = [
            _runs_text((col.get("musicResponsiveListItemFlexColumnRenderer") or {}).get("text"))
            for col in renderer.get("flexColumns") or []
            if isinstance(col, dict)
        ]
        if not isinstance(video_id, str) or not columns or not columns[0]:
            continue
        detail = columns[1] if len(columns) > 1 else ""
        sections = [part.strip() for part in detail.split(" • ") if part.strip()]
        # Con el filtro de canciones: «Artista • Álbum • 3:45». Sin filtro delante va «Song».
        if sections and _fold(sections[0]) in {"song", "cancion", "video"}:
            sections = sections[1:]
        duration = None
        for part in sections:
            duration = _clock(part) or duration
        names = [part for part in sections if _clock(part) is None]
        rows.append(
            _candidate(
                video_id,
                columns[0],
                names[0] if names else "",
                duration=duration,
                thumbnail=_best_thumbnail(renderer.get("thumbnail")),
                kind=_music_kind(renderer) or KIND_SONG,
                album=names[1] if len(names) > 1 else None,
                year=None,
                rank=len(rows),
                source="ytmusic",
            )
        )
    return rows


class YTMusic:
    """Cliente mínimo de YouTube Music: radio de una canción y búsqueda de canciones."""

    def __init__(self, *, timeout: float = 4.0, cache_seconds: float = 2700.0, cache_size: int = 256) -> None:
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._session: aiohttp.ClientSession | None = None
        self._cache: dict[tuple[str, str], tuple[float, list[Candidate]]] = {}
        self._cache_seconds = cache_seconds
        self._cache_size = cache_size
        self._inflight: dict[tuple[str, str], asyncio.Task] = {}
        self._failures = 0
        self._paused_until = 0.0

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    def available(self) -> bool:
        return time.monotonic() >= self._paused_until

    async def radio(self, video_id: str) -> list[Candidate]:
        if not _ID_OK.match(video_id or ""):
            return []
        return await self._cached(("radio", video_id), lambda: self._radio(video_id))

    async def search_songs(self, query: str) -> list[Candidate]:
        text = " ".join((query or "").split())[:120]
        if len(text) < 2:
            return []
        return await self._cached(("search", text.casefold()), lambda: self._search(text))

    async def _radio(self, video_id: str) -> list[Candidate]:
        payload = await self._post(
            "next",
            {
                "videoId": video_id,
                "playlistId": "RDAMVM" + video_id,
                "enablePersistentPlaylistPanel": True,
                "isAudioOnly": True,
                "tunerSettingValue": "AUTOMIX_SETTING_NORMAL",
            },
        )
        return parse_radio(payload)

    async def _search(self, query: str) -> list[Candidate]:
        payload = await self._post("search", {"query": query, "params": _SONGS_FILTER})
        return parse_song_search(payload)

    async def _cached(self, key: tuple[str, str], factory: Callable[[], Awaitable[list[Candidate]]]) -> list[Candidate]:
        now = time.monotonic()
        hit = self._cache.get(key)
        if hit and hit[0] > now:
            return hit[1]
        task = self._inflight.get(key)
        if task is None or task.done():
            task = asyncio.ensure_future(factory())
            # Si quien esperaba se cancela, que el fallo no quede como «excepción sin recoger».
            task.add_done_callback(lambda done: done.cancelled() or done.exception())
            self._inflight[key] = task
        try:
            rows = await asyncio.shield(task)
        finally:
            if task.done():
                self._inflight.pop(key, None)
        if rows:
            if len(self._cache) >= self._cache_size:
                for stale in sorted(self._cache, key=lambda item: self._cache[item][0])[: self._cache_size // 4]:
                    self._cache.pop(stale, None)
            self._cache[key] = (now + self._cache_seconds, rows)
        return rows

    async def _post(self, endpoint: str, body: dict[str, Any]) -> Any:
        if not self.available():
            raise RecoUnavailable("YouTube Music en pausa tras varios fallos")
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=self._timeout, headers=_YTM_HEADERS)
        payload = dict(body)
        payload["context"] = _YTM_CONTEXT
        try:
            async with self._session.post(f"{_YTM}{endpoint}?prettyPrint=false", json=payload) as response:
                if response.status != 200:
                    raise RecoUnavailable(f"YouTube Music respondió {response.status}")
                data = await response.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            self._note_failure()
            raise RecoUnavailable(str(exc) or exc.__class__.__name__) from exc
        except RecoUnavailable:
            self._note_failure()
            raise
        self._failures = 0
        return data

    def _note_failure(self) -> None:
        self._failures += 1
        if self._failures >= 3:
            # No insistir con cada canción: cinco minutos con el método antiguo.
            self._paused_until = time.monotonic() + 300
            self._failures = 0


# ─────────────────────────── recomendador ───────────────────────────

LegacyFetch = Callable[[str], Awaitable[Iterable[dict]]]


def _played_parsed(item: Played) -> Parsed:
    return parse_track(item.title, item.artist)


def _similar_text(left: str, right: str) -> float:
    a, b = set(_squash(left).split()), set(_squash(right).split())
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


_SEARCH_NOISE = re.compile(
    r"\b(?:mix|megamix|mega mix|full album|album completo|disco completo|playlist|enganchados?|recopilacion|"
    r"compilation|mejores canciones|grandes exitos|greatest hits|best of|lo mejor de|top \d+|exitos|hits|"
    r"sesion|session|dj set|live set|non ?stop|radio|24 7|en vivo|live|\d+\s*(?:hours?|horas?|hrs?|h|min(?:utos|utes)?)|"
    r"(?:19|20)\d\d|vol \d+|\d+)\b"
)


class Recommender:
    def __init__(self, client: YTMusic | None = None, *, rng: random.Random | None = None) -> None:
        self.client = client or YTMusic()
        self.rng = rng or random.Random()
        # vídeo que alguien puso → su pista de estudio en YouTube Music
        self._canonical: dict[str, Candidate] = {}

    async def close(self) -> None:
        await self.client.close()

    # -- búsqueda con resultados de canción (autocompletado y buscador de la web) --

    async def search(self, query: str, limit: int = 8) -> list[Candidate]:
        try:
            rows = await self.client.search_songs(query)
        except RecoUnavailable as exc:
            log.info("Búsqueda de canciones no disponible: %s", exc)
            return []
        clean = [row for row in rows if classify(row.title, row.duration, kind=row.kind, artist=row.artist).ok]
        return clean[:limit]

    # -- una canción concreta (enlaces de Spotify/Apple Music, listas hechas por la IA) --

    async def find_song(self, title: str, artist: str = "", duration: int | None = None) -> Candidate | None:
        """La pista de estudio de «artista – título» en YouTube Music, o None si no hay una clara.

        Es más fiable que quedarse con el primer vídeo de una búsqueda en YouTube, que a
        menudo es un directo, un remix o un vídeo con letra.
        """
        wanted = parse_track(title, "", artist=artist or "")
        query = f"{artist} {title}".strip()
        if len(query) < 2:
            return None
        try:
            results = await self.client.search_songs(query)
        except RecoUnavailable:
            return None
        best: tuple[float, Candidate] | None = None
        for row in results[:8]:
            closeness = 1.0 if row.parsed.core == wanted.core else _similar_text(row.parsed.core, wanted.core)
            if closeness < 0.6:
                continue
            # Ni un directo cuando se pidió la de estudio, ni la de estudio cuando se pidió el remix.
            extra = (row.parsed.flags - wanted.flags) | (wanted.flags - row.parsed.flags)
            if extra & (_HARD_FLAGS | {"remix", "live"}):
                continue
            shared = bool(wanted.artists) and _artists_overlap(row.parsed.artists, wanted.artists)
            gap = abs(row.duration - duration) if duration and row.duration else None
            exact = closeness >= 0.99
            if exact and shared and (gap is None or gap <= 45):
                pass
            elif exact and not wanted.artists and (gap is None or gap <= 5):
                pass
            elif shared and gap is not None and gap <= 10:
                pass
            else:
                continue
            score = closeness + (0.3 if shared else 0.0) - (min(gap, 45) / 100 if gap is not None else 0.05)
            score -= 0.1 * len(extra)
            if best is None or score > best[0]:
                best = (score, row)
        return best[1] if best else None

    # -- siguiente canción --

    async def recommend(
        self,
        history: Sequence[Played],
        *,
        count: int = 1,
        exclude_ids: Iterable[str] = (),
        ai_context: dict | None = None,
        legacy_fetch: LegacyFetch | None = None,
    ) -> list[Candidate]:
        """Las ``count`` canciones que mejor siguen a la sesión. Lista vacía si no hay ninguna buena."""
        played = [item for item in history if item and item.video_id]
        if not played:
            return []
        blocked = set(exclude_ids) | {item.video_id for item in played}
        parsed_history = [(_played_parsed(item), item) for item in played]
        style = self._session_style(parsed_history)
        favourites = {_squash(name) for name in (ai_context or {}).get("main_artists") or [] if name}

        pool: dict[str, Candidate] = {}
        seeds = self._seeds(played)
        log.debug("Semillas: %s", [seed.title for seed in seeds])
        await self._fill_from_radios(pool, seeds, blocked)
        self._absorb_studio_versions(played, parsed_history, blocked)
        viable = self._rank(pool, parsed_history, style, favourites, blocked)
        if len(viable) < max(4, count * 2):
            # Se acabaron las candidatas de lo que pidió la gente: se abre a lo último que sonó.
            extra = [item for item in reversed(played) if item not in seeds and not item.skipped][:2]
            if extra:
                await self._fill_from_radios(pool, extra, blocked)
                self._absorb_studio_versions(played, parsed_history, blocked)
                viable = self._rank(pool, parsed_history, style, favourites, blocked)
        log.debug("Candidatas tras las radios: %s de %s", len(viable), len(pool))
        if not viable and favourites:
            await self._fill_from_search(pool, sorted(favourites)[0], blocked)
            viable = self._rank(pool, parsed_history, style, favourites, blocked)
        if not viable:
            await self._fill_from_search(pool, self._search_text(played[-1]), blocked)
            viable = self._rank(pool, parsed_history, style, favourites, blocked)
        if len(viable) < count and legacy_fetch is not None:
            await self._fill_from_legacy(pool, played[-1], legacy_fetch, blocked)
            viable = self._rank(pool, parsed_history, style, favourites, blocked)

        chosen: list[Candidate] = []
        working = list(parsed_history)
        while viable and len(chosen) < count:
            pick = self._choose(viable)
            chosen.append(pick)
            blocked.add(pick.video_id)
            working.append((pick.parsed, Played(pick.video_id, pick.title, pick.artist, pick.duration, False)))
            viable = self._rank(pool, working, style, favourites, blocked)
        return chosen

    def _absorb_studio_versions(
        self,
        played: Sequence[Played],
        parsed_history: list[tuple[Parsed, Played]],
        blocked: set[str],
    ) -> None:
        """La pista de estudio de algo que ya sonó es la misma canción: no se recomienda."""
        for item in played:
            studio = self._canonical.get(item.video_id)
            if studio is not None and studio.video_id not in blocked:
                blocked.add(studio.video_id)
                parsed_history.append((studio.parsed, replace(item, video_id=studio.video_id, duration=studio.duration)))

    def _seeds(self, played: Sequence[Played]) -> list[Played]:
        requested = [item for item in played if item.requested and not item.skipped]
        seeds: list[Played] = []
        for item in reversed(requested):
            if len(seeds) >= 3:
                break
            if classify(item.title, item.duration, item.artist).ok and item not in seeds:
                seeds.append(item)
        if not seeds:
            # Nadie pidió una canción suelta (se puso un mix, un directo…). Se ancla a lo
            # primero que eligió el autoplay después, no a lo último: si no, cada canción
            # tira de la anterior y la sesión acaba en otro género.
            last_request = max((i for i, item in enumerate(played) if item.requested), default=-1)
            for item in played[last_request + 1 :]:
                if len(seeds) >= 2:
                    break
                if not item.skipped and classify(item.title, item.duration, item.artist).ok:
                    seeds.append(item)
        return seeds

    @staticmethod
    def _search_text(item: Played) -> str:
        parsed = _played_parsed(item)
        text = _squash(f"{parsed.artist} {parsed.song}".strip() or item.title)
        text = _SEARCH_NOISE.sub(" ", text)
        return " ".join(text.split())[:100]

    @staticmethod
    def _session_style(parsed_history: Sequence[tuple[Parsed, Played]]) -> set[str]:
        """Versiones que la gente está pidiendo a propósito (sesión de remixes, de directos…)."""
        requested = [parsed for parsed, item in parsed_history if item.requested][-8:]
        if not requested:
            return set()
        counts: dict[str, int] = {}
        for parsed in requested:
            for flag in parsed.flags:
                counts[flag] = counts.get(flag, 0) + 1
        need = max(1, math.ceil(len(requested) / 3))
        return {flag for flag, total in counts.items() if total >= need}

    async def _radio_for(self, seed: Played) -> list[Candidate]:
        """La radio de la semilla, pasando antes por su pista de estudio si no lo es."""
        known = self._canonical.get(seed.video_id)
        if known is not None:
            return await self.client.radio(known.video_id)
        rows = await self.client.radio(seed.video_id)
        if not rows:
            return rows
        head = rows[0] if rows[0].video_id == seed.video_id else None
        if head is not None and head.kind == KIND_SONG:
            return rows
        # Lo que se puso es un videoclip o una subida de alguien: su radio mezcla de todo.
        # La de la pista de estudio solo trae canciones.
        match = await self._studio_version(seed, head)
        if match is None:
            if head is None:
                # YouTube Music no conoce el vídeo y devuelve novedades que no tienen que ver.
                return []
            if head.kind == KIND_USER and (not head.duration or head.duration > MAX_SECONDS):
                # Un directo o un vídeo largo: tampoco es una canción de la que tirar.
                return []
            return rows
        self._canonical[seed.video_id] = match
        if len(self._canonical) > 512:
            for key in list(self._canonical)[:128]:
                self._canonical.pop(key, None)
        studio = await self.client.radio(match.video_id)
        return studio or rows

    async def _studio_version(self, seed: Played, head: Candidate | None) -> Candidate | None:
        parsed = head.parsed if head is not None and head.kind in _OFFICIAL_KINDS else _played_parsed(seed)
        artist = head.artist if head is not None and head.kind in _OFFICIAL_KINDS else parsed.artist
        query = f"{artist} {parsed.song}".strip()
        if len(query) < 3:
            return None
        try:
            results = await self.client.search_songs(query)
        except RecoUnavailable:
            return None
        duration = seed.duration or (head.duration if head else None)
        best: tuple[float, Candidate] | None = None
        for row in results[:6]:
            if row.parsed.flags - parsed.flags:
                continue
            closeness = 1.0 if row.parsed.core == parsed.core else _similar_text(row.parsed.core, parsed.core)
            if closeness < 0.6:
                continue
            shared = bool(parsed.artists) and _artists_overlap(row.parsed.artists, parsed.artists)
            gap = abs((row.duration or 0) - duration) if duration and row.duration else None
            exact = closeness >= 0.99
            if exact and shared:
                pass  # mismo título y artista: el videoclip puede durar mucho más que la canción
            elif exact and gap is not None and gap <= 8:
                pass  # mismo título y duración: la misma grabación subida por otro canal
            elif shared and gap is not None and gap <= 75:
                pass
            else:
                continue
            score = closeness + (0.3 if shared else 0.0) - (min(gap, 60) / 200 if gap is not None else 0.1)
            if best is None or score > best[0]:
                best = (score, row)
        return best[1] if best else None

    async def _fill_from_radios(self, pool: dict[str, Candidate], seeds: Sequence[Played], blocked: set[str]) -> None:
        if not seeds:
            return
        results = await asyncio.gather(*(self._radio_for(seed) for seed in seeds), return_exceptions=True)
        for position, rows in enumerate(results):
            if isinstance(rows, BaseException):
                log.info("Radio no disponible para %s: %s", seeds[position].title, rows)
                continue
            # La semilla más reciente manda; las anteriores acompañan.
            weight = 1.0 if position == 0 else 0.8
            for row in rows:
                if row.video_id in blocked:
                    continue
                closeness = weight * (1.0 - 0.55 * min(row.rank, 50) / 50)
                known = pool.get(row.video_id)
                if known is None:
                    # Copia: las filas de la caché se comparten entre servidores.
                    pool[row.video_id] = replace(row, base=closeness, seeds=1)
                else:
                    known.seeds += 1
                    known.base = max(known.base, closeness)

    async def _fill_from_search(self, pool: dict[str, Candidate], query: str, blocked: set[str]) -> None:
        if len(query) < 3:
            return
        try:
            results = await self.client.search_songs(query)
        except RecoUnavailable:
            return
        if not results:
            return
        try:
            rows = await self.client.radio(results[0].video_id)
        except RecoUnavailable:
            rows = []
        # Primero lo que se buscó (las canciones de ese artista) y después su radio.
        for row in results[:5]:
            if row.video_id not in blocked and row.video_id not in pool:
                pool[row.video_id] = replace(row, base=0.8 - 0.02 * row.rank, seeds=1)
        for row in rows:
            if row.video_id in blocked or row.video_id in pool:
                continue
            pool[row.video_id] = replace(row, base=0.6 * (1.0 - 0.55 * min(row.rank, 50) / 50), seeds=1)

    async def _fill_from_legacy(
        self,
        pool: dict[str, Candidate],
        seed: Played,
        legacy_fetch: LegacyFetch,
        blocked: set[str],
    ) -> None:
        try:
            entries = list(await legacy_fetch(seed.video_id))
        except Exception as exc:  # el método antiguo nunca debe tumbar el autoplay
            log.info("Mix de YouTube no disponible: %s", exc)
            return
        for rank, entry in enumerate(entries):
            video_id = entry.get("id")
            title = entry.get("title") or ""
            if not isinstance(video_id, str) or video_id in blocked or video_id in pool or not title:
                continue
            channel = entry.get("artist") or entry.get("uploader") or entry.get("channel") or ""
            try:
                duration = int(float(entry.get("duration") or 0)) or None
            except (TypeError, ValueError):
                duration = None
            row = _candidate(
                video_id,
                title,
                "",
                duration=duration,
                thumbnail=entry.get("thumbnail") or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
                kind=KIND_SONG if _fold(channel).endswith("- topic") else None,
                album=None,
                year=None,
                rank=rank,
                source="youtube",
                channel=channel,
            )
            row.artist = row.parsed.artist or channel
            row.base = 0.5 * (1.0 - 0.55 * min(rank, 50) / 50)
            # Sin tipo de pista, un remix solo vale si lo sube el propio artista.
            if "remix" in row.flags and not (_is_topic(channel) or _same_party(row.parsed.artist, channel)):
                continue
            if not _is_topic(channel) and not _same_party(row.parsed.artist, channel):
                row.base -= 0.15
            pool[video_id] = row

    def _rank(
        self,
        pool: dict[str, Candidate],
        parsed_history: Sequence[tuple[Parsed, Played]],
        style: set[str],
        favourites: set[str],
        blocked: set[str],
    ) -> list[Candidate]:
        recent = list(parsed_history)[-12:]
        last_artists = recent[-1][0].artists if recent else frozenset()
        skipped_artists: set[str] = set()
        for parsed, item in parsed_history:
            if item.skipped:
                skipped_artists |= parsed.artists
        years = [c.year for c in pool.values() if c.year]
        anchor_year = sorted(years)[len(years) // 2] if years else None
        ranked: list[tuple[float, Candidate]] = []
        for row in pool.values():
            if row.video_id in blocked:
                continue
            quality = classify(
                row.title,
                row.duration,
                row.artist,
                kind=row.kind,
                artist=row.artist if row.source == "ytmusic" else None,
                album=row.album,
            )
            if not quality.ok:
                continue
            if row.kind == KIND_USER:
                continue
            flags = row.flags
            if (flags & _HARD_FLAGS) - style:
                continue
            if "remix" in flags and row.kind not in _OFFICIAL_KINDS and row.source == "ytmusic":
                continue
            if generic_artist(row.artist):
                continue
            if any(self._already_played(row, parsed, item) for parsed, item in parsed_history):
                continue
            score = row.base + 0.3 * (row.seeds - 1)
            if row.kind == KIND_SONG:
                score += 0.15
            elif row.kind is None:
                score -= 0.1
            for flag, penalty in _SOFT_PENALTY.items():
                if flag in flags and flag not in style:
                    score -= penalty
            artists = row.parsed.artists
            if artists & last_artists:
                score -= 0.5
            repeats = sum(1 for parsed, _ in recent if parsed.artists & artists)
            score -= 0.2 * max(0, repeats - 1)
            if artists & skipped_artists:
                score -= 0.4
            if favourites and artists & favourites:
                score += 0.3
            if anchor_year and row.year:
                gap = abs(row.year - anchor_year)
                score += 0.08 if gap <= 5 else (-0.1 if gap > 15 else 0.0)
            ranked.append((score, row))
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        out = []
        for score, row in ranked:
            row.score = round(score, 3)
            out.append(row)
        return out

    @staticmethod
    def _already_played(row: Candidate, parsed: Parsed, item: Played) -> bool:
        if same_song(row.parsed, parsed):
            return True
        # Mismo título y misma duración al segundo: es la misma grabación subida por otro canal.
        if row.parsed.core and row.parsed.core == parsed.core and row.duration and item.duration:
            return abs(row.duration - item.duration) <= 3
        return False

    def _choose(self, ranked: Sequence[Candidate]) -> Candidate:
        """Entre las mejores, al azar pero con ventaja para la primera: variedad sin perder el hilo."""
        top = list(ranked[:6])
        best = top[0].score
        weights = [math.exp((row.score - best) / 0.15) for row in top]
        return self.rng.choices(top, weights=weights, k=1)[0]


_engine: Optional[Recommender] = None


def get_engine() -> Recommender:
    global _engine
    if _engine is None:
        _engine = Recommender()
    return _engine
