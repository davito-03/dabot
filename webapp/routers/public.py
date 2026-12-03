"""API pública sin sesión (servidores, rankings, normas) y widgets embebibles.

Movido desde dashboard_server.py. Lo que sigue en el núcleo se usa como core.NOMBRE
(se resuelve en cada llamada, así que los monkeypatch de los tests siguen valiendo).
"""
from starlette.concurrency import run_in_threadpool
import aiohttp
import asyncio
import datetime
import json
import os
import sqlite3
import time
from fastapi import Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from html import escape as _html_escape
from typing import Optional
from fastapi import APIRouter

import dashboard_server as core

router = APIRouter()

def _format_time_ago(iso_str: str) -> str:
    if not iso_str:
        return "Nunca"
    try:
        dt = datetime.datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        now = datetime.datetime.now(datetime.timezone.utc)
        seconds = max(0, int((now - dt).total_seconds()))
        if seconds < 60:
            return "Hace unos segundos"
        elif seconds < 3600:
            m = seconds // 60
            return f"Hace {m} min"
        elif seconds < 86400:
            h = seconds // 3600
            return f"Hace {h}h"
        else:
            d = seconds // 86400
            return f"Hace {d}d"
    except Exception:
        return "Reciente"


@router.get("/api/public/servers")
def public_servers(
    search: Optional[str] = None,
    category: Optional[str] = None,
    db: sqlite3.Connection = Depends(core.get_db)
):
    cursor = db.cursor()
    query = """
        SELECT guild_id, name, description, icon, invite_url, tags, category,
               member_count, bump_count, last_bump_at
        FROM server_discovery
        WHERE is_public = 1
    """
    params = []

    if category and category.strip() and category.lower() not in ("all", "todos"):
        query += " AND LOWER(category) = ?"
        params.append(category.strip().lower())

    if search and search.strip():
        s = f"%{search.strip().lower()}%"
        query += " AND (LOWER(name) LIKE ? OR LOWER(description) LIKE ? OR LOWER(tags) LIKE ?)"
        params.extend([s, s, s])

    query += " ORDER BY COALESCE(last_bump_at, created_at) DESC LIMIT 100"

    cursor.execute(query, tuple(params))
    rows = cursor.fetchall()
    servers = []

    for r in rows:
        gid = str(r[0])
        name = r[1]
        desc = r[2] or f"Servidor {name} en la comunidad de Dabot."
        icon_hash = r[3]
        invite = r[4]
        tags_raw = r[5] or ""
        cat = r[6] or "Comunidad"
        members = r[7] or 0
        bumps = r[8] or 0
        last_bump = r[9]

        icon_url = (
            f"https://cdn.discordapp.com/icons/{gid}/{icon_hash}.png"
            if icon_hash
            else "https://davito.es/media/dabot.png"
        )
        tags = [t.strip() for t in tags_raw.split(",") if t.strip()]

        servers.append({
            "guild_id": gid,
            "name": name,
            "description": desc,
            "icon_url": icon_url,
            "invite_url": invite or f"https://discord.com/channels/{gid}",
            "tags": tags,
            "category": cat,
            "member_count": members,
            "bump_count": bumps,
            "last_bump_at": last_bump,
            "time_ago": _format_time_ago(last_bump),
        })

    return {"total": len(servers), "servers": servers}


@router.get("/api/public/guilds")
async def public_guilds():
    ids = await core.fetch_bot_guilds()
    out = []
    headers = {"Authorization": f"Bot {core.DISCORD_TOKEN}"}
    async with aiohttp.ClientSession(timeout=core._DISCORD_TIMEOUT) as session:
        for gid in ids[:24]:
            try:
                async with session.get(f"https://discord.com/api/v10/guilds/{gid}?with_counts=true", headers=headers) as res:
                    if res.status != 200:
                        continue
                    g = await res.json()
                    out.append({
                        "id": g.get("id"),
                        "name": g.get("name"),
                        "icon": g.get("icon"),
                        "members": g.get("approximate_member_count") or 0,
                    })
            except Exception:
                continue
    out.sort(key=lambda x: x.get("members") or 0, reverse=True)
    return {"guilds": out}


