"""
AI Music DJ and Playlist Generator for Dabot.
Curates intelligent playlists (15-30 songs) based on user prompts and maintains style-aware autoplay.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Dict, List, Optional

from utils import music_core, music_reco
from utils.gemini_client import generate_text
from utils.music_core import MusicTrack, build_ytdlp_cmd

logger = logging.getLogger("Dabot.AIMusic")

AI_MUSIC_PROMPT_TEMPLATE = """Eres un DJ profesional y curador musical de élite para un reproductor de música en streaming.
El usuario solicita una sesión musical con esta frase:
"{user_prompt}"

Tu objetivo es crear una sesión musical cohesiva, variada y de altísima calidad de entre 18 y 25 canciones que se adapten con total precisión al gusto, artistas, géneros y atmósfera sonora solicitados.
Incluye los temas más emblemáticos de los artistas mencionados y recomendaciones excelentes de artistas afines en estilo, vibra y tempo.

Responde ÚNICAMENTE con un objeto JSON válido con la siguiente estructura exacta:
{{
  "session_title": "Título corto y atractivo para la sesión musical (máx 50 caracteres)",
  "description": "Descripción breve y atractiva del estilo y vibra sonora (máx 140 caracteres)",
  "main_artists": ["Artista 1", "Artista 2", "Artista 3", "Artista 4", "Artista 5"],
  "genres": ["Género 1", "Género 2"],
  "tracks": [
    {{"artist": "Nombre del Artista", "title": "Nombre de la Canción", "query": "Artista - Canción"}}
  ]
}}

