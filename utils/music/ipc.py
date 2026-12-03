"""Web dashboard IPC command consumer and routing ownership helpers."""

from __future__ import annotations

import json
import logging
import random
import re
import time
from typing import Any, Awaitable, Callable, List

import discord

from utils.music.dj import DJ_BOTS
from utils.music_core import (
    MusicTrack,
    autoplay_ok,
    create_radio_track,
    extract_track_info,
    fetch_autoplay_candidates,
)

logger = logging.getLogger("Dabot.Music")

# Segundos que vale una orden llegada desde la web. Pasado ese tiempo no se ejecuta.
COMMAND_MAX_AGE = 20.0
YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def normalize_loop_mode(raw: Any) -> str:
    """Normalize dashboard loop mode aliases into 'off', 'song', or 'queue'."""
    mode = str(raw or "off").lower()
    mode = {"track": "song", "one": "song", "all": "queue"}.get(mode, mode)
    return mode if mode in ("off", "song", "queue") else "off"


def parse_saved_tracks(payload: dict) -> List[MusicTrack]:
    """Build MusicTrack instances from dashboard serialized playlist payload."""
    user_id = int(payload.get("user_id") or 0)
    requester_name = str(payload.get("user_name") or "Dashboard Web")[:60]
    loaded: List[MusicTrack] = []
    for item in (payload.get("tracks") or [])[:200]:
        if not isinstance(item, dict) or item.get("platform") == "radio":
            continue
        vid = str(item.get("id") or "")
        if not YOUTUBE_ID_RE.match(vid):
            continue
        page = f"https://www.youtube.com/watch?v={vid}"
        loaded.append(
            MusicTrack(
                id=vid,
                title=str(item.get("title") or "Canción")[:200],
                url=page,
                webpage_url=page,
                duration=int(item.get("duration") or 0),
                thumbnail=str(item.get("thumbnail") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"),
                uploader=str(item.get("uploader") or "YouTube")[:100],
                requester_id=user_id,
                requester_name=requester_name,
                platform="youtube",
            )
        )
    return loaded


def command_is_mine(cog: Any, guild: discord.Guild, player: Any, payload: dict) -> bool:
    """¿Le toca a Dabot esta orden de la web, o a un Dabot's DJ del mismo servidor?

    Manda el canal de voz de quien pulsa: si está con un DJ, la orden es del DJ. Si no
    está en voz, la orden es del bot que esté sonando.
    """
    target = payload.get("target_bot_id")
    if target:
        # La web ya sabe qué bot está viendo el usuario y manda la orden a ese.
        me = getattr(cog.bot, "user", None)
        return me is not None and str(target) == str(me.id)
    connected = bool(player.voice_client and player.voice_client.is_connected())
    my_channel = player.voice_client.channel if connected else None
    try:
        member = guild.get_member(int(payload.get("user_id") or 0))
    except (TypeError, ValueError):
        member = None
    user_channel = member.voice.channel if member and member.voice and member.voice.channel else None
    dj_channels = {
        m.voice.channel.id
        for dj in DJ_BOTS
        if (m := guild.get_member(dj["id"])) and m.voice and m.voice.channel
    }
    if user_channel is not None:
        if my_channel is not None and my_channel.id == user_channel.id:
            return True
        if user_channel.id in dj_channels:
            return False
        # Canal sin bot de música: Dabot entra si está libre.
        return True
    if connected:
        return True
    return not dj_channels


def _requester(guild: discord.Guild, payload: dict):
    """Quién pulsó en la web y en qué canal de voz está: ``(miembro, canal)``, o ``None`` en lo que no se sepa."""
    user_id = payload.get("user_id")
    user = guild.get_member(user_id) if user_id else None
    return user, (user.voice.channel if (user and user.voice) else None)


async def _handle_pause(cog, guild, player, payload) -> dict:
    player.pause()
    return {"status": "ok"}


async def _handle_resume(cog, guild, player, payload) -> dict:
    player.resume()
    return {"status": "ok"}


async def _handle_skip(cog, guild, player, payload) -> dict:
    player.skip()
    return {"status": "ok"}


async def _handle_stop(cog, guild, player, payload) -> dict:
    await player.stop()
    return {"status": "ok"}


async def _handle_seek(cog, guild, player, payload) -> dict:
    await player.seek(float(payload.get("position", 0)))
    return {"status": "ok"}


async def _handle_volume(cog, guild, player, payload) -> dict:
    player.set_volume(int(payload.get("volume", 100)))
    return {"status": "ok"}


async def _handle_autoplay(cog, guild, player, payload) -> dict:
    val = bool(payload.get("enabled", True))
    player.autoplay = val
    if val:
        player.trigger_prefetch()
    else:
        player.prefetched_track = None
    return {"status": "ok"}


async def _handle_loop(cog, guild, player, payload) -> dict:
    player.loop_mode = normalize_loop_mode(payload.get("mode", "off"))
    return {"status": "ok"}


async def _handle_remove(cog, guild, player, payload) -> dict:
    player.remove(int(payload.get("index", 0)))
    return {"status": "ok"}


async def _handle_clear(cog, guild, player, payload) -> dict:
    player.clear()
    return {"status": "ok"}


async def _handle_shuffle(cog, guild, player, payload) -> dict:
    player.shuffle()
    return {"status": "ok"}


async def _handle_move(cog, guild, player, payload) -> dict:
    from_idx = int(payload.get("from_index", payload.get("from", 0)))
    to_idx = int(payload.get("to_index", payload.get("to", 0)))
    if 0 <= from_idx < len(player.queue) and 0 <= to_idx < len(player.queue):
        item = player.queue.pop(from_idx)
        player.queue.insert(to_idx, item)
        player.trigger_prefetch(force=True)
        return {"status": "ok", "moved": item.title}
    return {"status": "ok"}


async def _handle_playnext(cog, guild, player, payload) -> dict:
    idx = payload.get("index")
    jump = bool(payload.get("jump", False))
    result = {"status": "ok"}
    if idx is not None:
        pos = int(idx)
        if 0 <= pos < len(player.queue):
            item = player.queue.pop(pos)
            player.queue.insert(0, item)
            player.trigger_prefetch(force=True)
            result["played_next"] = item.title
            if jump:
                player.skip()
        return result

    q = str(payload.get("query", "")).strip()
    if q:
        user, _channel = _requester(guild, payload)
        tracks, _ = await extract_track_info(q, user or "Dashboard Web")
        if tracks:
            player.queue = tracks + player.queue
            player.trigger_prefetch(force=True)
            result["played_next"] = tracks[0].title
            if jump:
                player.skip()
    return result


async def _handle_play(cog, guild, player, payload) -> dict:
    query = str(payload.get("query") or payload.get("track") or "").strip()
    if not query:
        return {"status": "ok"}
    user, user_vc = _requester(guild, payload)
    if user_vc is not None and player.busy_elsewhere(user_vc):
        # Dabot ya suena en otra sala: igual que /play, se lo pasa a un DJ libre.
        free_dj = next(
            (
                dj
                for dj in DJ_BOTS
                if (m := guild.get_member(dj["id"]))
                and (not m.voice or not m.voice.channel or m.voice.channel.id == user_vc.id)
            ),
            None,
        )
        text_id = player.text_channel.id if player.text_channel else user_vc.id
        if free_dj and await cog.dispatch_to_dj(
            guild.id,
            user_vc.id,
            text_id,
            query,
            int(payload.get("user_id") or 0),
            str(payload.get("user_name") or "Dashboard Web"),
            target_bot_id=free_dj["id"],
        ):
            return {"status": "ok", "delegated": free_dj["name"], "title": f"{query[:60]} (con {free_dj['name']})"}
        return {"error": "Dabot está sonando en otro canal y no hay ningún Dabot's DJ libre en este servidor."}

    error = await player.ensure_voice(user_vc)
    if error:
        return {"error": error}
    idle = not player.current
    tracks, err = await extract_track_info(query, user or "Dashboard Web", predownload=idle)
    if not tracks:
        return {"error": err or "No se encontraron resultados."}
    if idle:
        player.queue.extend(tracks[1:])
        if not await player.play_track(tracks[0]):
            return {"error": f"No se pudo reproducir {tracks[0].title}."}
    else:
        player.queue.extend(tracks)
        player.trigger_prefetch()
    return {"status": "ok", "added": len(tracks), "title": tracks[0].title}


async def _handle_load_tracks(cog, guild, player, payload) -> dict:
    # Playlist guardada: las pistas vienen ya resueltas, no hay que buscarlas otra vez.
    _user, user_vc = _requester(guild, payload)
    error = await player.ensure_voice(user_vc)
    if error:
        return {"error": error}
    loaded = parse_saved_tracks(payload)
    if not loaded:
        return {"error": "La playlist no tiene canciones reproducibles."}
    if not player.current:
        first = loaded.pop(0)
        player.queue.extend(loaded)
        await player.play_track(first)
        return {"status": "ok", "added": len(loaded) + 1}
    player.queue.extend(loaded)
    player.trigger_prefetch()
    return {"status": "ok", "added": len(loaded)}


async def _handle_247(cog, guild, player, payload) -> dict:
    if not await cog.bot.db.is_guild_premium(guild, cog.bot):
        return {"error": "El Modo 24/7 requiere Dabot Premium ⭐"}
    val = bool(payload.get("enabled", not player.is_247))
    player.is_247 = val
    if val:
        player.cancel_disconnect()
    return {"status": "ok", "is_247": player.is_247}


async def _handle_radio(cog, guild, player, payload) -> dict:
    station = str(payload.get("station", "lofi")).lower()
    user, user_vc = _requester(guild, payload)
    track = create_radio_track(station, user or "Dashboard Radio")
    if track is None:
        return {"error": f"Estación '{station}' no encontrada"}
    error = await player.ensure_voice(user_vc)
    if error:
        return {"error": error}
    player.queue.clear()
    player.radio_mode = station
    if not await player.play_track(track):
        return {"error": "No se pudo conectar con la emisora."}
    return {"status": "ok", "radio": station}


async def _handle_lofi(cog, guild, player, payload) -> dict:
    return await _handle_radio(cog, guild, player, {**payload, "station": "lofi"})


async def _handle_ai_session(cog, guild, player, payload) -> dict:
    if not await cog.bot.db.is_guild_premium(guild, cog.bot):
        return {"error": "El DJ IA Inteligente requiere Dabot Premium ⭐"}
    user, user_vc = _requester(guild, payload)
    error = await player.ensure_voice(user_vc)
    if error:
        return {"error": error}
    from utils.ai_music import generate_ai_playlist

    ai_data = await generate_ai_playlist(str(payload.get("prompt", "")).strip())
    if ai_data and ai_data.get("tracks"):
        first_t, rem_t = await player.start_ai_session(ai_data, user or "Dashboard DJ IA")
        return {
            "status": "ok",
            "session_title": ai_data.get("session_title", "Sesión IA"),
            "tracks_count": (1 if first_t else 0) + len(rem_t),
            "now_playing": first_t.title if first_t else None,
        }
    return {"error": "No se pudieron obtener temas para esta petición con IA"}


async def _handle_similar(cog, guild, player, payload) -> dict:
    if not player.current:
        return {"error": "No hay ninguna canción en reproducción"}
    history_set = set(player.history)
    history_set.add(player.current.id)
    candidates = await fetch_autoplay_candidates(
        player.current,
        history_set,
        seed_offset=random.randint(1, 10),
        ai_context=player.ai_session_context,
        session=player.session_tracks(),
    )
    fresh = [c for c in candidates if c.id not in history_set and autoplay_ok(c)][:5]
    for t in fresh:
        t.requester_name = f"✨ Similar a {player.current.title[:20]}"
        player.queue.append(t)
    player.trigger_prefetch()
    return {"status": "ok", "added": len(fresh)}


_IPC_HANDLERS: dict[str, Callable[[Any, discord.Guild, Any, dict], Awaitable[dict]]] = {
    "pause": _handle_pause,
    "resume": _handle_resume,
    "skip": _handle_skip,
    "stop": _handle_stop,
    "seek": _handle_seek,
    "volume": _handle_volume,
    "autoplay": _handle_autoplay,
    "loop": _handle_loop,
    "remove": _handle_remove,
    "clear": _handle_clear,
    "shuffle": _handle_shuffle,
    "move": _handle_move,
    "playnext": _handle_playnext,
    "play": _handle_play,
    "load_tracks": _handle_load_tracks,
    "247": _handle_247,
    "lofi": _handle_lofi,
    "radio": _handle_radio,
    "ai_session": _handle_ai_session,
    "similar": _handle_similar,
}


async def poll_ipc_commands(cog: Any) -> None:
    """Poll and dispatch pending web dashboard commands claimed by this bot."""
    try:
        rows = await cog.bot.db.fetch_all(
            "SELECT id, guild_id, command, payload FROM music_commands "
            "WHERE status = 'pending' AND created_at > ? ORDER BY id ASC LIMIT 5",
            time.time() - COMMAND_MAX_AGE,
        )
        if not rows:
            return

        for row in rows:
            cmd_id, gid, cmd, raw_payload = row[0], row[1], row[2], row[3]
            try:
                payload = json.loads(raw_payload or "{}")
            except ValueError:
                payload = {}
            guild = cog.bot.get_guild(gid)
            if not guild:
                await cog.bot.db.execute(
                    "UPDATE music_commands SET status = 'error', result = ? WHERE id = ? AND status = 'pending'",
                    json.dumps({"error": "Guild not found"}),
                    cmd_id,
                )
                continue

            player = cog.get_player(guild)
            if not cog._command_is_mine(guild, player, payload):
                continue

            claimed = await cog.bot.db.execute_returning(
                "UPDATE music_commands SET status = 'processing' WHERE id = ? AND status = 'pending' RETURNING id",
                cmd_id,
            )
            if not claimed:
                continue

            try:
                handler = _IPC_HANDLERS.get(cmd)
                result = await handler(cog, guild, player, payload) if handler else {"status": "ok"}
                await player.update_np_message()
                await player.sync_state()
                await cog.bot.db.execute(
                    "UPDATE music_commands SET status = 'done', result = ? WHERE id = ?",
                    json.dumps(result),
                    cmd_id,
                )
            except Exception as ex:
                logger.error(f"Error handling IPC command {cmd}: {ex}")
                await cog.bot.db.execute(
                    "UPDATE music_commands SET status = 'error', result = ? WHERE id = ?",
                    json.dumps({"error": str(ex)}),
                    cmd_id,
                )
    except Exception as e:
        logger.debug(f"poll_commands_loop error: {e}")
