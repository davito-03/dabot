"""
Tests for Queue Management and /playnext Feature in Dabot and Dabot DJs
"""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord.ext import commands

from utils.music_core import MusicTrack
from cogs.music import GuildPlayer, Music


class TestMusicQueueAndPlaynext(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())
        self.bot.db = MagicMock()
        self.bot.db.execute = AsyncMock()
        self.bot.db.fetch_all = AsyncMock()
        self.bot.db.is_guild_premium = AsyncMock(return_value=True)

        self.guild = MagicMock(spec=discord.Guild)
        self.guild.id = 123456789
        self.guild.name = "Test Guild"

        self.channel = MagicMock(spec=discord.TextChannel)
        self.channel.id = 987654321

        self.user = MagicMock(spec=discord.Member)
        self.user.id = 111222333
        self.user.display_name = "Tester"
        self.user.voice = MagicMock()
        self.user.voice.channel = MagicMock(spec=discord.VoiceChannel)
        self.user.voice.channel.id = 456456456

        self.music_cog = Music(self.bot)
        self.player = GuildPlayer(self.music_cog, self.guild)
        self.player.voice_client = MagicMock(spec=discord.VoiceClient)
        self.player.voice_client.is_connected = MagicMock(return_value=True)
        self.player.voice_client.is_playing = MagicMock(return_value=True)
        self.player.voice_client.is_paused = MagicMock(return_value=False)
        self.player.voice_client.channel = self.user.voice.channel
        self.player.sync_state = AsyncMock()
        self.player.trigger_prefetch = MagicMock()
        self.music_cog.players[self.guild.id] = self.player

    async def asyncTearDown(self):
        self.music_cog.poll_commands_loop.cancel()
        self.music_cog.cache_clean_loop.cancel()

    def _create_mock_track(self, tid: str, title: str) -> MusicTrack:
        return MusicTrack(
            id=tid,
            title=title,
            url=f"https://www.youtube.com/watch?v={tid}",
            webpage_url=f"https://www.youtube.com/watch?v={tid}",
            duration=210,
            thumbnail="https://example.com/thumb.jpg",
            uploader="Artist",
            requester_id=self.user.id,
            requester_name=self.user.display_name,
            platform="youtube"
        )

    async def test_playnext_by_queue_number(self):
        """Test moving a track already in the queue to index 0 using /playnext <number>"""
        t1 = self._create_mock_track("id1", "Track 1")
        t2 = self._create_mock_track("id2", "Track 2")
        t3 = self._create_mock_track("id3", "Track 3")
        self.player.queue = [t1, t2, t3]

        interaction = MagicMock(spec=discord.Interaction)
        interaction.user = self.user
        interaction.guild = self.guild
        interaction.channel = self.channel
        interaction.response = MagicMock()
        interaction.response.send_message = AsyncMock()

        # Call playnext with position "3" (Track 3)
        await self.music_cog._exec_playnext(interaction, cancion="3", saltar_ahora=False)

        # Track 3 should now be at index 0
        self.assertEqual(self.player.queue[0].id, "id3")
        self.assertEqual(self.player.queue[1].id, "id1")
        self.assertEqual(self.player.queue[2].id, "id2")
        interaction.response.send_message.assert_called_once()
        self.assertIn("Track 3", interaction.response.send_message.call_args[0][0])

    async def test_playnext_by_queue_number_with_immediate_jump(self):
        """Test jumping immediately to track at position N with saltar_ahora=True"""
        t1 = self._create_mock_track("id1", "Track 1")
        t2 = self._create_mock_track("id2", "Track 2")
        t3 = self._create_mock_track("id3", "Track 3")
        self.player.queue = [t1, t2, t3]
        self.player.skip = MagicMock()

        interaction = MagicMock(spec=discord.Interaction)
        interaction.user = self.user
        interaction.guild = self.guild
        interaction.channel = self.channel
        interaction.response = MagicMock()
        interaction.response.send_message = AsyncMock()

        await self.music_cog._exec_playnext(interaction, cancion="2", saltar_ahora=True)

        self.assertEqual(self.player.queue[0].id, "id2")
        self.player.skip.assert_called_once()
        self.assertIn("Saltando inmediatamente", interaction.response.send_message.call_args[0][0])

    async def test_playnext_by_query_inserts_at_front(self):
        """Test resolving a query and putting it at index 0"""
        t1 = self._create_mock_track("id1", "Existing Track 1")
        self.player.queue = [t1]
        self.player.current = self._create_mock_track("cur", "Current Track")

        interaction = MagicMock(spec=discord.Interaction)
        interaction.user = self.user
        interaction.guild = self.guild
        interaction.channel = self.channel
        interaction.response = MagicMock()
        interaction.response.defer = AsyncMock()
        interaction.followup = MagicMock()
        interaction.followup.send = AsyncMock()

        new_track = self._create_mock_track("id_new", "Brand New Song")
        with patch("cogs.music.extract_track_info", AsyncMock(return_value=([new_track], None))):
            await self.music_cog._exec_playnext(interaction, cancion="Brand New Song", saltar_ahora=False)

        self.assertEqual(len(self.player.queue), 2)
        self.assertEqual(self.player.queue[0].id, "id_new")
        self.assertEqual(self.player.queue[1].id, "id1")

    async def test_ipc_queue_commands_move_and_playnext(self):
        """Test poll_commands_loop execution of move and playnext commands from Web Dashboard"""
        t1 = self._create_mock_track("id1", "Song 1")
        t2 = self._create_mock_track("id2", "Song 2")
        t3 = self._create_mock_track("id3", "Song 3")
        self.player.queue = [t1, t2, t3]

        self.bot.get_guild = MagicMock(return_value=self.guild)
        self.player.voice_client.is_connected = MagicMock(return_value=True)

        # Mock row from music_commands: tuple (id, guild_id, command, payload)
        move_row = (1, self.guild.id, "move", json.dumps({"from_index": 2, "to_index": 0}))
        self.bot.db.fetch_all = AsyncMock(return_value=[move_row])
        # La orden se reserva antes de ejecutarla (un solo bot por orden).
        self.bot.db.execute_returning = AsyncMock(return_value=(1,))
        self.guild.get_member = MagicMock(return_value=None)

        await self.music_cog.poll_commands_loop.coro(self.music_cog)

        self.assertEqual(self.player.queue[0].id, "id3")
        self.assertEqual(self.player.queue[1].id, "id1")
        self.assertEqual(self.player.queue[2].id, "id2")

        # Mock "playnext" command with jump=True
        self.player.skip = MagicMock()
        pn_row = (2, self.guild.id, "playnext", json.dumps({"index": 2, "jump": True}))
        self.bot.db.fetch_all = AsyncMock(return_value=[pn_row])

        await self.music_cog.poll_commands_loop.coro(self.music_cog)

        # Song 2 (at index 2) should move to index 0 and skip() called
        self.assertEqual(self.player.queue[0].id, "id2")
        self.player.skip.assert_called_once()

    def test_musica_child_commands_count_under_discord_limit(self):
        """Ensure @musica group child commands <= 25 (Discord hard limit)"""
        cmd_count = len(self.music_cog.musica.commands)
        self.assertLessEqual(cmd_count, 25, f"Child commands ({cmd_count}) exceed Discord limit of 25")
        self.assertEqual(cmd_count, 25)
        names = [c.name for c in self.music_cog.musica.commands]
        self.assertIn("playnext", names)


