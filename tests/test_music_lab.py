"""La música de Dabot de principio a fin: el reproductor real contra un Discord de mentira, sin red."""

from __future__ import annotations

import asyncio
import itertools
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, create_autospec, patch

import discord
from discord.ext import commands

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if not discord.opus.is_loaded():
    try:
        discord.opus.load_opus("libopus.so.0")
    except OSError:
        pass

_missing = ""
if shutil.which("ffmpeg") is None or not discord.opus.is_loaded():
    _missing = "falta ffmpeg o libopus"
else:
    try:
        from tests import voice_lab as vl
    except ImportError as exc:
        _missing = str(exc)

from cogs import music as music_cog
from utils import audio_pipeline as ap
from utils import music_core
from utils import voice_engine as ve
from utils.music import player as music_player
from utils.music_core import MusicTrack

_tones: dict[tuple[float, int], bytes] = {}


def tone(seconds: float, hz: int) -> bytes:
    if (seconds, hz) not in _tones:
        _tones[(seconds, hz)] = subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={hz}:duration={seconds}:sample_rate=48000",
             "-ac", "2", "-c:a", "libopus", "-b:a", "96k", "-f", "webm", "pipe:1"],
            capture_output=True, check=True,
        ).stdout
    return _tones[(seconds, hz)]


class FakeDB:
    """Lo justo de la base de datos: premium, cuota de autoplay y lo último que se guardó."""

    def __init__(self) -> None:
        self.premium = True
        self.autoplay_used = 0
        self.rows: list[tuple] = []
        self.saved: dict[str, tuple] = {}

    async def is_guild_premium(self, guild, bot) -> bool:
        return self.premium

    async def fetch(self, sql, *args):
        return (self.autoplay_used,) if "music_autoplay_usage" in sql else None

    async def fetch_all(self, sql, *args):
        return self.rows

    async def execute_returning(self, sql, *args):
        return (1,)

    async def execute(self, sql, *args):
        if "music_autoplay_usage" in sql:
            self.autoplay_used += 1
        if "INTO music_player_state" in sql:
            self.saved["player"] = args
        return None


@unittest.skipIf(bool(_missing), f"sin laboratorio de voz: {_missing}")
class DabotCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.patches = [
            patch.object(music_core, "CACHE_DIR", str(self.dir)),
            patch.object(music_core, "_audio_cache", None),
            patch.object(music_core, "_info_store", ap.InfoStore(self.dir / "info")),
            patch.object(music_player, "fetch_track_lyrics", AsyncMock(return_value=None)),
            patch.object(music_player, "fetch_autoplay_candidates", AsyncMock(return_value=[])),
            patch.object(music_cog, "warm_up", AsyncMock()),
            # Nada de red: la ficha siempre está «lista».
            patch.object(music_player, "prepare_track", AsyncMock(return_value=None)),
        ]
        for item in self.patches:
            item.start()
        self.lab = await vl.VoiceLab().start()
        self.bot = await vl.LabBot(self.lab).boot()
        self.bot.db = self.db = FakeDB()
        self.cog = music_cog.Music(self.bot)
        await self.bot.add_cog(self.cog)
        self.player = self.cog.get_player(self.bot.guild)
        self.player.text_channel = self.bot.guild.get_channel(vl.TEXT_ID)
        self.player.autoplay = False

    async def asyncTearDown(self) -> None:
        await self.player.stop()
        await self.bot.shutdown()
        await self.lab.stop()
        for item in self.patches:
            item.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def track(self, name: str, seconds: float = 3.0, hz: int = 440, **kw) -> MusicTrack:
        video_id = f"{name:_<11}"[:11]
        (self.dir / f"{video_id}.webm").write_bytes(tone(seconds, hz))
        page = f"https://www.youtube.com/watch?v={video_id}"
        return MusicTrack(
            id=video_id, title=name, url=page, webpage_url=page, duration=int(seconds), thumbnail="",
            uploader="Prueba", requester_id=kw.pop("requester_id", 1), requester_name="yo", **kw,
        )

    def interaction(self, user_id: int = vl.HUMAN_ID):
        """Un comando de barra. Rechaza los parámetros que Discord no admite, como el de verdad."""
        inter = MagicMock(spec=discord.Interaction)
        inter.user, inter.guild = self.bot.guild.get_member(user_id), self.bot.guild
        inter.channel = self.bot.guild.get_channel(vl.TEXT_ID)
        inter.response = create_autospec(discord.InteractionResponse, instance=True)
        inter.followup = create_autospec(discord.Webhook, instance=True)
        return inter

    def context(self, user_id: int = vl.HUMAN_ID):
        """Un comando con prefijo, igual de estricto."""
        ctx = create_autospec(commands.Context, instance=True)
        ctx.guild, ctx.author = self.bot.guild, self.bot.guild.get_member(user_id)
        ctx.channel = self.bot.guild.get_channel(vl.TEXT_ID)
        return ctx

    async def start(self, track: MusicTrack, *queue: MusicTrack):
        listener = await self.bot.human_joins()
        self.assertTrue(await self.player.connect_voice(self.bot.voice_channel()), self.player.last_error)
        self.player.queue = list(queue)
        self.assertTrue(await self.player.play_track(track))
        self.assertTrue(await vl.wait_for(lambda: any(h.rms > 300 for h in listener.heard), 5), "no se oye nada")
        return listener

    @property
    def client(self) -> discord.VoiceClient:
        return self.bot.guild.voice_client  # type: ignore[return-value]

    @property
    def texts(self) -> list[str]:
        return self.bot.rest.texts

    async def hears(self, listener, seconds: float = 0.8, minimum: float = 0.6, msg: str = "") -> None:
        mark = time.perf_counter()
        await asyncio.sleep(seconds)
        result = vl.report(listener, since=mark)
        self.assertGreaterEqual(result.audible_seconds, minimum, f"{msg} {result}")
        self.assertEqual(result.broken, 0, f"{msg} {result}")


