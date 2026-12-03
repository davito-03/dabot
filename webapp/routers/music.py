"""Reproductor de música en la dashboard, letras, playlists en la nube y API interna de los DJ.

Movido desde dashboard_server.py. Lo que sigue en el núcleo se usa como core.NOMBRE
(se resuelve en cada llamada, así que los monkeypatch de los tests siguen valiendo).
"""
import asyncio
import datetime
import hmac
import json
import sqlite3
import time
from fastapi import Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from utils import music_reco
from utils import premium as premium_lib
from fastapi import APIRouter

import dashboard_server as core
from webapp.models import (
    AiMusicSessionRequest,
    InternalAiPlaylistRequest,
    MusicCommandModel,
    PlaylistCreateRequest,
)

router = APIRouter()

# Órdenes que tardan segundos porque buscan en YouTube o piden recomendaciones.
_SLOW_COMMANDS = {"play", "similar", "radio", "lofi", "load_tracks"}
# Órdenes que pueden hacer que un bot entre al canal de quien las manda. Si esa persona no
# está en el canal de ningún bot, no se dirigen al que suena en otra sala.
_JOIN_COMMANDS = {"play", "lofi", "radio", "ai_session", "load_tracks"}
# Lo que puede pedir el navegador. «load_tracks» solo lo genera el servidor al cargar una playlist.
_CLIENT_COMMANDS = {
    "pause", "resume", "skip", "stop", "seek", "volume", "autoplay", "loop", "remove", "clear",
    "shuffle", "move", "playnext", "play", "247", "lofi", "radio", "ai_session", "similar",
}

@router.get("/api/djs/status")
async def get_djs_status():
    """Devuelve el catálogo y estado operativo en tiempo real de los 4 Dabot's DJs."""
    djs_info = [
        {
            "id": 981863217515094046,
            "container": "dabot-dj-1",
            "name": "Dabot's DJ 1",
            "role": "Shogun Raiden",
            "label": "Invitar DJ 1 (Raiden)",
            "desc": "La soberana de la eternidad (Genshin Impact). Sonido contundente e impecable para salas principales.",
            "avatar": "https://cdn.discordapp.com/avatars/981863217515094046/303f5528d9002f06c419826699465679.png?size=256",
            "invite_url": "https://discord.com/oauth2/authorize?client_id=981863217515094046&permissions=37088832&scope=bot%20applications.commands",
            "online": True,
            "status": "ready"
        },
        {
            "id": 1559685914584948876,
            "container": "dabot-dj-2",
            "name": "Dabot's DJ 2",
            "role": "Lucyna Kushinada (Lucy)",
            "label": "Invitar DJ 2 (Lucy)",
            "desc": "Netrunner de Night City (Cyberpunk: Edgerunners). Ideal para ritmos urbanos, synthwave y noches de charla.",
            "avatar": "https://cdn.discordapp.com/avatars/1559685914584948876/37b61ae590ce29f3982b112328fa3521.png?size=256",
            "invite_url": "https://discord.com/oauth2/authorize?client_id=1559685914584948876&permissions=37088832&scope=bot%20applications.commands",
            "online": True,
            "status": "ready"
        },
        {
            "id": 1559694177946828870,
            "container": "dabot-dj-3",
            "name": "Dabot's DJ 3",
            "role": "Marin Kitagawa",
            "label": "Invitar DJ 3 (Marin)",
            "desc": "Cosplayer alegre (My Dress-Up Darling). Perfecta para pop, anime, j-pop y energía positiva entre amigos.",
            "avatar": "https://cdn.discordapp.com/avatars/1559694177946828870/536541d3a8d3ac5a71996276ce462023.png?size=256",
            "invite_url": "https://discord.com/oauth2/authorize?client_id=1559694177946828870&permissions=37088832&scope=bot%20applications.commands",
            "online": True,
            "status": "ready"
        },
        {
            "id": 1559695075494199368,
            "container": "dabot-dj-4",
            "name": "Dabot's DJ 4",
            "role": "L Lawliet",
            "label": "Invitar DJ 4 (L)",
            "desc": "El gran intelecto (Death Note). Diseñado para gaming táctico, lofi beats, estudio y concentración.",
            "avatar": "https://cdn.discordapp.com/avatars/1559695075494199368/2606910c95dc1aadb9d98496c6138fb9.png?size=256",
            "invite_url": "https://discord.com/oauth2/authorize?client_id=1559695075494199368&permissions=37088832&scope=bot%20applications.commands",
            "online": True,
            "status": "ready"
        }
    ]
    # Cada DJ escribe su latido en bot_fleet_runtime cada 30 s. Sin latido reciente, no está en línea.
    beats = await run_in_threadpool(_dj_heartbeats)
    now = datetime.datetime.now(datetime.timezone.utc)
    for dj in djs_info:
        beat = beats.get(str(dj["id"]))
        online = False
        if beat:
            try:
                seen = datetime.datetime.fromisoformat(beat["updated_at"])
                if seen.tzinfo is None:
                    seen = seen.replace(tzinfo=datetime.timezone.utc)
                online = (now - seen).total_seconds() < 120
            except (TypeError, ValueError):
                online = False
            dj["latency_ms"] = beat.get("latency_ms")
            dj["guild_count"] = beat.get("guild_count")
        dj["online"] = online
        dj["status"] = "ready" if online else "offline"
    return {
        "status": "ok",
        "total": len(djs_info),
        "online_count": sum(1 for dj in djs_info if dj["online"]),
        "djs": djs_info,
        "monitor_url": "https://status.davito.dev"
    }


