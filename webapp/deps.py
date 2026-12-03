"""Shared FastAPI authentication, permission, DB, and cookie helpers."""

from __future__ import annotations

import datetime
import json
import os
import secrets
import sqlite3
import sys

from fastapi import Cookie, Depends, HTTPException, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from webapp.db import DB_PATH, get_db  # noqa: F401
from webapp.discord_client import (
    _core_attr,
    fetch_guild_member,
    fetch_user_guilds,
)

SUPER_OWNER_ID = int(os.environ["SUPER_OWNER_ID"])
DEVICE_COOKIE_MAX_AGE = 400 * 24 * 60 * 60  # ~13 months; refreshed on each visit (sliding)


def _safe_next(value: str | None) -> str:
    """Validate post-login redirect path so it never leaves the origin."""
    if not value:
        return "/dashboard"
    value = value.strip()
    # Los navegadores tratan "\" como "/", así que "/\evil.com" saldría del dominio.
    if any(ch in value for ch in ("\\", "\r", "\n", "\t")) or any(ord(ch) < 32 for ch in value):
        return "/dashboard"
    if value.startswith("/") and not value.startswith("//") and "://" not in value:
        return value[:200]
    return "/dashboard"


def _cookie_already_on_response(response: Response, name: str) -> bool:
    """Return True if response already defines Set-Cookie for `name`."""
    prefix = name.lower() + "="
    for key, val in getattr(response, "raw_headers", []):
        if key.lower() == b"set-cookie" and val.lower().startswith(prefix.encode()):
            return True
    return False


def _slide_cookie(response: Response, name: str, value: str, *, httponly: bool, max_age: int):
    """Refresh expiration on an existing cookie unless already set in this response."""
    if not value or _cookie_already_on_response(response, name):
        return
    response.set_cookie(
        key=name,
        value=value,
        httponly=httponly,
        secure=True,
        samesite="lax",
        path="/",
        max_age=max_age,
    )


def _set_device_cookie(response: Response, request: Request) -> str:
    """Ensure persistent device fingerprint cookie is set on login responses."""
    did = request.cookies.get("dabot_did") or secrets.token_hex(16)
    response.set_cookie(
        key="dabot_did",
        value=did,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
        max_age=DEVICE_COOKIE_MAX_AGE,
    )
    return did


def _load_session(db: sqlite3.Connection, session_id: str) -> dict:
    """Load and validate an active dashboard session from SQLite."""
    cursor = db.cursor()
    cursor.execute(
        "SELECT user_id, username, avatar, access_token, expires_at FROM web_sessions WHERE session_id = ?",
        (session_id,),
    )
    row = cursor.fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="Session invalid or expired")
    expires_at = datetime.datetime.fromisoformat(row["expires_at"])
    if expires_at < datetime.datetime.now():
        cursor.execute("DELETE FROM web_sessions WHERE session_id = ?", (session_id,))
        db.commit()
        raise HTTPException(status_code=401, detail="Session expired")
    return {
        "user_id": row["user_id"],
        "username": row["username"],
        "avatar": row["avatar"],
        "access_token": row["access_token"],
    }


async def get_current_user(session_id: str = Cookie(None), db: sqlite3.Connection = Depends(get_db)):
    """FastAPI dependency returning the authenticated session user dictionary."""
    if not session_id:
        raise HTTPException(status_code=401, detail="No session cookie found")
    loader = _core_attr("_load_session", _load_session)
    return await run_in_threadpool(loader, db, session_id)


async def require_guild_member(user, guild_id: int) -> None:
    """Allow authenticated Discord members to read server-level statistics."""
    owner_id = _core_attr("SUPER_OWNER_ID", SUPER_OWNER_ID)
    if user["user_id"] == owner_id:
        return
    fetch_ug = _core_attr("fetch_user_guilds", fetch_user_guilds)
    guilds = await fetch_ug(user, strict=True)
    if not any(str(g.get("id")) == str(guild_id) for g in guilds if isinstance(g, dict)):
        raise HTTPException(status_code=403, detail="No perteneces a este servidor.")