class TestReproduccion(DabotCase):
    async def test_suena_y_la_posicion_es_la_real(self) -> None:
        human = await self.start(self.track("uno", 20))
        await asyncio.sleep(1.5)
        self.assertAlmostEqual(self.player.position, vl.report(human).audible_seconds, delta=0.25)
        self.assertEqual(vl.report(human).broken, 0)
        self.assertEqual({h.toc >= 16 for h in human.heard if h.ok and not h.silence}, {True}, "codifica como voz")

    async def test_no_escucha_a_la_gente(self) -> None:
        await self.start(self.track("uno", 20))
        self.assertTrue(self.client.guild.me.voice.self_deaf)

    async def test_encadena_sin_hueco(self) -> None:
        one, two = self.track("uno", 4, 440), self.track("dos", 4, 660)
        human = await self.start(one, two)
        self.assertTrue(await vl.wait_for(lambda: self.player.current is two, 8))
        await asyncio.sleep(1.0)
        result = vl.report(human)
        self.assertLess(result.longest_gap, 0.08, str(result))
        self.assertEqual(self.player.queue, [])
        self.assertEqual([t.title for t in self.player.previous_tracks], ["uno"])
        self.assertLess(self.player.position, 2.0)

    async def test_saltar_es_inmediato(self) -> None:
        one, two = self.track("uno", 60, 440), self.track("dos", 60, 660)
        human = await self.start(one, two)
        self.assertTrue(await vl.wait_for(lambda: self.player._primed is two and self.player._bridge.next_ready(), 6))
        mark = time.perf_counter()
        self.player.skip()
        self.assertTrue(await vl.wait_for(lambda: self.player.current is two, 2))
        self.assertLess(time.perf_counter() - mark, 0.3)
        await asyncio.sleep(0.5)
        self.assertLess(vl.report(human, since=mark).longest_gap, 0.1)

    async def test_saltar_sin_nada_preparado(self) -> None:
        human = await self.start(self.track("uno", 60, 440))
        two = self.track("dos", 60, 660)
        self.player.queue.append(two)
        self.player.skip()
        self.assertTrue(await vl.wait_for(lambda: self.player.current is two, 4))
        await asyncio.sleep(0.4)
        await self.hears(human)

    async def test_saltar_con_bucle_de_cancion_pasa_a_la_siguiente(self) -> None:
        one, two = self.track("uno", 60, 440), self.track("dos", 60, 660)
        await self.start(one, two)
        self.player.loop_mode = "song"
        await asyncio.sleep(0.8)
        self.player.skip()
        self.assertTrue(await vl.wait_for(lambda: self.player.current is two, 4), "repetía la misma canción")

    async def test_bucle_de_cancion_y_de_cola(self) -> None:
        one, two = self.track("uno", 2, 440), self.track("dos", 2, 660)
        await self.start(one, two)
        self.player.loop_mode = "song"
        await asyncio.sleep(2.8)
        self.assertIs(self.player.current, one)
        self.player.loop_mode = "queue"
        self.assertTrue(await vl.wait_for(lambda: self.player.current is two, 5))
        self.assertTrue(await vl.wait_for(lambda: self.player.current is one, 5))

    async def test_pausa_ir_a_un_punto_y_filtro(self) -> None:
        human = await self.start(self.track("uno", 60))
        self.player.pause()
        await asyncio.sleep(0.1)
        frozen = self.player.position
        await asyncio.sleep(0.5)
        self.assertAlmostEqual(self.player.position, frozen, delta=0.05)
        self.player.resume()
        await self.hears(human)
        await self.player.seek(30)
        await asyncio.sleep(0.4)
        self.assertAlmostEqual(self.player.position, 30.3, delta=0.5)
        self.player.audio_filter = "nightcore"
        await self.player.seek(10)
        mark = time.perf_counter()
        await asyncio.sleep(1.0)
        self.assertAlmostEqual(self.player.position - 10, (time.perf_counter() - mark) * 1.25, delta=0.4)

    async def test_anterior(self) -> None:
        one, two = self.track("uno", 60, 440), self.track("dos", 60, 660)
        await self.start(one, two)
        self.player.skip()
        self.assertTrue(await vl.wait_for(lambda: self.player.current is two, 4))
        ctx = MagicMock(guild=self.bot.guild, send=AsyncMock())
        await self.cog.prefix_previous.callback(self.cog, ctx)
        self.assertEqual(self.player.current.title, "uno")
        self.assertEqual([t.title for t in self.player.queue], ["dos"])

    async def test_se_acaba_la_cola(self) -> None:
        await self.start(self.track("uno", 2))
        self.assertTrue(await vl.wait_for(lambda: self.player.current is None, 6))
        await asyncio.sleep(0.2)
        self.assertTrue(any("Cola finalizada" in text for text in self.texts))
        self.assertIsNotNone(self.player._disconnect_task)

    async def test_parar(self) -> None:
        await self.start(self.track("uno", 60), self.track("dos", 60))
        await self.player.stop()
        self.assertTrue(await vl.wait_for(lambda: self.client is None, 3))
        self.assertIsNone(self.player.current)
        self.assertEqual(self.player.queue, [])
        await asyncio.sleep(1.0)
        self.assertIsNone(self.client, "no debe volver a entrar solo")


