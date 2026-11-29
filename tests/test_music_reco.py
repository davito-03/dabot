"""Recomendador de música compartido (utils/music_reco.py) y arreglos del reproductor.

Sin red: YouTube Music se sustituye por un cliente de mentira con radios preparadas.
"""
import asyncio
import os
import random
from unittest.mock import MagicMock

import pytest

from utils import music_core, music_reco
from utils.music_reco import Played, Recommender, RecoUnavailable, classify, parse_track, same_song


def song(video_id, title, artist, *, kind="ATV", duration=200, rank=0, album="Album", year=2015):
    return music_reco._candidate(
        video_id, title, artist, duration=duration, thumbnail=None, kind=kind,
        album=album, year=year, rank=rank, source="ytmusic",
    )


class FakeYTMusic:
    def __init__(self, radios=None, searches=None, fail=False):
        self.radios = radios or {}
        self.searches = searches or {}
        self.fail = fail
        self.radio_calls = []

    async def radio(self, video_id):
        self.radio_calls.append(video_id)
        if self.fail:
            raise RecoUnavailable("caído")
        return list(self.radios.get(video_id, []))

    async def search_songs(self, query):
        if self.fail:
            raise RecoUnavailable("caído")
        for key, rows in self.searches.items():
            if key in query.casefold():
                return list(rows)
        return []

    async def close(self):
        pass


def engine(radios=None, searches=None, fail=False):
    return Recommender(FakeYTMusic(radios, searches, fail), rng=random.Random(7))


SEED = Played("seedAAAAAAA", "Igual Que Ayer", "RKM & Ken-Y", 233, True)


def radio_of_seed(*rows):
    head = song("seedAAAAAAA", "Igual Que Ayer", "RKM & Ken-Y", rank=0)
    out = [head]
    for index, row in enumerate(rows, start=1):
        row.rank = index
        out.append(row)
    return {"seedAAAAAAA": out}


# ───────────────────────── filtro de títulos ─────────────────────────

@pytest.mark.parametrize("title,duration,channel", [
    ("Quevedo - Columbia", 195, "Quevedo"),
    ("David Guetta - Titanium (Original Mix)", 320, "David Guetta"),
    ("Bizarrap - Bzrp Music Sessions, Vol. 53", 218, "Bizarrap"),
    ("How to Save a Life", 262, "The Fray - Topic"),
    ("Bad News", 240, "Kanye West - Topic"),
])
def test_real_songs_pass(title, duration, channel):
    assert classify(title, duration, channel).ok


@pytest.mark.parametrize("title,duration,channel", [
    ("Reggaeton Mix 2024 | Lo Mas Nuevo", 400, "DJ X"),
    ("Bad Bunny Mix 2024 - Mejores Canciones", None, "DJ Mixes"),
    ("Enganchado Cumbia 420", 380, "Fiestero"),
    ("Top 50 Canciones 2024", 300, "Hits"),
    ("lofi hip hop radio 24/7", None, "Lofi"),
    ("Chase Atlantic - Swim (REACTION!)", 420, "React Channel"),
    ("Tutorial: Cómo mezclar reggaeton", 480, "Beatmaker"),
    ("Sesión completa en vivo", 5400, "Canal"),
])
def test_mixes_and_non_music_fail(title, duration, channel):
    assert not classify(title, duration, channel).ok


def test_official_tracks_get_more_room():
    # Una pista oficial de 12 minutos es una canción; un vídeo cualquiera de 12 minutos, no.
    assert classify("Echoes (Edit)", 720, "Pink Floyd", kind="ATV", artist="Pink Floyd").ok
    assert not classify("Echoes (Edit)", 720, "Pink Floyd").ok
    # Con canal oficial, una palabra «sospechosa» en el título no descarta la canción.
    assert classify("Storytime", 300, "Nightwish - Topic").ok


def test_version_flags():
    assert "remix" in parse_track("Brytiago, Darell - Asesina Remix (Video Oficial)", "BrytiagoTV").flags
    assert "tempo" in parse_track("Tema (slowed + reverb)", "x").flags
    assert "live" in parse_track("Song (Live at Wembley)", "Queen").flags
    assert "live" not in parse_track("Live Forever", "Oasis").flags
    assert not parse_track("Avicii - Wake Me Up (Radio Edit)", "Avicii - Topic").flags


