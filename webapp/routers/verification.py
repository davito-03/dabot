"""Verificación de miembros (captcha, VPN, multicuentas) y sus paneles de staff.

Movido desde dashboard_server.py. Lo que sigue en el núcleo se usa como core.NOMBRE
(se resuelve en cada llamada, así que los monkeypatch de los tests siguen valiendo).
"""
from starlette.concurrency import run_in_threadpool
import aiohttp
import asyncio
import datetime
import json
import random
import secrets
import sqlite3
import time
from fastapi import Cookie, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from utils import alt_intel, proxy_detect, verify_log
from fastapi import APIRouter

import dashboard_server as core
from webapp.models import (
    AltCaseActionPayload,
    VerificationSettingsPayload,
    VerifyFingerprint,
)

router = APIRouter()

_verify_hits: dict[str, list[float]] = {}


_CAPTCHA_EMOJIS = ["🍎", "🍌", "🍇", "🍉", "🍓", "🍍", "🍋", "🍊", "🍐", "🥝", "🍑", "🍒"]


def _verify_rate_ok(ip: str) -> bool:
    now = time.time()
    hits = [t for t in _verify_hits.get(ip, []) if now - t < 600]
    if len(hits) >= 12:
        _verify_hits[ip] = hits
        return False
    hits.append(now)
    _verify_hits[ip] = hits
    return True


async def _scope_alts_to_guild_members(guild_id: int, dossier, alerts, cases):
    """Drop linked accounts that are not currently in this Discord server."""
    ids = []
    if dossier:
        try:
            ids.append(int(dossier.get("user_id")))
        except (TypeError, ValueError):
            pass
        for a in dossier.get("alts") or []:
            try:
                ids.append(int(a.get("user_id")))
            except (TypeError, ValueError):
                pass
    for a in alerts or []:
        try:
            ids.append(int(a.get("user_a")))
            ids.append(int(a.get("user_b")))
        except (TypeError, ValueError):
            pass
    for c in cases or []:
        try:
            ids.append(int(c.get("user_id")))
        except (TypeError, ValueError):
            pass
        for m in c.get("matches") or []:
            try:
                ids.append(int(m.get("user_id")))
            except (TypeError, ValueError):
                pass
    present = await discord_members_present(guild_id, ids)
    if dossier is not None:
        dossier["alts"] = [a for a in (dossier.get("alts") or []) if int(a.get("user_id") or 0) in present]
        dossier["score"] = (dossier["alts"][0]["score"] if dossier["alts"] else 0)
        dossier["alts_in_guild_only"] = True
    if alerts is not None:
        alerts = [
            a for a in alerts
            if int(a.get("user_a") or 0) in present and int(a.get("user_b") or 0) in present
        ]
    if cases is not None:
        for c in cases:
            c["matches"] = [m for m in (c.get("matches") or []) if int(m.get("user_id") or 0) in present]
    return dossier, alerts, cases


async def discord_members_present(guild_id: int, user_ids) -> set[int]:
    """User IDs that are currently members of this guild. 404 = not in the server."""
    present: set[int] = set()
    seen = []
    for raw in user_ids or []:
        try:
            uid = int(raw)
        except (TypeError, ValueError):
            continue
        if uid in present or uid in seen:
            continue
        seen.append(uid)
        try:
            await core.discord_bot("GET", f"/guilds/{int(guild_id)}/members/{uid}")
            present.add(uid)
        except Exception:
            continue
        await asyncio.sleep(0.04)
    return present


def _snowflake_created(user_id: int) -> str:
    try:
        return datetime.datetime.utcfromtimestamp(((int(user_id) >> 22) + 1420070400000) / 1000).isoformat()
    except Exception:
        return ""


@router.get("/verify")
@router.get("/verify/{guild_id}")
def verify_page(request: Request, session_id: str | None = Cookie(None), guild_id: int | None = None):
    if not session_id:
        nxt = f"/verify/{guild_id}" if guild_id else "/verify"
        return RedirectResponse("/login?next=" + nxt)
    resp = core.render_page(request, "verify.html")
    core._set_device_cookie(resp, request)
    return resp


@router.get("/api/verify/switch-account")
def verify_logout(request: Request, g: int | None = None,
                       session_id: str | None = Cookie(None),
                       db: sqlite3.Connection = Depends(core.get_db)):
    """Log out of the wrong Discord account but keep the device cookie and store this account."""
    nxt = f"/verify/{g}" if g else "/verify"
    if session_id:
        cursor = db.cursor()
        cursor.execute(
            "SELECT user_id, username, avatar FROM web_sessions WHERE session_id = ?",
            (session_id,),
        )
        row = cursor.fetchone()
        if row:
            try:
                uid = int(row["user_id"] if hasattr(row, "keys") else row[0])
                uname = row["username"] if hasattr(row, "keys") else row[1]
                did = request.cookies.get("dabot_did") or secrets.token_hex(16)
                alt_intel.record_sighting(
                    db,
                    user_id=uid,
                    guild_id=int(g) if g else None,
                    username=uname or "",
                    account_created=_snowflake_created(uid),
                    ip=alt_intel.client_ip(request.headers, request.client.host if request.client else ""),
                    country=request.headers.get("cf-ipcountry") or request.headers.get("CF-IPCountry") or "",
                    device_id=did,
                    user_agent=request.headers.get("user-agent") or "",
                    source="verify_switch",
                )
            except Exception as e:
                core.logger.warning("verify logout sighting: %s", e)
            cursor.execute("DELETE FROM web_sessions WHERE session_id = ?", (session_id,))
            db.commit()
    resp = RedirectResponse("/login?next=" + nxt, status_code=302)
    resp.delete_cookie("session_id", path="/")
    core._set_device_cookie(resp, request)
    return resp


