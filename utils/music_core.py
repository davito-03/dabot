"""
Core music engine for Dabot:
- Multi-platform metadata extraction (YouTube, Spotify, Deezer, Apple Music, SoundCloud)
- yt-dlp integration with YouTube cookies
- Background pre-fetching and caching for gapless playback
- Autocomplete suggestions via YouTube Suggest API
- Autoplay recommendations based on YouTube mix/radio

El audio (bajar, decodificar, encadenar) está en ``utils/audio_pipeline.py``, que comparten los DJ.
"""

import asyncio
import json
import logging
import os
import random
import re
import shutil
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, asdict
from typing import Optional, List, Dict, Any, Tuple, Union

import aiohttp

from utils import audio_pipeline, music_reco

logger = logging.getLogger("Dabot.MusicCore")

CACHE_DIR = "/tmp/dabot_music_cache"
os.makedirs(CACHE_DIR, exist_ok=True)

# Pocos hilos: cada uno conserva su extractor de YouTube ya caliente.
_INFO_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ytinfo")
_audio_cache: Optional[audio_pipeline.AudioCache] = None
_info_store: Optional[audio_pipeline.InfoStore] = None
_info_tasks: Dict[str, "asyncio.Task[Dict[str, Any]]"] = {}
# Si YouTube hace esperar más que esto antes de dar el audio, se busca la pista de estudio.
SLOW_VIDEO = 8.0
REMOTE_COMPONENTS = "ejs:github"


def audio_cache() -> audio_pipeline.AudioCache:
    """Canciones en disco. Se crea al usarla: la API web importa este módulo y no la necesita."""
    global _audio_cache
    if _audio_cache is None or str(_audio_cache.root) != CACHE_DIR:
        _audio_cache = audio_pipeline.AudioCache(
            CACHE_DIR, remote_components=REMOTE_COMPONENTS, cookie_file=lambda _source: get_cookie_file()
        )
    return _audio_cache


def info_store() -> audio_pipeline.InfoStore:
    """Fichas de YouTube ya extraídas."""
    global _info_store
    if _info_store is None:
        _info_store = audio_pipeline.InfoStore(
            os.path.join(CACHE_DIR, "info"), cookies=get_cookie_file, remote_components=REMOTE_COMPONENTS
        )
    return _info_store


_COOKIE_WORK_COPY = "/tmp/cookies.txt"
_COOKIE_SOURCES = [
    "/app/cookies.txt",
    "/app/data/cookies.txt",
    "/cookies.txt",
    "/opt/dabot/cookies.txt",
    "/opt/dabot-dj/cookies.txt",
    os.path.join(os.getcwd(), "cookies.txt"),
]
_cookie_source_seen: Optional[Tuple[str, float]] = None


def get_cookie_file() -> Optional[str]:
    """Cookies de YouTube para yt-dlp, en una copia de trabajo que se pueda escribir.

    El fichero original va montado en solo lectura y yt-dlp reescribe las cookies al
    terminar, así que trabaja sobre /tmp/cookies.txt. La copia se renueva si falta, si
    alguien cambió el original o si se quedó en los huesos: cuando YouTube cierra la
    sesión yt-dlp guarda un fichero casi vacío y, sin esto, la música fallaba con
    «Sign in to confirm you're not a bot» hasta reiniciar el contenedor.
    """
    global _cookie_source_seen
    work = _COOKIE_WORK_COPY
    source = next((p for p in _COOKIE_SOURCES if os.path.exists(p) and os.path.getsize(p) > 0), None)
    if source is None:
        return work if os.path.exists(work) and os.path.getsize(work) > 0 else None
    if os.path.abspath(source) == os.path.abspath(work):
        return work
    try:
        stamp = (source, os.path.getmtime(source))
        usable = os.path.exists(work) and os.path.getsize(work) >= os.path.getsize(source) * 0.5
        changed = _cookie_source_seen is not None and _cookie_source_seen != stamp
        first_and_older = _cookie_source_seen is None and usable and os.path.getmtime(work) < stamp[1]
        if not usable or changed or first_and_older:
            shutil.copy2(source, work)
            os.chmod(work, 0o600)
        _cookie_source_seen = stamp
        return work
    except Exception:
        return source


def refresh_cookie_file() -> None:
    """Tira la copia de trabajo: la siguiente llamada parte otra vez del original."""
    try:
        os.remove(_COOKIE_WORK_COPY)
    except OSError:
        pass


def get_js_runtime() -> Optional[str]:
    """Find a supported JS runtime for yt-dlp challenge solving.

    Node va primero: resuelve el reto de YouTube unas tres veces más rápido que
    QuickJS (medido en este servidor: ~4 s frente a ~13 s por extracción).
    """
    node = shutil.which("node") or ("/usr/bin/node" if os.path.exists("/usr/bin/node") else None)
    if node:
        return f"node:{node}"
    qjs = shutil.which("qjs") or ("/usr/bin/qjs" if os.path.exists("/usr/bin/qjs") else None)
    if qjs:
        return f"quickjs:{qjs}"
    return None


@dataclass
class MusicTrack:
    id: str
    title: str
    url: str
    webpage_url: str
    duration: int  # in seconds
    thumbnail: str
    uploader: str
    requester_id: int
    requester_name: str
    platform: str = "youtube"
    file_path: Optional[str] = None
    is_downloading: bool = False
    is_downloaded: bool = False
    lyrics: Optional[str] = None
    lyrics_synced: Optional[str] = None
    lyrics_provider: Optional[str] = None
    lyrics_artist: Optional[str] = None
    # Alguien saltó esta recomendación del autoplay nada más empezar.
    skipped: bool = False
    # La eligió el recomendador, que ya comprobó que es una canción suelta.
    vetted: bool = False
    # Salió de una búsqueda por texto: vale cualquier versión de estudio de la misma canción.
    from_search: bool = False

    @property
    def label(self) -> str:
        """«Artista — Canción», sin repetir el artista si ya está en el título."""
        artist = re.sub(r"\s*-\s*Topic$", "", self.uploader or "", flags=re.I).strip()
        if self.platform == "radio" or not artist or artist.casefold() in self.title.casefold():
            return self.title
        return f"{artist} — {self.title}"

    @property
    def duration_formatted(self) -> str:
        if not self.duration or self.duration <= 0:
            return "En vivo"
        m, s = divmod(int(self.duration), 60)
        h, m = divmod(m, 60)
        if h > 0:
            return f"{h}:{m:02d}:{s:02d}"
        return f"{m}:{s:02d}"

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["duration_formatted"] = self.duration_formatted
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "MusicTrack":
        data = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**data)


