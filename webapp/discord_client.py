"""Shared cached Discord REST client, inflight coalescing, and fleet guild helpers."""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import os
import sqlite3
import sys
import time

import aiohttp
from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from webapp.db import _resolve_db_path

logger = logging.getLogger("Dabot.Dashboard")

DISCORD_CLIENT_ID = os.environ.get("DISCORD_CLIENT_ID", "")
DISCORD_CLIENT_SECRET = os.environ.get("DISCORD_CLIENT_SECRET", "")
DISCORD_REDIRECT_URI = os.environ.get("DISCORD_REDIRECT_URI", "https://dabot.davito.es/login/callback")
DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN", "")
# Cloudflare on discord.com blocks requests without a bot-style User-Agent (error 40333).
DISCORD_USER_AGENT = "DiscordBot (https://dabot.davito.es, 3.1.0)"

_DISCORD_TIMEOUT = aiohttp.ClientTimeout(total=25)
_bot_guilds_cache: tuple[float, list[str]] = (0, [])
_bot_guild_objs_cache: tuple[float, list[dict]] = (0.0, [])
_user_guilds_cache: dict[str, tuple[float, list[dict]]] = {}
_http_session: aiohttp.ClientSession | None = None
_CHANNEL_TTL = 180.0
_ROLES_TTL = 120.0
_GUILD_TTL = 180.0
_USER_GUILDS_TTL = 45.0
_USER_GUILDS_STALE = 600.0
_MEMBER_TTL = 45.0
_member_cache: dict[tuple[int, int], tuple[float, dict | None]] = {}
_discord_inflight: dict[tuple, asyncio.Future] = {}
_user_cache: dict[str, tuple[float, dict]] = {}
USER_CACHE_TTL = 600


def _core_attr(name: str, default):
    """Look up attributes on dashboard_server when loaded so test monkeypatches apply."""
    core = sys.modules.get("dashboard_server")
    if core is not None and hasattr(core, name):
        return getattr(core, name)
    return default


class DiscordUserGuildsError(Exception):
    """Error raised when Discord rejects /users/@me/guilds."""

    def __init__(self, status: int):
        super().__init__(f"user guilds HTTP {status}")
        self.status = status


async def _http() -> aiohttp.ClientSession:
    """Return process-wide shared aiohttp ClientSession for Discord REST."""
    global _http_session
    if _http_session is None or _http_session.closed:
        _http_session = aiohttp.ClientSession(timeout=_DISCORD_TIMEOUT)
    return _http_session


async def _shutdown_http_session():
    """Close shared aiohttp ClientSession on FastAPI shutdown."""
    global _http_session
    if _http_session and not _http_session.closed:
        await _http_session.close()
        _http_session = None


async def _coalesced(key: tuple, factory):
    """Run factory() once for concurrent callers asking for the same key."""
    inflight = _core_attr("_discord_inflight", _discord_inflight)
    fut = inflight.get(key)
    if fut is not None:
        return await asyncio.shield(fut)
    fut = asyncio.get_running_loop().create_future()
    inflight[key] = fut
    try:
        result = await factory()
    except BaseException as e:
        if not fut.done():
            fut.set_exception(e)
            fut.exception()  # mark retrieved when nobody else is waiting
        raise
    else:
        if not fut.done():
            fut.set_result(result)
        return result
    finally:
        inflight.pop(key, None)


async def _get_user_guilds_raw(access_token: str) -> list[dict]:
    session = await _http()
    ua = _core_attr("DISCORD_USER_AGENT", DISCORD_USER_AGENT)
    headers = {"Authorization": f"Bearer {access_token}", "User-Agent": ua}
    for _ in range(2):
        async with session.get("https://discord.com/api/v10/users/@me/guilds?limit=200", headers=headers) as res:
            if res.status == 429:
                try:
                    wait = float((await res.json()).get("retry_after") or 1)
                except Exception:
                    wait = 1.0
                await asyncio.sleep(min(max(wait, 0.3), 5))
                continue
            if res.status != 200:
                raise DiscordUserGuildsError(res.status)
            data = await res.json()
            return data if isinstance(data, list) else []
    raise DiscordUserGuildsError(429)


