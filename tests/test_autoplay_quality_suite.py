import unittest
from unittest.mock import MagicMock, AsyncMock, patch
import json
import sys
import os

# Ensure import paths
# Al final de la ruta: /opt/dabot-dj tiene su propio main.py y, puesto delante, lo cogían
# los demás tests que hacen «from main import …».
if "/opt/dabot-dj" not in sys.path:
    sys.path.append("/opt/dabot-dj")

from utils.music_core import is_valid_music_track as main_is_valid_track

try:
    from musicbot.resolver import is_valid_music_track as dj_is_valid_track, _pick_related, Requester, Track  # noqa: E402
except ImportError:
    dj_is_valid_track = None
    _pick_related = None
    Requester = None
    Track = None


@unittest.skipIf(dj_is_valid_track is None, "requiere el código de los workers DJ (/opt/dabot-dj)")
class TestAutoplayQualitySuite(unittest.TestCase):
    """
    Test suite verifying that Autoplay strictly recommends authentic individual songs,
    and firmly rejects mixes, compilations, podcasts, reviews, and non-music videos.
    """

    def test_valid_music_tracks_accepted(self):
        """Standard authentic music singles and official audios must pass."""
        valid_samples = [
            ("Chase Atlantic - Swim", 230, "Chase Atlantic - Topic"),
            ("The Weeknd - Blinding Lights (Official Audio)", 200, "TheWeekndVEVO"),
            ("Dua Lipa - Levitating (feat. DaBaby)", 203, "Dua Lipa"),
            ("Quevedo - Columbia", 195, "Quevedo"),
            ("Bad Bunny - Tití Me Preguntó", 243, "Bad Bunny"),
            ("Bizarrap - Bzrp Music Sessions, Vol. 53", 218, "Bizarrap"),
            ("Coldplay - Viva La Vida", 242, "Coldplay"),
            ("Avicii - Wake Me Up (Radio Edit)", 247, "Avicii - Topic"),
            ("David Guetta - Titanium (Original Mix)", 320, "David Guetta"),
            ("Tiësto - The Business (Extended Mix)", 230, "Tiësto"),
        ]

        for title, dur, artist in valid_samples:
            self.assertTrue(
                main_is_valid_track(title, dur, artist),
                f"Main bot should accept valid track: {title}"
            )
            self.assertTrue(
                dj_is_valid_track(title, dur, artist),
                f"DJ bot should accept valid track: {title}"
            )

    def test_mixes_and_compilations_rejected(self):
        """Long mixes, DJ sets, compilations, and full albums must be rejected."""
        mix_samples = [
            ("Top 50 Canciones 2024 Mix", 3600, "DJ Latin Hits"),
            ("Best Reggaeton DJ Mix 2024", 2400, "Reggaeton Mixes"),
            ("Deep House Relaxing Chill Mix", 4800, "Chill Lounge"),
            ("Chase Atlantic - Full Album (Discography)", 3200, "Album Drops"),
            ("The Best of Coldplay - Greatest Hits Full Album", 4500, "Greatest Hits"),
            ("1 Hour Loop - Lo-Fi Beats to Study", 3600, "Lofi Chill"),
            ("Disco Completo - Bad Bunny Un Verano Sin Ti", 3800, "Full Albums"),
            ("Techno Gym Workout Mix 2024", 2700, "Fitness Beats"),
            ("Summer Party Mix - Mashup 2023", 1800, "Party Music"),
            ("2 Horas de Música Relajante", 7200, "Relax Time"),
            ("Megamix 90s Dance Hits", 1500, "Retro Zone"),
            ("Continuous DJ Mix Club Session", 3600, "Club Mix"),
        ]

        for title, dur, artist in mix_samples:
            self.assertFalse(
                main_is_valid_track(title, dur, artist),
                f"Main bot should reject mix/compilation: {title}"
            )
            self.assertFalse(
                dj_is_valid_track(title, dur, artist),
                f"DJ bot should reject mix/compilation: {title}"
            )

    def test_non_music_videos_rejected(self):
        """Podcasts, reviews, reactions, gameplays, tutorials, vlogs must be rejected."""
        non_music_samples = [
            ("Chase Atlantic - Swim (REACTION!)", 420, "React Channel"),
            ("The Wild Project #210 con Invitado Especial", 12000, "The Wild Project Podcast"),
            ("Analizando el nuevo disco de Rosalía | Review", 540, "Crítica Musical"),
            ("Entrevista Exclusiva con Quevedo", 900, "Urbano TV"),
            ("Minecraft Gameplay Parte 1 - Supervivencia", 1200, "Gamer Boy"),
            ("Tutorial: Cómo mezclar reggaeton en FL Studio", 480, "Beatmaker Tips"),
            ("Tier List de todas las canciones de The Weeknd", 600, "Music Rankings"),
            ("Detrás de cámaras del videoclip oficial", 350, "Behind The Scenes"),
            ("Unboxing iPhone 16 Pro Max en Español", 400, "Tech Reviews"),
            ("Avance Oficial - Película 2025 Trailer", 150, "Movie Trailers"),
            ("TikTok Compilation 2024 Graciosos", 500, "Viral Clips"),
        ]

        for title, dur, artist in non_music_samples:
            self.assertFalse(
                main_is_valid_track(title, dur, artist),
                f"Main bot should reject non-music video: {title}"
            )
            self.assertFalse(
                dj_is_valid_track(title, dur, artist),
                f"DJ bot should reject non-music video: {title}"
            )

    def test_duration_boundaries(self):
        """Tracks under 50s (memes/snippets) or over 600s (long sets) must be rejected."""
        # Under 50 seconds (meme/snippet/sound effect)
        self.assertFalse(main_is_valid_track("Short Audio Meme", 30, "Meme Guy"))
        self.assertFalse(dj_is_valid_track("Short Audio Meme", 30, "Meme Guy"))

        # Between 50s and 600s (valid song length)
        self.assertTrue(main_is_valid_track("Valid Song Track", 180, "Pop Artist"))
        self.assertTrue(dj_is_valid_track("Valid Song Track", 180, "Pop Artist"))

        # Over 600 seconds (10+ min compilation or set)
        self.assertFalse(main_is_valid_track("Very Long Music Video Track", 650, "Some Channel"))
        self.assertFalse(dj_is_valid_track("Very Long Music Video Track", 650, "Some Channel"))

    def test_channel_uploader_blacklist(self):
        """Videos uploaded by podcast, gaming, or react channels must be rejected."""
        self.assertFalse(main_is_valid_track("Normal Looking Song Title", 210, "Podcast Daily"))
        self.assertFalse(dj_is_valid_track("Normal Looking Song Title", 210, "Best Gaming Clips"))
        self.assertFalse(main_is_valid_track("Normal Looking Song Title", 210, "Music Reactions Hub"))
        self.assertFalse(dj_is_valid_track("Normal Looking Song Title", 210, "FL Studio Tutorials"))

    def test_dj_pick_related_filters_non_music(self):
        """_pick_related in resolver.py must skip mixes and return only valid tracks."""
        mock_info = {
            "entries": [
                {
                    "id": "vid1",
                    "title": "2 Hours Non-Stop Party Mix 2024",
                    "duration": 7200,
                    "uploader": "Mix Channel",
                },
                {
                    "id": "vid2",
                    "title": "Reaction to New Single (MUST WATCH)",
                    "duration": 350,
                    "uploader": "Reactor",
                },
                {
                    "id": "vid3",
                    "title": "Clean Authentic Song Track",
                    "duration": 210,
                    "uploader": "Real Artist - Topic",
                },
            ]
        }

        picked = _pick_related(mock_info, exclude=set())
        self.assertIsNotNone(picked)
        self.assertEqual(picked["id"], "vid3")
        self.assertEqual(picked["title"], "Clean Authentic Song Track")


if __name__ == "__main__":
    unittest.main()