def _dj_heartbeats() -> dict:
    try:
        conn = sqlite3.connect(core.DB_PATH, timeout=5)
        try:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT bot_id, latency_ms, guild_count, updated_at FROM bot_fleet_runtime WHERE bot_type = 'music_dj'"
            ).fetchall()
            return {str(r["bot_id"]): dict(r) for r in rows}
        finally:
            conn.close()
    except sqlite3.Error:
        return {}


@router.get("/api/music/autocomplete")
async def music_autocomplete_api(q: str = ""):
    from utils.music_core import get_music_suggestions
    rows = await get_music_suggestions(q[:120])
    return {
        "suggestions": [name for name, _ in rows],
        # value es lo que hay que mandar a reproducir (el enlace exacto de la canción).
        "items": [{"label": name, "value": value} for name, value in rows],
    }


@router.get("/api/music/search")
async def music_search_api(q: str = "", user = Depends(core.get_current_user)):
    """Buscador del reproductor: canciones con carátula, artista y duración."""
    from utils.music_core import search_songs
    return {"results": await search_songs(q[:120], limit=8)}


@router.get("/api/music/lyrics")
async def music_lyrics_api(q: str = ""):
    if not q or len(q.strip()) < 2:
        return {"status": "error", "message": "Parámetro 'q' requerido."}
    from utils.lyrics_provider import get_lyrics_for_query
    res = await get_lyrics_for_query(title=q.strip())
    if res and res.lyrics:
        return {
            "status": "ok",
            "title": res.title,
            "artist": res.artist,
            "lyrics": res.lyrics,
            "synced_lyrics": res.synced_lyrics,
            "provider": res.provider,
            "is_synced": res.is_synced,
            "instrumental": res.instrumental
        }
    return {"status": "not_found", "message": "No se encontraron letras."}


_STATE_COLUMNS = (
    "channel_id, voice_channel_id, is_playing, is_paused, current_track, queue, volume, "
    "loop_mode, autoplay, position, updated_at, is_247, radio_mode"
)
_MANY_BOTS_HINT = (
    "Hay {n} bots de música sonando en este servidor. Entra en el canal de voz del que quieras controlar."
)