def test_same_song_across_uploads():
    video = parse_track("Rvssian - Privado ft. Nicky Jam, Farruko (Official Video)", "Rvssian")
    studio = parse_track("Privado", "", artist="Rvssian, Nicky Jam & Farruko")
    assert same_song(video, studio)
    # Título al revés («Canción - Artistas») subido por un canal cualquiera.
    flipped = parse_track("La Forma En Que Me Miras - Super Yei x Myke Towers", "Superiority")
    assert same_song(flipped, parse_track("La Forma en Que Me Miras", "", artist="Super Yei & Myke Towers"))
    assert not same_song(parse_track("Stay", "", artist="Rihanna"), parse_track("Stay", "", artist="The Kid LAROI"))


# ───────────────────────── recomendador ─────────────────────────

def test_skips_user_uploads_weird_versions_and_repeats():
    rows = radio_of_seed(
        song("ugc00000001", "Tema - DJ Random Edit", "DJ Random", kind="UGC"),
        song("fast0000001", "Otra (Sped Up)", "Alguien"),
        song("kara0000001", "Hit (Karaoke Version)", "Karaoke Stars"),
        song("live0000001", "Me Matas (En Vivo)", "RKM & Ken-Y"),
        song("same0000001", "Igual Que Ayer", "R.K.M & Ken-Y", duration=234),
        song("cover000001", "Bailando", "Reggaeton Latino"),
        song("long0000001", "Sesión", "DJ Set Man", duration=3600),
        song("good0000001", "Down", "Tito El Bambino"),
        song("good0000002", "Te Quiero", "Nigga"),
    )
    picks = asyncio.run(engine(rows).recommend([SEED], count=5))
    ids = [p.video_id for p in picks]
    assert set(ids) <= {"good0000001", "good0000002", "live0000001"}
    assert ids[:2] and set(ids[:2]) == {"good0000001", "good0000002"}  # el directo, si sale, va el último


def test_no_same_artist_twice_in_a_row():
    rows = radio_of_seed(
        song("rkm00000001", "Me Matas", "RKM & Ken-Y"),
        song("rkm00000002", "Down", "RKM & Ken-Y"),
        song("oth00000001", "Tu Príncipe", "Daddy Yankee"),
    )
    picks = asyncio.run(engine(rows).recommend([SEED], count=1))
    assert picks[0].video_id == "oth00000001"


def test_seeds_are_what_people_asked_for_not_the_last_autoplay_pick():
    rows = radio_of_seed(song("good0000001", "Down", "Tito El Bambino"), song("good0000002", "Te Quiero", "Nigga"),
                         song("good0000003", "Rakata", "Wisin & Yandel"), song("good0000004", "Dile", "Don Omar"),
                         song("good0000005", "Pobre Diabla", "Don Omar II"))
    reco = engine(rows)
    history = [SEED, Played("auto0000001", "Otra Cosa", "Otro Artista", 200, requested=False)]
    asyncio.run(reco.recommend(history, count=1))
    assert reco.client.radio_calls == ["seedAAAAAAA"]


def test_video_seed_is_swapped_for_its_studio_track():
    video = Played("videoAAAAAA", "Tame Impala - The Less I Know The Better (Official Video)", "Tame Impala", 338, True)
    studio = song("studioAAAAA", "The Less I Know The Better", "Tame Impala", duration=217)
    radios = {
        "videoAAAAAA": [song("videoAAAAAA", "The Less I Know The Better (Official Video)", "Tame Impala", kind="OMV", duration=338),
                        song("omv00000001", "Let It Happen (Official Video)", "Tame Impala", kind="OMV", rank=1)],
        "studioAAAAA": [studio, song("atv00000001", "Do I Wanna Know?", "Arctic Monkeys", rank=1)],
    }
    reco = engine(radios, {"tame impala": [studio]})
    picks = asyncio.run(reco.recommend([video], count=1))
    assert picks[0].video_id == "atv00000001"
    # La pista de estudio de lo que ya sonó no se recomienda como si fuera otra canción.
    assert "studioAAAAA" not in [p.video_id for p in asyncio.run(reco.recommend([video], count=5))]