class TestAutoplay(DabotCase):
    async def test_sigue_con_una_parecida_sin_hueco(self) -> None:
        extra = self.track("parecida", 30, 660, requester_id=0, vetted=True)
        music_player.fetch_autoplay_candidates.return_value = [extra]
        self.player.autoplay = True
        self.db.premium = False
        human = await self.start(self.track("uno", 4, 440))
        self.assertTrue(await vl.wait_for(lambda: self.player.current is extra, 8))
        await asyncio.sleep(0.6)
        self.assertLess(vl.report(human).longest_gap, 0.08)
        self.assertEqual(self.db.autoplay_used, 1)

    async def test_respeta_el_limite_gratuito(self) -> None:
        music_player.fetch_autoplay_candidates.return_value = [self.track("parecida", 30, 660, requester_id=0, vetted=True)]
        self.player.autoplay = True
        self.db.premium, self.db.autoplay_used = False, 20
        await self.start(self.track("uno", 2, 440))
        self.assertTrue(await vl.wait_for(lambda: self.player.current is None, 6))
        self.assertEqual(self.db.autoplay_used, 20)
        self.assertTrue(any("Límite de Autoplay" in t for t in self.texts))

    async def test_si_no_hay_ninguna_no_gasta_cuota(self) -> None:
        self.player.autoplay = True
        self.db.premium = False
        await self.start(self.track("uno", 2, 440))
        self.assertTrue(await vl.wait_for(lambda: self.player.current is None, 6))
        self.assertEqual(self.db.autoplay_used, 0)