async def _inspect_request(request: Request, webrtc_ips=None, timezone: str = "") -> tuple[dict, str]:
    peer = request.client.host if request.client else ""
    ip = alt_intel.client_ip(request.headers, peer)
    hdrs = {k: v for k, v in request.headers.items()}
    rtc = list(webrtc_ips or [])

    def _run():
        conn = sqlite3.connect(core.DB_PATH, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            return proxy_detect.inspect(
                conn, ip, headers=hdrs, webrtc_ips=rtc, timezone=timezone or "",
            )
        finally:
            conn.close()

    intel = await asyncio.get_running_loop().run_in_executor(None, _run)
    return intel, ip


@router.get("/api/verify/network")
async def api_verify_network(request: Request, user=Depends(core.get_current_user)):
    intel, _ip = await _inspect_request(request)
    return proxy_detect.public_payload(intel)


@router.get("/api/verify/challenge")
def api_verify_challenge(db: sqlite3.Connection = Depends(core.get_db), user=Depends(core.get_current_user)):
    alt_intel.ensure_schema_sync(db)
    token = secrets.token_urlsafe(18)
    options = random.sample(_CAPTCHA_EMOJIS, 5) + ["🦞"]
    random.shuffle(options)
    answer = options.index("🦞")
    db.execute(
        "INSERT INTO alt_captcha (token, answer, created_at, used) VALUES (?, ?, ?, 0)",
        (token, answer, datetime.datetime.utcnow().isoformat()),
    )
    db.commit()
    return {"token": token, "options": options, "hint": "lobster"}


@router.get("/api/verify/targets")
async def api_verify_targets(user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    bot_ids = set(await core.fetch_bot_guilds())
    user_guilds = await core.fetch_user_guilds(user, strict=False) or []
    visible_guild_ids = {
        str(g.get("id") or "") for g in user_guilds
        if str(g.get("id") or "") in bot_ids
    }
    numeric_guild_ids = [int(gid) for gid in visible_guild_ids]

    def _read_verification_config():
        if not numeric_guild_ids:
            return {}
        placeholders = ",".join("?" for _ in numeric_guild_ids)
        cursor = db.execute(
            f"SELECT guild_id, enabled FROM verification_config WHERE guild_id IN ({placeholders})",
            numeric_guild_ids,
        )
        return {str(row[0]): int(row[1] or 0) == 1 for row in cursor.fetchall()}

    configured_guilds = await run_in_threadpool(_read_verification_config)
    out = []
    for g in user_guilds:
        gid = str(g.get("id") or "")
        if gid not in bot_ids:
            continue
        out.append({
            "id": gid,
            "name": g.get("name") or gid,
            "icon": g.get("icon"),
            "configured": configured_guilds.get(gid, False),
        })
    out.sort(key=lambda x: (not x["configured"], (x["name"] or "").lower()))
    return {"guilds": out}


@router.get("/api/verify/preview/{guild_id}")
async def api_verify_preview(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    def _read_verification_config():
        return db.execute(
            "SELECT enabled, unverified_role_id, verified_role_id FROM verification_config WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()

    cfg = await run_in_threadpool(_read_verification_config)
    configured = bool(cfg and int(cfg[0] or 0) == 1)
    name, icon = str(guild_id), None
    try:
        g = await core.discord_bot("GET", f"/guilds/{guild_id}")
        name = g.get("name") or name
        icon = g.get("icon")
    except Exception:
        pass
    in_guild = False
    already = False
    try:
        member = await core.discord_bot("GET", f"/guilds/{guild_id}/members/{user['user_id']}")
        in_guild = True
        if configured and cfg:
            already = str(cfg[2]) in [str(r) for r in member.get("roles", [])]
    except Exception:
        in_guild = False
    return {
        "id": str(guild_id),
        "name": name,
        "icon": icon,
        "configured": configured,
        "in_guild": in_guild,
        "already_verified": already,
    }


async def _record_verification_event(db, **kwargs):
    """Persist a verification row, audit event, and Discord staff log."""
    try:
        def _record():
            verify_log.ensure_schema_sync(db)
            return verify_log.record_full_sync(db, **kwargs)

        eid, ch_id, embed = await run_in_threadpool(_record)
    except Exception as e:
        core.logger.warning("verification event write failed: %s", e)
        return None
    if ch_id:
        try:
            await core.discord_bot("POST", f"/channels/{int(ch_id)}/messages", {"embeds": [embed]})
        except Exception as e:
            core.logger.warning("verification discord log failed: %s", e)
    return eid


async def _post_alt_case_embed(guild_id: int, case_id: int, user: dict, risk: dict, matches: list,
                               evidence: dict, pending: bool, db=None):
    channel_id = await run_in_threadpool(alt_intel.alts_channel_id, db, guild_id) if db is not None else alt_intel.yaml_alts_channel(guild_id)
    if not channel_id:
        core.logger.warning("No logs.alts channel for guild %s — skip Discord alt alert", guild_id)
        return
    label = {"critical": "CRÍTICO", "high": "ALTO", "medium": "MEDIO", "low": "BAJO"}.get(risk.get("label"), "?")
    color = {"critical": 0xFB7185, "high": 0xF97316, "medium": 0xFBBF24, "low": 0x34D399}.get(risk.get("label"), 0xFBBF24)
    lines = []
    for m in (matches or [])[:8]:
        reasons = ", ".join(m.get("reasons") or [])
        lines.append(f"• <@{m['user_id']}> `{m['user_id']}` — {m.get('score')}% · {reasons}")
    signals = evidence.get("signals") or risk.get("signals") or []
    sig_line = f"**Señales:** {', '.join(signals)}\n" if signals else ""
    desc = (
        f"**Cuenta:** <@{user['user_id']}> `{user['user_id']}` · {user.get('username') or ''}\n"
        f"**Riesgo:** **{risk.get('score', 0)}/100 · {label}**\n"
        f"**Edad de cuenta:** {risk.get('age_days') if risk.get('age_days') is not None else '?'} días\n"
        f"**Red:** `{evidence.get('ip_code') or '—'} · {evidence.get('net_code') or '—'}`\n"
        f"**Cliente:** {evidence.get('ua_summary') or '—'}\n"
        f"{sig_line}"
        f"**Estado:** {'pendiente de staff' if pending else 'auto-verificado'}\n"
    )
    if lines:
        desc += "\n**Cuentas ligadas**\n" + "\n".join(lines)
    body = {
        "embeds": [{
            "title": "🦞 Intento de verificación · multicuenta / riesgo",
            "description": desc[:4000],
            "color": color,
            "footer": {"text": f"Caso #{case_id} · dabot.davito.es/verify"},
        }],
        "components": [{
            "type": 1,
            "components": [
                {"type": 2, "style": 3, "label": "Aprobar", "custom_id": f"dabot:alt:ok:{case_id}"},
                {"type": 2, "style": 2, "label": "Denegar", "custom_id": f"dabot:alt:no:{case_id}"},
                {"type": 2, "style": 4, "label": "Banear", "custom_id": f"dabot:alt:ban:{case_id}"},
                {"type": 2, "style": 1, "label": "Permitir siempre", "custom_id": f"dabot:alt:always:{case_id}"},
            ],
        }] if (pending or matches) else [],
    }
    try:
        msg = await core.discord_bot("POST", f"/channels/{channel_id}/messages", body)
        mid = msg.get("id")
        if mid:
            # attach later via caller with db
            return int(channel_id), int(mid)
    except Exception as e:
        core.logger.warning("alt case discord post failed: %s", e)
    return None


async def verify_turnstile(token: str, ip: str) -> bool:
    if not core.CF_TURNSTILE_SECRET_KEY:
        return True
    if not token:
        return False
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4)) as session:
            payload = {
                "secret": core.CF_TURNSTILE_SECRET_KEY,
                "response": token,
                "remoteip": ip,
            }
            async with session.post("https://challenges.cloudflare.com/turnstile/v0/siteverify", data=payload) as resp:
                data = await resp.json()
                return bool(data.get("success"))
    except Exception as e:
        core.logger.warning("turnstile siteverify failed: %s", e)
        return True


@router.post("/api/verify/complete")
async def api_verify_complete(payload: VerifyFingerprint, request: Request,
                              user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    try:
        guild_id = int(str(payload.guild_id).strip())
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Servidor inválido.")
    ip = alt_intel.client_ip(request.headers, request.client.host if request.client else "")
    if not _verify_rate_ok(ip or "0"):
        raise HTTPException(status_code=429, detail="Demasiados intentos. Espera unos minutos.")
    if (payload.website or "").strip():
        raise HTTPException(status_code=400, detail="Captcha inválido.")
    await run_in_threadpool(alt_intel.ensure_schema_sync, db)
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, "SELECT answer, used, created_at FROM alt_captcha WHERE token = ?", (payload.challenge_token or "",))
    cap = await run_in_threadpool(cur.fetchone)
    if not cap:
        raise HTTPException(status_code=400, detail="Captcha caducado. Recarga la página.")
    answer = cap[0] if not hasattr(cap, "keys") else cap["answer"]
    used = cap[1] if not hasattr(cap, "keys") else cap["used"]
    created = cap[2] if not hasattr(cap, "keys") else cap["created_at"]
    if int(used or 0) == 1:
        raise HTTPException(status_code=400, detail="Captcha ya usado. Recarga.")
    try:
        age_s = (datetime.datetime.utcnow() - datetime.datetime.fromisoformat(str(created))).total_seconds()
        if age_s > 300:
            raise HTTPException(status_code=400, detail="Captcha caducado. Recarga la página.")
        if age_s < 0.8:
            raise HTTPException(status_code=400, detail="Demasiado rápido. Inténtalo de nuevo.")
    except HTTPException:
        raise
    except Exception:
        pass
    if payload.challenge_pick is None or int(payload.challenge_pick) != int(answer):
        raise HTTPException(status_code=400, detail="Captcha incorrecto. Pulsa la langosta 🦞.")
    await run_in_threadpool(cur.execute, "UPDATE alt_captcha SET used = 1 WHERE token = ?", (payload.challenge_token,))
    await run_in_threadpool(db.commit)

    cookie_did = request.cookies.get("dabot_did") or ""
    js_did = (payload.js_device_id or "").strip()[:64]
    did = cookie_did or js_did or secrets.token_hex(16)
    fp = payload.dict()
    for k in ("guild_id", "js_device_id", "challenge_token", "challenge_pick", "website", "webrtc_ips"):
        fp.pop(k, None)

    intel, ip = await _inspect_request(
        request, webrtc_ips=payload.webrtc_ips or [], timezone=payload.timezone or "",
    )
    # Re-bind ip from trusted extractor (already done inside inspect). Keep CF country.
    ip = intel.get("ip") or ip
    proxy_extra = {
        "blocked": bool(intel.get("blocked")),
        "kinds": intel.get("kinds") or [],
        "reasons": intel.get("reasons") or [],
        "isp": intel.get("isp") or "",
        "org": intel.get("org") or "",
        "asn": intel.get("asn") or "",
        "city": intel.get("city") or "",
        "hosting": bool(intel.get("hosting")),
        "proxy_flag": bool(intel.get("proxy_flag")),
        "mobile": bool(intel.get("mobile")),
        "cf_country": intel.get("cf_country") or "",
        "webrtc": intel.get("webrtc") or [],
        "source": intel.get("source") or "",
    }
    try:
        result = await run_in_threadpool(alt_intel.record_sighting,
            db,
            user_id=int(user["user_id"]),
            guild_id=guild_id,
            username=user.get("username") or "",
            account_created=_snowflake_created(user["user_id"]),
            avatar_hash=user.get("avatar") or "",
            ip=ip,
            country=request.headers.get("cf-ipcountry") or request.headers.get("CF-IPCountry") or "",
            device_id=did,
            fingerprint=fp,
            user_agent=request.headers.get("user-agent") or "",
            source="verify",
        )
        if js_did and js_did != did:
            await run_in_threadpool(alt_intel.record_sighting,
                db,
                user_id=int(user["user_id"]),
                guild_id=guild_id,
                username=user.get("username") or "",
                account_created=_snowflake_created(user["user_id"]),
                ip=ip,
                device_id=js_did,
                fingerprint=fp,
                user_agent=request.headers.get("user-agent") or "",
                source="verify_js",
            )
    except Exception as e:
        core.logger.error("verify complete record failed: %s", e)
        raise HTTPException(status_code=500, detail="No se pudo registrar el dispositivo.")

    if payload.turnstile_token:
        valid_turnstile = await verify_turnstile(payload.turnstile_token, ip)
        if not valid_turnstile:
            raise HTTPException(status_code=400, detail="Fallo de verificación de seguridad Turnstile.")

    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, 
        """SELECT enabled, unverified_role_id, verified_role_id, security_level, 
                  min_account_age_days, block_default_avatar, quarantine_alts, cross_server_check 
           FROM verification_config WHERE guild_id = ?""",
        (guild_id,),
    )
    cfg = await run_in_threadpool(cursor.fetchone)
    sec_level = cfg[3] if cfg and len(cfg) > 3 and cfg[3] else "normal"
    min_age_days = int(cfg[4] or 0) if cfg and len(cfg) > 4 else 0
    block_default_av = bool(cfg[5]) if cfg and len(cfg) > 5 else False
    quarantine_alts = bool(cfg[6]) if cfg and len(cfg) > 6 and cfg[6] is not None else True
    cross_check = bool(cfg[7]) if cfg and len(cfg) > 7 and cfg[7] is not None else True
    verified = False
    already = False
    in_guild = False
    pending = False
    guild_name = str(guild_id)
    try:
        ginfo = await core.discord_bot("GET", f"/guilds/{guild_id}")
        guild_name = ginfo.get("name") or guild_name
    except Exception:
        pass

    timezone_mismatch = False
    if payload.timezone_offset is not None and intel.get("country"):
        ip_country = str(intel.get("country") or "").upper()
        if ip_country in {"ES", "FR", "DE", "IT", "PT", "UK", "GB"} and payload.timezone_offset > 120:
            timezone_mismatch = True

    event_extra = {
        "code": "",
        "guild_name": guild_name,
        "proxy": proxy_extra,
        "ua": request.headers.get("user-agent") or "",
        "timezone": payload.timezone or "",
        "timezone_offset": payload.timezone_offset,
        "timezone_mismatch": timezone_mismatch,
        "lang": payload.lang or "",
        "platform": payload.platform or "",
        "screen": payload.screen or "",
        "hardware": payload.hardware,
        "cf_country": request.headers.get("cf-ipcountry") or request.headers.get("CF-IPCountry") or "",
    }

    if intel.get("blocked"):
        try:
            await _record_verification_event(
                db,
                guild_id=guild_id,
                user_id=int(user["user_id"]),
                username=user.get("username") or "",
                avatar=user.get("avatar") or "",
                method="web",
                status="vpn",
                risk_score=None,
                risk_label=(intel.get("kinds") or ["vpn"])[0],
                ip=ip,
                ip_masked=(result.get("ip_masked") if isinstance(result, dict) else "") or "",
                country=intel.get("country") or event_extra["cf_country"],
                device_id=did,
                extra={**event_extra, "code": "vpn"},
            )
        except Exception as e:
            core.logger.warning("vpn verification log failed: %s", e)
        resp = JSONResponse({
            "verified": False,
            "already_verified": False,
            "pending": False,
            "in_guild": False,
            "guild_name": guild_name,
            "code": "vpn",
            "proxy": proxy_detect.public_payload(intel),
            "troubleshooting": {
                "title": "Conexión Bloqueada por VPN o Proxy",
                "reason": "El sistema ha detectado una red VPN, proxy o centro de datos anónimo. Para evitar multicuentas y accesos no autorizados, se requiere una conexión directa.",
                "user_steps": [
                    "Desactiva tu aplicación de VPN (NordVPN, ExpressVPN, Surfshark, Proton, WARP, etc.).",
                    "En dispositivos Apple (iPhone/iPad/Mac), desactiva iCloud Private Relay en Ajustes → iCloud.",
                    "Cierra completamente el navegador y vuelve a entrar en dabot.davito.es/verify."
                ],
                "admin_steps": [
                    "Si tu servidor necesita aceptar excepciones, un moderador puede aprobar la verificación manualmente desde los registros de seguridad."
                ]
            }
        })
        core._set_device_cookie(resp, request)
        return resp

    matches = result.get("matches") or []
    device_accounts = await run_in_threadpool(alt_intel.accounts_on_device, db, did)
    candidate_ids = [int(user["user_id"])]
    for m in matches:
        try:
            candidate_ids.append(int(m["user_id"]))
        except (TypeError, ValueError, KeyError):
            pass
    candidate_ids.extend(device_accounts)
    present = await discord_members_present(guild_id, candidate_ids)
    present.add(int(user["user_id"]))
    matches = alt_intel.matches_in_guild(matches, present)
    device_n = len([u for u in device_accounts if int(u) in present])

    reputation = await run_in_threadpool(alt_intel.check_threat_reputation, db, int(user["user_id"])) if cross_check else {"flagged": False}
    acct_age = alt_intel.account_age_days(_snowflake_created(user["user_id"]), int(user["user_id"]))
    age_violation = (min_age_days > 0 and acct_age is not None and acct_age < min_age_days)
    avatar_violation = (block_default_av and not bool(user.get("avatar")))

    risk = alt_intel.compute_risk(
        matches,
        account_created=_snowflake_created(user["user_id"]),
        user_id=int(user["user_id"]),
        device_account_count=device_n,
        avatar_hash=user.get("avatar") or "",
        public_flags=int(user.get("public_flags") or 0),
        reputation=reputation,
        timezone_mismatch=timezone_mismatch,
    )
    policy = await run_in_threadpool(alt_intel.get_policy, db, guild_id, int(user["user_id"]))
    linked_allow = False
    for m in matches:
        if await run_in_threadpool(alt_intel.get_policy, db, guild_id, int(m["user_id"])) == "allow_always":
            linked_allow = True
            break

    detected = bool(matches) or age_violation or avatar_violation or bool(reputation.get("flagged"))
    auto_ok = (not detected) or policy == "allow_always" or linked_allow
    if policy == "deny" or reputation.get("flagged") or (sec_level == "strict" and risk["score"] >= 40):
        auto_ok = False
    hold = (detected and not auto_ok) or (quarantine_alts and bool(matches) and not auto_ok)
    ip_codes = alt_intel.public_ip_codes(ip)
    evidence = {
        "ip_code": ip_codes.get("exact"),
        "net_code": ip_codes.get("net"),
        "country": (intel.get("cf_country") or intel.get("country") or "")[:8],
        "ua_summary": alt_intel.ua_summary(request.headers.get("user-agent") or ""),
        "device_accounts": device_n,
        "signals": risk.get("signals") or [],
    }
    if age_violation:
        evidence["age_violation"] = f"{acct_age}d < {min_age_days}d"
    if avatar_violation:
        evidence["avatar_violation"] = "default_avatar"
    if reputation.get("flagged"):
        evidence["reputation_alert"] = reputation.get("reason")
    case_id = None
    if detected:
        case_id = await run_in_threadpool(alt_intel.create_case,
            db,
            guild_id=guild_id,
            user_id=int(user["user_id"]),
            username=user.get("username") or "",
            risk=risk,
            matches=matches,
            evidence=evidence,
        )
        posted = await _post_alt_case_embed(
            guild_id, case_id, user, risk, matches, evidence, pending=hold, db=db,
        )
        if posted:
            await run_in_threadpool(alt_intel.attach_case_message, db, case_id, posted[0], posted[1])
        try:
            await run_in_threadpool(cursor.execute, 
                """INSERT INTO audit_events (guild_id, event_type, actor_id, target_id, channel_id, summary, extra, timestamp)
                   VALUES (?, 'verification', ?, ?, NULL, ?, ?, ?)""",
                (
                    guild_id, user["user_id"], user["user_id"],
                    f"Verificación riesgo {risk['score']}/100 ({risk['label']}) · {len(matches)} ligadas",
                    json.dumps({"case_id": case_id, "matches": matches[:8], "risk": risk}, ensure_ascii=False),
                    datetime.datetime.utcnow().isoformat(),
                ),
            )
            await run_in_threadpool(db.commit)
        except Exception as e:
            core.logger.warning("alt audit write failed: %s", e)

    message = "noconfig"
    troubleshooting = None
    if cfg and int(cfg[0] or 0) == 1:
        unverified_id, verified_id = int(cfg[1]), int(cfg[2])
        try:
            member = await core.discord_bot("GET", f"/guilds/{guild_id}/members/{user['user_id']}")
            in_guild = True
            roles = [int(r) for r in member.get("roles", [])]
            if verified_id in roles:
                already = True
                verified = True
                message = "already"
            elif hold:
                pending = True
                message = "pending"
                troubleshooting = {
                    "title": "Verificación Retenida por Seguridad",
                    "reason": "El sistema ha puesto temporalmente tu intento en revisión preventiva de seguridad.",
                    "user_steps": [
                        "Se ha generado un caso preventivo para el equipo de moderación del servidor.",
                        "Un moderador revisará tu solicitud para darte acceso manualmente.",
                        "No es necesario repetir el formulario mientras se encuentre en revisión."
                    ],
                    "admin_steps": [
                        "Revisa el canal de registros de seguridad de Dabot en tu servidor.",
                        "Pulsa el botón 'Aprobar' en el aviso generado para otorgar el rol de verificado de inmediato."
                    ]
                }
            else:
                roles.append(verified_id)
                roles = [r for r in roles if r != unverified_id]
                await core.discord_bot(
                    "PATCH",
                    f"/guilds/{guild_id}/members/{user['user_id']}",
                    {"roles": [str(r) for r in roles]},
                )
                verified = True
                message = "ok"
        except HTTPException as e:
            message = "role"
            core.logger.warning("verify role grant failed: %s", e.detail)
            troubleshooting = {
                "title": "Error de Permisos y Jerarquía de Discord",
                "reason": "Dabot no tiene permisos suficientes para asignarte el rol de verificado en Discord (jerarquía de roles insuficiente o falta el permiso Gestionar Roles).",
                "user_steps": [
                    "Tu comprobación de seguridad fue exitosa, pero Discord impidió que el bot te asignara el rol automáticamente.",
                    "Avisa a un administrador del servidor para que coloque el rol de Dabot por encima del rol de verificado."
                ],
                "admin_steps": [
                    "En Discord, ve a Ajustes del Servidor ➔ Roles.",
                    "Arrastra el rol Dabot 🦞 para situarlo por encima del rol asignado a los usuarios verificados.",
                    "Asegúrate de que el rol de Dabot tenga activado el permiso 'Gestionar Roles'.",
                    "Tras ajustarlo, el usuario solo tendrá que recargar y verificar de nuevo para recibir el rol."
                ]
            }
        except Exception as e:
            message = "role"
            core.logger.warning("verify role grant failed: %s", e)
            troubleshooting = {
                "title": "Error al Asignar Rol en Discord",
                "reason": f"Ocurrió un error inesperado al otorgar el rol: {e}",
                "user_steps": [
                    "Tu verificación técnica ha sido registrada.",
                    "Contacta al staff del servidor para que revisen los permisos de Dabot."
                ],
                "admin_steps": [
                    "Comprueba que el bot tenga el permiso 'Gestionar Roles' y su rol esté por encima del rol verificado."
                ]
            }
    else:
        troubleshooting = {
            "title": "Servidor No Configurado",
            "reason": "Este servidor aún no tiene activada o configurada la verificación con roles.",
            "user_steps": [
                "Notifica a los administradores o moderadores del servidor para que activen el sistema de verificación."
            ],
            "admin_steps": [
                "Entra a dabot.davito.es/dashboard y configura los roles en el módulo de Verificación, o ejecuta /verification setup en Discord."
            ]
        }

    resp = {
        "verified": verified,
        "already_verified": already,
        "pending": pending,
        "in_guild": in_guild,
        "guild_name": guild_name,
        "code": message,
        "matches": len(matches),
        "risk": risk,
        "case_id": case_id,
        "troubleshooting": troubleshooting,
    }
    status_map = {
        "ok": "ok",
        "already": "already",
        "pending": "pending",
        "role": "fail",
        "noconfig": "fail",
    }
    try:
        await _record_verification_event(
            db,
            guild_id=guild_id,
            user_id=int(user["user_id"]),
            username=user.get("username") or "",
            avatar=user.get("avatar") or "",
            method="web",
            status=status_map.get(message, "ok"),
            risk_score=(risk or {}).get("score"),
            risk_label=(risk or {}).get("label") or "",
            ip=ip,
            ip_masked=result.get("ip_masked") or "",
            country=result.get("country") or request.headers.get("cf-ipcountry") or request.headers.get("CF-IPCountry") or "",
            device_id=did,
            case_id=case_id,
            extra={**event_extra, "code": message, "matches": len(matches)},
        )
    except Exception as e:
        core.logger.warning("verification complete log failed: %s", e)
    response = JSONResponse(resp)
    core._set_device_cookie(response, request)
    return response


_ALT_ACTION_STATUS = {"ok": "approved", "no": "denied", "ban": "banned", "always": "allow_always"}


_ALT_ACTION_COLOR = {"ok": 0x00FF88, "always": 0x00FF88, "no": 0xF97316, "ban": 0xFB7185}


async def _patch_alt_case_message(case: dict, result_txt: str, actor: dict, new_status: str, color: int):
    ch, mid = case.get("channel_id"), case.get("message_id")
    if not ch or not mid:
        return
    uname = actor.get("username") or str(actor.get("user_id"))
    desc = (
        f"**Cuenta:** <@{case.get('user_id')}> `{case.get('user_id')}` · {case.get('username') or ''}\n"
        f"**Riesgo:** **{case.get('score', 0)}/100 · {(case.get('risk') or '').upper()}**\n"
        f"**Resolución:** {result_txt}\n"
        f"Por **{uname}** (`{actor.get('user_id')}`) desde el panel · `{new_status}`"
    )
    try:
        await core.discord_bot("PATCH", f"/channels/{ch}/messages/{mid}", {
            "embeds": [{
                "title": "🦞 Caso de multicuenta resuelto",
                "description": desc[:4000],
                "color": color,
                "footer": {"text": f"Caso #{case.get('id')} · dabot.davito.es"},
            }],
            "components": [],
        })
    except Exception as e:
        core.logger.warning("alt case discord patch failed: %s", e)


async def _grant_verified_roles(guild_id: int, target_id: int, db: sqlite3.Connection) -> str:
    cursor = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cursor.execute, 
        "SELECT unverified_role_id, verified_role_id FROM verification_config WHERE guild_id = ?",
        (int(guild_id),),
    )
    cfg = await run_in_threadpool(cursor.fetchone)
    if not cfg:
        return " (sin configuración de verificación)"
    unverified_id = int(cfg[0] or 0)
    verified_id = int(cfg[1] or 0)
    try:
        member = await core.discord_bot("GET", f"/guilds/{guild_id}/members/{target_id}")
    except Exception:
        return " (el usuario no está en el servidor)"
    roles = [str(r) for r in (member.get("roles") or [])]
    if unverified_id and str(unverified_id) in roles:
        roles = [r for r in roles if r != str(unverified_id)]
    if verified_id and str(verified_id) not in roles:
        roles.append(str(verified_id))
    try:
        await core.discord_bot("PATCH", f"/guilds/{guild_id}/members/{target_id}", {"roles": roles})
    except Exception as e:
        core.logger.warning("alt case role grant failed: %s", e)
        return " (no pude cambiar roles: jerarquía o permisos)"
    return ""