def test_remix_session_keeps_official_remixes():
    remix_seed = Played("seedAAAAAAA", "Asesina (Remix)", "Brytiago", 300, True)
    rows = {"seedAAAAAAA": [song("seedAAAAAAA", "Asesina (Remix)", "Brytiago"),
                            song("rmx00000001", "Te Boté (Remix)", "Nio Garcia", rank=1),
                            song("ugc00000001", "Algo (Remix)", "DJ Casero", kind="UGC", rank=2)]}
    picks = asyncio.run(engine(rows).recommend([remix_seed], count=3))
    assert [p.video_id for p in picks] == ["rmx00000001"]


def test_falls_back_to_youtube_mix_when_ytmusic_is_down():
    async def legacy(video_id):
        return [
            {"id": "mix00000001", "title": "2 Hours Non-Stop Party Mix", "duration": 7200, "uploader": "Mixes"},
            {"id": "rmx00000002", "title": "Artista - Tema (Remix)", "duration": 200, "uploader": "Canal Random"},
            {"id": "ok000000001", "title": "Clean Authentic Song Track", "duration": 210, "uploader": "Real Artist - Topic"},
        ]
    picks = asyncio.run(engine(fail=True).recommend([SEED], count=3, legacy_fetch=legacy))
    assert [p.video_id for p in picks] == ["ok000000001"]


def test_nothing_to_recommend_returns_empty():
    assert asyncio.run(engine(fail=True).recommend([SEED])) == []
    assert asyncio.run(engine().recommend([])) == []


def test_skipped_artist_is_pushed_down():
    rows = radio_of_seed(song("skip0000002", "Otra de Él", "Artista Saltado"), song("good0000001", "Down", "Tito El Bambino"))
    history = [SEED, Played("skip0000001", "Una", "Artista Saltado", 200, requested=False, skipped=True),
               Played("fill0000001", "Relleno", "Relleno", 200, requested=False)]
    picks = asyncio.run(engine(rows).recommend(history, count=1))
    assert picks[0].video_id == "good0000001"


# ───────────────────────── enlaces ─────────────────────────

@pytest.mark.parametrize("url,expected", [
    ("http://127.0.0.1:8090/api/status", False),
    ("http://localhost/x", False),
    ("http://10.0.0.5/a.mp3", False),
    ("http://192.168.1.1/", False),
    ("http://[::1]/", False),
    ("http://169.254.169.254/latest/meta-data", False),
    ("file:///etc/passwd", False),
    ("https://8.8.8.8/a.mp3", True),
])
def test_internal_urls_are_refused(url, expected):
    assert asyncio.run(music_reco.is_public_http_url(url)) is expected


# ───────────────────────── cookies y motor JS ─────────────────────────

def test_cookie_copy_is_refreshed_when_it_degrades(tmp_path, monkeypatch):
    source = tmp_path / "cookies.txt"
    work = tmp_path / "work.txt"
    source.write_text("# Netscape\n" + "x\t" * 2000)
    monkeypatch.setattr(music_core, "_COOKIE_SOURCES", [str(source)])
    monkeypatch.setattr(music_core, "_COOKIE_WORK_COPY", str(work))
    monkeypatch.setattr(music_core, "_cookie_source_seen", None)
    assert music_core.get_cookie_file() == str(work)
    assert work.stat().st_size == source.stat().st_size
    # yt-dlp guardó un fichero casi vacío porque YouTube cerró la sesión.
    work.write_text("# Netscape\n")
    assert music_core.get_cookie_file() == str(work)
    assert work.stat().st_size == source.stat().st_size
    # El administrador sube cookies nuevas.
    source.write_text("# Netscape\n" + "y\t" * 2100)
    os.utime(source, (source.stat().st_atime, source.stat().st_mtime + 5))
    music_core.get_cookie_file()
    assert "y\t" in work.read_text()


def test_node_is_preferred_over_quickjs(monkeypatch):
    monkeypatch.setattr(music_core.shutil, "which", lambda name: f"/usr/local/bin/{name}")
    assert music_core.get_js_runtime() == "node:/usr/local/bin/node"