async def fetch_track_lyrics(track: MusicTrack) -> Optional[Any]:
    """Fetch lyrics for the track asynchronously and attach them to track attributes."""
    if track.platform == "radio":
        return None
    try:
        from utils.lyrics_provider import get_lyrics_for_query
        res = await get_lyrics_for_query(
            title=track.title,
            duration=track.duration,
            uploader=track.uploader
        )
        if res:
            track.lyrics = res.lyrics
            track.lyrics_synced = res.synced_lyrics
            track.lyrics_provider = res.provider
            track.lyrics_artist = res.artist
        return res
    except Exception as e:
        logger.debug(f"Error fetching lyrics for {track.title}: {e}")
        return None


def parse_time_str(time_str: str) -> Optional[int]:
    """Parse time string like '1:30', '90', '01:25:30' into seconds."""
    time_str = str(time_str).strip()
    if not time_str:
        return None
    try:
        if time_str.isdigit():
            return int(time_str)
        parts = [int(p) for p in time_str.split(":")]
        if len(parts) == 2:
            return parts[0] * 60 + parts[1]
        elif len(parts) == 3:
            return parts[0] * 3600 + parts[1] * 60 + parts[2]
    except Exception:
        pass
    return None


RADIO_STATIONS: Dict[str, Dict[str, Any]] = {
    "lofi": {
        "id": "radio_lofi",
        "name": "Lofi Hip Hop (Chill & Relax)",
        "url": "http://stream.zeno.fm/f3wvbbqmdg8uv",
        "genre": "Lofi / Study Beats",
        "emoji": "☕",
        "thumbnail": "https://images.unsplash.com/photo-1518495973542-4542c06a5843?w=500&q=80",
        "description": "Ritmos lofi relajantes para estudiar, trabajar o descansar."
    },
    "chillhop": {
        "id": "radio_chillhop",
        "name": "Chillhop Relax & Study",
        "url": "https://streams.ilovemusic.de/iloveradio17.mp3",
        "genre": "Chillhop / Jazzhop",
        "emoji": "🍃",
        "thumbnail": "https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=500&q=80",
        "description": "Jazzhop y ritmos suaves para concentración profunda."
    },
    "top_hits": {
        "id": "radio_top_hits",
        "name": "LOS40 (Top Éxitos España)",
        "url": "https://playerservices.streamtheworld.com/api/livestream-redirect/LOS40.mp3",
        "genre": "Pop / Éxitos",
        "emoji": "🔥",
        "thumbnail": "https://los40.com/dist/assets/images/brand/los40.png",
        "description": "Los números 1 y canciones más escuchadas del momento."
    },
    "urban": {
        "id": "radio_urban",
        "name": "LOS40 Urban (Reggaeton & Urbano)",
        "url": "https://playerservices.streamtheworld.com/api/livestream-redirect/LOS40_URBAN.mp3",
        "genre": "Reggaeton / Urbano Latino",
        "emoji": "🌴",
        "thumbnail": "https://images.unsplash.com/photo-1514525253161-7a46d19cd819?w=500&q=80",
        "description": "Todo el reggaeton, trap y música urbana en directo."
    },
    "rock": {
        "id": "radio_rock",
        "name": "Rock Antenne (Clásicos del Rock)",
        "url": "https://stream.rockantenne.de/rockantenne/stream/mp3",
        "genre": "Classic Rock",
        "emoji": "🎸",
        "thumbnail": "https://images.unsplash.com/photo-1498038432885-c6f3f1b912ee?w=500&q=80",
        "description": "Grandes clásicos del rock y guitarras legendarias."
    },
    "synthwave": {
        "id": "radio_synthwave",
        "name": "Nightride FM (Synthwave & Retro)",
        "url": "https://stream.nightride.fm/nightride.mp3",
        "genre": "Synthwave / Cyberpunk",
        "emoji": "🌆",
        "thumbnail": "https://nightride.fm/logo.png",
        "description": "Electrónica retrofuturista de los años 80 y cyberpunk."
    },
    "edm": {
        "id": "radio_edm",
        "name": "Ibiza Global Radio (Electrónica & House)",
        "url": "https://listenssl.ibizaglobalradio.com:8024/ibizaglobalradio.mp3",
        "genre": "House / Club / EDM",
        "emoji": "🎧",
        "thumbnail": "https://images.unsplash.com/photo-1470225620780-dba8ba36b745?w=500&q=80",
        "description": "Las mejores sesiones electrónicas directas desde Ibiza."
    },
    "jazz": {
        "id": "radio_jazz",
        "name": "Smooth Jazz 24/7",
        "url": "https://jazz-wr01.ice.infomaniak.ch/jazz-wr01-128.mp3",
        "genre": "Smooth Jazz / Café",
        "emoji": "🎷",
        "thumbnail": "https://images.unsplash.com/photo-1511192336575-5a79af67a629?w=500&q=80",
        "description": "Atmósfera elegante de café y jazz suave 24/7."
    }
}


RADIO_ALIASES: Dict[str, str] = {
    "los40": "top_hits",
    "hits": "top_hits",
    "los40urban": "urban",
    "reggaeton": "urban",
    "rockantenne": "rock",
    "ibiza": "edm",
    "chill": "chillhop",
}


def create_radio_track(station_key: str, requester: Any = "Dabot Radio") -> Optional[MusicTrack]:
    """Build a MusicTrack representing a live 24/7 radio stream."""
    key = str(station_key).lower().replace("-", "_").strip()
    key = RADIO_ALIASES.get(key, key)
    station = RADIO_STATIONS.get(key)
    if not station:
        return None
    req_id = getattr(requester, "id", 0) if hasattr(requester, "id") else 0
    req_name = getattr(requester, "display_name", str(requester))
    return MusicTrack(
        id=station["id"],
        title=f"{station['emoji']} {station['name']}",
        url=station["url"],
        webpage_url=station["url"],
        duration=0,
        thumbnail=station["thumbnail"],
        uploader=station["genre"],
        requester_id=req_id,
        requester_name=req_name,
        platform="radio",
        file_path=station["url"],
        is_downloaded=True,
        is_downloading=False,
    )


_OFFICIAL_RE = re.compile(
    r"(?i)\s*[\(\[][^)\]]*(?:official|oficial|video|audio|lyrics|lyric|visualizer|hd|4k|mv|videoclip|clip)[^)\]]*[\)\]]"
)
_PIPE_RE = re.compile(r"\s*\|.*$")
_DASH_RE = re.compile(r"\s+[-–—]\s+")
_SUGGEST_CACHE: dict = {}


def _norm_name(text: str) -> str:
    cleaned = text.casefold()
    cleaned = re.sub(r"\s*-\s*topic$", "", cleaned)
    cleaned = re.sub(r"\s+vevo$", "", cleaned)
    cleaned = re.sub(r"[^\w\s]", " ", cleaned, flags=re.UNICODE)
    return re.sub(r"\s+", " ", cleaned).strip()


def _same_party(side: str, channel: str) -> bool:
    left = _norm_name(side)
    right = _norm_name(channel)
    if not left or not right:
        return False
    return left in right or right in left


