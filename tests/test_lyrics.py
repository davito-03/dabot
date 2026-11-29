"""
Unit tests for the Lyrics Provider and Music Lyrics Integration.
Compatible with both pytest and python -m unittest.
"""

import asyncio
import unittest
from unittest.mock import AsyncMock, patch, MagicMock

from utils.lyrics_provider import (
    clean_track_info,
    split_lyrics_to_pages,
    LyricsResult,
    LyricsProvider,
    get_lyrics_for_query,
)
from utils.music_core import MusicTrack, fetch_track_lyrics


class TestLyrics(unittest.TestCase):

    @classmethod
    def tearDownClass(cls):
        from utils.lyrics_provider import lyrics_provider
        asyncio.run(lyrics_provider.close())

    def test_clean_track_info(self):
        # YouTube Official Video tags
        a, t, q = clean_track_info("Queen - Bohemian Rhapsody (Official Video) [HD]")
        self.assertEqual(a, "Queen")
        self.assertEqual(t, "Bohemian Rhapsody")
        self.assertIn("Queen Bohemian Rhapsody", q)

        # Spanish Video Oficial
        a, t, q = clean_track_info("ROSALÍA - DESPECHÁ (Video Oficial)")
        self.assertEqual(a, "ROSALÍA")
        self.assertEqual(t, "DESPECHÁ")

        # Uploader fallback with Topic
        a, t, q = clean_track_info("Tití Me Preguntó (Audio)", uploader="Bad Bunny - Topic")
        self.assertEqual(a, "Bad Bunny")
        self.assertEqual(t, "Tití Me Preguntó")

        # Audio oficial and pipes
        a, t, q = clean_track_info("Coldplay - Yellow | Audio Oficial")
        self.assertEqual(a, "Coldplay")
        self.assertEqual(t, "Yellow")

    def test_split_lyrics_to_pages(self):
        # Short lyrics
        short = "Verse 1\nLine 1\nLine 2\nChorus\nLine 3"
        pages = split_lyrics_to_pages(short, max_chars=100)
        self.assertEqual(len(pages), 1)
        self.assertEqual(pages[0], short)

        # Long lyrics splitting cleanly
        lines = [f"This is lyric line number {i} with some rhythm and melody" for i in range(100)]
        long_lyrics = "\n".join(lines)
        pages = split_lyrics_to_pages(long_lyrics, max_chars=300)
        self.assertGreater(len(pages), 1)
        for p in pages:
            self.assertLessEqual(len(p), 350)
        rejoined = "\n".join(pages)
        self.assertEqual(len(rejoined.splitlines()), 100)

        # Empty lyrics
        self.assertEqual(split_lyrics_to_pages(""), [])

    def test_lyrics_result_dataclass(self):
        res = LyricsResult(
            title="Bohemian Rhapsody",
            artist="Queen",
            lyrics="Is this the real life? Is this just fantasy?",
            synced_lyrics="[00:00.15] Is this the real life?",
            provider="LRCLIB",
            source_url="https://lrclib.net",
            instrumental=False,
        )
        self.assertTrue(res.is_synced)
        d = res.to_dict()
        self.assertEqual(d["title"], "Bohemian Rhapsody")
        self.assertEqual(d["artist"], "Queen")
        self.assertEqual(d["provider"], "LRCLIB")
        self.assertTrue(d["is_synced"])

        inst = LyricsResult(
            title="Time",
            artist="Hans Zimmer",
            lyrics="🎵 Instrumental",
            synced_lyrics=None,
            instrumental=True,
        )
        self.assertFalse(inst.is_synced)

    def test_music_track_with_lyrics(self):
        track = MusicTrack(
            id="test1234",
            title="Bohemian Rhapsody",
            url="https://youtube.com/watch?v=test1234",
            webpage_url="https://youtube.com/watch?v=test1234",
            duration=354,
            thumbnail="https://example.com/thumb.jpg",
            uploader="Queen",
            requester_id=123,
            requester_name="Davito",
            lyrics="Mama, just killed a man...",
            lyrics_synced="[00:55.36] Mama, just killed a man",
            lyrics_provider="LRCLIB",
            lyrics_artist="Queen",
        )
        d = track.to_dict()
        self.assertEqual(d["lyrics"], "Mama, just killed a man...")
        self.assertEqual(d["lyrics_provider"], "LRCLIB")
        self.assertEqual(d["lyrics_artist"], "Queen")

        restored = MusicTrack.from_dict(d)
        self.assertEqual(restored.lyrics, "Mama, just killed a man...")
        self.assertEqual(restored.lyrics_provider, "LRCLIB")

    def test_get_lyrics_query(self):
        async def _run():
            res = await get_lyrics_for_query("Bohemian Rhapsody", artist="Queen")
            if res:
                self.assertIn("Queen", res.artist)
                self.assertIn("Bohemian Rhapsody", res.title)
                self.assertGreater(len(res.lyrics), 50)
                self.assertEqual(res.provider, "LRCLIB")
        asyncio.run(_run())

    def test_fetch_track_lyrics_radio(self):
        async def _run():
            radio_track = MusicTrack(
                id="radio_lofi",
                title="Lofi Radio",
                url="http://stream.example.com",
                webpage_url="http://stream.example.com",
                duration=0,
                thumbnail="",
                uploader="Lofi",
                requester_id=0,
                requester_name="Bot",
                platform="radio",
            )
            res = await fetch_track_lyrics(radio_track)
            self.assertIsNone(res)
            self.assertIsNone(radio_track.lyrics)
        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
