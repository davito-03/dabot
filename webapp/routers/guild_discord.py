"""Gestión del servidor de Discord desde la dashboard: canales, roles, miembros, webhooks, embeds, roles por reacción, sorteos y comandos personalizados.

Movido desde dashboard_server.py. Lo que sigue en el núcleo se usa como core.NOMBRE
(se resuelve en cada llamada, así que los monkeypatch de los tests siguen valiendo).
"""
import aiohttp
import datetime
import json
import random
import re
import sqlite3
import time
from fastapi import Body, Depends, HTTPException
from starlette.concurrency import run_in_threadpool
from utils.helpers import DASHBOARD_URL
from fastapi import APIRouter

import dashboard_server as core
from webapp.models import (
    GuildDiscordPayload,
    KickBanPayload,
    MemberPatchPayload,
    PanelPayload,
    RolePayload,
    SendEmbedRequest,
    WebhookCreatePayload,
    WebhookSendPayload,
)

router = APIRouter()

def log_web_audit(db: sqlite3.Connection, guild_id: int, event_type: str, actor_id: int, summary: str, extra: dict = None, target_id: int = None):
    try:
        now = datetime.datetime.now().isoformat()
        cursor = db.cursor()
        cursor.execute("""
            INSERT INTO audit_events (guild_id, event_type, actor_id, target_id, summary, extra, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (guild_id, event_type, actor_id, target_id, summary, json.dumps(extra or {}), now))
        db.commit()
    except Exception as e:
        core.logger.warning("log_web_audit failed: %s", e)


_channel_cache: dict[int, tuple[float, list[dict]]] = {}


_roles_cache: dict[int, tuple[float, list[dict]]] = {}


async def fetch_guild_roles(guild_id: int) -> list[dict]:
    gid = int(guild_id)
    now = time.time()
    hit = _roles_cache.get(gid)
    if hit and now - hit[0] < core._ROLES_TTL:
        return hit[1]
    try:
        data = await core.discord_request("GET", f"/guilds/{gid}/roles")
        roles = data if isinstance(data, list) else []
        if roles:
            _roles_cache[gid] = (now, roles)
        return roles
    except Exception:
        return hit[1] if hit else []


async def fetch_guild_channels(guild_id: int) -> list[dict]:
    gid = int(guild_id)
    now = time.time()
    hit = _channel_cache.get(gid)
    if hit and now - hit[0] < core._CHANNEL_TTL:
        return hit[1]
    try:
        data = await core.discord_request("GET", f"/guilds/{gid}/channels")
        channels = data if isinstance(data, list) else []
    except Exception as e:
        core.logger.warning("fetch_guild_channels %s failed: %s", gid, e)
        return hit[1] if hit else []
    _channel_cache[gid] = (now, channels)
    return channels


@router.get("/api/guilds/{guild_id}/roles")
async def get_guild_roles(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"]:
        raise HTTPException(status_code=403, detail="Forbidden")
    roles = await fetch_guild_roles(guild_id)
    return [{"id": r["id"], "name": r["name"], "color": r["color"]} for r in roles if not r.get("managed")]


@router.get("/api/guilds/{guild_id}/channels")
async def get_guild_channels_endpoint(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "manage_config" not in perm_data["permissions"]:
        raise HTTPException(status_code=403, detail="Forbidden")
    channels = await fetch_guild_channels(guild_id)
    filtered = [
        {"id": c["id"], "name": c["name"], "type": c["type"], "parent_id": c.get("parent_id")}
        for c in channels if c["type"] in [0, 2, 4, 5]
    ]
    return filtered


async def _require_manage_guild(user, guild_id: int, db: sqlite3.Connection):
    permissions = await core.get_user_permissions(user, guild_id, db)
    if not permissions.get("is_admin") and "manage_config" not in permissions.get("permissions", []):
        raise HTTPException(status_code=403, detail="Se requiere gestionar el servidor.")


@router.get("/api/guilds/{guild_id}/giveaways")
async def list_giveaways(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_member(user, guild_id)

    def _read():
        cur = db.execute(
            """SELECT id, guild_id, channel_id, message_id, prize, winners_count, end_time,
                      host_id, requirements, participants, ended
               FROM giveaways WHERE guild_id = ? ORDER BY id DESC LIMIT 100""",
            (guild_id,),
        )
        result = []
        for row in cur.fetchall():
            try:
                requirements = json.loads(row[8]) if row[8] else {}
            except (TypeError, ValueError):
                requirements = {}
            try:
                participants = json.loads(row[9]) if row[9] else []
            except (TypeError, ValueError):
                participants = []
            result.append({
                "id": row[0], "guild_id": row[1], "channel_id": row[2], "message_id": row[3],
                "prize": row[4], "winners_count": row[5], "end_time": row[6], "host_id": row[7],
                "requirements": requirements, "participant_count": len(participants),
                "ended": bool(row[10]), "status": "ended" if row[10] else "active",
            })
        return result

    return {"guild_id": str(guild_id), "giveaways": await run_in_threadpool(_read)}


@router.post("/api/guilds/{guild_id}/giveaways")
async def create_giveaway(guild_id: int, payload: dict = Body(...), user=Depends(core.get_current_user),
                          db: sqlite3.Connection = Depends(core.get_db)):
    await _require_manage_guild(user, guild_id, db)
    prize = str(payload.get("prize") or "").strip()
    if not prize:
        raise HTTPException(status_code=422, detail="prize is required")
    end_time = str(payload.get("end_time") or "")
    if not end_time:
        raise HTTPException(status_code=422, detail="end_time is required")
    channel_id = int(payload.get("channel_id") or 0)
    winners_count = max(1, int(payload.get("winners_count") or 1))
    requirements = json.dumps(payload.get("requirements") or {}, ensure_ascii=False)
    host_id = int(payload.get("host_id") or user["user_id"])

    def _create():
        cur = db.execute(
            """INSERT INTO giveaways
               (guild_id, channel_id, message_id, prize, winners_count, end_time, host_id,
                requirements, participants, ended)
               VALUES (?, ?, 0, ?, ?, ?, ?, ?, '[]', 0)""",
            (guild_id, channel_id, prize, winners_count, end_time, host_id, requirements),
        )
        db.commit()
        return cur.lastrowid

    giveaway_id = await run_in_threadpool(_create)
    return {"id": giveaway_id, "guild_id": str(guild_id), "status": "active"}


@router.post("/api/guilds/{guild_id}/giveaways/{giveaway_id}/end")
async def end_giveaway(guild_id: int, giveaway_id: int, user=Depends(core.get_current_user),
                       db: sqlite3.Connection = Depends(core.get_db)):
    await _require_manage_guild(user, guild_id, db)

    def _end():
        cur = db.execute("UPDATE giveaways SET ended = 1 WHERE id = ? AND guild_id = ? AND ended = 0",
                         (giveaway_id, guild_id))
        db.commit()
        return cur.rowcount

    if not await run_in_threadpool(_end):
        raise HTTPException(status_code=404, detail="Giveaway not found or already ended")
    return {"id": giveaway_id, "guild_id": str(guild_id), "ended": True}


@router.post("/api/guilds/{guild_id}/giveaways/{giveaway_id}/reroll")
async def reroll_giveaway(guild_id: int, giveaway_id: int, payload: dict | None = Body(None),
                          user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await _require_manage_guild(user, guild_id, db)
    requested = int((payload or {}).get("winners_count") or 0)

    def _reroll():
        row = db.execute(
            "SELECT participants, winners_count FROM giveaways WHERE id = ? AND guild_id = ?",
            (giveaway_id, guild_id),
        ).fetchone()
        if not row:
            return None
        try:
            participants = json.loads(row[0]) if row[0] else []
        except (TypeError, ValueError):
            participants = []
        count = max(1, requested or int(row[1] or 1))
        return random.sample(participants, min(count, len(participants))) if participants else []

    winners = await run_in_threadpool(_reroll)
    if winners is None:
        raise HTTPException(status_code=404, detail="Giveaway not found")
    return {"id": giveaway_id, "winners": [str(winner) for winner in winners]}


@router.get("/api/guilds/{guild_id}/reaction-roles")
async def list_reaction_roles(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_member(user, guild_id)
    rows = await run_in_threadpool(
        lambda: db.execute(
            """SELECT id, guild_id, channel_id, message_id, emoji, role_id, created_at
               FROM reaction_roles WHERE guild_id = ? ORDER BY id DESC""", (guild_id,)
        ).fetchall()
    )
    return {"guild_id": str(guild_id), "reaction_roles": [dict(row) for row in rows]}


@router.post("/api/guilds/{guild_id}/reaction-roles")
async def create_reaction_role(guild_id: int, payload: dict = Body(...), user=Depends(core.get_current_user),
                               db: sqlite3.Connection = Depends(core.get_db)):
    await _require_manage_guild(user, guild_id, db)
    try:
        channel_id = int(payload["channel_id"])
        message_id = int(payload["message_id"])
        role_id = int(payload["role_id"])
        emoji = str(payload["emoji"]).strip()
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=422, detail="channel_id, message_id, role_id and emoji are required")
    if not emoji:
        raise HTTPException(status_code=422, detail="emoji is required")

    def _save():
        db.execute(
            """INSERT INTO reaction_roles (guild_id, channel_id, message_id, emoji, role_id)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(message_id, emoji) DO UPDATE SET guild_id=excluded.guild_id,
                 channel_id=excluded.channel_id, role_id=excluded.role_id""",
            (guild_id, channel_id, message_id, emoji, role_id),
        )
        db.commit()
        return db.execute(
            "SELECT id, guild_id, channel_id, message_id, emoji, role_id, created_at "
            "FROM reaction_roles WHERE message_id = ? AND emoji = ?", (message_id, emoji)
        ).fetchone()

    row = await run_in_threadpool(_save)
    return dict(row)


@router.delete("/api/guilds/{guild_id}/reaction-roles/{reaction_role_id}")
async def delete_reaction_role(guild_id: int, reaction_role_id: int, user=Depends(core.get_current_user),
                               db: sqlite3.Connection = Depends(core.get_db)):
    await _require_manage_guild(user, guild_id, db)

    def _delete():
        cur = db.execute("DELETE FROM reaction_roles WHERE id = ? AND guild_id = ?",
                         (reaction_role_id, guild_id))
        db.commit()
        return cur.rowcount

    if not await run_in_threadpool(_delete):
        raise HTTPException(status_code=404, detail="Reaction role not found")
    return {"deleted": True, "id": reaction_role_id}


@router.get("/api/guilds/{guild_id}/autoresponses")
async def api_guild_autoresponses(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["manage_config"])
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, "SELECT id, trigger, response, created_by FROM auto_responses WHERE guild_id = ? ORDER BY id DESC", (guild_id,))
    rows = [dict(r) for r in await run_in_threadpool(cur.fetchall)]
    return rows


@router.post("/api/guilds/{guild_id}/autoresponses")
async def api_guild_autoresponse_add(guild_id: int, payload: dict = Body(...),
                                    user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["manage_config"])
    trigger = (payload.get("trigger") or "").strip()
    response = (payload.get("response") or "").strip()
    if not trigger or not response:
        raise HTTPException(status_code=400, detail="El activador y la respuesta son obligatorios.")
    if len(trigger) > 100 or len(response) > 2000:
        raise HTTPException(status_code=400, detail="Longitud de texto excedida.")

    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, "INSERT INTO auto_responses (guild_id, trigger, response, created_by) VALUES (?, ?, ?, ?)",
                (guild_id, trigger, response, int(user["user_id"])))
    await run_in_threadpool(db.commit)
    return {"ok": True, "id": cur.lastrowid}


@router.delete("/api/guilds/{guild_id}/autoresponses/{resp_id}")
async def api_guild_autoresponse_delete(guild_id: int, resp_id: int,
                                       user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["manage_config"])
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, "DELETE FROM auto_responses WHERE id = ? AND guild_id = ?", (resp_id, guild_id))
    await run_in_threadpool(db.commit)
    return {"ok": True}


@router.get("/api/guilds/{guild_id}/customcommands")
async def api_guild_customcommands(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["manage_config"])
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, "SELECT trigger, response, usage_count, created_by FROM custom_commands WHERE guild_id = ? ORDER BY trigger ASC", (guild_id,))
    return [dict(r) for r in await run_in_threadpool(cur.fetchall)]


@router.post("/api/guilds/{guild_id}/customcommands")
async def api_guild_customcommand_add(guild_id: int, payload: dict = Body(...),
                                     user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["manage_config"])
    trigger = (payload.get("trigger") or "").strip().lower().lstrip("!/.")
    response = (payload.get("response") or "").strip()
    if not trigger or not response:
        raise HTTPException(status_code=400, detail="El comando y la respuesta son obligatorios.")
    if len(trigger) > 32 or len(response) > 2000:
        raise HTTPException(status_code=400, detail="Longitud de texto excedida.")

    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, """
        INSERT INTO custom_commands (guild_id, trigger, response, created_by, usage_count)
        VALUES (?, ?, ?, ?, 0)
        ON CONFLICT(guild_id, trigger) DO UPDATE SET
            response = excluded.response
    """, (guild_id, trigger, response, int(user["user_id"])))
    await run_in_threadpool(db.commit)
    return {"ok": True}


@router.delete("/api/guilds/{guild_id}/customcommands/{trigger}")
async def api_guild_customcommand_delete(guild_id: int, trigger: str,
                                        user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["manage_config"])
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, "DELETE FROM custom_commands WHERE guild_id = ? AND trigger = ?", (guild_id, trigger.strip().lower()))
    await run_in_threadpool(db.commit)
    return {"ok": True}


async def require_channel_in_guild(channel_id: str, guild_id: int) -> dict:
    """Prevent a guild-scoped action from writing to another guild's channel."""
    if not str(channel_id).isdigit():
        raise HTTPException(status_code=400, detail="Canal inválido.")
    channel = await core.discord_bot("GET", f"/channels/{channel_id}")
    if str(channel.get("guild_id")) != str(guild_id):
        raise HTTPException(status_code=403, detail="El canal no pertenece a este servidor.")
    if int(channel.get("type") or 0) not in (0, 5, 10, 11, 12):
        raise HTTPException(status_code=400, detail="El canal no admite mensajes.")
    return channel


def _ticket_panel_components(tickets_cfg: dict | None) -> list[dict]:
    from cogs.tickets import categories_from_cfg, TICKET_CATEGORIES
    cats = categories_from_cfg(tickets_cfg)
    if not cats:
        cats = list(TICKET_CATEGORIES)
    rows = []
    chunks = [cats[i:i + 25] for i in range(0, min(len(cats), 125), 25)]
    total = max(len(chunks), 1)
    for page, chunk in enumerate(chunks):
        cid = "dabot:ticket_category" if page == 0 else f"dabot:ticket_category:{page}"
        ph = "Elige el tipo de ticket…" if total == 1 else f"Elige el tipo de ticket… ({page + 1}/{total})"
        options = []
        for c in chunk:
            opt = {
                "label": str(c.get("label") or "Ticket")[:100],
                "value": str(c.get("id") or "other")[:100],
                "description": str(c.get("description") or c.get("label") or "")[:100],
            }
            raw = str(c.get("emoji") or "📩")
            m = re.match(r"<a?:([\w~]+):(\d+)>", raw)
            if m:
                opt["emoji"] = {"name": m.group(1), "id": m.group(2), "animated": raw.startswith("<a:")}
            elif raw:
                opt["emoji"] = {"name": raw[:32]}
            options.append(opt)
        rows.append({
            "type": 1,
            "components": [{
                "type": 3,
                "custom_id": cid,
                "placeholder": ph[:150],
                "min_values": 1,
                "max_values": 1,
                "options": options,
            }],
        })
    return rows


@router.post("/api/guilds/{guild_id}/actions/ticket-panel")
async def post_ticket_panel(guild_id: int, payload: PanelPayload, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "manage_config" not in perm_data["permissions"]:
        raise HTTPException(status_code=403, detail="Forbidden")
    await require_channel_in_guild(payload.channel_id, guild_id)
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, "SELECT config_json FROM guild_configs WHERE guild_id = ?", (guild_id,))
    row = await run_in_threadpool(cur.fetchone)
    tickets_cfg = {}
    try:
        data = json.loads(row[0] if row else "{}")
        tickets_cfg = (data or {}).get("tickets") or {}
    except Exception:
        tickets_cfg = {}
    cats = []
    try:
        from cogs.tickets import categories_from_cfg
        cats = categories_from_cfg(tickets_cfg)
    except Exception:
        cats = []
    from cogs.tickets import ticket_panel_payloads
    extra = payload.message or None
    embeds = ticket_panel_payloads(tickets_cfg, extra=extra)
    body = {
        "embeds": embeds[:10],
        "components": _ticket_panel_components(tickets_cfg),
    }
    async with aiohttp.ClientSession(timeout=core._DISCORD_TIMEOUT) as session:
        headers = {"Authorization": f"Bot {core.DISCORD_TOKEN}", "Content-Type": "application/json"}
        async with session.post(
            f"https://discord.com/api/v10/channels/{payload.channel_id}/messages",
            headers=headers, json=body
        ) as res:
            if res.status not in (200, 201):
                text = await res.text()
                core.logger.error(f"ticket panel failed: {res.status} {text}")
                raise HTTPException(status_code=400, detail="No se pudo enviar el panel. Revisa el canal y los permisos del bot.")
    return {"status": "success"}


@router.post("/api/guilds/{guild_id}/actions/verification-panel")
async def post_verification_panel(guild_id: int, payload: PanelPayload, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"]:
        raise HTTPException(status_code=403, detail="Forbidden")
    await require_channel_in_guild(payload.channel_id, guild_id)
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, "SELECT verification_type FROM verification_config WHERE guild_id = ?", (guild_id,))
    row = await run_in_threadpool(cursor.fetchone)
    vtype = (row[0] if row else "web") or "web"
    url = f"{DASHBOARD_URL}/verify/{guild_id}"
    comps = [{
        "type": 2,
        "style": 5,
        "label": "Verificarse · dabot.davito.es",
        "url": url,
    }]
    if vtype in ("emoji", "math"):
        comps.append({
            "type": 2,
            "style": 3,
            "label": "Verificar",
            "emoji": {"name": "🛡️"},
            "custom_id": "verify_panel_button_v1",
        })
    body = {
        "embeds": [{
            "title": "🛡️ Verificación",
            "description": payload.message or (
                f"Pulsa el botón y abre **dabot.davito.es/verify** con Discord.\n{url}"
            ),
            "color": 0x00FF88,
            "footer": {"text": "dabot.davito.es/verify"}
        }],
        "components": [{"type": 1, "components": comps}]
    }
    async with aiohttp.ClientSession(timeout=core._DISCORD_TIMEOUT) as session:
        headers = {"Authorization": f"Bot {core.DISCORD_TOKEN}", "Content-Type": "application/json"}
        async with session.post(
            f"https://discord.com/api/v10/channels/{payload.channel_id}/messages",
            headers=headers, json=body
        ) as res:
            if res.status not in (200, 201):
                text = await res.text()
                core.logger.error(f"verification panel failed: {res.status} {text}")
                raise HTTPException(status_code=400, detail="No se pudo enviar el panel de verificación.")
    return {"status": "success"}


@router.get("/api/guilds/{guild_id}/discord")
async def get_guild_discord(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, ["manage_config"])
    g = await core.discord_bot("GET", f"/guilds/{guild_id}?with_counts=true")
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, "SELECT config_json FROM guild_configs WHERE guild_id = ?", (guild_id,))
    row = await run_in_threadpool(cursor.fetchone)
    rules = ""
    if row:
        try:
            cfg = json.loads(row[0] or "{}")
            rules = ((cfg.get("community") or {}).get("rules")) or ""
        except Exception:
            rules = ""
    return {
        "id": g.get("id"),
        "name": g.get("name"),
        "icon": g.get("icon"),
        "member_count": g.get("approximate_member_count") or g.get("member_count"),
        "verification_level": g.get("verification_level"),
        "default_message_notifications": g.get("default_message_notifications"),
        "afk_timeout": g.get("afk_timeout"),
        "premium_tier": g.get("premium_tier"),
        "rules": rules,
    }


