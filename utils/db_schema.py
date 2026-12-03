"""Core SQLite DDL and schema migrations invoked by Database.setup()."""

from __future__ import annotations

from utils.music_reco import BOT_STATE_DDL

CORE_DDL_PART1: tuple[str, ...] = (
    """
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            balance INTEGER DEFAULT 0,
            bank INTEGER DEFAULT 0,
            xp INTEGER DEFAULT 0,
            weekly_xp INTEGER DEFAULT 0,
            level INTEGER DEFAULT 1
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS warnings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            guild_id INTEGER,
            moderator_id INTEGER,
            reason TEXT,
            timestamp TEXT
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS guild_settings (
            guild_id INTEGER PRIMARY KEY,
            log_channel_id INTEGER,
            mute_role_id INTEGER,
            welcome_channel_id INTEGER,
            automod_enabled INTEGER DEFAULT 0
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS inventory (
            user_id INTEGER,
            item_name TEXT,
            quantity INTEGER,
            PRIMARY KEY (user_id, item_name)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS shop (
            item_name TEXT PRIMARY KEY,
            price INTEGER,
            description TEXT
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS infractions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            guild_id INTEGER,
            moderator_id INTEGER,
            type TEXT,
            reason TEXT,
            timestamp TEXT,
            status TEXT DEFAULT 'active',
            staff_note TEXT
        )
    """,
)

CORE_ALTERS_INFRACTIONS: tuple[str, ...] = (
    "ALTER TABLE infractions ADD COLUMN staff_note TEXT",
    "ALTER TABLE infractions ADD COLUMN status TEXT DEFAULT 'active'",
)

CORE_DDL_PART2: tuple[str, ...] = (
    """
        CREATE TABLE IF NOT EXISTS infraction_appeals (
            infraction_id INTEGER PRIMARY KEY,
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            appeal_reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            mod_response TEXT,
            timestamp TEXT NOT NULL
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
        CREATE TABLE IF NOT EXISTS blacklist (
            user_id INTEGER PRIMARY KEY,
            reason TEXT,
            timestamp TEXT
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS guild_blacklist (
            guild_id INTEGER PRIMARY KEY,
            reason TEXT,
            timestamp TEXT,
            banned_by INTEGER
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            guild_id INTEGER,
            channel_id INTEGER,
            message TEXT,
            expires_at TEXT,
            created_at TEXT
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS level_roles (
            guild_id INTEGER,
            level INTEGER,
            role_id INTEGER,
            PRIMARY KEY (guild_id, level)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS achievements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE,
            description TEXT,
            emoji TEXT,
            requirement_type TEXT,
            requirement_value INTEGER
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS user_achievements (
            user_id INTEGER,
            guild_id INTEGER,
            achievement_id INTEGER,
            earned_at TEXT,
            PRIMARY KEY (user_id, guild_id, achievement_id)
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
        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            guild_id INTEGER,
            moderator_id INTEGER,
            note TEXT,
            timestamp TEXT
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS tempbans (
            user_id INTEGER,
            guild_id INTEGER,
            expires_at TEXT,
            reason TEXT,
            PRIMARY KEY (user_id, guild_id)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS role_shop (
            guild_id INTEGER,
            role_id INTEGER,
            price INTEGER,
            duration_days INTEGER DEFAULT 0,
            PRIMARY KEY (guild_id, role_id)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS scheduled_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER,
            channel_id INTEGER,
            message TEXT,
            scheduled_time TEXT,
            created_by INTEGER,
            created_at TEXT
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS auto_responses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER,
            trigger TEXT,
            response TEXT,
            created_by INTEGER
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS auto_reactions (
            guild_id INTEGER,
            channel_id INTEGER,
            emoji TEXT,
            PRIMARY KEY (guild_id, channel_id)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS reputation (
            user_id INTEGER,
            guild_id INTEGER,
            given_by INTEGER,
            timestamp TEXT,
            PRIMARY KEY (user_id, guild_id, given_by)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS music_player_state (
            guild_id INTEGER PRIMARY KEY,
            channel_id INTEGER,
            voice_channel_id INTEGER,
            is_playing INTEGER DEFAULT 0,
            is_paused INTEGER DEFAULT 0,
            current_track TEXT,
            queue TEXT,
            volume INTEGER DEFAULT 100,
            loop_mode TEXT DEFAULT 'off',
            autoplay INTEGER DEFAULT 1,
            position REAL DEFAULT 0.0,
            is_247 INTEGER DEFAULT 0,
            radio_mode TEXT DEFAULT NULL,
            updated_at REAL
        )
    """,
)

