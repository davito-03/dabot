import os
import sqlite3
import datetime
import json
import logging
import secrets
import asyncio
import time
import threading
import math
import base64
import hashlib
import hmac
import urllib.parse
import aiohttp
from fastapi import FastAPI, HTTPException, Request, Depends, Cookie
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel
from webapp.models import (  # noqa: F401  modelos compartidos por los routers
    AppealSubmissionRequest,
    LastFMSetRequest,
    PremiumUserModel,
    PremiumGuildModel,
    LiveSendModel,
    AnnouncementConfigModel,
    AnnouncementSendModel,
    AnnouncementEditModel,
    AltNetworkPayload,
    TemplateApplyPayload,
    ClientErrorReport,
    LotteryBuyRequest,
    ShopItemModel,
    PanelPayload,
    RolePayload,
    MemberPatchPayload,
    KickBanPayload,
    GuildDiscordPayload,
    WebhookCreatePayload,
    WebhookSendPayload,
    EmbedFieldModel,
    SendEmbedRequest,
    RolePermissionsPayload,
    CanvasCardConfig,
    InfractionPayload,
    AppealPayload,
    AppealResolvePayload,
    NukePayload,
    AntiraidPayload,
    AppealMessageRequest,
    MusicCommandModel,
    AiMusicSessionRequest,
    InternalAiPlaylistRequest,
    PlaylistCreateRequest,
    VerifyFingerprint,
    VerificationSettingsPayload,
    AltCaseActionPayload,
)
from dotenv import load_dotenv
from utils.helpers import BOT_INVITE_PERMISSIONS, invite_url
from utils import alt_intel
from utils import premium as premium_lib
from utils import health as health_lib
from utils import verify_log
from utils import proxy_detect
from utils import live_cache as live_cache_lib
from utils.lastfm import LastFMClient

load_dotenv()
from utils.envcheck import require_runtime_env
require_runtime_env("api")

# Setup logger
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("Dabot.Dashboard")

from webapp.routers.health import router as health_router
from webapp.routers.status import public_bot_status, router as status_router

PUBLIC_API_DOCS = os.environ.get("DABOT_PUBLIC_API_DOCS", "false").strip().lower() in {
    "1", "true", "yes", "on"
}

app = FastAPI(
    title="Dabot — Panel web",
    description="Dashboard y API de Dabot (davito.es).",
    version="3.1.0",
    docs_url="/docs" if PUBLIC_API_DOCS else None,
    redoc_url="/redoc" if PUBLIC_API_DOCS else None,
    openapi_url="/openapi.json" if PUBLIC_API_DOCS else None,
)


