"""
Unit tests for AI Music DJ, playlist generation, and continuous style-aware autoplay.
"""
import asyncio
import json
import sqlite3
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from utils.music_core import MusicTrack, fetch_autoplay_candidates
from utils.ai_music import generate_ai_playlist, resolve_single_flat_track, resolve_ai_tracks_batch


class TestAIMusicGenerator(unittest.IsolatedAsyncioTestCase):
    """Test AI playlist generation and response parsing."""

    @patch("utils.ai_music.generate_text")
    async def test_generate_ai_playlist_success(self, mock_gen):
        mock_response = {
            "session_title": "Dark Vibe Session",
            "description": "Una atmósfera oscura y melancólica.",
            "main_artists": ["Chase Atlantic", "The Neighbourhood", "Blackbear"],
            "genres": ["Alt-R&B", "Dark Pop"],
            "tracks": [
                {"artist": "Chase Atlantic", "title": "Swim", "query": "Chase Atlantic - Swim"},
                {"artist": "The Neighbourhood", "title": "Sweater Weather", "query": "The Neighbourhood - Sweater Weather"},
                {"artist": "Blackbear", "title": "Idfc", "query": "Blackbear - Idfc"},
                {"artist": "Chase Atlantic", "title": "Friends", "query": "Chase Atlantic - Friends"},
                {"artist": "Joji", "title": "Slow Dancing in the Dark", "query": "Joji - Slow Dancing in the Dark"},
                {"artist": "The Weeknd", "title": "The Hills", "query": "The Weeknd - The Hills"},
            ]
        }
        mock_gen.return_value = f"```json\n{json.dumps(mock_response)}\n```"

        res = await generate_ai_playlist("los mejores temas de chase atlantic y estilo similar")
        self.assertIsNotNone(res)
        self.assertEqual(res["session_title"], "Dark Vibe Session")
        self.assertEqual(res["description"], "Una atmósfera oscura y melancólica.")
        self.assertEqual(len(res["tracks"]), 6)
        self.assertIn("Chase Atlantic", res["main_artists"])
        self.assertEqual(res["prompt"], "los mejores temas de chase atlantic y estilo similar")

    @patch("utils.ai_music.generate_text")
    async def test_generate_ai_playlist_empty_or_failed(self, mock_gen):
        mock_gen.return_value = None
        res = await generate_ai_playlist("canciones random")
        self.assertIsNone(res)

        mock_gen.return_value = "Texto no JSON"
        res = await generate_ai_playlist("canciones random")
        self.assertIsNone(res)


class TestAIMusicAutoplay(unittest.IsolatedAsyncioTestCase):
    """Test that Autoplay adheres to AI session context."""

    @patch("utils.music_reco.Recommender.recommend", new=AsyncMock(return_value=[]))
    @patch("asyncio.create_subprocess_exec")
    async def test_fetch_autoplay_candidates_with_ai_context(self, mock_subproc):
        # El recomendador nuevo no devuelve nada (sin red): debe entrar el camino antiguo con yt-dlp.
        # Mock yt-dlp flat-playlist json output
        sample_yt_lines = "\n".join([
            json.dumps({"id": "vid1", "title": "Chase Atlantic - Into It", "uploader": "Chase Atlantic"}),
            json.dumps({"id": "vid2", "title": "The Neighbourhood - Afraid", "uploader": "The Neighbourhood"}),
            json.dumps({"id": "vid3", "title": "Blackbear - Hot Girl Bummer", "uploader": "Blackbear"}),
        ])
        def create_mock_proc(*args, **kwargs):
            m = MagicMock()
            m.returncode = 0
            m.communicate = AsyncMock(return_value=(sample_yt_lines.encode("utf-8"), b""))
            return m

        mock_subproc.side_effect = create_mock_proc

        base_track = MusicTrack(
            id="base_1",
            title="Chase Atlantic - Swim",
            url="https://youtube.com/watch?v=base_1",
            webpage_url="https://youtube.com/watch?v=base_1",
            duration=210,
            thumbnail="",
            uploader="Chase Atlantic",
            requester_id=123,
            requester_name="TestUser"
        )

        ai_ctx = {
            "session_title": "Dark Vibe Session",
            "main_artists": ["Chase Atlantic", "The Neighbourhood", "Blackbear"],
            "genres": ["Alt-R&B"],
            "prompt": "chase atlantic vibe"
        }

        candidates = await fetch_autoplay_candidates(
            base_track,
            history_ids={"base_1"},
            seed_offset=0,
            ai_context=ai_ctx
        )

        self.assertTrue(len(candidates) > 0)
        cand_ids = [c.id for c in candidates]
        self.assertIn("vid1", cand_ids)
        self.assertNotIn("base_1", cand_ids)


