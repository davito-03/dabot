"""
Lyrics Provider Service for Dabot.
Integrates with LRCLIB (primary open lyrics database) and fallbacks to provide
accurate, synchronized and plain-text lyrics for music tracks playing in Discord.
Includes intelligent title/artist sanitization, background caching, and pagination.
"""

from __future__ import annotations

import logging
import re
import time
import urllib.parse
from dataclasses import dataclass, asdict
from typing import Optional, List, Dict, Tuple, Any

import aiohttp

logger = logging.getLogger("Dabot.LyricsProvider")

USER_AGENT = "DabotMusic/2.0 (https://dabot.davito.es)"
LRCLIB_API_BASE = "https://lrclib.net/api"
LYRICS_OVH_API_BASE = "https://api.lyrics.ovh/v1"

# In-memory cache: key -> (timestamp, LyricsResult)
_CACHE_TTL = 12 * 3600  # 12 hours
_lyrics_cache: Dict[str, Tuple[float, Optional[LyricsResult]]] = {}


@dataclass
class LyricsResult:
    title: str
    artist: str
    lyrics: str
    synced_lyrics: Optional[str] = None
    provider: str = "LRCLIB"
    source_url: Optional[str] = None
    instrumental: bool = False

    @property
    def is_synced(self) -> bool:
        return bool(self.synced_lyrics and self.synced_lyrics.strip())

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["is_synced"] = self.is_synced
        return d