async def fetch_user_guilds(user: dict, *, strict: bool = True) -> list[dict] | None:
    """The logged-in user's guilds (with permission bits), cached ~45 s per user."""
    uid = str(user["user_id"])
    now = time.time()
    cache = _core_attr("_user_guilds_cache", _user_guilds_cache)
    ttl = _core_attr("_USER_GUILDS_TTL", _USER_GUILDS_TTL)
    stale = _core_attr("_USER_GUILDS_STALE", _USER_GUILDS_STALE)
    cached = cache.get(uid)
    if cached and now - cached[0] < ttl:
        return cached[1]
    raw_fn = _core_attr("_get_user_guilds_raw", _get_user_guilds_raw)
    try:
        guilds = await _coalesced(("user_guilds", uid), lambda: raw_fn(user["access_token"]))
        cache[uid] = (time.time(), guilds)
        return guilds
    except DiscordUserGuildsError as e:
        if e.status in (401, 403):
            cache.pop(uid, None)
            if strict:
                raise HTTPException(status_code=401, detail="Sesión de Discord caducada. Vuelve a iniciar sesión.")
            return None
        err = e
    except Exception as e:
        err = e
    if cached and now - cached[0] < stale:
        logger.warning("user guilds for %s failed (%s); serving cached copy", uid, err)
        return cached[1]
    logger.warning("user guilds for %s failed: %s", uid, err)
    if strict:
        raise HTTPException(status_code=502, detail="Discord no devolvió tus servidores. Inténtalo de nuevo.")
    return None


async def _get_member_raw(guild_id: int, user_id: int) -> dict | None:
    token = _core_attr("DISCORD_TOKEN", DISCORD_TOKEN)
    if not token:
        return None
    session = await _http()
    ua = _core_attr("DISCORD_USER_AGENT", DISCORD_USER_AGENT)
    headers = {"Authorization": f"Bot {token}", "User-Agent": ua}
    for _ in range(2):
        async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}/members/{user_id}", headers=headers) as res:
            if res.status == 429:
                try:
                    wait = float((await res.json()).get("retry_after") or 1)
                except Exception:
                    wait = 1.0
                await asyncio.sleep(min(max(wait, 0.3), 5))
                continue
            if res.status == 200:
                return await res.json()
            if res.status in (403, 404):
                return None  # not a member / bot not in guild: a real answer, cache it
            raise RuntimeError(f"member HTTP {res.status}")
    raise RuntimeError("member HTTP 429")


async def fetch_guild_member(guild_id: int, user_id: int) -> dict | None:
    """Guild member object via the bot token, cached ~45 s. None if not a member."""
    key = (int(guild_id), int(user_id))
    now = time.time()
    cache = _core_attr("_member_cache", _member_cache)
    ttl = _core_attr("_MEMBER_TTL", _MEMBER_TTL)
    cached = cache.get(key)
    if cached and now - cached[0] < ttl:
        return cached[1]
    raw_fn = _core_attr("_get_member_raw", _get_member_raw)
    try:
        member = await _coalesced(("member",) + key, lambda: raw_fn(*key))
    except Exception as e:
        logger.warning("member lookup %s/%s failed: %s", guild_id, user_id, e)
        return cached[1] if cached else None
    cache[key] = (time.time(), member)
    if len(cache) > 5000:
        cutoff = time.time() - ttl
        for k in [k for k, v in cache.items() if v[0] < cutoff]:
            cache.pop(k, None)
    return member


