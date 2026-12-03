"""Backups de estructura y mensajes de servidores y plantillas de servidor.

Movido desde dashboard_server.py. Lo que sigue en el núcleo se usa como core.NOMBRE
(se resuelve en cada llamada, así que los monkeypatch de los tests siguen valiendo).
"""
import aiohttp
import asyncio
import datetime
import json
import os
import sqlite3
from fastapi import BackgroundTasks, Depends, HTTPException
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool
from utils.helpers import DASHBOARD_URL
from fastapi import APIRouter

import dashboard_server as core
from webapp.models import (
    TemplateApplyPayload,
)

router = APIRouter()

def _write_json_file(path: str, data) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def _write_bytes_file(path: str, data: bytes) -> None:
    with open(path, "wb") as f:
        f.write(data)


async def restore_guild_backup_task(guild_id: int, backup_data: dict):
    headers = {'Authorization': f'Bot {core.DISCORD_TOKEN}'}
    async with aiohttp.ClientSession(timeout=core._DISCORD_TIMEOUT) as session:
        # 1. Fetch current channels and roles to map what to delete later
        async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}/channels", headers=headers) as res:
            old_channels = await res.json() if res.status == 200 else []
            
        async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}/roles", headers=headers) as res:
            old_roles = await res.json() if res.status == 200 else []
            
        # 2. Recreate Roles (except @everyone and managed)
        role_map = {} # {old_id: new_id}
        backup_roles = backup_data.get("roles", [])
        for r in backup_roles:
            payload = {
                "name": r["name"],
                "permissions": r["permissions"],
                "color": r["color"],
                "hoist": r["hoist"],
                "mentionable": r["mentionable"]
            }
            async with session.post(f"https://discord.com/api/v10/guilds/{guild_id}/roles", headers=headers, json=payload) as res:
                if res.status in (200, 201):
                    new_role = await res.json()
                    role_map[r["id"]] = new_role["id"]
            await asyncio.sleep(0.5)
            
        # 3. Recreate Categories (type = 4)
        category_map = {} # {old_id: new_id}
        backup_channels = backup_data.get("channels", [])
        categories = [c for c in backup_channels if c["type"] == 4]
        for cat in categories:
            payload = {
                "name": cat["name"],
                "type": 4,
                "position": cat.get("position", 0)
            }
            async with session.post(f"https://discord.com/api/v10/guilds/{guild_id}/channels", headers=headers, json=payload) as res:
                if res.status in (200, 201):
                    new_cat = await res.json()
                    category_map[cat["id"]] = new_cat["id"]
            await asyncio.sleep(0.5)
            
        # 4. Recreate Text and Voice Channels (type = 0, 2)
        non_categories = [c for c in backup_channels if c["type"] != 4]
        non_categories.sort(key=lambda x: x.get("position", 0))
        
        created_channel_ids = []
        for ch in non_categories:
            parent_id = category_map.get(ch.get("parent_id")) if ch.get("parent_id") else None
            
            # Map permission overwrites
            overwrites = []
            for ow in ch.get("permission_overwrites", []):
                mapped_id = role_map.get(ow["id"]) if ow["type"] == 0 else ow["id"]
                if mapped_id or ow["id"] == str(guild_id):
                    ow_id = mapped_id if ow["id"] != str(guild_id) else str(guild_id)
                    overwrites.append({
                        "id": ow_id,
                        "type": ow["type"],
                        "allow": ow["allow"],
                        "deny": ow["deny"]
                    })
                    
            payload = {
                "name": ch["name"],
                "type": ch["type"],
                "topic": ch.get("topic", ""),
                "position": ch.get("position", 0),
                "parent_id": parent_id,
                "permission_overwrites": overwrites
            }
            async with session.post(f"https://discord.com/api/v10/guilds/{guild_id}/channels", headers=headers, json=payload) as res:
                if res.status in (200, 201):
                    new_ch = await res.json()
                    created_channel_ids.append(new_ch["id"])
            await asyncio.sleep(0.5)
            
        # 5. Delete old channels that were not newly created
        for old_ch in old_channels:
            if old_ch["id"] not in created_channel_ids:
                async with session.delete(f"https://discord.com/api/v10/channels/{old_ch['id']}", headers=headers) as res:
                    pass
                await asyncio.sleep(0.5)


