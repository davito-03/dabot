"""¿Se oye la música? Pruebas del motor de voz contra un Discord de mentira.

Reproducen, entre otros, el fallo del 2026-12-02: el bot avanzaba la canción y nadie oía nada.
"""

from __future__ import annotations

import asyncio
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

import discord

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if not discord.opus.is_loaded():
    try:
        discord.opus.load_opus("libopus.so.0")
    except OSError:
        pass

try:
    import davey
    from tests import voice_lab as vl
except ImportError as exc:  # falta cryptography, davey o libopus en este entorno
    vl = None  # type: ignore[assignment]
    _missing = str(exc)
else:
    _missing = "" if discord.opus.is_loaded() else "falta libopus"

from utils import voice_engine as ve


class CountingTone(vl.Tone if vl else object):  # type: ignore[misc]
    """Pitido que sabe cuántos paquetes le han pedido."""


@unittest.skipIf(vl is None or bool(_missing), f"sin laboratorio de voz: {_missing}")
class VoiceCase(unittest.IsolatedAsyncioTestCase):
    winner = "human"
    dave = True

    async def asyncSetUp(self) -> None:
        ve.install()
        self.lab = await vl.VoiceLab(winner=self.winner, dave=self.dave).start()
        self.bot = await vl.LabBot(self.lab).boot()

    async def asyncTearDown(self) -> None:
        await self.bot.shutdown()
        await self.lab.stop()

    async def connect(self, *, reconnect: bool = False) -> discord.VoiceClient:
        return await self.bot.voice_channel().connect(timeout=10, reconnect=reconnect, self_deaf=True)

    async def heard_since(self, listener, mark: float, seconds: float = 1.0):
        await asyncio.sleep(max(0.0, mark + seconds - time.perf_counter()))
        return vl.report(listener, since=mark)

    def assertHears(self, result, seconds: float, msg: str = "") -> None:
        self.assertGreaterEqual(result.audible_seconds, seconds, f"{msg} {result}")
        self.assertEqual(result.broken, 0, f"{msg} {result}")


class TestSeOye(VoiceCase):
    """El caso normal: quien está en el canal oye la canción entera."""

    async def test_lo_oye_quien_ya_estaba(self) -> None:
        human = await self.bot.human_joins()
        client = await self.connect()
        tone = CountingTone(seconds=1.5)
        done = asyncio.Event()
        client.play(tone, after=lambda e: self.bot.loop.call_soon_threadsafe(done.set))
        await asyncio.wait_for(done.wait(), 6)
        await asyncio.sleep(0.1)
        result = vl.report(human)
        self.assertEqual(result.audible, 75, f"tienen que llegar los 75 paquetes: {result}")
        self.assertEqual(result.broken, 0, str(result))

    async def test_lo_oye_quien_entra_despues(self) -> None:
        await self.bot.human_joins(111)
        client = await self.connect()
        client.play(vl.Tone())
        await asyncio.sleep(0.6)
        late = await self.bot.human_joins(222)
        mark = time.perf_counter()
        await asyncio.sleep(0.3)  # lo que tarda en recibir su clave
        self.assertHears(await self.heard_since(late, mark + 0.3, 1.0), 0.9)

    async def test_sin_cifrado_tambien(self) -> None:
        self.lab.dave = False
        human = await self.bot.human_joins()
        client = await self.connect()
        client.play(vl.Tone())
        self.assertHears(await self.heard_since(human, time.perf_counter(), 1.0), 0.8)

    async def test_no_se_pierde_el_principio(self) -> None:
        """La canción espera a tener clave: el primer paquete que sale ya se puede abrir."""
        human = await self.bot.human_joins()
        client = await self.connect()
        tone = CountingTone(seconds=1.0)
        client.play(tone)
        await asyncio.sleep(2.0)
        self.assertEqual(vl.report(human).audible, 50)
        self.assertEqual(ve.health_of(client).unheard, 0)


class TestSeOyeGanaElBot(TestSeOye):
    """Lo mismo cuando es el bot quien cierra el grupo cifrado."""

    winner = "bot"


