"""Descarga, decodificación y encadenado: sin red, con un YouTube de mentira que se porta mal."""

from __future__ import annotations

import audioop
import dataclasses
import http.server
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from utils import audio_pipeline as ap

HAS_FFMPEG = shutil.which("ffmpeg") is not None
_media: dict[str, bytes] = {}


def tone(seconds: float, hz: int = 440) -> bytes:
    """Un pitido en WebM/Opus, como los que da YouTube."""
    key = f"{seconds}-{hz}"
    if key not in _media:
        _media[key] = subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={hz}:duration={seconds}:sample_rate=48000",
             "-ac", "2", "-c:a", "libopus", "-b:a", "128k", "-f", "webm", "pipe:1"],
            capture_output=True, check=True,
        ).stdout
    return _media[key]


class Server:
    """Sirve un archivo por trozos. ``plan`` decide qué hace en cada petición."""

    def __init__(self, body: bytes) -> None:
        self.body = body
        self.requests: list[str] = []
        self.delay = 0.0  # pausa entre bloques de 16 KB
        self.fail_codes: list[int] = []
        self.cut_after: list[int] = []  # corta la conexión tras N bytes
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args) -> None: ...

            def do_GET(self) -> None:
                wanted = self.headers.get("Range") or ""
                outer.requests.append(wanted)
                if outer.fail_codes:
                    code = outer.fail_codes.pop(0)
                    if code:
                        self.send_response(code)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                total = len(outer.body)
                begin, _, end = wanted.replace("bytes=", "").partition("-")
                first = int(begin or 0)
                last = min(total - 1, int(end) if end else total - 1)
                if first >= total:
                    self.send_response(416)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                chunk = outer.body[first:last + 1]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {first}-{last}/{total}")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                cut = outer.cut_after.pop(0) if outer.cut_after else None
                sent = 0
                try:
                    for i in range(0, len(chunk), 16384):
                        if cut is not None and sent >= cut:
                            self.connection.close()
                            return
                        piece = chunk[i:i + 16384]
                        self.wfile.write(piece)
                        sent += len(piece)
                        if outer.delay:
                            time.sleep(outer.delay)
                except OSError:
                    pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/audio"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def drain(source, seconds: float = 30.0) -> list[bytes]:
    """Todo lo que da una fuente, sin ritmo. ``None`` cuenta como espera."""
    frames, end = [], time.monotonic() + seconds
    while time.monotonic() < end:
        data = source.try_read()
        if data is None:
            time.sleep(0.002)
            continue
        if not data:
            return frames
        frames.append(data)
    raise AssertionError("la fuente no terminó nunca")


def loud(frame: bytes) -> bool:
    return audioop.rms(frame, 2) > 300


@unittest.skipUnless(HAS_FFMPEG, "falta ffmpeg")
class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.cache = ap.AudioCache(self.dir / "cache")
        self.sources: list = []

    def tearDown(self) -> None:
        for source in self.sources:
            source.cleanup()
        self.cache.shutdown()
        time.sleep(0.05)
        shutil.rmtree(self.dir, ignore_errors=True)

    def own(self, source):
        self.sources.append(source)
        return source

    def file(self, name: str, data: bytes) -> Path:
        path = self.dir / name
        path.write_bytes(data)
        return path

    def info(self, url: str, size: int | None = None) -> Path:
        path = self.dir / "info.json"
        path.write_text(json.dumps({"id": "video123456", "formats": [{
            "url": url.replace("http://", "https://"), "protocol": "https", "acodec": "opus", "vcodec": "none",
            "abr": 130, "ext": "webm", "filesize": size, "http_headers": {"User-Agent": "prueba"},
        }]}))
        return path

    def plain_http(self):
        """El servidor de pruebas no tiene TLS."""
        real = ap.pick_direct_format

        def pick(info):
            picked = real(info)
            return picked and dataclasses.replace(picked, url=picked.url.replace("https://", "http://"))

        return patch.object(ap, "pick_direct_format", pick)

    def fake_ytdlp(self, script: str):
        path = self.file("ytdlp.py", script.encode())
        return patch.object(ap, "ytdlp_command", lambda **kw: [sys.executable, str(path)])