CORE_ALTERS_MUSIC_AND_PREMIUM: tuple[str, ...] = (
    "ALTER TABLE music_player_state ADD COLUMN is_247 INTEGER DEFAULT 0",
    "ALTER TABLE music_player_state ADD COLUMN radio_mode TEXT DEFAULT NULL",
)

CORE_DDL_PART3: tuple[str, ...] = (
    BOT_STATE_DDL,
    """
        CREATE TABLE IF NOT EXISTS music_commands (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER,
            command TEXT,
            payload TEXT,
            created_at REAL,
            status TEXT DEFAULT 'pending',
            result TEXT
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS music_autoplay_usage (
            guild_id INTEGER,
            usage_date TEXT,
            count INTEGER DEFAULT 0,
            PRIMARY KEY (guild_id, usage_date)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS game_stats (
            user_id INTEGER,
            guild_id INTEGER,
            game_type TEXT,
            wins INTEGER DEFAULT 0,
            losses INTEGER DEFAULT 0,
            draws INTEGER DEFAULT 0,
            PRIMARY KEY (user_id, guild_id, game_type)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS giveaways (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER,
            channel_id INTEGER,
            message_id INTEGER,
            prize TEXT,
            winners_count INTEGER,
            end_time TEXT,
            host_id INTEGER,
            requirements TEXT,
            participants TEXT,
            ended BOOLEAN DEFAULT 0
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS message_count (
            user_id INTEGER,
            guild_id INTEGER,
            count INTEGER DEFAULT 0,
            PRIMARY KEY (user_id, guild_id)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS tracking (
            user_id INTEGER PRIMARY KEY,
            started_at TEXT
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS custom_commands (
            guild_id INTEGER,
            trigger TEXT,
            response TEXT,
            type TEXT DEFAULT 'text',
            created_by INTEGER,
            PRIMARY KEY (guild_id, trigger)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS starboard_messages (
            original_message_id INTEGER PRIMARY KEY,
            starboard_message_id INTEGER,
            guild_id INTEGER,
            channel_id INTEGER,
            starboard_channel_id INTEGER
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS social_profiles (
            user_id INTEGER PRIMARY KEY,
            bio TEXT,
            twitter TEXT,
            instagram TEXT,
            github TEXT,
            youtube TEXT,
            twitch TEXT,
            website TEXT
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS premium_guilds (
            guild_id INTEGER PRIMARY KEY,
            activated_at TEXT,
            expires_at TEXT,
            custom_background TEXT,
            custom_bot_name TEXT,
            custom_bot_avatar TEXT
        )
    """,
)

CORE_ALTERS_MID: tuple[str, ...] = (
    "ALTER TABLE premium_guilds ADD COLUMN custom_bot_name TEXT",
    "ALTER TABLE premium_guilds ADD COLUMN custom_bot_avatar TEXT",
    "ALTER TABLE premium_guilds ADD COLUMN plan TEXT DEFAULT 'monthly'",
    "ALTER TABLE premium_users ADD COLUMN plan TEXT DEFAULT 'monthly'",
)