def suggestion_label(title: str, channel: str) -> str:
    """Format song title and channel into Kenabot standard: «Canción - Artista»."""
    cleaned = _PIPE_RE.sub("", title)
    cleaned = _OFFICIAL_RE.sub("", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" -–—|")
    channel = channel.strip()
    song = cleaned or title.strip()
    artist = channel
    parts = _DASH_RE.split(cleaned, maxsplit=1)
    if len(parts) == 2 and channel:
        left, right = parts[0].strip(), parts[1].strip()
        if _same_party(left, channel) and right:
            song = right
        elif _same_party(right, channel) and left:
            song = left
        elif left:
            song = left
    song = song.strip(" -–—") or title.strip()
    if artist and artist.casefold() not in song.casefold():
        return f"{song} - {artist}"
    return song


def _collect_video_renderers(node: Any, found: List[dict]) -> None:
    if isinstance(node, dict):
        renderer = node.get("videoRenderer")
        if isinstance(renderer, dict) and renderer.get("videoId"):
            found.append(renderer)
        for val in node.values():
            _collect_video_renderers(val, found)
    elif isinstance(node, list):
        for item in node:
            _collect_video_renderers(item, found)


def _renderer_text(node: Any) -> str:
    if not isinstance(node, dict):
        return ""
    if isinstance(node.get("simpleText"), str):
        return node["simpleText"]
    runs = node.get("runs")
    if isinstance(runs, list) and runs and isinstance(runs[0], dict):
        return str(runs[0].get("text") or "")
    return ""


async def _suggest_youtubei(query: str, session: aiohttp.ClientSession) -> List[Tuple[str, str]]:
    """Opciones de autocompletado desde YouTubei WEB: (nombre visible, enlace directo)."""
    payload = {
        "context": {"client": {"clientName": "WEB", "clientVersion": "2.20251001.00.00", "hl": "es", "gl": "ES"}},
        "query": query,
    }
    timeout = aiohttp.ClientTimeout(total=1.8)
    async with session.post("https://www.youtube.com/youtubei/v1/search?prettyPrint=false", json=payload, timeout=timeout) as resp:
        if resp.status != 200:
            return []
        data = await resp.json(content_type=None)
        renderers: List[dict] = []
        _collect_video_renderers(data, renderers)
        rows = []
        seen = set()
        for r in renderers:
            vid = r.get("videoId")
            if not isinstance(vid, str):
                continue
            t = _renderer_text(r.get("title"))
            ch = _renderer_text(r.get("ownerText"))
            if not t:
                continue
            label = suggestion_label(t, ch)
            val = f"https://www.youtube.com/watch?v={vid}"
            if label.casefold() in seen:
                continue
            seen.add(label.casefold())
            rows.append((label[:100], val[:100]))
            if len(rows) >= 15:
                break
        return rows


async def get_music_suggestions(query: str) -> List[Tuple[str, str]]:
    """
    Kenabot & Dabot's DJ autocomplete engine.
    Returns list of (display_label, playback_value) tuples up to 25 items.
    """
    q = query.strip()
    if not q or len(q) < 2:
        return []

    # Handle direct URL pasting
    if q.startswith(("http://", "https://")):
        if "youtube.com" in q or "youtu.be" in q:
            return [(f"🔗 Enlace de YouTube: {q[:75]}", q)]
        elif "spotify.com" in q:
            return [(f"🔗 Enlace de Spotify: {q[:75]}", q)]
        elif "deezer.com" in q:
            return [(f"🔗 Enlace de Deezer: {q[:75]}", q)]
        elif "music.apple.com" in q:
            return [(f"🔗 Enlace de Apple Music: {q[:75]}", q)]
        return [(f"🔗 Enlace directo: {q[:75]}", q)]

    key = q.casefold()
    now = time.monotonic()
    if key in _SUGGEST_CACHE:
        exp, items = _SUGGEST_CACHE[key]
        if exp > now:
            return items

    results: List[Tuple[str, str]] = []
    # Canciones de YouTube Music: «Canción - Artista» y, al elegirla, suena la pista de
    # estudio. El catálogo de Deezer que se usaba antes responde 403 desde este servidor.
    try:
        songs = await asyncio.wait_for(music_reco.get_engine().search(q, limit=15), timeout=2.5)
        seen_labels = set()
        for song in songs:
            artist = song.artist or ""
            label = f"{song.title} - {artist}" if artist and artist.casefold() not in song.title.casefold() else song.title
            if label.casefold() in seen_labels:
                continue
            seen_labels.add(label.casefold())
            results.append((label[:100], song.url))
    except Exception as e:
        logger.debug(f"Music song search error: {e}")
    if not results:
        try:
            timeout = aiohttp.ClientTimeout(total=2.0)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                results = await _suggest_youtubei(q, session)
        except Exception as e:
            logger.debug(f"Music autocomplete error: {e}")

    # Fallback if both catalogs fail: Google suggest queries
    if not results:
        try:
            url = "https://suggestqueries.google.com/complete/search"
            params = {"client": "firefox", "ds": "yt", "q": q}
            timeout = aiohttp.ClientTimeout(total=1.2)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(url, params=params) as resp:
                    if resp.status == 200:
                        data = await resp.json(content_type=None)
                        if isinstance(data, list) and len(data) > 1 and isinstance(data[1], list):
                            results = [(str(s)[:100], str(s)[:100]) for s in data[1][:15]]
        except Exception:
            pass

    if not results:
        results = [(q[:100], q[:100])]

    if len(_SUGGEST_CACHE) > 500:
        for stale in [k for k, (exp, _) in _SUGGEST_CACHE.items() if exp <= now] or list(_SUGGEST_CACHE)[:250]:
            _SUGGEST_CACHE.pop(stale, None)
    _SUGGEST_CACHE[key] = (now + 60.0, results)
    return results


async def search_songs(query: str, limit: int = 8) -> List[Dict[str, Any]]:
    """Resultados de canción para el buscador de la web: título, artista, carátula y duración."""
    q = (query or "").strip()
    if len(q) < 2 or q.startswith(("http://", "https://")):
        return []
    try:
        songs = await asyncio.wait_for(music_reco.get_engine().search(q, limit=limit), timeout=3.0)
    except Exception as e:
        logger.debug(f"Song search error: {e}")
        return []
    return [
        {
            "id": song.video_id,
            "title": song.title,
            "artist": song.artist,
            "album": song.album,
            "duration": song.duration or 0,
            "thumbnail": song.thumbnail or f"https://i.ytimg.com/vi/{song.video_id}/hqdefault.jpg",
            "url": song.url,
        }
        for song in songs
    ]


async def get_youtube_autocomplete(query: str) -> List[str]:
    """Backward-compatible wrapper for dashboard and legacy callers."""
    suggestions = await get_music_suggestions(query)
    return [name for name, _ in suggestions]



# Platform Detection and Extraction Helpers