# ───────────────────────── salto fantasma ─────────────────────────

def test_stale_playback_end_is_ignored():
    """Al hacer seek o replay, el final de la reproducción anterior no debe saltar de canción."""
    from cogs.music import GuildPlayer

    cog = MagicMock()
    player = GuildPlayer(cog, MagicMock())
    scheduled = []
    player.on_track_end = lambda token=None: scheduled.append(token)
    import cogs.music as music_module

    real = music_module.asyncio.run_coroutine_threadsafe
    music_module.asyncio.run_coroutine_threadsafe = lambda coro, loop: scheduled.append("scheduled")
    try:
        player._play_token = 5
        player._after_playback(None, 4)      # aviso de la reproducción sustituida
        assert scheduled == []
        player._after_playback(None, 5)      # la actual sí cuenta
        assert "scheduled" in scheduled
    finally:
        music_module.asyncio.run_coroutine_threadsafe = real


def test_engine_picks_are_not_rejected_by_the_title_filter():
    track = music_core.MusicTrack(id="x" * 11, title="Good News", url="u", webpage_url="u", duration=700,
                                  thumbnail="", uploader="Huey Lewis & The News", requester_id=0,
                                  requester_name="📻 Autoplay", vetted=True)
    assert music_core.autoplay_ok(track)
    track.vetted = False
    assert not music_core.autoplay_ok(track)


# ───────────────────────── enlaces de Spotify y Apple Music ─────────────────────────

SPOTIFY_EMBED = (
    '<html><script id="__NEXT_DATA__" type="application/json">'
    '{"props":{"pageProps":{"state":{"data":{"entity":{"type":"album","name":"Un Verano Sin Ti",'
    '"subtitle":"Bad Bunny","coverArt":{"sources":[{"url":"https://img/s.jpg","width":64},{"url":"https://img/l.jpg","width":640}]},'
    '"trackList":[{"uri":"spotify:track:aaa","title":"Moscow Mule","subtitle":"Bad Bunny","duration":245939},'
    '{"uri":"spotify:track:bbb","title":"Me Porto Bonito","subtitle":"Bad Bunny,\\u00a0Chencho Corleone","duration":178567}]}}}}}}'
    "</script></html>"
)
APPLE_PAGE = (
    '<script id=schema:music-album type="application/ld+json">'
    '{"@type":"MusicAlbum","name":"Un Verano Sin Ti","byArtist":[{"@type":"MusicGroup","name":"Bad Bunny"}],'
    '"tracks":[{"@type":"MusicRecording","name":"Moscow Mule","duration":"PT4M5S","url":"https://music.apple.com/es/song/x/1"},'
    '{"@type":"MusicRecording","name":"Después de la Playa","duration":"PT3M50S"}]}'
    "</script>"
)


def test_spotify_album_page_gives_every_song():
    songs = music_reco.parse_spotify_embed(SPOTIFY_EMBED)
    assert [(s.title, s.artist, s.duration) for s in songs] == [
        ("Moscow Mule", "Bad Bunny", 245),
        ("Me Porto Bonito", "Bad Bunny, Chencho Corleone", 178),
    ]
    assert songs[0].thumbnail == "https://img/l.jpg"
    assert songs[0].url == "https://open.spotify.com/track/aaa"
    assert music_reco.parse_spotify_embed("<html>nada</html>") == []


def test_apple_music_album_page_gives_every_song():
    songs = music_reco.parse_apple_music(APPLE_PAGE)
    assert [(s.title, s.artist, s.duration) for s in songs] == [
        ("Moscow Mule", "Bad Bunny", 245),
        ("Después de la Playa", "Bad Bunny", 230),
    ]


def test_other_links_are_not_catalog_links():
    assert asyncio.run(music_reco.fetch_link_songs("https://www.youtube.com/watch?v=kJQP7kiw5Fk")) is None
    assert asyncio.run(music_reco.fetch_link_songs("bad bunny monaco")) is None
    # Un podcast de Spotify es un enlace de Spotify, pero no tiene canciones.
    assert asyncio.run(music_reco.fetch_link_songs("https://open.spotify.com/episode/4rOoJ6Egrf8K2IrywzwOMk")) == []