class TestGenteEntraYSale(VoiceCase):
    async def test_sin_cortes_aunque_el_oyente_tenga_mala_red(self) -> None:
        human = await self.bot.human_joins(111, delay=0.12)
        client = await self.connect()
        client.play(vl.Tone())
        await asyncio.sleep(1.0)
        mark = time.perf_counter()
        for step in range(3):
            await self.bot.human_joins(300 + step, delay=0.12)
            await asyncio.sleep(0.5)
            await self.bot.human_leaves(300 + step)
            await asyncio.sleep(0.5)
        result = vl.report(human, since=mark)
        self.assertGreater(result.audible_seconds, 2.5, str(result))
        if ve.dave_needs_transitions():
            self.assertEqual(result.broken, 0, str(result))
            self.assertLess(result.longest_gap, 0.1, str(result))

    async def test_si_se_queda_solo_la_cancion_espera(self) -> None:
        await self.bot.human_joins(111)
        client = await self.connect()
        tone = CountingTone()
        client.play(tone)
        await asyncio.sleep(0.8)
        await self.bot.human_leaves(111)
        await vl.wait_for(lambda: ve.why_unheard(client) == ve.ALONE, 2)
        self.assertEqual(ve.why_unheard(client), ve.ALONE)
        await asyncio.sleep(0.1)
        frozen = tone.sent
        await asyncio.sleep(0.6)
        self.assertLessEqual(tone.sent - frozen, 1, "la canción no debe avanzar sin nadie escuchando")
        back = await self.bot.human_joins(111)
        self.assertTrue(await vl.wait_for(lambda: ve.why_unheard(client) is None, 3))
        mark = time.perf_counter()
        self.assertHears(await self.heard_since(back, mark, 1.0), 0.9)


class TestSilenciado(VoiceCase):
    def server_mute(self, muted: bool) -> None:
        payload = self.bot.gateway.voice_payload(vl.BOT_ID, vl.VOICE_ID)
        payload["mute"] = muted
        self.bot._connection.parse_voice_state_update(payload)

    async def test_silenciado_espera_y_avisa(self) -> None:
        human = await self.bot.human_joins()
        client = await self.connect()
        alert = AsyncMock()
        watch = ve.VoiceWatch(self.bot, on_alert=alert, interval=0.1)
        watch.MUTE_ALERT_AFTER = 0.3
        watch.start()
        try:
            tone = CountingTone()
            client.play(tone)
            await asyncio.sleep(0.5)
            self.server_mute(True)
            await asyncio.sleep(0.2)
            frozen = tone.sent
            await asyncio.sleep(1.0)
            self.assertLessEqual(tone.sent - frozen, 1, "silenciado no debe gastar la canción")
            alert.assert_awaited_once()
            self.assertEqual(alert.await_args.args[1], ve.MUTED)
            self.assertIn("silenciado", alert.await_args.args[2])
            self.server_mute(False)
            await asyncio.sleep(0.1)
            self.assertHears(await self.heard_since(human, time.perf_counter(), 0.8), 0.6)
        finally:
            watch.stop()

    async def test_sin_permiso_para_hablar(self) -> None:
        await self.bot.human_joins()
        client = await self.connect()
        client.play(CountingTone())
        payload = self.bot.gateway.voice_payload(vl.BOT_ID, vl.VOICE_ID)
        payload["suppress"] = True
        self.bot._connection.parse_voice_state_update(payload)
        await asyncio.sleep(0.1)
        self.assertEqual(ve.why_unheard(client), ve.SUPPRESSED)


