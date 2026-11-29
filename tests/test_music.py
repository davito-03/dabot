"""
Unit and integration tests for Dabot's Advanced Music System.
Covers:
- URL recognition & platform parsing (YouTube, Spotify, Deezer, Apple Music)
- Time duration string parsing (parse_time_str)
- MusicTrack dataclass serialization, progress bar calculation & formatting
- Autoplay quota enforcement (20 tracks/day free tier vs unlimited Premium)
- Autoplay candidate deduplication and history tracking
- Dashboard IPC command queuing and player state storage in SQLite
"""

import asyncio
import datetime
import json
import sqlite3
import pytest

from cogs.music import parse_time_str
from utils.music_core import (
    MusicTrack,
    SPOTIFY_TRACK_RE,
    SPOTIFY_ALBUM_RE,
    SPOTIFY_PLAYLIST_RE,
    DEEZER_TRACK_RE,
    APPLE_MUSIC_RE,
    RADIO_STATIONS,
    create_radio_track,
    download_track_file,
    get_youtube_autocomplete,
)


def test_parse_time_str():
    # Plain seconds
    assert parse_time_str("45") == 45
    assert parse_time_str("0") == 0
    assert parse_time_str("120") == 120

    # MM:SS
    assert parse_time_str("1:30") == 90
    assert parse_time_str("03:15") == 195
    assert parse_time_str("00:59") == 59

    # HH:MM:SS
    assert parse_time_str("1:00:00") == 3600
    assert parse_time_str("01:02:03") == 3723

    # Invalid formats
    assert parse_time_str("invalid") is None
    assert parse_time_str("-15") is None
    assert parse_time_str("1:2:3:4") is None
    assert parse_time_str("") is None


def test_platform_url_regexes():
    # Spotify URLs
    spotify_track = "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT"
    spotify_album = "https://open.spotify.com/album/1DFixLWuPkv3KT3TnV35m3"
    spotify_playlist = "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"

    assert SPOTIFY_TRACK_RE.search(spotify_track) is not None
    assert SPOTIFY_TRACK_RE.search(spotify_track).group(1) == "4cOdK2wGLETKBW3PvgPWqT"

    assert SPOTIFY_ALBUM_RE.search(spotify_album) is not None
    assert SPOTIFY_PLAYLIST_RE.search(spotify_playlist) is not None

    # Deezer URLs
    deezer_track = "https://www.deezer.com/track/3135556"
    assert DEEZER_TRACK_RE.search(deezer_track) is not None
    assert DEEZER_TRACK_RE.search(deezer_track).group(1) == "3135556"

    # Apple Music URLs
    apple_track = "https://music.apple.com/us/album/yellow/1122334455"
    assert APPLE_MUSIC_RE.search(apple_track) is not None


def test_music_track_dataclass():
    track = MusicTrack(
        id="dQw4w9WgXcQ",
        title="Never Gonna Give You Up",
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        duration=213,
        thumbnail="https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
        uploader="Rick Astley",
        requester_id=123456789,
        requester_name="Davito",
        platform="youtube",
    )

    # Duration string format
    assert track.duration_formatted == "3:33"

    # Serialization and deserialization
    data = track.to_dict()
    assert data["id"] == "dQw4w9WgXcQ"
    assert data["title"] == "Never Gonna Give You Up"
    assert data["requester_name"] == "Davito"
    assert data["duration_formatted"] == "3:33"

    restored = MusicTrack.from_dict(data)
    assert restored.id == track.id
    assert restored.title == track.title
    assert restored.duration == track.duration
    assert restored.platform == track.platform


def test_autoplay_candidate_deduplication():
    # Simulate a history list and candidate list
    history_ids = {"song1", "song2", "song3"}
    candidates = [
        {"id": "song1", "title": "Old Song 1"},
        {"id": "song2", "title": "Old Song 2"},
        {"id": "song4", "title": "Fresh Song 4"},
        {"id": "song5", "title": "Fresh Song 5"},
    ]

    filtered = [c for c in candidates if c["id"] not in history_ids]
    assert len(filtered) == 2
    assert filtered[0]["id"] == "song4"
    assert filtered[1]["id"] == "song5"