def test_find_song_wants_the_same_version():
    studio = song("studio00001", "Bohemian Rhapsody", "Queen", duration=355)
    live = song("live0000001", "Bohemian Rhapsody (Live Aid)", "Queen", duration=148)
    other = song("other000001", "Bohemian Rhapsody", "Panic! At The Disco", duration=356)
    reco = engine(searches={"queen": [live, other, studio]})
    assert asyncio.run(reco.find_song("Bohemian Rhapsody", "Queen", 354)).video_id == "studio00001"
    assert asyncio.run(reco.find_song("Bohemian Rhapsody - Live Aid", "Queen")).video_id == "live0000001"
    assert asyncio.run(reco.find_song("Otra Cosa Distinta", "Queen")) is None


def test_spotify_playlist_becomes_tracks_in_order(monkeypatch):
    songs = [music_reco.LinkSong("Moscow Mule", "Bad Bunny", 245, "https://img/c.jpg"),
             music_reco.LinkSong("No Existe En Ningún Sitio", "Nadie", 200),
             music_reco.LinkSong("Me Porto Bonito", "Bad Bunny, Chencho Corleone", 178)]

    async def fake_links(url, limit=100):
        return songs if "spotify" in url else None

    reco = engine(searches={
        "moscow mule": [song("ytMOSCOW001", "Moscow Mule", "Bad Bunny", duration=246)],
        "me porto bonito": [song("ytBONITO001", "Me Porto Bonito", "Bad Bunny & Chencho Corleone", duration=179)],
    })
    monkeypatch.setattr(music_reco, "fetch_link_songs", fake_links)
    monkeypatch.setattr(music_reco, "get_engine", lambda: reco)

    async def no_youtube(query, req_id, req_name):
        return None

    monkeypatch.setattr(music_core, "_flat_search_track", no_youtube)
    user = MagicMock(); user.id = 42; user.display_name = "Tester"
    tracks, err = asyncio.run(music_core.extract_track_info("https://open.spotify.com/playlist/abc", user))
    assert err is None
    assert [t.id for t in tracks] == ["ytMOSCOW001", "ytBONITO001"]   # la que no existe se omite
    assert tracks[0].title == "Moscow Mule" and tracks[0].uploader == "Bad Bunny"
    assert tracks[0].requester_id == 42 and tracks[0].duration == 246


# ───────────────────────── un reproductor por bot en la web ─────────────────────────

def bot_row(bot_id, voice, listeners, *, age=1, track='{"title": "x"}'):
    import time as _t
    return {"bot_id": bot_id, "voice_channel_id": voice, "listeners": __import__("json").dumps(listeners),
            "current_track": track, "updated_at": _t.time() - age}


def test_user_sees_only_the_bot_in_their_voice_channel():
    rows = [bot_row("dabot", 111, ["1", "2"]), bot_row("dj1", 222, ["3"]), bot_row("dj2", 333, [])]
    assert music_reco.pick_bot_state(rows, 3)["row"]["bot_id"] == "dj1"
    assert music_reco.pick_bot_state(rows, "1")["row"]["bot_id"] == "dabot"
    picked = music_reco.pick_bot_state(rows, 3)
    assert picked["in_channel"] is True and picked["active_bots"] == 3


def test_user_outside_every_channel_sees_nothing_when_several_bots_play():
    rows = [bot_row("dabot", 111, ["1"]), bot_row("dj1", 222, ["3"])]
    picked = music_reco.pick_bot_state(rows, 99)
    assert picked["row"] is None and picked["active_bots"] == 2


def test_single_active_bot_is_shown_to_everyone():
    rows = [bot_row("dj1", 222, ["3"]), bot_row("dabot", None, []), bot_row("dj2", 333, ["4"], age=300)]
    picked = music_reco.pick_bot_state(rows, 99)
    assert picked["row"]["bot_id"] == "dj1" and picked["in_channel"] is False
    assert music_reco.pick_bot_state([], 99) == {"row": None, "in_channel": False, "active_bots": 0}