def has_manage_guild_permission(permissions_int: int) -> bool:
    """Return True if Discord permissions bitmask grants Administrator or Manage Guild."""
    return (permissions_int & 0x8) == 0x8 or (permissions_int & 0x20) == 0x20


async def get_user_permissions(user, guild_id: int, db: sqlite3.Connection) -> dict:
    """Resolve effective Dabot dashboard permissions for a user inside a guild."""
    user_id = user["user_id"]
    owner_id = _core_attr("SUPER_OWNER_ID", SUPER_OWNER_ID)
    all_admin_perms = {
        "is_admin": True,
        "permissions": ["admin", "ban", "kick", "warn", "timeout", "resolve_appeals", "view_infractions", "manage_config"],
        "scopes": {},
    }
    if user_id == owner_id:
        return all_admin_perms

    fetch_ug = _core_attr("fetch_user_guilds", fetch_user_guilds)
    is_native_admin = False
    is_native_manage = False
    for g in await fetch_ug(user, strict=False) or []:
        if str(g.get("id")) == str(guild_id):
            perms = int(g.get("permissions", "0") or 0)
            if g.get("owner", False) or (perms & 0x8) == 0x8:
                is_native_admin = True
            if (perms & 0x20) == 0x20:
                is_native_manage = True

    if is_native_admin:
        return all_admin_perms

    fetch_member = _core_attr("fetch_guild_member", fetch_guild_member)
    member_data = await fetch_member(guild_id, user_id)
    if not member_data:
        return {"is_admin": False, "permissions": [], "scopes": {}}

    user_roles = [int(r) for r in member_data.get("roles", [])]

    def _load_staff_permissions():
        cursor = db.cursor()
        cursor.execute(
            "SELECT role_id, permissions, scope_type, scoped_channels FROM staff_permissions WHERE guild_id = ?",
            (guild_id,),
        )
        return cursor.fetchall()

    rows = await run_in_threadpool(_load_staff_permissions)
    granted_perms = set()
    if is_native_manage:
        granted_perms.add("manage_config")
        granted_perms.add("view_infractions")

    scopes = {}
    for row in rows:
        role_id = row["role_id"]
        if role_id in user_roles:
            try:
                perms_list = json.loads(row["permissions"])
                scope_type = row["scope_type"]
                scoped_chans = json.loads(row["scoped_channels"]) if row["scoped_channels"] else []
            except Exception:
                continue

            for p in perms_list:
                granted_perms.add(p)
                if p not in scopes:
                    scopes[p] = {"type": scope_type, "channels": scoped_chans}
                elif scopes[p]["type"] == "channels" and scope_type == "global":
                    scopes[p] = {"type": "global", "channels": []}
                elif scopes[p]["type"] == "channels" and scope_type == "channels":
                    scopes[p]["channels"] = list(set(scopes[p]["channels"] + scoped_chans))

    if "admin" in granted_perms:
        return all_admin_perms

    return {
        "is_admin": False,
        "permissions": list(granted_perms),
        "scopes": scopes,
    }


async def require_guild_staff(user, guild_id, db, extra=None):
    """Ensure user is guild admin or holds at least one listed custom staff permission."""
    get_perms = _core_attr("get_user_permissions", get_user_permissions)
    perm = await get_perms(user, guild_id, db)
    extra = extra or []
    if perm["is_admin"] or any(p in perm["permissions"] for p in extra):
        return perm
    raise HTTPException(status_code=403, detail="Sin permisos de staff en este servidor.")


__all__ = [
    "DB_PATH",
    "DEVICE_COOKIE_MAX_AGE",
    "SUPER_OWNER_ID",
    "_cookie_already_on_response",
    "_load_session",
    "_safe_next",
    "_set_device_cookie",
    "_slide_cookie",
    "get_current_user",
    "get_db",
    "get_user_permissions",
    "has_manage_guild_permission",
    "require_guild_member",
    "require_guild_staff",
]
