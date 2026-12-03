"""Public bot status. Isolated so dashboard_server.py is not the only entry."""
from __future__ import annotations

from starlette.concurrency import run_in_threadpool

import asyncio
import datetime
import json
import os
import sqlite3
import time

import aiohttp
from fastapi import APIRouter, Depends

from webapp.deps import get_db
from webapp.status_payload import assemble_status, heartbeat_online

router = APIRouter()

DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN", "")
DISCORD_USER_AGENT = "DiscordBot (https://dabot.davito.es, 3.1.0)"
_LIVE_STATUS_TTL = 55.0
_live_status_cache: dict = {"ts": 0.0, "data": None}
_live_status_lock = asyncio.Lock()


async def _probe_discord_live() -> dict:
    out = {"ok": False, "latency_ms": None, "guilds": None, "users": None}
    if not DISCORD_TOKEN:
        return out
    try:
        timeout = aiohttp.ClientTimeout(total=8, connect=4)
        headers = {"Authorization": f"Bot {DISCORD_TOKEN}", "User-Agent": DISCORD_USER_AGENT}
        async with aiohttp.ClientSession(timeout=timeout) as session:
            t0 = time.perf_counter()
            async with session.get("https://discord.com/api/v10/gateway/bot", headers=headers) as res:
                ping_ms = int((time.perf_counter() - t0) * 1000)
                if res.status == 200:
                    out["ok"] = True
                    out["latency_ms"] = ping_ms
            async with session.get(
                "https://discord.com/api/v10/users/@me/guilds?with_counts=true",
                headers=headers,
            ) as res:
                if res.status == 200:
                    guilds = await res.json()
                    if isinstance(guilds, list):
                        out["guilds"] = len(guilds)
                        out["users"] = sum(int(g.get("approximate_member_count") or 0) for g in guilds)
    except Exception:
        return out
    return out


@router.get("/api/status")
async def public_bot_status(db: sqlite3.Connection = Depends(get_db)):
    def _read_runtime_data():
        cursor = db.execute(
            "SELECT latency_ms, guilds, users, commands, started_at, updated_at, version, username "
            "FROM bot_runtime WHERE id = 1"
        )
        row = cursor.fetchone()
        try:
            cursor = db.execute(
                "SELECT bot_id, name, bot_type, latency_ms, guild_count, member_count, guilds_json, updated_at "
                "FROM bot_fleet_runtime"
            )
            fleet_rows = cursor.fetchall()
        except Exception:
            fleet_rows = None
        return row, fleet_rows

    row, fleet_rows = await run_in_threadpool(_read_runtime_data)
    fleet = None
    if fleet_rows:
        try:
            now_dt = datetime.datetime.now(datetime.timezone.utc)
            fleet_bots = []
            unique_guilds = {}
            for r in fleet_rows:
                is_online = False
                try:
                    upd_dt = datetime.datetime.fromisoformat(r["updated_at"])
                    if upd_dt.tzinfo is None:
                        upd_dt = upd_dt.replace(tzinfo=datetime.timezone.utc)
                    is_online = (now_dt - upd_dt).total_seconds() < 300
                except Exception:
                    pass

                fleet_bots.append({
                    "bot_id": r["bot_id"],
                    "name": r["name"],
                    "bot_type": r["bot_type"],
                    "latency_ms": r["latency_ms"],
                    "guild_count": r["guild_count"],
                    "member_count": r["member_count"],
                    "online": is_online,
                    "updated_at": r["updated_at"],
                })

                if is_online:
                    try:
                        g_list = json.loads(r["guilds_json"] or "[]")
                        for g in g_list:
                            gid = str(g.get("id") or "")
                            mc = int(g.get("member_count") or 0)
                            if gid:
                                if gid not in unique_guilds or mc > unique_guilds[gid]:
                                    unique_guilds[gid] = mc
                    except Exception:
                        pass

            fleet = {
                "unique_guilds": len(unique_guilds) if unique_guilds else (row["guilds"] if row else 0),
                "unique_users": sum(unique_guilds.values()) if unique_guilds else (row["users"] if row else 0),
                "bots": fleet_bots,
            }
        except Exception:
            fleet = None

    now = time.monotonic()
    live = None
    if _live_status_cache["data"] and (now - _live_status_cache["ts"]) < _LIVE_STATUS_TTL:
        live = _live_status_cache["data"]
    else:
        async with _live_status_lock:
            now = time.monotonic()
            if _live_status_cache["data"] and (now - _live_status_cache["ts"]) < _LIVE_STATUS_TTL:
                live = _live_status_cache["data"]
            else:
                live = await _probe_discord_live()
                _live_status_cache["ts"] = time.monotonic()
                _live_status_cache["data"] = live
    return assemble_status(
        row,
        live,
        heartbeat=heartbeat_online(row["updated_at"] if row else None),
        now_iso=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        fleet=fleet,
    )