class TestCanalesDificiles(DabotCase):
    async def test_un_corte_no_borra_la_cola(self) -> None:
        """Antes, cualquier corte vaciaba la cola y dejaba el estado roto."""
        human = await self.start(self.track("uno", 60), self.track("dos", 60, 660))
        await asyncio.sleep(0.5)
        before, bridge = self.player.position, self.player._bridge
        await self.lab.drop_ws(4006)
        count = self.lab.ws_count
        self.assertTrue(await vl.wait_for(lambda: self.lab.ws_count > count and self.client and self.client.is_connected(), 8))
        self.assertTrue(await vl.wait_for(lambda: ve.why_unheard(self.client) is None, 5))
        await self.hears(human)
        self.assertEqual([t.title for t in self.player.queue], ["dos"])
        self.assertEqual(self.player.current.title, "uno")
        self.assertIs(self.player._bridge, bridge)
        self.assertIs(self.player.voice_client, self.client)
        self.assertLess(self.player.position, before + 4)

    async def test_corte_4015_se_retoma(self) -> None:
        human = await self.start(self.track("uno", 60))
        await self.lab.drop_ws(4015)
        self.assertTrue(await vl.wait_for(lambda: self.lab.resumed >= 1, 5))
        await self.hears(human)

    async def test_si_lo_echa_un_moderador_para(self) -> None:
        await self.start(self.track("uno", 60), self.track("dos", 60))
        self.bot.rest.audit_entries = [vl.disconnect_entry()]
        self.bot.gateway.kick_bot()
        await self.lab.drop_ws(4014)
        self.assertTrue(await vl.wait_for(lambda: self.player.current is None and self.client is None, 5))
        await asyncio.sleep(2.5)
        self.assertIsNone(self.client)
        self.assertEqual(self.player.queue, [])

    async def test_si_lo_sacan_sin_motivo_vuelve_una_vez(self) -> None:
        human = await self.start(self.track("uno", 60), self.track("dos", 60))
        await asyncio.sleep(0.8)
        first = self.client
        self.bot.gateway.kick_bot()
        await self.lab.drop_ws(4014)
        self.assertTrue(await vl.wait_for(lambda: self.client not in (None, first) and self.client.is_playing(), 10))
        self.assertTrue(await vl.wait_for(lambda: ve.why_unheard(self.client) is None, 5))
        await self.hears(human)
        self.assertGreater(self.player.position, 0.6)
        self.assertEqual([t.title for t in self.player.queue], ["dos"])
        self.bot.gateway.kick_bot()
        await self.lab.drop_ws(4014)
        self.assertTrue(await vl.wait_for(lambda: self.player.current is None and self.client is None, 6))

    async def test_silenciado_avisa_y_espera(self) -> None:
        self.cog.watch.MUTE_ALERT_AFTER = 0.2
        self.cog.watch.interval = 0.1
        self.cog.watch.stop()
        self.cog.watch.start()
        human = await self.start(self.track("uno", 60))
        payload = self.bot.gateway.voice_payload(vl.BOT_ID, vl.VOICE_ID)
        self.bot._connection.parse_voice_state_update({**payload, "mute": True})
        self.assertTrue(await vl.wait_for(lambda: any("silenciado" in t for t in self.texts), 4))
        frozen = self.player.position
        await asyncio.sleep(0.7)
        self.assertAlmostEqual(self.player.position, frozen, delta=0.06)
        saved = self.db.saved["player"]
        self.assertEqual((saved[3], saved[4]), (0, 1), "en la web tiene que salir parada, no avanzando")
        self.assertIn("silenciado", json.loads(saved[5])["notice"])
        self.bot._connection.parse_voice_state_update({**payload, "mute": False})
        await self.hears(human)

    async def test_se_queda_solo_espera_y_luego_se_va(self) -> None:
        await self.start(self.track("uno", 60), self.track("dos", 60))
        with patch.object(music_player, "EMPTY_SECONDS", 1.2):
            await self.bot.human_leaves()
            self.assertTrue(await vl.wait_for(lambda: self.player.unheard_reason() == ve.ALONE, 3))
            frozen = self.player.position
            await asyncio.sleep(0.5)
            self.assertAlmostEqual(self.player.position, frozen, delta=0.06)
            self.assertTrue(await vl.wait_for(lambda: self.client is None, 4), "sonaba para siempre en un canal vacío")
        self.assertTrue(any("vacío" in t for t in self.texts))

    async def test_24_7_no_se_va(self) -> None:
        self.player.is_247 = True
        await self.start(self.track("uno", 60))
        with patch.object(music_player, "EMPTY_SECONDS", 0.3):
            await self.bot.human_leaves()
            await asyncio.sleep(1.2)
        self.assertIsNotNone(self.client)
        back = await self.bot.human_joins()
        self.assertTrue(await vl.wait_for(lambda: self.player.unheard_reason() is None, 4))
        await self.hears(back)

    async def test_sin_permiso_lo_dice_antes_de_entrar(self) -> None:
        channel = MagicMock()
        channel.permissions_for.return_value = MagicMock(connect=True, view_channel=True, speak=False, move_members=False)
        self.assertFalse(await self.player.connect_voice(channel))
        self.assertIn("hablar", self.player.last_error)

    async def test_conexion_muerta_no_impide_volver(self) -> None:
        await self.start(self.track("uno", 60))
        dead = self.client
        dead._connection._runner.cancel()
        await dead._connection.soft_disconnect(with_state=discord.voice_state.ConnectionFlowState.disconnected)
        self.assertFalse(dead.is_connected())
        self.assertTrue(await self.player.connect_voice(self.bot.voice_channel()), self.player.last_error)
        self.assertIsNot(self.client, dead)