@router.get("/api/public/leaderboard")
async def public_leaderboard(guild_id: int, db: sqlite3.Connection = Depends(core.get_db)):
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, 
        """SELECT user_id, level, xp, weekly_xp FROM guild_levels
           WHERE guild_id = ? ORDER BY level DESC, xp DESC LIMIT 25""",
        (guild_id,),
    )
    rows = await run_in_threadpool(cursor.fetchall)
    board = []
    for i, r in enumerate(rows, start=1):
        profile = await core.resolve_discord_user(str(r[0]))
        board.append({
            "rank": i,
            "user_id": str(r[0]),
            "level": r[1],
            "xp": r[2],
            "weekly_xp": r[3],
            "username": profile.get("global_name") or profile.get("username"),
            "avatar_url": profile.get("avatar_url"),
        })
        await asyncio.sleep(0.04)
    return {"guild_id": str(guild_id), "leaderboard": board}


@router.get("/api/public/leaderboard-global")
async def public_leaderboard_global(db: sqlite3.Connection = Depends(core.get_db)):
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, 
        "SELECT user_id, level, xp, weekly_xp FROM users ORDER BY level DESC, xp DESC LIMIT 25"
    )
    rows = await run_in_threadpool(cursor.fetchall)
    board = []
    for i, r in enumerate(rows, start=1):
        profile = await core.resolve_discord_user(str(r[0]))
        board.append({
            "rank": i,
            "user_id": str(r[0]),
            "level": r[1],
            "xp": r[2],
            "weekly_xp": r[3] or 0,
            "username": profile.get("global_name") or profile.get("username"),
            "avatar_url": profile.get("avatar_url"),
        })
        await asyncio.sleep(0.04)
    return {"leaderboard": board}


@router.get("/api/public/rules")
def public_rules(guild_id: int, db: sqlite3.Connection = Depends(core.get_db)):
    cursor = db.cursor()
    cursor.execute("SELECT config_json FROM guild_configs WHERE guild_id = ?", (guild_id,))
    row = cursor.fetchone()
    rules = ""
    name = ""
    if row:
        try:
            cfg = json.loads(row[0] or "{}")
            rules = ((cfg.get("community") or {}).get("rules")) or ""
        except Exception:
            rules = ""
    return {"guild_id": str(guild_id), "rules": rules}


_user_rank_cache: dict[int, tuple[float, tuple[str, str | None]]] = {}