CORE_DDL_PART4: tuple[str, ...] = (
    """
        CREATE TABLE IF NOT EXISTS stats_channels (
            channel_id INTEGER PRIMARY KEY,
            guild_id INTEGER,
            type TEXT,
            format TEXT,
            timezone TEXT
        )
    """,
)

CORE_ALTERS_STATS_AND_AI: tuple[str, ...] = (
    "ALTER TABLE stats_channels ADD COLUMN timezone TEXT",
)

CORE_DDL_PART5: tuple[str, ...] = (
    """
        CREATE TABLE IF NOT EXISTS guild_levels (
            user_id INTEGER,
            guild_id INTEGER,
            xp INTEGER DEFAULT 0,
            level INTEGER DEFAULT 1,
            weekly_xp INTEGER DEFAULT 0,
            PRIMARY KEY (user_id, guild_id)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS guild_economy (
            user_id INTEGER NOT NULL,
            guild_id INTEGER NOT NULL,
            balance INTEGER DEFAULT 0,
            bank INTEGER DEFAULT 0,
            PRIMARY KEY (user_id, guild_id)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS guild_shop (
            guild_id INTEGER NOT NULL,
            item_name TEXT NOT NULL,
            price INTEGER NOT NULL,
            description TEXT,
            PRIMARY KEY (guild_id, item_name)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS guild_inventory (
            user_id INTEGER NOT NULL,
            guild_id INTEGER NOT NULL,
            item_name TEXT NOT NULL,
            quantity INTEGER DEFAULT 0,
            PRIMARY KEY (user_id, guild_id, item_name)
        )
    """,
    "CREATE INDEX IF NOT EXISTS idx_guild_economy_bal ON guild_economy(guild_id, balance DESC)",
    """
        CREATE TABLE IF NOT EXISTS birthdays (
            user_id INTEGER PRIMARY KEY,
            day INTEGER,
            month INTEGER,
            year INTEGER
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS user_memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            memory_text TEXT,
            timestamp TEXT
        )
    """,
)

CORE_ALTERS_MEMORIES_AND_AI: tuple[str, ...] = (
    "ALTER TABLE user_memories ADD COLUMN guild_id INTEGER",
    "ALTER TABLE ai_settings ADD COLUMN emotional_support BOOLEAN DEFAULT 0",
    "ALTER TABLE ai_settings ADD COLUMN voice_transcription BOOLEAN DEFAULT 0",
)

CORE_DDL_PART6: tuple[str, ...] = (
    """
        CREATE TABLE IF NOT EXISTS ai_settings (
            guild_id INTEGER PRIMARY KEY,
            personality_prompt TEXT,
            moderation_channel_id INTEGER,
            tts_enabled BOOLEAN DEFAULT 0,
            toxicity_threshold REAL DEFAULT 0.8,
            emotional_support BOOLEAN DEFAULT 0,
            voice_transcription BOOLEAN DEFAULT 0
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS guess_stats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            guild_id INTEGER,
            attempts INTEGER,
            timestamp TEXT
        )
    """,
    "CREATE INDEX IF NOT EXISTS idx_warnings_user_guild ON warnings(user_id, guild_id)",
    "CREATE INDEX IF NOT EXISTS idx_infractions_user_guild ON infractions(user_id, guild_id)",
    "CREATE INDEX IF NOT EXISTS idx_user_memories_user_guild ON user_memories(user_id, guild_id)",
    "CREATE INDEX IF NOT EXISTS idx_user_achievements_user_guild ON user_achievements(user_id, guild_id)",
    "CREATE INDEX IF NOT EXISTS idx_inventory_user ON inventory(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_ranking_xp ON users(xp DESC)",
    "CREATE INDEX IF NOT EXISTS idx_guild_ranking_xp ON guild_levels(guild_id, xp DESC)",
    """
        CREATE TABLE IF NOT EXISTS user_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            text TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS quarantine_config (
            guild_id INTEGER PRIMARY KEY,
            role_id INTEGER NOT NULL,
            min_age_days INTEGER NOT NULL DEFAULT 7
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS emoji_usage (
            guild_id INTEGER,
            emoji TEXT,
            count INTEGER DEFAULT 0,
            PRIMARY KEY (guild_id, emoji)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS message_activity (
            guild_id INTEGER,
            user_id INTEGER,
            date TEXT,
            count INTEGER DEFAULT 0,
            PRIMARY KEY (guild_id, user_id, date)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS antiraid_config (
            guild_id INTEGER PRIMARY KEY,
            enabled INTEGER DEFAULT 1,
            join_threshold INTEGER DEFAULT 10,
            window_seconds INTEGER DEFAULT 10,
            alert_channel_id INTEGER,
            lockdown_minutes INTEGER DEFAULT 5,
            dehoist_enabled INTEGER DEFAULT 0
        )
    """,
)

