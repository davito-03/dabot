"""Tickets: listado, mensajes, valoraciones, exportación y transcripts HTML.

Movido desde dashboard_server.py. Lo que sigue en el núcleo se usa como core.NOMBRE
(se resuelve en cada llamada, así que los monkeypatch de los tests siguen valiendo).
"""
import aiohttp
import csv
import datetime
import io
import json
import os
import re
import sqlite3
from fastapi import Body, Cookie, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from fastapi import APIRouter

import dashboard_server as core

router = APIRouter()


async def _db_fetchall(db: sqlite3.Connection, query: str, params=()):
    return await run_in_threadpool(lambda: db.execute(query, params).fetchall())


async def _db_fetchone(db: sqlite3.Connection, query: str, params=()):
    return await run_in_threadpool(lambda: db.execute(query, params).fetchone())

@router.get("/api/guilds/{guild_id}/tickets")
async def api_guild_tickets(guild_id: int, status: str | None = None, user=Depends(core.get_current_user),
                            db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["view_infractions", "manage_config", "warn", "kick"])
    if status:
        rows = await _db_fetchall(db,
            "SELECT * FROM tickets WHERE guild_id = ? AND status = ? ORDER BY id DESC LIMIT 80",
            (guild_id, status),
        )
    else:
        rows = await _db_fetchall(db,
            "SELECT * FROM tickets WHERE guild_id = ? ORDER BY id DESC LIMIT 80",
            (guild_id,),
        )
    out = []
    for r in rows:
        out.append({k: (r[k] if k != "id" else r["id"]) for k in r.keys()})
        out[-1]["id"] = r["id"]
        out[-1]["guild_id"] = str(r["guild_id"])
        out[-1]["opener_id"] = str(r["opener_id"]) if r["opener_id"] else None
        out[-1]["channel_id"] = str(r["channel_id"]) if r["channel_id"] else None
    return {"tickets": out}


@router.get("/api/guilds/{guild_id}/tickets/search")
async def api_guild_tickets_search(
    guild_id: int,
    q: str = Query(..., min_length=1),
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db)
):
    await core.require_guild_staff(user, guild_id, db, extra=["view_infractions", "manage_config", "warn", "kick"])
    like_q = f"%{q.strip()}%"
    rows = await _db_fetchall(db, """
        SELECT 
            tm.id,
            tm.ticket_id,
            tm.user_id,
            tm.username,
            tm.avatar,
            tm.content,
            tm.created_at as message_created_at,
            t.status as ticket_status,
            t.opener_name,
            t.closed_at
        FROM ticket_messages tm
        JOIN tickets t ON tm.ticket_id = t.id
        WHERE t.guild_id = ? AND (tm.content LIKE ? OR tm.username LIKE ?)
        ORDER BY tm.id DESC
        LIMIT 60
    """, (guild_id, like_q, like_q))
    
    results = []
    for r in rows:
        results.append({
            "id": r["id"],
            "ticket_id": r["ticket_id"],
            "user_id": str(r["user_id"]) if r["user_id"] else None,
            "username": r["username"],
            "avatar": r["avatar"],
            "content": r["content"],
            "message_created_at": r["message_created_at"],
            "ticket_status": r["ticket_status"],
            "opener_name": r["opener_name"],
            "closed_at": r["closed_at"],
            "transcript_url": f"/tickets/{r['ticket_id']}/transcript"
        })
    return {"query": q, "count": len(results), "results": results}