@router.get("/api/public/rankings")
async def api_public_rankings(db: sqlite3.Connection = Depends(core.get_db)):
    cursor = await run_in_threadpool(db.cursor)

    # 1. Top 10 Users
    await run_in_threadpool(cursor.execute, """
        SELECT u.user_id,
               COALESCE(u.xp, 0) as xp,
               COALESCE(u.level, 1) as level,
               COALESCE((u.balance + u.bank), 0) as wealth
        FROM users u
        ORDER BY u.xp DESC, wealth DESC
        LIMIT 10
    """)
    top_user_rows = list(await run_in_threadpool(cursor.fetchall))

    seen_users = {r[0] for r in top_user_rows}
    if len(top_user_rows) < 10:
        await run_in_threadpool(cursor.execute, """
            SELECT user_id, SUM(xp) as tot_xp, MAX(level) as max_lvl
            FROM guild_levels
            GROUP BY user_id
            ORDER BY tot_xp DESC
            LIMIT 15
        """)
        for gl_row in await run_in_threadpool(cursor.fetchall):
            if gl_row[0] not in seen_users:
                top_user_rows.append((gl_row[0], gl_row[1] or 0, gl_row[2] or 1, 0))
                seen_users.add(gl_row[0])
            if len(top_user_rows) >= 10:
                break

    await run_in_threadpool(cursor.execute, """
        SELECT user_id, username, avatar
        FROM web_sessions
        ORDER BY expires_at DESC
    """)
    web_user_map = {}
    for w in await run_in_threadpool(cursor.fetchall):
        uid = w[0]
        if uid not in web_user_map:
            web_user_map[uid] = {"username": w[1], "avatar": w[2]}

    top_users = []
    now = time.time()
    for rank, (uid, xp, lvl, wealth) in enumerate(top_user_rows[:10], start=1):
        uid_int = int(uid)
        username = None
        avatar_url = None

        if uid_int in web_user_map:
            u_info = web_user_map[uid_int]
            username = u_info["username"]
            if u_info["avatar"]:
                avatar_url = f"https://cdn.discordapp.com/avatars/{uid_int}/{u_info['avatar']}.png"

        if not username and uid_int in _user_rank_cache and now - _user_rank_cache[uid_int][0] < 3600:
            username, avatar_url = _user_rank_cache[uid_int][1]

        if not username:
            try:
                res = await core.discord_bot("GET", f"/users/{uid_int}")
                if res and isinstance(res, dict) and "username" in res:
                    username = res.get("global_name") or res.get("username")
                    av = res.get("avatar")
                    avatar_url = f"https://cdn.discordapp.com/avatars/{uid_int}/{av}.png" if av else None
                    _user_rank_cache[uid_int] = (now, (username, avatar_url))
            except Exception:
                pass

        if not username:
            username = f"Usuario #{str(uid_int)[-4:]}"
        if not avatar_url:
            avatar_url = f"https://cdn.discordapp.com/embed/avatars/{(uid_int >> 22) % 6}.png"

        top_users.append({
            "rank": rank,
            "user_id": str(uid_int),
            "username": username,
            "avatar": avatar_url,
            "xp": xp,
            "level": lvl,
            "wealth": wealth,
        })

    # 2. Top 10 Servidores
    await run_in_threadpool(cursor.execute, """
        SELECT guild_id, name, description, icon, member_count, bump_count, invite_url, is_public, category
        FROM server_discovery
        WHERE is_public = 1
        ORDER BY member_count DESC, bump_count DESC
        LIMIT 10
    """)
    server_rows = await run_in_threadpool(cursor.fetchall)

    top_servers = []
    seen_guilds = set()
    for s in server_rows:
        gid = str(s[0])
        seen_guilds.add(gid)
        icon_h = s[3]
        icon_url = f"https://cdn.discordapp.com/icons/{gid}/{icon_h}.png" if icon_h else None
        top_servers.append({
            "rank": len(top_servers) + 1,
            "guild_id": gid,
            "name": s[1],
            "description": s[2] or f"Comunidad activa {s[1]} con Dabot.",
            "icon": icon_url,
            "member_count": s[4] or 0,
            "bump_count": s[5] or 0,
            "invite_url": s[6],
            "category": s[8] or "General",
            "is_public": True,
        })

    if len(top_servers) < 10:
        await run_in_threadpool(cursor.execute, "SELECT guild_id, name, icon, member_count FROM cached_guilds ORDER BY member_count DESC LIMIT 20")
        for cg in await run_in_threadpool(cursor.fetchall):
            gid = str(cg[0])
            if gid in seen_guilds:
                continue
            icon_h = cg[2]
            icon_url = f"https://cdn.discordapp.com/icons/{gid}/{icon_h}.png" if icon_h else None
            top_servers.append({
                "rank": len(top_servers) + 1,
                "guild_id": gid,
                "name": cg[1] or f"Servidor {gid}",
                "description": f"Servidor con {cg[3] or 0} miembros usando Dabot.",
                "icon": icon_url,
                "member_count": cg[3] or 0,
                "bump_count": 0,
                "invite_url": None,
                "category": "Comunidad",
                "is_public": False,
            })
            if len(top_servers) >= 10:
                break

    return {
        "status": "ok",
        "top_users": top_users,
        "top_servers": top_servers,
    }