async def apply_alt_case_action(db: sqlite3.Connection, case_id: int, action: str, actor: dict) -> dict:
    action = (action or "").strip().lower()
    if action not in _ALT_ACTION_STATUS:
        raise HTTPException(status_code=400, detail="Acción inválida. Usa ok, no, ban o always.")
    row = await run_in_threadpool(alt_intel.get_case, db, case_id)
    if not row:
        raise HTTPException(status_code=404, detail="Caso no encontrado.")
    case = alt_intel.serialize_case(row, show_full_ip=True)
    if case["status"] != "pending":
        raise HTTPException(status_code=409, detail=f"El caso ya está resuelto ({case['status']}).")
    guild_id = int(case["guild_id"])
    target_id = int(case["user_id"])
    new_status = _ALT_ACTION_STATUS[action]
    note = ""
    if action in ("ok", "always"):
        note = await _grant_verified_roles(guild_id, target_id, db)
        if action == "always":
            await run_in_threadpool(alt_intel.set_policy, db, guild_id, target_id, "allow_always", actor["user_id"])
            result_txt = f"Permitido siempre meter multicuentas.{note}"
        else:
            result_txt = f"Multicuenta aprobada. Acceso concedido.{note}"
    elif action == "no":
        await run_in_threadpool(alt_intel.set_policy, db, guild_id, target_id, "deny", actor["user_id"])
        result_txt = "Multicuenta denegada. Se queda sin rol verificado."
    else:
        try:
            await core.discord_bot(
                "PUT",
                f"/guilds/{guild_id}/bans/{target_id}",
                {"delete_message_seconds": 0, "reason": f"Multicuenta caso #{case_id} desde el panel"},
            )
            result_txt = "Usuario baneado por multicuenta."
        except HTTPException as e:
            raise HTTPException(status_code=400, detail=f"No se pudo banear: {e.detail}")
        try:
            await run_in_threadpool(db.execute, 
                """INSERT INTO infractions (user_id, guild_id, moderator_id, type, reason, timestamp, status)
                   VALUES (?, ?, ?, 'ban', ?, ?, 'active')""",
                (
                    target_id, guild_id, actor["user_id"],
                    f"Multicuenta caso #{case_id} desde el panel",
                    datetime.datetime.utcnow().isoformat(),
                ),
            )
            await run_in_threadpool(db.commit)
        except Exception as e:
            core.logger.warning("alt case infraction write failed: %s", e)

    await run_in_threadpool(alt_intel.resolve_case, db, case_id, new_status, actor["user_id"])
    await _patch_alt_case_message(case, result_txt, actor, new_status, _ALT_ACTION_COLOR[action])
    try:
        v_status = "ok" if action in ("ok", "always") else "denied"
        await _record_verification_event(
            db,
            guild_id=guild_id,
            user_id=target_id,
            username=case.get("username") or "",
            avatar="",
            method="alt_approve",
            status=v_status,
            risk_score=case.get("score"),
            risk_label=case.get("risk") or "",
            ip=alt_intel.ip_meta(str(case.get("ip") or "").split()[0]).get("ip_full") or "",
            case_id=case_id,
            actor_id=actor["user_id"],
            extra={"action": action, "new_status": new_status, "source": "dashboard"},
        )
    except Exception as e:
        core.logger.warning("alt verification log failed: %s", e)
    try:
        await run_in_threadpool(db.execute, 
            """INSERT INTO audit_events (guild_id, event_type, actor_id, target_id, channel_id, summary, extra, timestamp)
               VALUES (?, 'alts', ?, ?, NULL, ?, ?, ?)""",
            (
                guild_id, actor["user_id"], target_id,
                f"Caso #{case_id} → {new_status}",
                json.dumps({"case_id": case_id, "action": action, "status": new_status}, ensure_ascii=False),
                datetime.datetime.utcnow().isoformat(),
            ),
        )
        await run_in_threadpool(db.commit)
    except Exception as e:
        core.logger.warning("alt case audit write failed: %s", e)
    case["status"] = new_status
    case["resolved_by"] = str(actor["user_id"])
    return {"status": "success", "case_id": case_id, "new_status": new_status, "message": result_txt, "case": case}