class TestArchivo(Base):
    def test_suena_entero(self) -> None:
        source = self.own(ap.FileSource(self.file("a.webm", tone(2.0))))
        frames = drain(source)
        self.assertAlmostEqual(len(frames), 100, delta=2)
        self.assertTrue(all(len(f) == ap.FRAME for f in frames))
        self.assertTrue(loud(frames[20]))
        self.assertFalse(source.broken)

    def test_empezar_a_mitad(self) -> None:
        source = self.own(ap.FileSource(self.file("a.webm", tone(3.0)), offset=2.0))
        self.assertAlmostEqual(len(drain(source)), 50, delta=3)

    def test_volumen(self) -> None:
        path = self.file("a.webm", tone(1.0))
        normal = drain(self.own(ap.FileSource(path)))
        soft = drain(self.own(ap.FileSource(path, volume=0.25)))
        self.assertAlmostEqual(audioop.rms(soft[20], 2) / audioop.rms(normal[20], 2), 0.25, delta=0.02)

    def test_filtro_que_acelera(self) -> None:
        path = self.file("a.webm", tone(2.5))
        frames = drain(self.own(ap.FileSource(path, audio_filter=ap.filter_graph("nightcore"))))
        self.assertAlmostEqual(len(frames), 100, delta=4)
        self.assertEqual(ap.expected_frames(2.5, 0, ap.filter_speed("nightcore")), 100)

    def test_archivo_roto_se_borra(self) -> None:
        path = self.file("roto.webm", b"esto no es audio" * 500)
        source = self.own(ap.FileSource(path))
        self.assertEqual(drain(source), [])
        self.assertTrue(source.broken)
        self.assertFalse(path.exists())

    def test_cerrar_no_bloquea(self) -> None:
        source = ap.FileSource(self.file("a.webm", tone(20.0)))
        time.sleep(0.3)
        started = time.monotonic()
        source.cleanup()
        self.assertLess(time.monotonic() - started, 0.3)
        self.assertEqual(source.try_read(), b"")


