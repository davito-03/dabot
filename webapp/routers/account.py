"""Cuenta del usuario: perfil, sanciones y apelaciones propias, Last.fm y sesiones activas.

Movido desde dashboard_server.py. Lo que sigue en el núcleo se usa como core.NOMBRE
(se resuelve en cada llamada, así que los monkeypatch de los tests siguen valiendo).
"""
from starlette.concurrency import run_in_threadpool
import asyncio
import datetime
import json
import sqlite3
import time
from collections import defaultdict
from fastapi import Depends, HTTPException, Request
from fastapi import APIRouter

import dashboard_server as core
from webapp.models import (
    AppealMessageRequest,
    AppealSubmissionRequest,
    LastFMSetRequest,
)

router = APIRouter()

_rate_limits: dict[str, list[float]] = defaultdict(list)


def apply_rate_limit(key: str, max_requests: int, window_seconds: int, error_msg: str = None):
    now = time.time()
    valid_window = now - window_seconds
    _rate_limits[key] = [t for t in _rate_limits[key] if t > valid_window]
    if len(_rate_limits[key]) >= max_requests:
        retry_after = max(1, int(window_seconds - (now - _rate_limits[key][0])))
        msg = error_msg or f"Demasiadas peticiones. Por favor espera {retry_after} segundos."
        raise HTTPException(status_code=429, detail=msg, headers={"Retry-After": str(retry_after)})
    _rate_limits[key].append(now)