@router.patch("/api/guilds/{guild_id}/discord")
async def patch_guild_discord(guild_id: int, payload: GuildDiscordPayload, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm = await core.require_guild_staff(user, guild_id, db, ["manage_config"])
    if not perm["is_admin"] and "manage_config" not in perm["permissions"]:
        raise HTTPException(status_code=403, detail="Forbidden")
    body = {}
    if payload.name:
        body["name"] = payload.name[:100]
    if payload.verification_level is not None:
        body["verification_level"] = payload.verification_level
    if payload.default_message_notifications is not None:
        body["default_message_notifications"] = payload.default_message_notifications
    if payload.afk_timeout is not None:
        body["afk_timeout"] = payload.afk_timeout
    if body:
        await core.discord_bot("PATCH", f"/guilds/{guild_id}", body)
    if payload.rules is not None:
        cursor = await run_in_threadpool(db.cursor)
        await run_in_threadpool(cursor.execute, "SELECT config_json FROM guild_configs WHERE guild_id = ?", (guild_id,))
        row = await run_in_threadpool(cursor.fetchone)
        cfg = {}
        if row:
            try:
                cfg = json.loads(row[0] or "{}")
            except Exception:
                cfg = {}
        cfg.setdefault("community", {})["rules"] = payload.rules
        await run_in_threadpool(cursor.execute, 
            "INSERT INTO guild_configs (guild_id, config_json) VALUES (?, ?) ON CONFLICT(guild_id) DO UPDATE SET config_json = excluded.config_json",
            (guild_id, json.dumps(cfg)),
        )
        await run_in_threadpool(db.commit)
    return {"status": "success"}


@router.get("/api/guilds/{guild_id}/members")
async def list_guild_members(guild_id: int, q: str = "", user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, ["view_infractions", "ban", "kick", "warn", "timeout", "manage_config"])
    if q:
        data = await core.discord_bot("GET", f"/guilds/{guild_id}/members/search", params={"query": q[:32], "limit": 25})
    else:
        data = await core.discord_bot("GET", f"/guilds/{guild_id}/members", params={"limit": 80})
    if not isinstance(data, list):
        data = []
    out = []
    for m in data:
        u = m.get("user") or {}
        out.append({
            "id": u.get("id"),
            "username": u.get("username"),
            "global_name": u.get("global_name"),
            "avatar": u.get("avatar"),
            "nick": m.get("nick"),
            "roles": m.get("roles") or [],
            "joined_at": m.get("joined_at"),
            "bot": u.get("bot", False),
        })
    return {"members": out}


@router.patch("/api/guilds/{guild_id}/members/{member_id}")
async def patch_member(guild_id: int, member_id: str, payload: MemberPatchPayload, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, ["timeout", "manage_config"])
    body = {}
    if payload.nick is not None:
        body["nick"] = payload.nick
    if payload.roles is not None:
        body["roles"] = payload.roles
    if payload.timeout_minutes is not None:
        if payload.timeout_minutes <= 0:
            body["communication_disabled_until"] = None
        else:
            until = datetime.datetime.utcnow() + datetime.timedelta(minutes=payload.timeout_minutes)
            body["communication_disabled_until"] = until.isoformat() + "Z"
    await core.discord_bot("PATCH", f"/guilds/{guild_id}/members/{member_id}", body)
    if payload.timeout_minutes and payload.timeout_minutes > 0:
        cursor = await run_in_threadpool(db.cursor)
        await run_in_threadpool(cursor.execute, 
            "INSERT INTO infractions (user_id, guild_id, moderator_id, type, reason, timestamp, status) VALUES (?, ?, ?, 'timeout', ?, ?, 'active')",
            (int(member_id), guild_id, user["user_id"], payload.reason or "Timeout desde el panel", datetime.datetime.now().isoformat()),
        )
        await run_in_threadpool(db.commit)
    return {"status": "success"}


@router.delete("/api/guilds/{guild_id}/members/{member_id}")
async def kick_member(guild_id: int, member_id: str, payload: KickBanPayload, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, ["kick"])
    await core.discord_bot("DELETE", f"/guilds/{guild_id}/members/{member_id}")
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, 
        "INSERT INTO infractions (user_id, guild_id, moderator_id, type, reason, timestamp, status) VALUES (?, ?, ?, 'kick', ?, ?, 'active')",
        (int(member_id), guild_id, user["user_id"], payload.reason, datetime.datetime.now().isoformat()),
    )
    await run_in_threadpool(db.commit)
    return {"status": "success"}