class TestCancionesRotas(DabotCase):
    async def test_si_no_se_puede_bajar_lo_dice_y_sigue(self) -> None:
        good = self.track("buena", 60, 660)

        async def prepare(track, timeout=25.0):
            return None if track.title == "buena" else "el vídeo no está disponible"

        with patch.object(music_player, "prepare_track", prepare):
            human = await self.bot.human_joins()
            await self.player.connect_voice(self.bot.voice_channel())
            self.player.queue = [good]
            self.assertFalse(await self.player.play_track(self.track("mala", 60)))
            self.assertIs(self.player.current, good)
            self.assertTrue(any("Salto **mala**: el vídeo no está disponible" in t for t in self.texts), self.texts)
            await asyncio.sleep(0.4)
            await self.hears(human)

    async def test_si_todo_falla_para_y_no_se_queda_en_bucle(self) -> None:
        with patch.object(music_player, "prepare_track", AsyncMock(return_value="no hay manera")):
            await self.bot.human_joins()
            await self.player.connect_voice(self.bot.voice_channel())
            self.player.queue = [self.track(f"mala{i}", 60) for i in range(8)]
            await self.player.play_track(self.track("mala", 60))
        self.assertIsNone(self.player.current)
        self.assertEqual(len([t for t in self.texts if "mala" in t and "⚠️" in t]), music_player.MAX_FAILS)
        self.assertTrue(any("paro aquí" in t for t in self.texts))

    async def test_si_se_corta_sigue_por_el_mismo_segundo(self) -> None:
        real, opened = music_player.open_source, []

        class Broken(ap.PcmSource):
            def __init__(self, inner, frames):
                super().__init__()
                self.inner, self.left = inner, frames

            def try_read(self):
                if self.left <= 0:
                    self._current_error = RuntimeError("YouTube cortó")
                    return b""
                data = self.inner.try_read()
                if data:
                    self.left -= 1
                return data

            def ready(self):
                return self.inner.ready()

            def cleanup(self):
                self.inner.cleanup()

        def flaky(track, **kw):
            opened.append((track.title, kw.get("offset", 0.0)))
            source = real(track, **kw)
            return Broken(source, 50) if len(opened) == 1 else source

        with patch.object(music_player, "open_source", flaky):
            human = await self.start(self.track("uno", 60), self.track("dos", 60, 660))
            self.assertTrue(await vl.wait_for(lambda: any(t == "uno" and abs(o - 1.0) < 0.2 for t, o in opened), 6), opened)
            await asyncio.sleep(0.5)
            self.assertEqual(self.player.current.title, "uno")
            await self.hears(human)

    async def test_si_no_hay_voz_la_cancion_no_se_pierde(self) -> None:
        track = self.track("uno", 60)
        self.assertFalse(await self.player.play_track(track))
        self.assertIsNone(self.player.current, "no puede aparecer sonando sin estar en un canal")
        self.assertEqual(self.player.queue, [track])