@router.get("/widget/guild/{guild_id}.svg")
def public_guild_widget_svg(guild_id: int, db: sqlite3.Connection = Depends(core.get_db)):
    """
    Widget público embebible en formato SVG vectorial nativo para foros, blogs, GitHub READMEs y webs externas.
    Muestra estado del bot, miembros y nivel de verificación de forma ultrarrápida.
    """
    cur = db.cursor()
    cur.execute("SELECT guild_id FROM verified_guilds WHERE guild_id = ?", (guild_id,))
    is_verified = bool(cur.fetchone())

    # Contar infracciones o estadísticas
    cur.execute("SELECT COUNT(*) FROM infractions WHERE guild_id = ?", (guild_id,))
    inf_count = cur.fetchone()[0]

    guild_name = "Dabot Guard"
    try:
        cur.execute("SELECT name FROM cached_guilds WHERE guild_id = ?", (guild_id,))
        r = cur.fetchone()
    except sqlite3.OperationalError:
        r = None  # el bot aún no ha creado la caché de servidores
    if r and r[0]:
        guild_name = r[0][:20]
    guild_name = _html_escape(guild_name)

    # Estado de protección
    shield_color = "#57F287" if is_verified else "#5865F2"
    badge_label = "Verificado" if is_verified else "Protegido por Dabot"

    svg_content = f"""<svg xmlns="http://www.w3.org/2000/svg" width="340" height="90" viewBox="0 0 340 90" fill="none">
    <rect width="340" height="90" rx="12" fill="#18191C"/>
    <rect x="1" y="1" width="338" height="88" rx="11" stroke="#2B2D31" stroke-width="2"/>
    <circle cx="45" cy="45" r="24" fill="#5865F2" fill-opacity="0.15"/>
    <text x="45" y="53" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif" font-size="24" text-anchor="middle">🦞</text>
    <text x="85" y="38" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif" font-size="15" font-weight="bold" fill="#FFFFFF">{guild_name}</text>
    <rect x="85" y="48" width="130" height="22" rx="11" fill="{shield_color}" fill-opacity="0.2"/>
    <text x="150" y="63" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif" font-size="11" font-weight="600" fill="{shield_color}" text-anchor="middle">🛡️ {badge_label}</text>
    <text x="240" y="63" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif" font-size="11" fill="#949BA4">Casos: {inf_count}</text>
    <circle cx="318" cy="22" r="6" fill="#57F287"/>
</svg>"""
    return Response(
        content=svg_content,
        media_type="image/svg+xml",
        headers={
            "Cache-Control": "public, max-age=60, s-maxage=60",
            "Access-Control-Allow-Origin": "*"
        }
    )


@router.get("/api/widget/guild/{guild_id}")
def api_guild_widget_json(guild_id: int, db: sqlite3.Connection = Depends(core.get_db)):
    """
    Endpoint JSON para obtener metadatos y estado del servidor y del bot para widgets externos y dashboards externos.
    """
    cur = db.cursor()
    cur.execute("SELECT guild_id FROM verified_guilds WHERE guild_id = ?", (guild_id,))
    is_verified = bool(cur.fetchone())

    cur.execute("SELECT COUNT(*) FROM infractions WHERE guild_id = ?", (guild_id,))
    inf_count = cur.fetchone()[0]

    guild_name = f"Servidor {guild_id}"
    guild_icon = None
    member_count = 0
    invite_url = None

    try:
        cur.execute("SELECT name, icon, member_count FROM cached_guilds WHERE guild_id = ?", (guild_id,))
        g_row = cur.fetchone()
    except sqlite3.OperationalError:
        g_row = None  # el bot aún no ha creado la caché de servidores
    if g_row:
        guild_name = g_row[0] or guild_name
        guild_icon = g_row[1]
        member_count = g_row[2] or 0

    cur.execute("SELECT invite_url, member_count, name FROM server_discovery WHERE guild_id = ?", (guild_id,))
    d_row = cur.fetchone()
    if d_row:
        invite_url = d_row[0]
        if not member_count and d_row[1]:
            member_count = d_row[1]
        if guild_name.startswith("Servidor ") and d_row[2]:
            guild_name = d_row[2]

    icon_url = None
    if guild_icon:
        if guild_icon.startswith("http"):
            icon_url = guild_icon
        else:
            ext = "gif" if str(guild_icon).startswith("a_") else "png"
            icon_url = f"https://cdn.discordapp.com/icons/{guild_id}/{guild_icon}.{ext}?size=128"

    payload = {
        "guild_id": guild_id,
        "name": guild_name,
        "icon_url": icon_url,
        "member_count": member_count,
        "is_verified": is_verified,
        "infractions_count": inf_count,
        "invite_url": invite_url,
        "bot_status": "online",
        "widget_url": f"https://dabot.davito.es/widget/guild/{guild_id}",
        "svg_url": f"https://dabot.davito.es/widget/guild/{guild_id}.svg"
    }

    return JSONResponse(
        content=payload,
        headers={
            "Access-Control-Allow-Origin": "*",
            "Cache-Control": "public, max-age=60, s-maxage=60"
        }
    )