SPOTIFY_TRACK_RE = re.compile(r"https?://open\.spotify\.com/(?:intl-[a-z]+/)?track/([a-zA-Z0-9]+)")
SPOTIFY_ALBUM_RE = re.compile(r"https?://open\.spotify\.com/(?:intl-[a-z]+/)?album/([a-zA-Z0-9]+)")
SPOTIFY_PLAYLIST_RE = re.compile(r"https?://open\.spotify\.com/(?:intl-[a-z]+/)?playlist/([a-zA-Z0-9]+)")

DEEZER_TRACK_RE = re.compile(r"https?://(?:www\.)?deezer\.com/(?:[a-z]{2}/)?track/([0-9]+)")
DEEZER_PAGE_RE = re.compile(r"https?://deezer\.page\.link/([a-zA-Z0-9]+)")
APPLE_MUSIC_RE = re.compile(r"https?://music\.apple\.com/([a-z]{2}/)?(album|song)/([^/]+)/([0-9]+)")


async def resolve_spotify(url: str) -> List[str]:
    """Extract search queries from Spotify track, album, or playlist URL."""
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    queries = []
    try:
        timeout = aiohttp.ClientTimeout(total=6)
        async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
            # First attempt oEmbed for single track
            if SPOTIFY_TRACK_RE.search(url):
                oembed_url = f"https://open.spotify.com/oembed?url={urllib.parse.quote(url)}"
                try:
                    async with session.get(oembed_url) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            title = data.get("title")
                            if title:
                                queries.append(title)
                                return queries
                except Exception:
                    pass

            # Fallback / Album / Playlist: parse HTML title and description
            async with session.get(url) as resp:
                if resp.status == 200:
                    html = await resp.text()
                    title_match = re.search(r"<title>([^<]+)</title>", html)
                    if title_match:
                        raw_title = title_match.group(1).replace(" | Spotify", "").replace(" - Spotify", "")
                        # e.g. "Song - song and lyrics by Artist" -> "Song Artist"
                        clean_title = re.sub(r"\s*-\s*song and lyrics by\s*", " ", raw_title, flags=re.I)
                        clean_title = clean_title.strip()
                        if clean_title:
                            queries.append(clean_title)
    except Exception as e:
        logger.warning(f"Error resolving Spotify url {url}: {e}")
    return queries


async def resolve_deezer(url: str) -> List[str]:
    """Extract search queries from Deezer track URL."""
    queries = []
    track_match = DEEZER_TRACK_RE.search(url)
    if track_match:
        track_id = track_match.group(1)
        api_url = f"https://api.deezer.com/track/{track_id}"
        try:
            timeout = aiohttp.ClientTimeout(total=5)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(api_url) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        title = data.get("title", "")
                        artist = data.get("artist", {}).get("name", "")
                        if title:
                            queries.append(f"{title} {artist}".strip())
                            return queries
        except Exception as e:
            logger.warning(f"Error querying Deezer API: {e}")
    return queries


async def resolve_apple_music(url: str) -> List[str]:
    """Extract search queries from Apple Music URL."""
    queries = []
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    try:
        timeout = aiohttp.ClientTimeout(total=5)
        async with aiohttp.ClientSession(headers=headers, timeout=timeout) as session:
            async with session.get(url) as resp:
                if resp.status == 200:
                    html = await resp.text()
                    title_match = re.search(r"<title>([^<]+)</title>", html)
                    if title_match:
                        raw = title_match.group(1)
                        # e.g. "Yellow by Coldplay on Apple Music"
                        raw = re.sub(r"\s+on Apple Music", "", raw, flags=re.I)
                        raw = re.sub(r"\s+by\s+", " ", raw, flags=re.I)
                        if raw.strip():
                            queries.append(raw.strip())
    except Exception as e:
        logger.warning(f"Error resolving Apple Music url: {e}")
    return queries


def has_impersonate_support() -> bool:
    try:
        import curl_cffi  # noqa: F401
        return True
    except ImportError:
        return False


def build_ytdlp_cmd(args: List[str], impersonate: bool = True) -> List[str]:
    """Construct base yt-dlp command using dabot-dj's identical parameters."""
    cmd = ["yt-dlp"]
    js_rt = get_js_runtime()
    if js_rt:
        cmd.extend(["--js-runtimes", js_rt])
    if impersonate and has_impersonate_support():
        cmd.extend(["--impersonate", "chrome"])
    cmd.extend(["--remote-components", "ejs:github"])
    cookie_path = get_cookie_file()
    if cookie_path:
        cmd.extend(["--cookies", cookie_path])
    cmd.extend(args)
    return cmd


# Tope de canciones que entran de golpe desde una playlist o un álbum.
MAX_COLLECTION = 150


async def _flat_search_track(query: str, req_id: int, req_name: str) -> Optional["MusicTrack"]:
    """Primer resultado de YouTube para un texto, sin extraer formatos (rápido)."""
    try:
        rows = await _search_youtubei(query, limit=1)
        if rows:
            row = rows[0]
            return _youtube_track(
                row["id"], row["title"], row["duration"], row["uploader"], req_id, req_name, from_search=True
            )
    except Exception as e:
        logger.debug(f"Búsqueda rápida no disponible para '{query}': {e}")
    cmd = build_ytdlp_cmd(["--dump-json", "--flat-playlist", f"ytsearch1:{query}"])
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=20.0)
    except Exception:
        return None
    for line in stdout.decode("utf-8", errors="ignore").splitlines():
        try:
            info = json.loads(line)
        except ValueError:
            continue
        vid = info.get("id")
        if not vid:
            continue
        page = f"https://www.youtube.com/watch?v={vid}"
        return MusicTrack(
            id=vid,
            title=info.get("title") or query,
            url=page,
            webpage_url=page,
            duration=int(info.get("duration") or 0),
            thumbnail=f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
            uploader=info.get("uploader") or info.get("channel") or "YouTube",
            requester_id=req_id,
            requester_name=req_name,
            platform="youtube",
        )
    return None