def clean_track_info(title: str, uploader: str = "") -> Tuple[Optional[str], str, str]:
    """
    Sanitize music title and extract artist, track name, and a cleaned search query.
    Removes YouTube/platform noise like '(Official Video)', '[4K]', '(Audio)', etc.
    """
    raw = title.strip()
    # Remove common video / audio suffixes inside brackets or parentheses
    cleaned = re.sub(
        r"[\(\[\{]\s*(?:official\s*(?:music)?\s*video|official\s*audio|video\s*oficial|"
        r"audio\s*oficial|lyric\s*video|lyrics|letra|videoclip|hd|4k|hq|remastered(?:\s*\d+)?|"
        r"explicit|visualizer|clip\s*officiel|live(?:\s*(?:in|at|performance|version))?|"
        r"en\s*vivo|en\s*directo|audio)\s*[\)\]\}]",
        "",
        raw,
        flags=re.IGNORECASE,
    )
    # Remove trailing metadata like "| ...", "- YouTube"
    cleaned = re.sub(r"\s*\|\s*.*$", "", cleaned)
    cleaned = re.sub(r"\s*-\s*YouTube$", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_#")

    artist: Optional[str] = None
    track: str = cleaned

    # Check for separator ' - ' commonly used on YouTube (Artist - Track)
    if " - " in cleaned:
        parts = cleaned.split(" - ", 1)
        artist_part = parts[0].strip()
        track_part = parts[1].strip()
        if artist_part and track_part:
            artist = artist_part
            track = track_part
    elif uploader:
        # Sanitize uploader if it looks like an artist channel
        up = uploader.strip()
        up = re.sub(r"\s*-\s*Topic$", "", up, flags=re.IGNORECASE)
        up = re.sub(r"VEVO$", "", up, flags=re.IGNORECASE)
        if up.lower() not in ["youtube", "vevo", "various artists", "unknown"]:
            artist = up.strip()

    # Also clean track title if it still has trailing (feat. ...) for exact matching
    clean_query = f"{artist} {track}".strip() if artist else track
    return artist, track, clean_query


def split_lyrics_to_pages(lyrics: str, max_chars: int = 3500) -> List[str]:
    """
    Split lyrics into readable pages adhering to Discord embed description character limits.
    Splits along verse / newline boundaries whenever possible.
    """
    if not lyrics:
        return []
    if len(lyrics) <= max_chars:
        return [lyrics.strip()]

    pages: List[str] = []
    lines = lyrics.split("\n")
    current_page: List[str] = []
    current_len = 0

    for line in lines:
        line_len = len(line) + 1  # count newline
        if current_len + line_len > max_chars and current_page:
            pages.append("\n".join(current_page).strip())
            current_page = [line]
            current_len = line_len
        else:
            current_page.append(line)
            current_len += line_len

    if current_page:
        pages.append("\n".join(current_page).strip())

    return pages


class LyricsProvider:
    """Lyrics client managing LRCLIB requests, fallbacks, and local memory caching."""

    def __init__(self):
        self._session: Optional[aiohttp.ClientSession] = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            headers = {"User-Agent": USER_AGENT}
            timeout = aiohttp.ClientTimeout(total=6.0)
            self._session = aiohttp.ClientSession(headers=headers, timeout=timeout)
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    def _get_from_cache(self, key: str) -> Optional[LyricsResult]:
        now = time.time()
        if key in _lyrics_cache:
            ts, res = _lyrics_cache[key]
            if now - ts < _CACHE_TTL:
                return res
            del _lyrics_cache[key]
        return None

    def _save_to_cache(self, key: str, res: Optional[LyricsResult]):
        if len(_lyrics_cache) > 1000:
            # Simple eviction of oldest entries
            oldest_keys = sorted(_lyrics_cache.keys(), key=lambda k: _lyrics_cache[k][0])[:200]
            for ok in oldest_keys:
                _lyrics_cache.pop(ok, None)
        _lyrics_cache[key] = (time.time(), res)

    async def _fetch_lrclib_get(
        self,
        session: aiohttp.ClientSession,
        track_name: str,
        artist_name: str,
        duration: Optional[int] = None,
    ) -> Optional[LyricsResult]:
        """Query LRCLIB exact get endpoint."""
        params: Dict[str, Any] = {
            "track_name": track_name,
            "artist_name": artist_name,
        }
        if duration and duration > 0:
            params["duration"] = int(duration)

        try:
            url = f"{LRCLIB_API_BASE}/get"
            async with session.get(url, params=params) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return self._parse_lrclib_data(data, track_name, artist_name)
        except Exception as e:
            logger.debug(f"LRCLIB get error: {e}")
        return None

    async def _fetch_lrclib_search(
        self,
        session: aiohttp.ClientSession,
        query: str,
        target_duration: Optional[int] = None,
    ) -> Optional[LyricsResult]:
        """Query LRCLIB search endpoint."""
        params = {"q": query}
        try:
            url = f"{LRCLIB_API_BASE}/search"
            async with session.get(url, params=params) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if isinstance(data, list) and data:
                        # Find best match: prefer ones with plainLyrics or syncedLyrics
                        candidates = [
                            item for item in data
                            if item.get("plainLyrics") or item.get("syncedLyrics") or item.get("instrumental")
                        ]
                        if not candidates:
                            candidates = data

                        best = candidates[0]
                        if target_duration and target_duration > 0:
                            # Pick candidate with duration closest to target
                            def dur_diff(item):
                                d = item.get("duration") or 0
                                return abs(d - target_duration) if d > 0 else 9999

                            best = min(candidates, key=dur_diff)

                        return self._parse_lrclib_data(
                            best,
                            best.get("trackName") or query,
                            best.get("artistName") or "Desconocido",
                        )
        except Exception as e:
            logger.debug(f"LRCLIB search error: {e}")
        return None

    def _parse_lrclib_data(self, data: Dict[str, Any], fallback_title: str, fallback_artist: str) -> Optional[LyricsResult]:
        title = data.get("trackName") or fallback_title
        artist = data.get("artistName") or fallback_artist
        plain = (data.get("plainLyrics") or "").strip()
        synced = (data.get("syncedLyrics") or "").strip()
        instrumental = bool(data.get("instrumental"))

        if instrumental:
            return LyricsResult(
                title=title,
                artist=artist,
                lyrics="🎵 Esta canción es instrumental (no contiene letra).",
                synced_lyrics=None,
                provider="LRCLIB",
                source_url="https://lrclib.net",
                instrumental=True,
            )

        if plain or synced:
            return LyricsResult(
                title=title,
                artist=artist,
                lyrics=plain if plain else "🎵 [Solo letra sincronizada disponible]",
                synced_lyrics=synced if synced else None,
                provider="LRCLIB",
                source_url="https://lrclib.net",
                instrumental=False,
            )
        return None

    async def _fetch_lyrics_ovh(
        self,
        session: aiohttp.ClientSession,
        artist_name: str,
        track_name: str,
    ) -> Optional[LyricsResult]:
        """Fallback query to Lyrics.ovh API."""
        try:
            art_enc = urllib.parse.quote(artist_name)
            trk_enc = urllib.parse.quote(track_name)
            url = f"{LYRICS_OVH_API_BASE}/{art_enc}/{trk_enc}"
            async with session.get(url) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    lyrics = (data.get("lyrics") or "").strip()
                    if lyrics:
                        return LyricsResult(
                            title=track_name,
                            artist=artist_name,
                            lyrics=lyrics,
                            synced_lyrics=None,
                            provider="Lyrics.ovh",
                            source_url="https://lyrics.ovh",
                            instrumental=False,
                        )
        except Exception as e:
            logger.debug(f"Lyrics.ovh error: {e}")
        return None

    async def get_lyrics(
        self,
        title: str,
        artist: Optional[str] = None,
        duration: Optional[int] = None,
        uploader: Optional[str] = None,
    ) -> Optional[LyricsResult]:
        """
        Main entry point to fetch lyrics for a track.
        Combines title sanitization, caching, LRCLIB exact/search, and fallback APIs.
        """
        if not title or not title.strip():
            return None

        clean_artist, clean_track, clean_query = clean_track_info(title, uploader or "")
        effective_artist = (artist or clean_artist or "").strip()
        effective_track = clean_track.strip()

        cache_key = f"{effective_artist.lower()}::{effective_track.lower()}" if effective_artist else clean_query.lower()
        cached = self._get_from_cache(cache_key)
        if cached is not None:
            return cached

        session = await self._get_session()
        result: Optional[LyricsResult] = None

        # 1. Try LRCLIB exact get if both track and artist are known
        if effective_artist and effective_track:
            result = await self._fetch_lrclib_get(session, effective_track, effective_artist, duration)

        # 2. Try LRCLIB search if exact get missed or no artist was split
        if not result:
            result = await self._fetch_lrclib_search(session, clean_query, duration)

        # 3. Fallback to Lyrics.ovh if still not found and artist exists
        if not result and effective_artist and effective_track:
            result = await self._fetch_lyrics_ovh(session, effective_artist, effective_track)

        self._save_to_cache(cache_key, result)
        return result


# Singleton instance
lyrics_provider = LyricsProvider()


async def get_lyrics_for_query(
    title: str,
    artist: Optional[str] = None,
    duration: Optional[int] = None,
    uploader: Optional[str] = None,
) -> Optional[LyricsResult]:
    """Helper function to fetch lyrics with the global provider."""
    return await lyrics_provider.get_lyrics(title=title, artist=artist, duration=duration, uploader=uploader)