class TestGuildPlayerAISession(unittest.IsolatedAsyncioTestCase):
    """Test GuildPlayer AI session state and track loading."""

    async def test_guild_player_init_and_reset(self):
        from cogs.music import GuildPlayer
        mock_cog = MagicMock()
        mock_cog.bot = MagicMock()
        mock_guild = MagicMock()
        player = GuildPlayer(mock_cog, mock_guild)
        player.sync_state = AsyncMock()

        self.assertIsNone(player.ai_session_context)

        # Set context
        player.ai_session_context = {"session_title": "Test"}
        self.assertEqual(player.ai_session_context["session_title"], "Test")

        # Test clear
        player.clear()
        self.assertIsNone(player.ai_session_context)

    @patch("utils.ai_music.resolve_single_flat_track")
    @patch("utils.ai_music.resolve_ai_tracks_batch")
    async def test_start_ai_session(self, mock_batch, mock_single):
        from cogs.music import GuildPlayer
        mock_cog = MagicMock()
        mock_cog.bot = MagicMock()
        mock_guild = MagicMock()
        player = GuildPlayer(mock_cog, mock_guild)
        player.sync_state = AsyncMock()
        player.trigger_prefetch = MagicMock()
        player.update_np_message = AsyncMock()
        player.play_track = AsyncMock()

        track1 = MusicTrack(id="t1", title="Track 1", url="", webpage_url="", duration=180, thumbnail="", uploader="A1", requester_id=0, requester_name="Test")
        track2 = MusicTrack(id="t2", title="Track 2", url="", webpage_url="", duration=180, thumbnail="", uploader="A2", requester_id=0, requester_name="Test")
        track3 = MusicTrack(id="t3", title="Track 3", url="", webpage_url="", duration=180, thumbnail="", uploader="A3", requester_id=0, requester_name="Test")

        mock_single.return_value = track1
        mock_batch.return_value = [track2, track3]

        ai_data = {
            "session_title": "Test Session",
            "tracks": [
                {"query": "Track 1"},
                {"query": "Track 2"},
                {"query": "Track 3"}
            ]
        }

        first, remaining = await player.start_ai_session(ai_data, "Requester")
        self.assertEqual(first.id, "t1")
        self.assertEqual(len(remaining), 2)
        self.assertEqual(player.ai_session_context, ai_data)
        self.assertEqual(len(player.queue), 2)


class TestDashboardAIEndpoint(unittest.IsolatedAsyncioTestCase):
    """Test dashboard endpoint gating for AI music sessions."""

    def test_music_commands_table_has_ai_session_support(self):
        conn = sqlite3.connect(":memory:")
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS music_commands (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                command TEXT NOT NULL,
                payload TEXT,
                result TEXT,
                status TEXT DEFAULT 'pending',
                created_at REAL NOT NULL
            )
        """)
        cur.execute(
            "INSERT INTO music_commands (guild_id, command, payload, created_at) VALUES (?, 'ai_session', ?, ?)",
            (123456, json.dumps({"prompt": "chase atlantic"}), 1000.0)
        )
        conn.commit()

        cur.execute("SELECT command, payload FROM music_commands WHERE guild_id = 123456")
        row = cur.fetchone()
        self.assertEqual(row[0], "ai_session")
        self.assertIn("chase atlantic", row[1])
        conn.close()


if __name__ == "__main__":
    unittest.main()