class TestDescargaDirecta(Base):
    def test_se_oye_mientras_baja(self) -> None:
        server = Server(tone(20.0))
        server.delay = 0.02
        try:
            with self.plain_http():
                started = time.monotonic()
                self.cache.remember("video123456", "u", None, "x", info_file=self.info(server.url))
                source = self.own(ap.FollowSource(self.cache, "video123456"))
                while not source.ready():
                    self.assertLess(time.monotonic() - started, 3.0)
                    time.sleep(0.005)
                self.assertIsNone(self.cache.stored("video123456"), "todavía no ha terminado de bajar")
                frames = drain(source)
            self.assertAlmostEqual(len(frames), 1000, delta=4)
            self.assertFalse(source.broken)
            self.assertIsNotNone(self.cache.wait_stored("video123456", 5))
        finally:
            server.close()

    def test_una_sola_descarga_por_cancion(self) -> None:
        server = Server(tone(5.0))
        try:
            with self.plain_http():
                info = self.info(server.url)
                self.assertTrue(self.cache.remember("video123456", "u", None, "x", info_file=info))
                self.assertFalse(self.cache.remember("video123456", "u", None, "x", info_file=info))
                self.assertIsNotNone(self.cache.wait_stored("video123456", 5))
                self.assertFalse(self.cache.remember("video123456", "u", None, "x", info_file=info))
            self.assertEqual(self.cache.stored("video123456").read_bytes(), server.body)
        finally:
            server.close()

    def test_un_corte_de_red_sigue_por_donde_iba(self) -> None:
        server = Server(tone(30.0))
        server.cut_after = [100_000, 60_000]
        try:
            with self.plain_http():
                self.cache.remember("video123456", "u", None, "x", info_file=self.info(server.url))
                path = self.cache.wait_stored("video123456", 15)
            self.assertIsNotNone(path)
            self.assertEqual(path.read_bytes(), server.body, "el archivo tiene que quedar intacto")
            self.assertTrue(any(not r.startswith("bytes=0-") for r in server.requests))
        finally:
            server.close()

    def test_el_anuncio_de_youtube_se_espera_probando(self) -> None:
        """YouTube da 403 hasta que pasaría el anuncio: no es un fallo, es «todavía no»."""
        server = Server(tone(3.0))
        server.fail_codes = [403, 403, 403]
        try:
            with self.plain_http(), self.fake_ytdlp("import sys; sys.exit(1)"):
                started = time.monotonic()
                self.cache.remember("video123456", "u", None, "x", info_file=self.info(server.url))
                source = self.own(ap.FollowSource(self.cache, "video123456"))
                frames = drain(source)
            self.assertAlmostEqual(len(frames), 150, delta=3)
            self.assertLess(time.monotonic() - started, 4.0)
            self.assertEqual(len(server.requests), 4)
        finally:
            server.close()

    def test_si_youtube_dice_que_no_se_baja_con_ytdlp(self) -> None:
        server = Server(tone(3.0))
        server.fail_codes = [404]
        good = self.file("bueno.webm", tone(3.0))
        script = f"import sys; sys.stdout.buffer.write(open({str(good)!r},'rb').read())"
        try:
            with self.plain_http(), self.fake_ytdlp(script):
                self.cache.remember("video123456", "u", None, "x", info_file=self.info(server.url))
                source = self.own(ap.FollowSource(self.cache, "video123456"))
                frames = drain(source)
            self.assertAlmostEqual(len(frames), 150, delta=3)
            self.assertFalse(source.broken)
        finally:
            server.close()

    def test_403_a_mitad_sigue_por_el_mismo_segundo(self) -> None:
        """Se agota la dirección con la canción sonando: se reinicia la bajada y no se repite ni salta nada."""
        body = tone(40.0)
        server = Server(body)
        server.delay = 0.01
        server.fail_codes = [0, 403]  # el primer trozo va bien; el segundo, no
        good = self.file("bueno.webm", body)
        script = f"import sys; sys.stdout.buffer.write(open({str(good)!r},'rb').read())"
        try:
            with self.plain_http(), self.fake_ytdlp(script):
                self.cache.remember("video123456", "u", None, "x", info_file=self.info(server.url))
                source = self.own(ap.FollowSource(self.cache, "video123456"))
                frames = drain(source, 60)
            self.assertAlmostEqual(len(frames), 2000, delta=12)
            self.assertFalse(source.broken)
            quiet = sum(1 for f in frames[5:-5] if not loud(f))
            self.assertLessEqual(quiet, 4, "no puede haber huecos en medio")
        finally:
            server.close()

    def test_si_todo_falla_se_sabe_por_que(self) -> None:
        with self.fake_ytdlp("import sys; sys.stderr.write('ERROR: Video unavailable'); sys.exit(1)"), patch.object(ap.time, "sleep", lambda s: None):
            self.cache.remember("video123456", "u", None, "x")
            source = self.own(ap.FollowSource(self.cache, "video123456"))
            end = time.monotonic() + 20
            while source.alive() and time.monotonic() < end:
                source.try_read()
        self.assertTrue(source.broken)
        self.assertIn("Video unavailable", source.error_text)

    def test_si_no_se_puede_guardar_se_oye_en_streaming(self) -> None:
        good = self.file("bueno.webm", tone(2.0))
        with self.fake_ytdlp("import sys; sys.exit(1)"), patch.object(ap.time, "sleep", lambda s: None):
            self.cache.remember("video123456", "u", None, "x")
            source = self.own(ap.FollowSource(self.cache, "video123456", fallback=lambda pos: ap.FileSource(good, offset=pos)))
            deadline = time.monotonic() + 15
            frames = []
            while time.monotonic() < deadline:
                data = source.try_read()
                if data == b"":
                    break
                if data:
                    frames.append(data)
        self.assertAlmostEqual(len(frames), 100, delta=3)

    def test_saltar_cancela_la_descarga(self) -> None:
        server = Server(tone(60.0))
        server.delay = 0.05
        cache = ap.AudioCache(self.dir / "rolling", rolling=True)
        try:
            with self.plain_http():
                cache.remember("video123456", "u", None, "x", info_file=self.info(server.url))
                source = self.own(ap.FollowSource(cache, "video123456"))
                time.sleep(0.3)
                cache.retain({"otra1234567"})
                self.assertFalse(cache.pending("video123456"))
                source.cleanup()
                time.sleep(0.3)
            self.assertEqual([p.name for p in (self.dir / "rolling").iterdir()], [])
        finally:
            cache.shutdown()
            server.close()