@router.get("/api/me/profile")
async def me_profile(user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    bot_ids = set(await core.fetch_bot_guilds())
    user_guilds = await core.fetch_user_guilds(user, strict=True)

    def _read_profile_data():
        cursor = db.cursor()
        cursor.execute(
            "SELECT guild_id, level, xp, weekly_xp FROM guild_levels WHERE user_id = ?",
            (user["user_id"],),
        )
        levels = {str(row[0]): row for row in cursor.fetchall()}
        cursor.execute(
            "SELECT guild_id, COUNT(*) FROM infractions WHERE user_id = ? GROUP BY guild_id",
            (user["user_id"],),
        )
        infractions = {str(row[0]): int(row[1] or 0) for row in cursor.fetchall()}
        cursor.execute("SELECT xp, level FROM users WHERE user_id = ?", (user["user_id"],))
        global_row = cursor.fetchone()
        return levels, infractions, global_row

    levels, infractions, glob = await run_in_threadpool(_read_profile_data)
    out = []
    for g in user_guilds:
        gid = str(g.get("id"))
        if gid not in bot_ids:
            continue
        lvl = levels.get(gid)
        out.append({
            "id": gid,
            "name": g.get("name"),
            "icon": g.get("icon"),
            "level": lvl[1] if lvl else 1,
            "xp": lvl[2] if lvl else 0,
            "weekly_xp": lvl[3] if lvl else 0,
            "infractions": infractions.get(gid, 0),
        })
    return {
        "user_id": str(user["user_id"]),
        "username": user["username"],
        "avatar": user["avatar"],
        "global_xp": glob[0] if glob else 0,
        "global_level": glob[1] if glob else 1,
        "guilds": out,
    }


@router.get("/api/me/infractions")
async def api_me_infractions(user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    bot_guilds = await core.fetch_bot_guild_objects()
    name_map = _guild_name_map(bot_guilds)
    icon_map = {str(g.get("id")): g.get("icon") for g in bot_guilds if g.get("id")}

    def _read_user_infractions():
        cursor = db.cursor()
        cursor.execute("SELECT guild_id, name, icon FROM cached_guilds")
        cached_guilds = cursor.fetchall()
        cursor.execute("""
            SELECT i.id, i.guild_id, i.moderator_id, i.type, i.reason, i.timestamp, i.status, i.staff_note,
                   a.status as appeal_status, a.appeal_reason, a.mod_response, a.timestamp as appeal_timestamp
            FROM infractions i
            LEFT JOIN infraction_appeals a ON a.infraction_id = i.id
            WHERE i.user_id = ?
            ORDER BY i.id DESC
        """, (user["user_id"],))
        return cached_guilds, cursor.fetchall()

    cached_guilds, rows = await run_in_threadpool(_read_user_infractions)
    for cg in cached_guilds:
        gid_str = str(cg[0])
        if gid_str not in name_map and cg[1]:
            name_map[gid_str] = cg[1]
        if gid_str not in icon_map and cg[2]:
            icon_map[gid_str] = cg[2]

    out = []
    for r in rows:
        case_id = r[0]
        gid = str(r[1])
        itype = (r[3] or "warn").lower()
        reason = r[4] or "Sin motivo especificado"
        ts = r[5] or ""
        status = r[6] or "active"
        appeal_status = r[8]
        appeal_reason = r[9]
        mod_response = r[10]
        appeal_ts = r[11]

        guild_name = name_map.get(gid, f"Servidor ({gid})")
        icon_hash = icon_map.get(gid)
        guild_icon = f"https://cdn.discordapp.com/icons/{gid}/{icon_hash}.png" if icon_hash else None

        can_appeal = (
            status == "active"
            and itype in ("ban", "tempban", "timeout", "warn", "kick")
            and (appeal_status is None or appeal_status == "rejected")
        )

        appeal_data = None
        if appeal_status:
            appeal_data = {
                "status": appeal_status,
                "appeal_reason": appeal_reason,
                "mod_response": mod_response,
                "timestamp": appeal_ts,
            }

        out.append({
            "id": case_id,
            "guild_id": gid,
            "guild_name": guild_name,
            "guild_icon": guild_icon,
            "type": itype,
            "reason": reason,
            "timestamp": ts,
            "status": status,
            "can_appeal": can_appeal,
            "appeal": appeal_data,
        })

    return {
        "status": "ok",
        "total": len(out),
        "infractions": out,
    }


@router.post("/api/me/appeals")
async def api_submit_appeal(payload: AppealSubmissionRequest, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    apply_rate_limit(f"appeal:{user['user_id']}", max_requests=5, window_seconds=900, error_msg="Has enviado varias apelaciones recientemente. Por favor espera unos minutos.")
    reason = (payload.appeal_reason or "").strip()
    if len(reason) < 10:
        raise HTTPException(status_code=400, detail="El motivo de apelación debe tener al menos 10 caracteres.")
    if len(reason) > 1000:
        raise HTTPException(status_code=400, detail="El motivo de apelación no puede superar los 1000 caracteres.")

    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, 
        "SELECT user_id, guild_id, type, reason, status FROM infractions WHERE id = ?",
        (payload.infraction_id,)
    )
    inf = await run_in_threadpool(cursor.fetchone)
    if not inf:
        raise HTTPException(status_code=404, detail="Sanción no encontrada.")
    if int(inf[0]) != int(user["user_id"]):
        raise HTTPException(status_code=403, detail="No puedes apelar una sanción que no te pertenece.")
    if inf[4] != "active":
        raise HTTPException(status_code=400, detail="Solo se pueden apelar sanciones activas.")

    await run_in_threadpool(cursor.execute, 
        "SELECT status FROM infraction_appeals WHERE infraction_id = ?",
        (payload.infraction_id,)
    )
    existing = await run_in_threadpool(cursor.fetchone)
    if existing:
        if existing[0] == "pending":
            raise HTTPException(status_code=400, detail="Ya tienes una apelación pendiente para esta sanción.")
        elif existing[0] == "approved":
            raise HTTPException(status_code=400, detail="Esta sanción ya ha sido aprobada y revocada.")

    now = datetime.datetime.now().isoformat()
    guild_id = inf[1]
    await run_in_threadpool(cursor.execute, """
        INSERT OR REPLACE INTO infraction_appeals (infraction_id, guild_id, user_id, appeal_reason, status, timestamp)
        VALUES (?, ?, ?, ?, 'pending', ?)
    """, (payload.infraction_id, guild_id, user["user_id"], reason, now))
    await run_in_threadpool(db.commit)
    await run_in_threadpool(core.log_web_audit, db, guild_id, "appeal_submitted", user["user_id"], f"Apelación enviada para caso #{payload.infraction_id}", {"case_id": payload.infraction_id})

    try:
        await run_in_threadpool(cursor.execute, "SELECT config_json FROM guild_configs WHERE guild_id = ?", (guild_id,))
        cfg_row = await run_in_threadpool(cursor.fetchone)
        log_chan_id = None
        if cfg_row and cfg_row[0]:
            try:
                cdata = json.loads(cfg_row[0])
                log_chan_id = (cdata.get("moderation") or {}).get("appeals_channel") or (cdata.get("logs") or {}).get("moderation")
            except Exception:
                pass
        if log_chan_id:
            embed = {
                "title": f"📩 Nueva Apelación Web · Caso #{payload.infraction_id}",
                "description": reason[:2000],
                "color": 0xFBBF24,
                "fields": [
                    {"name": "Usuario", "value": f"<@{user['user_id']}> (`{user['user_id']}`)", "inline": True},
                    {"name": "Sanción", "value": f"{(inf[2] or 'warn').upper()} — {inf[3] or 'Sin motivo'}"[:250], "inline": True},
                ],
                "footer": {"text": "Dabot Apelaciones · dabot.davito.es/dashboard"}
            }
            components = [
                {
                    "type": 1,
                    "components": [
                        {
                            "type": 2,
                            "style": 3,
                            "label": "Aceptar Apelación",
                            "custom_id": f"dabot:appeal_action:approve:{guild_id}:{payload.infraction_id}",
                            "emoji": {"name": "✅"}
                        },
                        {
                            "type": 2,
                            "style": 4,
                            "label": "Rechazar",
                            "custom_id": f"dabot:appeal_action:reject:{guild_id}:{payload.infraction_id}",
                            "emoji": {"name": "❌"}
                        },
                        {
                            "type": 2,
                            "style": 5,
                            "label": "Abrir Panel",
                            "url": "https://dabot.davito.es/dashboard"
                        }
                    ]
                }
            ]
            asyncio.create_task(core.discord_bot("POST", f"/channels/{log_chan_id}/messages", json_body={"embeds": [embed], "components": components}))
    except Exception as e:
        core.logger.warning("Could not dispatch appeal notification: %s", e)

    return {
        "status": "success",
        "message": f"Apelación para el caso #{payload.infraction_id} enviada correctamente. El equipo de moderación la revisará pronto."
    }


@router.get("/api/me/lastfm")
async def get_my_lastfm(user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, "SELECT lastfm_username, updated_at FROM user_lastfm WHERE user_id = ?", (user["user_id"],))
    row = await run_in_threadpool(cursor.fetchone)
    if not row:
        return {"linked": False, "username": None, "profile": None}

    username = row[0]
    profile = await core._shared_lastfm_client.get_user_info(username)
    return {
        "linked": True,
        "username": username,
        "updated_at": row[1],
        "profile": profile
    }


@router.post("/api/me/lastfm")
async def set_my_lastfm(req: LastFMSetRequest, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    username = (req.username or "").strip()
    if not username:
        raise HTTPException(status_code=400, detail="Debes indicar un nombre de usuario de Last.fm.")

    profile = await core._shared_lastfm_client.get_user_info(username)
    if not profile:
        raise HTTPException(status_code=400, detail=f"El usuario de Last.fm '{username}' no existe o no se pudo verificar.")

    cursor = await run_in_threadpool(db.cursor)
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    await run_in_threadpool(cursor.execute, 
        """INSERT INTO user_lastfm (user_id, lastfm_username, updated_at)
           VALUES (?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET
               lastfm_username = excluded.lastfm_username,
               updated_at = excluded.updated_at""",
        (user["user_id"], profile["name"], now)
    )
    await run_in_threadpool(db.commit)
    return {"ok": True, "username": profile["name"], "profile": profile}


@router.delete("/api/me/lastfm")
def delete_my_lastfm(user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    cursor = db.cursor()
    cursor.execute("DELETE FROM user_lastfm WHERE user_id = ?", (user["user_id"],))
    db.commit()
    return {"ok": True}


@router.get("/api/me/lastfm/nowplaying")
async def get_my_lastfm_nowplaying(user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, "SELECT lastfm_username FROM user_lastfm WHERE user_id = ?", (user["user_id"],))
    row = await run_in_threadpool(cursor.fetchone)
    if not row:
        return {"linked": False}

    username = row[0]
    rec = await core._shared_lastfm_client.get_recent_tracks(username, limit=2)
    if not rec or not rec.get("current"):
        return {"linked": True, "username": username, "now_playing": False, "current": None}

    current = rec["current"]
    track_info, artist_info = await asyncio.gather(
        core._shared_lastfm_client.get_track_info(current["artist"], current["name"], username=username),
        core._shared_lastfm_client.get_artist_info(current["artist"], username=username)
    )

    return {
        "linked": True,
        "username": username,
        "now_playing": rec.get("now_playing", False),
        "total_scrobbles": rec.get("total_scrobbles", 0),
        "track": {
            **current,
            "user_playcount": track_info.get("userplaycount", 0),
            "artist_playcount": artist_info.get("userplaycount", 0),
            "userloved": track_info.get("userloved", False),
            "tags": track_info.get("tags", []) or artist_info.get("tags", [])
        }
    }


@router.get("/api/me/lastfm/top")
async def get_my_lastfm_top(period: str = "7day", user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, "SELECT lastfm_username FROM user_lastfm WHERE user_id = ?", (user["user_id"],))
    row = await run_in_threadpool(cursor.fetchone)
    if not row:
        return {"linked": False, "artists": [], "tracks": []}

    username = row[0]
    artists, tracks = await asyncio.gather(
        core._shared_lastfm_client.get_top_artists(username, period=period, limit=5),
        core._shared_lastfm_client.get_top_tracks(username, period=period, limit=5)
    )
    return {
        "linked": True,
        "username": username,
        "period": period,
        "artists": artists,
        "top_artists": artists,
        "tracks": tracks,
        "top_tracks": tracks
    }


def _guild_name_map(guilds: list[dict]) -> dict[str, str]:
    return {str(g.get("id")): (g.get("name") or str(g.get("id"))) for g in guilds}


@router.get("/api/me/appeals/{infraction_id}/messages")
async def get_appeal_messages_user(infraction_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, "SELECT user_id, guild_id FROM infraction_appeals WHERE infraction_id = ?", (infraction_id,))
    row = await run_in_threadpool(cur.fetchone)
    if not row or str(row["user_id"]) != str(user["user_id"]):
        raise HTTPException(status_code=403, detail="No tienes acceso a esta apelación.")
    await run_in_threadpool(cur.execute, "SELECT id, infraction_id, sender_id, sender_name, sender_role, message, created_at FROM appeal_messages WHERE infraction_id = ? ORDER BY id ASC", (infraction_id,))
    rows = await run_in_threadpool(cur.fetchall)
    return {"messages": [dict(r) for r in rows]}


@router.post("/api/me/appeals/{infraction_id}/messages")
async def post_appeal_message_user(infraction_id: int, req: AppealMessageRequest, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, "SELECT user_id, guild_id, status FROM infraction_appeals WHERE infraction_id = ?", (infraction_id,))
    row = await run_in_threadpool(cur.fetchone)
    if not row or str(row["user_id"]) != str(user["user_id"]):
        raise HTTPException(status_code=403, detail="No tienes acceso a esta apelación.")
    if row["status"] != "pending":
        raise HTTPException(status_code=400, detail="Esta apelación ya ha sido resuelta.")
    if not await run_in_threadpool(core._is_premium_guild, db, row["guild_id"], user["user_id"]):
        raise HTTPException(status_code=403, detail="El servidor no tiene activo Dabot Premium para chat interactivo de apelaciones.")
    await run_in_threadpool(cur.execute, 
        "INSERT INTO appeal_messages (infraction_id, sender_id, sender_name, sender_role, message, created_at) VALUES (?, ?, ?, 'user', ?, ?)",
        (infraction_id, user["user_id"], user.get("username", "Usuario"), req.message.strip(), datetime.datetime.now().isoformat())
    )
    await run_in_threadpool(db.commit)
    return {"ok": True, "message": "Mensaje enviado al equipo de moderación."}


@router.get("/api/me/sessions")
async def api_get_my_sessions(request: Request, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    current_session_id = request.cookies.get("session_id")
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, """
        SELECT session_id, username, expires_at
        FROM web_sessions
        WHERE user_id = ?
        ORDER BY expires_at DESC
    """, (user["user_id"],))
    rows = await run_in_threadpool(cursor.fetchall)

    sessions = []
    for r in rows:
        sid = r[0]
        masked = f"{sid[:6]}...{sid[-4:]}" if len(sid) > 10 else "***"
        is_cur = sid == current_session_id
        sessions.append({
            "id": masked,
            "session_id": masked,
            "is_current": is_cur,
            "expires_at": r[2],
        })
    return {"status": "ok", "total": len(sessions), "sessions": sessions}


@router.post("/api/me/sessions/revoke-all")
async def api_revoke_other_sessions(request: Request, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    current_session_id = request.cookies.get("session_id")
    if not current_session_id:
        raise HTTPException(status_code=400, detail="Sesión actual no identificada.")
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, """
        DELETE FROM web_sessions
        WHERE user_id = ? AND session_id != ?
    """, (user["user_id"], current_session_id))
    revoked = cursor.rowcount
    await run_in_threadpool(db.commit)
    return {"status": "success", "revoked_count": revoked, "message": f"Se han cerrado {revoked} sesiones activas en otros dispositivos."}
