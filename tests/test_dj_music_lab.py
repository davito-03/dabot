"""Los Dabot's DJ de principio a fin: el reproductor real contra un Discord de mentira, sin red.

Necesita el código de los DJ en /opt/dabot-dj (o en DABOT_DJ_DIR).
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import discord

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DJ_DIR = os.environ.get("DABOT_DJ_DIR", "/opt/dabot-dj")

if not discord.opus.is_loaded():
    try:
        discord.opus.load_opus("libopus.so.0")
    except OSError:
        pass

_missing = ""
if not (Path(DJ_DIR) / "musicbot" / "shared.py").is_file():
    _missing = "falta el código de los DJ"
elif shutil.which("ffmpeg") is None or not discord.opus.is_loaded():
    _missing = "falta ffmpeg o libopus"
else:
    try:
        from tests import voice_lab as vl
        from utils import audio_pipeline as ap
        from utils import voice_engine as ve

        if DJ_DIR not in sys.path:
            sys.path.append(DJ_DIR)
        from musicbot import player as dj_player
        from musicbot import state as dj_state
        from musicbot.cog import Music
        from musicbot.config import Settings
        from musicbot.resolver import ResolveError, Track
    except ImportError as exc:
        _missing = str(exc)

_tones: dict[tuple[float, int], bytes] = {}


def tone(seconds: float, hz: int) -> bytes:
    if (seconds, hz) not in _tones:
        _tones[(seconds, hz)] = subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={hz}:duration={seconds}:sample_rate=48000",
             "-ac", "2", "-c:a", "libopus", "-b:a", "96k", "-f", "webm", "pipe:1"],
            capture_output=True, check=True,
        ).stdout
    return _tones[(seconds, hz)]


@unittest.skipIf(bool(_missing), f"sin laboratorio de los DJ: {_missing}")
class DJCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        ve.install()
        self.dir = Path(tempfile.mkdtemp())
        self.patches = [
            patch.object(dj_state, "_DIR", self.dir / "state"),
            patch.object(dj_player, "DASHBOARD_DB", str(self.dir / "no-hay.db")),
        ]
        for item in self.patches:
            item.start()
        self.lab = await vl.VoiceLab().start()
        self.bot = await vl.LabBot(self.lab).boot()
        self.bot.settings = Settings(token="x", cache_dir=str(self.dir / "cache"), cache_mode="permanent", empty_channel_seconds=90)
        self.cog = Music(self.bot, self.bot.settings)
        self.cog.resolver.start = AsyncMock()
        await self.bot.add_cog(self.cog)
        self.cog.resolver.autoplay_next = AsyncMock(return_value=None)
        self.cog.resolver.prepare_stream = AsyncMock(return_value=None)
        self.player = self.cog.get_player(self.bot.guild)
        self.player.autoplay = False
        self.player.volume = 1.0

    async def asyncTearDown(self) -> None:
        self.player._keep_session = False
        await self.bot.shutdown()
        await self.lab.stop()
        for item in self.patches:
            item.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def track(self, name: str, seconds: float = 3.0, hz: int = 440, **kw) -> "Track":
        video_id = f"{name:_<11}"[:11]
        (self.dir / "cache").mkdir(exist_ok=True)
        (self.dir / "cache" / f"{video_id}.webm").write_bytes(tone(seconds, hz))
        return Track(
            title=name, artist="Prueba", video_id=video_id, webpage_url=f"https://www.youtube.com/watch?v={video_id}",
            duration=int(seconds), requester_id=1, requester_name="yo", **kw,
        )

    async def start(self, *tracks: "Track", human: bool = True):
        listener = await self.bot.human_joins() if human else None
        await self.player.connect(self.bot.voice_channel())
        result = await self.player.enqueue(list(tracks), channel_id=vl.TEXT_ID)
        self.assertTrue(result.started, result.notices)
        if listener is not None:
            self.assertTrue(await vl.wait_for(lambda: any(h.rms > 300 for h in listener.heard), 5), "no se oye nada")
        return listener

    @property
    def client(self) -> discord.VoiceClient:
        return self.bot.guild.voice_client  # type: ignore[return-value]

    async def hears(self, listener, seconds: float = 0.8, minimum: float = 0.6, msg: str = "") -> None:
        mark = time.perf_counter()
        await asyncio.sleep(seconds)
        result = vl.report(listener, since=mark)
        self.assertGreaterEqual(result.audible_seconds, minimum, f"{msg} {result}")
        self.assertEqual(result.broken, 0, f"{msg} {result}")


class TestReproduccion(DJCase):
    async def test_suena_y_la_posicion_es_la_real(self) -> None:
        human = await self.start(self.track("uno", 10))
        await asyncio.sleep(1.5)
        heard = vl.report(human).audible_seconds
        self.assertAlmostEqual(self.player.position(), heard, delta=0.25)
        self.assertEqual(vl.report(human).broken, 0)

    async def test_usa_opus_de_musica(self) -> None:
        human = await self.start(self.track("uno", 10))
        await asyncio.sleep(0.6)
        modes = {h.toc >= 16 for h in human.heard if h.ok and not h.silence}
        self.assertEqual(modes, {True}, "la música se está codificando como voz")

    async def test_encadena_sin_hueco(self) -> None:
        one, two = self.track("uno", 3, 440), self.track("dos", 3, 660)
        human = await self.start(one, two)
        self.assertTrue(await vl.wait_for(lambda: self.player.current is two, 6))
        await asyncio.sleep(1.0)
        result = vl.report(human)
        self.assertLess(result.longest_gap, 0.08, str(result))
        self.assertGreater(result.audible_seconds, 3.7, str(result))
        self.assertEqual([t.title for t in self.player.history], ["uno"])
        self.assertEqual(len(self.player.queue), 0)
        self.assertLess(self.player.position(), 2.0)

    async def test_saltar_es_inmediato(self) -> None:
        one, two = self.track("uno", 30, 440), self.track("dos", 30, 660)
        human = await self.start(one, two)
        self.assertTrue(await vl.wait_for(lambda: self.player._bridge.next_ready(), 5))
        mark = time.perf_counter()
        self.assertTrue(await self.player.skip())
        self.assertTrue(await vl.wait_for(lambda: self.player.current is two, 2))
        self.assertLess(time.perf_counter() - mark, 0.3)
        await asyncio.sleep(0.5)
        self.assertLess(vl.report(human, since=mark).longest_gap, 0.1)

    async def test_pausa_y_sigue(self) -> None:
        human = await self.start(self.track("uno", 20))
        await asyncio.sleep(0.5)
        self.assertTrue(self.player.pause())
        await asyncio.sleep(0.1)
        frozen = self.player.position()
        await asyncio.sleep(0.6)
        self.assertAlmostEqual(self.player.position(), frozen, delta=0.05)
        self.assertTrue(self.player.resume())
        await self.hears(human)
        self.assertGreater(self.player.position(), frozen + 0.5)

    async def test_ir_a_un_punto(self) -> None:
        human = await self.start(self.track("uno", 30))
        self.assertIsNone(await self.player.seek(20))
        await asyncio.sleep(0.5)
        self.assertAlmostEqual(self.player.position(), 20.4, delta=0.5)
        await self.hears(human)

    async def test_filtro_cuenta_bien_el_tiempo(self) -> None:
        await self.start(self.track("uno", 30))
        await self.player.seek(5)
        await self.player.set_filter("nightcore")
        base = self.player.position()
        mark = time.perf_counter()
        await asyncio.sleep(1.2)
        spent = time.perf_counter() - mark
        self.assertAlmostEqual(self.player.position() - base, spent * 1.25, delta=0.35)

    async def test_bucle_de_cancion_y_saltar_de_ahi(self) -> None:
        one, two = self.track("uno", 2, 440), self.track("dos", 30, 660)
        await self.start(one, two)
        self.player.set_loop("track")
        await asyncio.sleep(2.6)
        self.assertIs(self.player.current, one)
        self.assertTrue(await self.player.skip())
        self.assertTrue(await vl.wait_for(lambda: self.player.current is two, 3))

    async def test_bucle_de_cola(self) -> None:
        one, two = self.track("uno", 2, 440), self.track("dos", 2, 660)
        await self.start(one, two)
        self.player.set_loop("queue")
        self.assertTrue(await vl.wait_for(lambda: self.player.current is two, 4))
        self.assertTrue(await vl.wait_for(lambda: self.player.current is one, 5))

    async def test_fundido(self) -> None:
        one, two = self.track("uno", 4, 440), self.track("dos", 20, 660)
        human = await self.start(one, two)
        self.player.set_crossfade(1)
        self.assertTrue(await vl.wait_for(lambda: self.player.current is two, 7))
        await asyncio.sleep(1.2)
        self.assertLess(vl.report(human).longest_gap, 0.08)

    async def test_el_volumen_cambia_sin_cortes(self) -> None:
        human = await self.start(self.track("uno", 20))
        await asyncio.sleep(0.4)
        before = [h.rms for h in human.heard[-10:]]
        self.player.set_volume(30)
        await asyncio.sleep(0.8)
        after = [h.rms for h in human.heard[-10:]]
        self.assertAlmostEqual(sum(after) / sum(before), 0.3, delta=0.08)
        self.assertLess(vl.report(human, floor=60).longest_gap, 0.08)

    async def test_se_acaba_la_cola(self) -> None:
        await self.start(self.track("uno", 2))
        self.assertTrue(await vl.wait_for(lambda: self.player.current is None, 5))
        await asyncio.sleep(0.2)
        self.assertTrue(any("Cola terminada" in text for text in self.bot.rest.texts), self.bot.rest.texts)
        self.assertTrue(self.client.is_connected())


class TestCanalesDificiles(DJCase):
    async def test_un_corte_no_suelta_la_cancion(self) -> None:
        human = await self.start(self.track("uno", 60))
        await asyncio.sleep(0.5)
        messages = len(self.bot.rest.sent)
        bridge, before = self.player._bridge, self.player.position()
        await self.lab.drop_ws(4006)
        count = self.lab.ws_count
        self.assertTrue(await vl.wait_for(lambda: self.lab.ws_count > count and self.client and self.client.is_connected(), 8))
        self.assertTrue(await vl.wait_for(lambda: ve.why_unheard(self.client) is None, 5))
        await self.hears(human)
        self.assertIs(self.player._bridge, bridge, "es la misma canción, sin reabrirla")
        self.assertGreater(self.player.position(), before)
        self.assertLess(self.player.position(), before + 4)
        self.assertEqual(len(self.bot.rest.sent), messages, "un corte corto no tiene que llenar el chat")

    async def test_si_lo_echan_una_vez_vuelve_y_a_la_segunda_no(self) -> None:
        human = await self.start(self.track("uno", 60))
        await asyncio.sleep(0.8)
        first = self.client
        self.bot.gateway.kick_bot()
        await self.lab.drop_ws(4014)
        self.assertTrue(
            await vl.wait_for(lambda: self.client not in (None, first) and self.client.is_playing(), 10), "tiene que volver"
        )
        self.assertTrue(await vl.wait_for(lambda: ve.why_unheard(self.client) is None, 5))
        await self.hears(human)
        self.assertGreater(self.player.position(), 0.6, "y seguir por donde iba")
        self.bot.gateway.kick_bot()
        await self.lab.drop_ws(4014)
        self.assertTrue(await vl.wait_for(lambda: self.player.current is None and self.client is None, 6), "no lo quieren ahí")
        await asyncio.sleep(1.5)
        self.assertIsNone(self.client)

    async def test_si_lo_echa_un_moderador_no_vuelve(self) -> None:
        await self.start(self.track("uno", 60))
        await asyncio.sleep(0.5)
        self.bot.rest.audit_entries = [vl.disconnect_entry()]
        self.bot.gateway.kick_bot()
        await self.lab.drop_ws(4014)
        self.assertTrue(await vl.wait_for(lambda: self.player.current is None and self.client is None, 5))
        await asyncio.sleep(1.5)
        self.assertIsNone(self.client)

    async def test_silenciado_avisa_y_espera(self) -> None:
        self.cog.watch.MUTE_ALERT_AFTER = 0.2
        self.cog.watch.interval = 0.1
        self.cog.watch.stop()
        self.cog.watch.start()
        human = await self.start(self.track("uno", 60))
        payload = self.bot.gateway.voice_payload(vl.BOT_ID, vl.VOICE_ID)
        self.bot._connection.parse_voice_state_update({**payload, "mute": True})
        self.assertTrue(await vl.wait_for(lambda: any("silenciado" in t for t in self.bot.rest.texts), 4), "tiene que avisar")
        frozen = self.player.position()
        await asyncio.sleep(0.7)
        self.assertAlmostEqual(self.player.position(), frozen, delta=0.06)
        self.assertEqual(self.player.unheard_reason(), ve.MUTED)
        row = self.player._dashboard_row()
        self.assertEqual((row[3], row[4]), (0, 1), "en la web tiene que salir parada, no avanzando")
        self.bot._connection.parse_voice_state_update({**payload, "mute": False})
        await self.hears(human)

    async def test_se_queda_solo_y_vuelven(self) -> None:
        await self.start(self.track("uno", 60))
        await asyncio.sleep(0.6)
        await self.bot.human_leaves()
        self.assertTrue(await vl.wait_for(lambda: self.player.unheard_reason() == ve.ALONE, 3))
        await asyncio.sleep(0.1)
        frozen = self.player.position()
        await asyncio.sleep(0.8)
        self.assertAlmostEqual(self.player.position(), frozen, delta=0.06)
        back = await self.bot.human_joins()
        self.assertTrue(await vl.wait_for(lambda: self.player.unheard_reason() is None, 4))
        await self.hears(back)

    async def test_canal_vacio_se_va(self) -> None:
        self.cog.settings = Settings(token="x", cache_dir=str(self.dir / "cache"), empty_channel_seconds=1)
        await self.start(self.track("uno", 60))
        await self.bot.human_leaves()
        self.assertTrue(await vl.wait_for(lambda: self.client is None, 6))
        self.assertTrue(await vl.wait_for(lambda: any("vacío" in t for t in self.bot.rest.texts), 2))

    async def test_mover_al_bot(self) -> None:
        human = await self.start(self.track("uno", 60))
        self.bot._connection.parse_voice_state_update(self.bot.gateway.voice_payload(vl.BOT_ID, vl.OTHER_VOICE_ID))
        self.bot.gateway.human_moves(vl.HUMAN_ID, vl.OTHER_VOICE_ID)
        self.lab.move_to(vl.OTHER_VOICE_ID)
        self.bot._connection.parse_voice_server_update(
            {"token": "nuevo", "guild_id": str(vl.GUILD_ID), "endpoint": f"127.0.0.1:{self.lab.port}"}
        )
        self.assertTrue(await vl.wait_for(lambda: self.client.channel.id == vl.OTHER_VOICE_ID and self.client.is_connected() and ve.why_unheard(self.client) is None, 8))
        await self.hears(human)


class Broken(ap.PcmSource if not _missing else object):  # type: ignore[misc]
    """Da unos paquetes de una fuente buena y se rompe."""

    def __init__(self, inner, frames: int) -> None:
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

    def ready(self) -> bool:
        return self.inner.ready()

    def cleanup(self) -> None:
        self.inner.cleanup()


class TestCancionesRotas(DJCase):
    async def test_si_se_corta_sigue_por_el_mismo_segundo(self) -> None:
        real, opened = dj_player.open_track, []

        def flaky(**kw):
            opened.append(kw["offset"])
            source = real(**kw)
            return Broken(source, 50) if len(opened) == 1 else source

        with patch.object(dj_player, "open_track", flaky):
            human = await self.start(self.track("uno", 30), self.track("dos", 30, 660))
            self.assertTrue(await vl.wait_for(lambda: any(abs(o - 1.0) < 0.2 for o in opened), 6), f"hay que reabrirla: {opened}")
            await asyncio.sleep(0.5)
            self.assertEqual(self.player.current.title, "uno", "no debe saltar de canción")
            await self.hears(human)
            self.assertAlmostEqual(self.player.position(), vl.report(human).audible_seconds, delta=0.4)

    async def test_si_se_corta_siempre_pasa_a_la_siguiente(self) -> None:
        real = dj_player.open_track

        def flaky(**kw):
            source = real(**kw)
            return Broken(source, 20) if "uno" in kw["label"] else source

        with patch.object(dj_player, "open_track", flaky), patch.object(ap, "BROKEN_HOLD_SECONDS", 2.0):
            human = await self.start(self.track("uno", 30), self.track("dos", 30, 660))
            self.assertTrue(await vl.wait_for(lambda: self.player.current is not None and self.player.current.title == "dos", 25))
            await self.hears(human)

    async def test_si_nada_se_puede_bajar_lo_dice(self) -> None:
        async def fail(track):
            raise ResolveError("el vídeo no está disponible")

        self.cog.resolver.prepare_stream = fail
        await self.bot.human_joins()
        await self.player.connect(self.bot.voice_channel())
        bad = [Track(title=f"mala{i}", video_id=f"mala{i}______", webpage_url="https://www.youtube.com/watch?v=x", duration=100) for i in range(6)]
        result = await self.player.enqueue(bad, channel_id=vl.TEXT_ID)
        self.assertFalse(result.started)
        self.assertTrue(any("no está disponible" in n for n in result.notices))
        self.assertTrue(any("Paré" in n for n in result.notices))

    async def test_archivo_guardado_estropeado(self) -> None:
        one, two = self.track("uno", 10), self.track("dos", 20, 660)
        (self.dir / "cache" / f"{one.video_id}.webm").write_bytes(b"basura" * 4000)
        with patch.object(ap, "ytdlp_command", lambda **kw: [sys.executable, "-c", "import sys; sys.exit(1)"]), patch.object(
            ap, "BROKEN_HOLD_SECONDS", 2.0
        ):
            human = await self.bot.human_joins()
            await self.player.connect(self.bot.voice_channel())
            await self.player.enqueue([one, two], channel_id=vl.TEXT_ID)
            self.assertTrue(await vl.wait_for(lambda: self.player.current is not None and self.player.current.title == "dos", 40))
            self.assertTrue(await vl.wait_for(lambda: any(h.rms > 300 for h in human.heard), 5))


class TestReinicio(DJCase):
    async def test_tras_reiniciar_sigue_donde_iba(self) -> None:
        await self.start(self.track("uno", 60), self.track("dos", 60, 660))
        await asyncio.sleep(1.2)
        self.player.persist()
        data = dj_state.load_state(vl.GUILD_ID)
        self.assertGreater(data["position"], 0.8)
        self.assertEqual(dj_state.saved_sessions(900), [vl.GUILD_ID])
        await self.bot.guild.voice_client.disconnect(force=True)
        self.cog.players.clear()
        self.player._token += 1
        self.player._cancel_ticker()
        fresh = self.cog.get_player(self.bot.guild)
        self.assertTrue(await fresh.restore(data))
        self.player = fresh
        self.assertEqual(fresh.current.title, "uno")
        self.assertGreater(fresh.position(), 0.8)
        self.assertEqual([t.title for t in fresh.queue], ["dos"])

    async def test_no_vuelve_a_un_canal_vacio(self) -> None:
        await self.start(self.track("uno", 60))
        self.player.persist()
        data = dj_state.load_state(vl.GUILD_ID)
        await self.bot.human_leaves()
        await self.bot.guild.voice_client.disconnect(force=True)
        self.player._token += 1
        self.cog.players.clear()
        fresh = self.cog.get_player(self.bot.guild)
        self.assertFalse(await fresh.restore(data))


class TestCarreras(DJCase):
    async def test_dos_a_la_vez_al_entrar(self) -> None:
        await self.bot.human_joins()
        first, second = await asyncio.gather(
            self.player.connect(self.bot.voice_channel()), self.player.connect(self.bot.voice_channel())
        )
        self.assertIs(first, second)
        self.assertTrue(first.is_connected())

    async def test_un_corte_en_pausa_vuelve_en_pausa(self) -> None:
        await self.start(self.track("uno", 60))
        await asyncio.sleep(0.6)
        self.player.pause()
        first, before = self.client, self.player.position()
        self.bot.gateway.kick_bot()
        await self.lab.drop_ws(4014)
        self.assertTrue(await vl.wait_for(lambda: self.client not in (None, first) and self.client.is_paused(), 10))
        self.assertAlmostEqual(self.player.position(), before, delta=0.4)


class TestOrdenes(DJCase):
    async def test_la_web_manda_a_un_bot_concreto(self) -> None:
        await self.start(self.track("uno", 60))
        self.assertTrue(self.cog._command_is_mine(self.player, {"target_bot_id": str(vl.BOT_ID)}))
        self.assertFalse(self.cog._command_is_mine(self.player, {"target_bot_id": "999"}))

    async def test_entra_mientras_busca(self) -> None:
        await self.bot.human_joins()
        member = self.bot.guild.get_member(vl.HUMAN_ID)
        task = self.cog._join_meanwhile(member)
        self.assertIsNotNone(task)
        await asyncio.wait({task}, timeout=5)
        self.assertTrue(self.client.is_connected())


if __name__ == "__main__":
    unittest.main()