@pytest.mark.asyncio
async def test_youtube_autocomplete():
    # Test that get_youtube_autocomplete returns a list of strings
    results = await get_youtube_autocomplete("quevedo bzrp")
    assert isinstance(results, list)
    if results:
        assert isinstance(results[0], str)
        assert len(results) <= 15


def test_autoplay_quota_database_enforcement():
    # Test the autoplay daily limit: 20 per day for free guilds, unlimited for premium guilds
    conn = sqlite3.connect(":memory:")
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE music_autoplay_usage (
            guild_id TEXT NOT NULL,
            usage_date TEXT NOT NULL,
            count INTEGER DEFAULT 0,
            PRIMARY KEY (guild_id, usage_date)
        )
    """)
    conn.commit()

    guild_id = "1122334455"
    today = datetime.date.today().isoformat()

    def get_count():
        cur.execute("SELECT count FROM music_autoplay_usage WHERE guild_id = ? AND usage_date = ?", (guild_id, today))
        row = cur.fetchone()
        return row[0] if row else 0

    def increment_count():
        cur.execute("""
            INSERT INTO music_autoplay_usage (guild_id, usage_date, count)
            VALUES (?, ?, 1)
            ON CONFLICT(guild_id, usage_date) DO UPDATE SET count = count + 1
        """, (guild_id, today))
        conn.commit()

    # Free guild simulation: limit = 20
    is_premium = False
    for i in range(20):
        current = get_count()
        if not is_premium and current >= 20:
            pytest.fail("Should not reach limit yet")
        increment_count()

    assert get_count() == 20

    # 21st song attempt: should be blocked for free tier
    current = get_count()
    allowed = is_premium or (current < 20)
    assert not allowed, "21st autoplay track should be blocked for non-premium guild"

    # Premium guild simulation: should bypass limit
    is_premium = True
    allowed_premium = is_premium or (current < 20)
    assert allowed_premium, "Premium guild should have unlimited autoplay"


def test_music_ipc_and_state_persistence():
    # Test SQLite tables used for dashboard IPC and live player state
    conn = sqlite3.connect(":memory:")
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE music_commands (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id TEXT NOT NULL,
            action TEXT NOT NULL,
            payload TEXT,
            status TEXT DEFAULT 'pending',
            created_at REAL NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE music_player_state (
            guild_id TEXT PRIMARY KEY,
            is_playing INTEGER DEFAULT 0,
            is_paused INTEGER DEFAULT 0,
            volume INTEGER DEFAULT 100,
            loop_mode TEXT DEFAULT 'off',
            autoplay INTEGER DEFAULT 0,
            position REAL DEFAULT 0,
            current_track TEXT,
            queue_json TEXT,
            updated_at REAL NOT NULL
        )
    """)
    conn.commit()

    guild_id = "9988776655"
    now = 1700000000.0

    # Insert IPC command from dashboard
    cur.execute("""
        INSERT INTO music_commands (guild_id, action, payload, created_at)
        VALUES (?, ?, ?, ?)
    """, (guild_id, "seek", json.dumps({"position": 120}), now))
    conn.commit()

    # Bot reads pending command
    cur.execute("SELECT id, action, payload FROM music_commands WHERE guild_id = ? AND status = 'pending' ORDER BY id ASC LIMIT 1", (guild_id,))
    cmd = cur.fetchone()
    assert cmd is not None
    cmd_id, action, payload = cmd
    assert action == "seek"
    assert json.loads(payload)["position"] == 120

    # Mark completed
    cur.execute("UPDATE music_commands SET status = 'completed' WHERE id = ?", (cmd_id,))
    conn.commit()

    # Update player state
    track_payload = {
        "id": "abc123xyz",
        "title": "Song Title",
        "duration": 200,
        "uploader": "Artist",
    }
    cur.execute("""
        INSERT INTO music_player_state (guild_id, is_playing, is_paused, volume, loop_mode, autoplay, position, current_track, queue_json, updated_at)
        VALUES (?, 1, 0, 80, 'off', 1, 45.0, ?, ?, ?)
    """, (guild_id, json.dumps(track_payload), json.dumps([track_payload]), now))
    conn.commit()

    # Dashboard reads player state
    cur.execute("SELECT is_playing, is_paused, volume, autoplay, position, current_track, queue_json FROM music_player_state WHERE guild_id = ?", (guild_id,))
    state = cur.fetchone()
    assert state[0] == 1  # is_playing
    assert state[1] == 0  # is_paused
    assert state[2] == 80  # volume
    assert state[3] == 1  # autoplay
    assert state[4] == 45.0  # position
    assert json.loads(state[5])["title"] == "Song Title"
    assert len(json.loads(state[6])) == 1