IMPORTANTE:
- La lista 'tracks' debe contener entre 18 y 25 canciones reales y existentes.
- Cada elemento de 'tracks' debe tener 'artist', 'title' y 'query' (donde query es 'Artista - Canción').
- Devuelve SOLO el JSON sin texto introductorio ni explicaciones fuera del bloque JSON.
"""


async def generate_ai_playlist(user_prompt: str) -> Optional[Dict[str, Any]]:
    """
    Generate an AI curated playlist (15-25 tracks) based on a natural language prompt.
    Returns a dict with session metadata and track queries.
    """
    user_prompt = (user_prompt or "").strip()
    if not user_prompt:
        return None

    prompt = AI_MUSIC_PROMPT_TEMPLATE.format(user_prompt=user_prompt)
    try:
        raw_res = await generate_text(prompt, timeout=25)
        if not raw_res:
            logger.warning("Gemini did not return any text for AI music playlist prompt.")
            return None

        # Clean markdown code blocks if present
        clean = re.sub(r"^```(?:json)?\s*", "", raw_res.strip(), flags=re.MULTILINE)
        clean = re.sub(r"```$", "", clean.strip(), flags=re.MULTILINE).strip()

        # Extract JSON object substring if extra text is present
        m = re.search(r"\{.*\}", clean, re.DOTALL)
        if m:
            clean = m.group(0)

        data = json.loads(clean)
        tracks_raw = data.get("tracks") or []
        if not isinstance(tracks_raw, list) or len(tracks_raw) < 5:
            logger.warning("AI playlist JSON missing tracks or has fewer than 5 tracks.")
            return None

        sanitized_tracks: List[Dict[str, str]] = []
        for t in tracks_raw:
            if not isinstance(t, dict):
                continue
            title = str(t.get("title") or "").strip()
            artist = str(t.get("artist") or "").strip()
            query = str(t.get("query") or "").strip()
            if not query and artist and title:
                query = f"{artist} - {title}"
            elif not query and title:
                query = title

            if query:
                sanitized_tracks.append({
                    "artist": artist or "Desconocido",
                    "title": title or query,
                    "query": query
                })

        if not sanitized_tracks:
            return None

        # Limit to max 30 tracks
        sanitized_tracks = sanitized_tracks[:30]

        session_title = str(data.get("session_title") or f"Sesión: {user_prompt[:30]}").strip()
        description = str(data.get("description") or "Selección inteligente de música personalizada.").strip()
        main_artists = [str(a).strip() for a in data.get("main_artists") or [] if str(a).strip()]
        genres = [str(g).strip() for g in data.get("genres") or [] if str(g).strip()]

        return {
            "session_title": session_title,
            "description": description,
            "main_artists": main_artists,
            "genres": genres,
            "prompt": user_prompt,
            "tracks": sanitized_tracks
        }
    except Exception as e:
        logger.error(f"Error generating AI playlist: {e}")
        return None


def _make_track_from_json(info: dict, requester: Any) -> Optional[MusicTrack]:
    vid_id = info.get("id") or info.get("url") or ""
    if not vid_id:
        return None
    webpage = info.get("webpage_url") or f"https://www.youtube.com/watch?v={vid_id}"
    title = info.get("title") or "Canción desconocida"
    duration = int(info.get("duration") or 0)
    uploader = info.get("uploader") or info.get("channel") or "YouTube"

    thumb = info.get("thumbnail") or ""
    if not thumb and info.get("thumbnails"):
        thumb = info["thumbnails"][-1].get("url", "")
    if not thumb:
        thumb = f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg"

    req_id = getattr(requester, "id", 0) if hasattr(requester, "id") else 0
    req_name = getattr(requester, "display_name", str(requester))

    return MusicTrack(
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


async def _resolve_without_process(query: str, requester: Any) -> Optional[MusicTrack]:
    """Décimas por canción. Lanzar yt-dlp para cada una costaba dos segundos y un núcleo entero."""
    req_id = getattr(requester, "id", 0) if hasattr(requester, "id") else 0
    req_name = getattr(requester, "display_name", str(requester))
    artist, dash, title = query.partition(" - ")
    if dash and title.strip():
        try:
            song = await asyncio.wait_for(music_reco.get_engine().find_song(title.strip(), artist.strip()), timeout=5)
            if song is not None:
                return music_core._youtube_track(
                    song.video_id, song.title, song.duration or 0, song.artist or artist, req_id, req_name, song.thumbnail or ""
                )
        except Exception as e:
            logger.debug(f"YouTube Music no encontró '{query}': {e}")
    try:
        rows = await music_core._search_youtubei(query, limit=1)
        if rows:
            row = rows[0]
            return music_core._youtube_track(
                row["id"], row["title"], row["duration"], row["uploader"], req_id, req_name, from_search=True
            )
    except Exception as e:
        logger.debug(f"Búsqueda rápida no disponible para '{query}': {e}")
    return None


async def resolve_single_flat_track(query: str, requester: Any) -> Optional[MusicTrack]:
    """Una canción a partir de su texto: YouTube Music, la búsqueda de YouTube o, si fallan, yt-dlp."""
    is_url = query.startswith("http://") or query.startswith("https://")
    if not is_url and query.strip():
        found = await _resolve_without_process(query, requester)
        if found is not None:
            return found
    search_target = query if is_url else f"ytsearch1:{query}"
    cmd = build_ytdlp_cmd([
        "--dump-json",
        "--flat-playlist",
        search_target
    ])
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=8.0)
        lines = stdout.decode("utf-8", errors="ignore").strip().splitlines()
        for line in lines:
            if not line.strip():
                continue
            try:
                info = json.loads(line)
                track = _make_track_from_json(info, requester)
                if track:
                    return track
            except Exception:
                continue
    except Exception as e:
        logger.debug(f"resolve_single_flat_track failed for '{query}': {e}")
    return None


async def resolve_ai_tracks_batch(
    queries: List[str],
    requester: Any,
    max_concurrency: int = 4
) -> List[MusicTrack]:
    """
    Resolve multiple track queries in parallel with bounded concurrency.
    """
    sem = asyncio.Semaphore(max_concurrency)

    async def _resolve_with_sem(q: str) -> Optional[MusicTrack]:
        async with sem:
            return await resolve_single_flat_track(q, requester)

    tasks = [_resolve_with_sem(q) for q in queries]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    tracks: List[MusicTrack] = []
    for res in results:
        if isinstance(res, MusicTrack):
            tracks.append(res)
    return tracks