@router.get("/widget/guild/{guild_id}", response_class=HTMLResponse)
def public_guild_widget_html(guild_id: int, request: Request, compact: bool = False, db: sqlite3.Connection = Depends(core.get_db)):
    """
    Widget HTML embebible mediante <iframe> para blogs, foros y webs externas.
    """
    cur = db.cursor()
    cur.execute("SELECT guild_id FROM verified_guilds WHERE guild_id = ?", (guild_id,))
    is_verified = bool(cur.fetchone())

    cur.execute("SELECT COUNT(*) FROM infractions WHERE guild_id = ?", (guild_id,))
    inf_count = cur.fetchone()[0]

    guild_name = f"Servidor {guild_id}"
    guild_icon = None
    member_count = 0
    invite_url = None

    try:
        cur.execute("SELECT name, icon, member_count FROM cached_guilds WHERE guild_id = ?", (guild_id,))
        g_row = cur.fetchone()
    except sqlite3.OperationalError:
        g_row = None  # el bot aún no ha creado la caché de servidores
    if g_row:
        guild_name = g_row[0] or guild_name
        guild_icon = g_row[1]
        member_count = g_row[2] or 0

    cur.execute("SELECT invite_url, member_count, name FROM server_discovery WHERE guild_id = ?", (guild_id,))
    d_row = cur.fetchone()
    if d_row:
        invite_url = d_row[0]
        if not member_count and d_row[1]:
            member_count = d_row[1]
        if guild_name.startswith("Servidor ") and d_row[2]:
            guild_name = d_row[2]

    guild_name = _html_escape(guild_name)
    try:
        member_count = int(member_count or 0)
    except (TypeError, ValueError):
        member_count = 0
    if invite_url and not str(invite_url).lower().startswith(("https://", "http://")):
        invite_url = None
    icon_img = """<div class="server-avatar-fallback">🦞</div>"""
    if guild_icon:
        if guild_icon.startswith("http"):
            icon_url = guild_icon
        else:
            ext = "gif" if str(guild_icon).startswith("a_") else "png"
            icon_url = f"https://cdn.discordapp.com/icons/{guild_id}/{guild_icon}.{ext}?size=128"
        icon_url = _html_escape(icon_url)
        icon_img = f"""<img src="{icon_url}" alt="Icon" class="server-avatar" data-fallback="1" />"""

    verified_badge = ""
    if is_verified:
        verified_badge = """<span class="badge badge-verified">🛡️ Verificado</span>"""
    else:
        verified_badge = """<span class="badge badge-protected">🛡️ Protegido</span>"""

    button_html = ""
    if invite_url:
        button_html = f"""<a href="{_html_escape(invite_url)}" target="_blank" rel="noopener" class="btn btn-join">Unirse al servidor</a>"""
    else:
        from utils.helpers import invite_url as get_invite_url
        cid = os.environ.get("DISCORD_CLIENT_ID", "1314952085732331520")
        b_url = get_invite_url(cid)
        button_html = f"""<a href="{b_url}" target="_blank" rel="noopener" class="btn btn-invite">Añadir Dabot</a>"""

    html_doc = f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{guild_name} · Dabot Widget</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      background: transparent;
      color: #F2F3F5;
      display: flex;
      align-items: center;
      justify-content: center;
      min-height: 100vh;
      overflow: hidden;
      padding: 6px;
    }}
    .widget-card {{
      background: #18191C;
      border: 1px solid #2B2D31;
      border-radius: 14px;
      padding: 16px 18px;
      width: 100%;
      max-width: 360px;
      box-shadow: 0 4px 18px rgba(0, 0, 0, 0.4);
      display: flex;
      flex-direction: column;
      gap: 12px;
      position: relative;
    }}
    .widget-header {{
      display: flex;
      align-items: center;
      gap: 12px;
    }}
    .server-avatar, .server-avatar-fallback {{
      width: 48px;
      height: 48px;
      border-radius: 14px;
      object-fit: cover;
      flex-shrink: 0;
      background: #2B2D31;
    }}
    .server-avatar-fallback {{
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 24px;
    }}
    .server-info {{
      flex: 1;
      min-width: 0;
    }}
    .server-name {{
      font-size: 15px;
      font-weight: 700;
      color: #FFFFFF;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}
    .server-meta {{
      display: flex;
      align-items: center;
      gap: 8px;
      margin-top: 4px;
    }}
    .badge {{
      font-size: 11px;
      font-weight: 600;
      padding: 2px 7px;
      border-radius: 8px;
      display: inline-flex;
      align-items: center;
      gap: 4px;
    }}
    .badge-verified {{
      background: rgba(87, 242, 135, 0.15);
      color: #57F287;
    }}
    .badge-protected {{
      background: rgba(88, 101, 242, 0.15);
      color: #5865F2;
    }}
    .widget-stats {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      background: #111214;
      border-radius: 10px;
      padding: 8px 12px;
      font-size: 12px;
      color: #949BA4;
    }}
    .stat-item {{
      display: flex;
      align-items: center;
      gap: 5px;
    }}
    .stat-value {{
      font-weight: 600;
      color: #F2F3F5;
    }}
    .status-dot {{
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: #57F287;
      box-shadow: 0 0 6px rgba(87, 242, 135, 0.6);
      display: inline-block;
    }}
    .widget-footer {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }}
    .powered-by {{
      font-size: 11px;
      color: #80848E;
      display: flex;
      align-items: center;
      gap: 4px;
      text-decoration: none;
    }}
    .powered-by:hover {{
      color: #FFFFFF;
    }}
    .btn {{
      padding: 6px 14px;
      border-radius: 8px;
      font-size: 12px;
      font-weight: 600;
      text-decoration: none;
      transition: background 0.2s;
      white-space: nowrap;
    }}
    .btn-join {{
      background: #248046;
      color: #FFFFFF;
    }}
    .btn-join:hover {{
      background: #1A6334;
    }}
    .btn-invite {{
      background: #5865F2;
      color: #FFFFFF;
    }}
    .btn-invite:hover {{
      background: #4752C4;
    }}
  </style>