class TestCarreras(DabotCase):
    """Cosas que pasan a la vez."""

    async def test_la_anterior_acaba_mientras_se_prepara_la_nueva(self) -> None:
        one, two, three = self.track("uno", 2, 440), self.track("dos", 60, 550), self.track("tres", 60, 660)
        human = await self.start(one, two)
        slow = asyncio.Event()

        async def prepare(track, timeout=25.0):
            if track is three:
                await slow.wait()
            return None

        with patch.object(music_player, "prepare_track", prepare):
            task = asyncio.create_task(self.player.play_track(three))
            await asyncio.sleep(2.6)  # «uno» termina por su cuenta mientras «tres» carga
            self.assertIs(self.player.current, three)
            self.assertEqual([t.title for t in self.player.queue], ["dos"], "no debe gastar la cola")
            slow.set()
            self.assertTrue(await task)
        await asyncio.sleep(0.5)
        self.assertIs(self.player.current, three)
        await self.hears(human)
        self.assertLess(self.player.position, 2.0)

    async def test_un_corte_mientras_se_prepara_no_pierde_la_cancion(self) -> None:
        human = await self.start(self.track("uno", 60))
        two = self.track("dos", 60, 660)

        async def prepare(track, timeout=25.0):
            if track is two:
                await self.lab.drop_ws(4006)
                await asyncio.sleep(0.2)
            return None

        with patch.object(music_player, "prepare_track", prepare):
            self.assertTrue(await self.player.play_track(two))
        self.assertIs(self.player.current, two)
        self.assertTrue(await vl.wait_for(lambda: self.client and self.client.is_connected() and ve.why_unheard(self.client) is None, 6))
        await self.hears(human)

    async def test_dos_play_a_la_vez(self) -> None:
        human = await self.bot.human_joins()
        one, two = self.track("uno", 60, 440), self.track("dos", 60, 660)
        with patch.object(music_cog, "extract_track_info", AsyncMock(side_effect=[([one], None), ([two], None)])):
            first, second = self.interaction(), self.interaction()
            await asyncio.gather(self.cog._exec_play(first, "uno"), self.cog._exec_play(second, "dos"))
        replies = [str(call) for inter in (first, second) for call in inter.followup.send.call_args_list]
        self.assertFalse([r for r in replies if "❌" in r], replies)
        names = {self.player.current.title, *[t.title for t in self.player.queue]}
        self.assertEqual(names, {"uno", "dos"}, "ninguna se pierde")
        await asyncio.sleep(0.4)
        await self.hears(human)

    async def test_saltar_mientras_carga(self) -> None:
        human = await self.start(self.track("uno", 60))
        two, three = self.track("dos", 60, 550), self.track("tres", 60, 660)
        never = asyncio.Event()

        async def prepare(track, timeout=25.0):
            if track is two:
                await never.wait()
            return None

        with patch.object(music_player, "prepare_track", prepare):
            self.client.stop()  # «uno» termina
            self.player.queue = [two, three]
            self.assertTrue(await vl.wait_for(lambda: self.player.current is two, 3))
            self.player.skip()
            self.assertTrue(await vl.wait_for(lambda: self.player.current is three and self.client.is_playing(), 3))
        never.set()
        await asyncio.sleep(0.4)
        self.assertIs(self.player.current, three)
        await self.hears(human)

    async def test_un_corte_en_pausa_conserva_la_cola_y_la_pausa(self) -> None:
        await self.start(self.track("uno", 60), self.track("dos", 60, 660))
        await asyncio.sleep(0.5)
        self.player.pause()
        first = self.client
        self.bot.gateway.kick_bot()
        await self.lab.drop_ws(4014)
        self.assertTrue(await vl.wait_for(lambda: self.client not in (None, first) and self.client.is_connected(), 8))
        self.assertTrue(await vl.wait_for(lambda: self.player.is_paused and self.client.is_paused(), 4))
        self.assertEqual([t.title for t in self.player.queue], ["dos"])

    async def test_parar_y_poner_otra_enseguida(self) -> None:
        human = await self.start(self.track("uno", 60))
        two = self.track("dos", 60, 660)
        await self.player.stop()
        self.assertTrue(await self.player.connect_voice(self.bot.voice_channel()), self.player.last_error)
        self.assertTrue(await self.player.play_track(two))
        await asyncio.sleep(1.2)
        self.assertIs(self.player.current, two, "el aviso de la salida anterior no debe parar la nueva")
        await self.hears(human)


class TestReinicio(DabotCase):
    async def test_retoma_lo_que_sonaba(self) -> None:
        await self.start(self.track("uno", 60), self.track("dos", 60, 660))
        await asyncio.sleep(1.2)
        await self.player.sync_state()
        saved = self.db.saved["player"]
        await self.player.stop()
        self.assertTrue(await vl.wait_for(lambda: self.client is None, 3))
        self.cog.players.clear()
        self.player = self.cog.get_player(self.bot.guild)
        row = {
            "voice_channel_id": vl.VOICE_ID, "channel_id": vl.TEXT_ID, "current_track": saved[5], "queue": saved[6],
            "volume": saved[7], "loop_mode": saved[8], "autoplay": saved[9], "position": saved[10], "is_247": 0, "radio_mode": None,
        }
        self.assertTrue(await self.player.restore(row))
        self.assertEqual(self.player.current.title, "uno")
        self.assertGreater(self.player.position, 0.8)
        self.assertEqual([t.title for t in self.player.queue], ["dos"])

    async def test_no_vuelve_a_un_canal_vacio(self) -> None:
        row = {"voice_channel_id": vl.VOICE_ID, "channel_id": vl.TEXT_ID, "current_track": json.dumps(self.track("uno").to_dict()),
               "queue": "[]", "volume": 100, "loop_mode": "off", "autoplay": 1, "position": 3, "is_247": 0, "radio_mode": None}
        self.assertFalse(await self.player.restore(row))
        self.assertIsNone(self.client)


