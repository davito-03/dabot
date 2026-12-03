"""Moderación: sanciones, apelaciones, cola de moderación, radar anti-phishing, anti-raid, anti-nuke y auditoría de seguridad.

Movido desde dashboard_server.py. Lo que sigue en el núcleo se usa como core.NOMBRE
(se resuelve en cada llamada, así que los monkeypatch de los tests siguen valiendo).
"""
from starlette.concurrency import run_in_threadpool
import aiohttp
import asyncio
import datetime
import json
import sqlite3
import time
from fastapi import BackgroundTasks, Body, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from utils.helpers import DASHBOARD_URL
from fastapi import APIRouter

import dashboard_server as core
from webapp.models import (
    AntiraidPayload,
    AppealMessageRequest,
    AppealPayload,
    AppealResolvePayload,
    InfractionPayload,
    KickBanPayload,
    NukePayload,
)

router = APIRouter()


@router.get("/api/guilds/{guild_id}/radar/domains")
async def get_radar_domains(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "manage_config" not in perm_data["permissions"]:
        raise HTTPException(status_code=403, detail="No autorizado para gestionar este servidor.")

    from utils import hijack as H
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, 
        """CREATE TABLE IF NOT EXISTS hijack_bad_domains (
            guild_id INTEGER NOT NULL DEFAULT 0,
            domain TEXT NOT NULL,
            reason TEXT,
            added_by TEXT,
            added_at TEXT NOT NULL,
            PRIMARY KEY (guild_id, domain)
        )"""
    )
    await run_in_threadpool(cursor.execute, 
        "SELECT domain, reason, added_by, added_at FROM hijack_bad_domains WHERE guild_id = ? ORDER BY added_at DESC",
        (guild_id,)
    )
    rows = await run_in_threadpool(cursor.fetchall)
    domains = [{"domain": r[0], "reason": r[1] or "", "added_by": r[2] or "", "added_at": r[3]} for r in rows]

    return {
        "status": "success",
        "domains": domains,
        "stats": {
            "global_blocked_count": len(H.KNOWN_PHISH_DOMAINS),
            "safe_platforms_count": len(H.SAFE_HOSTS),
            "guild_blocked_count": len(domains),
        }
    }


@router.post("/api/guilds/{guild_id}/radar/domains")
async def add_radar_domain(guild_id: int, request: Request, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "manage_config" not in perm_data["permissions"]:
        raise HTTPException(status_code=403, detail="No autorizado.")

    body = await request.json()
    raw_domain = (body.get("domain") or "").strip().lower()
    from utils import hijack as H
    clean_d = H.host_of(raw_domain) or raw_domain
    if not clean_d or "." not in clean_d:
        raise HTTPException(status_code=400, detail="Dominio inválido. Debe incluir un punto (ej: fake-site.xyz).")
    if H.is_safe_url("https://" + clean_d):
        raise HTTPException(status_code=400, detail="No puedes bloquear un dominio oficial protegido de la lista segura.")
    if clean_d in H.KNOWN_PHISH_DOMAINS or any(clean_d.endswith("." + d) for d in H.KNOWN_PHISH_DOMAINS):
        return {"status": "info", "message": f"El dominio {clean_d} ya está bloqueado en la lista global inmutable."}

    now = datetime.datetime.utcnow().isoformat()
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, 
        """CREATE TABLE IF NOT EXISTS hijack_bad_domains (
            guild_id INTEGER NOT NULL DEFAULT 0,
            domain TEXT NOT NULL,
            reason TEXT,
            added_by TEXT,
            added_at TEXT NOT NULL,
            PRIMARY KEY (guild_id, domain)
        )"""
    )
    await run_in_threadpool(cursor.execute, 
        """INSERT OR REPLACE INTO hijack_bad_domains (guild_id, domain, reason, added_by, added_at)
           VALUES (?, ?, ?, ?, ?)""",
        (guild_id, clean_d, "Bloqueado desde Dashboard", f"{user.get('username', 'Admin')} ({user['user_id']})", now)
    )
    await run_in_threadpool(db.commit)
    H.add_custom_phish_domain(clean_d, guild_id)
    return {"status": "success", "domain": clean_d}


@router.delete("/api/guilds/{guild_id}/radar/domains/{domain}")
async def delete_radar_domain(guild_id: int, domain: str, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "manage_config" not in perm_data["permissions"]:
        raise HTTPException(status_code=403, detail="No autorizado.")

    from utils import hijack as H
    clean_d = H.host_of(domain) or domain.strip().lower()
    if clean_d in H.KNOWN_PHISH_DOMAINS or any(clean_d.endswith("." + d) for d in H.KNOWN_PHISH_DOMAINS):
        raise HTTPException(
            status_code=400,
            detail="Este dominio pertenece a la lista negra global inmutable de malware y no puede ser desbloqueado por ningún servidor."
        )

    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, "DELETE FROM hijack_bad_domains WHERE guild_id = ? AND domain = ?", (guild_id, clean_d))
    await run_in_threadpool(db.commit)
    H.remove_custom_phish_domain(clean_d, guild_id)
    return {"status": "success", "domain": clean_d}