@router.post("/api/guilds/{guild_id}/channels")
async def create_channel(guild_id: int, payload: core.ChannelPayload, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, ["manage_config"])
    body = {"name": payload.name or "nuevo-canal", "type": payload.type}
    if payload.topic is not None:
        body["topic"] = payload.topic
    if payload.parent_id:
        body["parent_id"] = payload.parent_id
    if payload.nsfw is not None:
        body["nsfw"] = payload.nsfw
    created = await core.discord_bot("POST", f"/guilds/{guild_id}/channels", body)
    return created


@router.post("/api/guilds/{guild_id}/roles")
async def create_role(guild_id: int, payload: RolePayload, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, ["manage_config"])
    body = {"name": payload.name or "nuevo-rol"}
    if payload.color is not None:
        body["color"] = payload.color
    if payload.hoist is not None:
        body["hoist"] = payload.hoist
    created = await core.discord_bot("POST", f"/guilds/{guild_id}/roles", body)
    return created


@router.patch("/api/guilds/{guild_id}/roles/{role_id}")
async def edit_role(guild_id: int, role_id: str, payload: RolePayload, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, ["manage_config"])
    body = {}
    if payload.name:
        body["name"] = payload.name
    if payload.color is not None:
        body["color"] = payload.color
    if payload.hoist is not None:
        body["hoist"] = payload.hoist
    if payload.mentionable is not None:
        body["mentionable"] = payload.mentionable
    if payload.permissions is not None:
        body["permissions"] = payload.permissions
    return await core.discord_bot("PATCH", f"/guilds/{guild_id}/roles/{role_id}", body)