class TestComandos(DabotCase):
    async def test_play_y_musica_play(self) -> None:
        human = await self.bot.human_joins()
        one, two = self.track("uno", 60, 440), self.track("dos", 60, 660)
        with patch.object(music_cog, "extract_track_info", AsyncMock(side_effect=[([one], None), ([two], None)])):
            inter = self.interaction()
            await self.cog.slash_play.callback(self.cog, inter, "uno")
            self.assertIn("Reproduciendo", inter.followup.send.call_args[0][0])
            await asyncio.sleep(0.5)
            await self.hears(human)
            inter = self.interaction()
            await self.cog.slash_musica_play.callback(self.cog, inter, "dos")
            self.assertEqual([t.title for t in self.player.queue], ["dos"])

    async def test_play_sin_resultados(self) -> None:
        await self.bot.human_joins()
        with patch.object(music_cog, "extract_track_info", AsyncMock(return_value=([], "No hay nada con ese nombre."))):
            inter = self.interaction()
            await self.cog.slash_play.callback(self.cog, inter, "xyz")
        self.assertIn("No hay nada", inter.followup.send.call_args[0][0])

    async def test_playnext_con_varias_palabras(self) -> None:
        await self.start(self.track("uno", 60), self.track("dos", 60))
        three = self.track("tres", 60)
        ctx = self.context()
        with patch.object(music_cog, "extract_track_info", AsyncMock(return_value=([three], None))) as find:
            await self.cog.prefix_playnext.callback(self.cog, ctx, cancion="bohemian rhapsody queen")
        self.assertEqual(find.call_args[0][0], "bohemian rhapsody queen")
        self.assertEqual([t.title for t in self.player.queue], ["tres", "dos"])

    async def primed(self, track: MusicTrack) -> None:
        """Espera a que ``track`` esté abierta y lista para encadenar."""
        ready = lambda: self.player._primed is track and self.player._bridge.next_ready()  # noqa: E731
        self.assertTrue(await vl.wait_for(ready, 5), "la siguiente no se preparó")

    async def test_saltar_hasta_una_canción_concreta(self) -> None:
        two, three = self.track("dos", 60, 550), self.track("tres", 60, 660)
        human = await self.start(self.track("uno", 60), two, three)
        await self.primed(two)
        inter = self.interaction()
        await self.cog.slash_skipto.callback(self.cog, inter, 2)
        self.assertIn("tres", inter.response.send_message.call_args[0][0])
        self.assertTrue(await vl.wait_for(lambda: self.player.current is three, 3), f"suena {self.player.current}")
        await asyncio.sleep(0.5)
        self.assertIs(self.player.current, three, "la que estaba preparada no debe colarse")
        await self.hears(human)

    async def test_poner_ahora_no_salta_a_la_que_estaba_preparada(self) -> None:
        two, three = self.track("dos", 60, 550), self.track("tres", 60, 660)
        human = await self.start(self.track("uno", 60), two, three)
        await self.primed(two)
        await self.cog._exec_playnext(self.interaction(), "2", saltar_ahora=True)
        self.assertTrue(await vl.wait_for(lambda: self.player.current is three, 3), f"suena {self.player.current}")
        self.assertEqual([t.title for t in self.player.queue], ["dos"])
        await self.hears(human)

    async def test_saltar_usa_la_preparada_si_sigue_tocando(self) -> None:
        two = self.track("dos", 60, 550)
        human = await self.start(self.track("uno", 60), two)
        await self.primed(two)
        token = self.player._play_token
        self.player.skip()
        self.assertTrue(await vl.wait_for(lambda: self.player.current is two, 2))
        self.assertEqual(self.player._play_token, token, "el cambio es inmediato, sin parar el reproductor")
        await self.hears(human)

    def arguments(self, parameters) -> dict:
        """Un valor razonable para cada parámetro de un comando."""
        values = {"posicion": 1, "desde": 1, "hasta": 2, "porcentaje": 80, "tiempo": "0:01", "modo": "queue", "estado": "on",
                  "filtro": "bassboost", "estacion": "lofi", "activar": True, "saltar_ahora": False}
        return {name: values.get(name, "algo") for name in parameters}

    async def run_every_command(self) -> list[str]:
        """Ejecuta los 46 comandos de música. Devuelve los que fallan o se quedan sin contestar."""
        broken: list[str] = []
        for command in self.cog.walk_app_commands():
            if isinstance(command, discord.app_commands.Group):
                continue
            inter, args = self.interaction(), self.arguments(p.name for p in command.parameters)
            for parameter in command.parameters:
                if parameter.choices:
                    args[parameter.name] = parameter.choices[-1]
            try:
                await command.callback(self.cog, inter, **args)
            except Exception as exc:
                broken.append(f"/{command.qualified_name}: {type(exc).__name__}: {exc}")
                continue
            answered = inter.response.send_message.await_count or inter.followup.send.await_count
            if not answered:
                broken.append(f"/{command.qualified_name}: no contesta")
        for command in self.cog.get_commands():
            ctx, sent = self.context(), len(self.texts)
            try:
                await command.callback(self.cog, ctx, **self.arguments(command.clean_params))
            except Exception as exc:
                broken.append(f"!{command.name}: {type(exc).__name__}: {exc}")
                continue
            if not ctx.send.await_count and len(self.texts) == sent and command.name != "nowplaying":
                broken.append(f"!{command.name}: no contesta")
        return broken

    async def test_todos_los_comandos_contestan(self) -> None:
        """Con algo sonando, sin nada sonando y sin estar en voz: ninguno se rompe ni se queda callado."""
        names = itertools.count()

        async def find(query, user, predownload=False):
            return [self.track(f"pedida{next(names)}", 60, 700)], None

        lyrics = MagicMock(lyrics="la la la", title="Uno", artist="Prueba", provider="LRCLIB")
        ai = AsyncMock(return_value={"session_title": "Sesión", "tracks": [{"query": "a"}, {"query": "b"}]})
        radio = self.track("emisora", 60, 800, platform="radio")
        radio.url = str(self.dir / f"{radio.id}.webm")
        with (
            patch.object(music_cog, "extract_track_info", find),
            patch.object(music_cog, "get_lyrics_for_query", AsyncMock(return_value=lyrics)),
            patch.object(music_cog, "fetch_track_lyrics", AsyncMock(return_value=None)),
            patch.object(music_cog, "fetch_autoplay_candidates", AsyncMock(side_effect=lambda *a, **k: [self.track("parecida", 60)])),
            patch.object(music_cog, "create_radio_track", lambda station, user: radio),
            patch("utils.ai_music.generate_ai_playlist", ai),
            patch("utils.ai_music.resolve_single_flat_track", AsyncMock(side_effect=lambda q, u: self.track(f"ia{q}", 60))),
            patch("utils.ai_music.resolve_ai_tracks_batch", AsyncMock(side_effect=lambda *a, **k: [self.track("ia2", 60)])),
            patch.object(ap.RadioSource, "_ffmpeg", staticmethod(lambda source, before=None, **kw: ap.PcmSource._ffmpeg(source, **kw))),
        ):
            for state in ("fuera de voz", "parado", "sonando"):
                if state == "parado":
                    await self.bot.human_joins()
                if state == "sonando":
                    await self.player.connect_voice(self.bot.voice_channel())
                    self.player.queue = [self.track("dos", 60), self.track("tres", 60)]
                    self.player.previous_tracks = [self.track("cero", 60)]
                    await self.player.play_track(self.track("uno", 60))
                with self.subTest(state):
                    self.assertEqual(await self.run_every_command(), [])
                await self.player.stop()

    async def test_playnext_no_se_lleva_al_bot_de_otra_sala(self) -> None:
        await self.start(self.track("uno", 60))
        self.bot.gateway.human_moves(222, vl.OTHER_VOICE_ID)
        inter = self.interaction(222)
        await self.cog._exec_playnext(inter, "algo")
        self.assertEqual(self.client.channel.id, vl.VOICE_ID)
        self.assertIn("Estoy sonando en", inter.response.send_message.call_args[0][0])

    async def test_la_radio_de_la_web_dice_si_no_puede(self) -> None:
        self.db.rows = [(1, vl.GUILD_ID, "radio", json.dumps({"station": "lofi"}))]
        done = []
        self.db.execute = AsyncMock(side_effect=lambda sql, *a: done.append(a) if "music_commands" in sql else None)
        await self.cog.poll_commands_loop.coro(self.cog)
        self.assertTrue(any("canal de voz" in str(a[0]) for a in done), done)

    async def test_botones_de_antes_de_un_reinicio(self) -> None:
        await self.start(self.track("uno", 60))
        view = music_cog.MusicControlView(self.cog, 0)
        inter = self.interaction()
        inter.guild_id = vl.GUILD_ID
        inter.data = {"custom_id": "music_play_pause"}
        self.assertFalse(await view.interaction_check(inter))
        self.assertTrue(self.player.is_paused)


class TestRadio(DabotCase):
    async def test_emisora_que_se_corta_vuelve_sola(self) -> None:
        path = self.dir / "emisora.webm"
        path.write_bytes(tone(2, 440))
        station = {"id": "radio_lofi", "name": "Prueba", "url": str(path), "genre": "x", "emoji": "☕", "thumbnail": "", "description": ""}
        human = await self.bot.human_joins()
        with patch.dict(music_core.RADIO_STATIONS, {"lofi": station}), patch.object(
            ap.RadioSource, "_ffmpeg", staticmethod(lambda source, before=None, **kw: ap.PcmSource._ffmpeg(source, **kw))
        ):
            await self.player.connect_voice(self.bot.voice_channel())
            self.player.radio_mode = "lofi"
            self.assertTrue(await self.player.play_track(music_core.create_radio_track("lofi", "yo")))
            await asyncio.sleep(5.5)
            result = vl.report(human)
            self.assertGreater(result.audible_seconds, 3.0, f"tras cortarse tiene que volver: {result}")
            self.assertEqual(self.player.radio_mode, "lofi")


if __name__ == "__main__":
    unittest.main()