@router.get("/api/guilds/{guild_id}/alts")
async def api_guild_alts(guild_id: int, q: str | None = None, user=Depends(core.get_current_user),
                         db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["view_infractions", "kick", "ban", "warn", "manage_config"])
    show_full = user["user_id"] == core.SUPER_OWNER_ID
    digits = "".join(ch for ch in (q or "") if ch.isdigit())
    uid = int(digits) if digits else None
    def _read_alt_data():
        alerts = alt_intel.recent_alerts(db, current_guild=guild_id, viewer_id=user["user_id"], limit=40)
        cases = alt_intel.list_cases(db, guild_id=guild_id, user_id=uid, limit=50, show_full_ip=show_full)
        dossier = alt_intel.user_dossier(db, uid, current_guild=guild_id, viewer_id=user["user_id"]) if uid else None
        network = int(guild_id) in alt_intel.network_guilds(db)
        return alerts, cases, dossier, network

    alerts, cases, dossier, net = await run_in_threadpool(_read_alt_data)
    dossier, alerts, cases = await _scope_alts_to_guild_members(guild_id, dossier, alerts, cases)
    return {
        "network": net,
        "is_super_owner": show_full,
        "alerts": alerts,
        "cases": cases,
        "dossier": dossier,
        "alts_scope": "guild_members",
    }