class RateLimitMiddleware:
    """Small dependency-free ASGI sliding-window limiter.

    The limiter deliberately keeps state in the process: dashboard workers are
    independently rate limited, while avoiding a new runtime dependency.
    """

    def __init__(self, app, max_requests: int = 120, window_seconds: float = 60.0):
        self.app = app
        self.max_requests = max(1, int(max_requests))
        self.window_seconds = max(0.1, float(window_seconds))
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()
        self._last_sweep = time.monotonic()

    def _key(self, scope) -> str:
        for k, v in scope.get("headers", ()):
            if k.lower() == b"cf-connecting-ip":
                ip = v.decode("latin1", errors="ignore").split(",")[0].strip()
                if ip:
                    return ip
        client = scope.get("client")
        return str(client[0] if client else "unknown")

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path") or ""
        if path in {"/healthz", "/api/healthz"}:
            await self.app(scope, receive, send)
            return
        # Los ficheros estáticos no cuentan: abrir el panel pide una quincena de golpe y
        # se comían el cupo de las llamadas a la API. Van cacheados y por la CDN.
        if path.startswith("/static/"):
            await self.app(scope, receive, send)
            return
        now = time.monotonic()
        key = self._key(scope)
        with self._lock:
            hits = [stamp for stamp in self._hits.get(key, ()) if now - stamp < self.window_seconds]
            allowed = len(hits) < self.max_requests
            if allowed:
                hits.append(now)
            self._hits[key] = hits
            if now - self._last_sweep > max(60.0, self.window_seconds):
                # Sin esto el diccionario guardaba para siempre una entrada por cada IP vista.
                self._last_sweep = now
                for stale in [k for k, v in self._hits.items() if not v or now - v[-1] >= self.window_seconds]:
                    del self._hits[stale]
        if not allowed:
            retry_after = max(1, math.ceil(self.window_seconds - (now - hits[0])))
            response = JSONResponse(
                {"detail": "Too many requests", "retry_after": retry_after},
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


app.add_middleware(
    RateLimitMiddleware,
    max_requests=int(os.environ.get("DASHBOARD_RATE_LIMIT", "120")),
    window_seconds=float(os.environ.get("DASHBOARD_RATE_WINDOW", "60")),
)
app.include_router(health_router)
app.include_router(status_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://dabot.davito.es",
        "https://davito.es",
        "https://www.davito.es",
        "http://localhost:8090",
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
# Nivel 5: casi el mismo tamaño que el 9 por defecto y un tercio del tiempo de CPU. La
# compresión corre en el bucle de eventos, así que cada milisegundo aquí frena al resto.
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)

@app.middleware("http")
async def add_security_and_cache_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), camera=(), microphone=(), payment=()"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

    is_widget = request.url.path.startswith("/widget/") or request.url.path.startswith("/api/widget/")

    if not is_widget:
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    else:
        response.headers["Access-Control-Allow-Origin"] = "*"
        if "X-Frame-Options" in response.headers:
            del response.headers["X-Frame-Options"]

    # Content Security Policy
    frame_ancestors = "frame-ancestors *; " if is_widget else "frame-ancestors 'none'; "
    # Sin 'unsafe-inline': solo scripts propios, de los CDN listados o con el nonce de
    # esta respuesta (render_page). Los handlers on*= están prohibidos.
    nonce = getattr(request.state, "csp_nonce", None)
    nonce_src = f"'nonce-{nonce}' " if nonce else ""
    csp = (
        "default-src 'self'; "
        f"script-src 'self' {nonce_src}https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://challenges.cloudflare.com; "
        "script-src-attr 'none'; "
        "object-src 'none'; "
        "worker-src 'self'; "
        "frame-src 'self' https://challenges.cloudflare.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdnjs.cloudflare.com; "
        "font-src 'self' https://fonts.gstatic.com https://cdnjs.cloudflare.com; "
        "img-src 'self' data: blob: https://davito.es https://cdn.discordapp.com https://*.discordapp.com https://*.discord.com https://media.discordapp.net https://*.fastly.net https://*.last.fm https://lastfm-img.freetls.fastly.net; "
        "connect-src 'self' https://discord.com https://cdn.discordapp.com https://*.discordapp.com https://*.discord.com https://media.discordapp.net https://davito.es https://challenges.cloudflare.com; "
        + frame_ancestors +
        "base-uri 'self'; "
        "form-action 'self' https://discord.com;"
    )
    response.headers["Content-Security-Policy"] = csp
    if request.url.path in ("/sw.js", "/static/sw.js"):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        response.headers["Service-Worker-Allowed"] = "/"
    elif request.url.path.startswith("/static/"):
        if "v=" in (getattr(request.url, "query", None) or "") or "v" in request.query_params:
            response.headers["Cache-Control"] = "public, max-age=604800, stale-while-revalidate=86400"
            response.headers["CDN-Cache-Control"] = "public, max-age=604800"
        else:
            response.headers["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=3600"
            response.headers["CDN-Cache-Control"] = "public, max-age=86400"
    elif request.url.path.startswith("/verify") or request.url.path in (
        "/", "/dashboard", "/help", "/privacy", "/terms", "/cookies", "/premium",
        "/comunidad", "/niveles", "/normas", "/cuenta", "/servers"
    ) or request.url.path.endswith(".html"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


@app.middleware("http")
async def csrf_protection(request: Request, call_next):
    protected = (
        request.method in {"POST", "PUT", "PATCH", "DELETE"}
        and request.url.path.startswith("/api/")
        # /api/internal/* is not for browsers: it requires X-Internal-Token instead.
        and not request.url.path.startswith("/api/internal/")
    )
    if protected:
        cookie_token = request.cookies.get("csrf_token")
        header_token = request.headers.get("x-csrf-token")
        if not cookie_token or not header_token or not hmac.compare_digest(cookie_token, header_token):
            return JSONResponse({"detail": "CSRF token missing or invalid"}, status_code=403)
    response = await call_next(request)
    csrf = request.cookies.get("csrf_token")
    if not csrf:
        response.set_cookie(
            "csrf_token", secrets.token_urlsafe(32), httponly=False,
            secure=True, samesite="lax", max_age=7 * 24 * 60 * 60, path="/"
        )
    else:
        _slide_cookie(response, "csrf_token", csrf, httponly=False, max_age=7 * 24 * 60 * 60)
    did = request.cookies.get("dabot_did")
    if did:
        _slide_cookie(response, "dabot_did", did, httponly=True, max_age=DEVICE_COOKIE_MAX_AGE)
    return response

DB_PATH = os.environ.get("DATABASE_PATH", "dabot.db")
SUPER_OWNER_ID = int(os.environ["SUPER_OWNER_ID"])
INTERNAL_API_TOKEN = os.environ.get("INTERNAL_API_TOKEN", "").strip()


DISCORD_CLIENT_ID = os.environ.get("DISCORD_CLIENT_ID", "")
DISCORD_CLIENT_SECRET = os.environ.get("DISCORD_CLIENT_SECRET", "")
DISCORD_REDIRECT_URI = os.environ.get("DISCORD_REDIRECT_URI", "https://dabot.davito.es/login/callback")
DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN", "")
# Cloudflare on discord.com blocks requests without a bot-style User-Agent (error 40333).
DISCORD_USER_AGENT = "DiscordBot (https://dabot.davito.es, 3.1.0)"


def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=8000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA cache_size=-64000")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
    finally:
        conn.close()

# --- INITIALIZE DATABASE FOR SESSIONS & CONFIGS ---


def _purge_expired_web_rows() -> int:
    """Delete expired dashboard sessions (they hold Discord access tokens) and OAuth states."""
    conn = sqlite3.connect(DB_PATH, timeout=10)
    try:
        conn.execute("PRAGMA busy_timeout=8000")
        now = datetime.datetime.now()
        cur = conn.execute("DELETE FROM web_sessions WHERE expires_at < ?", (now.isoformat(),))
        removed = cur.rowcount or 0
        conn.execute(
            "DELETE FROM web_oauth_states WHERE created_at < ?",
            ((now - datetime.timedelta(minutes=10)).isoformat(),),
        )
        conn.commit()
        return removed
    finally:
        conn.close()


async def _wal_checkpoint_loop():
    while True:
        try:
            removed = await run_in_threadpool(_purge_expired_web_rows)
            if removed:
                logger.info("Purged %s expired dashboard sessions.", removed)
        except Exception as e:
            logger.warning("Session purge failed: %s", e)
        await asyncio.sleep(1800)  # 30 minutes
        try:
            # PASSIVE never blocks the bot's writers (TRUNCATE could, causing "database is locked").
            conn = sqlite3.connect(DB_PATH, timeout=10)
            conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
            conn.close()
            logger.info("WAL checkpoint completed.")
        except Exception as e:
            logger.warning("WAL checkpoint failed: %s", e)

@app.on_event("startup")
async def _start_wal_checkpoint():
    asyncio.create_task(_wal_checkpoint_loop())

def init_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=8000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA cache_size=-64000")
    conn.execute("PRAGMA foreign_keys=ON")
    cursor = conn.cursor()
    # Create web sessions table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS web_sessions (
            session_id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            username TEXT NOT NULL,
            avatar TEXT,
            access_token TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS web_oauth_states (
            state TEXT PRIMARY KEY,
            code_verifier TEXT NOT NULL,
            next_path TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS webhook_events (
            provider TEXT NOT NULL,
            event_id TEXT NOT NULL,
            received_at TEXT NOT NULL,
            PRIMARY KEY (provider, event_id)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS premium_subscriptions (
            subscription_id TEXT PRIMARY KEY,
            user_id INTEGER,
            guild_id INTEGER,
            plan TEXT NOT NULL DEFAULT 'monthly',
            created_at TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS announcement_config (
            guild_id INTEGER PRIMARY KEY,
            channel_id INTEGER,
            updated_by INTEGER,
            updated_at TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS announcement_messages (
            source_message_id TEXT PRIMARY KEY,
            source_guild_id INTEGER,
            source_channel_id INTEGER,
            content TEXT,
            embeds TEXT,
            attachments TEXT,
            created_at TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS announcement_deliveries (
            source_message_id TEXT NOT NULL,
            guild_id INTEGER NOT NULL,
            channel_id INTEGER,
            message_id INTEGER,
            status TEXT NOT NULL,
            error TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (source_message_id, guild_id)
        )
    """)
    # Ensure premium tables exist
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS premium_users (
            user_id INTEGER PRIMARY KEY,
            tier TEXT NOT NULL DEFAULT 'premium',
            activated_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS premium_guilds (
            guild_id INTEGER PRIMARY KEY,
            activated_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
    """)
    premium_lib.ensure_schema_sync(conn)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS user_lastfm (
            user_id INTEGER PRIMARY KEY,
            lastfm_username TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            channel_id INTEGER,
            opener_id INTEGER NOT NULL,
            opener_name TEXT,
            opener_avatar TEXT,
            status TEXT NOT NULL DEFAULT 'open',
            claimed_by INTEGER,
            claimed_name TEXT,
            reason TEXT,
            created_at TEXT NOT NULL,
            closed_at TEXT,
            closed_by INTEGER,
            closed_name TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS ticket_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id INTEGER NOT NULL,
            discord_message_id INTEGER,
            user_id INTEGER,
            username TEXT,
            avatar TEXT,
            content TEXT,
            attachments TEXT,
            deleted INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """)
    # Create infraction_appeals table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS infraction_appeals (
            infraction_id INTEGER PRIMARY KEY,
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            appeal_reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            mod_response TEXT,
            timestamp TEXT NOT NULL,
            FOREIGN KEY(infraction_id) REFERENCES infractions(id) ON DELETE CASCADE
        )
    """)
    try:
        cursor.execute("ALTER TABLE infractions ADD COLUMN staff_note TEXT")
    except Exception:
        pass
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS verified_guilds (
            guild_id INTEGER PRIMARY KEY,
            note TEXT,
            added_by INTEGER,
            added_at TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS config_revisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            user_id INTEGER,
            summary TEXT,
            before_json TEXT,
            after_json TEXT,
            created_at TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS bot_suggestions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            username TEXT,
            guild_id INTEGER,
            guild_name TEXT,
            text TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            response TEXT,
            message_id INTEGER,
            channel_id INTEGER,
            created_at TEXT NOT NULL,
            resolved_at TEXT,
            resolved_by INTEGER
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS owner_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            action TEXT NOT NULL,
            actor_id INTEGER,
            target_id INTEGER,
            guild_id INTEGER,
            detail TEXT,
            created_at TEXT NOT NULL
        )
    """)
    # Create staff_permissions table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS staff_permissions (
            guild_id INTEGER NOT NULL,
            role_id INTEGER NOT NULL,
            permissions TEXT NOT NULL,
            scope_type TEXT NOT NULL DEFAULT 'global',
            scoped_channels TEXT,
            PRIMARY KEY(guild_id, role_id)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS server_backups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            backup_data TEXT NOT NULL,
            created_by INTEGER NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS bot_runtime (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            latency_ms INTEGER DEFAULT 0,
            guilds INTEGER DEFAULT 0,
            users INTEGER DEFAULT 0,
            commands INTEGER DEFAULT 0,
            started_at TEXT,
            updated_at TEXT,
            version TEXT,
            user_id TEXT,
            username TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS welcome_config (
            guild_id INTEGER PRIMARY KEY,
            enabled INTEGER DEFAULT 0,
            channel_id INTEGER,
            background_url TEXT,
            message_text TEXT DEFAULT '¡Bienvenido {member} a nuestro servidor!',
            card_heading TEXT DEFAULT 'BIENVENIDO',
            member_label TEXT DEFAULT 'Miembro',
            custom_text TEXT DEFAULT '',
            layout_json TEXT DEFAULT '{}'
        )
    """)
    for sql in (
        "ALTER TABLE welcome_config ADD COLUMN card_heading TEXT DEFAULT 'BIENVENIDO'",
        "ALTER TABLE welcome_config ADD COLUMN member_label TEXT DEFAULT 'Miembro'",
        "ALTER TABLE welcome_config ADD COLUMN custom_text TEXT DEFAULT ''",
        "ALTER TABLE welcome_config ADD COLUMN layout_json TEXT DEFAULT '{}'",
        "ALTER TABLE ai_settings ADD COLUMN emotional_support BOOLEAN DEFAULT 0",
        "ALTER TABLE ai_settings ADD COLUMN voice_transcription BOOLEAN DEFAULT 0",
    ):
        try:
            cursor.execute(sql)
        except Exception:
            pass
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS antiraid_config (
            guild_id INTEGER PRIMARY KEY,
            enabled INTEGER DEFAULT 0,
            join_threshold INTEGER DEFAULT 10,
            window_seconds INTEGER DEFAULT 10,
            alert_channel_id INTEGER,
            lockdown_minutes INTEGER DEFAULT 5,
            dehoist_enabled INTEGER DEFAULT 0
        )
    """)
    try:
        cursor.execute("ALTER TABLE antiraid_config ADD COLUMN dehoist_enabled INTEGER DEFAULT 0")
    except Exception:
        pass
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS audit_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            actor_id INTEGER,
            target_id INTEGER,
            channel_id INTEGER,
            summary TEXT,
            extra TEXT,
            timestamp TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS reaction_roles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            channel_id INTEGER NOT NULL,
            message_id INTEGER NOT NULL,
            emoji TEXT NOT NULL,
            role_id INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(message_id, emoji)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS economy_settings (
            guild_id INTEGER PRIMARY KEY,
            currency_name TEXT NOT NULL DEFAULT 'coins',
            daily_amount INTEGER NOT NULL DEFAULT 100,
            work_min INTEGER NOT NULL DEFAULT 10,
            work_max INTEGER NOT NULL DEFAULT 100
        )
    """)
    for idx_sql in (
        "CREATE INDEX IF NOT EXISTS idx_audit_guild_id ON audit_events(guild_id, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_infractions_guild ON infractions(guild_id, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_appeals_guild_status ON infraction_appeals(guild_id, status)",
        "CREATE INDEX IF NOT EXISTS idx_tickets_guild ON tickets(guild_id, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_auto_responses_guild ON auto_responses(guild_id)",
    ):
        try:
            cursor.execute(idx_sql)
        except Exception:
            pass
    try:
        cursor.execute("ALTER TABLE server_backups ADD COLUMN status TEXT DEFAULT 'ready'")
    except Exception:
        pass
    try:
        cursor.execute("ALTER TABLE server_backups ADD COLUMN kind TEXT DEFAULT 'structure'")
    except Exception:
        pass
    alt_intel.ensure_schema_sync(conn)
    verify_log.ensure_schema_sync(conn)
    # cached_guilds lo rellena el bot, pero el widget lo lee aunque el bot aún no haya arrancado.
    live_cache_lib.ensure_schema_sync(conn)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS cloud_playlists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            tracks_json TEXT NOT NULL,
            track_count INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """)
    from utils.music_reco import BOT_STATE_DDL
    cursor.execute(BOT_STATE_DDL)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS music_commands (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            command TEXT NOT NULL,
            payload TEXT NOT NULL,
            status TEXT DEFAULT 'pending',
            result TEXT,
            created_at REAL NOT NULL,
            processed_at REAL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS appeal_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            infraction_id INTEGER NOT NULL,
            sender_id INTEGER NOT NULL,
            sender_name TEXT NOT NULL,
            sender_role TEXT NOT NULL,
            message TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    try:
        conn.execute(proxy_detect.INTEL_SCHEMA)
    except Exception:
        pass
    try:
        proxy_detect.warmup()
    except Exception:
        pass
    conn.commit()
    conn.close()

init_db()

# --- HELPER FUNCTIONS ---
def _load_session(db: sqlite3.Connection, session_id: str) -> dict:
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
    if not session_id:
        raise HTTPException(status_code=401, detail="No session cookie found")
    return await run_in_threadpool(_load_session, db, session_id)

async def require_guild_member(user, guild_id: int) -> None:
    """Allow authenticated Discord members to read server-level statistics."""
    if user["user_id"] == SUPER_OWNER_ID:
        return
    guilds = await fetch_user_guilds(user, strict=True)
    if not any(str(g.get("id")) == str(guild_id) for g in guilds if isinstance(g, dict)):
        raise HTTPException(status_code=403, detail="No perteneces a este servidor.")


def has_manage_guild_permission(permissions_int: int) -> bool:
    return (permissions_int & 0x8) == 0x8 or (permissions_int & 0x20) == 0x20

_DISCORD_TIMEOUT = aiohttp.ClientTimeout(total=25)
_bot_guilds_cache: tuple[float, list[str]] = (0, [])
_bot_guild_objs_cache: tuple[float, list[dict]] = (0.0, [])
_user_guilds_cache: dict[str, tuple[float, list[dict]]] = {}
_http_session: aiohttp.ClientSession | None = None
_CHANNEL_TTL = 180.0
_ROLES_TTL = 120.0
_GUILD_TTL = 180.0
_USER_GUILDS_TTL = 45.0


async def _http() -> aiohttp.ClientSession:
    global _http_session
    if _http_session is None or _http_session.closed:
        _http_session = aiohttp.ClientSession(timeout=_DISCORD_TIMEOUT)
    return _http_session
# --- Discord lookups for dashboard permissions (cached) ---
# Opening a guild panel fires dozens of API calls in parallel; each one used to
# hit Discord twice (user guilds + member roles). These caches collapse them.
_USER_GUILDS_STALE = 600.0
_MEMBER_TTL = 45.0
_member_cache: dict[tuple[int, int], tuple[float, dict | None]] = {}
_discord_inflight: dict[tuple, asyncio.Future] = {}


class DiscordUserGuildsError(Exception):
    def __init__(self, status: int):
        super().__init__(f"user guilds HTTP {status}")
        self.status = status


async def _coalesced(key: tuple, factory):
    """Run factory() once for concurrent callers asking for the same key."""
    fut = _discord_inflight.get(key)
    if fut is not None:
        return await asyncio.shield(fut)
    fut = asyncio.get_running_loop().create_future()
    _discord_inflight[key] = fut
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
        _discord_inflight.pop(key, None)


async def _get_user_guilds_raw(access_token: str) -> list[dict]:
    session = await _http()
    headers = {"Authorization": f"Bearer {access_token}", "User-Agent": DISCORD_USER_AGENT}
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
    """The logged-in user's guilds (with permission bits), cached ~45 s per user.

    strict=True raises HTTPException (401 when the Discord session expired, 502
    otherwise); strict=False returns None on failure. If Discord fails but we have
    a recent copy (< 10 min), that copy is returned instead of an error.
    """
    uid = str(user["user_id"])
    now = time.time()
    cached = _user_guilds_cache.get(uid)
    if cached and now - cached[0] < _USER_GUILDS_TTL:
        return cached[1]
    try:
        guilds = await _coalesced(("user_guilds", uid), lambda: _get_user_guilds_raw(user["access_token"]))
        _user_guilds_cache[uid] = (time.time(), guilds)
        return guilds
    except DiscordUserGuildsError as e:
        if e.status in (401, 403):
            _user_guilds_cache.pop(uid, None)
            if strict:
                raise HTTPException(status_code=401, detail="Sesión de Discord caducada. Vuelve a iniciar sesión.")
            return None
        err = e
    except Exception as e:  # network errors, timeouts
        err = e
    if cached and now - cached[0] < _USER_GUILDS_STALE:
        logger.warning("user guilds for %s failed (%s); serving cached copy", uid, err)
        return cached[1]
    logger.warning("user guilds for %s failed: %s", uid, err)
    if strict:
        raise HTTPException(status_code=502, detail="Discord no devolvió tus servidores. Inténtalo de nuevo.")
    return None


async def _get_member_raw(guild_id: int, user_id: int) -> dict | None:
    if not DISCORD_TOKEN:
        return None
    session = await _http()
    headers = {"Authorization": f"Bot {DISCORD_TOKEN}", "User-Agent": DISCORD_USER_AGENT}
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
    cached = _member_cache.get(key)
    if cached and now - cached[0] < _MEMBER_TTL:
        return cached[1]
    try:
        member = await _coalesced(("member",) + key, lambda: _get_member_raw(*key))
    except Exception as e:
        logger.warning("member lookup %s/%s failed: %s", guild_id, user_id, e)
        return cached[1] if cached else None
    _member_cache[key] = (time.time(), member)
    if len(_member_cache) > 5000:
        cutoff = time.time() - _MEMBER_TTL
        for k in [k for k, v in _member_cache.items() if v[0] < cutoff]:
            _member_cache.pop(k, None)
    return member


async def _shutdown_http_session():
    global _http_session
    if _http_session and not _http_session.closed:
        await _http_session.close()
        _http_session = None


async def discord_request(method: str, path: str, *, json_body=None, params=None, raise_http=True):
    """Bot REST call with User-Agent and 429 retries. Discord rate-limits hard if we open a session per request."""
    if not DISCORD_TOKEN:
        if raise_http:
            raise HTTPException(status_code=503, detail="Bot token no configurado.")
        return None, 503, "no token"
    headers = {
        "Authorization": f"Bot {DISCORD_TOKEN}",
        "User-Agent": DISCORD_USER_AGENT,
    }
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


async def fetch_bot_guild_objects() -> list[dict]:
    global _bot_guild_objs_cache, _bot_guilds_cache
    now = time.time()
    if now - _bot_guild_objs_cache[0] < _GUILD_TTL and _bot_guild_objs_cache[1]:
        return _bot_guild_objs_cache[1]
    if not DISCORD_TOKEN:
        return _bot_guild_objs_cache[1] or []
    objs: list[dict] = []
    after = None
    try:
        for _ in range(10):
            params = {"limit": 200, "with_counts": "true"}
            if after:
                params["after"] = after
            batch = await discord_request("GET", "/users/@me/guilds", params=params)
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
        conn = sqlite3.connect(DB_PATH, timeout=5)
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute("SELECT guilds_json, updated_at FROM bot_fleet_runtime")
        fleet_rows = c.fetchall()
        conn.close()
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
        return objs
    return _bot_guild_objs_cache[1] or []


async def fetch_bot_guilds() -> list[str]:
    objs = await fetch_bot_guild_objects()
    if objs:
        return [o["id"] for o in objs if o.get("id")]
    return _bot_guilds_cache[1] or []


async def get_user_permissions(user, guild_id: int, db: sqlite3.Connection) -> dict:
    user_id = user["user_id"]
    if user_id == SUPER_OWNER_ID:
        return {
            "is_admin": True,
            "permissions": ["admin", "ban", "kick", "warn", "timeout", "resolve_appeals", "view_infractions", "manage_config"],
            "scopes": {}
        }
        
    # Fetch user's guilds from Discord to get permissions
    is_native_admin = False
    is_native_manage = False
    for g in await fetch_user_guilds(user, strict=False) or []:
        if str(g.get("id")) == str(guild_id):
            perms = int(g.get("permissions", "0") or 0)
            if g.get("owner", False) or (perms & 0x8) == 0x8:
                is_native_admin = True
            if (perms & 0x20) == 0x20:
                is_native_manage = True
                            
    if is_native_admin:
        return {
            "is_admin": True,
            "permissions": ["admin", "ban", "kick", "warn", "timeout", "resolve_appeals", "view_infractions", "manage_config"],
            "scopes": {}
        }
        
    # Fetch member roles in the guild
    member_data = await fetch_guild_member(guild_id, user_id)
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
                else:
                    if scopes[p]["type"] == "channels" and scope_type == "global":
                        scopes[p] = {"type": "global", "channels": []}
                    elif scopes[p]["type"] == "channels" and scope_type == "channels":
                        scopes[p]["channels"] = list(set(scopes[p]["channels"] + scoped_chans))
                        
    if "admin" in granted_perms:
        return {
            "is_admin": True,
            "permissions": ["admin", "ban", "kick", "warn", "timeout", "resolve_appeals", "view_infractions", "manage_config"],
            "scopes": {}
        }
        
    return {
        "is_admin": False,
        "permissions": list(granted_perms),
        "scopes": scopes
    }

# --- MODEL REPRESENTATIONS ---
class GuildConfigModel(BaseModel):
    prefix: str
    language: str
    leveling_enabled: bool
    text_xp_min: int
    text_xp_max: int
    voice_xp_min: int
    voice_xp_max: int
    level_up_channel: str | None = None
    leaderboard_channel: str | None = None


# --- AUTHENTICATION & LOGIN FLOW ---

def _safe_next(value: str | None) -> str:
    if not value:
        return "/dashboard"
    value = value.strip()
    # Los navegadores tratan "\" como "/", así que "/\evil.com" saldría del dominio.
    if any(ch in value for ch in ("\\", "\r", "\n", "\t")) or any(ord(ch) < 32 for ch in value):
        return "/dashboard"
    if value.startswith("/") and not value.startswith("//") and "://" not in value:
        return value[:200]
    return "/dashboard"


DEVICE_COOKIE_MAX_AGE = 400 * 24 * 60 * 60  # ~13 months; refreshed on each visit (sliding)


def _cookie_already_on_response(response: Response, name: str) -> bool:
    prefix = name.lower() + "="
    for key, val in getattr(response, "raw_headers", []):
        if key.lower() == b"set-cookie" and val.lower().startswith(prefix.encode()):
            return True
    return False


def _slide_cookie(response: Response, name: str, value: str, *, httponly: bool, max_age: int):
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


@app.get("/login")
def login(request: Request, next: str | None = None, db: sqlite3.Connection = Depends(get_db)):
    if not DISCORD_CLIENT_ID or not DISCORD_CLIENT_SECRET:
        return HTMLResponse("<h2>Error: DISCORD_CLIENT_ID o DISCORD_CLIENT_SECRET no configurados en el archivo .env</h2>", status_code=500)
    
    state = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(64)
    code_challenge = base64.urlsafe_b64encode(
        hashlib.sha256(code_verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    safe_next = _safe_next(next)
    now = datetime.datetime.now()
    cursor = db.cursor()
    cursor.execute("DELETE FROM web_oauth_states WHERE created_at < ?", ((now - datetime.timedelta(minutes=10)).isoformat(),))
    cursor.execute(
        "INSERT INTO web_oauth_states (state, code_verifier, next_path, created_at) VALUES (?, ?, ?, ?)",
        (state, code_verifier, safe_next, now.isoformat()),
    )
    db.commit()
    params = {
        "client_id": DISCORD_CLIENT_ID,
        "redirect_uri": DISCORD_REDIRECT_URI,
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

@app.get("/login/callback")
async def login_callback(request: Request, code: str, state: str | None = None, db: sqlite3.Connection = Depends(get_db), dabot_oauth_state: str | None = Cookie(None), dabot_pkce_verifier: str | None = Cookie(None)):
    if not code:
        raise HTTPException(status_code=400, detail="Code parameter missing")
    if not state or not dabot_oauth_state or not hmac.compare_digest(state, dabot_oauth_state) or not dabot_pkce_verifier:
        raise HTTPException(status_code=400, detail="OAuth state inválido o caducado")

    cursor = db.cursor()
    cursor.execute("SELECT code_verifier, next_path, created_at FROM web_oauth_states WHERE state = ?", (state,))
    oauth_state = cursor.fetchone()
    if not oauth_state:
        raise HTTPException(status_code=400, detail="OAuth state inválido o ya utilizado")
    try:
        created_at = datetime.datetime.fromisoformat(oauth_state[2])
        if created_at < datetime.datetime.now() - datetime.timedelta(minutes=10):
            raise HTTPException(status_code=400, detail="OAuth state caducado")
    finally:
        cursor.execute("DELETE FROM web_oauth_states WHERE state = ?", (state,))
        db.commit()
    if not hmac.compare_digest(str(oauth_state[0]), str(dabot_pkce_verifier)):
        raise HTTPException(status_code=400, detail="OAuth PKCE inválido")
        
    async with aiohttp.ClientSession(timeout=_DISCORD_TIMEOUT) as session:
        data = {
            'client_id': DISCORD_CLIENT_ID,
            'client_secret': DISCORD_CLIENT_SECRET,
            'grant_type': 'authorization_code',
            'code': code,
            'redirect_uri': DISCORD_REDIRECT_URI,
            'code_verifier': dabot_pkce_verifier,
        }
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": DISCORD_USER_AGENT,
        }
        
        async with session.post("https://discord.com/api/v10/oauth2/token", data=data, headers=headers) as token_res:
            if token_res.status != 200:
                res_body = await token_res.text()
                logger.error(f"Failed to fetch oauth2 token: {res_body}")
                raise HTTPException(status_code=400, detail="Failed to retrieve access token from Discord")
            token_data = await token_res.json()
            access_token = token_data['access_token']
            
        headers = {"Authorization": f"Bearer {access_token}", "User-Agent": DISCORD_USER_AGENT}
        async with session.get("https://discord.com/api/v10/users/@me", headers=headers) as user_res:
            if user_res.status != 200:
                raise HTTPException(status_code=400, detail="Failed to fetch user data")
            user_data = await user_res.json()
            
    session_id = secrets.token_hex(32)
    user_id = int(user_data['id'])
    username = f"{user_data['username']}#{user_data.get('discriminator', '0000')}" if user_data.get('discriminator') and user_data['discriminator'] != '0' else user_data['username']
    avatar = user_data.get('avatar')
    
    expires_at = datetime.datetime.now() + datetime.timedelta(days=7)
    
    cursor = db.cursor()
    cursor.execute(
        "INSERT INTO web_sessions (session_id, user_id, username, avatar, access_token, expires_at) VALUES (?, ?, ?, ?, ?, ?)",
        (session_id, user_id, username, avatar, access_token, expires_at.isoformat())
    )
    db.commit()
    
    dest = _safe_next(oauth_state[1])
    response = RedirectResponse(dest, status_code=302)
    response.set_cookie(
        key="session_id",
        value=session_id,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
        max_age=7*24*60*60
    )
    did = _set_device_cookie(response, request)
    response.delete_cookie("dabot_oauth_state", path="/")
    response.delete_cookie("dabot_pkce_verifier", path="/")
    try:
        created = None
        if user_data.get("id"):
            # Discord snowflake -> unix ms
            created = datetime.datetime.utcfromtimestamp(((int(user_data["id"]) >> 22) + 1420070400000) / 1000).isoformat()
        alt_intel.record_sighting(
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
        logger.warning("alt sighting on login failed: %s", e)
    return response

@app.get("/logout")
def logout(response: Response, session_id: str = Cookie(None), db: sqlite3.Connection = Depends(get_db)):
    if session_id:
        cursor = db.cursor()
        cursor.execute("DELETE FROM web_sessions WHERE session_id = ?", (session_id,))
        db.commit()
    response = RedirectResponse("/")
    response.delete_cookie("session_id", path="/")
    return response

# --- API DASHBOARD ENDPOINTS ---

@app.get("/api/user/me")
def api_user_me(user = Depends(get_current_user)):
    is_owner = user["user_id"] == SUPER_OWNER_ID
    return {
        "user_id": str(user["user_id"]),
        "username": user["username"],
        "avatar": user["avatar"],
        "is_owner": is_owner
    }

@app.post("/api/dabot/suggestions")
async def api_dabot_suggestion(request: Request, user=Depends(get_current_user), db: sqlite3.Connection = Depends(get_db)):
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
    if user["user_id"] != SUPER_OWNER_ID:
        if not guild_id:
            raise HTTPException(status_code=400, detail="Indica el servidor desde el que envías la sugerencia.")
        perm = await get_user_permissions(user, guild_id, db)
        if not perm.get("is_admin"):
            raise HTTPException(status_code=403, detail="Solo owners y administradores pueden enviar sugerencias para Dabot.")
    since = (datetime.datetime.utcnow() - datetime.timedelta(hours=24)).isoformat()
    cursor = db.cursor()
    cursor.execute(
        "SELECT COUNT(*) FROM bot_suggestions WHERE user_id = ? AND created_at >= ?",
        (user["user_id"], since),
    )
    if (cursor.fetchone()[0] or 0) >= 8:
        raise HTTPException(status_code=429, detail="Límite de 8 sugerencias cada 24 horas.")
    guild_name = None
    if guild_id:
        try:
            async with aiohttp.ClientSession(timeout=_DISCORD_TIMEOUT) as session:
                headers = {"Authorization": f"Bot {DISCORD_TOKEN}", "User-Agent": DISCORD_USER_AGENT}
                async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}", headers=headers) as res:
                    if res.status == 200:
                        guild_name = (await res.json()).get("name")
        except Exception:
            guild_name = None
    now = datetime.datetime.utcnow().isoformat()
    cursor.execute(
        """INSERT INTO bot_suggestions
           (user_id, username, guild_id, guild_name, text, status, created_at, channel_id)
           VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)""",
        (user["user_id"], user.get("username"), guild_id, guild_name, text, now, SUGGEST_CHANNEL_ID),
    )
    sid = cursor.lastrowid
    db.commit()
    row = {
        "id": sid, "user_id": user["user_id"], "guild_id": guild_id,
        "guild_name": guild_name, "text": text, "status": "pending",
    }
    posted = False
    try:
        async with aiohttp.ClientSession(timeout=_DISCORD_TIMEOUT) as session:
            headers = {"Authorization": f"Bot {DISCORD_TOKEN}", "User-Agent": DISCORD_USER_AGENT, "Content-Type": "application/json"}
            payload = {"embeds": [embed_payload(row)], "components": components_payload(sid)}
            async with session.post(
                f"https://discord.com/api/v10/channels/{SUGGEST_CHANNEL_ID}/messages",
                headers=headers, json=payload,
            ) as res:
                if res.status in (200, 201):
                    msg = await res.json()
                    cursor.execute(
                        "UPDATE bot_suggestions SET message_id = ? WHERE id = ?",
                        (int(msg["id"]), sid),
                    )
                    db.commit()
                    posted = True
                else:
                    logger.warning("suggestion post HTTP %s: %s", res.status, (await res.text())[:300])
    except Exception as e:
        logger.warning("suggestion post failed: %s", e)
    return {"id": sid, "posted": posted, "guild": SUGGEST_GUILD_ID}

@app.get("/api/user/guilds")
async def api_user_guilds(user = Depends(get_current_user), db: sqlite3.Connection = Depends(get_db)):
    user_guilds = await fetch_user_guilds(user, strict=True)

    bot_guilds = set(await fetch_bot_guilds())
    is_super_owner = user["user_id"] == SUPER_OWNER_ID
    cursor = db.cursor()
    cursor.execute("SELECT guild_id FROM premium_guilds")
    premium_ids = {str(r[0]) for r in cursor.fetchall()}
    cursor.execute("SELECT DISTINCT guild_id FROM staff_permissions")
    staff_guilds = {str(r[0]) for r in cursor.fetchall()}

    active_admin = []
    invitable = []
    regular_member = []

    for g in user_guilds:
        if not isinstance(g, dict) or "id" not in g:
            continue
        g_id = str(g["id"])
        perms = int(g.get("permissions") or 0)
        has_admin_perms = has_manage_guild_permission(perms) or g.get("owner", False)
        bot_present = g_id in bot_guilds
        user_role = "owner" if g.get("owner") else ("gestor" if has_admin_perms else "usuario")
        guild_info = {
            "id": g_id,
            "name": g.get("name") or "Servidor",
            "icon": g.get("icon"),
            "is_owner": bool(g.get("owner")),
            "is_premium": g_id in premium_ids,
            "client_id": DISCORD_CLIENT_ID,
            "invite_url": invite_url(DISCORD_CLIENT_ID, g_id),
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
        for g in await fetch_bot_guild_objects():
            g_id = str(g.get("id") or "")
            if not g_id or g_id in seen:
                continue
            active_admin.append({
                "id": g_id,
                "name": g.get("name") or "Servidor",
                "icon": g.get("icon"),
                "is_owner": True,
                "is_premium": g_id in premium_ids,
                "client_id": DISCORD_CLIENT_ID,
                "invite_url": invite_url(DISCORD_CLIENT_ID, g_id),
                "permissions": str(BOT_INVITE_PERMISSIONS),
                "user_role": "owner",
                "via_bot": True,
                "member_count": g.get("approximate_member_count") or 0,
            })
            seen.add(g_id)

    logger.info(
        "guilds for %s: user=%s bot=%s active=%s invite=%s member=%s",
        user["user_id"], len(user_guilds), len(bot_guilds),
        len(active_admin), len(invitable), len(regular_member),
    )
    return {
        "active_admin": active_admin,
        "invitable": invitable,
        "regular_member": regular_member
    }


# --- STAFF PERMISSIONS MANAGEMENT ENDPOINTS ---



# --- SERVER CONFIGURATION ---


# --- RADAR ANTI-PHISHING & SECUESTRO ENDPOINTS ---


# --- INFRACTIONS & APPEALS ENDPOINTS ---


# --- GLOBAL ADMINISTRATOR ENDPOINTS (SUPER OWNER ONLY) ---


# --- STATS LEADERBOARD ENDPOINTS ---

@app.get("/api/guilds/{guild_id}/leaderboard")
async def get_leaderboard(guild_id: int, user = Depends(get_current_user), db: sqlite3.Connection = Depends(get_db)):
    await require_guild_member(user, guild_id)
    cursor = db.cursor()
    cursor.execute(
        """SELECT user_id, level, xp, weekly_xp 
           FROM guild_levels 
           WHERE guild_id = ? 
           ORDER BY level DESC, xp DESC 
           LIMIT 20""",
        (guild_id,)
    )
    rows = cursor.fetchall()
    leaderboard = []
    for rank, row in enumerate(rows, start=1):
        leaderboard.append({
            "rank": rank,
            "user_id": str(row["user_id"]),
            "level": row["level"],
            "xp": row["xp"],
            "weekly_xp": row["weekly_xp"]
        })
    return {"guild_id": str(guild_id), "leaderboard": leaderboard}

@app.get("/api/guilds/{guild_id}/invites")
async def get_invites_leaderboard(guild_id: int, user = Depends(get_current_user), db: sqlite3.Connection = Depends(get_db)):
    await require_guild_member(user, guild_id)
    cursor = db.cursor()
    cursor.execute(
        """SELECT inviter_id, COUNT(*) as invite_count 
           FROM invite_tracker 
           WHERE guild_id = ? 
           GROUP BY inviter_id 
           ORDER BY invite_count DESC 
           LIMIT 20""",
        (guild_id,)
    )
    rows = cursor.fetchall()
    leaderboard = []
    for rank, row in enumerate(rows, start=1):
        leaderboard.append({
            "rank": rank,
            "inviter_id": str(row["inviter_id"]),
            "invite_count": row["invite_count"]
        })
    return {"guild_id": str(guild_id), "leaderboard": leaderboard}


# =============================================================================
# LANGOSTA ADVANCED MODULE ENDPOINTS
# =============================================================================


# --- AUTOMATED WEBHOOKS ---


# --- OWNER DATABASE BACKUP AND SERVER BACKUP API ENDPOINTS ---


# --- LIVE BOT STATUS, USER RESOLVE, PANELS ---

_user_cache: dict[str, tuple[float, dict]] = {}
USER_CACHE_TTL = 600


async def resolve_discord_user(user_id: str) -> dict:
    cached = _user_cache.get(str(user_id))
    now = time.time()
    if cached and now - cached[0] < USER_CACHE_TTL:
        return cached[1]
    profile = {
        "id": str(user_id),
        "username": str(user_id),
        "global_name": None,
        "avatar_url": "https://cdn.discordapp.com/embed/avatars/0.png"
    }
    if not DISCORD_TOKEN:
        return profile
    try:
        async with aiohttp.ClientSession(timeout=_DISCORD_TIMEOUT) as session:
            headers = {"Authorization": f"Bot {DISCORD_TOKEN}"}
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
                        )
                    }
    except Exception as e:
        logger.warning(f"resolve user {user_id}: {e}")
    _user_cache[str(user_id)] = (now, profile)
    return profile


@app.post("/api/users/resolve")
async def resolve_users(request: Request, user = Depends(get_current_user)):
    body = await request.json()
    ids = body.get("ids") or []
    ids = [str(i) for i in ids][:40]
    results = {}
    for uid in ids:
        results[uid] = await resolve_discord_user(uid)
        await asyncio.sleep(0.05)
    return {"users": results}


def _guild_config_dict(db, guild_id: int) -> dict:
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


@app.get("/api/guilds/{guild_id}/overview")
async def guild_overview(guild_id: int, user = Depends(get_current_user), db: sqlite3.Connection = Depends(get_db)):
    perm_data = await get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "manage_config" not in perm_data["permissions"]:
        await require_guild_member(user, guild_id)

    cursor = db.cursor()
    cursor.execute("SELECT COUNT(*) FROM guild_levels WHERE guild_id = ?", (guild_id,))
    levels = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM infractions WHERE guild_id = ?", (guild_id,))
    infractions = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM invite_tracker WHERE guild_id = ?", (guild_id,))
    invites = cursor.fetchone()[0]
    rec = premium_lib.guild_record_sync(db, guild_id)
    is_premium = bool(rec and rec.get("active")) or user["user_id"] == SUPER_OWNER_ID
    cursor.execute("SELECT enabled, channel_id FROM welcome_config WHERE guild_id = ?", (guild_id,))
    welcome_row = cursor.fetchone()
    cursor.execute("SELECT enabled, join_threshold, window_seconds FROM antiraid_config WHERE guild_id = ?", (guild_id,))
    raid_row = cursor.fetchone()

    approx_members = 0
    guild_name = None
    async with aiohttp.ClientSession(timeout=_DISCORD_TIMEOUT) as session:
        headers = {"Authorization": f"Bot {DISCORD_TOKEN}"}
        async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}?with_counts=true", headers=headers) as res:
            if res.status == 200:
                g = await res.json()
                approx_members = g.get("approximate_member_count") or 0
                guild_name = g.get("name")

    runtime = await public_bot_status(db)
    try:
        v_stats = verify_log.stats_sync(db, guild_id)
    except Exception:
        v_stats = {"people": 0, "events": 0, "today": 0}

    cursor.execute("SELECT COUNT(*) FROM tickets WHERE guild_id = ?", (guild_id,))
    total_tickets = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM tickets WHERE guild_id = ? AND status = 'closed'", (guild_id,))
    closed_tickets = cursor.fetchone()[0]
    cursor.execute("SELECT AVG(rating), COUNT(*) FROM ticket_ratings WHERE guild_id = ?", (guild_id,))
    rating_row = cursor.fetchone()
    avg_rating = round(rating_row[0], 1) if rating_row and rating_row[0] else 0.0
    total_ratings = rating_row[1] if rating_row and rating_row[1] else 0

    return {
        "guild_id": str(guild_id),
        "name": guild_name,
        "members": approx_members,
        "level_records": levels,
        "infractions": infractions,
        "invites": invites,
        "verifications": v_stats.get("people") or 0,
        "verification_events": v_stats.get("events") or 0,
        "total_tickets": total_tickets,
        "closed_tickets": closed_tickets,
        "avg_csat": avg_rating,
        "total_reviews": total_ratings,
        "is_premium": is_premium,
        "premium": rec,
        "welcome_enabled": bool(welcome_row and welcome_row[0]),
        "antiraid_enabled": bool(raid_row and raid_row[0]),
        "health": health_lib.evaluate(db, guild_id, _guild_config_dict(db, guild_id)),
        "bot": runtime
    }


@app.get("/api/guilds/{guild_id}/voice_stats")
async def api_guild_voice_stats(guild_id: int, user=Depends(get_current_user),
                                db: sqlite3.Connection = Depends(get_db)):
    await require_guild_staff(user, guild_id, db, extra=["view_infractions", "manage_config"])
    cur = db.cursor()
    cur.execute("""
        SELECT user_id, weekly_seconds, total_seconds, last_channel_name, last_active
        FROM voice_time
        WHERE guild_id = ?
        ORDER BY total_seconds DESC LIMIT 20
    """, (guild_id,))
    members = []
    for r in cur.fetchall():
        members.append({
            "user_id": str(r["user_id"]),
            "weekly_seconds": r["weekly_seconds"] or 0,
            "total_seconds": r["total_seconds"] or 0,
            "last_channel": r["last_channel_name"] or "—",
            "last_active": r["last_active"]
        })
    return {"members": members}


async def discord_bot(method: str, path: str, json_body=None, params=None):
    return await discord_request(method, path, json_body=json_body, params=params)


async def require_guild_staff(user, guild_id, db, extra=None):
    perm = await get_user_permissions(user, guild_id, db)
    extra = extra or []
    if perm["is_admin"] or any(p in perm["permissions"] for p in extra):
        return perm
    raise HTTPException(status_code=403, detail="Sin permisos de staff en este servidor.")


class ChannelPayload(BaseModel):
    name: str | None = None
    type: int = 0
    topic: str | None = None
    parent_id: str | None = None
    nsfw: bool | None = None
    rate_limit_per_user: int | None = None
    bitrate: int | None = None
    user_limit: int | None = None
    position: int | None = None


class RulesPayload(BaseModel):
    rules: str


@app.patch("/api/channels/{channel_id}")
async def edit_channel(channel_id: str, payload: ChannelPayload, user = Depends(get_current_user), db: sqlite3.Connection = Depends(get_db)):
    ch = await discord_bot("GET", f"/channels/{channel_id}")
    guild_id = int(ch.get("guild_id") or 0)
    if guild_id:
        await require_guild_staff(user, guild_id, db, ["manage_config"])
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
    updated = await discord_bot("PATCH", f"/channels/{channel_id}", body)
    return updated


@app.delete("/api/channels/{channel_id}")
async def delete_channel(channel_id: str, user = Depends(get_current_user), db: sqlite3.Connection = Depends(get_db)):
    ch = await discord_bot("GET", f"/channels/{channel_id}")
    guild_id = int(ch.get("guild_id") or 0)
    if guild_id:
        await require_guild_staff(user, guild_id, db, ["manage_config"])
    await discord_bot("DELETE", f"/channels/{channel_id}")
    return {"status": "success"}


# --- WEBHOOKS MANAGEMENT ENDPOINTS ---


_shared_lastfm_client = LastFMClient()


@app.on_event("shutdown")
async def _shutdown_events():
    await _shared_lastfm_client.close()
    await _shutdown_http_session()


CF_TURNSTILE_SECRET_KEY = os.environ.get("CF_TURNSTILE_SECRET_KEY", "")
CF_TURNSTILE_SITE_KEY = os.environ.get("CF_TURNSTILE_SITE_KEY", "")


# --- SUPERUSER GDPR / PRIVACY MANAGEMENT ENDPOINTS ---


# --- MUSIC SYSTEM DASHBOARD APIS ---


# --- Errores de JavaScript del navegador -> canal de errores del staff ---
CLIENT_ERROR_CHANNEL_ID = int(os.environ.get("CLIENT_ERROR_CHANNEL_ID", "1559622862044795042"))
_CLIENT_ERR_DEDUP_SECONDS = 3600
_CLIENT_ERR_PER_IP = (10, 600)      # 10 informes / 10 min por IP
_CLIENT_ERR_GLOBAL = (30, 3600)     # 30 mensajes / hora al canal


# --- EXPANDED FEATURES: PLAYLISTS, LOTTERY, SECURITY AUDIT & APPEALS CHAT ---


# --- SERVING STATIC FRONTEND FILES ---

# --- Páginas HTML con nonce de CSP ---


_SPOILER_SCRIPT = (
    '<script>document.addEventListener("click",function(e){var s=e.target.closest&&'
    'e.target.closest(".spoiler");if(s)s.classList.toggle("revealed");});</script>'
)


app.mount("/static", StaticFiles(directory="static"), name="static")


_commands_payload: bytes | None = None


@app.get("/api/commands")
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


# =============================================================================
# FASE 4: LIVE MODERATION SSE, CUSTOM CANVAS STUDIO & EMBED WIDGETS
# =============================================================================


# --- Router: music ---
from webapp.routers import music as _music_router  # noqa: E402

app.include_router(_music_router.router)
from webapp.routers.music import (  # noqa: E402,F401  reexportados para compatibilidad
    _internal_request_ok,
    delete_guild_music_playlist,
    get_djs_status,
    get_guild_music_lyrics,
    get_guild_music_player,
    get_guild_music_playlists,
    load_guild_music_playlist,
    music_autocomplete_api,
    music_lyrics_api,
    post_guild_music_ai_session,
    post_guild_music_command,
    post_internal_ai_playlist,
    save_guild_music_playlist,
)


# --- Router: client_errors ---
from webapp.routers import client_errors as _client_errors_router  # noqa: E402

app.include_router(_client_errors_router.router)
from webapp.routers.client_errors import (  # noqa: E402,F401  reexportados para compatibilidad
    _client_err_allow,
    _client_err_ip_hits,
    _client_err_seen,
    _client_err_sent,
    _codeblock,
    _send_client_error,
    post_client_error,
)


# --- Router: payments ---
from webapp.routers import payments as _payments_router  # noqa: E402

app.include_router(_payments_router.router)
from webapp.routers.payments import (  # noqa: E402,F401  reexportados para compatibilidad
    _claim_webhook_event,
    _payment_fields,
    _stripe_plan,
    _valid_hmac_webhook,
    _valid_stripe_signature,
    discord_entitlements_webhook,
    sellix_webhook,
    stripe_webhook,
)


# --- Router: admin ---
from webapp.routers import admin as _admin_router  # noqa: E402

app.include_router(_admin_router.router)
from webapp.routers.admin import (  # noqa: E402,F401  reexportados para compatibilidad
    LIVE_CHANNEL_TYPES,
    _announcement_channels,
    _announcement_effective_channel,
    _discord_bot_edit,
    _discord_bot_message,
    _live_assert_bot_channel,
    _live_serialize_message,
    api_admin_alt_network,
    api_admin_alt_resolve,
    api_admin_alts,
    api_admin_announcement_config,
    api_admin_announcement_edit,
    api_admin_announcement_send,
    api_admin_announcements,
    api_admin_announcements_recent,
    api_admin_bot_guilds,
    api_admin_create_guild_invite,
    api_admin_leave_guild,
    api_admin_live_channels,
    api_admin_live_messages,
    api_admin_live_send,
    api_admin_live_watch,
    api_admin_privacy_approve,
    api_admin_privacy_manual_deletion,
    api_admin_privacy_reject,
    api_admin_privacy_requests,
    api_admin_verification_one,
    api_admin_verifications,
    download_db_backup,
    get_admin_diagnostics,
    get_admin_live_logs,
    grant_guild_premium,
    grant_user_premium,
)


# --- Router: account ---
from webapp.routers import account as _account_router  # noqa: E402

app.include_router(_account_router.router)
from webapp.routers.account import (  # noqa: E402,F401  reexportados para compatibilidad
    _guild_name_map,
    _rate_limits,
    api_get_my_sessions,
    api_me_infractions,
    api_revoke_other_sessions,
    api_submit_appeal,
    apply_rate_limit,
    delete_my_lastfm,
    get_appeal_messages_user,
    get_my_lastfm,
    get_my_lastfm_nowplaying,
    get_my_lastfm_top,
    me_profile,
    post_appeal_message_user,
    set_my_lastfm,
)


# --- Router: public ---
from webapp.routers import public as _public_router  # noqa: E402

app.include_router(_public_router.router)
from webapp.routers.public import (  # noqa: E402,F401  reexportados para compatibilidad
    _format_time_ago,
    _user_rank_cache,
    api_guild_widget_json,
    api_public_rankings,
    public_guild_widget_html,
    public_guild_widget_svg,
    public_guilds,
    public_leaderboard,
    public_leaderboard_global,
    public_rules,
    public_servers,
)


# --- Router: verification ---
from webapp.routers import verification as _verification_router  # noqa: E402

app.include_router(_verification_router.router)
from webapp.routers.verification import (  # noqa: E402,F401  reexportados para compatibilidad
    _ALT_ACTION_COLOR,
    _ALT_ACTION_STATUS,
    _CAPTCHA_EMOJIS,
    _grant_verified_roles,
    _inspect_request,
    _patch_alt_case_message,
    _post_alt_case_embed,
    _record_verification_event,
    _scope_alts_to_guild_members,
    _snowflake_created,
    _verify_hits,
    _verify_rate_ok,
    api_get_guild_verification_settings,
    api_guild_alt_resolve,
    api_guild_alt_user,
    api_guild_alts,
    api_guild_verifications,
    api_save_guild_verification_settings,
    api_verify_challenge,
    api_verify_complete,
    api_verify_network,
    api_verify_preview,
    api_verify_targets,
    apply_alt_case_action,
    discord_members_present,
    verify_logout,
    verify_page,
    verify_turnstile,
)


# --- Router: economy ---
from webapp.routers import economy as _economy_router  # noqa: E402

app.include_router(_economy_router.router)
from webapp.routers.economy import (  # noqa: E402,F401  reexportados para compatibilidad
    adjust_economy_balance,
    api_add_shop_item,
    api_delete_shop_item,
    api_get_guild_shop,
    buy_guild_lottery_tickets,
    get_economy_casino,
    get_economy_gangs,
    get_economy_ledger,
    get_economy_loans,
    get_economy_market,
    get_economy_missions,
    get_economy_overview,
    get_economy_pets,
    get_economy_properties,
    get_economy_settings,
    get_economy_trading,
    get_economy_user_inventory,
    get_guild_lottery,
    update_economy_settings,
)


# --- Router: tickets ---
from webapp.routers import tickets as _tickets_router  # noqa: E402

app.include_router(_tickets_router.router)
from webapp.routers.tickets import (  # noqa: E402,F401  reexportados para compatibilidad
    _INLINE_HANDLER,
    _SCRIPT_BLOCK,
    api_export_audit,
    api_export_sanctions,
    api_export_tickets,
    api_guild_snippets,
    api_guild_ticket,
    api_guild_ticket_close,
    api_guild_ticket_ratings,
    api_guild_ticket_reply,
    api_guild_tickets,
    api_guild_tickets_retroactive,
    api_guild_tickets_search,
    get_ticket_html_transcript,
    render_transcript,
)


# --- Router: moderation ---
from webapp.routers import moderation as _moderation_router  # noqa: E402

app.include_router(_moderation_router.router)
from webapp.routers.moderation import (  # noqa: E402,F401  reexportados para compatibilidad
    _nuke_guild_rest,
    add_infraction,
    add_radar_domain,
    api_guild_antinuke,
    api_guild_antinuke_save,
    api_nuke_guild,
    ban_member,
    delete_radar_domain,
    get_antiraid,
    get_appeal_messages_staff,
    get_appeals,
    get_guild_audit,
    get_guild_security_audit,
    get_infractions,
    get_radar_domains,
    infractions_csv,
    live_moderation_stream,
    mod_queue,
    post_appeal_message_staff,
    post_guild_security_autofix,
    preview_sanction,
    resolve_appeal,
    save_antiraid,
    submit_appeal,
)


# --- Router: backups ---
from webapp.routers import backups as _backups_router  # noqa: E402

app.include_router(_backups_router.router)
from webapp.routers.backups import (  # noqa: E402,F401  reexportados para compatibilidad
    BACKUP_ROOT,
    _apply_template_rest,
    _discord_try,
    _run_full_backup,
    _wipe_guild_discord,
    _write_bytes_file,
    _write_json_file,
    api_apply_template,
    api_list_templates,
    create_guild_backup,
    download_guild_backup_zip,
    get_guild_backup_info,
    restore_guild_backup,
    restore_guild_backup_task,
)


# --- Router: guild_discord ---
from webapp.routers import guild_discord as _guild_discord_router  # noqa: E402

app.include_router(_guild_discord_router.router)
from webapp.routers.guild_discord import (  # noqa: E402,F401  reexportados para compatibilidad
    _channel_cache,
    _require_manage_guild,
    _roles_cache,
    _ticket_panel_components,
    api_guild_autoresponse_add,
    api_guild_autoresponse_delete,
    api_guild_autoresponses,
    api_guild_customcommand_add,
    api_guild_customcommand_delete,
    api_guild_customcommands,
    api_send_embed_message,
    create_channel,
    create_giveaway,
    create_guild_webhook,
    create_reaction_role,
    create_role,
    delete_guild_webhook,
    delete_reaction_role,
    delete_role,
    edit_role,
    end_giveaway,
    fetch_guild_channels,
    fetch_guild_roles,
    get_guild_channels_endpoint,
    get_guild_discord,
    get_guild_roles,
    get_guild_webhooks,
    kick_member,
    list_giveaways,
    list_guild_members,
    list_reaction_roles,
    log_web_audit,
    patch_guild_discord,
    patch_member,
    post_ticket_panel,
    post_verification_panel,
    require_channel_in_guild,
    reroll_giveaway,
    send_guild_webhook,
)


# --- Router: guild_settings ---
from webapp.routers import guild_settings as _guild_settings_router  # noqa: E402

app.include_router(_guild_settings_router.router)
from webapp.routers.guild_settings import (  # noqa: E402,F401  reexportados para compatibilidad
    _as_bool,
    _is_premium_guild,
    config_revisions,
    export_guild_config,
    get_canvas_config,
    get_guild_config,
    get_guild_permissions,
    get_staff_permissions,
    import_guild_config,
    save_canvas_config,
    update_guild_config,
    update_role_permissions,
)


# --- Router: pages ---
from webapp.routers import pages as _pages_router  # noqa: E402

app.include_router(_pages_router.router)
from webapp.routers.pages import (  # noqa: E402,F401  reexportados para compatibilidad
    _SCRIPT_OPEN,
    _csp_nonce,
    _require_super,
    _template_cache,
    _with_nonce,
    admin_page,
    comandos_page,
    commands_page,
    comunidad_page,
    cookies_page,
    cuenta_page,
    dashboard_admin_redirect,
    dashboard_page,
    favicon,
    help_page,
    home_page,
    invite_redirect,
    niveles_page,
    normas_page,
    premium_page,
    privacy_page,
    pwa_manifest,
    pwa_service_worker,
    render_page,
    servers_page,
    terms_page,
)
