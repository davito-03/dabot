"""Panel de administración global (solo superusuario): servidores, premium, anuncios, alts, privacidad, diagnóstico y logs.

Movido desde dashboard_server.py. Lo que sigue en el núcleo se usa como core.NOMBRE
(se resuelve en cada llamada, así que los monkeypatch de los tests siguen valiendo).
"""
import aiohttp
import asyncio
import datetime
import os
import secrets
import sqlite3
from fastapi import Body, Depends, HTTPException
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool
from utils import alt_intel, live_cache as live_cache_lib, premium as premium_lib, verify_log
from utils.announcements import default_channel_name
from fastapi import APIRouter

import dashboard_server as core
from webapp.models import (
    AltCaseActionPayload,
    AltNetworkPayload,
    AnnouncementConfigModel,
    AnnouncementEditModel,
    AnnouncementSendModel,
    LiveSendModel,
    PremiumGuildModel,
    PremiumUserModel,
)

router = APIRouter()


@router.get("/api/admin/diagnostics")
async def get_admin_diagnostics(user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Acceso denegado: Requiere permisos de Superusuario.")

    def _read_diagnostics():
        cursor = db.cursor()
        cursor.execute("SELECT COUNT(*) FROM premium_users")
        p_users_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM premium_guilds")
        p_guilds_count = cursor.fetchone()[0]

        premium_lib.ensure_schema_sync(db)
        try:
            cursor.execute("SELECT user_id, tier, activated_at, expires_at, plan FROM premium_users")
            premium_users = [premium_lib.serialize_user_row(r) for r in cursor.fetchall()]
            cursor.execute("SELECT guild_id, activated_at, expires_at, plan FROM premium_guilds")
            premium_guilds = [premium_lib.serialize_guild_row(r) for r in cursor.fetchall()]
        except Exception:
            cursor.execute("SELECT user_id, tier, activated_at, expires_at FROM premium_users")
            premium_users = [premium_lib.serialize_user_row(r) for r in cursor.fetchall()]
            cursor.execute("SELECT guild_id, activated_at, expires_at FROM premium_guilds")
            premium_guilds = [premium_lib.serialize_guild_row(r) for r in cursor.fetchall()]

        cursor.execute("SELECT COUNT(*) FROM guild_levels")
        total_levels = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM invite_tracker")
        total_invites = cursor.fetchone()[0]
        alt_stats = alt_intel.overview_stats(db)
        try:
            v_stats = verify_log.stats_sync(db)
        except Exception:
            v_stats = {"people": 0, "events": 0, "today": 0, "pending": 0}
        return (p_users_count, p_guilds_count, premium_users, premium_guilds,
                total_levels, total_invites, alt_stats, v_stats)

    (p_users_count, p_guilds_count, premium_users, premium_guilds,
     total_levels, total_invites, alt_stats, v_stats) = await run_in_threadpool(_read_diagnostics)
    bot_guilds = await core.fetch_bot_guilds()

    def _read_sys_metrics():
        import os
        load1, _, _ = os.getloadavg()
        cores = os.cpu_count() or 1
        cpu_val = round((load1 / cores) * 100, 1)

        mem_total, mem_avail = 0, 0
        with open("/proc/meminfo", "r") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    mem_total = int(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    mem_avail = int(line.split()[1])
        mem_used = mem_total - mem_avail
        ram_val = round((mem_used / mem_total) * 100, 1) if mem_total else 0.0
        return cpu_val, ram_val

    try:
        cpu_pct, ram_pct = await run_in_threadpool(_read_sys_metrics)
    except Exception:
        cpu_pct, ram_pct = 0.0, 0.0

    return {
        "premium_users_count": p_users_count,
        "premium_guilds_count": p_guilds_count,
        "total_level_records": total_levels,
        "total_invite_records": total_invites,
        "premium_users": premium_users,
        "premium_guilds": premium_guilds,
        "bot_guilds": len(bot_guilds),
        "alt_cases_total": alt_stats.get("cases_total", 0),
        "alt_cases_pending": alt_stats.get("cases_pending", 0),
        "alt_sightings": alt_stats.get("sightings", 0),
        "alt_unique_users": alt_stats.get("unique_users", 0),
        "alt_network_guilds": alt_stats.get("network_guilds", 0),
        "alts": alt_stats,
        "verifications_people": v_stats.get("people", 0),
        "verifications_events": v_stats.get("events", 0),
        "verifications_today": v_stats.get("today", 0),
        "verifications_pending": v_stats.get("pending", 0),
        "sys_cpu": cpu_pct,
        "sys_ram": ram_pct
    }


@router.post("/api/admin/premium/user")
def grant_user_premium(payload: PremiumUserModel, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Acceso denegado.")
    return {
        "status": "error",
        "message": "El premium ya no es por usuario. Actívalo en el servidor (los servidores del superusuario lo tienen por defecto).",
    }


@router.post("/api/admin/premium/guild")
def grant_guild_premium(payload: PremiumGuildModel, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Acceso denegado.")
    gid = int(str(payload.guild_id).strip())
    if payload.action == "grant":
        rec = premium_lib.grant_guild_sync(db, gid, payload.plan or "lifetime", duration_days=payload.duration_days)
        return {"status": "success", "message": f"Premium {premium_lib.plan_label(rec['plan'])} en servidor {gid} (hasta {rec['expires_at'][:10]}).", "record": rec}
    premium_lib.revoke_guild_sync(db, gid)
    return {"status": "success", "message": f"Premium desactivado en el servidor {gid} (los servidores del superusuario se pueden volver a activar)."}


LIVE_CHANNEL_TYPES = {0, 5}


def _live_serialize_message(m: dict) -> dict:
    author = m.get("author") or {}
    attachments = []
    for att in m.get("attachments") or []:
        attachments.append({
            "url": att.get("url") or att.get("proxy_url"),
            "filename": att.get("filename") or "archivo",
            "content_type": att.get("content_type") or "",
        })
    ref = m.get("referenced_message") or {}
    return {
        "id": str(m.get("id") or ""),
        "content": m.get("content") or "",
        "timestamp": m.get("timestamp"),
        "author": {
            "id": str(author.get("id") or ""),
            "username": author.get("global_name") or author.get("username") or "Usuario",
            "bot": bool(author.get("bot")),
            "avatar": author.get("avatar"),
        },
        "attachments": attachments,
        "reply_to": str(ref.get("id")) if ref.get("id") else None,
    }


async def _live_assert_bot_channel(channel_id: int, db: sqlite3.Connection | None = None) -> dict:
    if db is not None:
        def _read_cached_channel():
            live_cache_lib.ensure_schema_sync(db)
            return db.execute(
                "SELECT channel_id, guild_id, name, type FROM cached_channels WHERE channel_id = ?",
                (int(channel_id),),
            ).fetchone()

        row = await run_in_threadpool(_read_cached_channel)
        if row:
            ctype = int(row[3] if not hasattr(row, "keys") else row["type"])
            if ctype not in LIVE_CHANNEL_TYPES:
                raise HTTPException(status_code=400, detail="Solo canales de texto o anuncios.")
            return {"id": str(channel_id), "guild_id": str(row[1] if not hasattr(row, "keys") else row["guild_id"])}
    ch = await core.discord_bot("GET", f"/channels/{channel_id}")
    guild_id = str(ch.get("guild_id") or "")
    if not guild_id or guild_id not in set(await core.fetch_bot_guilds()):
        raise HTTPException(status_code=404, detail="Ese canal no pertenece a un servidor del bot.")
    if int(ch.get("type") or -1) not in LIVE_CHANNEL_TYPES:
        raise HTTPException(status_code=400, detail="Solo canales de texto o anuncios.")
    return ch


@router.get("/api/admin/live/guilds/{guild_id}/channels")
async def api_admin_live_channels(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    core._require_super(user)
    channels = await run_in_threadpool(live_cache_lib.list_channels_sync, db, guild_id)
    if channels:
        return {"guild_id": str(guild_id), "channels": channels, "source": "cache"}
    bot_ids = set(await core.fetch_bot_guilds())
    if str(guild_id) not in bot_ids:
        raise HTTPException(status_code=404, detail="El bot no está en ese servidor.")
    raw = await core.fetch_guild_channels(guild_id)
    if not raw:
        raise HTTPException(
            status_code=502,
            detail="Aún no hay canales en caché y Discord no los listó. Espera a que el bot sincronice o reintenta en 10 s.",
        )
    categories = {str(c.get("id")): c.get("name") or "categoría" for c in raw if int(c.get("type") or -1) == 4}
    channels = []
    for c in raw:
        ctype = int(c.get("type") or -1)
        if ctype not in LIVE_CHANNEL_TYPES:
            continue
        parent = str(c.get("parent_id") or "")
        channels.append({
            "id": str(c.get("id")),
            "name": c.get("name") or "canal",
            "type": ctype,
            "position": int(c.get("position") or 0),
            "parent_id": parent or None,
            "category": categories.get(parent) if parent else None,
        })
    channels.sort(key=lambda x: ((x.get("category") or "").lower(), x["position"], x["name"].lower()))
    return {"guild_id": str(guild_id), "channels": channels, "source": "discord"}


@router.post("/api/admin/live/watch/{channel_id}")
async def api_admin_live_watch(channel_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    core._require_super(user)
    ch = await _live_assert_bot_channel(channel_id, db)
    guild_id = ch.get("guild_id")
    def _save_watch():
        live_cache_lib.set_watch_sync(db, channel_id, guild_id=int(guild_id) if str(guild_id or "").isdigit() else None, user_id=user["user_id"])
        db.commit()

    await run_in_threadpool(_save_watch)
    return {"status": "ok", "channel_id": str(channel_id)}


@router.get("/api/admin/live/channels/{channel_id}/messages")
async def api_admin_live_messages(channel_id: int, after: str | None = None, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    core._require_super(user)
    await _live_assert_bot_channel(channel_id, db)
    def _read_messages():
        live_cache_lib.set_watch_sync(db, channel_id, user_id=user["user_id"])
        db.commit()
        return live_cache_lib.list_messages_sync(db, channel_id, after=after)

    messages = await run_in_threadpool(_read_messages)
    return {"channel_id": str(channel_id), "messages": messages, "source": "cache"}


@router.post("/api/admin/live/channels/{channel_id}/messages")
async def api_admin_live_send(channel_id: int, payload: LiveSendModel, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    core._require_super(user)
    ch = await _live_assert_bot_channel(channel_id, db)
    content = payload.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="El mensaje no puede estar vacío.")
    data = await core.discord_bot(
        "POST",
        f"/channels/{channel_id}/messages",
        json_body={"content": content, "allowed_mentions": {"parse": ["users"]}},
    )
    serialized = _live_serialize_message(data)
    try:
        author = serialized.get("author") or {}
        def _save_message():
            live_cache_lib.upsert_message_sync(
                db,
                message_id=int(serialized["id"]),
                channel_id=channel_id,
                guild_id=int(ch["guild_id"]) if str(ch.get("guild_id") or "").isdigit() else None,
                author_id=int(author["id"]) if str(author.get("id") or "").isdigit() else None,
                author_name=author.get("username") or "Dabot",
                author_avatar=author.get("avatar"),
                author_bot=True,
                content=serialized.get("content") or content,
                attachments=serialized.get("attachments") or [],
                timestamp=serialized.get("timestamp"),
            )
            db.commit()

        await run_in_threadpool(_save_message)
    except Exception as e:
        core.logger.debug("live send cache write: %s", e)
    return {"status": "success", "message": serialized}


@router.get("/api/admin/bot-guilds")
async def api_admin_bot_guilds(user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Acceso denegado.")

    guilds = await core.fetch_bot_guild_objects()
    def _read_global_guild_data():
        cursor = db.cursor()
        cursor.execute("SELECT guild_id, expires_at, plan FROM premium_guilds")
        premium_ids = {
            str(r[0]) for r in cursor.fetchall()
            if premium_lib.is_active(r[1], r[2] if len(r) > 2 else None)
        }
        cursor.execute(
            "SELECT guild_id, COUNT(*) FROM alt_cases WHERE status = 'pending' GROUP BY guild_id"
        )
        pending_alts = {str(r[0]): int(r[1] or 0) for r in cursor.fetchall()}
        network = alt_intel.network_guilds(db)
        try:
            cursor.execute("SELECT guild_id, COUNT(DISTINCT user_id) FROM guild_levels GROUP BY guild_id")
            active_users = {str(row[0]): int(row[1] or 0) for row in cursor.fetchall()}
        except Exception:
            active_users = {}
        return premium_ids, pending_alts, network, active_users

    premium_ids, pending_alts, network, active_users_by_guild = await run_in_threadpool(_read_global_guild_data)

    result = []
    for g in guilds:
        g_id = str(g["id"])
        active_users = active_users_by_guild.get(g_id, 0)
        result.append({
            "id": g_id,
            "name": g.get("name") or "Servidor",
            "icon": g.get("icon"),
            "is_premium": g_id in premium_ids,
            "active_users": active_users,
            "member_count": g.get("approximate_member_count") or 0,
            "pending_alts": pending_alts.get(g_id, 0),
            "alt_share": int(g_id) in network,
            "is_owner": True,
            "user_role": "owner",
            "via_bot": True,
        })
    result.sort(key=lambda x: ((x.get("name") or "").lower(), x["id"]))
    return result


async def _announcement_channels(
    guild_id: int,
    db: sqlite3.Connection | None = None,
    cached_channels: list[dict] | None = None,
) -> list[dict]:
    """Return only channels where Discord accepts normal bot messages."""
    if cached_channels is not None:
        if cached_channels:
            return [{"id": c["id"], "name": c["name"], "type": c["type"]} for c in cached_channels]
    elif db is not None:
        try:
            cached = await run_in_threadpool(live_cache_lib.list_channels_sync, db, guild_id)
            if cached:
                return [{"id": c["id"], "name": c["name"], "type": c["type"]} for c in cached]
        except Exception:
            pass
    channels = await core.fetch_guild_channels(guild_id)
    return [
        {"id": str(c.get("id")), "name": c.get("name") or "canal", "type": int(c.get("type") or -1)}
        for c in channels
        if int(c.get("type") or -1) in (0, 5)
    ]


def _announcement_effective_channel(channels: list[dict], configured_id: str | None) -> dict | None:
    if configured_id:
        for channel in channels:
            if channel["id"] == str(configured_id):
                return channel
    return next((c for c in channels if default_channel_name(c.get("name"))), None) or (channels[0] if channels else None)


async def _discord_bot_message(channel_id: str, content: str) -> tuple[int | None, str | None]:
    data, status, text = await core.discord_request(
        "POST",
        f"/channels/{channel_id}/messages",
        json_body={"content": content, "allowed_mentions": {"parse": []}},
        raise_http=False,
    )
    if isinstance(data, dict) and data.get("id"):
        return int(data["id"]), None
    return None, f"Discord HTTP {status}: {text}"


async def _discord_bot_edit(channel_id: int, message_id: int, content: str) -> str | None:
    data, status, text = await core.discord_request(
        "PATCH",
        f"/channels/{channel_id}/messages/{message_id}",
        json_body={"content": content, "allowed_mentions": {"parse": []}},
        raise_http=False,
    )
    if status in (200, 201, 204) or (isinstance(data, dict) and data.get("id")):
        return None
    return f"Discord HTTP {status}: {text}"


@router.get("/api/admin/announcements")
async def api_admin_announcements(user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Acceso denegado.")
    guilds = await core.fetch_bot_guild_objects()
    guild_ids = [int(g["id"]) for g in guilds]

    def _read_announcement_cache():
        cursor = db.execute("SELECT guild_id, channel_id FROM announcement_config")
        configured = {str(row[0]): (str(row[1]) if row[1] else None) for row in cursor.fetchall()}
        cached_channels = {}
        for guild_id in guild_ids:
            try:
                cached_channels[str(guild_id)] = live_cache_lib.list_channels_sync(db, guild_id)
            except Exception:
                # The endpoint used to fall back to Discord when an individual cache read failed.
                cached_channels[str(guild_id)] = []
        return configured, cached_channels

    configured, cached_channels = await run_in_threadpool(_read_announcement_cache)
    sem = asyncio.Semaphore(3)

    async def _one(guild):
        async with sem:
            channels = await _announcement_channels(
                int(guild["id"]), cached_channels=cached_channels.get(str(guild["id"]), [])
            )
        effective = _announcement_effective_channel(channels, configured.get(guild["id"]))
        return {
            "guild_id": guild["id"],
            "guild_name": guild.get("name") or guild["id"],
            "configured_channel_id": configured.get(guild["id"]),
            "effective_channel": effective,
            "channels": channels,
        }

    result = await asyncio.gather(*[_one(g) for g in guilds], return_exceptions=True)
    out = []
    for item, guild in zip(result, guilds):
        if isinstance(item, Exception):
            core.logger.warning("announcement channels %s: %s", guild.get("id"), item)
            out.append({
                "guild_id": guild["id"],
                "guild_name": guild.get("name") or guild["id"],
                "configured_channel_id": configured.get(guild["id"]),
                "effective_channel": None,
                "channels": [],
            })
        else:
            out.append(item)
    out.sort(key=lambda x: (x["guild_name"].casefold(), x["guild_id"]))
    return out


@router.post("/api/admin/announcements/config/{guild_id}")
async def api_admin_announcement_config(guild_id: int, payload: AnnouncementConfigModel,
                                         user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Acceso denegado.")
    bot_guild_ids = {str(g["id"]) for g in await core.fetch_bot_guild_objects()}
    if str(guild_id) not in bot_guild_ids:
        raise HTTPException(status_code=404, detail="El bot no está en ese servidor.")
    channel_id = str(payload.channel_id).strip() if payload.channel_id is not None else ""
    if channel_id:
        if not channel_id.isdigit() or int(channel_id) <= 0:
            raise HTTPException(status_code=400, detail="ID de canal inválido.")
        channels = await _announcement_channels(guild_id, db)
        if channel_id not in {c["id"] for c in channels}:
            raise HTTPException(status_code=400, detail="Ese canal no pertenece al servidor o no admite anuncios.")
        stored_id = int(channel_id)
    else:
        stored_id = None
    def _save_announcement_config():
        if stored_id is None:
            db.execute("DELETE FROM announcement_config WHERE guild_id = ?", (guild_id,))
        else:
            db.execute(
                """INSERT INTO announcement_config (guild_id, channel_id, updated_by, updated_at)
                   VALUES (?, ?, ?, ?) ON CONFLICT(guild_id) DO UPDATE SET channel_id=excluded.channel_id, updated_by=excluded.updated_by, updated_at=excluded.updated_at""",
                (guild_id, stored_id, user["user_id"], datetime.datetime.now(datetime.timezone.utc).isoformat()),
            )
        db.commit()

    await run_in_threadpool(_save_announcement_config)
    return {"status": "success", "guild_id": str(guild_id), "channel_id": str(stored_id) if stored_id else None}


@router.post("/api/admin/announcements/send")
async def api_admin_announcement_send(payload: AnnouncementSendModel, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Acceso denegado.")
    source_id = f"dashboard-{secrets.token_urlsafe(18)}"
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()

    def _begin_announcement():
        db.execute(
            """INSERT INTO announcement_messages (source_message_id, source_guild_id, source_channel_id, content, embeds, attachments, created_at)
               VALUES (?, NULL, NULL, ?, '[]', '[]', ?)""",
            (source_id, payload.content, now),
        )
        cursor = db.execute("SELECT guild_id, channel_id FROM announcement_config")
        return {str(row[0]): (str(row[1]) if row[1] else None) for row in cursor.fetchall()}

    configured = await run_in_threadpool(_begin_announcement)
    delivered = 0
    failed = 0
    failures: list[dict] = []
    for guild in await core.fetch_bot_guild_objects():
        guild_id = int(guild["id"])
        channels = await _announcement_channels(guild_id, db)
        preferred = _announcement_effective_channel(channels, configured.get(str(guild_id)))
        ordered: list[dict] = []
        if preferred:
            ordered.append(preferred)
        for ch in channels:
            if all(ch["id"] != x["id"] for x in ordered):
                ordered.append(ch)
        message_id = None
        error = "No hay canal de texto (Discord no listó canales o el bot no puede escribir)."
        used = None
        for target in ordered[:8]:
            message_id, error = await _discord_bot_message(target["id"], payload.content)
            if message_id:
                used = target
                break
            # Missing access / unknown channel → try the next one.
            if error and any(code in error for code in ("403", "50001", "50013", "10003")):
                continue
            if error and "429" in error:
                await asyncio.sleep(1.2)
        if message_id and used:
            delivered += 1
            status = "sent"
            delivery = (source_id, guild_id, int(used["id"]), message_id, status, None, now)
        else:
            failed += 1
            failures.append({"guild_id": str(guild_id), "guild_name": guild.get("name"), "error": error})
            delivery = (source_id, guild_id, None, None, "skipped" if not ordered else "failed", error, now)

        def _save_delivery():
            db.execute(
                """INSERT INTO announcement_deliveries (source_message_id, guild_id, channel_id, message_id, status, error, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                delivery,
            )

        await run_in_threadpool(_save_delivery)
        await asyncio.sleep(0.35)
    await run_in_threadpool(db.commit)
    return {
        "status": "success",
        "source_message_id": source_id,
        "delivered": delivered,
        "failed": failed,
        "failures": failures[:12],
    }


@router.get("/api/admin/announcements/recent")
def api_admin_announcements_recent(user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Acceso denegado.")
    rows = db.execute(
        """SELECT m.source_message_id, m.content, m.created_at, COUNT(d.guild_id) AS total,
                  SUM(CASE WHEN d.status = 'sent' THEN 1 ELSE 0 END) AS sent
           FROM announcement_messages m LEFT JOIN announcement_deliveries d ON d.source_message_id = m.source_message_id
           GROUP BY m.source_message_id ORDER BY m.created_at DESC LIMIT 20"""
    ).fetchall()
    return [{"source_message_id": r[0], "content": r[1], "created_at": r[2], "total": r[3], "sent": r[4] or 0} for r in rows]


@router.patch("/api/admin/announcements/{source_message_id}")
async def api_admin_announcement_edit(source_message_id: str, payload: AnnouncementEditModel,
                                       user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Acceso denegado.")
    if not source_message_id.startswith("dashboard-"):
        raise HTTPException(status_code=400, detail="Los anuncios del canal fuente se editan directamente en Discord.")
    def _prepare_announcement_edit():
        if not db.execute("SELECT 1 FROM announcement_messages WHERE source_message_id = ?", (source_message_id,)).fetchone():
            return None
        db.execute("UPDATE announcement_messages SET content = ? WHERE source_message_id = ?", (payload.content, source_message_id))
        return db.execute(
            "SELECT guild_id, channel_id, message_id FROM announcement_deliveries WHERE source_message_id = ? AND status = 'sent'",
            (source_message_id,),
        ).fetchall()

    rows = await run_in_threadpool(_prepare_announcement_edit)
    if rows is None:
        raise HTTPException(status_code=404, detail="Anuncio no encontrado.")
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    edited = 0
    failed = 0
    for guild_id, channel_id, message_id in rows:
        error = await _discord_bot_edit(int(channel_id), int(message_id), payload.content)
        if error:
            failed += 1
            update = ("UPDATE announcement_deliveries SET status='failed', error=?, updated_at=? WHERE source_message_id=? AND guild_id=?", (error, now, source_message_id, guild_id))
        else:
            edited += 1
            update = ("UPDATE announcement_deliveries SET error=NULL, updated_at=? WHERE source_message_id=? AND guild_id=?", (now, source_message_id, guild_id))

        await run_in_threadpool(db.execute, update[0], update[1])
    await run_in_threadpool(db.commit)
    return {"status": "success", "edited": edited, "failed": failed}


@router.post("/api/admin/guilds/{guild_id}/leave")
async def api_admin_leave_guild(guild_id: int, user = Depends(core.get_current_user)):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Acceso denegado.")
        
    async with aiohttp.ClientSession(timeout=core._DISCORD_TIMEOUT) as session:
        headers = {"Authorization": f"Bot {core.DISCORD_TOKEN}", "User-Agent": core.DISCORD_USER_AGENT}
        async with session.delete(f"https://discord.com/api/v10/users/@me/guilds/{guild_id}", headers=headers) as res:
            if res.status != 204:
                body = await res.text()
                core.logger.error(f"Failed to leave guild {guild_id}: {body}")
                raise HTTPException(status_code=res.status, detail="Error de API de Discord al forzar salida.")
                
    return {"status": "success", "message": f"El bot ha salido correctamente del servidor {guild_id}."}


@router.post("/api/admin/guilds/{guild_id}/create-invite")
async def api_admin_create_guild_invite(guild_id: int, user = Depends(core.get_current_user)):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Acceso denegado. Solo el superpropietario puede crear invitaciones remotas.")

    if not core.DISCORD_TOKEN:
        raise HTTPException(status_code=500, detail="Token de Discord no configurado.")

    headers = {
        "Authorization": f"Bot {core.DISCORD_TOKEN}",
        "User-Agent": core.DISCORD_USER_AGENT,
        "Content-Type": "application/json"
    }

    async with aiohttp.ClientSession(timeout=core._DISCORD_TIMEOUT) as session:
        # Try fetching existing guild invites first
        try:
            async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}/invites", headers=headers) as res:
                if res.status == 200:
                    invites = await res.json()
                    if isinstance(invites, list) and len(invites) > 0:
                        for inv in invites:
                            code = inv.get("code")
                            if code:
                                return {
                                    "status": "success",
                                    "code": code,
                                    "url": f"https://discord.gg/{code}",
                                    "channel_id": inv.get("channel", {}).get("id"),
                                    "source": "existing"
                                }
        except Exception:
            pass

        # Fetch guild channels
        async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}/channels", headers=headers) as res:
            if res.status != 200:
                body = await res.text()
                core.logger.error(f"Error fetching channels for guild {guild_id}: {body}")
                raise HTTPException(status_code=res.status, detail="No se pudieron obtener los canales del servidor.")
            channels = await res.json()

        if not isinstance(channels, list):
            raise HTTPException(status_code=400, detail="Respuesta de canales inválida.")

        text_channels = [c for c in channels if c.get("type") in (0, 5)]
        if not text_channels:
            raise HTTPException(status_code=404, detail="No se encontraron canales de texto en este servidor.")

        last_error = None
        for ch in text_channels:
            ch_id = ch.get("id")
            payload = {
                "max_age": 86400,
                "max_uses": 0,
                "temporary": False,
                "unique": False
            }
            async with session.post(f"https://discord.com/api/v10/channels/{ch_id}/invites", headers=headers, json=payload) as inv_res:
                if inv_res.status in (200, 201):
                    inv_data = await inv_res.json()
                    code = inv_data.get("code")
                    if code:
                        return {
                            "status": "success",
                            "code": code,
                            "url": f"https://discord.gg/{code}",
                            "channel_id": ch_id,
                            "source": "created"
                        }
                else:
                    last_error = await inv_res.text()

        raise HTTPException(
            status_code=400,
            detail=f"No se pudo generar la invitación. El bot podría carecer del permiso 'Crear invitación' (CREATE_INSTANT_INVITE). Error: {last_error or 'Desconocido'}"
        )


@router.get("/api/admin/backup/download")
def download_db_backup(user = Depends(core.get_current_user)):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Acceso denegado. Solo para el Super Owner.")
    
    if not os.path.exists(core.DB_PATH):
        raise HTTPException(status_code=404, detail="Base de datos no encontrada.")
        
    os.makedirs(core.BACKUP_ROOT, mode=0o700, exist_ok=True)
    backup_file = os.path.join(core.BACKUP_ROOT, f"dashboard-{secrets.token_hex(8)}.db")
    try:
        conn = sqlite3.connect(core.DB_PATH)
        bck = sqlite3.connect(backup_file)
        with bck:
            conn.backup(bck)
        bck.close()
        conn.close()
        os.chmod(backup_file, 0o600)
        return FileResponse(backup_file, filename="dabot.db", media_type="application/octet-stream")
    except Exception as e:
        core.logger.error(f"Error generating DB backup: {e}")
        raise HTTPException(status_code=500, detail=f"Error al generar backup: {str(e)}")


@router.get("/api/admin/live-logs")
def get_admin_live_logs(
    lines: int = 150,
    user = Depends(core.get_current_user),
):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Acceso denegado: Requiere permisos de Superusuario.")
    
    lines = min(max(lines, 10), 1000)
    log_dir = "logs"
    if not os.path.exists(log_dir):
        return {"filename": None, "lines": [], "total_lines": 0, "returned_lines": 0}
    
    files = [f for f in os.listdir(log_dir) if f.startswith("session_") and f.endswith(".txt")]
    if not files:
        return {"filename": None, "lines": [], "total_lines": 0, "returned_lines": 0}
    
    files.sort(reverse=True)
    latest_file = os.path.join(log_dir, files[0])
    
    try:
        with open(latest_file, "r", encoding="utf-8", errors="replace") as f:
            all_lines = f.readlines()
            tail = [l.rstrip("\r\n") for l in all_lines[-lines:]]
        return {
            "filename": files[0],
            "total_lines": len(all_lines),
            "returned_lines": len(tail),
            "lines": tail
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error reading logs: {e}")


@router.get("/api/admin/alts")
async def api_admin_alts(status: str | None = None, guild_id: int | None = None,
                         q: str | None = None, limit: int = 80,
                         user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Solo el superusuario puede ver todos los casos.")
    digits = "".join(ch for ch in (q or "") if ch.isdigit())
    uid = int(digits) if digits and len(digits) >= 15 else None
    gid = guild_id
    if uid is None and digits and len(digits) >= 17 and guild_id is None:
        # snowflake could be a guild id typed in the search box
        try:
            probe = int(digits)
            names = {int(g["id"]) for g in await core.fetch_bot_guild_objects()}
            if probe in names:
                gid = probe
        except Exception:
            pass
    def _read_alt_data():
        cases = alt_intel.list_cases(
            db, guild_id=gid, status=status or None, user_id=uid, limit=limit, show_full_ip=True,
        )
        dossier = alt_intel.user_dossier(db, uid, current_guild=None, viewer_id=user["user_id"]) if uid else None
        alerts = alt_intel.recent_alerts(db, current_guild=0, viewer_id=user["user_id"], limit=40)
        return cases, dossier, alerts, alt_intel.overview_stats(db)

    cases, dossier, alerts, stats = await run_in_threadpool(_read_alt_data)
    guilds = await core.fetch_bot_guild_objects()
    names = core._guild_name_map(guilds)
    for c in cases:
        c["guild_name"] = names.get(c.get("guild_id") or "", c.get("guild_id") or "")
    for a in alerts:
        a["guild_name"] = names.get(a.get("guild_id") or "", a.get("guild_id") or "")
    return {
        "is_super_owner": True,
        "stats": stats,
        "cases": cases,
        "alerts": alerts,
        "dossier": dossier,
        "guilds": [{"id": g["id"], "name": g.get("name") or g["id"]} for g in guilds],
    }


@router.post("/api/admin/alts/cases/{case_id}")
async def api_admin_alt_resolve(case_id: int, payload: AltCaseActionPayload,
                               user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Solo el superusuario puede resolver desde Admin global.")
    return await core.apply_alt_case_action(db, case_id, payload.action, user)


@router.post("/api/admin/alt-network")
def api_admin_alt_network(payload: AltNetworkPayload, user=Depends(core.get_current_user),
                                db: sqlite3.Connection = Depends(core.get_db)):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Solo el super owner puede aprobar la red de inteligencia.")
    alt_intel.set_network(db, payload.guild_id, payload.enabled, user["user_id"], payload.note)
    return {"status": "success", "guild_id": str(payload.guild_id), "enabled": payload.enabled}


@router.get("/api/admin/verifications")
async def api_admin_verifications(
    q: str | None = None,
    guild_id: int | None = None,
    method: str | None = None,
    status: str | None = None,
    limit: int = 150,
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db),
):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Solo el superusuario puede ver todas las verificaciones.")
    def _read_verifications():
        verify_log.ensure_schema_sync(db)
        events = verify_log.list_events_sync(
            db,
            guild_id=guild_id,
            method=method or None,
            status=status or None,
            q=q,
            limit=min(int(limit or 150), 400),
            show_full_ip=True,
        )
        stats = verify_log.stats_sync(db, guild_id)
        people = (
            verify_log.list_people_sync(db, guild_id=int(guild_id), q=q, limit=200, show_full_ip=True)
            if guild_id else []
        )
        return events, stats, people

    events, stats, people = await run_in_threadpool(_read_verifications)
    guilds = await core.fetch_bot_guild_objects()
    names = core._guild_name_map(guilds)
    for e in events:
        e["guild_name"] = names.get(e.get("guild_id") or "", e.get("guild_id") or "")
    for p in people:
        p["guild_name"] = names.get(p.get("guild_id") or "", p.get("guild_id") or "")
    return {
        "is_super_owner": True,
        "stats": stats,
        "events": events,
        "people": people,
        "guilds": [{"id": g["id"], "name": g.get("name") or g["id"]} for g in guilds],
    }


@router.get("/api/admin/verifications/{event_id}")
async def api_admin_verification_one(
    event_id: int,
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db),
):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Solo el superusuario puede ver el detalle completo.")
    row = await run_in_threadpool(verify_log.get_event_sync, db, event_id, show_full_ip=True)
    if not row:
        raise HTTPException(status_code=404, detail="Verificación no encontrada.")
    names = core._guild_name_map(await core.fetch_bot_guild_objects())
    row["guild_name"] = names.get(row.get("guild_id") or "", row.get("guild_id") or "")
    return row


@router.get("/api/admin/privacy_requests")
def api_admin_privacy_requests(
    status: str | None = None,
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db),
):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Solo el superusuario puede gestionar solicitudes RGPD.")
    
    cur = db.cursor()
    if status:
        cur.execute(
            "SELECT id, user_id, user_name, request_type, status, data_snapshot, requested_at, processed_at, processed_by, encrypted_ip_backup, admin_notes FROM privacy_requests WHERE status = ? ORDER BY id DESC LIMIT 150",
            (status,)
        )
    else:
        cur.execute(
            "SELECT id, user_id, user_name, request_type, status, data_snapshot, requested_at, processed_at, processed_by, encrypted_ip_backup, admin_notes FROM privacy_requests ORDER BY id DESC LIMIT 150"
        )
    
    cols = ["id", "user_id", "user_name", "request_type", "status", "data_snapshot", "requested_at", "processed_at", "processed_by", "encrypted_ip_backup", "admin_notes"]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    return {"ok": True, "requests": rows}


@router.post("/api/admin/privacy_requests/{request_id}/approve")
def api_admin_privacy_approve(
    request_id: int,
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db),
):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Solo el superusuario puede aprobar solicitudes RGPD.")
    
    cur = db.cursor()
    cur.execute("SELECT user_id, request_type, status FROM privacy_requests WHERE id = ?", (request_id,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Solicitud no encontrada.")
    
    target_user_id = row[0]
    from utils.privacy_crypto import execute_gdpr_erasure_sync
    result = execute_gdpr_erasure_sync(
        db,
        user_id=target_user_id,
        processed_by=user["user_id"],
        admin_notes=f"Aprobado formalmente por superusuario ({user.get('username', 'admin')})"
    )
    return {"ok": True, "message": "Datos personales eliminados con éxito y copia de seguridad de IP encriptada.", "detail": result}


@router.post("/api/admin/privacy_requests/{request_id}/reject")
def api_admin_privacy_reject(
    request_id: int,
    payload: dict = Body(default={}),
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db),
):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Solo el superusuario puede rechazar solicitudes RGPD.")
    
    cur = db.cursor()
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    reason = payload.get("reason", "Denegado por el administrador según directrices de seguridad.")
    cur.execute(
        "UPDATE privacy_requests SET status = 'rejected', processed_at = ?, processed_by = ?, admin_notes = ? WHERE id = ?",
        (now_iso, user["user_id"], reason, request_id)
    )
    db.commit()
    return {"ok": True, "message": "Solicitud rechazada."}


@router.post("/api/admin/privacy/manual_deletion")
def api_admin_privacy_manual_deletion(
    payload: dict = Body(...),
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db),
):
    if user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Solo el superusuario puede ejecutar eliminaciones manuales.")
    
    user_id = payload.get("user_id")
    if not user_id:
        raise HTTPException(status_code=400, detail="Debe especificar user_id.")
    
    try:
        uid = int(user_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="user_id inválido.")
        
    notes = payload.get("notes", "Eliminación forzosa manual solicitada desde dashboard.")
    from utils.privacy_crypto import execute_gdpr_erasure_sync
    result = execute_gdpr_erasure_sync(
        db,
        user_id=uid,
        processed_by=user["user_id"],
        admin_notes=notes
    )
    return {
        "ok": True,
        "message": f"Eliminación forzosa ejecutada para el usuario {uid}. Datos personales suprimidos e IP respaldada de forma encriptada.",
        "detail": result
    }