@router.delete("/api/guilds/{guild_id}/roles/{role_id}")
async def delete_role(guild_id: int, role_id: str, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, ["manage_config"])
    await core.discord_bot("DELETE", f"/guilds/{guild_id}/roles/{role_id}")
    return {"status": "success"}


@router.get("/api/guilds/{guild_id}/webhooks")
async def get_guild_webhooks(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, ["manage_config"])
    channels = await fetch_guild_channels(guild_id)
    ch_map = {str(c["id"]): c["name"] for c in channels if isinstance(c, dict) and "id" in c and "name" in c}
    try:
        raw_webhooks = await core.discord_bot("GET", f"/guilds/{guild_id}/webhooks")
        if not isinstance(raw_webhooks, list):
            raw_webhooks = []
    except Exception as e:
        core.logger.warning("Error fetching webhooks for guild %s: %s", guild_id, e)
        raw_webhooks = []

    webhooks = []
    for wh in raw_webhooks:
        ch_id = str(wh.get("channel_id") or "")
        token = wh.get("token")
        url = wh.get("url") or (f"https://discord.com/api/webhooks/{wh['id']}/{token}" if token else None)
        webhooks.append({
            "id": str(wh["id"]),
            "name": wh.get("name", "Webhook"),
            "channel_id": ch_id,
            "channel_name": ch_map.get(ch_id, f"Canal #{ch_id}"),
            "avatar": wh.get("avatar"),
            "url": url,
            "user": wh.get("user")
        })
    return webhooks


