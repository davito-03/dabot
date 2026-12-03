"""Discord OAuth2 PKCE authentication and session logout routes."""

from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import secrets
import sqlite3
import urllib.parse

import aiohttp
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

import dashboard_server as core
from utils import alt_intel

router = APIRouter()


@router.get("/login")
def login(request: Request, next: str | None = None, db: sqlite3.Connection = Depends(core.get_db)):
    if not core.DISCORD_CLIENT_ID or not core.DISCORD_CLIENT_SECRET:
        return HTMLResponse(
            "<h2>Error: DISCORD_CLIENT_ID o DISCORD_CLIENT_SECRET no configurados en el archivo .env</h2>",
            status_code=500,
        )

    state = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(64)
    code_challenge = base64.urlsafe_b64encode(
        hashlib.sha256(code_verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    safe_next = core._safe_next(next)
    now = datetime.datetime.now()
    cursor = db.cursor()
    cursor.execute("DELETE FROM web_oauth_states WHERE created_at < ?", ((now - datetime.timedelta(minutes=10)).isoformat(),))
    cursor.execute(
        "INSERT INTO web_oauth_states (state, code_verifier, next_path, created_at) VALUES (?, ?, ?, ?)",
        (state, code_verifier, safe_next, now.isoformat()),
    )
    db.commit()
    params = {
        "client_id": core.DISCORD_CLIENT_ID,
        "redirect_uri": core.DISCORD_REDIRECT_URI,
        "response_type": "code",
        "scope": "identify guilds",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    if next and "verify" in next:
        params["prompt"] = "consent"
    discord_auth_url = "https://discord.com/oauth2/authorize?" + urllib.parse.urlencode(params)
    resp = RedirectResponse(discord_auth_url, status_code=302)
    resp.set_cookie("dabot_oauth_state", state, httponly=True, secure=True, samesite="lax", max_age=600, path="/")
    resp.set_cookie("dabot_pkce_verifier", code_verifier, httponly=True, secure=True, samesite="lax", max_age=600, path="/")
    return resp


@router.get("/login/callback")
async def login_callback(
    request: Request,
    code: str,
    state: str | None = None,
    db: sqlite3.Connection = Depends(core.get_db),
    dabot_oauth_state: str | None = Cookie(None),
    dabot_pkce_verifier: str | None = Cookie(None),
):
    if not code:
        raise HTTPException(status_code=400, detail="Code parameter missing")
    if not state or not dabot_oauth_state or not hmac.compare_digest(state, dabot_oauth_state) or not dabot_pkce_verifier:
        raise HTTPException(status_code=400, detail="OAuth state inválido o caducado")

    def _take_oauth_state():
        """Lee el estado y lo borra: solo vale una vez."""
        row = db.execute(
            "SELECT code_verifier, next_path, created_at FROM web_oauth_states WHERE state = ?", (state,)
        ).fetchone()
        db.execute("DELETE FROM web_oauth_states WHERE state = ?", (state,))
        db.commit()
        return row

    oauth_state = await run_in_threadpool(_take_oauth_state)
    if not oauth_state:
        raise HTTPException(status_code=400, detail="OAuth state inválido o ya utilizado")
    created_at = datetime.datetime.fromisoformat(oauth_state[2])
    if created_at < datetime.datetime.now() - datetime.timedelta(minutes=10):
        raise HTTPException(status_code=400, detail="OAuth state caducado")
    if not hmac.compare_digest(str(oauth_state[0]), str(dabot_pkce_verifier)):
        raise HTTPException(status_code=400, detail="OAuth PKCE inválido")

    async with aiohttp.ClientSession(timeout=core._DISCORD_TIMEOUT) as session:
        data = {
            "client_id": core.DISCORD_CLIENT_ID,
            "client_secret": core.DISCORD_CLIENT_SECRET,
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": core.DISCORD_REDIRECT_URI,
            "code_verifier": dabot_pkce_verifier,
        }
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": core.DISCORD_USER_AGENT,
        }

        async with session.post("https://discord.com/api/v10/oauth2/token", data=data, headers=headers) as token_res:
            if token_res.status != 200:
                res_body = await token_res.text()
                core.logger.error(f"Failed to fetch oauth2 token: {res_body}")
                raise HTTPException(status_code=400, detail="Failed to retrieve access token from Discord")
            token_data = await token_res.json()
            access_token = token_data["access_token"]

        headers = {"Authorization": f"Bearer {access_token}", "User-Agent": core.DISCORD_USER_AGENT}
        async with session.get("https://discord.com/api/v10/users/@me", headers=headers) as user_res:
            if user_res.status != 200:
                raise HTTPException(status_code=400, detail="Failed to fetch user data")
            user_data = await user_res.json()

    session_id = secrets.token_hex(32)
    user_id = int(user_data["id"])
    username = (
        f"{user_data['username']}#{user_data.get('discriminator', '0000')}"
        if user_data.get("discriminator") and user_data["discriminator"] != "0"
        else user_data["username"]
    )
    avatar = user_data.get("avatar")
    expires_at = datetime.datetime.now() + datetime.timedelta(days=7)

    def _save_session():
        db.execute(
            "INSERT INTO web_sessions (session_id, user_id, username, avatar, access_token, expires_at) VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, user_id, username, avatar, access_token, expires_at.isoformat()),
        )
        db.commit()

    await run_in_threadpool(_save_session)

    dest = core._safe_next(oauth_state[1])
    response = RedirectResponse(dest, status_code=302)
    response.set_cookie(
        key="session_id",
        value=session_id,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
        max_age=7 * 24 * 60 * 60,
    )
    did = core._set_device_cookie(response, request)
    response.delete_cookie("dabot_oauth_state", path="/")
    response.delete_cookie("dabot_pkce_verifier", path="/")
    try:
        created = None
        if user_data.get("id"):
            created = datetime.datetime.utcfromtimestamp(((int(user_data["id"]) >> 22) + 1420070400000) / 1000).isoformat()
        await run_in_threadpool(
            alt_intel.record_sighting,
            db,
            user_id=user_id,
            guild_id=None,
            username=user_data.get("username") or username,
            global_name=user_data.get("global_name") or "",
            account_created=created or "",
            avatar_hash=avatar or "",
            public_flags=int(user_data.get("public_flags") or 0),
            ip=alt_intel.client_ip(request.headers, request.client.host if request.client else ""),
            country=request.headers.get("cf-ipcountry") or request.headers.get("CF-IPCountry") or "",
            device_id=did,
            user_agent=request.headers.get("user-agent") or "",
            source="dashboard",
        )
    except Exception as e:
        core.logger.warning("alt sighting on login failed: %s", e)
    return response


@router.get("/logout")
def logout(response: Response, session_id: str = Cookie(None), db: sqlite3.Connection = Depends(core.get_db)):
    if session_id:
        cursor = db.cursor()
        cursor.execute("DELETE FROM web_sessions WHERE session_id = ?", (session_id,))
        db.commit()
    response = RedirectResponse("/")
    response.delete_cookie("session_id", path="/")
    return response