def _select_player_state(db: sqlite3.Connection, gid: int, user_id) -> dict:
    """El estado que le toca ver a este usuario en este servidor.

    Cada bot (Dabot y los cuatro DJ) escribe su fila en music_bot_state con quién está en su
    canal de voz. Al usuario se le enseña el bot de su canal y ningún otro. Si no está con
    ninguno: el único que suene, o ninguno si hay varios.
    """
    cur = db.cursor()
    try:
        cur.execute(
            f"SELECT bot_id, bot_name, listeners, {_STATE_COLUMNS} FROM music_bot_state WHERE guild_id = ?",
            (gid,),
        )
        names = [col[0] for col in cur.description]
        rows = [dict(zip(names, row)) for row in cur.fetchall()]
    except sqlite3.OperationalError:
        rows = []  # la tabla aún no existe: ningún bot nuevo ha escrito todavía
    choice = music_reco.pick_bot_state(rows, user_id)
    # Ajustes que solo guarda Dabot en la tabla antigua (24/7, radio) para cuando no suena nada.
    try:
        cur.execute(f"SELECT {_STATE_COLUMNS} FROM music_player_state WHERE guild_id = ?", (gid,))
        legacy = cur.fetchone()
    except sqlite3.OperationalError:
        legacy = None  # esa tabla la crea el bot; en una base recién creada aún no está
    choice["legacy"] = dict(zip([c.strip() for c in _STATE_COLUMNS.split(",")], legacy)) if legacy else None
    return choice