class TestFicha(unittest.TestCase):
    def test_elige_opus_y_no_video(self) -> None:
        fmt = lambda **kw: {"url": "https://x/" + kw["format_id"], "protocol": "https", "vcodec": "none", **kw}  # noqa: E731
        info = {"formats": [
            fmt(format_id="140", acodec="mp4a.40.2", abr=130, ext="m4a"),
            fmt(format_id="249", acodec="opus", abr=50, ext="webm"),
            fmt(format_id="251", acodec="opus", abr=135, ext="webm", filesize=1000),
            fmt(format_id="18", acodec="mp4a", vcodec="avc1", abr=96, ext="mp4"),
        ]}
        picked = ap.pick_direct_format(info)
        self.assertEqual((picked.url, picked.size, picked.ext), ("https://x/251", 1000, "webm"))

    def test_sin_audio_directo(self) -> None:
        self.assertIsNone(ap.pick_direct_format({"formats": [{"url": "https://x", "protocol": "m3u8_native", "acodec": "opus", "vcodec": "none"}]}))
        self.assertIsNone(ap.pick_direct_format({"is_live": True, "formats": []}))
        self.assertIsNone(ap.pick_direct_format(None))

    def test_cuanto_hace_esperar_el_anuncio(self) -> None:
        fmt = {"url": "https://x", "protocol": "https", "acodec": "opus", "vcodec": "none", "available_at": time.time() + 12}
        self.assertAlmostEqual(ap.announced_wait({"formats": [fmt]}), 12, delta=1)
        self.assertEqual(ap.announced_wait({"formats": [{**fmt, "available_at": None}]}), 0)

    def test_errores_definitivos_y_cookies(self) -> None:
        self.assertTrue(ap.is_permanent("ERROR: Private video"))
        self.assertFalse(ap.is_permanent("Requested format is not available. Use --list-formats"), "un directo no es un vídeo borrado")
        self.assertFalse(ap.is_permanent("HTTP Error 429"))
        self.assertTrue(ap.needs_login("Sign in to confirm you're not a bot"))
        self.assertFalse(ap.needs_login("Sign in to confirm your age"))

    def test_guardar_y_caducar(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            store = ap.InfoStore(folder)
            soon = int(time.time() + 3 * 3600)
            info = {"id": "video123456", "formats": [{"url": f"https://x/?expire={soon}", "acodec": "opus"}]}
            self.assertIsNotNone(store.put(info))
            self.assertEqual(store.load("video123456")["id"], "video123456")
            with patch.object(ap.time, "time", lambda: soon + 10):
                self.assertIsNone(store.get("video123456"))


class Scripted:
    """Una fuente que da lo que se le diga: paquetes, esperas (None) o final (b'')."""

    def __init__(self, items, *, broken: bool = False) -> None:
        self.items = list(items)
        self.volume = 1.0
        self.closed = False
        self.broken = broken
        self.error_text = "se rompió" if broken else ""

    def try_read(self):
        return self.items.pop(0) if self.items else b""

    def ready(self) -> bool:
        return bool(self.items) and self.items[0] is not None

    def alive(self) -> bool:
        return bool(self.items)

    def cleanup(self) -> None:
        self.closed = True


def frame(level: int) -> bytes:
    return level.to_bytes(2, "little", signed=True) * (ap.FRAME // 2)


class TestEncadenado(unittest.TestCase):
    def setUp(self) -> None:
        self.changes = 0
        self.broken: list[str] = []
        self.bridge = ap.BridgeSource(self._changed, self.broken.append)

    def _changed(self) -> None:
        self.changes += 1

    def test_sin_hueco_entre_canciones(self) -> None:
        a, b = frame(1000), frame(2000)
        self.bridge.use(Scripted([a] * 5), 5)
        self.bridge.prime(Scripted([b] * 5), 5)
        out = [self.bridge.read() for _ in range(10)]
        self.assertEqual(out, [a] * 5 + [b] * 5)
        self.assertEqual(self.changes, 1)
        self.assertEqual(self.bridge.played, 5)
        self.assertEqual(self.bridge.read(), b"")

    def test_sin_audio_manda_silencio_y_no_avanza(self) -> None:
        a = frame(1000)
        self.bridge.use(Scripted([a, None, None, a]), 100)
        out = [self.bridge.read() for _ in range(4)]
        self.assertEqual(out, [a, ap.SILENCE, ap.SILENCE, a])
        self.assertEqual(self.bridge.played, 2)

    def test_si_se_rompe_avisa_y_espera_a_que_la_reabran(self) -> None:
        a, b = frame(1000), frame(3000)
        self.bridge.use(Scripted([a] * 3, broken=True), 5000)
        self.bridge.prime(Scripted([b] * 9), 9)
        out = [self.bridge.read() for _ in range(6)]
        self.assertEqual(out[:3], [a] * 3)
        self.assertEqual(out[3:], [ap.SILENCE] * 3, "no debe saltar a la siguiente")
        self.assertEqual(self.broken, ["se rompió"])
        self.assertEqual(self.changes, 0)
        self.bridge.use(Scripted([a] * 2), 4990)
        self.assertEqual(self.bridge.read(), a)

    def test_si_nadie_la_reabre_sigue_con_la_siguiente(self) -> None:
        a, b = frame(1000), frame(3000)
        self.bridge.use(Scripted([a], broken=True), 5000)
        self.bridge.prime(Scripted([b] * 3), 3)
        self.assertEqual(self.bridge.read(), a)
        self.assertEqual(self.bridge.read(), ap.SILENCE)
        self.bridge._broken_at -= 60
        self.assertEqual(self.bridge.read(), b)
        self.assertEqual(self.changes, 1)

    def test_rota_al_final_no_se_reabre(self) -> None:
        a, b = frame(1000), frame(3000)
        self.bridge.use(Scripted([a] * 100, broken=True), 120)
        self.bridge.prime(Scripted([b] * 3), 3)
        out = [self.bridge.read() for _ in range(101)]
        self.assertEqual(out[-1], b)
        self.assertEqual(self.broken, [])

    def test_rota_y_sin_siguiente_deja_el_error(self) -> None:
        bridge = ap.BridgeSource(self._changed)
        bridge.use(Scripted([frame(1)], broken=True), 5000)
        bridge.read()
        self.assertEqual(bridge.read(), b"")
        self.assertIn("se rompió", str(bridge._current_error))

    def test_fundido(self) -> None:
        self.bridge.crossfade = 0.1  # 5 paquetes
        self.bridge.use(Scripted([frame(8000)] * 20), 20)
        self.bridge.prime(Scripted([frame(8000)] * 20), 20)
        out = [self.bridge.read() for _ in range(30)]
        self.assertTrue(all(audioop.rms(f, 2) > 4000 for f in out))
        self.assertEqual(self.changes, 1)
        self.assertFalse(self.bridge.fading)

    def test_saltar_con_la_siguiente_lista(self) -> None:
        a, b = frame(1000), frame(2000)
        first = Scripted([a] * 500)
        self.bridge.use(first, 500)
        self.bridge.prime(Scripted([b] * 5), 5)
        self.assertEqual(self.bridge.read(), a)
        self.assertTrue(self.bridge.advance_now())
        self.assertEqual(self.bridge.read(), b)
        self.assertEqual(self.changes, 1)
        time.sleep(0.05)
        self.assertTrue(first.closed)

    def test_cambiar_de_cancion_mientras_se_lee(self) -> None:
        a, b = frame(1000), frame(2000)
        bridge = self.bridge

        class Swapping(Scripted):
            def try_read(self_inner):
                bridge.use(Scripted([b] * 3), 3)
                return a

        bridge.use(Swapping([a]), 10)
        self.assertEqual(bridge.read(), ap.SILENCE)
        self.assertEqual(bridge.played, 0)
        self.assertEqual(bridge.read(), b)

    def test_volumen_en_las_dos(self) -> None:
        one, two = Scripted([frame(1)]), Scripted([frame(1)])
        self.bridge.use(one, 1)
        self.bridge.prime(two, 1)
        self.bridge.volume = 0.4
        self.assertEqual((one.volume, two.volume), (0.4, 0.4))


if __name__ == "__main__":
    unittest.main()