async def _tracks_from_link_songs(songs: List[Any], req_id: int, req_name: str) -> List["MusicTrack"]:
    """Pasa las canciones de un álbum o playlist de Spotify/Apple Music a pistas reproducibles.

    Cada una se busca en YouTube Music (varias a la vez, décimas de segundo por canción).
    Las pocas que no aparezcan ahí se buscan en YouTube; si tampoco, se omiten.
    """
    engine = music_reco.get_engine()
    gate = asyncio.Semaphore(6)

    async def match(song: Any) -> Optional[Any]:
        async with gate:
            try:
                return await engine.find_song(song.title, song.artist, song.duration)
            except Exception:
                return None

    found = await asyncio.gather(*(match(song) for song in songs))
    slow_gate = asyncio.Semaphore(3)
    budget = 15  # búsquedas lentas como mucho, para no tener la orden esperando minutos

    async def fallback(song: Any) -> Optional[MusicTrack]:
        async with slow_gate:
            return await _flat_search_track(f"{song.artist} - {song.title}".strip(" -"), req_id, req_name)

    pending: Dict[int, "asyncio.Task[Optional[MusicTrack]]"] = {}
    for index, (song, hit) in enumerate(zip(songs, found)):
        if hit is None and budget > 0:
            budget -= 1
            pending[index] = asyncio.ensure_future(fallback(song))
    if pending:
        await asyncio.gather(*pending.values(), return_exceptions=True)

    tracks: List[MusicTrack] = []
    seen: set = set()
    for index, (song, hit) in enumerate(zip(songs, found)):
        track: Optional[MusicTrack] = None
        if hit is not None:
            track = MusicTrack(
                id=hit.video_id,
                title=song.title or hit.title,
                url=hit.url,
                webpage_url=hit.url,
                duration=hit.duration or song.duration or 0,
                thumbnail=hit.thumbnail or song.thumbnail or f"https://i.ytimg.com/vi/{hit.video_id}/hqdefault.jpg",
                uploader=song.artist or hit.artist or "YouTube",
                requester_id=req_id,
                requester_name=req_name,
                platform="youtube",
            )
        elif index in pending:
            task = pending[index]
            track = task.result() if not task.cancelled() and task.exception() is None else None
        if track is not None and track.id not in seen:
            seen.add(track.id)
            tracks.append(track)
    return tracks


YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be"}
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def youtube_video_id(url: str) -> Optional[str]:
    """El vídeo de un enlace de YouTube suelto. ``None`` si es una playlist u otra cosa."""
    try:
        parsed = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in YOUTUBE_HOSTS:
        return None
    query = urllib.parse.parse_qs(parsed.query)
    playlist = (query.get("list") or [""])[0]
    if playlist and not playlist.startswith(("RD", "UL", "LL")):
        return None
    if host.endswith("youtu.be"):
        found = parsed.path.strip("/").split("/")[0]
    elif parsed.path.startswith(("/shorts/", "/live/", "/embed/")):
        found = parsed.path.split("/")[2] if len(parsed.path.split("/")) > 2 else ""
    else:
        found = (query.get("v") or [""])[0]
    return found if _VIDEO_ID.match(found or "") else None


def start_info(video_id: str) -> "asyncio.Task[Dict[str, Any]]":
    """Pide la ficha en segundo plano. Si ya se está pidiendo, es la misma petición."""
    task = _info_tasks.get(video_id)
    if task is None or task.done():
        loop = asyncio.get_running_loop()
        task = asyncio.ensure_future(loop.run_in_executor(_INFO_EXECUTOR, info_store().fetch, video_id))
        task.add_done_callback(lambda done: (done.cancelled() or done.exception(), _info_tasks.pop(video_id, None)))
        _info_tasks[video_id] = task
    return task


def youtube_error(exc: BaseException) -> str:
    """El error de YouTube, dicho para una persona."""
    text = str(exc).strip() or type(exc).__name__
    lowered = text.lower()
    if audio_pipeline.needs_login(text):
        refresh_cookie_file()
        logger.critical("YouTube rechaza las cookies. Hay que renovar cookies.txt")
        return "YouTube pide iniciar sesión (hay que renovar las cookies del bot)"
    if "confirm your age" in lowered or ("age" in lowered and "restrict" in lowered):
        return "el vídeo tiene restricción de edad"
    if "private" in lowered:
        return "el vídeo es privado"
    if "unavailable" in lowered or "not available" in lowered or "removed" in lowered:
        return "el vídeo no está disponible"
    if "copyright" in lowered or "blocked" in lowered:
        return "el vídeo está bloqueado"
    if isinstance(exc, asyncio.TimeoutError):
        return "YouTube tardó demasiado"
    text = re.sub(r"^ERROR:\s*(\[[^\]]+\]\s*)?([\w-]{11}:\s*)?", "", text)
    return text if len(text) <= 160 else text[:157] + "..."


async def prepare_track(track: MusicTrack, timeout: float = 25.0) -> Optional[str]:
    """Deja la pista lista para sonar. Devuelve el motivo si no se puede reproducir."""
    if track.platform == "radio" or audio_cache().stored(track.id) is not None:
        return None
    page = track.webpage_url or ""
    if not _VIDEO_ID.match(track.id or "") or not (page == "" or youtube_video_id(page)):
        return None  # otra web: se encarga yt-dlp al bajarla
    if info_store().get(track.id) is not None:
        return None
    try:
        info = await asyncio.wait_for(asyncio.shield(start_info(track.id)), timeout=timeout)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        reason = youtube_error(exc)
        if audio_pipeline.is_permanent(str(exc)) or audio_pipeline.needs_login(str(exc)):
            return reason
        logger.info(f"No pude adelantar la ficha de {track.title}: {reason}")
        return None  # puede ser pasajero: se intentará por el camino largo
    if not track.duration:
        track.duration = int(info.get("duration") or 0)
    if track.from_search and audio_pipeline.announced_wait(info) > SLOW_VIDEO:
        await _swap_for_studio(track, audio_pipeline.announced_wait(info))
    return None


async def _swap_for_studio(track: MusicTrack, wait: float) -> None:
    """Con algunos vídeos YouTube no da el audio hasta pasados 10 o 20 segundos (el anuncio).

    Si la canción salió de una búsqueda, se usa su pista de estudio, que suele tardar dos.
    """
    clip = bool(_OFFICIAL_RE.search(track.title))
    title, _, artist = suggestion_label(track.title, track.uploader or "").partition(" - ")
    try:
        found = await asyncio.wait_for(
            music_reco.get_engine().find_song(title, artist or track.uploader or "", None if clip else track.duration), timeout=6
        )
    except Exception:
        return
    if found is None or found.video_id == track.id:
        return
    # Un videoclip puede durar más que la canción (presentación, créditos). Lo demás, no.
    if not clip and track.duration and found.duration and abs(track.duration - found.duration) > 25:
        return
    try:
        info = await asyncio.wait_for(asyncio.shield(start_info(found.video_id)), timeout=20)
    except Exception:
        return
    if audio_pipeline.announced_wait(info) > wait - 4:
        return
    logger.info(f"{track.title} haría esperar {wait:.0f} s; uso la pista de estudio {found.video_id}")
    track.id = found.video_id
    track.url = track.webpage_url = found.url
    track.duration = int(found.duration or info.get("duration") or track.duration or 0)