@router.get("/api/guilds/{guild_id}/music/player")
async def get_guild_music_player(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    gid = int(guild_id)
    # Solo miembros del servidor pueden ver o controlar su reproductor.
    await core.require_guild_member(user, gid)
    today_str = datetime.date.today().isoformat()
    def _read_player_data():
        is_premium = user["user_id"] == core.SUPER_OWNER_ID
        if not is_premium:
            rec = premium_lib.guild_record_sync(db, gid)
            is_premium = bool(rec and rec.get("active"))
        try:
            row_usage = db.execute(
                "SELECT count FROM music_autoplay_usage WHERE guild_id = ? AND usage_date = ?",
                (gid, today_str),
            ).fetchone()
        except sqlite3.OperationalError:
            row_usage = None
        choice = _select_player_state(db, gid, user["user_id"])
        return is_premium, row_usage, choice

    is_premium, row_usage, choice = await run_in_threadpool(_read_player_data)
    autoplay_today = row_usage[0] if row_usage else 0
    row = choice["row"]
    legacy = choice["legacy"] or {}
    common = {
        "status": "ok",
        "is_premium": is_premium,
        "autoplay_today": autoplay_today,
        "autoplay_limit": 20,
        "in_channel": choice["in_channel"],
        "active_bots": choice["active_bots"],
        "hint": _MANY_BOTS_HINT.format(n=choice["active_bots"]) if row is None and choice["active_bots"] > 1 else None,
    }

    if not row:
        # Nada que enseñar: reproductor en reposo con los ajustes que Dabot tenga guardados.
        return {
            **common,
            "bot": None,
            "is_playing": False,
            "is_paused": False,
            "current_track": None,
            "queue": [],
            "volume": legacy.get("volume") if legacy.get("volume") is not None else 100,
            "loop_mode": legacy.get("loop_mode") or "off",
            "autoplay": bool(legacy.get("autoplay")) if legacy else True,
            "position": 0.0,
            "duration": 0,
            "is_247": bool(legacy.get("is_247")),
            "radio_mode": None,
        }

    def loads(raw, default):
        try:
            return json.loads(raw) if raw else default
        except ValueError:
            return default

    is_playing = bool(row["is_playing"])
    is_paused = bool(row["is_paused"])
    current_track = loads(row["current_track"], None)
    queue = loads(row["queue"], [])
    volume = row["volume"] if row["volume"] is not None else 100
    loop_mode = row["loop_mode"] or "off"
    autoplay = bool(row["autoplay"])
    stored_pos = float(row["position"] or 0.0)
    updated_at = float(row["updated_at"] or time.time())
    is_247 = bool(row["is_247"])
    radio_mode = row["radio_mode"]

    duration = (current_track.get("duration") or 0) if current_track else 0
    if is_playing and not is_paused and current_track:
        elapsed = time.time() - updated_at
        # Sin duración es una radio o un directo: la posición no tiene tope.
        position = min(stored_pos + elapsed, duration) if duration > 0 else stored_pos + elapsed
    else:
        position = stored_pos
    if current_track:
        # La letra tiene su propia ruta. Aquí serían kilobytes de más en cada consulta.
        for heavy in ("lyrics", "lyrics_synced", "file_path"):
            current_track.pop(heavy, None)
    for item in queue:
        if isinstance(item, dict):
            for heavy in ("lyrics", "lyrics_synced", "file_path"):
                item.pop(heavy, None)

    return {
        **common,
        "bot": {"id": str(row["bot_id"]), "name": row["bot_name"] or "Dabot", "voice_channel_id": str(row["voice_channel_id"])},
        "is_playing": is_playing,
        "is_paused": is_paused,
        "current_track": current_track,
        "queue": queue,
        "volume": volume,
        "loop_mode": loop_mode,
        "autoplay": autoplay,
        "position": round(position, 1),
        "duration": duration,
        "is_247": is_247,
        "radio_mode": radio_mode,
    }


def _current_track_json(db: sqlite3.Connection, gid: int, user_id):
    """(current_track, queue) en JSON crudo del bot que está viendo el usuario."""
    row = _select_player_state(db, gid, user_id)["row"]
    if not row:
        return None, None
    return row["current_track"], row["queue"]


@router.get("/api/guilds/{guild_id}/music/lyrics")
async def get_guild_music_lyrics(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    gid = int(guild_id)
    # Solo miembros del servidor pueden ver o controlar su reproductor.
    await core.require_guild_member(user, gid)
    current_raw, _ = await run_in_threadpool(_current_track_json, db, gid, user["user_id"])
    if not current_raw:
        return {"status": "not_playing", "message": "No hay ninguna canción reproduciéndose."}

    try:
        track_data = json.loads(current_raw)
    except Exception:
        return {"status": "error", "message": "Datos de pista no válidos."}

    if track_data.get("lyrics"):
        return {
            "status": "ok",
            "title": track_data.get("title"),
            "artist": track_data.get("lyrics_artist") or track_data.get("uploader"),
            "lyrics": track_data.get("lyrics"),
            "synced_lyrics": track_data.get("lyrics_synced"),
            "provider": track_data.get("lyrics_provider") or "LRCLIB",
            "is_synced": bool(track_data.get("lyrics_synced"))
        }

    from utils.lyrics_provider import get_lyrics_for_query
    res = await get_lyrics_for_query(
        title=track_data.get("title", ""),
        duration=track_data.get("duration"),
        uploader=track_data.get("uploader")
    )
    if res and res.lyrics:
        return {
            "status": "ok",
            "title": res.title,
            "artist": res.artist,
            "lyrics": res.lyrics,
            "synced_lyrics": res.synced_lyrics,
            "provider": res.provider,
            "is_synced": res.is_synced,
            "instrumental": res.instrumental
        }

    return {"status": "not_found", "message": f"No se encontró letra para: {track_data.get('title')}."}


@router.post("/api/guilds/{guild_id}/music/command")
async def post_guild_music_command(guild_id: int, cmd: MusicCommandModel, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    gid = int(guild_id)
    # Solo miembros del servidor pueden ver o controlar su reproductor.
    await core.require_guild_member(user, gid)
    
    is_premium = False
    if user["user_id"] == core.SUPER_OWNER_ID:
        is_premium = True
    else:
        rec = await run_in_threadpool(premium_lib.guild_record_sync, db, gid)
        if rec and rec.get("active"):
            is_premium = True

    if cmd.command not in _CLIENT_COMMANDS:
        raise HTTPException(status_code=400, detail="Orden de música desconocida.")
    if len(json.dumps(cmd.payload)) > 2000:
        raise HTTPException(status_code=413, detail="Demasiados datos en la orden.")

    if cmd.command in ("247", "ai_session") and not is_premium:
        raise HTTPException(status_code=403, detail="Esta función es exclusiva de Dabot Premium ⭐.")

    payload = dict(cmd.payload)
    payload["user_id"] = user["user_id"]
    payload["user_name"] = user.get("username", "Dashboard")
    payload.pop("target_bot_id", None)

    # La orden va al bot que este usuario está viendo (el de su canal de voz).
    choice = await run_in_threadpool(_select_player_state, db, gid, user["user_id"])
    if choice["row"]:
        if choice["in_channel"] or cmd.command not in _JOIN_COMMANDS:
            payload["target_bot_id"] = str(choice["row"]["bot_id"])
    elif choice["active_bots"] > 1 and cmd.command not in _JOIN_COMMANDS:
        raise HTTPException(status_code=409, detail=_MANY_BOTS_HINT.format(n=choice["active_bots"]))

    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, 
        "INSERT INTO music_commands (guild_id, command, payload, created_at, status) VALUES (?, ?, ?, ?, 'pending')",
        (gid, cmd.command, json.dumps(payload), time.time())
    )
    await run_in_threadpool(db.commit)
    cmd_id = cur.lastrowid

    # Buscar y añadir una canción tarda unos segundos; pausar o saltar, décimas. Se espera
    # lo justo para devolver ya el resultado (y el error, si lo hubo) en la misma respuesta.
    slow = cmd.command in _SLOW_COMMANDS or (cmd.command == "playnext" and payload.get("query"))
    deadline = time.monotonic() + (15.0 if slow else 2.0)
    status, result = "pending", {}
    while time.monotonic() < deadline:
        await asyncio.sleep(0.15)
        await run_in_threadpool(cur.execute, "SELECT status, result FROM music_commands WHERE id = ?", (cmd_id,))
        row = await run_in_threadpool(cur.fetchone)
        if row and row[0] in ("done", "error"):
            status = row[0]
            try:
                result = json.loads(row[1]) if row[1] else {}
            except ValueError:
                result = {}
            break
        if row:
            status = row[0]

    state = await get_guild_music_player(gid, user, db)
    state["command_status"] = status
    state["command_result"] = result if isinstance(result, dict) else {}
    return state


@router.post("/api/guilds/{guild_id}/music/ai-session")
async def post_guild_music_ai_session(
    guild_id: int, 
    req: AiMusicSessionRequest, 
    user = Depends(core.get_current_user), 
    db: sqlite3.Connection = Depends(core.get_db)
):
    gid = int(guild_id)
    # Solo miembros del servidor pueden ver o controlar su reproductor.
    await core.require_guild_member(user, gid)

    is_premium = False
    if user["user_id"] == core.SUPER_OWNER_ID:
        is_premium = True
    else:
        rec = await run_in_threadpool(premium_lib.guild_record_sync, db, gid)
        if rec and rec.get("active"):
            is_premium = True

    if not is_premium:
        raise HTTPException(status_code=403, detail="El DJ IA Inteligente es una función exclusiva de Dabot Premium ⭐.")

    cur = await run_in_threadpool(db.cursor)
    payload = {
        "prompt": req.prompt.strip(),
        "user_id": user["user_id"],
        "user_name": user.get("username", "Dashboard")
    }
    choice = await run_in_threadpool(_select_player_state, db, gid, user["user_id"])
    if choice["row"] and choice["in_channel"]:
        payload["target_bot_id"] = str(choice["row"]["bot_id"])
    await run_in_threadpool(cur.execute, 
        "INSERT INTO music_commands (guild_id, command, payload, created_at, status) VALUES (?, 'ai_session', ?, ?, 'pending')",
        (gid, json.dumps(payload), time.time())
    )
    await run_in_threadpool(db.commit)
    cmd_id = cur.lastrowid

    # Wait up to 15 seconds for AI generation and initial track queuing
    result_data = None
    for _ in range(30):
        await asyncio.sleep(0.5)
        await run_in_threadpool(cur.execute, "SELECT status, result FROM music_commands WHERE id = ?", (cmd_id,))
        row = await run_in_threadpool(cur.fetchone)
        if row and row[0] in ("done", "error"):
            try:
                result_data = json.loads(row[1]) if row[1] else {}
            except Exception:
                result_data = {"status": row[0]}
            break

    if result_data and result_data.get("error"):
        raise HTTPException(status_code=400, detail=result_data["error"])

    player_state = await get_guild_music_player(gid, user, db)
    return {
        "status": "ok",
        "session": result_data or {},
        "player": player_state
    }


def _internal_request_ok(request: Request) -> bool:
    """Internal calls (Dabot's DJ workers) authenticate with a shared token.

    The peer IP is not enough: Cloudflare tunnel traffic also arrives from 172.x.
    Anything that came through Cloudflare carries cf-ray and is never internal.
    """
    if not core.INTERNAL_API_TOKEN:
        return False
    if request.headers.get("cf-ray") or request.headers.get("cf-connecting-ip"):
        return False
    supplied = request.headers.get("x-internal-token") or ""
    return hmac.compare_digest(supplied, core.INTERNAL_API_TOKEN)


@router.post("/api/internal/generate-ai-playlist")
async def post_internal_ai_playlist(req: InternalAiPlaylistRequest, request: Request):
    if not _internal_request_ok(request):
        raise HTTPException(status_code=403, detail="Forbidden")
    from utils.ai_music import generate_ai_playlist
    res = await generate_ai_playlist(req.prompt)
    if not res:
        raise HTTPException(status_code=500, detail="Failed to generate AI playlist")
    return res


@router.get("/api/guilds/{guild_id}/music/playlists")
async def get_guild_music_playlists(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    gid = int(guild_id)
    await core.require_guild_member(user, gid)
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, "SELECT id, name, track_count, created_at FROM cloud_playlists WHERE guild_id = ? ORDER BY id DESC", (gid,))
    rows = await run_in_threadpool(cur.fetchall)
    is_premium = await run_in_threadpool(core._is_premium_guild, db, gid, user["user_id"])
    return {
        "playlists": [dict(r) for r in rows],
        "is_premium": is_premium,
        "max_playlists": 50 if is_premium else 1,
        "count": len(rows)
    }


@router.post("/api/guilds/{guild_id}/music/playlists")
async def save_guild_music_playlist(guild_id: int, req: PlaylistCreateRequest, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    gid = int(guild_id)
    await core.require_guild_member(user, gid)
    is_premium = await run_in_threadpool(core._is_premium_guild, db, gid, user["user_id"])
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, "SELECT COUNT(*) FROM cloud_playlists WHERE guild_id = ?", (gid,))
    count = (await run_in_threadpool(cur.fetchone))[0]
    limit = 50 if is_premium else 1
    if count >= limit:
        raise HTTPException(
            status_code=403,
            detail=f"Has alcanzado el límite de {limit} playlist{'s' if limit > 1 else ''}. Desbloquea Dabot Premium ⭐ para guardar hasta 50 playlists."
        )
    tracks_to_save = list(req.tracks)
    if not tracks_to_save:
        current_raw, queue_raw = await run_in_threadpool(_current_track_json, db, gid, user["user_id"])
        try:
            curr = json.loads(current_raw) if current_raw else None
            q = json.loads(queue_raw) if queue_raw else []
        except ValueError:
            curr, q = None, []
        if curr:
            tracks_to_save.append(curr)
        tracks_to_save.extend(q)
    
    if not tracks_to_save:
        raise HTTPException(status_code=400, detail="No hay canciones activas o en cola para guardar en la playlist.")
    
    await run_in_threadpool(cur.execute, 
        "INSERT INTO cloud_playlists (guild_id, user_id, name, tracks_json, track_count, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (gid, user["user_id"], req.name.strip(), json.dumps(tracks_to_save), len(tracks_to_save), datetime.datetime.now().isoformat())
    )
    await run_in_threadpool(db.commit)
    return {"ok": True, "message": f"Playlist '{req.name.strip()}' guardada con {len(tracks_to_save)} canciones."}


@router.post("/api/guilds/{guild_id}/music/playlists/{playlist_id}/load")
async def load_guild_music_playlist(guild_id: int, playlist_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    gid = int(guild_id)
    await core.require_guild_member(user, gid)
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, "SELECT tracks_json, name FROM cloud_playlists WHERE id = ? AND guild_id = ?", (playlist_id, gid))
    row = await run_in_threadpool(cur.fetchone)
    if not row:
        raise HTTPException(status_code=404, detail="Playlist no encontrada.")
    try:
        tracks = json.loads(row["tracks_json"])
    except ValueError:
        tracks = []
    # Una sola orden con las pistas ya guardadas. Antes iba una orden «play» por canción
    # (con la clave equivocada, así que no sonaba nada) y cada una repetía la búsqueda.
    slim = []
    for tr in tracks[:200]:
        if not isinstance(tr, dict):
            continue
        url = tr.get("webpage_url") or tr.get("url") or tr.get("uri")
        if not (url or tr.get("id") or tr.get("title")):
            continue
        slim.append({
            "id": tr.get("id"),
            "title": tr.get("title") or "Canción",
            "url": url,
            "duration": tr.get("duration") or 0,
            "thumbnail": tr.get("thumbnail") or "",
            "uploader": tr.get("uploader") or "",
            "platform": tr.get("platform") or "youtube",
        })
    if not slim:
        raise HTTPException(status_code=400, detail="La playlist no tiene canciones reproducibles.")
    load_payload = {"tracks": slim, "user_id": user["user_id"], "user_name": user.get("username", "Web")}
    choice = await run_in_threadpool(_select_player_state, db, gid, user["user_id"])
    if choice["row"] and choice["in_channel"]:
        load_payload["target_bot_id"] = str(choice["row"]["bot_id"])
    await run_in_threadpool(cur.execute, 
        "INSERT INTO music_commands (guild_id, command, payload, created_at, status) VALUES (?, 'load_tracks', ?, ?, 'pending')",
        (gid, json.dumps(load_payload), time.time())
    )
    await run_in_threadpool(db.commit)
    cmd_id = cur.lastrowid
    result = None
    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline:
        await asyncio.sleep(0.2)
        await run_in_threadpool(cur.execute, "SELECT status, result FROM music_commands WHERE id = ?", (cmd_id,))
        done = await run_in_threadpool(cur.fetchone)
        if done and done[0] in ("done", "error"):
            try:
                result = json.loads(done[1]) if done[1] else {}
            except ValueError:
                result = {}
            break
    if result is None:
        # Ningún bot la ha recogido todavía (nadie en un canal de voz, bot reiniciando…).
        return {
            "ok": True,
            "pending": True,
            "message": f"Playlist '{row['name']}' enviada. Si no empieza a sonar, entra en un canal de voz y vuelve a cargarla.",
        }
    if result.get("error"):
        raise HTTPException(status_code=400, detail=result["error"])
    added = result.get("added", len(slim))
    return {"ok": True, "message": f"Se han añadido {added} canciones de '{row['name']}' a la cola."}


@router.delete("/api/guilds/{guild_id}/music/playlists/{playlist_id}")
async def delete_guild_music_playlist(guild_id: int, playlist_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    gid = int(guild_id)
    await core.require_guild_member(user, gid)
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, "DELETE FROM cloud_playlists WHERE id = ? AND guild_id = ?", (playlist_id, gid))
    await run_in_threadpool(db.commit)
    return {"ok": True, "message": "Playlist eliminada correctamente."}