class TestCortesDeDiscord(VoiceCase):
    async def playing(self, *, reconnect: bool = False):
        human = await self.bot.human_joins()
        client = await self.connect(reconnect=reconnect)
        client.play(vl.Tone())
        await asyncio.sleep(0.6)
        return human, client

    async def test_servidor_de_voz_caido_4015(self) -> None:
        """Discord pide retomar la sesión: la canción no se suelta."""
        human, client = await self.playing()
        await self.lab.drop_ws(4015)
        self.assertTrue(await vl.wait_for(lambda: self.lab.resumed >= 1, 5))
        await asyncio.sleep(0.4)
        self.assertTrue(client.is_playing())
        self.assertHears(await self.heard_since(human, time.perf_counter(), 0.8), 0.6)

    async def test_mover_al_bot_de_canal(self) -> None:
        human, client = await self.playing()
        before = self.lab.ws_count
        # Discord cambia el canal y manda un servidor de voz nuevo.
        self.bot._connection.parse_voice_state_update(self.bot.gateway.voice_payload(vl.BOT_ID, vl.OTHER_VOICE_ID))
        self.bot.gateway.human_moves(vl.HUMAN_ID, vl.OTHER_VOICE_ID)
        self.lab.move_to(vl.OTHER_VOICE_ID)
        self.bot._connection.parse_voice_server_update(
            {"token": "nuevo", "guild_id": str(vl.GUILD_ID), "endpoint": f"127.0.0.1:{self.lab.port}"}
        )
        self.assertTrue(await vl.wait_for(lambda: self.lab.ws_count > before and client.is_connected(), 6))
        self.assertEqual(client.channel.id, vl.OTHER_VOICE_ID)
        self.assertTrue(await vl.wait_for(lambda: ve.why_unheard(client) is None, 4))
        self.assertTrue(client.is_playing())
        self.assertHears(await self.heard_since(human, time.perf_counter(), 0.8), 0.6)

    async def test_corte_con_reconexion(self) -> None:
        """Con reconnect=True discord.py vuelve solo y la canción sigue donde iba."""
        human, client = await self.playing(reconnect=True)
        before = self.lab.ws_count
        started = time.perf_counter()
        await self.lab.drop_ws(4006)
        self.assertTrue(await vl.wait_for(lambda: self.lab.ws_count > before and client.is_connected(), 15))
        self.assertTrue(await vl.wait_for(lambda: ve.why_unheard(client) is None, 4))
        self.assertLess(time.perf_counter() - started, 3.0, "tiene que volver enseguida, no en 30 segundos")
        self.assertTrue(client.is_playing())
        self.assertHears(await self.heard_since(human, time.perf_counter(), 0.8), 0.6)

    async def test_corte_de_red_se_retoma_sin_salir_del_canal(self) -> None:
        """Un corte normal (1006) no se nota: ni sale del canal ni para de sonar."""
        human, client = await self.playing()
        mark = time.perf_counter()
        await self.lab.drop_ws(1011)
        self.assertTrue(await vl.wait_for(lambda: self.lab.resumed >= 1, 5))
        result = await self.heard_since(human, mark, 1.5)
        self.assertGreater(result.audible_seconds, 1.4, str(result))
        self.assertLess(result.longest_gap, 0.1, str(result))
        self.assertEqual(self.bot.gateway.calls, [vl.VOICE_ID], "no debe salir del canal")

    async def test_rejoin_no_suelta_la_cancion(self) -> None:
        human, client = await self.playing()
        tone = client.source
        self.assertTrue(await ve.rejoin(client))
        self.assertTrue(await vl.wait_for(lambda: ve.why_unheard(client) is None, 4))
        self.assertTrue(client.is_playing())
        self.assertIs(client.source, tone)
        self.assertHears(await self.heard_since(human, time.perf_counter(), 0.8), 0.6)

    async def test_al_volver_solo_no_parece_una_expulsion(self) -> None:
        _, client = await self.playing(reconnect=True)
        seen = []

        async def watch(member, before, after):
            if member.id == vl.BOT_ID and after.channel is None:
                seen.append(ve.is_rejoining(member.guild))

        self.bot.add_listener(watch, "on_voice_state_update")
        await self.lab.drop_ws(4006)
        self.assertTrue(await vl.wait_for(lambda: len(seen) == 1, 5))
        self.assertEqual(seen, [True])
        self.assertTrue(await vl.wait_for(lambda: client.is_connected() and ve.why_unheard(client) is None, 6))

    async def test_expulsado_de_verdad(self) -> None:
        _, client = await self.playing(reconnect=True)
        seen = []

        async def watch(member, before, after):
            if member.id == vl.BOT_ID and after.channel is None:
                seen.append(ve.is_rejoining(member.guild))

        self.bot.add_listener(watch, "on_voice_state_update")
        self.bot.gateway.kick_bot()
        await self.lab.drop_ws(4014)
        self.assertTrue(await vl.wait_for(lambda: not client.is_connected(), 5))
        self.assertEqual(seen, [False])
        self.assertTrue(await vl.wait_for(lambda: not client.is_playing(), 2))
        await asyncio.sleep(0.5)
        self.assertIsNone(self.bot.guild.voice_client, "no debe volver si lo echaron")

    async def test_sin_reconexion_se_cierra_limpio(self) -> None:
        _, client = await self.playing(reconnect=False)
        await self.lab.drop_ws(4006)
        self.assertTrue(await vl.wait_for(lambda: not client.is_connected() and not client.is_playing(), 5))