def open_source(
    track: MusicTrack, *, offset: float = 0.0, filter_name: Optional[str] = None, volume: float = 1.0
) -> audio_pipeline.PcmSource:
    """Abre la pista para sonar: del disco, según baja, en streaming o la emisora en directo."""
    if track.platform == "radio":
        return audio_pipeline.RadioSource(
            track.url, audio_filter=audio_pipeline.filter_graph(filter_name), volume=volume
        )
    return audio_pipeline.open_track(
        cache=audio_cache(),
        video_id=track.id,
        url=track.webpage_url or f"https://www.youtube.com/watch?v={track.id}",
        label=track.label,
        duration=track.duration,
        offset=offset,
        filter_name=filter_name,
        volume=volume,
        remote_components=REMOTE_COMPONENTS,
        info_file=info_store().get(track.id),
        cookie_file=lambda _source: get_cookie_file(),
    )


async def warm_up() -> None:
    """Deja caliente el extractor de YouTube para que la primera canción no pague el arranque."""
    started = time.monotonic()
    try:
        await asyncio.wait_for(asyncio.shield(start_info("jNQXAC9IVRw")), timeout=40)
        logger.info(f"Extractor de YouTube listo ({time.monotonic() - started:.1f} s)")
    except Exception as exc:
        logger.warning(f"El extractor de YouTube no respondió al arrancar: {youtube_error(exc)}")


async def _search_youtubei(query: str, limit: int = 1) -> List[Dict[str, Any]]:
    """La búsqueda de YouTube, pedida directamente: décimas en vez de dos segundos."""
    payload = {
        "context": {"client": {"clientName": "WEB", "clientVersion": "2.20251001.00.00", "hl": "es", "gl": "ES"}},
        "query": query,
        "params": "EgIQAQ==",  # solo vídeos
    }
    timeout = aiohttp.ClientTimeout(total=4)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post("https://www.youtube.com/youtubei/v1/search?prettyPrint=false", json=payload) as resp:
            if resp.status != 200:
                return []
            data = await resp.json(content_type=None)
    renderers: List[dict] = []
    _collect_video_renderers(data, renderers)
    rows: List[Dict[str, Any]] = []
    for renderer in renderers:
        vid = renderer.get("videoId")
        title = _renderer_text(renderer.get("title"))
        if not isinstance(vid, str) or not _VIDEO_ID.match(vid) or not title:
            continue
        rows.append({
            "id": vid,
            "title": title,
            "uploader": _renderer_text(renderer.get("ownerText")) or "YouTube",
            "duration": parse_time_str(_renderer_text(renderer.get("lengthText"))) or 0,
        })
        if len(rows) >= limit:
            break
    return rows


def _youtube_track(
    vid: str, title: str, duration: int, uploader: str, req_id: int, req_name: str, thumbnail: str = "", from_search: bool = False
) -> MusicTrack:
    page = f"https://www.youtube.com/watch?v={vid}"
    return MusicTrack(
        id=vid,
        title=title or "Canción desconocida",
        url=page,
        webpage_url=page,
        duration=int(duration or 0),
        thumbnail=thumbnail or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
        uploader=uploader or "YouTube",
        requester_id=req_id,
        requester_name=req_name,
        platform="youtube",
        from_search=from_search,
    )


async def extract_track_info(query: str, requester: Any, *, predownload: bool = False) -> Tuple[List[MusicTrack], Optional[str]]:
    """
    Given a query or URL, extract one or more MusicTrack objects.
    Returns (tracks, error_message).

    Con ``predownload`` (no suena nada y la canción va a empezar ya) se adelanta también la ficha
    completa, para no esperarla después.
    """
    req_id = getattr(requester, "id", 0)
    req_name = getattr(requester, "display_name", str(requester))
    query = query.strip()

    # Spotify y Apple Music: del enlace se leen las canciones (una, un álbum o una playlist
    # entera) y cada una se empareja con su pista de estudio. De ahí no sale audio.
    link_songs = await music_reco.fetch_link_songs(query, limit=MAX_COLLECTION)
    if link_songs is not None:
        service = "Spotify" if "spotify" in query.lower() else "Apple Music"
        if not link_songs:
            # Último recurso para una canción suelta: el título de la página, como antes.
            fallback = await (resolve_spotify(query) if service == "Spotify" else resolve_apple_music(query))
            if not fallback:
                return [], f"No se pudo leer ese enlace de {service}. Comprueba que es público."
            query = fallback[0]
        elif len(link_songs) == 1:
            song = link_songs[0]
            match = await music_reco.get_engine().find_song(song.title, song.artist, song.duration)
            # Con el enlace exacto de la pista sigue el camino normal (y baja ya el audio si toca).
            query = match.url if match else f"{song.artist} {song.title}".strip()
        else:
            tracks = await _tracks_from_link_songs(link_songs, req_id, req_name)
            if not tracks:
                return [], f"No encontré en YouTube las canciones de ese enlace de {service}."
            return tracks, None

    elif "deezer.com" in query or "deezer.page.link" in query:
        deezer_queries = await resolve_deezer(query)
        if not deezer_queries:
            return [], (
                "Deezer no deja leer sus enlaces desde este servidor. "
                "Escribe el nombre de la canción o pega un enlace de Spotify, Apple Music o YouTube."
            )
        query = deezer_queries[0]

    is_url = query.startswith("http://") or query.startswith("https://")
    if is_url and not await music_reco.is_public_http_url(query):
        return [], "Ese enlace no es válido."

    # Caminos rápidos: un vídeo suelto de YouTube y las búsquedas por texto.
    if is_url:
        video_id = youtube_video_id(query)
        if video_id:
            try:
                info = await asyncio.wait_for(asyncio.shield(start_info(video_id)), timeout=30.0)
                return [_youtube_track(
                    video_id, info.get("title") or "", info.get("duration") or 0,
                    info.get("artist") or info.get("uploader") or info.get("channel") or "", req_id, req_name,
                    info.get("thumbnail") or "",
                )], None
            except Exception as exc:
                reason = youtube_error(exc)
                if audio_pipeline.is_permanent(str(exc)) or audio_pipeline.needs_login(str(exc)):
                    return [], f"No se puede reproducir: {reason}."
                logger.info(f"La ficha rápida de {video_id} falló ({reason}); pruebo con yt-dlp")
    else:
        try:
            rows = await _search_youtubei(query, limit=1)
        except Exception as exc:
            rows = []
            logger.info(f"Búsqueda rápida no disponible ({exc or type(exc).__name__}); uso yt-dlp")
        if rows:
            row = rows[0]
            if predownload:
                start_info(row["id"])
            return [_youtube_track(
                row["id"], row["title"], row["duration"], row["uploader"], req_id, req_name, from_search=True
            )], None

    # El camino de siempre: yt-dlp (playlists, otras webs y lo que falle por los rápidos).
    search_target = query if is_url else f"ytsearch1:{query}"
    is_playlist = is_url and ("playlist" in query.lower() or "list=" in query.lower())
    cmd = build_ytdlp_cmd([
        "--dump-json",
        "--skip-download",
        *(["--flat-playlist", "--playlist-end", str(MAX_COLLECTION)] if is_playlist else ["--no-playlist"]),
        "--default-search", "ytsearch",
        search_target
    ])

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=35.0)
    except asyncio.TimeoutError:
        proc.kill()
        return [], "La búsqueda tardó demasiado tiempo en responder."
    except Exception as e:
        return [], f"Error al ejecutar yt-dlp: {e}"

    if proc.returncode != 0 and not stdout:
        err_msg = stderr.decode("utf-8", errors="ignore").strip()
        logger.warning(f"yt-dlp extract failed: {err_msg}")
        reason = youtube_error(RuntimeError(err_msg))
        if "--impersonate" in cmd and not audio_pipeline.is_permanent(err_msg):
            cmd_fallback = [c for c in cmd if c not in ("chrome", "--impersonate")]
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd_fallback,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE
                )
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=35.0)
            except Exception:
                pass
        if proc.returncode != 0 and not stdout:
            return [], f"No se encontraron resultados: {reason}."

    tracks: List[MusicTrack] = []
    lines = stdout.decode("utf-8", errors="ignore").strip().splitlines()

    for line in lines:
        if not line.strip():
            continue
        try:
            info = json.loads(line)
            info_store().put(info)
            # If it's a playlist entry, resolve fields
            vid_id = info.get("id") or info.get("url") or ""
            webpage = info.get("webpage_url") or (f"https://www.youtube.com/watch?v={vid_id}" if vid_id else "")
            title = info.get("title") or "Canción desconocida"
            duration = int(info.get("duration") or 0)
            uploader = info.get("uploader") or info.get("channel") or "Desconocido"

            thumb = info.get("thumbnail") or ""
            if not thumb and info.get("thumbnails"):
                thumb = info["thumbnails"][-1].get("url", "")
            if not thumb and vid_id:
                thumb = f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg"

            track = MusicTrack(
                id=vid_id,
                title=title,
                url=webpage,
                webpage_url=webpage,
                duration=duration,
                thumbnail=thumb,
                uploader=uploader,
                requester_id=req_id,
                requester_name=req_name,
                platform="youtube",
            )
            tracks.append(track)
        except Exception as e:
            logger.warning(f"Error parsing yt-dlp JSON line: {e}")

    if not tracks:
        return [], "No se encontró ninguna pista para reproducir."

    return tracks, None