BACKUP_ROOT = os.path.join(os.path.dirname(os.path.abspath(core.DB_PATH)), "backups")


@router.get("/api/guilds/{guild_id}/backup")
async def get_guild_backup_info(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"]:
        raise HTTPException(status_code=403, detail="No autorizado.")

    def _read_backup_info():
        cursor = db.execute(
            "SELECT id, created_at, status, kind, backup_data FROM server_backups WHERE guild_id = ? ORDER BY id DESC LIMIT 8",
            (guild_id,),
        )
        rows = cursor.fetchall()
        is_premium = core._is_premium_guild(db, guild_id, user["user_id"])
        return rows, is_premium

    rows, is_premium = await run_in_threadpool(_read_backup_info)
    items = []
    for r in rows:
        stats = {}
        try:
            stats = json.loads(r[4] or "{}")
            if isinstance(stats, dict) and "stats" in stats:
                stats = stats["stats"]
        except Exception:
            stats = {}
        items.append({
            "id": r[0],
            "created_at": r[1],
            "status": r[2] or "ready",
            "kind": r[3] or "structure",
            "stats": stats if isinstance(stats, dict) else {},
        })
    latest = items[0] if items else None
    return {
        "is_premium": is_premium,
        "has_backup": bool(items),
        "created_at": latest["created_at"] if latest else None,
        "status": latest["status"] if latest else None,
        "kind": latest["kind"] if latest else None,
        "backups": items,
    }


async def _run_full_backup(backup_id: int, guild_id: int, message_limit: int):
    folder = os.path.join(BACKUP_ROOT, str(guild_id), str(backup_id))
    os.makedirs(os.path.join(folder, "files"), exist_ok=True)
    os.makedirs(os.path.join(folder, "messages"), exist_ok=True)
    headers = {"Authorization": f"Bot {core.DISCORD_TOKEN}"}
    stats = {"channels": 0, "roles": 0, "messages": 0, "files": 0, "error": None}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as session:
            async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}", headers=headers) as res:
                guild = await res.json() if res.status == 200 else {}
            async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}/channels", headers=headers) as res:
                channels = await res.json() if res.status == 200 else []
            async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}/roles", headers=headers) as res:
                roles = await res.json() if res.status == 200 else []
            stats["channels"] = len(channels) if isinstance(channels, list) else 0
            stats["roles"] = len(roles) if isinstance(roles, list) else 0
            structure = {
                "guild": {"id": str(guild_id), "name": guild.get("name"), "icon": guild.get("icon")},
                "roles": roles if isinstance(roles, list) else [],
                "channels": channels if isinstance(channels, list) else [],
            }
            await asyncio.to_thread(_write_json_file, os.path.join(folder, "structure.json"), structure)
            text_types = {0, 5, 15}
            for ch in structure["channels"]:
                if ch.get("type") not in text_types:
                    continue
                collected = []
                before = None
                remaining = message_limit
                while remaining > 0:
                    batch = min(100, remaining)
                    url = f"https://discord.com/api/v10/channels/{ch['id']}/messages?limit={batch}"
                    if before:
                        url += f"&before={before}"
                    async with session.get(url, headers=headers) as res:
                        if res.status != 200:
                            break
                        msgs = await res.json()
                    if not msgs:
                        break
                    for m in msgs:
                        collected.append({
                            "id": m.get("id"),
                            "author": {
                                "id": (m.get("author") or {}).get("id"),
                                "username": (m.get("author") or {}).get("username"),
                            },
                            "content": m.get("content"),
                            "timestamp": m.get("timestamp"),
                            "attachments": [
                                {"id": a.get("id"), "filename": a.get("filename"), "url": a.get("url"), "size": a.get("size")}
                                for a in (m.get("attachments") or [])
                            ],
                            "embeds": m.get("embeds") or [],
                        })
                        for a in m.get("attachments") or []:
                            size = int(a.get("size") or 0)
                            if size > 8 * 1024 * 1024:
                                continue
                            url_a = a.get("url") or a.get("proxy_url")
                            if not url_a:
                                continue
                            try:
                                async with session.get(url_a) as ar:
                                    if ar.status == 200:
                                        data = await ar.read()
                                        fname = f"{m.get('id')}_{a.get('filename') or 'file'}"
                                        fname = "".join(c if c.isalnum() or c in "._-" else "_" for c in fname)[:120]
                                        await asyncio.to_thread(_write_bytes_file, os.path.join(folder, "files", fname), data)
                                        stats["files"] += 1
                            except Exception:
                                pass
                    remaining -= len(msgs)
                    before = msgs[-1]["id"]
                    if len(msgs) < batch:
                        break
                    await asyncio.sleep(0.35)
                stats["messages"] += len(collected)
                await asyncio.to_thread(
                    _write_json_file,
                    os.path.join(folder, "messages", f"{ch['id']}.json"),
                    {"channel": ch["id"], "name": ch.get("name"), "messages": collected},
                )
        payload = {"folder": folder, "stats": stats, "roles": structure["roles"], "channels": structure["channels"]}

        def _mark_ready():
            conn = sqlite3.connect(core.DB_PATH, timeout=10)
            try:
                conn.execute(
                    "UPDATE server_backups SET backup_data = ?, status = 'ready', kind = 'full' WHERE id = ?",
                    (json.dumps(payload), backup_id),
                )
                conn.commit()
            finally:
                conn.close()

        await asyncio.to_thread(_mark_ready)
        core.logger.info("full backup %s guild %s done %s", backup_id, guild_id, stats)
    except Exception as e:
        core.logger.error("full backup failed: %s", e)
        err_msg = str(e)

        def _mark_error(msg=err_msg):
            conn = sqlite3.connect(core.DB_PATH, timeout=10)
            try:
                conn.execute(
                    "UPDATE server_backups SET status = 'error', backup_data = ? WHERE id = ?",
                    (json.dumps({"stats": stats, "error": msg}), backup_id),
                )
                conn.commit()
            finally:
                conn.close()

        try:
            await asyncio.to_thread(_mark_error)
        except Exception:
            pass