class TestDabotDJQueueOperations(unittest.IsolatedAsyncioTestCase):
    """Test Dabot DJ queue commands and instant skip behavior"""

    async def test_dabot_dj_player_skip_instant(self):
        """Verify skip() returns immediately when playing without blocking on _ensure_primed_now"""
        import sys
        import os
        if not os.path.isdir("/opt/dabot-dj/musicbot"):
            self.skipTest("dabot-dj no está disponible en este entorno")
        sys.path.append("/opt/dabot-dj")
        try:
            from musicbot.player import GuildPlayer as DJGuildPlayer
            from musicbot.resolver import Track as DJTrack

            mock_vc = MagicMock(spec=discord.VoiceClient)
            mock_vc.is_playing = MagicMock(return_value=True)
            mock_vc.is_paused = MagicMock(return_value=False)

            mock_guild = MagicMock(spec=discord.Guild)
            mock_guild.voice_client = mock_vc

            bot = MagicMock()
            bot.get_guild = MagicMock(return_value=mock_guild)

            player = DJGuildPlayer(bot, 123, MagicMock(), 180, None)
            player.current = DJTrack(title="Current DJ Song", webpage_url="https://youtube.com/watch?v=123", video_id="123")

            res = await player.skip()
            self.assertTrue(res)
            # Must have called voice.stop() immediately without hanging
            mock_vc.stop.assert_called_once()
        finally:
            if "/opt/dabot-dj" in sys.path:
                sys.path.remove("/opt/dabot-dj")


if __name__ == "__main__":
    unittest.main()