@router.get("/api/guilds/{guild_id}/alts/{user_id}")
async def api_guild_alt_user(guild_id: int, user_id: int, user=Depends(core.get_current_user),
                             db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["view_infractions", "kick", "ban", "warn", "manage_config"])
    dossier = await run_in_threadpool(alt_intel.user_dossier, db, user_id, current_guild=guild_id, viewer_id=user["user_id"])
    dossier, _, _ = await _scope_alts_to_guild_members(guild_id, dossier, None, None)
    return dossier


@router.post("/api/guilds/{guild_id}/alts/cases/{case_id}")
async def api_guild_alt_resolve(guild_id: int, case_id: int, payload: AltCaseActionPayload,
                               user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    await core.require_guild_staff(user, guild_id, db, extra=["ban", "kick", "warn", "manage_config"])
    row = await run_in_threadpool(alt_intel.get_case, db, case_id)
    if not row:
        raise HTTPException(status_code=404, detail="Caso no encontrado.")
    case = alt_intel.serialize_case(row)
    if int(case["guild_id"]) != int(guild_id):
        raise HTTPException(status_code=403, detail="Este caso no es de este servidor.")
    return await apply_alt_case_action(db, case_id, payload.action, user)


@router.get("/api/guilds/{guild_id}/verifications")
async def api_guild_verifications(
    guild_id: int,
    q: str | None = None,
    method: str | None = None,
    status: str | None = None,
    people: int = 1,
    limit: int = 120,
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db),
):
    await core.require_guild_staff(user, guild_id, db, extra=["view_infractions", "kick", "ban", "warn", "manage_config"])
    show_full = user["user_id"] == core.SUPER_OWNER_ID
    def _read_verifications():
        verify_log.ensure_schema_sync(db)
        stats = verify_log.stats_sync(db, guild_id)
        people_rows = verify_log.list_people_sync(
            db, guild_id=guild_id, q=q, limit=min(int(limit or 120), 400), show_full_ip=show_full,
        )
        events = verify_log.list_events_sync(
            db, guild_id=guild_id, method=method or None, status=status or None, q=q,
            limit=min(int(limit or 120), 400), show_full_ip=show_full,
        )
        log_ch = verify_log.channel_id_sync(db, guild_id)
        return stats, people_rows, events, log_ch

    stats, people_rows, events, log_ch = await run_in_threadpool(_read_verifications)
    return {
        "is_super_owner": show_full,
        "stats": stats,
        "people": people_rows,
        "events": events,
        "log_channel_id": str(log_ch) if log_ch else "",
    }