@router.get("/api/guilds/{guild_id}/export/sanctions")
async def api_export_sanctions(
    guild_id: int,
    format: str = Query("json"),
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db)
):
    await core.require_guild_staff(user, guild_id, db, extra=["view_infractions", "manage_config"])
    rows = await _db_fetchall(db, """
        SELECT id, user_id, moderator_id, type, reason, timestamp, status, staff_note
        FROM infractions
        WHERE guild_id = ?
        ORDER BY id DESC
    """, (guild_id,))
    
    data = []
    for r in rows:
        data.append({
            "id": r["id"],
            "user_id": str(r["user_id"]),
            "moderator_id": str(r["moderator_id"]),
            "type": r["type"],
            "reason": r["reason"],
            "timestamp": r["timestamp"],
            "status": r["status"] if "status" in r.keys() else "active",
            "staff_note": r["staff_note"] if "staff_note" in r.keys() else None,
        })
        
    if format.lower() == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["ID", "User ID", "Moderator ID", "Tipo", "Motivo", "Timestamp", "Estado", "Nota Staff"])
        for d in data:
            writer.writerow([d["id"], d["user_id"], d["moderator_id"], d["type"], d["reason"], d["timestamp"], d["status"], d["staff_note"] or ""])
        return Response(
            content=output.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="sanciones_{guild_id}.csv"'}
        )
    else:
        json_content = json.dumps({"guild_id": str(guild_id), "exported_at": datetime.datetime.utcnow().isoformat(), "total": len(data), "sanctions": data}, indent=2, ensure_ascii=False)
        return Response(
            content=json_content,
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="sanciones_{guild_id}.json"'}
        )


@router.get("/api/guilds/{guild_id}/export/tickets")
async def api_export_tickets(
    guild_id: int,
    format: str = Query("json"),
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db)
):
    await core.require_guild_staff(user, guild_id, db, extra=["view_infractions", "manage_config"])
    rows = await _db_fetchall(db, """
        SELECT id, channel_id, opener_id, opener_name, status, claimed_by, claimed_name, reason, created_at, closed_at, closed_by, closed_name
        FROM tickets
        WHERE guild_id = ?
        ORDER BY id DESC
    """, (guild_id,))
    data = []
    for r in rows:
        data.append({k: r[k] for k in r.keys()})
        data[-1]["id"] = r["id"]
        data[-1]["opener_id"] = str(r["opener_id"]) if r["opener_id"] else None
        data[-1]["channel_id"] = str(r["channel_id"]) if r["channel_id"] else None
        data[-1]["closed_by"] = str(r["closed_by"]) if r["closed_by"] else None
        data[-1]["claimed_by"] = str(r["claimed_by"]) if r["claimed_by"] else None

    if format.lower() == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["ID", "Channel ID", "Opener ID", "Opener Name", "Estado", "Reclamado Por", "Motivo", "Fecha Creacion", "Fecha Cierre", "Cerrado Por"])
        for d in data:
            writer.writerow([d["id"], d["channel_id"] or "", d["opener_id"] or "", d["opener_name"] or "", d["status"] or "", d["claimed_name"] or "", d["reason"] or "", d["created_at"] or "", d["closed_at"] or "", d["closed_name"] or ""])
        return Response(
            content=output.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="tickets_{guild_id}.csv"'}
        )
    else:
        json_content = json.dumps({"guild_id": str(guild_id), "exported_at": datetime.datetime.utcnow().isoformat(), "total": len(data), "tickets": data}, indent=2, ensure_ascii=False)
        return Response(
            content=json_content,
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="tickets_{guild_id}.json"'}
        )


@router.get("/api/guilds/{guild_id}/export/audit")
async def api_export_audit(
    guild_id: int,
    format: str = Query("json"),
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db)
):
    await core.require_guild_staff(user, guild_id, db, extra=["view_infractions", "manage_config"])
    rows = await _db_fetchall(db, """
        SELECT id, event_type, actor_id, target_id, summary, extra, timestamp
        FROM audit_events
        WHERE guild_id = ?
        ORDER BY id DESC
        LIMIT 1000
    """, (guild_id,))
    data = []
    for r in rows:
        data.append({
            "id": r["id"],
            "event_type": r["event_type"],
            "actor_id": str(r["actor_id"]) if r["actor_id"] else None,
            "target_id": str(r["target_id"]) if r["target_id"] else None,
            "summary": r["summary"],
            "extra": r["extra"],
            "timestamp": r["timestamp"]
        })
    if format.lower() == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["ID", "Evento", "Actor ID", "Target ID", "Resumen", "Detalles", "Timestamp"])
        for d in data:
            writer.writerow([d["id"], d["event_type"], d["actor_id"] or "", d["target_id"] or "", d["summary"] or "", d["extra"] or "", d["timestamp"] or ""])
        return Response(
            content=output.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="auditoria_{guild_id}.csv"'}
        )
    else:
        json_content = json.dumps({"guild_id": str(guild_id), "exported_at": datetime.datetime.utcnow().isoformat(), "total": len(data), "audit_events": data}, indent=2, ensure_ascii=False)
        return Response(
            content=json_content,
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="auditoria_{guild_id}.json"'}
        )