@router.post("/api/guilds/{guild_id}/webhooks")
async def create_guild_webhook(guild_id: int, payload: WebhookCreatePayload, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, ["manage_config"])
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="El nombre del webhook es obligatorio.")
    if len(name) > 80:
        raise HTTPException(status_code=400, detail="El nombre no puede exceder 80 caracteres.")

    body = {"name": name}
    if payload.avatar:
        body["avatar"] = payload.avatar

    created = await core.discord_bot("POST", f"/channels/{payload.channel_id}/webhooks", json_body=body)
    return created


@router.delete("/api/guilds/{guild_id}/webhooks/{webhook_id}")
async def delete_guild_webhook(guild_id: int, webhook_id: str, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, ["manage_config"])
    raw_webhooks = await core.discord_bot("GET", f"/guilds/{guild_id}/webhooks")
    if isinstance(raw_webhooks, list):
        if not any(str(wh.get("id")) == str(webhook_id) for wh in raw_webhooks):
            raise HTTPException(status_code=404, detail="Webhook no encontrado en este servidor.")
    await core.discord_bot("DELETE", f"/webhooks/{webhook_id}")
    return {"status": "success"}


@router.post("/api/guilds/{guild_id}/webhooks/send")
async def send_guild_webhook(guild_id: int, payload: WebhookSendPayload, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, ["manage_config"])

    webhook_url = (payload.webhook_url or "").strip()
    if not webhook_url:
        if not payload.webhook_id:
            raise HTTPException(status_code=400, detail="Debes indicar un webhook o una URL.")
        raw_webhooks = await core.discord_bot("GET", f"/guilds/{guild_id}/webhooks")
        matched = None
        if isinstance(raw_webhooks, list):
            matched = next((wh for wh in raw_webhooks if str(wh.get("id")) == str(payload.webhook_id)), None)
        if not matched or not matched.get("token"):
            raise HTTPException(status_code=404, detail="Webhook no encontrado o sin token.")
        webhook_url = matched.get("url") or f"https://discord.com/api/webhooks/{matched['id']}/{matched['token']}"

    if not webhook_url.startswith("https://discord.com/api/webhooks/"):
        raise HTTPException(status_code=400, detail="URL de webhook no válida.")

    content = (payload.content or "").strip()
    embeds = []
    if payload.embed_title or payload.embed_description:
        color = 0x5865F2
        if payload.embed_color:
            hex_val = payload.embed_color.lstrip("#")
            try:
                color = int(hex_val, 16)
            except ValueError:
                pass
        embed_obj = {"color": color}
        if payload.embed_title:
            embed_obj["title"] = payload.embed_title[:256]
        if payload.embed_description:
            embed_obj["description"] = payload.embed_description[:4096]
        embeds.append(embed_obj)

    if not content and not embeds:
        raise HTTPException(status_code=400, detail="Debes proporcionar contenido de texto o un Embed.")

    body = {}
    if content:
        body["content"] = content
    if embeds:
        body["embeds"] = embeds
    if payload.username:
        body["username"] = payload.username.strip()[:80]
    if payload.avatar_url:
        body["avatar_url"] = payload.avatar_url.strip()

    session = await core._http()
    async with session.post(webhook_url, json=body) as res:
        if res.status not in (200, 204):
            err_text = await res.text()
            core.logger.warning("Error posting to webhook %s: %s %s", webhook_url, res.status, err_text)
            raise HTTPException(status_code=res.status, detail=f"Error enviando mensaje por webhook: {err_text[:200]}")

    return {"status": "sent"}


