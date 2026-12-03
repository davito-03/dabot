"""FastAPI application entrypoint, HTTP middleware stack, and router assembly for Dabot Dashboard."""

import asyncio
import datetime  # noqa: F401
import hmac
import json  # noqa: F401
import logging
import math
import os
import secrets
import sqlite3  # noqa: F401
import threading
import time

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from utils import alt_intel  # noqa: F401
from utils import health as health_lib  # noqa: F401
from utils import live_cache as live_cache_lib  # noqa: F401
from utils import premium as premium_lib  # noqa: F401
from utils import proxy_detect  # noqa: F401
from utils import verify_log  # noqa: F401
from utils.envcheck import require_runtime_env
from utils.lastfm import LastFMClient
from webapp.db import (  # noqa: F401
    DB_PATH,
    _purge_expired_web_rows,
    _wal_checkpoint_loop,
    get_db,
    init_db,
)
from webapp.deps import (  # noqa: F401
    DEVICE_COOKIE_MAX_AGE,
    SUPER_OWNER_ID,
    _cookie_already_on_response,
    _load_session,
    _safe_next,
    _set_device_cookie,
    _slide_cookie,
    get_current_user,
    get_user_permissions,
    has_manage_guild_permission,
    require_guild_member,
    require_guild_staff,
)
from webapp.discord_client import (  # noqa: F401
    _CHANNEL_TTL,
    DISCORD_CLIENT_ID,
    DISCORD_CLIENT_SECRET,
    DISCORD_REDIRECT_URI,
    _DISCORD_TIMEOUT,
    DISCORD_TOKEN,
    DISCORD_USER_AGENT,
    _GUILD_TTL,
    _MEMBER_TTL,
    _ROLES_TTL,
    USER_CACHE_TTL,
    _USER_GUILDS_STALE,
    _USER_GUILDS_TTL,
    DiscordUserGuildsError,
    _bot_guild_objs_cache,
    _bot_guilds_cache,
    _coalesced,
    _discord_inflight,
    _get_member_raw,
    _get_user_guilds_raw,
    _http,
    _member_cache,
    _shutdown_http_session,
    _user_cache,
    _user_guilds_cache,
    discord_bot,
    discord_request,
    fetch_bot_guild_objects,
    fetch_bot_guilds,
    fetch_guild_member,
    fetch_user_guilds,
    resolve_discord_user,
)
from webapp.models import (  # noqa: F401  modelos compartidos por los routers
    AiMusicSessionRequest,
    AltCaseActionPayload,
    AltNetworkPayload,
    AnnouncementConfigModel,
    AnnouncementEditModel,
    AnnouncementSendModel,
    AntiraidPayload,
    AppealMessageRequest,
    AppealPayload,
    AppealResolvePayload,
    AppealSubmissionRequest,
    CanvasCardConfig,
    ChannelPayload,
    ClientErrorReport,
    EmbedFieldModel,
    GuildConfigModel,
    GuildDiscordPayload,
    InfractionPayload,
    InternalAiPlaylistRequest,
    KickBanPayload,
    LastFMSetRequest,
    LiveSendModel,
    LotteryBuyRequest,
    MemberPatchPayload,
    MusicCommandModel,
    NukePayload,
    PanelPayload,
    PlaylistCreateRequest,
    PremiumGuildModel,
    PremiumUserModel,
    RolePayload,
    RolePermissionsPayload,
    RulesPayload,
    SendEmbedRequest,
    ShopItemModel,
    TemplateApplyPayload,
    VerificationSettingsPayload,
    VerifyFingerprint,
    WebhookCreatePayload,
    WebhookSendPayload,
)
from webapp.routers.health import router as health_router
from webapp.routers.status import public_bot_status, router as status_router

load_dotenv()
require_runtime_env("api")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("Dabot.Dashboard")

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
    """Small dependency-free ASGI sliding-window limiter."""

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
        if path in {"/healthz", "/api/healthz"} or path.startswith("/static/"):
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

    frame_ancestors = "frame-ancestors *; " if is_widget else "frame-ancestors 'none'; "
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


@app.on_event("startup")
async def _start_wal_checkpoint():
    asyncio.create_task(_wal_checkpoint_loop())


init_db()

INTERNAL_API_TOKEN = os.environ.get("INTERNAL_API_TOKEN", "").strip()
CF_TURNSTILE_SECRET_KEY = os.environ.get("CF_TURNSTILE_SECRET_KEY", "")
CF_TURNSTILE_SITE_KEY = os.environ.get("CF_TURNSTILE_SITE_KEY", "")
CLIENT_ERROR_CHANNEL_ID = int(os.environ.get("CLIENT_ERROR_CHANNEL_ID", "1559622862044795042"))
_CLIENT_ERR_DEDUP_SECONDS = 3600
_CLIENT_ERR_PER_IP = (10, 600)
_CLIENT_ERR_GLOBAL = (30, 3600)
_SPOILER_SCRIPT = (
    '<script>document.addEventListener("click",function(e){var s=e.target.closest&&'
    'e.target.closest(".spoiler");if(s)s.classList.toggle("revealed");});</script>'
)

_shared_lastfm_client = LastFMClient()


@app.on_event("shutdown")
async def _shutdown_events():
    await _shared_lastfm_client.close()
    await _shutdown_http_session()


app.mount("/static", StaticFiles(directory="static"), name="static")

# --- Extracted Webapp Routers (preserving exact registration precedence) ---
from webapp.routers import auth as _auth_router  # noqa: E402
from webapp.routers import guild_core as _guild_core_router  # noqa: E402

app.include_router(_auth_router.router)
app.include_router(_guild_core_router.router)

from webapp.routers.auth import login, login_callback, logout  # noqa: E402,F401
from webapp.routers.guild_core import (  # noqa: E402,F401
    _guild_config_dict,
    api_commands,
    api_dabot_suggestion,
    api_guild_voice_stats,
    api_user_guilds,
    api_user_me,
    delete_channel,
    edit_channel,
    get_invites_leaderboard,
    get_leaderboard,
    guild_overview,
    resolve_users,
)

for _router_name in (
    "music",
    "client_errors",
    "payments",
    "admin",
    "account",
    "public",
    "verification",
    "economy",
    "tickets",
    "moderation",
    "backups",
    "guild_discord",
    "guild_settings",
    "pages",
):
    _mod = __import__(f"webapp.routers.{_router_name}", fromlist=["router"])
    app.include_router(_mod.router)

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
from webapp.routers.client_errors import (  # noqa: E402,F401  reexportados para compatibilidad
    _client_err_allow,
    _client_err_ip_hits,
    _client_err_seen,
    _client_err_sent,
    _codeblock,
    _send_client_error,
    post_client_error,
)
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