async def download_track_file(track: MusicTrack) -> Optional[str]:
    """Baja el audio de la pista al disco y devuelve dónde está (``None`` si no se pudo).

    Una sola descarga por canción, aunque la pidan dos a la vez o ya esté sonando según baja.
    """
    if track.platform == "radio":
        track.is_downloaded = True
        track.file_path = track.url
        return track.url
    if track.file_path and os.path.exists(track.file_path):
        track.is_downloaded = True
        return track.file_path
    cache = audio_cache()
    path = cache.stored(track.id)
    if path is None:
        if not track.duration or track.duration > audio_pipeline.MAX_CACHED_SECONDS:
            return None  # un directo o algo larguísimo: se oye en streaming
        track.is_downloading = True
        try:
            if await prepare_track(track) is not None:
                return None
            page = track.webpage_url or f"https://www.youtube.com/watch?v={track.id}"
            cache.remember(track.id, page, None, track.label, info_file=info_store().get(track.id))
            # Se espera preguntando, no en un hilo: si cancelan (un salto), no queda nada ocupado.
            deadline = time.monotonic() + 120.0
            while cache.pending(track.id) and time.monotonic() < deadline:
                await asyncio.sleep(0.1)
            path = cache.stored(track.id)
        finally:
            track.is_downloading = False
    if path is None:
        logger.warning(f"No pude bajar {track.title}: {cache.failure(track.id) or 'sin detalle'}")
        return None
    track.file_path = str(path)
    track.is_downloaded = True
    return track.file_path


def is_valid_music_track(
    title: str,
    duration: Optional[Union[int, float]] = None,
    uploader: Optional[str] = None
) -> bool:
    """¿Es una canción suelta? Descarta mixes, recopilaciones, podcasts y vídeos que no son música.

    La lógica vive en utils/music_reco.py, que comparten Dabot y los Dabot's DJ.
    """
    return music_reco.is_valid_music_track(title, duration, uploader)


def autoplay_ok(track: "MusicTrack") -> bool:
    """El recomendador ya revisó sus canciones con más datos (tipo de pista, álbum).
    Lo demás pasa por el filtro de títulos."""
    return bool(getattr(track, "vetted", False)) or is_valid_music_track(track.title, track.duration, track.uploader)


def session_for_reco(tracks: List[MusicTrack]) -> List["music_reco.Played"]:
    """La sesión (de antigua a actual) en el formato del recomendador."""
    return [
        music_reco.Played(
            video_id=t.id,
            title=t.title,
            artist=t.uploader or "",
            duration=t.duration or None,
            # Las del autoplay y las de «similares» llevan requester_id 0.
            requested=bool(t.requester_id),
            skipped=bool(getattr(t, "skipped", False)),
        )
        for t in tracks
        if t and t.id and t.platform != "radio"
    ]


async def fetch_autoplay_candidates(
    track: MusicTrack,
    history_ids: set,
    seed_offset: int = 0,
    ai_context: Optional[dict] = None,
    *,
    session: Optional[List[MusicTrack]] = None,
    count: int = 5,
) -> List[MusicTrack]:
    """
    Canciones para seguir la sesión, al estilo de la radio de Spotify.

    ``session`` es lo que ha sonado (de antiguo a actual). El recomendador parte de lo
    que la gente pidió, saca la radio de su pista de estudio en YouTube Music y descarta
    mixes, directos, covers, versiones aceleradas y repeticiones de la misma canción.
    Devuelve hasta ``count`` pistas, la mejor primero.
    """
    tracks = list(session or [])
    if not any(t.id == track.id for t in tracks):
        tracks.append(track)
    blocked = set(history_ids) | {track.id}

    async def youtube_mix(video_id: str) -> List[dict]:
        found = await _legacy_autoplay_candidates(track, blocked, seed_offset, ai_context)
        return [{"id": t.id, "title": t.title, "duration": t.duration, "uploader": t.uploader, "thumbnail": t.thumbnail} for t in found]

    try:
        picks = await asyncio.wait_for(
            music_reco.get_engine().recommend(
                session_for_reco(tracks),
                count=count,
                exclude_ids=blocked,
                ai_context=ai_context,
                legacy_fetch=youtube_mix,
            ),
            timeout=25.0,
        )
    except Exception as e:
        logger.info(f"Recomendador no disponible ({e}); uso el mix de YouTube")
        picks = []
    if not picks:
        return await _legacy_autoplay_candidates(track, blocked, seed_offset, ai_context)

    out: List[MusicTrack] = []
    for pick in picks:
        logger.info(f"Autoplay eligió {pick.label} ({pick.video_id}, {pick.kind or pick.source}, nota {pick.score:.2f})")
        out.append(MusicTrack(
            id=pick.video_id,
            title=pick.title,
            url=pick.url,
            webpage_url=pick.url,
            duration=pick.duration or 0,
            thumbnail=pick.thumbnail or f"https://i.ytimg.com/vi/{pick.video_id}/hqdefault.jpg",
            uploader=pick.artist or "Autoplay",
            requester_id=0,
            requester_name="📻 Autoplay",
            platform="youtube",
            vetted=True,
        ))
    return out