@router.get("/api/guilds/{guild_id}/verification/settings")
async def api_get_guild_verification_settings(
    guild_id: int,
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db),
):
    await core.require_guild_staff(user, guild_id, db, extra=["manage_config"])
    await run_in_threadpool(alt_intel.ensure_schema_sync, db)
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, """
        SELECT enabled, verification_type, verification_channel_id, unverified_role_id, verified_role_id,
               alts_channel_id, security_level, min_account_age_days, block_default_avatar,
               quarantine_alts, cross_server_check
        FROM verification_config WHERE guild_id = ?
    """, (guild_id,))
    row = await run_in_threadpool(cur.fetchone)
    if not row:
        return {
            "enabled": False,
            "verification_type": "web",
            "verification_channel_id": "",
            "unverified_role_id": "",
            "verified_role_id": "",
            "alts_channel_id": "",
            "security_level": "normal",
            "min_account_age_days": 0,
            "block_default_avatar": False,
            "quarantine_alts": True,
            "cross_server_check": True,
        }
    return {
        "enabled": bool(row[0]),
        "verification_type": row[1] or "web",
        "verification_channel_id": str(row[2]) if row[2] else "",
        "unverified_role_id": str(row[3]) if row[3] else "",
        "verified_role_id": str(row[4]) if row[4] else "",
        "alts_channel_id": str(row[5]) if row[5] else "",
        "security_level": row[6] or "normal",
        "min_account_age_days": int(row[7] or 0),
        "block_default_avatar": bool(row[8]),
        "quarantine_alts": bool(row[9] if row[9] is not None else 1),
        "cross_server_check": bool(row[10] if row[10] is not None else 1),
    }