CORE_ALTERS_ANTIRAID: tuple[str, ...] = (
    "ALTER TABLE antiraid_config ADD COLUMN dehoist_enabled INTEGER DEFAULT 0",
)

CORE_DDL_PART7: tuple[str, ...] = (
    """
        CREATE TABLE IF NOT EXISTS server_discovery (
            guild_id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT DEFAULT '',
            icon TEXT,
            invite_url TEXT,
            invite_channel_id INTEGER,
            tags TEXT DEFAULT '',
            category TEXT DEFAULT 'General',
            member_count INTEGER DEFAULT 0,
            bump_count INTEGER DEFAULT 0,
            last_bump_at TEXT,
            last_bump_user_id INTEGER,
            is_public INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """,
    "CREATE INDEX IF NOT EXISTS idx_server_discovery_bump ON server_discovery (is_public, last_bump_at DESC)",
    """
        CREATE TABLE IF NOT EXISTS verification_config (
            guild_id INTEGER PRIMARY KEY,
            enabled INTEGER DEFAULT 1,
            verification_channel_id INTEGER NOT NULL,
            unverified_role_id INTEGER NOT NULL,
            verified_role_id INTEGER NOT NULL,
            verification_type TEXT DEFAULT 'emoji'
        )
    """,
)

CORE_DDL_PART8: tuple[str, ...] = (
    """
        CREATE TABLE IF NOT EXISTS active_temp_roles (
            guild_id INTEGER,
            user_id INTEGER,
            role_id INTEGER,
            expires_at TEXT,
            PRIMARY KEY (guild_id, user_id, role_id)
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
)

CORE_ALTERS_WELCOME: tuple[str, ...] = (
    "ALTER TABLE welcome_config ADD COLUMN card_heading TEXT DEFAULT 'BIENVENIDO'",
    "ALTER TABLE welcome_config ADD COLUMN member_label TEXT DEFAULT 'Miembro'",
    "ALTER TABLE welcome_config ADD COLUMN custom_text TEXT DEFAULT ''",
    "ALTER TABLE welcome_config ADD COLUMN layout_json TEXT DEFAULT '{}'",
)

CORE_DDL_PART9: tuple[str, ...] = (
    """
        CREATE TABLE IF NOT EXISTS trivia_questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            question TEXT NOT NULL,
            answer TEXT NOT NULL
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS trivia_config (
            guild_id INTEGER PRIMARY KEY,
            channel_id INTEGER,
            reward INTEGER DEFAULT 100,
            interval_minutes INTEGER DEFAULT 0
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS color_config (
            guild_id INTEGER PRIMARY KEY,
            price INTEGER DEFAULT 500,
            duration_days INTEGER DEFAULT 30
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS stream_alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER,
            channel_id INTEGER,
            platform TEXT DEFAULT 'twitch',
            username TEXT,
            last_notified TEXT,
            UNIQUE(guild_id, platform, username)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS rss_feeds (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER,
            channel_id INTEGER,
            url TEXT,
            last_entry_id TEXT,
            UNIQUE(guild_id, url)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS github_config (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER,
            channel_id INTEGER,
            repo TEXT,
            last_event_id TEXT,
            UNIQUE(guild_id, repo)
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
        CREATE TABLE IF NOT EXISTS invite_tracker (
            guild_id INTEGER,
            inviter_id INTEGER,
            invited_id INTEGER,
            invite_code TEXT,
            timestamp TEXT,
            PRIMARY KEY (guild_id, invited_id)
        )
    """,
    "CREATE INDEX IF NOT EXISTS idx_invite_tracker_inviter ON invite_tracker(guild_id, inviter_id)",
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
    "CREATE INDEX IF NOT EXISTS idx_audit_guild_id ON audit_events(guild_id, id DESC)",
)

CORE_ALTERS_BACKUPS: tuple[str, ...] = (
    "ALTER TABLE server_backups ADD COLUMN status TEXT DEFAULT 'ready'",
    "ALTER TABLE server_backups ADD COLUMN kind TEXT DEFAULT 'structure'",
)

CORE_DDL_PART10: tuple[str, ...] = (
    """
        CREATE TABLE IF NOT EXISTS premium_users (
            user_id INTEGER PRIMARY KEY,
            tier TEXT DEFAULT 'premium',
            activated_at TEXT,
            expires_at TEXT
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
        CREATE TABLE IF NOT EXISTS voice_time (
            user_id INTEGER NOT NULL,
            guild_id INTEGER NOT NULL,
            weekly_seconds INTEGER DEFAULT 0,
            total_seconds INTEGER DEFAULT 0,
            last_channel_name TEXT,
            last_active TEXT,
            PRIMARY KEY (user_id, guild_id)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS forum_resolutions (
            thread_id INTEGER PRIMARY KEY,
            guild_id INTEGER NOT NULL,
            channel_id INTEGER NOT NULL,
            resolved_by INTEGER NOT NULL,
            resolved_at TEXT NOT NULL
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS forum_config (
            guild_id INTEGER NOT NULL,
            channel_id INTEGER NOT NULL,
            auto_close_days INTEGER DEFAULT 7,
            PRIMARY KEY (guild_id, channel_id)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS polls (
            message_id INTEGER PRIMARY KEY,
            channel_id INTEGER NOT NULL,
            guild_id INTEGER NOT NULL,
            question TEXT NOT NULL,
            options TEXT NOT NULL,
            votes TEXT NOT NULL DEFAULT '{}',
            author_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            closed INTEGER DEFAULT 0
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            channel_id INTEGER,
            guild_id INTEGER,
            message TEXT NOT NULL,
            remind_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            delivered INTEGER DEFAULT 0
        )
    """,
)

CORE_ALTERS_REMINDERS: tuple[str, ...] = (
    "ALTER TABLE server_discovery ADD COLUMN bump_reminder_role_id INTEGER",
    "ALTER TABLE reminders ADD COLUMN delivered INTEGER DEFAULT 0",
    "ALTER TABLE reminders ADD COLUMN remind_at TEXT",
)

CORE_DDL_PART11: tuple[str, ...] = (
    """
        CREATE TABLE IF NOT EXISTS ticket_snippets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            content TEXT NOT NULL,
            created_by INTEGER NOT NULL,
            usage_count INTEGER DEFAULT 0,
            UNIQUE(guild_id, name)
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS ticket_ratings (
            ticket_id INTEGER PRIMARY KEY,
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            rating INTEGER NOT NULL,
            rated_at TEXT NOT NULL
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS antinuke_config (
            guild_id INTEGER PRIMARY KEY,
            enabled INTEGER DEFAULT 0,
            max_channel_deletes INTEGER DEFAULT 3,
            max_role_deletes INTEGER DEFAULT 3,
            max_bans INTEGER DEFAULT 5,
            max_kicks INTEGER DEFAULT 5,
            window_seconds INTEGER DEFAULT 10,
            action TEXT DEFAULT 'strip_roles',
            log_channel_id INTEGER,
            whitelist TEXT DEFAULT '[]'
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS antinuke_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            user_name TEXT,
            action_type TEXT NOT NULL,
            count INTEGER NOT NULL,
            action_taken TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS system_schedule (
            key TEXT PRIMARY KEY,
            last_run TEXT NOT NULL
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS privacy_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            user_name TEXT,
            request_type TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            data_snapshot TEXT,
            requested_at TEXT NOT NULL,
            processed_at TEXT,
            processed_by INTEGER,
            encrypted_ip_backup TEXT,
            admin_notes TEXT
        )
    """,
    """
        CREATE TABLE IF NOT EXISTS privacy_security_fingerprints (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            encrypted_ip_fingerprint TEXT NOT NULL,
            salt TEXT NOT NULL,
            created_at TEXT NOT NULL,
            legal_basis TEXT DEFAULT 'Art. 6.1.f RGPD - Prevención de abusos y multicuentas'
        )
    """,
)


async def _exec_batch(db, statements: tuple[str, ...]) -> None:
    for stmt in statements:
        await db.execute(stmt)


async def _exec_alters(db, statements: tuple[str, ...]) -> None:
    for stmt in statements:
        try:
            await db.execute(stmt)
        except Exception:
            pass


async def apply_core_schema(database, conn) -> None:
    """Create all core Dabot tables/indexes and invoke companion schemas."""
    await _exec_batch(conn, CORE_DDL_PART1)
    await _exec_alters(conn, CORE_ALTERS_INFRACTIONS)
    await _exec_batch(conn, CORE_DDL_PART2)
    await _exec_alters(conn, CORE_ALTERS_MUSIC_AND_PREMIUM)
    await _exec_batch(conn, CORE_DDL_PART3)
    await _exec_alters(conn, CORE_ALTERS_MID)
    await _exec_batch(conn, CORE_DDL_PART4)
    await _exec_alters(conn, CORE_ALTERS_STATS_AND_AI)
    await _exec_batch(conn, CORE_DDL_PART5)
    await _exec_alters(conn, CORE_ALTERS_MEMORIES_AND_AI)
    await _exec_batch(conn, CORE_DDL_PART6)
    await _exec_alters(conn, CORE_ALTERS_ANTIRAID)
    await _exec_batch(conn, CORE_DDL_PART7)

    from utils import verify_log
    from utils.alt_intel import ensure_schema_async

    await ensure_schema_async(database)
    await conn.execute(verify_log.SCHEMA)
    await _exec_batch(
        conn,
        (
            "CREATE INDEX IF NOT EXISTS idx_ve_guild ON verification_events(guild_id, id DESC)",
            "CREATE INDEX IF NOT EXISTS idx_ve_user ON verification_events(user_id)",
            "CREATE INDEX IF NOT EXISTS idx_ve_guild_user ON verification_events(guild_id, user_id, id DESC)",
        ),
    )

    await _exec_batch(conn, CORE_DDL_PART8)
    await _exec_alters(conn, CORE_ALTERS_WELCOME)
    await _exec_batch(conn, CORE_DDL_PART9)
    await _exec_alters(conn, CORE_ALTERS_BACKUPS)
    await _exec_batch(conn, CORE_DDL_PART10)
    await _exec_alters(conn, CORE_ALTERS_REMINDERS)
    await _exec_batch(conn, CORE_DDL_PART11)

    # Primero las tablas de economía como están en producción; luego lo que les falte.
    from utils.economy_schema import ECONOMY_STATEMENTS, MIGRATION_STATEMENTS

    await _exec_batch(conn, tuple(ECONOMY_STATEMENTS))
    await _exec_alters(conn, tuple(MIGRATION_STATEMENTS))
    await conn.commit()

    from utils.economy.schema import ensure_economy_schema_async

    await ensure_economy_schema_async(database)