class TestSinClave(VoiceCase):
    """El fallo de los DJ: Discord no deja (o la librería no sabe) activar la clave."""

    async def test_pide_entrar_otra_vez_al_grupo(self) -> None:
        human = await self.bot.human_joins()
        client = await self.connect()
        watch = ve.VoiceWatch(self.bot, interval=0.1)
        watch.REKEY_AFTER = 0.3
        watch.start()
        try:
            tone = CountingTone()
            client.play(tone)
            await asyncio.sleep(0.6)
            # Se pierde la clave a mitad de canción.
            empty = davey.DaveSession(1, vl.BOT_ID, vl.VOICE_ID)
            empty.set_external_sender(self.lab.external.package())
            client._connection.dave_session = empty
            self.lab.leaves, self.lab.epoch = [], 0
            self.lab.bot_in_group = False
            self.lab.listeners.clear()
            await asyncio.sleep(0.1)
            self.assertEqual(ve.why_unheard(client), ve.NO_KEY)
            frozen = tone.sent
            self.assertTrue(await vl.wait_for(lambda: self.lab.invalid_commits >= 1, 3), "tiene que pedir clave nueva")
            self.assertLessEqual(tone.sent - frozen, 1, "sin clave no se gasta la canción")
            human = await self.lab.join(vl.HUMAN_ID)
            self.assertTrue(await vl.wait_for(lambda: ve.why_unheard(client) is None, 4))
            self.assertHears(await self.heard_since(human, time.perf_counter(), 0.8), 0.6)
        finally:
            watch.stop()

    async def test_reconecta_y_avisa_si_no_hay_manera(self) -> None:
        self.bot.gateway.human_moves(vl.HUMAN_ID, vl.VOICE_ID)  # está en el canal, pero nadie forma grupo
        client = await self.connect()
        alert = AsyncMock()
        watch = ve.VoiceWatch(self.bot, on_alert=alert, interval=0.1)
        watch.REKEY_AFTER, watch.RECONNECT_AFTER, watch.ALERT_AFTER = 0.2, 0.5, 1.2
        watch.RECONNECT_EVERY = 60
        before = self.lab.ws_count
        watch.start()
        try:
            client.play(CountingTone())
            self.assertTrue(await vl.wait_for(lambda: self.lab.ws_count > before, 4), "tiene que reconectar")
            self.assertTrue(await vl.wait_for(lambda: alert.await_count >= 1, 4), "tiene que avisar")
            self.assertEqual(alert.await_args.args[1], ve.NO_KEY)
        finally:
            watch.stop()

    async def test_la_espera_tiene_tope(self) -> None:
        """Si la comprobación se equivocara, no puede ser ella quien deje mudo al bot."""
        self.bot.gateway.human_moves(vl.HUMAN_ID, vl.VOICE_ID)
        client = await self.connect()
        tone = CountingTone()
        old = ve.HOLD_LIMIT
        ve.HOLD_LIMIT = 0.5
        try:
            client.play(tone)
            await asyncio.sleep(0.3)
            self.assertEqual(tone.sent, 0)
            await asyncio.sleep(0.8)
            self.assertGreater(tone.sent, 10)
        finally:
            ve.HOLD_LIMIT = old

    async def test_un_error_de_cifrado_no_mata_la_cancion(self) -> None:
        human = await self.bot.human_joins()
        client = await self.connect()
        client.play(vl.Tone())
        await asyncio.sleep(0.5)
        real = client._get_voice_packet
        fails = {"left": 5}

        def flaky(data):
            if fails["left"]:
                fails["left"] -= 1
                raise RuntimeError("Already borrowed")
            return real(data)

        client._get_voice_packet = flaky  # type: ignore[method-assign]
        await asyncio.sleep(0.5)
        self.assertTrue(client.is_playing())
        self.assertEqual(ve.health_of(client).encrypt_errors, 5)
        self.assertHears(await self.heard_since(human, time.perf_counter(), 0.6), 0.4)