@router.get("/api/guilds/{guild_id}/tickets/{ticket_id}")
async def api_guild_ticket(guild_id: int, ticket_id: int, user=Depends(core.get_current_user),
                           db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["view_infractions", "manage_config", "warn", "kick"])
    row = await _db_fetchone(db, "SELECT * FROM tickets WHERE id = ? AND guild_id = ?", (ticket_id, guild_id))
    if not row:
        raise HTTPException(status_code=404, detail="Ticket no encontrado.")
    ticket = {k: row[k] for k in row.keys()}
    ticket["id"] = row["id"]
    ticket["guild_id"] = str(row["guild_id"])
    ticket["opener_id"] = str(row["opener_id"]) if row["opener_id"] else None
    msg_rows = await _db_fetchall(db,
        "SELECT * FROM ticket_messages WHERE ticket_id = ? ORDER BY id ASC LIMIT 500",
        (ticket_id,),
    )
    msgs = []
    for r in msg_rows:
        atts = []
        try:
            atts = json.loads(r["attachments"] or "[]")
        except Exception:
            atts = []
        edited = False
        prev = None
        try:
            edited = bool(r["edited"])
            prev = r["previous_content"]
        except Exception:
            pass
        msgs.append({
            "id": r["id"],
            "user_id": str(r["user_id"]) if r["user_id"] else None,
            "username": r["username"],
            "avatar": r["avatar"],
            "content": r["content"],
            "previous_content": prev,
            "attachments": atts,
            "deleted": bool(r["deleted"]),
            "edited": edited,
            "created_at": r["created_at"],
        })
    return {"ticket": ticket, "messages": msgs}


@router.get("/api/guilds/{guild_id}/ticket_ratings")
async def api_guild_ticket_ratings(guild_id: int, user=Depends(core.get_current_user),
                                  db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["view_infractions", "manage_config", "warn", "kick"])
    rows = await _db_fetchall(db, """
        SELECT r.ticket_id, r.user_id, r.staff_id, r.staff_name, r.rating, r.comment, r.rated_at,
               t.opener_name
        FROM ticket_ratings r
        LEFT JOIN tickets t ON r.ticket_id = t.id
        WHERE r.guild_id = ?
        ORDER BY r.rated_at DESC LIMIT 50
    """, (guild_id,))
    reviews = []
    total_stars = 0
    staff_scores = {}
    for r in rows:
        rev = {
            "ticket_id": r["ticket_id"],
            "user_id": str(r["user_id"]),
            "opener_name": r["opener_name"] or "Usuario",
            "staff_id": str(r["staff_id"]) if r["staff_id"] else None,
            "staff_name": r["staff_name"] or "Equipo de Soporte",
            "rating": r["rating"],
            "comment": r["comment"] or "",
            "rated_at": r["rated_at"]
        }
        reviews.append(rev)
        total_stars += rev["rating"]

        s_key = rev["staff_name"]
        if s_key not in staff_scores:
            staff_scores[s_key] = {"staff_name": s_key, "total_stars": 0, "count": 0, "staff_id": rev["staff_id"]}
        staff_scores[s_key]["total_stars"] += rev["rating"]
        staff_scores[s_key]["count"] += 1

    count = len(reviews)
    avg_score = round(total_stars / count, 2) if count > 0 else 0.0

    leaderboard = []
    for s_name, data in staff_scores.items():
        leaderboard.append({
            "staff_name": s_name,
            "staff_id": data["staff_id"],
            "avg_rating": round(data["total_stars"] / data["count"], 2),
            "total_reviews": data["count"]
        })
    leaderboard.sort(key=lambda x: (x["avg_rating"], x["total_reviews"]), reverse=True)

    return {
        "average_csat": avg_score,
        "total_reviews": count,
        "leaderboard": leaderboard,
        "reviews": reviews
    }


