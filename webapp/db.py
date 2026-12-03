"""SQLite connection dependency, WAL maintenance, and web/bot schema bootstrapping."""

from __future__ import annotations

import asyncio
import datetime
import logging
import os
import sqlite3
import sys

from starlette.concurrency import run_in_threadpool

from utils import alt_intel
from utils import live_cache as live_cache_lib
from utils import premium as premium_lib
from utils import proxy_detect
from utils import verify_log

logger = logging.getLogger("Dabot.Dashboard")

DB_PATH = os.environ.get("DATABASE_PATH", "dabot.db")


def _resolve_db_path() -> str:
    """Return DB_PATH honoring test monkeypatches applied directly to dashboard_server."""
    core = sys.modules.get("dashboard_server")
    if core is not None:
        return getattr(core, "DB_PATH", DB_PATH)
    return DB_PATH


def get_db():
    """FastAPI dependency yielding a configured WAL-aware SQLite connection."""
    conn = sqlite3.connect(_resolve_db_path(), check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=8000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA cache_size=-64000")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
    finally:
        conn.close()


def _purge_expired_web_rows() -> int:
    """Delete expired dashboard sessions (they hold Discord access tokens) and OAuth states."""
    conn = sqlite3.connect(_resolve_db_path(), timeout=10)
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


def _checkpoint_wal() -> None:
    # PASSIVE never blocks the bot's writers (TRUNCATE could, causing "database is locked").
    conn = sqlite3.connect(_resolve_db_path(), timeout=10)
    try:
        conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
    finally:
        conn.close()


async def _wal_checkpoint_loop():
    """Periodically purge expired web rows and trigger passive WAL checkpoints."""
    while True:
        try:
            removed = await run_in_threadpool(_purge_expired_web_rows)
            if removed:
                logger.info("Purged %s expired dashboard sessions.", removed)
        except Exception as e:
            logger.warning("Session purge failed: %s", e)
        await asyncio.sleep(1800)  # 30 minutes
        try:
            await run_in_threadpool(_checkpoint_wal)
            logger.info("WAL checkpoint completed.")
        except Exception as e:
            logger.warning("WAL checkpoint failed: %s", e)


_CORE_WEB_DDL: tuple[str, ...] = (
    """
        CREATE TABLE IF NOT EXISTS web_sessions (
            session_id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            username TEXT NOT NULL,
            avatar TEXT,
            access_token TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS web_oauth_states (
            state TEXT PRIMARY KEY,
            code_verifier TEXT NOT NULL,
            next_path TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS webhook_events (
            provider TEXT NOT NULL,
            event_id TEXT NOT NULL,
            received_at TEXT NOT NULL,
            PRIMARY KEY (provider, event_id)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS premium_subscriptions (
            subscription_id TEXT PRIMARY KEY,
            user_id INTEGER,
            guild_id INTEGER,
            plan TEXT NOT NULL DEFAULT 'monthly',
            created_at TEXT NOT NULL
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS announcement_config (
            guild_id INTEGER PRIMARY KEY,
            channel_id INTEGER,
            updated_by INTEGER,
            updated_at TEXT NOT NULL
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS announcement_messages (
            source_message_id TEXT PRIMARY KEY,
            source_guild_id INTEGER,
            source_channel_id INTEGER,
            content TEXT,
            embeds TEXT,
            attachments TEXT,
            created_at TEXT NOT NULL
        )
    """,
    """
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
    """,
    """
        CREATE TABLE IF NOT EXISTS premium_users (
            user_id INTEGER PRIMARY KEY,
            tier TEXT NOT NULL DEFAULT 'premium',
            activated_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS premium_guilds (
            guild_id INTEGER PRIMARY KEY,
            activated_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS user_lastfm (
            user_id INTEGER PRIMARY KEY,
            lastfm_username TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """,
    """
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
    """,
    """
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
    """,
    """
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
    """,
    """
        CREATE TABLE IF NOT EXISTS verified_guilds (
            guild_id INTEGER PRIMARY KEY,
            note TEXT,
            added_by INTEGER,
            added_at TEXT
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS config_revisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            user_id INTEGER,
            summary TEXT,
            before_json TEXT,
            after_json TEXT,
            created_at TEXT NOT NULL
        )
    """,
    """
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
    """,
    """
        CREATE TABLE IF NOT EXISTS owner_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            action TEXT NOT NULL,
            actor_id INTEGER,
            target_id INTEGER,
            guild_id INTEGER,
            detail TEXT,
            created_at TEXT NOT NULL
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS staff_permissions (
            guild_id INTEGER NOT NULL,
            role_id INTEGER NOT NULL,
            permissions TEXT NOT NULL,
            scope_type TEXT NOT NULL DEFAULT 'global',
            scoped_channels TEXT,
            PRIMARY KEY(guild_id, role_id)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS server_backups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            backup_data TEXT NOT NULL,
            created_by INTEGER NOT NULL,
            created_at TEXT NOT NULL
        )
    """,
    """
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
    """,
    """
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
    """,
    """
        CREATE TABLE IF NOT EXISTS antiraid_config (
            guild_id INTEGER PRIMARY KEY,
            enabled INTEGER DEFAULT 0,
            join_threshold INTEGER DEFAULT 10,
            window_seconds INTEGER DEFAULT 10,
            alert_channel_id INTEGER,
            lockdown_minutes INTEGER DEFAULT 5,
            dehoist_enabled INTEGER DEFAULT 0
        )
    """,
    """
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
    """,
    """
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
    """,
    """
        CREATE TABLE IF NOT EXISTS economy_settings (
            guild_id INTEGER PRIMARY KEY,
            currency_name TEXT NOT NULL DEFAULT 'coins',
            daily_amount INTEGER NOT NULL DEFAULT 100,
            work_min INTEGER NOT NULL DEFAULT 10,
            work_max INTEGER NOT NULL DEFAULT 100
        )
    """,
)

_TAIL_WEB_DDL: tuple[str, ...] = (
    """
        CREATE TABLE IF NOT EXISTS cloud_playlists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            tracks_json TEXT NOT NULL,
            track_count INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """,
    """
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
    """,
    """
        CREATE TABLE IF NOT EXISTS appeal_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            infraction_id INTEGER NOT NULL,
            sender_id INTEGER NOT NULL,
            sender_name TEXT NOT NULL,
            sender_role TEXT NOT NULL,
            message TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """,
)

_WEB_ALTERS: tuple[str, ...] = (
    "ALTER TABLE infractions ADD COLUMN staff_note TEXT",
    "ALTER TABLE welcome_config ADD COLUMN card_heading TEXT DEFAULT 'BIENVENIDO'",
    "ALTER TABLE welcome_config ADD COLUMN member_label TEXT DEFAULT 'Miembro'",
    "ALTER TABLE welcome_config ADD COLUMN custom_text TEXT DEFAULT ''",
    "ALTER TABLE welcome_config ADD COLUMN layout_json TEXT DEFAULT '{}'",
    "ALTER TABLE ai_settings ADD COLUMN emotional_support BOOLEAN DEFAULT 0",
    "ALTER TABLE ai_settings ADD COLUMN voice_transcription BOOLEAN DEFAULT 0",
    "ALTER TABLE antiraid_config ADD COLUMN dehoist_enabled INTEGER DEFAULT 0",
    "ALTER TABLE server_backups ADD COLUMN status TEXT DEFAULT 'ready'",
    "ALTER TABLE server_backups ADD COLUMN kind TEXT DEFAULT 'structure'",
)

_WEB_INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_audit_guild_id ON audit_events(guild_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_infractions_guild ON infractions(guild_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_appeals_guild_status ON infraction_appeals(guild_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_tickets_guild ON tickets(guild_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_auto_responses_guild ON auto_responses(guild_id)",
)


def init_db(db_path: str | None = None):
    """Initialize dashboard tables, indices, companion schemas, and WAL mode."""
    target = db_path or _resolve_db_path()
    conn = sqlite3.connect(target, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=8000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA cache_size=-64000")
    conn.execute("PRAGMA foreign_keys=ON")
    cursor = conn.cursor()

    for idx, stmt in enumerate(_CORE_WEB_DDL):
        cursor.execute(stmt)
        if idx == 8:
            premium_lib.ensure_schema_sync(conn)

    for sql in (*_WEB_ALTERS, *_WEB_INDEXES):
        try:
            cursor.execute(sql)
        except Exception:
            pass

    alt_intel.ensure_schema_sync(conn)
    verify_log.ensure_schema_sync(conn)
    # cached_guilds lo rellena el bot, pero el widget lo lee aunque el bot aún no haya arrancado.
    live_cache_lib.ensure_schema_sync(conn)

    from utils.music_reco import BOT_STATE_DDL

    for stmt in (_TAIL_WEB_DDL[0], BOT_STATE_DDL, _TAIL_WEB_DDL[1], _TAIL_WEB_DDL[2]):
        cursor.execute(stmt)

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