class TestRadio(VoiceCase):
    async def test_una_fuente_en_directo_sigue_corriendo(self) -> None:
        """Una radio no se pausa: se sigue leyendo para no quedarse atrás."""
        await self.bot.human_joins(111)
        client = await self.connect()
        tone = CountingTone()
        tone.live = True
        client.play(tone)
        await asyncio.sleep(0.5)
        await self.bot.human_leaves(111)
        await vl.wait_for(lambda: ve.why_unheard(client) == ve.ALONE, 2)
        before = tone.sent
        await asyncio.sleep(0.5)
        self.assertGreater(tone.sent - before, 10)


class TestCalidad(unittest.TestCase):
    @unittest.skipUnless(discord.opus.is_loaded(), "falta libopus")
    def test_la_musica_no_se_codifica_como_voz(self) -> None:
        import math
        from array import array

        options = ve.play_options(None)
        encoder = discord.opus.Encoder(**options)
        modes = set()
        for n in range(60):
            block = array("h")
            for i in range(960):
                t = (n * 960 + i) / 48000
                v = int(6000 * (math.sin(2 * math.pi * 220 * t) + math.sin(2 * math.pi * 3300 * t) + 0.5 * math.sin(2 * math.pi * 9000 * t)))
                block.append(v)
                block.append(v)
            packet = encoder.encode(block.tobytes(), 960)
            modes.add("musica" if packet[0] >> 3 >= 16 else "voz")
        self.assertEqual(modes, {"musica"}, "Opus está usando el códec de voz para la música")

    def test_bitrate_segun_el_canal(self) -> None:
        from types import SimpleNamespace

        self.assertEqual(ve.play_options(None)["bitrate"], ve.MIN_BITRATE)
        self.assertEqual(ve.play_options(SimpleNamespace(bitrate=64000))["bitrate"], ve.MIN_BITRATE)
        self.assertEqual(ve.play_options(SimpleNamespace(bitrate=256000))["bitrate"], 256)
        self.assertEqual(ve.play_options(SimpleNamespace(bitrate=999000))["bitrate"], ve.MAX_BITRATE)


class TestReloj(unittest.TestCase):
    def test_ritmo_normal(self) -> None:
        loops, start, delay = ve.playback_pause(1, 100.0, 100.001)
        self.assertEqual((loops, start), (1, 100.0))
        self.assertAlmostEqual(delay, 0.019, places=6)

    def test_un_retraso_pequeno_se_recupera(self) -> None:
        _, start, delay = ve.playback_pause(5, 100.0, 100.13)
        self.assertEqual((start, delay), (100.0, 0.0))

    def test_un_retraso_grande_no_acelera_la_cancion(self) -> None:
        self.assertEqual(ve.playback_pause(5, 100.0, 101.0), (0, 101.0, 0.0))


class TestAutodiagnostico(unittest.TestCase):
    @unittest.skipUnless(discord.opus.is_loaded(), "falta libopus")
    def test_lo_instalado_suena(self) -> None:
        ve.install()
        self.assertEqual(ve.stack_problems(), [])

    @unittest.skipUnless(discord.opus.is_loaded(), "falta libopus")
    def test_un_programa_recien_arrancado_carga_libopus(self) -> None:
        """En estas pruebas ya está cargada: hay que mirarlo en un proceso limpio, como el del bot."""
        import subprocess

        code = "import discord; from utils import voice_engine as v; v.install(); assert discord.opus.is_loaded(); assert not v.stack_problems(), v.stack_problems()"
        done = subprocess.run([sys.executable, "-W", "ignore", "-c", code], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr[-400:])

    def test_describe_versiones(self) -> None:
        ve.install()
        text = ve.describe_stack()
        if ve.dave_needs_transitions():
            self.assertIn("motor propio", text, "discord.py 2.7.1 no activa las claves: las activa el motor")
        self.assertIn(discord.__version__, text)
        self.assertIn(getattr(sys.modules.get("davey"), "__version__", "falta"), text)


if __name__ == "__main__":
    unittest.main()