def test_radio_stations_catalog_and_aliases():
    # Verify all 8 stations exist and have mandatory properties
    expected_keys = ["lofi", "chillhop", "top_hits", "urban", "rock", "synthwave", "edm", "jazz"]
    for key in expected_keys:
        assert key in RADIO_STATIONS, f"Station {key} missing from RADIO_STATIONS"
        st = RADIO_STATIONS[key]
        assert "url" in st and st["url"].startswith("http")
        assert "name" in st
        assert "genre" in st

    # Test create_radio_track with standard key
    track = create_radio_track("lofi", requester="Davito")
    assert track is not None
    assert track.platform == "radio"
    assert track.duration == 0
    assert track.requester_name == "Davito"
    assert track.file_path == track.url
    assert track.is_downloaded is True

    # Test aliases
    assert create_radio_track("los40").id == "radio_top_hits"
    assert create_radio_track("los40urban").id == "radio_urban"
    assert create_radio_track("rockantenne").id == "radio_rock"
    assert create_radio_track("ibiza").id == "radio_edm"
    assert create_radio_track("chill").id == "radio_chillhop"

    # Test unknown station returns None
    assert create_radio_track("unknown_station_xyz") is None


@pytest.mark.asyncio
async def test_download_track_file_radio_stream_bypass():
    track = create_radio_track("synthwave")
    res = await download_track_file(track)
    assert res == track.url
    assert track.is_downloaded is True
    assert track.file_path == track.url


def test_247_mode_premium_restriction_and_state_persistence():
    conn = sqlite3.connect(":memory:")
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE music_player_state (
            guild_id INTEGER PRIMARY KEY,
            channel_id INTEGER,
            voice_channel_id INTEGER,
            is_playing INTEGER DEFAULT 0,
            is_paused INTEGER DEFAULT 0,
            current_track TEXT,
            queue TEXT,
            volume INTEGER DEFAULT 100,
            loop_mode TEXT DEFAULT 'off',
            autoplay INTEGER DEFAULT 0,
            position REAL DEFAULT 0,
            is_247 INTEGER DEFAULT 0,
            radio_mode TEXT DEFAULT NULL,
            updated_at REAL NOT NULL
        )
    """)
    conn.commit()

    # Premium check simulation
    def can_enable_247(is_premium: bool) -> bool:
        return bool(is_premium)

    assert not can_enable_247(is_premium=False)
    assert can_enable_247(is_premium=True)

    # Persist 24/7 and radio mode state in database
    cur.execute("""
        INSERT INTO music_player_state (
            guild_id, channel_id, voice_channel_id, is_playing, is_247, radio_mode, updated_at
        ) VALUES (?, ?, ?, 1, 1, 'lofi', ?)
    """, (12345678, 1111, 2222, 1700000000.0))
    conn.commit()

    cur.execute("SELECT is_247, radio_mode, voice_channel_id FROM music_player_state WHERE guild_id = 12345678")
    row = cur.fetchone()
    assert row[0] == 1  # is_247
    assert row[1] == "lofi"  # radio_mode
    assert row[2] == 2222  # voice_channel_id