@router.post("/api/guilds/{guild_id}/send-embed")
async def api_send_embed_message(guild_id: int, payload: SendEmbedRequest, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "manage_messages" not in perm_data["permissions"]:
        raise HTTPException(status_code=403, detail="No tienes permisos para enviar mensajes en este servidor.")

    ch_id = str(payload.channel_id).strip()
    if not ch_id.isdigit():
        raise HTTPException(status_code=400, detail="ID de canal no válido.")

    hex_col = payload.color.replace("#", "") if payload.color else "5865F2"
    try:
        color_int = int(hex_col, 16)
    except ValueError:
        color_int = 0x5865F2

    embed: dict = {}
    if payload.title:
        embed["title"] = payload.title[:256]
    if payload.title_url:
        embed["url"] = payload.title_url
    if payload.description:
        embed["description"] = payload.description[:4000]
    embed["color"] = color_int

    if payload.author_name:
        embed["author"] = {"name": payload.author_name[:256]}
        if payload.author_icon:
            embed["author"]["icon_url"] = payload.author_icon
        if payload.author_url:
            embed["author"]["url"] = payload.author_url

    if payload.thumbnail_url:
        embed["thumbnail"] = {"url": payload.thumbnail_url}

    if payload.image_url:
        embed["image"] = {"url": payload.image_url}

    if payload.footer_text:
        embed["footer"] = {"text": payload.footer_text[:2048]}
        if payload.footer_icon:
            embed["footer"]["icon_url"] = payload.footer_icon

    if payload.include_timestamp:
        embed["timestamp"] = datetime.datetime.now(datetime.timezone.utc).isoformat()

    if payload.fields:
        embed["fields"] = [
            {"name": f.name[:256], "value": f.value[:1024], "inline": f.inline}
            for f in payload.fields[:25] if f.name and f.value
        ]

    body: dict = {}
    if payload.content and payload.content.strip():
        body["content"] = payload.content.strip()[:2000]
    if embed and (embed.get("title") or embed.get("description") or embed.get("fields") or embed.get("image")):
        body["embeds"] = [embed]

    if not body.get("content") and not body.get("embeds"):
        raise HTTPException(status_code=400, detail="El mensaje debe contener texto o al menos un campo del embed.")

    res = await core.discord_bot("POST", f"/channels/{ch_id}/messages", json_body=body)
    if not res or (isinstance(res, dict) and "id" not in res):
        err_msg = res.get("message", "Error al enviar el embed a Discord.") if isinstance(res, dict) else "Error en Discord API"
        raise HTTPException(status_code=400, detail=f"Discord rechazó el mensaje: {err_msg}")

    await run_in_threadpool(log_web_audit, db, guild_id, "send_embed", user["user_id"], f"Embed enviado a canal <#{ch_id}>", {"channel_id": ch_id, "title": payload.title})
    return {"status": "success", "message_id": res.get("id"), "message": "Embed enviado correctamente a Discord."}