@router.post("/api/guilds/{guild_id}/verification/settings")
async def api_save_guild_verification_settings(
    guild_id: int,
    payload: VerificationSettingsPayload,
    user=Depends(core.get_current_user),
    db: sqlite3.Connection = Depends(core.get_db),
):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data.get("is_admin") and "manage_config" not in perm_data.get("permissions", []):
        raise HTTPException(status_code=403, detail="Forbidden")

    await run_in_threadpool(alt_intel.ensure_schema_sync, db)
    cur = await run_in_threadpool(db.cursor)
    await run_in_threadpool(cur.execute, "SELECT 1 FROM verification_config WHERE guild_id = ?", (guild_id,))
    if await run_in_threadpool(cur.fetchone):
        await run_in_threadpool(cur.execute, """
            UPDATE verification_config SET
                security_level = ?,
                min_account_age_days = ?,
                block_default_avatar = ?,
                quarantine_alts = ?,
                cross_server_check = ?
            WHERE guild_id = ?
        """, (
            payload.security_level if payload.security_level in ("low", "normal", "high", "strict") else "normal",
            max(0, min(365, int(payload.min_account_age_days or 0))),
            1 if payload.block_default_avatar else 0,
            1 if payload.quarantine_alts else 0,
            1 if payload.cross_server_check else 0,
            guild_id
        ))
    else:
        await run_in_threadpool(cur.execute, """
            INSERT INTO verification_config (
                guild_id, enabled, verification_type, verification_channel_id, unverified_role_id, verified_role_id,
                security_level, min_account_age_days, block_default_avatar, quarantine_alts, cross_server_check
            ) VALUES (?, 0, 'web', 0, 0, 0, ?, ?, ?, ?, ?)
        """, (
            guild_id,
            payload.security_level if payload.security_level in ("low", "normal", "high", "strict") else "normal",
            max(0, min(365, int(payload.min_account_age_days or 0))),
            1 if payload.block_default_avatar else 0,
            1 if payload.quarantine_alts else 0,
            1 if payload.cross_server_check else 0,
        ))
    await run_in_threadpool(db.commit)
    return {"status": "success", "guild_id": str(guild_id), "settings": payload.dict()}