async def _legacy_autoplay_candidates(
    track: MusicTrack,
    history_ids: set,
    seed_offset: int = 0,
    ai_context: Optional[dict] = None
) -> List[MusicTrack]:
    """
    El autoplay de antes: mix de YouTube (RD) y búsquedas por artista con yt-dlp.
    Solo se usa si YouTube Music no responde o no da ninguna candidata.
    """
    candidates: List[MusicTrack] = []

    def _make_track(info: dict) -> Optional[MusicTrack]:
        vid_id = info.get("id")
        if not vid_id or vid_id in history_ids or vid_id == track.id:
            return None
        title = info.get("title", "")
        duration = int(info.get("duration") or 0)
        uploader = info.get("uploader") or info.get("channel") or ""

        # Strict song validation: discard mixes, podcasts, long compilations, memes
        if not is_valid_music_track(title, duration, uploader):
            return None

        return MusicTrack(
            id=vid_id,
            title=title or "Canción similar",
            url=f"https://www.youtube.com/watch?v={vid_id}",
            webpage_url=f"https://www.youtube.com/watch?v={vid_id}",
            duration=duration,
            thumbnail=info.get("thumbnail") or f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg",
            uploader=uploader or "Autoplay",
            requester_id=0,
            requester_name="📻 Autoplay",
            platform="youtube"
        )

    # 1. AI Session Anchor: If this session was initiated via AI DJ, seed candidates
    #    with artists and genres specifically related to the user's initial prompt.
    if ai_context and (ai_context.get("main_artists") or ai_context.get("genres")):
        ai_artists = ai_context.get("main_artists") or []
        ai_genres = ai_context.get("genres") or []
        ai_queries: List[str] = []
        if ai_artists:
            sampled_artists = random.sample(ai_artists, min(2, len(ai_artists)))
            for art in sampled_artists:
                ai_queries.append(f"ytsearch6:{art} official audio")
                ai_queries.append(f"ytsearch6:{art} songs")
        if ai_genres:
            g = random.choice(ai_genres)
            ai_queries.append(f"ytsearch6:{g} songs")

        random.shuffle(ai_queries)
        for q in ai_queries[:2]:
            cmd_ai = build_ytdlp_cmd([
                "--flat-playlist",
                "--dump-json",
                q
            ])
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd_ai,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL
                )
                stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=8.0)
                for line in stdout.decode("utf-8", errors="ignore").strip().splitlines():
                    if not line:
                        continue
                    try:
                        info = json.loads(line)
                        t = _make_track(info)
                        if t:
                            candidates.append(t)
                    except Exception:
                        continue
            except Exception as e:
                logger.debug(f"AI autoplay search failed for '{q}': {e}")

    # 2. Try YouTube RD Mix — fetch 25 items from a random offset to get
    #    different songs every time instead of always the same first ~12.
    mix_url = f"https://www.youtube.com/watch?v={track.id}&list=RD{track.id}"
    rand_start = random.randint(1, 8) + seed_offset
    rand_end = rand_start + 24  # fetch 25 items from that offset

    cmd = build_ytdlp_cmd([
        "--flat-playlist",
        "--dump-json",
        "--playlist-start", str(rand_start),
        "--playlist-end", str(rand_end),
        mix_url
    ])

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=12.0)
        lines = stdout.decode("utf-8", errors="ignore").strip().splitlines()
        for line in lines:
            if not line:
                continue
            try:
                info = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = _make_track(info)
            if t:
                candidates.append(t)
    except Exception as e:
        logger.debug(f"RD Mix autoplay query failed: {e}")

    # Shuffle the RD-mix results so we don't always play in the same order
    random.shuffle(candidates)

    # 3. Artist-search fallback when RD mix gave too few usable candidates.
    #    Use clean audio queries to find genuine tracks instead of mixes or podcasts.
    if len(candidates) < 5:
        fallback_queries = []
        clean_artist = track.uploader or ""
        clean_artist = re.sub(r"\s*-\s*Topic|\s*VEVO", "", clean_artist, flags=re.I).strip()
        if clean_artist:
            fallback_queries.append(f"ytsearch8:{clean_artist} official audio")
            fallback_queries.append(f"ytsearch8:{clean_artist} popular songs")
            fallback_queries.append(f"ytsearch8:{clean_artist} top tracks")
        if track.title:
            clean_title = re.sub(r"\(.*?\)|\[.*?\]", "", track.title).strip()
            fallback_queries.append(f"ytsearch8:{clean_title} audio")
            if clean_artist:
                fallback_queries.append(f"ytsearch8:{clean_artist} {clean_title}")

        if fallback_queries:
            search_query = random.choice(fallback_queries)
            cmd2 = build_ytdlp_cmd([
                "--flat-playlist",
                "--dump-json",
                search_query
            ])
            try:
                proc2 = await asyncio.create_subprocess_exec(
                    *cmd2,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL
                )
                stdout2, _ = await asyncio.wait_for(proc2.communicate(), timeout=10.0)
                lines2 = stdout2.decode("utf-8", errors="ignore").strip().splitlines()
                fallback_tracks = []
                for line in lines2:
                    if not line:
                        continue
                    try:
                        info = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    t = _make_track(info)
                    if t:
                        fallback_tracks.append(t)
                random.shuffle(fallback_tracks)
                candidates.extend(fallback_tracks)
            except Exception as e:
                logger.debug(f"Search autoplay query failed: {e}")

    return candidates


# Tope de disco para canciones guardadas: pasado esto se borran las más antiguas.
CACHE_MAX_BYTES = 1500 * 1024 * 1024


def clean_old_cache(max_age_hours: int = 12, max_bytes: int = CACHE_MAX_BYTES):
    """Remove cache files older than max_age_hours (and the oldest ones over max_bytes)."""
    cutoff = time.time() - (max_age_hours * 3600)
    files = []
    try:
        for f in os.listdir(CACHE_DIR):
            fpath = os.path.join(CACHE_DIR, f)
            if not os.path.isfile(fpath):
                continue
            stat = os.stat(fpath)
            if stat.st_mtime < cutoff:
                os.remove(fpath)
            else:
                files.append((stat.st_mtime, stat.st_size, fpath))
        total = sum(size for _, size, _ in files)
        for _, size, fpath in sorted(files):
            if total <= max_bytes:
                break
            os.remove(fpath)
            total -= size
    except Exception as e:
        logger.debug(f"Error cleaning music cache: {e}")