async def discord_request(method: str, path: str, *, json_body=None, params=None, raise_http=True):
    """Bot REST call with User-Agent and 429 retries."""
    token = _core_attr("DISCORD_TOKEN", DISCORD_TOKEN)
    if not token:
        if raise_http:
            raise HTTPException(status_code=503, detail="Bot token no configurado.")
        return None, 503, "no token"
    ua = _core_attr("DISCORD_USER_AGENT", DISCORD_USER_AGENT)
    headers = {"Authorization": f"Bot {token}", "User-Agent": ua}
    if json_body is not None:
        headers["Content-Type"] = "application/json"
    url = path if str(path).startswith("http") else f"https://discord.com/api/v10{path}"
    session = await _http()
    last_status, last_text = 0, ""
    for attempt in range(8):
        try:
            async with session.request(method, url, headers=headers, json=json_body, params=params) as res:
                last_text = await res.text()
                last_status = res.status
                if res.status == 429:
                    wait = 1.0
                    try:
                        payload = json.loads(last_text) if last_text else {}
                        wait = float(payload.get("retry_after") or res.headers.get("Retry-After") or 1)
                    except Exception:
                        try:
                            wait = float(res.headers.get("Retry-After") or 1)
                        except Exception:
                            wait = 1.0
                    wait = min(max(wait, 0.3), 10)
                    logger.warning("Discord 429 %s %s — retry in %.2fs", method, path, wait)
                    await asyncio.sleep(wait)
                    continue
                if res.status in (200, 201, 204):
                    data = json.loads(last_text) if last_text else {}
                    if raise_http:
                        return data
                    return data, res.status, last_text[:400]
                if res.status >= 500 and attempt < 6:
                    await asyncio.sleep(0.4 * (attempt + 1))
                    continue
                logger.error("discord %s %s -> %s %s", method, path, res.status, last_text[:400])
                if raise_http:
                    raise HTTPException(status_code=400, detail=f"Discord no aceptó la acción ({res.status}).")
                return None, res.status, last_text[:400]
        except HTTPException:
            raise
        except Exception as e:
            last_text = str(e)
            last_status = 0
            logger.warning("discord %s %s attempt %s: %s", method, path, attempt + 1, e)
            await asyncio.sleep(0.3 * (attempt + 1))
    if raise_http:
        raise HTTPException(status_code=429, detail="Discord está limitando peticiones. Espera unos segundos y recarga.")
    return None, last_status, last_text[:400]


async def discord_bot(method: str, path: str, json_body=None, params=None):
    """Thin alias around discord_request."""
    req_fn = _core_attr("discord_request", discord_request)
    return await req_fn(method, path, json_body=json_body, params=params)


def _read_fleet_rows() -> list[sqlite3.Row]:
    """Servidores de los DJ, tal y como los guarda cada uno en la base de datos."""
    conn = sqlite3.connect(_resolve_db_path(), timeout=5)
    try:
        conn.row_factory = sqlite3.Row
        return conn.execute("SELECT guilds_json, updated_at FROM bot_fleet_runtime").fetchall()
    finally:
        conn.close()