@router.get("/api/guilds/{guild_id}/infractions")
async def get_infractions(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    has_mod_view = any(p in perm_data["permissions"] for p in ["admin", "ban", "kick", "warn", "timeout", "view_infractions"])
    cursor = await run_in_threadpool(db.cursor)
    
    sql_all = "SELECT id, user_id, moderator_id, type, reason, timestamp, status, staff_note FROM infractions WHERE guild_id = ? ORDER BY id DESC"
    sql_mine = "SELECT id, user_id, moderator_id, type, reason, timestamp, status, staff_note FROM infractions WHERE guild_id = ? AND user_id = ? ORDER BY id DESC"
    try:
        if has_mod_view or perm_data["is_admin"]:
            await run_in_threadpool(cursor.execute, sql_all, (guild_id,))
        else:
            await run_in_threadpool(cursor.execute, sql_mine, (guild_id, user["user_id"]))
        rows = await run_in_threadpool(cursor.fetchall)
        return [{
            "id": r[0], "user_id": str(r[1]), "moderator_id": str(r[2]), "type": r[3],
            "reason": r[4], "timestamp": r[5], "status": r[6],
            "staff_note": r[7] if len(r) > 7 and (has_mod_view or perm_data["is_admin"]) else None,
        } for r in rows]
    except Exception:
        if has_mod_view or perm_data["is_admin"]:
            await run_in_threadpool(cursor.execute, "SELECT id, user_id, moderator_id, type, reason, timestamp, status FROM infractions WHERE guild_id = ? ORDER BY id DESC", (guild_id,))
        else:
            await run_in_threadpool(cursor.execute, "SELECT id, user_id, moderator_id, type, reason, timestamp, status FROM infractions WHERE guild_id = ? AND user_id = ? ORDER BY id DESC", (guild_id, user["user_id"]))
        return [{"id": r[0], "user_id": str(r[1]), "moderator_id": str(r[2]), "type": r[3], "reason": r[4], "timestamp": r[5], "status": r[6], "staff_note": None} for r in await run_in_threadpool(cursor.fetchall)]


@router.post("/api/guilds/{guild_id}/infractions")
async def add_infraction(guild_id: int, payload: InfractionPayload, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    
    required_perm = payload.type
    if required_perm not in perm_data["permissions"] and not perm_data["is_admin"]:
        raise HTTPException(status_code=403, detail=f"No tienes el permiso específico de '{required_perm}' para esta acción.")
        
    cursor = await run_in_threadpool(db.cursor)
    now = datetime.datetime.now().isoformat()
    
    async with aiohttp.ClientSession(timeout=core._DISCORD_TIMEOUT) as session:
        headers = {"Authorization": f"Bot {core.DISCORD_TOKEN}", "User-Agent": core.DISCORD_USER_AGENT}
        if payload.type == "ban":
            async with session.put(
                f"https://discord.com/api/v10/guilds/{guild_id}/bans/{payload.user_id}",
                headers=headers,
                json={"reason": payload.reason}
            ) as res:
                if res.status not in (200, 201, 204):
                    raise HTTPException(status_code=400, detail=f"Discord rechazó el ban ({res.status}).")
        elif payload.type == "kick":
            async with session.delete(
                f"https://discord.com/api/v10/guilds/{guild_id}/members/{payload.user_id}",
                headers=headers
            ) as res:
                if res.status not in (200, 201, 204):
                    raise HTTPException(status_code=400, detail=f"Discord rechazó la expulsión ({res.status}).")
        elif payload.type == "timeout":
            timeout_until = (datetime.datetime.utcnow() + datetime.timedelta(minutes=10)).isoformat() + "Z"
            async with session.patch(
                f"https://discord.com/api/v10/guilds/{guild_id}/members/{payload.user_id}",
                headers=headers,
                json={"communication_disabled_until": timeout_until, "reason": payload.reason}
            ) as res:
                if res.status not in (200, 201, 204):
                    raise HTTPException(status_code=400, detail=f"Discord rechazó el timeout ({res.status}).")
            
    await run_in_threadpool(cursor.execute, 
        "INSERT INTO infractions (user_id, guild_id, moderator_id, type, reason, timestamp, status) VALUES (?, ?, ?, ?, ?, ?, 'active')",
        (payload.user_id, guild_id, user["user_id"], payload.type, payload.reason, now)
    )
    await run_in_threadpool(db.commit)
    return {"status": "success"}


@router.get("/api/guilds/{guild_id}/appeals")
async def get_appeals(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    has_mod_view = perm_data["is_admin"] or "resolve_appeals" in perm_data["permissions"]
    cursor = await run_in_threadpool(db.cursor)
    
    if has_mod_view:
        await run_in_threadpool(cursor.execute, 
            """SELECT a.infraction_id, a.user_id, a.appeal_reason, a.status, a.mod_response, a.timestamp, i.type, i.reason 
               FROM infraction_appeals a
               JOIN infractions i ON a.infraction_id = i.id
               WHERE a.guild_id = ? ORDER BY a.timestamp DESC""",
            (guild_id,)
        )
    else:
        await run_in_threadpool(cursor.execute, 
            """SELECT a.infraction_id, a.user_id, a.appeal_reason, a.status, a.mod_response, a.timestamp, i.type, i.reason 
               FROM infraction_appeals a
               JOIN infractions i ON a.infraction_id = i.id
               WHERE a.guild_id = ? AND a.user_id = ? ORDER BY a.timestamp DESC""",
            (guild_id, user["user_id"])
        )
    
    return [{
        "infraction_id": r[0],
        "user_id": str(r[1]),
        "appeal_reason": r[2],
        "status": r[3],
        "mod_response": r[4],
        "timestamp": r[5],
        "infraction_type": r[6],
        "infraction_reason": r[7]
    } for r in await run_in_threadpool(cursor.fetchall)]


@router.post("/api/guilds/{guild_id}/appeals")
def submit_appeal(guild_id: int, payload: AppealPayload, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    cursor = db.cursor()
    cursor.execute("SELECT user_id, status FROM infractions WHERE id = ? AND guild_id = ?", (payload.infraction_id, guild_id))
    inf = cursor.fetchone()
    if not inf or inf[0] != user["user_id"]:
        raise HTTPException(status_code=403, detail="Infracción no válida o no te pertenece.")
    if inf[1] != 'active':
        raise HTTPException(status_code=400, detail="Esta infracción ya no está activa.")
        
    now = datetime.datetime.now().isoformat()
    cursor.execute(
        "INSERT INTO infraction_appeals (infraction_id, guild_id, user_id, appeal_reason, status, timestamp) VALUES (?, ?, ?, ?, 'pending', ?)",
        (payload.infraction_id, guild_id, user["user_id"], payload.reason, now)
    )
    db.commit()
    return {"status": "success"}


@router.post("/api/guilds/{guild_id}/appeals/{infraction_id}/resolve")
async def resolve_appeal(guild_id: int, infraction_id: int, payload: AppealResolvePayload, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if "resolve_appeals" not in perm_data["permissions"] and not perm_data["is_admin"]:
        raise HTTPException(status_code=403, detail="No tienes permisos para resolver apelaciones.")
        
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, "SELECT user_id, type FROM infractions WHERE id = ? AND guild_id = ?", (infraction_id, guild_id))
    inf = await run_in_threadpool(cursor.fetchone)
    if not inf:
        raise HTTPException(status_code=404, detail="Infracción no encontrada.")
        
    target_user_id = inf[0]
    inf_type = inf[1]
    
    new_inf_status = 'active'
    new_appeal_status = 'rejected'
    
    if payload.action == "approve":
        new_inf_status = 'appealed'
        new_appeal_status = 'approved'
        
        async with aiohttp.ClientSession(timeout=core._DISCORD_TIMEOUT) as session:
            headers = {"Authorization": f"Bot {core.DISCORD_TOKEN}", "User-Agent": core.DISCORD_USER_AGENT}
            if inf_type == "ban":
                async with session.delete(f"https://discord.com/api/v10/guilds/{guild_id}/bans/{target_user_id}", headers=headers) as res:
                    if res.status not in (200, 201, 204):
                        raise HTTPException(status_code=400, detail=f"Discord rechazó la retirada del ban ({res.status}).")
            elif inf_type == "timeout":
                async with session.patch(
                    f"https://discord.com/api/v10/guilds/{guild_id}/members/{target_user_id}",
                    headers=headers,
                    json={"communication_disabled_until": None}
                ) as res:
                    if res.status not in (200, 201, 204):
                        raise HTTPException(status_code=400, detail=f"Discord rechazó la retirada del timeout ({res.status}).")
                
    await run_in_threadpool(cursor.execute, "UPDATE infractions SET status = ? WHERE id = ? AND guild_id = ?", (new_inf_status, infraction_id, guild_id))
    await run_in_threadpool(cursor.execute, 
        "UPDATE infraction_appeals SET status = ?, mod_response = ? WHERE infraction_id = ? AND guild_id = ?",
        (new_appeal_status, payload.response, infraction_id, guild_id)
    )
    await run_in_threadpool(db.commit)

    # Notify user via DM asynchronously
    try:
        guild_name = "Servidor"
        async with aiohttp.ClientSession(timeout=core._DISCORD_TIMEOUT) as session:
            headers = {"Authorization": f"Bot {core.DISCORD_TOKEN}", "User-Agent": core.DISCORD_USER_AGENT}
            async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}", headers=headers) as g_res:
                if g_res.status == 200:
                    g_data = await g_res.json()
                    guild_name = g_data.get("name", "Servidor")

            async with session.post("https://discord.com/api/v10/users/@me/channels", headers=headers, json={"recipient_id": str(target_user_id)}) as dm_res:
                if dm_res.status == 200:
                    dm_chan = await dm_res.json()
                    chan_id = dm_chan.get("id")
                    if chan_id:
                        status_str = "APROBADA" if payload.action == "approve" else "RECHAZADA"
                        embed = {
                            "title": f"{'✅' if payload.action == 'approve' else '❌'} Apelación {status_str.capitalize()}",
                            "description": (
                                f"Tu apelación sobre el caso **#{infraction_id}** ({inf_type}) en el servidor **{guild_name}** "
                                f"ha sido **{status_str}** por el equipo de moderación.\n\n"
                                f"**Respuesta del moderador:** {payload.response or 'Sin comentarios adicionales.'}"
                            ),
                            "color": 0x22C55E if payload.action == "approve" else 0xEF4444,
                            "footer": {"text": "Dabot Sistema de Apelaciones · dabot.davito.es"}
                        }
                        await session.post(f"https://discord.com/api/v10/channels/{chan_id}/messages", headers=headers, json={"embeds": [embed]})
    except Exception as e:
        core.logger.debug(f"Failed to send DM for resolved appeal #{infraction_id}: {e}")

    return {"status": "success"}


@router.get("/api/guilds/{guild_id}/mod-queue")
async def mod_queue(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and not any(p in perm_data["permissions"] for p in ("ban", "kick", "warn", "timeout", "resolve_appeals")):
        raise HTTPException(status_code=403, detail="Sin permiso de mesa.")
    cursor = await run_in_threadpool(db.cursor)
    out = {"appeals": [], "tickets": [], "alts": [], "hijacks": []}
    try:
        await run_in_threadpool(cursor.execute, 
            """SELECT a.infraction_id, a.user_id, a.appeal_reason, a.timestamp, i.type, i.reason
               FROM infraction_appeals a JOIN infractions i ON a.infraction_id = i.id
               WHERE a.guild_id = ? AND a.status = 'pending' ORDER BY a.timestamp DESC LIMIT 20""",
            (guild_id,),
        )
        out["appeals"] = [
            {"infraction_id": r[0], "user_id": str(r[1]), "appeal_reason": r[2], "timestamp": r[3],
             "infraction_type": r[4], "infraction_reason": r[5]}
            for r in await run_in_threadpool(cursor.fetchall)
        ]
    except Exception:
        pass
    try:
        await run_in_threadpool(cursor.execute, 
            "SELECT id, opener_id, status, created_at FROM tickets WHERE guild_id = ? AND status = 'open' ORDER BY id DESC LIMIT 20",
            (guild_id,),
        )
        out["tickets"] = [{"id": r[0], "user_id": str(r[1]), "status": r[2], "created_at": r[3]} for r in await run_in_threadpool(cursor.fetchall)]
    except Exception:
        pass
    try:
        await run_in_threadpool(cursor.execute, 
            "SELECT id, user_id, risk, status, created_at FROM alt_cases WHERE guild_id = ? AND status = 'pending' ORDER BY id DESC LIMIT 20",
            (guild_id,),
        )
        out["alts"] = [{"id": r[0], "user_id": str(r[1]), "risk": r[2], "status": r[3], "created_at": r[4]} for r in await run_in_threadpool(cursor.fetchall)]
    except Exception:
        pass
    try:
        await run_in_threadpool(cursor.execute, 
            "SELECT id, user_id, kind, created_at FROM hijack_events WHERE guild_id = ? ORDER BY id DESC LIMIT 10",
            (guild_id,),
        )
        out["hijacks"] = [{"id": r[0], "user_id": str(r[1]), "kind": r[2], "created_at": r[3]} for r in await run_in_threadpool(cursor.fetchall)]
    except Exception:
        pass
    return out


@router.get("/api/guilds/{guild_id}/preview/sanction")
async def preview_sanction(guild_id: int, action: str = "warn", reason: str = "Motivo de ejemplo",
                           user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.get_user_permissions(user, guild_id, db)
    cfg = await run_in_threadpool(core._guild_config_dict, db, guild_id)
    template = (cfg.get("messages") or {}).get(action) or f"Has recibido una sanción ({action}) en {{server}}. Motivo: {{reason}}"
    try:
        cursor = await run_in_threadpool(db.cursor)
        await run_in_threadpool(cursor.execute, "SELECT 1 FROM verified_guilds WHERE guild_id = ?", (guild_id,))
        verified = bool(await run_in_threadpool(cursor.fetchone))
    except Exception:
        verified = False
    body = template.format(user="Usuario", guild="{server}", server="{server}", reason=reason, duration="10m")
    return {
        "title": f"Sanción de Dabot — Caso #123",
        "body": body,
        "fields": {
            "servidor": "(nombre del servidor)",
            "miembros": "(recuento)",
            "antigüedad": "(fecha de creación)",
            "id": str(guild_id),
        },
        "verified": verified,
        "links_warning": "http://" in reason or "https://" in reason,
        "dashboard": DASHBOARD_URL,
    }


@router.get("/api/guilds/{guild_id}/infractions.csv")
async def infractions_csv(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and not any(p in perm_data["permissions"] for p in ("ban", "kick", "warn")):
        raise HTTPException(status_code=403, detail="Sin permiso.")
    import csv, io
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, 
        "SELECT id, user_id, moderator_id, type, reason, timestamp, status FROM infractions WHERE guild_id = ? ORDER BY id",
        (guild_id,),
    )
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "user_id", "moderator_id", "type", "reason", "timestamp", "status"])
    w.writerows(await run_in_threadpool(cursor.fetchall))
    return Response(content=buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=sanciones_{guild_id}.csv"})


@router.post("/api/guilds/{guild_id}/nuke")
async def api_nuke_guild(guild_id: int, payload: NukePayload, background_tasks: BackgroundTasks, user=Depends(core.get_current_user)):
    g = await core.discord_bot("GET", f"/guilds/{guild_id}")
    owner_id = int(g.get("owner_id") or 0)
    if user["user_id"] != core.SUPER_OWNER_ID and int(user["user_id"]) != owner_id:
        raise HTTPException(status_code=403, detail="Solo el dueño del servidor o el superusuario pueden nukear.")
    if (payload.confirm_name or "").strip() != (g.get("name") or ""):
        raise HTTPException(status_code=400, detail="El nombre del servidor no coincide.")
    background_tasks.add_task(_nuke_guild_rest, guild_id)
    return {"status": "running", "message": "Nuke en marcha: se borran canales y roles. En un rato quedará #general."}


async def _nuke_guild_rest(guild_id: int):
    wiped = await core._wipe_guild_discord(guild_id)
    landing = wiped.get("staging")
    try:
        if landing:
            await core._discord_try("PATCH", f"/channels/{landing}", {"name": "general"})
            await core._discord_try("POST", f"/channels/{landing}/messages", {
                "content": "Servidor reiniciado. Aplica una plantilla de Dabot desde el panel (Plantillas) para montarlo de nuevo."
            })
        else:
            ok, created = await core._discord_try("POST", f"/guilds/{guild_id}/channels", {"name": "general", "type": 0})
            landing = created.get("id") if ok and created else None
            if landing:
                await core._discord_try("POST", f"/channels/{landing}/messages", {
                    "content": "Servidor reiniciado. Aplica una plantilla de Dabot desde el panel (Plantillas) para montarlo de nuevo."
                })
    except Exception as e:
        core.logger.warning("nuke landing: %s", e)
    core.logger.info("nuke done %s %s", guild_id, wiped)


@router.get("/api/guilds/{guild_id}/audit")
async def get_guild_audit(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db), type: str | None = None, limit: int = 50):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "view_infractions" not in perm_data["permissions"]:
        raise HTTPException(status_code=403, detail="Forbidden")
    limit = max(1, min(limit, 100))
    cursor = await run_in_threadpool(db.cursor)
    if type:
        await run_in_threadpool(cursor.execute, 
            "SELECT id, event_type, actor_id, target_id, channel_id, summary, timestamp FROM audit_events WHERE guild_id = ? AND event_type = ? ORDER BY id DESC LIMIT ?",
            (guild_id, type, limit),
        )
    else:
        await run_in_threadpool(cursor.execute, 
            "SELECT id, event_type, actor_id, target_id, channel_id, summary, timestamp FROM audit_events WHERE guild_id = ? ORDER BY id DESC LIMIT ?",
            (guild_id, limit),
        )
    return {
        "events": [
            {
                "id": r[0],
                "type": r[1],
                "actor_id": str(r[2]) if r[2] else None,
                "target_id": str(r[3]) if r[3] else None,
                "channel_id": str(r[4]) if r[4] else None,
                "summary": r[5],
                "timestamp": r[6],
            }
            for r in await run_in_threadpool(cursor.fetchall)
        ]
    }


@router.get("/api/guilds/{guild_id}/antinuke")
async def api_guild_antinuke(guild_id: int, user=Depends(core.get_current_user),
                             db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["manage_config"])
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, "SELECT * FROM antinuke_config WHERE guild_id = ?", (guild_id,))
    cfg_row = await run_in_threadpool(cur.fetchone)
    config = dict(cfg_row) if cfg_row else {
        "guild_id": str(guild_id), "enabled": 0, "max_channel_deletes": 3,
        "max_role_deletes": 3, "max_bans": 5, "max_kicks": 5,
        "window_seconds": 10, "action": "strip_roles", "log_channel_id": None
    }
    await run_in_threadpool(cur.execute, "SELECT * FROM antinuke_logs WHERE guild_id = ? ORDER BY id DESC LIMIT 20", (guild_id,))
    logs = [dict(r) for r in await run_in_threadpool(cur.fetchall)]
    return {"config": config, "logs": logs}


@router.post("/api/guilds/{guild_id}/antinuke")
async def api_guild_antinuke_save(guild_id: int, payload: dict = Body(...),
                                 user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["manage_config"])
    cur = await run_in_threadpool(db.cursor)
    enabled = 1 if payload.get("enabled") else 0
    action = str(payload.get("action") or "strip_roles")
    if action not in ["strip_roles", "quarantine", "ban"]:
        action = "strip_roles"
    max_channels = max(1, int(payload.get("max_channel_deletes") or 3))
    max_roles = max(1, int(payload.get("max_role_deletes") or 3))
    max_bans = max(1, int(payload.get("max_bans") or 5))
    max_kicks = max(1, int(payload.get("max_kicks") or 5))
    window_seconds = max(5, min(300, int(payload.get("window_seconds") or 10)))
    raw_log_ch = payload.get("log_channel_id")
    log_channel_id = int(raw_log_ch) if raw_log_ch and str(raw_log_ch).strip() else None

    await run_in_threadpool(cur.execute, """
        INSERT INTO antinuke_config (guild_id, enabled, max_channel_deletes, max_role_deletes, max_bans, max_kicks, window_seconds, action, log_channel_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(guild_id) DO UPDATE SET
            enabled = excluded.enabled,
            max_channel_deletes = excluded.max_channel_deletes,
            max_role_deletes = excluded.max_role_deletes,
            max_bans = excluded.max_bans,
            max_kicks = excluded.max_kicks,
            window_seconds = excluded.window_seconds,
            action = excluded.action,
            log_channel_id = excluded.log_channel_id
    """, (guild_id, enabled, max_channels, max_roles, max_bans, max_kicks, window_seconds, action, log_channel_id))
    await run_in_threadpool(db.commit)
    return {"ok": True}


@router.get("/api/guilds/{guild_id}/antiraid")
async def get_antiraid(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "manage_config" not in perm_data["permissions"]:
        raise HTTPException(status_code=403, detail="Forbidden")
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, 
        "SELECT enabled, join_threshold, window_seconds, alert_channel_id, lockdown_minutes FROM antiraid_config WHERE guild_id = ?",
        (guild_id,)
    )
    row = await run_in_threadpool(cursor.fetchone)
    if not row:
        return {
            "enabled": False,
            "join_threshold": 10,
            "window_seconds": 10,
            "alert_channel_id": "",
            "lockdown_minutes": 5
        }
    return {
        "enabled": bool(row[0]),
        "join_threshold": row[1],
        "window_seconds": row[2],
        "alert_channel_id": str(row[3] or ""),
        "lockdown_minutes": row[4]
    }


@router.post("/api/guilds/{guild_id}/antiraid")
async def save_antiraid(guild_id: int, payload: AntiraidPayload, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "manage_config" not in perm_data["permissions"]:
        raise HTTPException(status_code=403, detail="Forbidden")
    channel_id = int(payload.alert_channel_id) if payload.alert_channel_id and str(payload.alert_channel_id).isdigit() else None
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, 
        """INSERT INTO antiraid_config
           (guild_id, enabled, join_threshold, window_seconds, alert_channel_id, lockdown_minutes)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(guild_id) DO UPDATE SET
             enabled = excluded.enabled,
             join_threshold = excluded.join_threshold,
             window_seconds = excluded.window_seconds,
             alert_channel_id = excluded.alert_channel_id,
             lockdown_minutes = excluded.lockdown_minutes""",
        (guild_id, 1 if payload.enabled else 0, payload.join_threshold,
         payload.window_seconds, channel_id, payload.lockdown_minutes)
    )
    await run_in_threadpool(db.commit)
    return {"status": "success"}


@router.put("/api/guilds/{guild_id}/bans/{user_id}")
async def ban_member(guild_id: int, user_id: str, payload: KickBanPayload, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, ["ban"])
    await core.discord_bot("PUT", f"/guilds/{guild_id}/bans/{user_id}", {"delete_message_seconds": 0, "reason": payload.reason})
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, 
        "INSERT INTO infractions (user_id, guild_id, moderator_id, type, reason, timestamp, status) VALUES (?, ?, ?, 'ban', ?, ?, 'active')",
        (int(user_id), guild_id, user["user_id"], payload.reason, datetime.datetime.now().isoformat()),
    )
    await run_in_threadpool(db.commit)
    return {"status": "success"}


@router.get("/api/guilds/{guild_id}/security/audit")
async def get_guild_security_audit(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    gid = int(guild_id)
    perm_data = await core.get_user_permissions(user, gid, db)
    if not perm_data.get("is_admin"):
        raise HTTPException(status_code=403, detail="Se requieren permisos de administrador.")
    
    is_premium = await run_in_threadpool(core._is_premium_guild, db, gid, user["user_id"])
    roles = await core.fetch_guild_roles(gid)
    
    score = 100
    findings = []
    has_dangerous_everyone = False
    
    everyone_role = next((r for r in roles if str(r.get("id")) == str(gid)), None)
    if everyone_role:
        perms = int(everyone_role.get("permissions", 0))
        if perms & 0x8:
            score -= 40
            has_dangerous_everyone = True
            findings.append({
                "severity": "critical",
                "title": "Rol @everyone con permiso de Administrador",
                "description": "Cualquier persona que entre al servidor posee privilegios totales.",
                "remediation": "Revocar inmediatamente el permiso de Administrador en el rol @everyone."
            })
        if perms & 0x20000:
            score -= 20
            has_dangerous_everyone = True
            findings.append({
                "severity": "high",
                "title": "Rol @everyone puede mencionar a @everyone y @here",
                "description": "Cualquier usuario o bot comprometido puede enviar notificaciones masivas de spam.",
                "remediation": "Desactivar la mención a @everyone en los permisos del rol @everyone."
            })
        if perms & (0x10000000 | 0x10 | 0x4):
            score -= 20
            has_dangerous_everyone = True
            findings.append({
                "severity": "high",
                "title": "Rol @everyone con gestión de canales, roles o expulsiones",
                "description": "Miembros sin verificar podrían alterar la estructura de canales o roles.",
                "remediation": "Retirar permisos de moderación o gestión del rol por defecto."
            })
            
    admin_roles = [r for r in roles if (int(r.get("permissions", 0)) & 0x8) and str(r.get("id")) != str(gid)]
    if len(admin_roles) > 4:
        score -= 10
        findings.append({
            "severity": "medium",
            "title": f"Múltiples roles ({len(admin_roles)}) poseen Administrador",
            "description": "Tener demasiados roles con permisos de Administrador incrementa la superficie de ataque.",
            "remediation": "Consolidar los accesos en un número reducido de roles de staff dedicados."
        })
        
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, "SELECT enabled FROM antiraid_config WHERE guild_id = ?", (gid,))
    arow = await run_in_threadpool(cur.fetchone)
    if not arow or not arow[0]:
        score -= 15
        findings.append({
            "severity": "medium",
            "title": "Sistema Anti-Raid desactivado",
            "description": "El servidor no cuenta con mitigación automática activa ante oleadas masivas de spam.",
            "remediation": "Activar el módulo Anti-Raid desde la pestaña de Módulos del Bot."
        })

    # Check bot role hierarchy
    bot_roles = [r for r in roles if r.get("managed") and any(k in r.get("name", "").lower() for k in ("dabot", "bot"))]
    if not bot_roles:
        bot_roles = [r for r in roles if r.get("managed")]
    if bot_roles:
        bot_top_role = max(bot_roles, key=lambda r: int(r.get("position", 0)), default=None)
        if bot_top_role:
            bot_pos = int(bot_top_role.get("position", 0))
            higher_custom = [r for r in roles if not r.get("managed") and str(r.get("id")) != str(gid) and int(r.get("position", 0)) > bot_pos]
            if higher_custom:
                score -= 15
                findings.append({
                    "severity": "high",
                    "title": f"Rol de Dabot por debajo de {len(higher_custom)} roles en la jerarquía",
                    "description": f"Discord bloquea la moderación y asignación de roles sobre cualquier miembro con un rol superior al del bot. Roles por encima: {', '.join(r.get('name') for r in higher_custom[:3])}{'...' if len(higher_custom) > 3 else ''}.",
                    "remediation": "Arrastra el rol de Dabot a lo más alto de la lista en Ajustes del Servidor ➔ Roles (justo debajo del rol del Dueño)."
                })
        
    score = max(15, min(100, score))
    level = "Óptimo" if score >= 85 else ("Aceptable" if score >= 65 else "Vulnerable")
    
    if not is_premium:
        return {
            "score": score,
            "level": level,
            "is_premium": False,
            "findings_count": len(findings),
            "findings": findings[:2],
            "can_autofix": False,
            "message": "Actualiza a Dabot Premium ⭐ para ver el desglose completo de vulnerabilidades y activar Auto-Fix con 1 clic."
        }
    
    return {
        "score": score,
        "level": level,
        "is_premium": True,
        "findings_count": len(findings),
        "findings": findings,
        "can_autofix": has_dangerous_everyone
    }


@router.post("/api/guilds/{guild_id}/security/autofix")
async def post_guild_security_autofix(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    gid = int(guild_id)
    perm_data = await core.get_user_permissions(user, gid, db)
    if not perm_data.get("is_admin"):
        raise HTTPException(status_code=403, detail="Se requieren permisos de administrador.")
    if not await run_in_threadpool(core._is_premium_guild, db, gid, user["user_id"]):
        raise HTTPException(status_code=403, detail="Auto-Fix de Seguridad es una función exclusiva de Dabot Premium ⭐.")
    
    roles = await core.fetch_guild_roles(gid)
    everyone_role = next((r for r in roles if str(r.get("id")) == str(gid)), None)
    if not everyone_role:
        raise HTTPException(status_code=404, detail="No se encontró el rol @everyone.")
    
    perms = int(everyone_role.get("permissions", 0))
    safe_perms = perms & ~(0x8 | 0x20000 | 0x10000000 | 0x10 | 0x4 | 0x2)
    
    res = await core.discord_bot("PATCH", f"/guilds/{gid}/roles/{gid}", json={"permissions": str(safe_perms)})
    if res is None:
        raise HTTPException(status_code=500, detail="Error al comunicar con la API de Discord para actualizar el rol.")
    
    core._roles_cache.pop(gid, None)
    return {"ok": True, "message": "Se han revocado todos los permisos peligrosos de @everyone de forma segura."}


@router.get("/api/guilds/{guild_id}/appeals/{infraction_id}/messages")
async def get_appeal_messages_staff(guild_id: int, infraction_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    gid = int(guild_id)
    await core.require_guild_staff(user, gid, db, extra=["view_infractions", "manage_config"])
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, "SELECT id, infraction_id, sender_id, sender_name, sender_role, message, created_at FROM appeal_messages WHERE infraction_id = ? ORDER BY id ASC", (infraction_id,))
    rows = await run_in_threadpool(cur.fetchall)
    is_premium = await run_in_threadpool(core._is_premium_guild, db, gid, user["user_id"])
    return {"messages": [dict(r) for r in rows], "is_premium": is_premium}


@router.post("/api/guilds/{guild_id}/appeals/{infraction_id}/messages")
async def post_appeal_message_staff(guild_id: int, infraction_id: int, req: AppealMessageRequest, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    gid = int(guild_id)
    await core.require_guild_staff(user, gid, db, extra=["view_infractions", "manage_config"])
    if not await run_in_threadpool(core._is_premium_guild, db, gid, user["user_id"]):
        raise HTTPException(status_code=403, detail="El chat interactivo en apelaciones es una función exclusiva de Dabot Premium ⭐.")
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, 
        "INSERT INTO appeal_messages (infraction_id, sender_id, sender_name, sender_role, message, created_at) VALUES (?, ?, ?, 'moderator', ?, ?)",
        (infraction_id, user["user_id"], user.get("username", "Staff"), req.message.strip(), datetime.datetime.now().isoformat())
    )
    await run_in_threadpool(db.commit)
    return {"ok": True, "message": "Mensaje enviado al hilo de apelación."}


@router.get("/api/guilds/{guild_id}/mod/live-stream")
async def live_moderation_stream(
    guild_id: int,
    request: Request,
    user: dict = Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db)
):
    """
    Streaming Server-Sent Events (SSE) en tiempo real para la consola de moderación web.
    Transmite nuevas infracciones, alertas de automod y cambios de seguridad.
    """
    await core.require_guild_member(user, guild_id)

    async def event_generator():
        last_infraction_id = 0
        # Obtener id inicial
        try:
            cur = await run_in_threadpool(db.cursor)
            await run_in_threadpool(cur.execute, "SELECT MAX(id) FROM infractions WHERE guild_id = ?", (guild_id,))
            row = await run_in_threadpool(cur.fetchone)
            if row and row[0]:
                last_infraction_id = row[0]
        except Exception:
            pass

        # Handshake inicial SSE
        yield f"event: connected\ndata: {json.dumps({'status': 'listening', 'guild_id': guild_id})}\n\n"

        while True:
            if await request.is_disconnected():
                break

            try:
                cur = await run_in_threadpool(db.cursor)
                await run_in_threadpool(cur.execute, 
                    """SELECT id, user_id, action, reason, moderator_id, timestamp
                       FROM infractions
                       WHERE guild_id = ? AND id > ?
                       ORDER BY id ASC LIMIT 10""",
                    (guild_id, last_infraction_id)
                )
                rows = await run_in_threadpool(cur.fetchall)
                for r in rows:
                    last_infraction_id = max(last_infraction_id, r["id"])
                    payload = {
                        "id": r["id"],
                        "user_id": str(r["user_id"]),
                        "action": r["action"],
                        "reason": r["reason"],
                        "moderator_id": str(r["moderator_id"]),
                        "timestamp": r["timestamp"]
                    }
                    yield f"event: infraction\ndata: {json.dumps(payload)}\n\n"

                # Keep-alive heartbeat cada 15 segundos
                yield f": heartbeat {int(time.time())}\n\n"
            except Exception as e:
                core.logger.warning(f"Error en stream SSE mod para guild {guild_id}: {e}")

            await asyncio.sleep(3.0)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )
