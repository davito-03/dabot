"""Core dashboard user, guild overview, channels, and command catalog endpoints."""

from __future__ import annotations

import asyncio
import datetime
import json
import sqlite3

import aiohttp
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

import dashboard_server as core
from utils import health as health_lib
from utils import premium as premium_lib
from utils import verify_log
from utils.helpers import BOT_INVITE_PERMISSIONS, invite_url
from webapp.models import ChannelPayload
from webapp.routers.status import public_bot_status

router = APIRouter()

_commands_payload: bytes | None = None


async def _rows(db: sqlite3.Connection, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    """Una consulta en un hilo aparte: la web sigue atendiendo mientras tanto."""
    return await run_in_threadpool(lambda: db.execute(sql, params).fetchall())


async def _write(db: sqlite3.Connection, sql: str, params: tuple = ()) -> int:
    """Una escritura en un hilo aparte. Devuelve el id de la fila nueva."""

    def run() -> int:
        cursor = db.execute(sql, params)
        db.commit()
        return cursor.lastrowid

    return await run_in_threadpool(run)


def _guild_config_dict(db, guild_id: int) -> dict:
    """Return parsed JSON configuration dict for a guild, or empty dict if absent."""
    cursor = db.cursor()
    try:
        cursor.execute("SELECT config_json FROM guild_configs WHERE guild_id = ?", (guild_id,))
        row = cursor.fetchone()
        if row:
            raw = row[0] if not hasattr(row, "keys") else row["config_json"]
            return json.loads(raw or "{}")
    except Exception:
        pass
    return {}


@router.get("/api/user/me")
def api_user_me(user=Depends(core.get_current_user)):
    is_owner = user["user_id"] == core.SUPER_OWNER_ID
    return {
        "user_id": str(user["user_id"]),
        "username": user["username"],
        "avatar": user["avatar"],
        "is_owner": is_owner,
    }


@router.post("/api/dabot/suggestions")
async def api_dabot_suggestion(
    request: Request,
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db),
):
    from utils.bot_suggestions import (
        SUGGEST_CHANNEL_ID,
        SUGGEST_GUILD_ID,
        components_payload,
        embed_payload,
    )

    body = await request.json()
    text = str(body.get("text") or "").strip()
    if len(text) < 8:
        raise HTTPException(status_code=400, detail="Escribe al menos 8 caracteres.")
    if len(text) > 1800:
        raise HTTPException(status_code=400, detail="Máximo 1800 caracteres.")
    guild_id = body.get("guild_id")
    try:
        guild_id = int(guild_id) if guild_id else None
    except (TypeError, ValueError):
        guild_id = None
    if user["user_id"] != core.SUPER_OWNER_ID:
        if not guild_id:
            raise HTTPException(status_code=400, detail="Indica el servidor desde el que envías la sugerencia.")
        perm = await core.get_user_permissions(user, guild_id, db)
        if not perm.get("is_admin"):
            raise HTTPException(status_code=403, detail="Solo owners y administradores pueden enviar sugerencias para Dabot.")
    since = (datetime.datetime.utcnow() - datetime.timedelta(hours=24)).isoformat()
    sent = await _rows(
        db,
        "SELECT COUNT(*) FROM bot_suggestions WHERE user_id = ? AND created_at >= ?",
        (user["user_id"], since),
    )
    if (sent[0][0] or 0) >= 8:
        raise HTTPException(status_code=429, detail="Límite de 8 sugerencias cada 24 horas.")
    guild_name = None
    if guild_id:
        try:
            async with aiohttp.ClientSession(timeout=core._DISCORD_TIMEOUT) as session:
                headers = {"Authorization": f"Bot {core.DISCORD_TOKEN}", "User-Agent": core.DISCORD_USER_AGENT}
                async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}", headers=headers) as res:
                    if res.status == 200:
                        guild_name = (await res.json()).get("name")
        except Exception:
            guild_name = None
    now = datetime.datetime.utcnow().isoformat()
    sid = await _write(
        db,
        """INSERT INTO bot_suggestions
           (user_id, username, guild_id, guild_name, text, status, created_at, channel_id)
           VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)""",
        (user["user_id"], user.get("username"), guild_id, guild_name, text, now, SUGGEST_CHANNEL_ID),
    )
    row = {
        "id": sid,
        "user_id": user["user_id"],
        "guild_id": guild_id,
        "guild_name": guild_name,
        "text": text,
        "status": "pending",
    }
    posted = False
    try:
        async with aiohttp.ClientSession(timeout=core._DISCORD_TIMEOUT) as session:
            headers = {
                "Authorization": f"Bot {core.DISCORD_TOKEN}",
                "User-Agent": core.DISCORD_USER_AGENT,
                "Content-Type": "application/json",
            }
            payload = {"embeds": [embed_payload(row)], "components": components_payload(sid)}
            async with session.post(
                f"https://discord.com/api/v10/channels/{SUGGEST_CHANNEL_ID}/messages",
                headers=headers,
                json=payload,
            ) as res:
                if res.status in (200, 201):
                    msg = await res.json()
                    await _write(db, "UPDATE bot_suggestions SET message_id = ? WHERE id = ?", (int(msg["id"]), sid))
                    posted = True
                else:
                    core.logger.warning("suggestion post HTTP %s: %s", res.status, (await res.text())[:300])
    except Exception as e:
        core.logger.warning("suggestion post failed: %s", e)
    return {"id": sid, "posted": posted, "guild": SUGGEST_GUILD_ID}


@router.get("/api/user/guilds")
async def api_user_guilds(user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    user_guilds = await core.fetch_user_guilds(user, strict=True)
    bot_guilds = set(await core.fetch_bot_guilds())
    is_super_owner = user["user_id"] == core.SUPER_OWNER_ID
    premium_ids = {str(r[0]) for r in await _rows(db, "SELECT guild_id FROM premium_guilds")}
    staff_guilds = {str(r[0]) for r in await _rows(db, "SELECT DISTINCT guild_id FROM staff_permissions")}

    active_admin = []
    invitable = []
    regular_member = []

    for g in user_guilds:
        if not isinstance(g, dict) or "id" not in g:
            continue
        g_id = str(g["id"])
        perms = int(g.get("permissions") or 0)
        has_admin_perms = core.has_manage_guild_permission(perms) or g.get("owner", False)
        bot_present = g_id in bot_guilds
        user_role = "owner" if g.get("owner") else ("gestor" if has_admin_perms else "usuario")
        guild_info = {
            "id": g_id,
            "name": g.get("name") or "Servidor",
            "icon": g.get("icon"),
            "is_owner": bool(g.get("owner")),
            "is_premium": g_id in premium_ids,
            "client_id": core.DISCORD_CLIENT_ID,
            "invite_url": invite_url(core.DISCORD_CLIENT_ID, g_id),
            "permissions": str(BOT_INVITE_PERMISSIONS),
            "user_role": user_role,
        }
        if bot_present:
            if has_admin_perms or is_super_owner or g_id in staff_guilds:
                if is_super_owner and user_role == "usuario":
                    guild_info["user_role"] = "gestor"
                active_admin.append(guild_info)
            else:
                regular_member.append(guild_info)
        elif has_admin_perms or is_super_owner:
            invitable.append(guild_info)

    if is_super_owner:
        seen = {g["id"] for g in active_admin}
        for g in await core.fetch_bot_guild_objects():
            g_id = str(g.get("id") or "")
            if not g_id or g_id in seen:
                continue
            active_admin.append({
                "id": g_id,
                "name": g.get("name") or "Servidor",
                "icon": g.get("icon"),
                "is_owner": True,
                "is_premium": g_id in premium_ids,
                "client_id": core.DISCORD_CLIENT_ID,
                "invite_url": invite_url(core.DISCORD_CLIENT_ID, g_id),
                "permissions": str(BOT_INVITE_PERMISSIONS),
                "user_role": "owner",
                "via_bot": True,
                "member_count": g.get("approximate_member_count") or 0,
            })
            seen.add(g_id)

    core.logger.info(
        "guilds for %s: user=%s bot=%s active=%s invite=%s member=%s",
        user["user_id"], len(user_guilds), len(bot_guilds),
        len(active_admin), len(invitable), len(regular_member),
    )
    return {
        "active_admin": active_admin,
        "invitable": invitable,
        "regular_member": regular_member,
    }


@router.get("/api/guilds/{guild_id}/leaderboard")
async def get_leaderboard(
    guild_id: int,
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db),
):
    await core.require_guild_member(user, guild_id)
    rows = await _rows(
        db,
        """SELECT user_id, level, xp, weekly_xp
           FROM guild_levels
           WHERE guild_id = ?
           ORDER BY level DESC, xp DESC
           LIMIT 20""",
        (guild_id,),
    )
    leaderboard = [
        {
            "rank": rank,
            "user_id": str(row["user_id"]),
            "level": row["level"],
            "xp": row["xp"],
            "weekly_xp": row["weekly_xp"],
        }
        for rank, row in enumerate(rows, start=1)
    ]
    return {"guild_id": str(guild_id), "leaderboard": leaderboard}


@router.get("/api/guilds/{guild_id}/invites")
async def get_invites_leaderboard(
    guild_id: int,
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db),
):
    await core.require_guild_member(user, guild_id)
    rows = await _rows(
        db,
        """SELECT inviter_id, COUNT(*) as invite_count
           FROM invite_tracker
           WHERE guild_id = ?
           GROUP BY inviter_id
           ORDER BY invite_count DESC
           LIMIT 20""",
        (guild_id,),
    )
    leaderboard = [
        {
            "rank": rank,
            "inviter_id": str(row["inviter_id"]),
            "invite_count": row["invite_count"],
        }
        for rank, row in enumerate(rows, start=1)
    ]
    return {"guild_id": str(guild_id), "leaderboard": leaderboard}


@router.post("/api/users/resolve")
async def resolve_users(request: Request, user=Depends(core.get_current_user)):
    body = await request.json()
    ids = [str(i) for i in (body.get("ids") or [])][:40]
    results = {}
    for uid in ids:
        results[uid] = await core.resolve_discord_user(uid)
        await asyncio.sleep(0.05)
    return {"users": results}


def _read_overview(db: sqlite3.Connection, guild_id: int) -> dict:
    """Todo lo que el resumen saca de la base de datos, de una vez."""

    def one(sql: str):
        return db.execute(sql, (guild_id,)).fetchone()

    def count(sql: str) -> int:
        return int(one(sql)[0] or 0)

    data = {
        "levels": count("SELECT COUNT(*) FROM guild_levels WHERE guild_id = ?"),
        "infractions": count("SELECT COUNT(*) FROM infractions WHERE guild_id = ?"),
        "invites": count("SELECT COUNT(*) FROM invite_tracker WHERE guild_id = ?"),
        "premium": premium_lib.guild_record_sync(db, guild_id),
        "welcome": one("SELECT enabled, channel_id FROM welcome_config WHERE guild_id = ?"),
        "antiraid": one("SELECT enabled, join_threshold, window_seconds FROM antiraid_config WHERE guild_id = ?"),
        "tickets": count("SELECT COUNT(*) FROM tickets WHERE guild_id = ?"),
        "closed_tickets": count("SELECT COUNT(*) FROM tickets WHERE guild_id = ? AND status = 'closed'"),
        "rating": one("SELECT AVG(rating), COUNT(*) FROM ticket_ratings WHERE guild_id = ?"),
    }
    try:
        data["verifications"] = verify_log.stats_sync(db, guild_id)
    except Exception:
        data["verifications"] = {"people": 0, "events": 0, "today": 0}
    data["health"] = health_lib.evaluate(db, guild_id, _guild_config_dict(db, guild_id))
    return data


@router.get("/api/guilds/{guild_id}/overview")
async def guild_overview(
    guild_id: int,
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db),
):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "manage_config" not in perm_data["permissions"]:
        await core.require_guild_member(user, guild_id)

    data = await run_in_threadpool(_read_overview, db, guild_id)
    rec = data["premium"]
    is_premium = bool(rec and rec.get("active")) or user["user_id"] == core.SUPER_OWNER_ID

    approx_members = 0
    guild_name = None
    async with aiohttp.ClientSession(timeout=core._DISCORD_TIMEOUT) as session:
        headers = {"Authorization": f"Bot {core.DISCORD_TOKEN}"}
        async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}?with_counts=true", headers=headers) as res:
            if res.status == 200:
                g = await res.json()
                approx_members = g.get("approximate_member_count") or 0
                guild_name = g.get("name")

    runtime = await public_bot_status(db)
    v_stats, rating_row = data["verifications"], data["rating"]
    avg_rating = round(rating_row[0], 1) if rating_row and rating_row[0] else 0.0
    total_ratings = rating_row[1] if rating_row and rating_row[1] else 0

    return {
        "guild_id": str(guild_id),
        "name": guild_name,
        "members": approx_members,
        "level_records": data["levels"],
        "infractions": data["infractions"],
        "invites": data["invites"],
        "verifications": v_stats.get("people") or 0,
        "verification_events": v_stats.get("events") or 0,
        "total_tickets": data["tickets"],
        "closed_tickets": data["closed_tickets"],
        "avg_csat": avg_rating,
        "total_reviews": total_ratings,
        "is_premium": is_premium,
        "premium": rec,
        "welcome_enabled": bool(data["welcome"] and data["welcome"][0]),
        "antiraid_enabled": bool(data["antiraid"] and data["antiraid"][0]),
        "health": data["health"],
        "bot": runtime,
    }


@router.get("/api/guilds/{guild_id}/voice_stats")
async def api_guild_voice_stats(
    guild_id: int,
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db),
):
    await core.require_guild_staff(user, guild_id, db, extra=["view_infractions", "manage_config"])
    rows = await _rows(
        db,
        """
        SELECT user_id, weekly_seconds, total_seconds, last_channel_name, last_active
        FROM voice_time
        WHERE guild_id = ?
        ORDER BY total_seconds DESC LIMIT 20
        """,
        (guild_id,),
    )
    members = [
        {
            "user_id": str(r["user_id"]),
            "weekly_seconds": r["weekly_seconds"] or 0,
            "total_seconds": r["total_seconds"] or 0,
            "last_channel": r["last_channel_name"] or "—",
            "last_active": r["last_active"],
        }
        for r in rows
    ]
    return {"members": members}


@router.patch("/api/channels/{channel_id}")
async def edit_channel(
    channel_id: str,
    payload: ChannelPayload,
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db),
):
    ch = await core.discord_bot("GET", f"/channels/{channel_id}")
    guild_id = int(ch.get("guild_id") or 0)
    if guild_id:
        await core.require_guild_staff(user, guild_id, db, ["manage_config"])
    body = {}
    if payload.name:
        body["name"] = payload.name
    if payload.topic is not None:
        body["topic"] = payload.topic
    if payload.nsfw is not None:
        body["nsfw"] = payload.nsfw
    if payload.rate_limit_per_user is not None:
        body["rate_limit_per_user"] = payload.rate_limit_per_user
    if payload.parent_id is not None:
        body["parent_id"] = payload.parent_id or None
    if payload.position is not None:
        body["position"] = payload.position
    return await core.discord_bot("PATCH", f"/channels/{channel_id}", body)


@router.delete("/api/channels/{channel_id}")
async def delete_channel(
    channel_id: str,
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db),
):
    ch = await core.discord_bot("GET", f"/channels/{channel_id}")
    guild_id = int(ch.get("guild_id") or 0)
    if guild_id:
        await core.require_guild_staff(user, guild_id, db, ["manage_config"])
    await core.discord_bot("DELETE", f"/channels/{channel_id}")
    return {"status": "success"}


@router.get("/api/commands")
def api_commands():
    # La lista no cambia mientras el proceso vive: se serializa una vez y el navegador
    # (y la CDN) la guardan cinco minutos.
    global _commands_payload
    if _commands_payload is None:
        from utils.commands_data import CATEGORIES, COMMANDS

        _commands_payload = json.dumps(
            {"status": "ok", "categories": CATEGORIES, "commands": COMMANDS, "total": len(COMMANDS)},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    return Response(
        content=_commands_payload,
        media_type="application/json",
        headers={"Cache-Control": "public, max-age=300, stale-while-revalidate=600"},
    )