@router.get("/api/guilds/{guild_id}/snippets")
async def api_guild_snippets(guild_id: int, user=Depends(core.get_current_user),
                             db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["view_infractions", "manage_config", "warn", "kick"])
    rows = await _db_fetchall(db, "SELECT id, name, content, created_by, usage_count FROM ticket_snippets WHERE guild_id = ? ORDER BY name ASC", (guild_id,))
    snippets = [{"id": r["id"], "name": r["name"], "content": r["content"], "usage_count": r["usage_count"] or 0} for r in rows]
    return {"snippets": snippets}


@router.post("/api/guilds/{guild_id}/tickets/{ticket_id}/reply")
async def api_guild_ticket_reply(guild_id: int, ticket_id: int, payload: dict = Body(...),
                                user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["view_infractions", "manage_config", "warn", "kick"])
    content = (payload.get("content") or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="El mensaje no puede estar vacío.")

    def _save_reply():
        t_row = db.execute("SELECT id, channel_id, status FROM tickets WHERE id = ? AND guild_id = ?", (ticket_id, guild_id)).fetchone()
        if not t_row or t_row["status"] == "closed":
            return t_row
        db.execute("""
            INSERT INTO ticket_messages (ticket_id, user_id, username, avatar, content, attachments, deleted, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (ticket_id, int(user["user_id"]), f"[Web] {user.get('username') or 'Staff'}", user.get("avatar") or "", content, "[]", 0, datetime.datetime.utcnow().isoformat()))
        db.commit()
        return t_row

    t_row = await run_in_threadpool(_save_reply)
    if not t_row:
        raise HTTPException(status_code=404, detail="Ticket no encontrado.")
    if t_row["status"] == "closed":
        raise HTTPException(status_code=400, detail="No puedes responder a un ticket cerrado.")

    channel_id = t_row["channel_id"]
    author_name = user.get("username") or "Staff"

    # Mirror to Discord channel if exists
    if channel_id:
        try:
            embed_msg = {
                "embeds": [{
                    "author": {
                        "name": f"{author_name} (Panel Web)",
                        "icon_url": f"https://cdn.discordapp.com/avatars/{user['user_id']}/{user.get('avatar')}.png" if user.get("avatar") else "https://cdn.discordapp.com/embed/avatars/0.png"
                    },
                    "description": content,
                    "color": 0x00ff88,
                    "footer": {"text": "Respuesta enviada desde la Dashboard Web"}
                }]
            }
            await core.discord_bot("POST", f"/channels/{channel_id}/messages", json_body=embed_msg)
        except Exception as e:
            core.logger.warning("Could not mirror ticket reply to Discord channel %s: %s", channel_id, e)

    return {"ok": True, "message": "Respuesta enviada y sincronizada con Discord."}


@router.post("/api/guilds/{guild_id}/tickets/{ticket_id}/close")
async def api_guild_ticket_close(guild_id: int, ticket_id: int, payload: dict = Body(default={}),
                                user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["view_infractions", "manage_config", "warn", "kick"])
    now_str = datetime.datetime.utcnow().isoformat()
    closer_name = user.get("username") or "Staff"

    def _close_ticket():
        t_row = db.execute("SELECT * FROM tickets WHERE id = ? AND guild_id = ?", (ticket_id, guild_id)).fetchone()
        if not t_row or t_row["status"] == "closed":
            return t_row, False
        db.execute("""
            UPDATE tickets SET status = 'closed', closed_at = ?, closed_by = ?, closed_name = ?
            WHERE id = ? AND guild_id = ?
        """, (now_str, int(user["user_id"]), f"[Web] {closer_name}", ticket_id, guild_id))
        if t_row["channel_id"]:
            db.execute("DELETE FROM active_tickets WHERE channel_id = ?", (t_row["channel_id"],))
        db.commit()
        return t_row, True

    t_row, did_close = await run_in_threadpool(_close_ticket)
    if not t_row:
        raise HTTPException(status_code=404, detail="Ticket no encontrado.")
    if not did_close:
        return {"ok": True, "message": "El ticket ya estaba cerrado."}

    channel_id = t_row["channel_id"]
    if channel_id:
        try:
            close_embed = {
                "embeds": [{
                    "title": "🔒 Ticket Cerrado desde la Dashboard Web",
                    "description": f"El ticket ha sido finalizado por **{closer_name}**.\nEste canal será archivado.",
                    "color": 0xec4899,
                    "timestamp": now_str
                }]
            }
            await core.discord_bot("POST", f"/channels/{channel_id}/messages", json_body=close_embed)
        except Exception as e:
            core.logger.warning("Could not send ticket close notification to Discord channel %s: %s", channel_id, e)

    return {"ok": True, "message": "Ticket cerrado y sincronizado con Discord."}


@router.post("/api/guilds/{guild_id}/tickets/retroactive")
async def api_guild_tickets_retroactive(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["manage_config", "view_infractions"])
    def _load_retroactive_context():
        cfg_row = db.execute("SELECT config_json FROM guild_configs WHERE guild_id = ?", (str(guild_id),)).fetchone()
        tickets = db.execute("""
            SELECT * FROM tickets
            WHERE guild_id = ? AND (transcript_message_id IS NULL OR transcript_url IS NULL)
            ORDER BY id ASC
        """, (guild_id,)).fetchall()
        return cfg_row, tickets

    cfg_row, tickets_to_sync = await run_in_threadpool(_load_retroactive_context)
    log_channel_id = None
    if cfg_row and cfg_row["config_json"]:
        try:
            cfg = json.loads(cfg_row["config_json"])
            t_cfg = cfg.get("tickets") or {}
            l_cfg = cfg.get("logs") or {}
            raw_ch = t_cfg.get("transcript_channel_id") or t_cfg.get("transcript_channel") or l_cfg.get("tickets")
            if raw_ch and str(raw_ch).isdigit():
                log_channel_id = int(raw_ch)
        except Exception:
            pass

    if not log_channel_id:
        raise HTTPException(status_code=400, detail="No hay canal de registros de tickets configurado en este servidor. Configúralo en Configuración > Tickets o Logs.")

    if not tickets_to_sync:
        return {"ok": True, "processed": 0, "message": "Todos los tickets ya tienen su transcripción subida al canal de registros."}

    from utils.ticket_transcript import generate_ticket_transcript_html, save_transcript_file

    token = os.environ.get("DISCORD_BOT_TOKEN") or os.environ.get("DISCORD_TOKEN") or ""
    headers = {"Authorization": f"Bot {token}"}
    processed = 0
    errors = 0

    async with aiohttp.ClientSession() as session:
        for t in tickets_to_sync:
            tid = t["id"]
            status = t["status"]
            opener_name = t["opener_name"] or "Usuario"
            opener_id = str(t["opener_id"] or "")
            category = t["category"] or "Soporte"
            reason = t["reason"] or "—"

            def _load_ticket_messages():
                if status != "closed":
                    db.execute("UPDATE tickets SET status = 'closed', closed_at = datetime('now') WHERE id = ?", (tid,))
                    db.commit()
                return db.execute("SELECT * FROM ticket_messages WHERE ticket_id = ? ORDER BY id ASC", (tid,)).fetchall()

            try:
                msg_rows = await run_in_threadpool(_load_ticket_messages)
                msgs_list = []
                for mr in msg_rows:
                    msgs_list.append({
                        "id": mr["id"],
                        "discord_message_id": mr["discord_message_id"],
                        "user_id": str(mr["user_id"] or ""),
                        "username": mr["username"] or "Usuario",
                        "avatar": mr["avatar"],
                        "content": mr["content"] or "",
                        "attachments": mr["attachments"],
                        "deleted": bool(mr["deleted"]),
                        "edited": bool(mr["edited"]) if "edited" in mr.keys() else False,
                        "previous_content": mr["previous_content"] if "previous_content" in mr.keys() else None,
                        "created_at": mr["created_at"],
                    })

                ticket_info = {
                    "id": tid,
                    "guild_id": guild_id,
                    "opener_id": opener_id,
                    "opener_name": opener_name,
                    "category": category,
                }

                html_transcript = await generate_ticket_transcript_html(
                    ticket=ticket_info,
                    messages=msgs_list,
                    guild_name=f"Servidor {guild_id}",
                )
                transcript_path = save_transcript_file(guild_id, tid, html_transcript)

                web_url = f"https://dabot.davito.es/dashboard?guild={guild_id}&ticket={tid}"
                embed = {
                    "title": f"🔒 Registro de Ticket #{tid} (Retroactivo)",
                    "description": (
                        f"Transcripción oficial generada y archivada (Efecto retroactivo).\n\n"
                        f"• **Abierto por:** {opener_name} (`{opener_id}`)\n"
                        f"• **Categoría:** {category}\n"
                        f"• **Motivo:** {reason}\n"
                        f"• **Enlace Web:** [Ver en Dashboard]({web_url})\n\n"
                        f"📎 *Archivo HTML adjunto con todas las fotos, vídeos y audios incrustados en Base64.*"
                    ),
                    "color": 0x00FF88,
                    "footer": {"text": "Dabot · dabot.davito.es"},
                }

                payload_json = {
                    "content": f"🔒 **Ticket #{tid}** · {web_url}",
                    "embeds": [embed],
                }

                def _read_transcript():
                    with open(transcript_path, "rb") as tf:
                        return tf.read()

                transcript_bytes = await run_in_threadpool(_read_transcript)
                form = aiohttp.FormData()
                form.add_field("payload_json", json.dumps(payload_json), content_type="application/json")
                form.add_field("files[0]", transcript_bytes, filename=f"ticket-{tid}.html", content_type="text/html; charset=utf-8")

                async with session.post(f"https://discord.com/api/v10/channels/{log_channel_id}/messages", headers=headers, data=form) as resp:
                    if resp.status in (200, 201):
                        res_data = await resp.json()
                        msg_id = res_data.get("id")
                        attachments = res_data.get("attachments", [])
                        att_url = attachments[0]["url"] if attachments else None

                        def _save_transcript_reference():
                            db.execute(
                                "UPDATE tickets SET transcript_url = ?, transcript_message_id = ?, transcript_channel_id = ? WHERE id = ?",
                                (att_url, msg_id, log_channel_id, tid),
                            )
                            db.commit()

                        await run_in_threadpool(_save_transcript_reference)
                        processed += 1
                    else:
                        errors += 1
            except Exception as e:
                core.logger.error(f"Error procesando ticket retroactivo #{tid}: {e}")
                errors += 1

    return {"ok": True, "processed": processed, "errors": errors, "message": f"Se han archivado {processed} tickets con su transcripción HTML en Discord."}


@router.get("/tickets/{ticket_id}/transcript", response_class=HTMLResponse)
async def get_ticket_html_transcript(ticket_id: int, request: Request, session_id: str = Cookie(None), db: sqlite3.Connection = Depends(core.get_db)):
    if not session_id:
        return RedirectResponse(url=f"/login?next=/tickets/{ticket_id}/transcript")
    try:
        user = await run_in_threadpool(core._load_session, db, session_id)
    except Exception:
        return RedirectResponse(url=f"/login?next=/tickets/{ticket_id}/transcript")

    row = await _db_fetchone(db, "SELECT * FROM tickets WHERE id = ?", (ticket_id,))
    if not row:
        raise HTTPException(status_code=404, detail="Ticket no encontrado.")

    guild_id = row["guild_id"]
    perms = await core.get_user_permissions(user, guild_id, db)
    is_staff = perms.get("is_admin") or "tickets" in perms.get("permissions", [])
    is_opener = str(row["opener_id"]) == str(user["user_id"])
    if not (is_staff or is_opener):
        raise HTTPException(status_code=403, detail="No tienes permiso para ver este transcript.")

    from utils.ticket_transcript import read_transcript_file, save_transcript_file, generate_ticket_transcript_html

    # 1. Si existe en Discord en el canal de registro, obtener el HTML directamente de Discord
    row_keys = row.keys()
    channel_id = row["transcript_channel_id"] if "transcript_channel_id" in row_keys else None
    msg_id = row["transcript_message_id"] if "transcript_message_id" in row_keys else None
    if channel_id and msg_id:
        try:
            discord_msg = await core.discord_bot("GET", f"/channels/{channel_id}/messages/{msg_id}")
            if discord_msg and discord_msg.get("attachments"):
                for att in discord_msg["attachments"]:
                    if str(att.get("filename", "")).endswith(".html"):
                        att_url = att.get("url")
                        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
                            async with session.get(att_url) as resp:
                                if resp.status == 200:
                                    html_from_discord = await resp.text()
                                    if html_from_discord:
                                        await run_in_threadpool(save_transcript_file, guild_id, ticket_id, html_from_discord)
                                        return render_transcript(request, html_from_discord)
        except Exception as e:
            core.logger.warning(f"No se pudo descargar HTML desde Discord para ticket #{ticket_id}: {e}")

    # 2. Comprobar si ya existe el archivo de transcripción en disco local
    cached_html = await run_in_threadpool(read_transcript_file, guild_id, ticket_id)
    if cached_html:
        return render_transcript(request, cached_html)

    def _load_local_transcript_data():
        rows = db.execute(
            "SELECT * FROM ticket_messages WHERE ticket_id = ? ORDER BY id ASC LIMIT 500",
            (ticket_id,),
        ).fetchall()
        try:
            g_row = db.execute("SELECT name FROM guild_configs WHERE guild_id = ?", (str(guild_id),)).fetchone()
            guild_name = g_row["name"] if g_row and g_row["name"] else "Servidor"
        except Exception:
            guild_name = "Servidor"
        return rows, guild_name

    rows, guild_name = await run_in_threadpool(_load_local_transcript_data)
    msgs_list = []
    for r in rows:
        msgs_list.append({
            "id": r["id"],
            "user_id": str(r["user_id"]) if r["user_id"] else None,
            "username": r["username"],
            "avatar": r["avatar"],
            "content": r["content"],
            "attachments": r["attachments"],
            "deleted": bool(r["deleted"]),
            "edited": bool(r["edited"]) if "edited" in r.keys() else False,
            "previous_content": r["previous_content"] if "previous_content" in r.keys() else None,
            "created_at": r["created_at"],
        })

    ticket_info = {
        "id": row["id"],
        "guild_id": row["guild_id"],
        "opener_id": str(row["opener_id"]) if row["opener_id"] else "",
        "opener_name": row["opener_name"] or str(row["opener_id"]) or "Usuario",
        "category": row["category"] or "Soporte",
    }

    html_content = await generate_ticket_transcript_html(ticket_info, msgs_list, guild_name=guild_name)

    if (row["status"] or "").lower() == "closed":
        await run_in_threadpool(save_transcript_file, guild_id, ticket_id, html_content)

    return render_transcript(request, html_content)


_SCRIPT_BLOCK = re.compile(r"<script\b[\s\S]*?</script\s*>", re.I)


_INLINE_HANDLER = re.compile(r"\son[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*')", re.I)


def render_transcript(request: Request, html_text: str) -> HTMLResponse:
    """Transcripts guardados (también los antiguos o los bajados de Discord): sin
    scripts ni handlers propios; solo el de los spoilers, con nonce."""
    clean = _SCRIPT_BLOCK.sub("", html_text or "")
    clean = _INLINE_HANDLER.sub("", clean)
    script = core._with_nonce(core._SPOILER_SCRIPT, request)
    if re.search(r"</body\s*>", clean, re.I):
        clean = re.sub(r"</body\s*>", script + "</body>", clean, count=1, flags=re.I)
    else:
        clean += script
    return HTMLResponse(content=clean)