@router.post("/api/guilds/{guild_id}/backup/create")
async def create_guild_backup(guild_id: int, background_tasks: BackgroundTasks, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"]:
        raise HTTPException(status_code=403, detail="No autorizado.")
    is_premium = await run_in_threadpool(core._is_premium_guild, db, guild_id, user["user_id"])
    if not is_premium:
        raise HTTPException(status_code=403, detail="La copia de seguridad completa es Premium.")
    now = datetime.datetime.now().isoformat()

    def _create_backup_record():
        cursor = db.execute(
            "INSERT INTO server_backups (guild_id, backup_data, created_by, created_at, status, kind) VALUES (?, ?, ?, ?, 'running', 'full')",
            (guild_id, json.dumps({"stats": {"note": "en curso"}}), int(user["user_id"]), now),
        )
        db.commit()
        return cursor.lastrowid

    backup_id = await run_in_threadpool(_create_backup_record)
    limit = 400 if is_premium else 50
    background_tasks.add_task(_run_full_backup, backup_id, guild_id, limit)
    return {"status": "running", "id": backup_id, "created_at": now, "message": "Copia completa en segundo plano (canales, roles, mensajes y archivos)."}


@router.get("/api/guilds/{guild_id}/backup/{backup_id}/download")
async def download_guild_backup_zip(guild_id: int, backup_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"]:
        raise HTTPException(status_code=403, detail="No autorizado.")
    folder = os.path.join(BACKUP_ROOT, str(guild_id), str(backup_id))
    if not os.path.isdir(folder):
        raise HTTPException(status_code=404, detail="No hay archivos de esta copia.")
    zip_path = os.path.join(BACKUP_ROOT, str(guild_id), f"{backup_id}.zip")
    import zipfile
    def _write_zip():
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for root, _, files in os.walk(folder):
                for name in files:
                    full = os.path.join(root, name)
                    zf.write(full, os.path.relpath(full, folder))

    await run_in_threadpool(_write_zip)
    return FileResponse(zip_path, filename=f"dabot-backup-{guild_id}-{backup_id}.zip")


async def _discord_try(method: str, path: str, json_body=None, retries: int = 3):
    last = None
    for attempt in range(max(1, retries)):
        try:
            return True, await core.discord_bot(method, path, json_body)
        except HTTPException as e:
            last = e
            detail = str(e.detail or "")
            if "429" in detail and attempt < retries - 1:
                await asyncio.sleep(1.2 * (attempt + 1))
                continue
            core.logger.warning("discord %s %s failed: %s", method, path, detail[:240])
            return False, None
        except Exception as e:
            last = e
            core.logger.warning("discord %s %s error: %s", method, path, e)
            if attempt < retries - 1:
                await asyncio.sleep(0.6)
                continue
            return False, None
    return False, last


async def _wipe_guild_discord(guild_id: int) -> dict:
    """Delete every channel and deletable role. Creates a staging channel first so Discord is never empty."""
    staging = None
    ok, created = await _discord_try("POST", f"/guilds/{guild_id}/channels", {"name": "dabot-rebuild", "type": 0})
    if ok and created:
        staging = str(created.get("id") or "")
    if staging:
        g = None
        ok_g, g = await _discord_try("GET", f"/guilds/{guild_id}")
        if ok_g and g:
            patch = {"system_channel_id": staging}
            if g.get("rules_channel_id"):
                patch["rules_channel_id"] = staging
            if g.get("public_updates_channel_id"):
                patch["public_updates_channel_id"] = staging
            await _discord_try("PATCH", f"/guilds/{guild_id}", patch)
    ok, channels = await _discord_try("GET", f"/guilds/{guild_id}/channels")
    channels = channels if ok and isinstance(channels, list) else []
    deleted_ch = 0
    # Children first (not categories), then categories. Never delete the staging channel until the caller says so.
    ordered = [c for c in channels if int(c.get("type") or 0) != 4] + [c for c in channels if int(c.get("type") or 0) == 4]
    for ch in ordered:
        cid = str(ch.get("id") or "")
        if not cid or cid == staging:
            continue
        ok, _ = await _discord_try("DELETE", f"/channels/{cid}", retries=4)
        if ok:
            deleted_ch += 1
        await asyncio.sleep(0.28)
    ok, roles = await _discord_try("GET", f"/guilds/{guild_id}/roles")
    roles = roles if ok and isinstance(roles, list) else []
    deleted_roles = 0
    for role in sorted(roles, key=lambda r: int(r.get("position") or 0), reverse=True):
        rid = str(role.get("id") or "")
        if not rid or rid == str(guild_id) or role.get("managed"):
            continue
        ok, _ = await _discord_try("DELETE", f"/guilds/{guild_id}/roles/{rid}", retries=3)
        if ok:
            deleted_roles += 1
        await asyncio.sleep(0.28)
    core.logger.info("wipe guild %s: channels=%s roles=%s staging=%s", guild_id, deleted_ch, deleted_roles, staging)
    return {"channels": deleted_ch, "roles": deleted_roles, "staging": staging}


@router.get("/api/templates")
def api_list_templates(lang: str = "es"):
    from utils.server_templates import list_templates
    return {"templates": list_templates(lang), "lang": "en" if str(lang).lower().startswith("en") else "es"}


@router.post("/api/guilds/{guild_id}/templates/apply")
async def api_apply_template(guild_id: int, payload: TemplateApplyPayload, background_tasks: BackgroundTasks, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"]:
        raise HTTPException(status_code=403, detail="Forbidden")
    from utils.server_templates import resolve_template
    tid = str(payload.template_id or "").strip().lower()
    tpl = resolve_template(tid, payload.lang or "es")
    if not tpl:
        raise HTTPException(status_code=404, detail="Plantilla desconocida")
    wipe = payload.wipe is not False
    background_tasks.add_task(_apply_template_rest, guild_id, tpl, wipe)
    msg = (
        f"Reconstruyendo el servidor con **{tpl['name']}**: se borran canales y roles actuales y se monta la plantilla (logs, verify, tickets)."
        if wipe else
        f"Aplicando plantilla {tpl['name']} sin borrar lo existente."
    )
    return {"status": "running", "message": msg}


async def _apply_template_rest(guild_id: int, tpl: dict, wipe: bool = True):
    from utils.server_templates import save_template_config
    headers = {"Authorization": f"Bot {core.DISCORD_TOKEN}", "Content-Type": "application/json"}
    VIEW, SEND, HISTORY = 1 << 10, 1 << 11, 1 << 16
    MANAGE_CHANNELS = 1 << 4
    TTS, MANAGE_MSG, EMBED, ATTACH = 1 << 12, 1 << 13, 1 << 14, 1 << 15
    REACT = 1 << 6
    USE_APPS = 1 << 31
    PUB_THREAD, PRIV_THREAD, SEND_THREAD = 1 << 35, 1 << 36, 1 << 38
    READ_ONLY_DENY = SEND | PUB_THREAD | PRIV_THREAD | SEND_THREAD | ATTACH | EMBED | USE_APPS
    READ_ONLY_ALLOW = VIEW | HISTORY | REACT
    TALK_ALLOW = VIEW | SEND | HISTORY | EMBED | ATTACH | REACT | USE_APPS
    STAFF_ALLOW = TALK_ALLOW | MANAGE_MSG | PUB_THREAD | SEND_THREAD
    BOT_ALLOW = TALK_ALLOW | MANAGE_CHANNELS | MANAGE_MSG | PUB_THREAD | PRIV_THREAD | SEND_THREAD
    bot_id = str(core.DISCORD_CLIENT_ID or "1413169797759238244")
    slots = {}
    staff_ids = []
    staff_names = []
    verified_id = unverified_id = None
    staging_id = None
    if wipe:
        try:
            wiped = await _wipe_guild_discord(guild_id)
            staging_id = wiped.get("staging")
            core.logger.info("template wipe %s -> %s", guild_id, wiped)
        except Exception as e:
            core.logger.warning("template wipe failed %s: %s", guild_id, e)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=600)) as session:
        async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}/roles", headers=headers) as res:
            existing_roles = await res.json() if res.status == 200 else []
        names = {r.get("name"): r for r in existing_roles if isinstance(r, dict)}
        for spec in tpl["roles"]:
            role = names.get(spec["name"])
            if not role:
                perms_val = str(spec.get("permissions") or "0")
                async with session.post(
                    f"https://discord.com/api/v10/guilds/{guild_id}/roles",
                    headers=headers,
                    json={"name": spec["name"], "color": spec.get("color") or 0, "hoist": spec.get("hoist") or False, "permissions": perms_val},
                ) as res:
                    if res.status in (200, 201):
                        role = await res.json()
                        names[spec["name"]] = role
                    elif res.status == 403 and perms_val != "0":
                        async with session.post(
                            f"https://discord.com/api/v10/guilds/{guild_id}/roles",
                            headers=headers,
                            json={"name": spec["name"], "color": spec.get("color") or 0, "hoist": spec.get("hoist") or False, "permissions": "0"},
                        ) as fb_res:
                            if fb_res.status in (200, 201):
                                role = await fb_res.json()
                                names[spec["name"]] = role
                await asyncio.sleep(0.45)
            if not role:
                continue
            tags = spec.get("tags") or []
            if "staff" in tags:
                staff_ids.append(str(role["id"]))
                staff_names.append(spec["name"])
            if "verified" in tags:
                verified_id = str(role["id"])
                slots["role.verified"] = int(role["id"])
            if "unverified" in tags:
                unverified_id = str(role["id"])
                slots["role.unverified"] = int(role["id"])

        def cat_overwrites(access: str, slot: str | None = None):
            everyone = str(guild_id)
            ow = []
            if access == "staff":
                ow = [{"id": everyone, "type": 0, "allow": "0", "deny": str(VIEW)}]
            elif access == "info":
                ow = [{"id": everyone, "type": 0, "allow": str(READ_ONLY_ALLOW), "deny": str(READ_ONLY_DENY)}]
                if verified_id:
                    ow.append({"id": verified_id, "type": 0, "allow": str(READ_ONLY_ALLOW), "deny": str(READ_ONLY_DENY)})
                if unverified_id:
                    ow.append({"id": unverified_id, "type": 0, "allow": str(READ_ONLY_ALLOW), "deny": str(READ_ONLY_DENY)})
            elif access == "verify":
                ow = [{"id": everyone, "type": 0, "allow": str(READ_ONLY_ALLOW), "deny": str(READ_ONLY_DENY)}]
                if unverified_id:
                    ow.append({"id": unverified_id, "type": 0, "allow": str(TALK_ALLOW), "deny": "0"})
            elif access == "tickets":
                ow = [{"id": everyone, "type": 0, "allow": str(READ_ONLY_ALLOW), "deny": str(READ_ONLY_DENY)}]
                if verified_id:
                    ow.append({"id": verified_id, "type": 0, "allow": str(READ_ONLY_ALLOW), "deny": str(READ_ONLY_DENY)})
                if unverified_id:
                    ow.append({"id": unverified_id, "type": 0, "allow": str(READ_ONLY_ALLOW), "deny": str(READ_ONLY_DENY)})
            else:
                ow = [{"id": everyone, "type": 0, "allow": "0", "deny": str(VIEW)}]
                if verified_id:
                    ow.append({"id": verified_id, "type": 0, "allow": str(TALK_ALLOW), "deny": "0"})
            if slot == "commands":
                ow = [{"id": everyone, "type": 0, "allow": str(TALK_ALLOW), "deny": "0"}]
                if verified_id:
                    ow.append({"id": verified_id, "type": 0, "allow": str(TALK_ALLOW), "deny": "0"})
            elif slot == "autorole":
                ow = [{"id": everyone, "type": 0, "allow": str(READ_ONLY_ALLOW), "deny": str(READ_ONLY_DENY)}]
                if verified_id:
                    ow.append({"id": verified_id, "type": 0, "allow": str(READ_ONLY_ALLOW), "deny": str(READ_ONLY_DENY)})
            elif slot in ("rules", "announcements", "welcome", "levels"):
                ow = [{"id": everyone, "type": 0, "allow": str(READ_ONLY_ALLOW), "deny": str(READ_ONLY_DENY)}]
                if verified_id:
                    ow.append({"id": verified_id, "type": 0, "allow": str(READ_ONLY_ALLOW), "deny": str(READ_ONLY_DENY)})
                if unverified_id:
                    ow.append({"id": unverified_id, "type": 0, "allow": str(READ_ONLY_ALLOW), "deny": str(READ_ONLY_DENY)})
            for sid in staff_ids:
                ow.append({"id": sid, "type": 0, "allow": str(STAFF_ALLOW), "deny": "0"})
            if bot_id:
                ow.append({"id": bot_id, "type": 1, "allow": str(BOT_ALLOW), "deny": "0"})
            return ow

        async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}/channels", headers=headers) as res:
            existing_ch = await res.json() if res.status == 200 else []
        existing_names = {c.get("name") for c in existing_ch if isinstance(c, dict)}
        for cat in tpl["categories"]:
            access = cat.get("access") or ("staff" if cat.get("staff_only") else "verified")
            parent_id = None
            for c in existing_ch:
                if c.get("type") == 4 and c.get("name") == cat["name"]:
                    parent_id = c["id"]
                    break
            if not parent_id:
                payload = {"name": cat["name"], "type": 4, "permission_overwrites": cat_overwrites(access)}
                async with session.post(f"https://discord.com/api/v10/guilds/{guild_id}/channels", headers=headers, json=payload) as res:
                    if res.status in (200, 201):
                        created = await res.json()
                        parent_id = created.get("id")
                        existing_ch.append(created)
                await asyncio.sleep(0.45)
            for ch in cat["channels"]:
                slug = ch["name"].lower().replace(" ", "-")
                if slug in existing_names or ch["name"] in existing_names:
                    # still map slot if we can
                    for c in existing_ch:
                        if c.get("name") in (slug, ch["name"]) and ch.get("slot") and c.get("id"):
                            slots[ch["slot"]] = int(c["id"])
                    continue
                body = {
                    "name": ch["name"],
                    "type": ch.get("type") or 0,
                    "parent_id": parent_id,
                    "topic": (ch.get("topic") or "")[:1024],
                    "permission_overwrites": cat_overwrites(access, ch.get("slot")),
                }
                async with session.post(f"https://discord.com/api/v10/guilds/{guild_id}/channels", headers=headers, json=body) as res:
                    if res.status in (200, 201):
                        created = await res.json()
                        existing_names.add(slug)
                        existing_ch.append(created)
                        if ch.get("slot") and created.get("id"):
                            slots[ch["slot"]] = int(created["id"])
                    else:
                        err_text = await res.text()
                        core.logger.warning("channel create %s (%s) failed status=%s: %s", ch["name"], guild_id, res.status, err_text[:200])
                await asyncio.sleep(0.45)
        try:
            save_template_config(guild_id, slots, tpl, staff_names)
        except Exception as e:
            core.logger.warning("template config: %s", e)
        lang = tpl.get("lang") or "es"
        url = f"{DASHBOARD_URL}/verify/{guild_id}"
        posts = []
        from utils.template_posts import (
            announcements_payload,
            catalog_payloads,
            commands_payload,
            economy_payload,
            howto_buy_payload,
            levels_payload,
            rules_payloads,
            verify_payload,
            welcome_payload,
        )
        if slots.get("rules"):
            for emb in rules_payloads(tpl, lang, slots):
                posts.append((slots["rules"], {"embeds": [emb]}))
        if slots.get("verify"):
            posts.append((slots["verify"], {
                "embeds": [verify_payload(tpl, lang, slots, guild_id)],
                "components": [{"type": 1, "components": [{"type": 2, "style": 5, "label": "dabot.davito.es/verify", "url": url}]}],
            }))
        if slots.get("tickets"):
            log_url = f"{DASHBOARD_URL}/dashboard?guild={guild_id}"
            log_mention = f"<#{slots['logs.tickets']}>" if slots.get("logs.tickets") else "dabot.davito.es"
            extra = f"Cada ticket se registra en {log_mention} con **nombre + enlace web**.\n{log_url}"
            from cogs.tickets import ticket_panel_payloads
            tickets_cfg = {
                "categories": tpl.get("ticket_categories") or None,
                "panel": tpl.get("ticket_panel") or {},
            }
            posts.append((slots["tickets"], {
                "embeds": ticket_panel_payloads(tickets_cfg, extra=extra)[:10],
                "components": core._ticket_panel_components(tickets_cfg),
            }))
        if slots.get("logs.tickets"):
            log_url = f"{DASHBOARD_URL}/dashboard?guild={guild_id}"
            posts.append((slots["logs.tickets"], {
                "embeds": [{
                    "title": "🎫 Logs de tickets",
                    "description": (
                        "Aquí se publica **cada ticket** al abrirse y al cerrarse:\n"
                        "• Nombre del canal (`ticket-pedidos-…`)\n"
                        "• Tipo, usuario y canal\n"
                        f"• Enlace directo: {log_url}"
                    ),
                    "color": 0x00FF88,
                    "footer": {"text": "Dabot · dabot.davito.es"},
                }],
            }))
        if slots.get("logs.verification"):
            log_url = f"{DASHBOARD_URL}/dashboard?guild={guild_id}"
            posts.append((slots["logs.verification"], {
                "embeds": [{
                    "title": "🛡️ Logs de verificación",
                    "description": (
                        "Aquí se publica **cada verificación** de este servidor:\n"
                        "• Usuario, método y estado\n"
                        "• Riesgo de multicuenta\n"
                        "• Códigos de red `ip:` (exacta) y `net:` (misma subred). Nunca la IP en claro.\n"
                        f"• Listado: {log_url}"
                    ),
                    "color": 0x00FF88,
                    "footer": {"text": "Dabot · dabot.davito.es"},
                }],
            }))
        if slots.get("commands"):
            posts.append((slots["commands"], {"embeds": [commands_payload(tpl, lang, slots)]}))
        if slots.get("welcome"):
            posts.append((slots["welcome"], {"embeds": [welcome_payload(tpl, lang, slots)]}))
        if slots.get("levels"):
            posts.append((slots["levels"], {"embeds": [levels_payload(tpl, lang, slots)]}))
        if slots.get("announcements"):
            posts.append((slots["announcements"], {"embeds": [announcements_payload(tpl, lang, slots)]}))
        for slot, kind in (("economy", "main"), ("economy.top", "top"), ("economy.shop", "shop")):
            if slots.get(slot):
                posts.append((slots[slot], {"embeds": [economy_payload(tpl, lang, slots, kind)]}))
        if slots.get("catalog"):
            posts.append((slots["catalog"], {"embeds": catalog_payloads(tpl, lang, slots)[:10]}))
        if slots.get("howto"):
            posts.append((slots["howto"], {"embeds": [howto_buy_payload(tpl, lang, slots)]}))
        info_channel_ids = {int(slots[key]) for key in ("rules", "announcements", "welcome", "commands", "levels", "autorole") if slots.get(key)}
        for cid, body in posts:
            try:
                async with session.post(f"https://discord.com/api/v10/channels/{cid}/messages", headers=headers, json=body) as res:
                    if res.status not in (200, 201):
                        core.logger.warning("template post %s -> %s", cid, res.status)
                    elif int(cid) not in info_channel_ids:
                        posted = await res.json()
                        message_id = posted.get("id")
                        if message_id:
                            async with session.put(
                                f"https://discord.com/api/v10/channels/{cid}/pins/{message_id}",
                                headers=headers,
                            ) as pin_res:
                                if pin_res.status not in (200, 204):
                                    core.logger.warning("template pin %s/%s -> %s", cid, message_id, pin_res.status)
            except Exception as e:
                core.logger.warning("template post failed: %s", e)
        if staging_id:
            try:
                async with session.delete(f"https://discord.com/api/v10/channels/{staging_id}", headers=headers) as res:
                    if res.status not in (200, 204):
                        core.logger.warning("staging delete %s -> %s", staging_id, res.status)
            except Exception as e:
                core.logger.warning("staging delete failed: %s", e)
    core.logger.info("template %s applied to %s slots=%s", tpl["id"], guild_id, list(slots))


