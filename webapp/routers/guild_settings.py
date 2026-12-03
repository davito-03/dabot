"""Configuración del bot por servidor y permisos del staff en la dashboard.

Movido desde dashboard_server.py. Lo que sigue en el núcleo se usa como core.NOMBRE
(se resuelve en cada llamada, así que los monkeypatch de los tests siguen valiendo).
"""
import asyncio
import datetime
import json
import sqlite3
from fastapi import Depends, HTTPException, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from utils import alt_intel, premium as premium_lib
from utils.config import DEFAULT_CONFIG
from fastapi import APIRouter

import dashboard_server as core
from webapp.models import (
    CanvasCardConfig,
    RolePermissionsPayload,
)

router = APIRouter()


async def _db_call(func, *args, **kwargs):
    return await run_in_threadpool(func, *args, **kwargs)

def _as_bool(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "si", "sí")
    return bool(value)


@router.get("/api/guilds/{guild_id}/permissions")
async def get_guild_permissions(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    return perm_data


@router.get("/api/guilds/{guild_id}/staff-permissions")
async def get_staff_permissions(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"]:
        raise HTTPException(status_code=403, detail="Only administrators can manage roles permissions.")
    cursor = await _db_call(db.cursor)
    await _db_call(cursor.execute, "SELECT role_id, permissions, scope_type, scoped_channels FROM staff_permissions WHERE guild_id = ?", (guild_id,))
    rows = await _db_call(cursor.fetchall)
    return [
        {
            "role_id": str(r[0]),
            "permissions": json.loads(r[1]),
            "scope_type": r[2],
            "scoped_channels": json.loads(r[3]) if r[3] else []
        }
        for r in rows
    ]


@router.post("/api/guilds/{guild_id}/staff-permissions")
async def update_role_permissions(guild_id: int, payload: RolePermissionsPayload, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"]:
        raise HTTPException(status_code=403, detail="Only administrators can modify roles permissions.")
        
    cursor = await _db_call(db.cursor)
    if not payload.permissions:
        await _db_call(cursor.execute, "DELETE FROM staff_permissions WHERE guild_id = ? AND role_id = ?", (guild_id, payload.role_id))
    else:
        perms_str = json.dumps(payload.permissions)
        channels_str = json.dumps(payload.scoped_channels) if payload.scoped_channels else "[]"
        await _db_call(cursor.execute,
            """INSERT INTO staff_permissions (guild_id, role_id, permissions, scope_type, scoped_channels) 
               VALUES (?, ?, ?, ?, ?) 
               ON CONFLICT(guild_id, role_id) 
               DO UPDATE SET permissions = excluded.permissions, scope_type = excluded.scope_type, scoped_channels = excluded.scoped_channels""",
            (guild_id, payload.role_id, perms_str, payload.scope_type, channels_str)
        )
    await _db_call(db.commit)
    return {"status": "success"}


@router.get("/api/guilds/{guild_id}/config")
async def get_guild_config(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "manage_config" not in perm_data["permissions"]:
        raise HTTPException(status_code=403, detail="No autorizado para gestionar este servidor.")
            
    cursor = await _db_call(db.cursor)
    await _db_call(cursor.execute, "SELECT config_json FROM guild_configs WHERE guild_id = ?", (guild_id,))
    row = await _db_call(cursor.fetchone)
    
    config_data = {}
    if row:
        try:
            config_data = json.loads(row[0])
        except Exception as e:
            core.logger.error(f"Error parsing database config for {guild_id}: {e}")
            
    # Deep merge with defaults
    def deep_merge(default, custom):
        if not isinstance(custom, dict):
            return custom
        import copy
        merged = copy.deepcopy(default)
        for k, v in custom.items():
            if k in merged and isinstance(merged[k], dict) and isinstance(v, dict):
                merged[k] = deep_merge(merged[k], v)
            else:
                merged[k] = v
        return merged
        
    config_data = deep_merge(DEFAULT_CONFIG, config_data)
            
    # Load AI settings from SQLite
    try:
        await _db_call(cursor.execute, "SELECT personality_prompt, toxicity_threshold, emotional_support, voice_transcription FROM ai_settings WHERE guild_id = ?", (guild_id,))
        ai_row = await _db_call(cursor.fetchone)
    except Exception:
        await _db_call(cursor.execute, "SELECT personality_prompt, toxicity_threshold, emotional_support FROM ai_settings WHERE guild_id = ?", (guild_id,))
        ai_row = await _db_call(cursor.fetchone)
    
    cb_dict = config_data.setdefault("chatbot", {})
    if ai_row:
        cb_dict["personality_prompt"] = ai_row["personality_prompt"] or ""
        cb_dict["toxicity_threshold"] = ai_row["toxicity_threshold"] or 0.8
        cb_dict["emotional_support"] = bool(ai_row["emotional_support"]) if "emotional_support" in ai_row.keys() and ai_row["emotional_support"] is not None else False
        cb_dict["voice_transcription"] = bool(ai_row["voice_transcription"]) if "voice_transcription" in ai_row.keys() and ai_row["voice_transcription"] is not None else False
    else:
        cb_dict.setdefault("personality_prompt", "")
        cb_dict.setdefault("toxicity_threshold", 0.8)
        cb_dict.setdefault("emotional_support", False)
        cb_dict.setdefault("voice_transcription", False)
    cb_dict["enabled"] = _as_bool(cb_dict.get("enabled"))
    if not isinstance(cb_dict.get("channel_ids"), list):
        cb_dict["channel_ids"] = []

    await _db_call(cursor.execute, "SELECT enabled, channel_id, message_text, card_heading, member_label, custom_text, layout_json FROM welcome_config WHERE guild_id = ?", (guild_id,))
    wrow = await _db_call(cursor.fetchone)
    if wrow:
        config_data.setdefault("welcome", {})
        config_data["welcome"]["enabled"] = bool(wrow[0])
        if wrow[1]:
            config_data["welcome"]["channel_id"] = str(wrow[1])
        if wrow[2] and not config_data["welcome"].get("message"):
            config_data["welcome"]["message"] = wrow[2]
        if wrow[3]:
            config_data["welcome"]["card_heading"] = wrow[3]
        if wrow[4]:
            config_data["welcome"]["member_label"] = wrow[4]
        if wrow[5] is not None:
            config_data["welcome"]["custom_text"] = wrow[5]
        if wrow[6]:
            try:
                config_data["welcome"]["layout"] = json.loads(wrow[6])
            except (TypeError, ValueError):
                config_data["welcome"]["layout"] = {}

    await _db_call(cursor.execute, "SELECT custom_bot_name, custom_bot_avatar FROM premium_guilds WHERE guild_id = ?", (guild_id,))
    is_premium = await _db_call(_is_premium_guild, db, guild_id, user["user_id"])
    persona = await _db_call(cursor.fetchone) if is_premium else None
    config_data["premium_persona"] = {
        "name": persona[0] if persona else "",
        "avatar": persona[1] if persona else "",
    }
    
    return config_data


@router.post("/api/guilds/{guild_id}/config")
async def update_guild_config(guild_id: int, request: Request, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "manage_config" not in perm_data["permissions"]:
        raise HTTPException(status_code=403, detail="No autorizado para gestionar este servidor.")
        
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Payload inválido.")

    chatbot_data = payload.get("chatbot", {}) or {}
    persona = payload.pop("premium_persona", None)
    personality = chatbot_data.get("personality_prompt", "")
    toxicity = chatbot_data.get("toxicity_threshold", 0.8)
    is_premium = await _db_call(_is_premium_guild, db, guild_id, user["user_id"])
    desired_emotional = _as_bool(chatbot_data.get("emotional_support", False))
    if desired_emotional and not is_premium:
        desired_emotional = False
    emotional_support = 1 if desired_emotional else 0
    chatbot_data["emotional_support"] = bool(emotional_support)

    desired_transcription = _as_bool(chatbot_data.get("voice_transcription", False))
    if desired_transcription and not is_premium:
        desired_transcription = False
    voice_transcription = 1 if desired_transcription else 0
    chatbot_data["voice_transcription"] = bool(voice_transcription)

    if "enabled" in chatbot_data:
        chatbot_data["enabled"] = _as_bool(chatbot_data.get("enabled")) and is_premium
    elif personality and is_premium:
        chatbot_data["enabled"] = True
    else:
        chatbot_data["enabled"] = _as_bool(chatbot_data.get("enabled", False)) and is_premium
    payload["chatbot"] = chatbot_data

    cursor = await _db_call(db.cursor)
    try:
        await _db_call(cursor.execute,
            """INSERT INTO ai_settings (guild_id, personality_prompt, toxicity_threshold, emotional_support, voice_transcription)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(guild_id)
               DO UPDATE SET personality_prompt = excluded.personality_prompt,
                             toxicity_threshold = excluded.toxicity_threshold,
                             emotional_support = excluded.emotional_support,
                             voice_transcription = excluded.voice_transcription""",
            (guild_id, personality, toxicity, emotional_support, voice_transcription)
        )
    except Exception:
        try:
            await _db_call(cursor.execute, "ALTER TABLE ai_settings ADD COLUMN voice_transcription BOOLEAN DEFAULT 0")
        except Exception:
            pass
        await _db_call(cursor.execute,
            """INSERT INTO ai_settings (guild_id, personality_prompt, toxicity_threshold, emotional_support, voice_transcription)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(guild_id)
               DO UPDATE SET personality_prompt = excluded.personality_prompt,
                             toxicity_threshold = excluded.toxicity_threshold,
                             emotional_support = excluded.emotional_support,
                             voice_transcription = excluded.voice_transcription""",
            (guild_id, personality, toxicity, emotional_support, voice_transcription)
        )

    await _db_call(cursor.execute, "SELECT config_json FROM guild_configs WHERE guild_id = ?", (guild_id,))
    row = await _db_call(cursor.fetchone)
    existing = {}
    if row:
        try:
            existing = json.loads(row[0])
        except Exception:
            existing = {}

    def deep_merge(default, custom):
        import copy
        if not isinstance(custom, dict):
            return custom
        merged = copy.deepcopy(default) if isinstance(default, dict) else {}
        for k, v in custom.items():
            if k in merged and isinstance(merged[k], dict) and isinstance(v, dict):
                merged[k] = deep_merge(merged[k], v)
            else:
                merged[k] = v
        return merged

    merged = deep_merge(DEFAULT_CONFIG, existing)
    merged = deep_merge(merged, payload)
    if "lang" in merged and "language" not in payload:
        merged["language"] = merged["lang"]

    if isinstance(persona, dict) and is_premium:
        custom_name = " ".join(str(persona.get("name") or "").split()).strip()[:32]
        custom_avatar = str(persona.get("avatar") or "").strip()[:1000]
        if custom_avatar and not custom_avatar.startswith(("http://", "https://", "data/")):
            raise HTTPException(status_code=400, detail="El avatar Premium debe ser una URL HTTPS o un archivo persistente.")
        await _db_call(cursor.execute,
            """INSERT INTO premium_guilds (guild_id, activated_at, expires_at, plan, custom_bot_name, custom_bot_avatar)
               VALUES (?, ?, '9999-12-31T23:59:59', 'lifetime', ?, ?)
               ON CONFLICT(guild_id) DO UPDATE SET custom_bot_name = excluded.custom_bot_name,
                                                   custom_bot_avatar = excluded.custom_bot_avatar""",
            (guild_id, datetime.datetime.now(datetime.timezone.utc).isoformat(), custom_name or None, custom_avatar or None),
        )
        try:
            from utils.webhooks import invalidate_persona_cache
            invalidate_persona_cache(guild_id)
        except Exception:
            pass

    welcome = merged.get("welcome") or {}
    try:
        await _db_call(cursor.execute,
            """INSERT INTO welcome_config
               (guild_id, enabled, channel_id, message_text, card_heading, member_label, custom_text, layout_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(guild_id) DO UPDATE SET
                 enabled = excluded.enabled,
                 channel_id = excluded.channel_id,
                 message_text = excluded.message_text,
                 card_heading = excluded.card_heading,
                 member_label = excluded.member_label,
                 custom_text = excluded.custom_text,
                 layout_json = excluded.layout_json""",
            (
                guild_id,
                1 if welcome.get("enabled") else 0,
                int(welcome["channel_id"]) if str(welcome.get("channel_id") or "").isdigit() else None,
                (welcome.get("message") or "¡Bienvenido {member} a nuestro servidor!")
                    .replace("{mention}", "{member}")
                    .replace("{server}", "{guild}"),
                welcome.get("card_heading") or "BIENVENIDO",
                welcome.get("member_label") or "Miembro",
                str(welcome.get("custom_text") or "")[:200],
                json.dumps(welcome.get("layout") if isinstance(welcome.get("layout"), dict) else {}, ensure_ascii=False),
            )
        )
    except Exception as e:
        core.logger.warning(f"Could not sync welcome_config for {guild_id}: {e}")

    try:
        config_json = json.dumps(merged)
        await _db_call(cursor.execute,
            """INSERT INTO guild_configs (guild_id, config_json)
               VALUES (?, ?)
               ON CONFLICT(guild_id)
                DO UPDATE SET config_json = excluded.config_json""",
            (guild_id, config_json)
        )
        if isinstance(payload.get("economy"), dict) and "enabled" in payload["economy"]:
            try:
                from utils.economy import update_guild_config as eco_update_guild_config
                await _db_call(eco_update_guild_config, db, str(guild_id), enabled=_as_bool(payload["economy"]["enabled"]))
            except Exception as exc:
                core.logger.debug(f"Could not sync economy_configs.enabled for {guild_id}: {exc}")
        await _db_call(db.commit)

        # Record web dashboard audit log & Discord notification
        try:
            await _db_call(cursor.execute,
                """INSERT INTO audit_events (guild_id, event_type, actor_id, target_id, summary, extra, timestamp)
                   VALUES (?, 'dashboard_config_update', ?, ?, ?, ?, ?)""",
                (guild_id, user["user_id"], str(guild_id), f"{user['username']} guardó cambios en la configuración desde la dashboard web", json.dumps({"modules": list(payload.keys())}), datetime.datetime.utcnow().isoformat())
            )
            await _db_call(db.commit)

            log_ch = (merged.get("logs") or {}).get("mod") or (merged.get("logs") or {}).get("general") or (merged.get("logs") or {}).get("server")
            if log_ch and str(log_ch).isdigit():
                changed_keys = ", ".join([f"`{k}`" for k in list(payload.keys())[:6]])
                embed_data = {
                    "title": "⚙️ Configuración actualizada desde el Panel Web",
                    "description": f"El administrador **{user['username']}** (`{user['user_id']}`) ha guardado cambios en la configuración del bot.",
                    "fields": [
                        {"name": "Módulos modificados", "value": changed_keys or "Ajustes generales", "inline": True},
                    ],
                    "color": 0x00ff88,
                    "footer": {"text": "Dabot Web Dashboard • Audit Log"},
                    "timestamp": datetime.datetime.utcnow().isoformat()
                }
                asyncio.create_task(core.discord_bot("POST", f"/channels/{log_ch}/messages", json={"embeds": [embed_data]}))
        except Exception as e:
            core.logger.debug(f"Audit log notify error: {e}")
    except Exception as e:
        core.logger.error(f"Error saving DB config for {guild_id}: {e}")
        raise HTTPException(status_code=500, detail="Error al guardar la configuración del servidor.")

    try:
        alts_ch = (merged.get("logs") or {}).get("alts")
        if alts_ch and str(alts_ch).isdigit():
            await _db_call(alt_intel.set_alts_channel, db, guild_id, int(alts_ch))
    except Exception as e:
        core.logger.warning("Could not sync alts channel: %s", e)

    try:
        def _flatten(d, prefix=""):
            out = {}
            if not isinstance(d, dict):
                return {prefix or "value": d}
            for k, v in d.items():
                key = f"{prefix}.{k}" if prefix else str(k)
                if isinstance(v, dict):
                    out.update(_flatten(v, key))
                else:
                    out[key] = v
            return out
        before_map = _flatten(existing)
        after_map = _flatten(merged)
        changed = [k for k in sorted(set(before_map) | set(after_map)) if before_map.get(k) != after_map.get(k)]
        summary = ", ".join(changed[:12]) or "sin cambios de campos"
        await _db_call(cursor.execute,
            """INSERT INTO config_revisions (guild_id, user_id, summary, before_json, after_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                guild_id, user["user_id"], summary[:500],
                json.dumps(existing, ensure_ascii=False)[:80000],
                json.dumps(merged, ensure_ascii=False)[:80000],
                datetime.datetime.now().isoformat(),
            ),
        )
        await _db_call(db.commit)
    except Exception as e:
        core.logger.warning("config revision skip: %s", e)

    return {"status": "success", "message": "Configuración guardada. El bot la aplica al momento."}


@router.get("/api/guilds/{guild_id}/config/export")
async def export_guild_config(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "manage_config" not in perm_data["permissions"]:
        raise HTTPException(status_code=403, detail="No autorizado para exportar la configuración.")

    cursor = await _db_call(db.cursor)
    # 1. Guild config
    await _db_call(cursor.execute, "SELECT config_json FROM guild_configs WHERE guild_id = ?", (guild_id,))
    cfg_row = await _db_call(cursor.fetchone)
    guild_config = {}
    if cfg_row and cfg_row[0]:
        try:
            guild_config = json.loads(cfg_row[0])
        except Exception:
            guild_config = {}

    # 2. AI Settings
    ai_settings = {}
    try:
        await _db_call(cursor.execute, "SELECT personality_prompt, toxicity_threshold, emotional_support, voice_transcription FROM ai_settings WHERE guild_id = ?", (guild_id,))
        row = await _db_call(cursor.fetchone)
        if row:
            ai_settings = {
                "personality_prompt": row[0] or "",
                "toxicity_threshold": row[1] if row[1] is not None else 0.8,
                "emotional_support": bool(row[2]) if len(row) > 2 and row[2] is not None else False,
                "voice_transcription": bool(row[3]) if len(row) > 3 and row[3] is not None else False
            }
    except Exception:
        pass

    # 3. Welcome Config
    welcome_config = {}
    try:
        await _db_call(cursor.execute, "SELECT enabled, channel_id, background_url, message_text, card_heading, member_label, custom_text, layout_json FROM welcome_config WHERE guild_id = ?", (guild_id,))
        row = await _db_call(cursor.fetchone)
        if row:
            layout_data = {}
            if row[7]:
                try:
                    layout_data = json.loads(row[7])
                except Exception:
                    pass
            welcome_config = {
                "enabled": bool(row[0]),
                "channel_id": str(row[1]) if row[1] else None,
                "background_url": row[2] or "",
                "message_text": row[3] or "",
                "card_heading": row[4] or "BIENVENIDO",
                "member_label": row[5] or "Miembro",
                "custom_text": row[6] or "",
                "layout": layout_data
            }
    except Exception:
        pass

    # 4. Anti-Raid Config
    antiraid_config = {}
    try:
        await _db_call(cursor.execute, "SELECT enabled, join_threshold, window_seconds, alert_channel_id, lockdown_minutes, dehoist_enabled FROM antiraid_config WHERE guild_id = ?", (guild_id,))
        row = await _db_call(cursor.fetchone)
        if row:
            antiraid_config = {
                "enabled": bool(row[0]),
                "join_threshold": row[1],
                "window_seconds": row[2],
                "alert_channel_id": str(row[3]) if row[3] else None,
                "lockdown_minutes": row[4],
                "dehoist_enabled": bool(row[5]) if len(row) > 5 and row[5] is not None else False
            }
    except Exception:
        pass

    # 5. Anti-Nuke Config
    antinuke_config = {}
    try:
        await _db_call(cursor.execute, "SELECT enabled, max_channel_deletes, max_role_deletes, max_bans, max_kicks, window_seconds, action, log_channel_id, whitelist FROM antinuke_config WHERE guild_id = ?", (guild_id,))
        row = await _db_call(cursor.fetchone)
        if row:
            antinuke_config = {
                "enabled": bool(row[0]),
                "max_channel_deletes": row[1],
                "max_role_deletes": row[2],
                "max_bans": row[3],
                "max_kicks": row[4],
                "window_seconds": row[5],
                "action": row[6],
                "log_channel_id": str(row[7]) if row[7] else None,
                "whitelist": row[8] or ""
            }
    except Exception:
        pass

    # 6. Custom Commands
    custom_commands = []
    try:
        await _db_call(cursor.execute, "SELECT trigger, response FROM custom_commands WHERE guild_id = ?", (guild_id,))
        custom_commands = [{"trigger": r[0], "response": r[1]} for r in await _db_call(cursor.fetchall)]
    except Exception:
        pass

    # 7. Auto Responses
    auto_responses = []
    try:
        await _db_call(cursor.execute, "SELECT trigger, response FROM auto_responses WHERE guild_id = ?", (guild_id,))
        auto_responses = [{"trigger": r[0], "response": r[1]} for r in await _db_call(cursor.fetchall)]
    except Exception:
        pass

    # 8. Economy Settings
    economy_settings = {}
    try:
        await _db_call(cursor.execute, "SELECT currency_name, daily_amount, work_min, work_max FROM economy_settings WHERE guild_id = ?", (guild_id,))
        row = await _db_call(cursor.fetchone)
        if row:
            economy_settings = {
                "currency_name": row[0],
                "daily_amount": row[1],
                "work_min": row[2],
                "work_max": row[3]
            }
    except Exception:
        pass

    export_payload = {
        "format": "dabot_guild_config",
        "version": 1,
        "guild_id": guild_id,
        "exported_at": datetime.datetime.utcnow().isoformat(),
        "exported_by": {
            "id": user["user_id"],
            "username": user["username"]
        },
        "guild_config": guild_config,
        "ai_settings": ai_settings,
        "welcome_config": welcome_config,
        "antiraid_config": antiraid_config,
        "antinuke_config": antinuke_config,
        "custom_commands": custom_commands,
        "auto_responses": auto_responses,
        "economy_settings": economy_settings
    }

    content_str = json.dumps(export_payload, ensure_ascii=False, indent=2)
    filename = f"dabot-config-{guild_id}-{datetime.datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.json"
    return Response(
        content=content_str,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )


@router.post("/api/guilds/{guild_id}/config/import")
async def import_guild_config(guild_id: int, request: Request, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "manage_config" not in perm_data["permissions"]:
        raise HTTPException(status_code=403, detail="No autorizado para importar configuración.")

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Formato JSON inválido.")

    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="El cuerpo de la petición debe ser un objeto JSON.")

    cursor = await _db_call(db.cursor)

    # Extract sections
    if payload.get("format") == "dabot_guild_config" or "guild_config" in payload:
        guild_cfg = payload.get("guild_config") or {}
        ai_cfg = payload.get("ai_settings") or {}
        welcome_cfg = payload.get("welcome_config") or {}
        antiraid_cfg = payload.get("antiraid_config") or {}
        antinuke_cfg = payload.get("antinuke_config") or {}
        custom_cmds = payload.get("custom_commands") or []
        auto_resps = payload.get("auto_responses") or []
        eco_cfg = payload.get("economy_settings") or {}
    else:
        # Fallback if raw config dict was provided
        guild_cfg = payload
        ai_cfg = payload.get("chatbot") or {}
        welcome_cfg = payload.get("welcome") or {}
        antiraid_cfg = {}
        antinuke_cfg = {}
        custom_cmds = []
        auto_resps = []
        eco_cfg = {}

    # 1. Update guild_configs
    if isinstance(guild_cfg, dict) and guild_cfg:
        def deep_merge(default, custom):
            import copy
            if not isinstance(custom, dict):
                return custom
            merged = copy.deepcopy(default) if isinstance(default, dict) else {}
            for k, v in custom.items():
                if k in merged and isinstance(merged[k], dict) and isinstance(v, dict):
                    merged[k] = deep_merge(merged[k], v)
                else:
                    merged[k] = v
            return merged

        await _db_call(cursor.execute, "SELECT config_json FROM guild_configs WHERE guild_id = ?", (guild_id,))
        row = await _db_call(cursor.fetchone)
        existing = {}
        if row and row[0]:
            try:
                existing = json.loads(row[0])
            except Exception:
                pass
        merged = deep_merge(DEFAULT_CONFIG, existing)
        merged = deep_merge(merged, guild_cfg)
        await _db_call(cursor.execute,
            """INSERT INTO guild_configs (guild_id, config_json) VALUES (?, ?)
               ON CONFLICT(guild_id) DO UPDATE SET config_json = excluded.config_json""",
            (guild_id, json.dumps(merged, ensure_ascii=False))
        )

    # 2. Update ai_settings if present
    if isinstance(ai_cfg, dict) and ai_cfg:
        prompt = str(ai_cfg.get("personality_prompt") or "")
        toxicity = float(ai_cfg.get("toxicity_threshold") or 0.8)
        emotional = 1 if _as_bool(ai_cfg.get("emotional_support")) else 0
        transcription = 1 if _as_bool(ai_cfg.get("voice_transcription")) else 0
        try:
            await _db_call(cursor.execute,
                """INSERT INTO ai_settings (guild_id, personality_prompt, toxicity_threshold, emotional_support, voice_transcription)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(guild_id) DO UPDATE SET
                     personality_prompt = excluded.personality_prompt,
                     toxicity_threshold = excluded.toxicity_threshold,
                     emotional_support = excluded.emotional_support,
                     voice_transcription = excluded.voice_transcription""",
                (guild_id, prompt, toxicity, emotional, transcription)
            )
        except Exception:
            pass

    # 3. Update welcome_config if present
    if isinstance(welcome_cfg, dict) and welcome_cfg:
        w_enabled = 1 if _as_bool(welcome_cfg.get("enabled")) else 0
        w_chan = int(welcome_cfg["channel_id"]) if str(welcome_cfg.get("channel_id") or "").isdigit() else None
        w_bg = str(welcome_cfg.get("background_url") or "")
        w_msg = str(welcome_cfg.get("message_text") or welcome_cfg.get("message") or "¡Bienvenido {member} a nuestro servidor!")
        w_head = str(welcome_cfg.get("card_heading") or "BIENVENIDO")
        w_label = str(welcome_cfg.get("member_label") or "Miembro")
        w_custom = str(welcome_cfg.get("custom_text") or "")
        w_layout = json.dumps(welcome_cfg.get("layout") if isinstance(welcome_cfg.get("layout"), dict) else {}, ensure_ascii=False)
        try:
            await _db_call(cursor.execute,
                """INSERT INTO welcome_config (guild_id, enabled, channel_id, background_url, message_text, card_heading, member_label, custom_text, layout_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(guild_id) DO UPDATE SET
                     enabled = excluded.enabled,
                     channel_id = excluded.channel_id,
                     background_url = excluded.background_url,
                     message_text = excluded.message_text,
                     card_heading = excluded.card_heading,
                     member_label = excluded.member_label,
                     custom_text = excluded.custom_text,
                     layout_json = excluded.layout_json""",
                (guild_id, w_enabled, w_chan, w_bg, w_msg, w_head, w_label, w_custom, w_layout)
            )
        except Exception:
            pass

    # 4. Anti-raid & Anti-nuke
    if isinstance(antiraid_cfg, dict) and antiraid_cfg:
        ar_en = 1 if _as_bool(antiraid_cfg.get("enabled")) else 0
        ar_thr = int(antiraid_cfg.get("join_threshold") or 10)
        ar_win = int(antiraid_cfg.get("window_seconds") or 10)
        ar_alert = int(antiraid_cfg["alert_channel_id"]) if str(antiraid_cfg.get("alert_channel_id") or "").isdigit() else None
        ar_lock = int(antiraid_cfg.get("lockdown_minutes") or 5)
        ar_dehoist = 1 if _as_bool(antiraid_cfg.get("dehoist_enabled")) else 0
        try:
            await _db_call(cursor.execute,
                """INSERT INTO antiraid_config (guild_id, enabled, join_threshold, window_seconds, alert_channel_id, lockdown_minutes, dehoist_enabled)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(guild_id) DO UPDATE SET
                     enabled = excluded.enabled, join_threshold = excluded.join_threshold,
                     window_seconds = excluded.window_seconds, alert_channel_id = excluded.alert_channel_id,
                     lockdown_minutes = excluded.lockdown_minutes,
                     dehoist_enabled = excluded.dehoist_enabled""",
                (guild_id, ar_en, ar_thr, ar_win, ar_alert, ar_lock, ar_dehoist)
            )
        except Exception:
            pass

    # 5. Custom Commands
    if isinstance(custom_cmds, list):
        await _db_call(cursor.execute, "DELETE FROM custom_commands WHERE guild_id = ?", (guild_id,))
        for cmd in custom_cmds:
            if isinstance(cmd, dict) and cmd.get("trigger") and cmd.get("response"):
                trig = str(cmd["trigger"]).strip().lower()[:32]
                resp = str(cmd["response"])[:2000]
                try:
                    await _db_call(cursor.execute,
                        """INSERT INTO custom_commands (guild_id, trigger, response, created_by, usage_count)
                           VALUES (?, ?, ?, ?, 0)""",
                        (guild_id, trig, resp, int(user["user_id"]))
                    )
                except Exception:
                    pass

    # 6. Auto Responses
    if isinstance(auto_resps, list):
        await _db_call(cursor.execute, "DELETE FROM auto_responses WHERE guild_id = ?", (guild_id,))
        for ar in auto_resps:
            if isinstance(ar, dict) and ar.get("trigger") and ar.get("response"):
                trig = str(ar["trigger"]).strip()[:100]
                resp = str(ar["response"])[:2000]
                try:
                    await _db_call(cursor.execute,
                        "INSERT INTO auto_responses (guild_id, trigger, response, created_by) VALUES (?, ?, ?, ?)",
                        (guild_id, trig, resp, int(user["user_id"]))
                    )
                except Exception:
                    pass

    # 7. Economy settings
    if isinstance(eco_cfg, dict) and eco_cfg:
        c_name = str(eco_cfg.get("currency_name") or "coins")[:32]
        d_amt = int(eco_cfg.get("daily_amount") or 100)
        w_min = int(eco_cfg.get("work_min") or 10)
        w_max = int(eco_cfg.get("work_max") or 100)
        try:
            await _db_call(cursor.execute,
                """INSERT INTO economy_settings (guild_id, currency_name, daily_amount, work_min, work_max)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(guild_id) DO UPDATE SET
                     currency_name = excluded.currency_name, daily_amount = excluded.daily_amount,
                     work_min = excluded.work_min, work_max = excluded.work_max""",
                (guild_id, c_name, d_amt, w_min, w_max)
            )
        except Exception:
            pass

    # 8. Record audit log
    now_iso = datetime.datetime.utcnow().isoformat()
    try:
        await _db_call(cursor.execute,
            """INSERT INTO audit_events (guild_id, event_type, actor_id, target_id, summary, extra, timestamp)
               VALUES (?, 'dashboard_config_import', ?, ?, ?, ?, ?)""",
            (guild_id, user["user_id"], str(guild_id), f"{user['username']} restauró la configuración de Dabot desde un archivo JSON", json.dumps({"source": "json_import"}), now_iso)
        )
    except Exception:
        pass

    await _db_call(db.commit)
    return {"ok": True, "message": "Configuración de Dabot importada y aplicada correctamente."}


@router.get("/api/guilds/{guild_id}/config/revisions")
async def config_revisions(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "manage_config" not in perm_data["permissions"]:
        raise HTTPException(status_code=403, detail="Sin permiso.")
    cursor = await _db_call(db.cursor)
    try:
        await _db_call(cursor.execute,
            "SELECT id, user_id, summary, created_at FROM config_revisions WHERE guild_id = ? ORDER BY id DESC LIMIT 25",
            (guild_id,),
        )
        rows = await _db_call(cursor.fetchall)
        return [{"id": r[0], "user_id": str(r[1]), "summary": r[2], "created_at": r[3]} for r in rows]
    except Exception:
        return []


def _is_premium_guild(db, guild_id, user_id) -> bool:
    if user_id == core.SUPER_OWNER_ID:
        return True
    rec = premium_lib.guild_record_sync(db, guild_id)
    return bool(rec and rec.get("active"))


@router.get("/api/guilds/{guild_id}/canvas-config")
async def get_canvas_config(
    guild_id: int,
    user: dict = Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db)
):
    """Consulta la personalización del Custom Canvas Studio (Tarjetas de bienvenida/nivel)."""
    await core.require_guild_member(user, guild_id)
    cur = await _db_call(db.cursor)
    await _db_call(cur.execute,
        "CREATE TABLE IF NOT EXISTS guild_canvas_configs (guild_id INTEGER PRIMARY KEY, config_json TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    await _db_call(cur.execute, "SELECT config_json FROM guild_canvas_configs WHERE guild_id = ?", (guild_id,))
    row = await _db_call(cur.fetchone)
    if row and row["config_json"]:
        try:
            return json.loads(row["config_json"])
        except Exception:
            pass
    return CanvasCardConfig().dict()


@router.post("/api/guilds/{guild_id}/canvas-config")
async def save_canvas_config(
    guild_id: int,
    config: CanvasCardConfig,
    user: dict = Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db)
):
    """Guarda la configuración personalizada del Custom Canvas Studio."""
    # Verificar permisos de administración
    await core.require_guild_member(user, guild_id)
    cur = await _db_call(db.cursor)
    await _db_call(cur.execute,
        "CREATE TABLE IF NOT EXISTS guild_canvas_configs (guild_id INTEGER PRIMARY KEY, config_json TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    await _db_call(cur.execute,
        """INSERT INTO guild_canvas_configs (guild_id, config_json, updated_at)
           VALUES (?, ?, ?)
           ON CONFLICT(guild_id) DO UPDATE SET config_json = excluded.config_json, updated_at = excluded.updated_at""",
        (guild_id, json.dumps(config.dict()), now_iso)
    )
    await _db_call(db.commit)
    return {"status": "ok", "message": "Configuración de Canvas guardada con éxito."}