async def fetch_bot_guild_objects() -> list[dict]:
    """Return cached guild metadata across main Dabot + online DJ fleet bots."""
    global _bot_guild_objs_cache, _bot_guilds_cache
    now = time.time()
    if now - _bot_guild_objs_cache[0] < _GUILD_TTL and _bot_guild_objs_cache[1]:
        return _bot_guild_objs_cache[1]
    token = _core_attr("DISCORD_TOKEN", DISCORD_TOKEN)
    if not token:
        return _bot_guild_objs_cache[1] or []
    req_fn = _core_attr("discord_request", discord_request)
    objs: list[dict] = []
    after = None
    try:
        for _ in range(10):
            params = {"limit": 200, "with_counts": "true"}
            if after:
                params["after"] = after
            batch = await req_fn("GET", "/users/@me/guilds", params=params)
            if not isinstance(batch, list) or not batch:
                break
            for g in batch:
                objs.append({
                    "id": str(g.get("id") or ""),
                    "name": g.get("name") or "Servidor",
                    "icon": g.get("icon"),
                    "approximate_member_count": int(g.get("approximate_member_count") or 0),
                    "owner": bool(g.get("owner")),
                })
            if len(batch) < 200:
                break
            after = batch[-1]["id"]
    except Exception as e:
        logger.error("fetch_bot_guild_objects failed: %s", e)
        objs = objs or []

    # Merge servers from DJ fleet stored in bot_fleet_runtime
    try:
        fleet_rows = await run_in_threadpool(_read_fleet_rows)
        existing_ids = {o["id"] for o in objs}
        now_dt = datetime.datetime.now(datetime.timezone.utc)
        for r in fleet_rows:
            try:
                upd_dt = datetime.datetime.fromisoformat(r["updated_at"])
                if upd_dt.tzinfo is None:
                    upd_dt = upd_dt.replace(tzinfo=datetime.timezone.utc)
                if (now_dt - upd_dt).total_seconds() > 300:
                    continue
                g_list = json.loads(r["guilds_json"] or "[]")
                for g in g_list:
                    gid = str(g.get("id") or "")
                    if gid and gid not in existing_ids:
                        existing_ids.add(gid)
                        objs.append({
                            "id": gid,
                            "name": g.get("name") or "Servidor",
                            "icon": g.get("icon"),
                            "approximate_member_count": int(g.get("member_count") or 0),
                            "owner": False,
                        })
            except Exception:
                pass
    except Exception as e:
        logger.warning("fetch_bot_guild_objects fleet merge: %s", e)

    if objs:
        _bot_guild_objs_cache = (now, objs)
        _bot_guilds_cache = (now, [o["id"] for o in objs if o.get("id")])
        core = sys.modules.get("dashboard_server")
        if core is not None:
            core._bot_guild_objs_cache = _bot_guild_objs_cache
            core._bot_guilds_cache = _bot_guilds_cache
        return objs
    return _bot_guild_objs_cache[1] or []


async def fetch_bot_guilds() -> list[str]:
    """Return cached list of guild IDs where the bot or fleet is present."""
    objs_fn = _core_attr("fetch_bot_guild_objects", fetch_bot_guild_objects)
    objs = await objs_fn()
    if objs:
        return [o["id"] for o in objs if o.get("id")]
    return _bot_guilds_cache[1] or []


async def resolve_discord_user(user_id: str) -> dict:
    """Resolve username and avatar URL for a Discord user ID with 10-minute cache."""
    cache = _core_attr("_user_cache", _user_cache)
    cached = cache.get(str(user_id))
    now = time.time()
    if cached and now - cached[0] < USER_CACHE_TTL:
        return cached[1]
    profile = {
        "id": str(user_id),
        "username": str(user_id),
        "global_name": None,
        "avatar_url": "https://cdn.discordapp.com/embed/avatars/0.png",
    }
    token = _core_attr("DISCORD_TOKEN", DISCORD_TOKEN)
    if not token:
        return profile
    try:
        async with aiohttp.ClientSession(timeout=_DISCORD_TIMEOUT) as session:
            headers = {"Authorization": f"Bot {token}"}
            async with session.get(f"https://discord.com/api/v10/users/{user_id}", headers=headers) as res:
                if res.status == 200:
                    data = await res.json()
                    avatar = data.get("avatar")
                    uid = data["id"]
                    profile = {
                        "id": uid,
                        "username": data.get("username") or uid,
                        "global_name": data.get("global_name"),
                        "avatar_url": (
                            f"https://cdn.discordapp.com/avatars/{uid}/{avatar}.png?size=64"
                            if avatar else "https://cdn.discordapp.com/embed/avatars/0.png"
                        ),
                    }
    except Exception as e:
        logger.warning(f"resolve user {user_id}: {e}")
    cache[str(user_id)] = (now, profile)
    return profile