@router.post("/api/guilds/{guild_id}/backup/restore")
async def restore_guild_backup(guild_id: int, background_tasks: BackgroundTasks, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"]:
        raise HTTPException(status_code=403, detail="No autorizado.")
        
    def _read_latest_backup():
        cursor = db.cursor()
        cursor.execute("SELECT 1 FROM premium_guilds WHERE guild_id = ?", (guild_id,))
        is_premium = cursor.fetchone() is not None
        cursor.execute("SELECT backup_data, status FROM server_backups WHERE guild_id = ? ORDER BY id DESC LIMIT 1", (guild_id,))
        return is_premium, cursor.fetchone()

    is_premium, row = await run_in_threadpool(_read_latest_backup)
    if not is_premium and user["user_id"] != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="La copia de seguridad es una función Premium.")
    if not row:
        raise HTTPException(status_code=404, detail="No hay copias de seguridad creadas para este servidor.")
    if (row[1] or "") == "running":
        raise HTTPException(status_code=400, detail="La copia todavía se está generando.")
    backup_data = json.loads(row[0] or "{}")
    if "roles" not in backup_data and os.path.isdir(backup_data.get("folder") or ""):
        struct_path = os.path.join(backup_data["folder"], "structure.json")
        if os.path.isfile(struct_path):
            def _load_struct():
                with open(struct_path, encoding="utf-8") as f:
                    return json.load(f)

            struct_json = await asyncio.to_thread(_load_struct)
            backup_data = {**backup_data, **struct_json}
    background_tasks.add_task(restore_guild_backup_task, guild_id, backup_data)
    
    return {"status": "success", "message": "Restauración iniciada en segundo plano."}