</head>
<body>
  <div class="widget-card">
    <div class="widget-header">
      {icon_img}
      <div class="server-info">
        <div class="server-name" title="{guild_name}">{guild_name}</div>
        <div class="server-meta">
          {verified_badge}
        </div>
      </div>
    </div>
    <div class="widget-stats">
      <div class="stat-item">
        <span class="status-dot"></span>
        <span>Dabot Online</span>
      </div>
      <div class="stat-item">
        <span>👥</span>
        <span class="stat-value">{member_count}</span> miembros
      </div>
      <div class="stat-item">
        <span>🛡️</span>
        <span class="stat-value">{inf_count}</span> casos
      </div>
    </div>
    <div class="widget-footer">
      <a href="https://dabot.davito.es" target="_blank" rel="noopener" class="powered-by">
        🦞 Dabot Guard
      </a>
      {button_html}
    </div>
  </div>
</body>
</html>"""

    # Fallback del icono sin onerror inline (la CSP no permite handlers on*=).
    fallback_js = (
        '<script>document.querySelectorAll("img[data-fallback]").forEach(function(i){'
        'function f(){var d=document.createElement("div");d.className="server-avatar-fallback";'
        'd.textContent="\U0001F99E";i.replaceWith(d);}'
        'if(i.complete&&!i.naturalWidth){f();}else{i.addEventListener("error",f);}});</script>'
    )
    html_doc = html_doc.replace("</body>", core._with_nonce(fallback_js, request) + "</body>", 1)
    response = HTMLResponse(content=html_doc)
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Content-Security-Policy"] = "frame-ancestors *"
    response.headers["Cache-Control"] = "public, max-age=60, s-maxage=60"
    if "X-Frame-Options" in response.headers:
        del response.headers["X-Frame-Options"]
    return response
