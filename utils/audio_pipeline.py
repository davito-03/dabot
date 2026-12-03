"""Del enlace al sonido: descarga, decodificación y encadenado de canciones.

Lo comparten Dabot (``utils.audio_pipeline``) y los Dabot's DJ (montado en
``/app/audio_pipeline.py``). Ideas en las que se apoya:

- **Una descarga por canción.** Se baja entera a disco, a toda velocidad, y se oye mientras baja.
  Antes cada canción se pedía dos veces a YouTube y una de las conexiones quedaba frenada al ritmo
  de la música, que es justo lo que YouTube acaba cortando.
- **Sin otro proceso para bajar.** Con la ficha de yt-dlp ya extraída, el audio se pide con una
  petición normal: 0,1 s hasta el primer byte, frente a 1,5-5 s lanzando otro yt-dlp. Si esa
  petición falla, se baja con yt-dlp como siempre.
- **El hilo de audio no espera a nadie.** Si falta audio se manda silencio y la canción no avanza.
- **Un corte no salta la canción.** Se reintenta y se sigue por el mismo segundo.
"""

from __future__ import annotations

import audioop
import http.client
import json
import logging
import math
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import discord
from discord.opus import Encoder

log = logging.getLogger("audio_pipeline")

FRAME = Encoder.FRAME_SIZE
FRAME_SECONDS = Encoder.FRAME_LENGTH / 1000.0
SILENCE = b"\x00" * FRAME
# Colchón de audio ya decodificado: 10 segundos.
BUFFER_FRAMES = 500
# Con esto ya se puede empezar a sonar (0,2 s).
PREBUFFER_FRAMES = 10
# Sin audio nuevo durante este tiempo a mitad de canción, la fuente se da por muerta. Al empezar
# se espera más: con algunos vídeos YouTube no entrega el audio hasta que pasaría el anuncio.
STALL_SECONDS = 20.0
START_SECONDS = 45.0
# Si una canción se corta, lo que se espera a que la reabran antes de pasar a la siguiente.
BROKEN_HOLD_SECONDS = 12.0
# Margen para dejar abierta la siguiente canción antes del cambio.
PRIME_AHEAD = 12.0
MAX_GAP_FRAMES = int(START_SECONDS / FRAME_SECONDS)
# Más largo que esto no se guarda en disco: se escucha en streaming.
MAX_CACHED_SECONDS = 2 * 3600

FILTERS: dict[str, Optional[str]] = {
    "off": None,
    "bassboost": "bass=g=8:f=110:w=0.6",
    "nightcore": "asetrate=48000*1.25,aresample=48000",
    "vaporwave": "asetrate=44100*0.8,aresample=48000",
    "8d": "apulsator=hz=0.08",
}
# El filtro cambia el tono y, con él, lo que dura el audio respecto a la ficha.
_SPEED = {"nightcore": 1.25, "vaporwave": 35280 / 48000}


# ------------------------------------------------------------------------ utilidades


def filter_speed(name: Optional[str]) -> float:
    return _SPEED.get(name or "off", 1.0)


def filter_graph(name: Optional[str]) -> Optional[str]:
    return FILTERS.get(name or "off")


def expected_frames(duration: Optional[float], offset: float, speed: float) -> Optional[int]:
    """Cuántos paquetes de 20 ms va a durar el audio que de verdad se oye."""
    if not duration or duration <= 0 or speed <= 0:
        return None
    seconds = max(0.0, (float(duration) - max(0.0, offset)) / speed)
    if seconds <= 0:
        return None
    return max(1, int(round(seconds / FRAME_SECONDS)))


def fade_gains(progress: float) -> tuple[float, float]:
    """Volumen de la canción que se va y de la que entra. Curva de igual potencia."""
    bounded = max(0.0, min(1.0, progress))
    angle = bounded * math.pi / 2
    return math.cos(angle), math.sin(angle)


def mix_frames(outgoing: bytes, incoming: bytes, gain_out: float, gain_in: float) -> bytes:
    if gain_in == 0:
        return outgoing if gain_out == 1 else audioop.mul(outgoing, 2, max(0.0, gain_out))
    if gain_out == 0:
        return incoming if gain_in == 1 else audioop.mul(incoming, 2, max(0.0, gain_in))
    size = min(len(outgoing), len(incoming))
    size -= size % 2
    if size <= 0:
        return SILENCE
    quiet_out = audioop.mul(outgoing[:size], 2, max(0.0, gain_out))
    quiet_in = audioop.mul(incoming[:size], 2, max(0.0, gain_in))
    return audioop.add(quiet_out, quiet_in, 2)


def safe_video_id(video_id: Optional[str]) -> Optional[str]:
    if not video_id or not 6 <= len(video_id) <= 32:
        return None
    allowed = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
    return video_id if all(char in allowed for char in video_id) else None


def watch_url(video_id: str, url: Optional[str] = None) -> str:
    """El enlace que hay que bajar: una sola canción.

    De YouTube se usa siempre el vídeo suelto (un mix con ``list=RD…`` no se baja entero). Lo que
    venga de otra web (SoundCloud, un mp3…) se deja como está.
    """
    if url and url.startswith(("http://", "https://")):
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if not (host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com")):
            return url
    return f"https://www.youtube.com/watch?v={video_id}"


def _reap(processes: tuple[subprocess.Popen, ...]) -> None:
    for process in processes:
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()


def _kill(processes: tuple[subprocess.Popen, ...]) -> None:
    """Corta los procesos ya y los recoge aparte: quien llama no espera."""
    for process in processes:
        if process.poll() is None:
            process.kill()
    if processes:
        threading.Thread(target=_reap, args=(processes,), name="audio-reap", daemon=True).start()


def _last_lines(chunks: list[bytes], limit: int = 300) -> str:
    raw = b"".join(chunks).decode(errors="replace").strip()
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    return " ".join(lines[-4:])[:limit]


def ytdlp_command(
    *,
    cookies: Optional[str] = None,
    remote_components: Optional[str] = None,
    impersonate: bool = True,
) -> list[str]:
    command = [
        sys.executable, "-m", "yt_dlp",
        "-f", "bestaudio[acodec=opus]/bestaudio[ext=m4a]/bestaudio/best",
        "--no-playlist", "--quiet", "--no-warnings", "--no-progress",
        "--retries", "3", "--fragment-retries", "3", "--socket-timeout", "15", "--force-ipv4",
    ]
    if impersonate:
        command.extend(["--impersonate", "chrome"])
    if shutil.which("node"):
        command.extend(["--js-runtimes", "node"])
    if remote_components:
        command.extend(["--remote-components", remote_components])
    if cookies:
        command.extend(["--cookies", cookies])
    return command


# --------------------------------------------------------------------- fuentes de audio


class PcmSource(discord.AudioSource):
    """FFmpeg por un lado y una cola de paquetes de 20 ms por el otro.

    ``try_read`` nunca bloquea: un paquete, ``None`` si todavía no hay, o ``b""`` si se acabó.
    """

    live = False

    def __init__(self, *, volume: float = 1.0) -> None:
        self._volume = max(0.0, min(float(volume), 2.0))
        self._current_error: Optional[Exception] = None
        self._closed = False
        self._eof = False
        self._filled = False  # el decodificador terminó: ya no entrará nada más
        self._frames: "queue.Queue[bytes]" = queue.Queue(maxsize=BUFFER_FRAMES)
        self._processes: list[subprocess.Popen] = []
        self._stderr: list[bytes] = []
        self._waiting_since: Optional[float] = None
        self._spawn_lock = threading.Lock()
        self.frames_in = 0
        self.frames_out = 0

    # ---- lo que usa el reproductor
    @property
    def volume(self) -> float:
        return self._volume

    @volume.setter
    def volume(self, value: float) -> None:
        self._volume = max(0.0, min(float(value), 2.0))

    def try_read(self) -> Optional[bytes]:
        if self._eof:
            return b""
        try:
            data = self._frames.get_nowait()
        except queue.Empty:
            if self._closed or (self._filled and self._frames.empty()):
                self._eof = True
                return b""
            return None
        self.frames_out += 1
        if self._volume != 1.0:
            data = audioop.mul(data, 2, self._volume)
        return data

    def read(self) -> bytes:
        data = self.try_read()
        if data is not None:
            self._waiting_since = None
            return data
        now = time.monotonic()
        if self._waiting_since is None:
            self._waiting_since = now
        elif now - self._waiting_since > (STALL_SECONDS if self.frames_out else START_SECONDS):
            self._current_error = self._current_error or RuntimeError("no llegó audio a tiempo")
            self._eof = True
            return b""
        return SILENCE

    def ready(self) -> bool:
        """¿Tiene ya colchón para sonar sin cortes?"""
        if self._eof:
            return False
        waiting = self._frames.qsize()
        return waiting >= PREBUFFER_FRAMES or (self._filled and waiting > 0)

    def alive(self) -> bool:
        if self._eof or self._closed:
            return False
        return not self._filled or not self._frames.empty()

    @property
    def broken(self) -> bool:
        """Se acabó por un fallo, no porque terminara la canción."""
        return self._current_error is not None

    @property
    def error_text(self) -> str:
        return str(self._current_error or "")

    def cleanup(self) -> None:
        with self._spawn_lock:
            if self._closed:
                return
            self._closed = True
            self._eof = True
            processes = tuple(self._processes)
            self._processes = []
        # Matar FFmpeg desbloquea al hilo que lee; el tubo lo cierra él.
        _kill(processes)
        while True:
            try:
                self._frames.get_nowait()
            except queue.Empty:
                break

    # ---- por dentro
    def _track(self, process: subprocess.Popen) -> bool:
        """Apunta un proceso para poder matarlo. ``False`` si la fuente ya se cerró."""
        with self._spawn_lock:
            if not self._closed:
                self._processes.append(process)
                return True
        _kill((process,))
        return False

    def _drain(self, pipe: Any) -> None:
        if pipe is None:
            return

        def reader() -> None:
            try:
                data = pipe.read()
                if data:
                    self._stderr.append(data)
            except Exception:
                return

        threading.Thread(target=reader, name="audio-stderr", daemon=True).start()

    def _put(self, data: bytes) -> bool:
        while not self._closed:
            try:
                self._frames.put(data, timeout=0.2)
                self.frames_in += 1
                return True
            except queue.Full:
                continue
        return False

    def _pump(self, stdout: Any) -> bool:
        """Pasa el PCM de FFmpeg a la cola. ``True`` si llegó al menos un paquete."""
        got = False
        pending = b""
        while not self._closed:
            try:
                piece = stdout.read(FRAME - len(pending))
            except (OSError, ValueError):
                break
            if not piece:
                break
            pending += piece
            if len(pending) < FRAME:
                continue
            if not self._put(pending):
                return got
            got = True
            pending = b""
        if pending and not self._closed and got:
            # El último trozo de la canción, completado con silencio.
            self._put(pending + b"\x00" * (FRAME - len(pending)))
        return got

    def _finish(self) -> None:
        self._filled = True

    @staticmethod
    def _ffmpeg(
        source: str,
        *,
        before: Optional[list[str]] = None,
        after: Optional[list[str]] = None,
        audio_filter: Optional[str] = None,
        stdin: Any = subprocess.DEVNULL,
    ) -> subprocess.Popen:
        resample = "aresample=48000,aformat=sample_fmts=s16:channel_layouts=stereo"
        graph = f"{audio_filter},{resample}" if audio_filter else resample
        command = ["ffmpeg", "-hide_banner", "-loglevel", "error"]
        if source != "pipe:0":
            command.append("-nostdin")
        command += [*(before or []), "-i", source, *(after or []), "-vn", "-sn", "-dn", "-af", graph]
        command += ["-f", "s16le", "-ar", "48000", "-ac", "2", "pipe:1"]
        return subprocess.Popen(command, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


class FileSource(PcmSource):
    """Una canción que ya está entera en el disco."""

    def __init__(
        self,
        path: Path | str,
        *,
        offset: float = 0.0,
        audio_filter: Optional[str] = None,
        volume: float = 1.0,
    ) -> None:
        super().__init__(volume=volume)
        self._path = Path(path)
        before = ["-ss", f"{offset:.2f}"] if offset > 0.4 else []
        process = self._ffmpeg(str(path), before=before, audio_filter=audio_filter)
        self._track(process)
        self._drain(process.stderr)
        threading.Thread(target=self._fill, args=(process, offset), name="file-pcm", daemon=True).start()

    def _fill(self, process: subprocess.Popen, offset: float) -> None:
        try:
            got = self._pump(process.stdout)
            code = process.wait() if not self._closed else 0
            if not self._closed and (not got or code not in (0, None)):
                time.sleep(0.05)  # deja que llegue el mensaje de FFmpeg
                detail = _last_lines(self._stderr)
                self._current_error = RuntimeError(detail or f"FFmpeg terminó con {code}")
                if not got and offset <= 0.4:
                    log.info("El archivo guardado no suena, lo quito: %s", self._path.name)
                    try:
                        self._path.unlink()
                    except OSError:
                        pass
        finally:
            self._finish()


class FollowSource(PcmSource):
    """Una canción que todavía se está bajando: se oye según llega.

    Si la descarga se rompe y la caché la reinicia, sigue por el mismo segundo.
    """

    def __init__(
        self,
        cache: "AudioCache",
        video_id: str,
        *,
        offset: float = 0.0,
        audio_filter: Optional[str] = None,
        speed: float = 1.0,
        volume: float = 1.0,
        fallback: Optional[Callable[[float], "PcmSource"]] = None,
    ) -> None:
        super().__init__(volume=volume)
        self._cache = cache
        self._video_id = video_id
        self._offset = offset
        self._filter = audio_filter
        self._speed = speed if speed > 0 else 1.0
        self._fallback = fallback
        threading.Thread(target=self._run, name="follow-pcm", daemon=True).start()

    def _position(self) -> float:
        return self._offset + self.frames_in * FRAME_SECONDS * self._speed

    def _run(self) -> None:
        try:
            attempts = 0
            last: Optional[Partial] = None
            while not self._closed and attempts < 4:
                stored = self._cache.stored(self._video_id)
                if stored is not None:
                    if self._play_file(stored):
                        return
                    attempts += 1
                    continue
                part = self._cache.partial(self._video_id, after=last, timeout=25.0)
                if part is None:
                    if self._cache.stored(self._video_id) is not None:
                        continue
                    break
                last = part
                attempts += 1
                if self._play_partial(part):
                    return
            if not self._closed:
                self._give_up()
        except Exception as exc:
            log.exception("Falló la lectura de %s", self._video_id)
            self._current_error = exc
        finally:
            self._finish()

    def _give_up(self) -> None:
        reason = self._cache.failure(self._video_id) or _last_lines(self._stderr) or "no se pudo bajar el audio"
        if self._fallback is None:
            self._current_error = RuntimeError(reason)
            return
        log.info("No pude seguir %s desde el disco (%s); paso a streaming", self._video_id, reason)
        source = self._fallback(self._position())
        try:
            while not self._closed:
                data = source.try_read()
                if data is None:
                    time.sleep(0.02)
                    continue
                if not data:
                    break
                if not self._put(data):
                    break
            if source.broken and not self._closed:
                self._current_error = RuntimeError(source.error_text)
        finally:
            source.cleanup()

    def _play_file(self, path: Path) -> bool:
        position = self._position()
        before = ["-ss", f"{position:.2f}"] if position > 0.05 else []
        process = self._ffmpeg(str(path), before=before, audio_filter=self._filter)
        if not self._track(process):
            return True
        self._drain(process.stderr)
        got = self._pump(process.stdout)
        if self._closed:
            return True
        code = process.wait()
        if code == 0:
            return True
        if not got and position <= 0.05:
            self._cache.drop(path)
        return False

    def _play_partial(self, part: "Partial") -> bool:
        """Da de comer a FFmpeg lo que va llegando. ``True`` si la canción terminó bien."""
        position = self._position()
        after = ["-ss", f"{position:.2f}"] if position > 0.05 else []
        process = self._ffmpeg("pipe:0", after=after, audio_filter=self._filter, stdin=subprocess.PIPE)
        if not self._track(process):
            return True
        self._drain(process.stderr)
        fed_all = threading.Event()

        def feeder() -> None:
            sink = process.stdin
            try:
                for chunk in part.chunks(lambda: self._closed):
                    sink.write(chunk)
                if part.state == "done":
                    fed_all.set()
            except (OSError, ValueError):
                pass
            finally:
                try:
                    sink.close()
                except (OSError, ValueError):
                    pass

        threading.Thread(target=feeder, name="follow-feed", daemon=True).start()
        self._pump(process.stdout)
        if self._closed:
            return True
        code = process.wait()
        return fed_all.is_set() and code == 0


class YTDLPSource(PcmSource):
    """Streaming con yt-dlp, sin pasar por el disco: directos y vídeos muy largos."""

    def __init__(
        self,
        url: str,
        *,
        offset: float = 0.0,
        audio_filter: Optional[str] = None,
        cookies: Optional[str] = None,
        remote_components: Optional[str] = None,
        volume: float = 1.0,
        info_file: Path | str | None = None,
    ) -> None:
        super().__init__(volume=volume)
        self._url = url
        self._offset = offset
        self._filter = audio_filter
        self._cookies = cookies
        self._remote = remote_components
        self._info_file = str(info_file) if info_file else None
        threading.Thread(target=self._run, name="ytdlp-pcm", daemon=True).start()

    def _run(self) -> None:
        try:
            if self._info_file and self._stream(use_info=True):
                return
            if self._closed or self.frames_in:
                if not self._closed and not self._current_error:
                    self._current_error = RuntimeError(_last_lines(self._stderr) or "se cortó el streaming")
                return
            self._stderr = []
            if not self._stream(use_info=False) and not self._closed:
                self._current_error = RuntimeError(_last_lines(self._stderr) or "YouTube no mandó audio")
        except Exception as exc:
            self._current_error = exc
        finally:
            self._finish()

    def _stream(self, *, use_info: bool) -> bool:
        command = ytdlp_command(cookies=self._cookies, remote_components=self._remote)
        command += ["-o", "-", "--no-part"]
        if self._offset > 0.4:
            command += ["--download-sections", f"*{self._offset:.2f}-inf"]
        command += ["--load-info-json", self._info_file] if use_info and self._info_file else [self._url]
        fetch = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if not self._track(fetch):
            return True
        decode = self._ffmpeg("pipe:0", audio_filter=self._filter, stdin=fetch.stdout)
        if not self._track(decode):
            return True
        if fetch.stdout is not None:
            fetch.stdout.close()
        self._drain(fetch.stderr)
        self._drain(decode.stderr)
        got = self._pump(decode.stdout)
        if self._closed:
            return True
        code = decode.wait()
        fetched = fetch.wait()
        return got and code == 0 and fetched == 0


class RadioSource(PcmSource):
    """Una emisora en directo. Si se cae, vuelve a conectar sola."""

    live = True

    def __init__(self, url: str, *, audio_filter: Optional[str] = None, volume: float = 1.0) -> None:
        super().__init__(volume=volume)
        self._url = url
        self._filter = audio_filter
        threading.Thread(target=self._run, name="radio-pcm", daemon=True).start()

    def _run(self) -> None:
        before = [
            "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_on_network_error", "1",
            "-reconnect_delay_max", "5", "-rw_timeout", "15000000",
            "-probesize", "128k", "-analyzeduration", "1M",
            "-user_agent", "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
        ]
        failures = 0
        try:
            while not self._closed and failures < 6:
                started = time.monotonic()
                process = self._ffmpeg(self._url, before=before, audio_filter=self._filter)
                if not self._track(process):
                    return
                self._drain(process.stderr)
                got = self._pump(process.stdout)
                if self._closed:
                    return
                _kill((process,))
                # Aguantó un rato: no cuenta como fallo seguido.
                failures = 0 if got and time.monotonic() - started > 60 else failures + 1
                log.info("La emisora se cortó (%s); vuelvo a conectar", _last_lines(self._stderr) or "sin detalle")
                self._stderr = []
                time.sleep(min(8.0, 0.5 * 2**failures))
            if not self._closed:
                self._current_error = RuntimeError("la emisora no responde")
        finally:
            self._finish()


# ---------------------------------------------------------------- encadenado de canciones


def _pull(source: Any) -> Optional[bytes]:
    """Un paquete, ``None`` si todavía no hay, ``b""`` si se acabó."""
    if source is None:
        return None
    pull = getattr(source, "try_read", None)
    return pull() if callable(pull) else source.read()


def _is_ready(source: Any) -> bool:
    if source is None:
        return False
    ready = getattr(source, "ready", None)
    return bool(ready()) if callable(ready) else True


class BridgeSource(discord.AudioSource):
    """Une una canción con la siguiente sin parar el reproductor de Discord.

    La siguiente se engancha cuando ya tiene audio. Con fundido se mezclan el final de una y el
    principio de la otra; sin él, el corte es inmediato. Mientras falte audio se manda silencio, y
    ese silencio no cuenta como canción: ``played`` son los paquetes que de verdad han sonado.
    """

    def __init__(
        self,
        on_transition: Callable[[], None],
        on_broken: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._on_transition = on_transition
        self._on_broken = on_broken
        self._lock = threading.Lock()
        self._current: Any = None
        self._next: Any = None
        self._next_frames: Optional[int] = None
        self.crossfade = 0.0
        self._volume = 1.0
        self._expected: Optional[int] = None
        self._played = 0
        self._fading = False
        self._fade_i = 0
        self._fade_len = 0
        self._transition_sent = False
        self._gap_frames = 0
        self._waited = 0  # paquetes de silencio seguidos esperando audio
        self._broken_at = 0.0  # cuándo se avisó de que la canción se cortó
        self._epoch = 0
        self._current_error: Optional[Exception] = None
        self.stalls = 0
        self.dead = False

    # ---- estado
    @property
    def volume(self) -> float:
        return self._volume

    @volume.setter
    def volume(self, value: float) -> None:
        self._volume = max(0.0, min(float(value), 2.0))
        with self._lock:
            sources = (self._current, self._next)
        for source in sources:
            if source is not None and hasattr(source, "volume"):
                source.volume = self._volume

    @property
    def live(self) -> bool:
        return bool(getattr(self._current, "live", False))

    @property
    def fading(self) -> bool:
        return self._fading

    @property
    def played(self) -> int:
        """Paquetes de la canción actual que ya han sonado."""
        return self._played

    @property
    def waiting(self) -> bool:
        """Está mandando silencio a la espera de audio."""
        return self._waited > 0

    def has_next(self) -> bool:
        with self._lock:
            return self._next is not None

    def next_ready(self) -> bool:
        with self._lock:
            nxt = self._next
        return _is_ready(nxt)

    def next_alive(self) -> bool:
        with self._lock:
            nxt = self._next
        if nxt is None:
            return False
        alive = getattr(nxt, "alive", None)
        return bool(alive()) if callable(alive) else True

    # ---- órdenes
    def use(self, source: Any, expected: Optional[int], *, keep_next: bool = False) -> None:
        """Sustituye lo que está sonando. Sirve para empezar, buscar o cambiar el filtro.

        Con ``keep_next`` no toca la siguiente: es para reabrir una canción que se cortó.
        """
        if hasattr(source, "volume"):
            source.volume = self._volume
        with self._lock:
            old_current, old_next = self._current, (None if keep_next else self._next)
            self._current = source
            if not keep_next:
                self._next = None
            self._expected = expected
            self._played = 0
            self._fading = False
            self._fade_i = self._fade_len = 0
            self._gap_frames = 0
            self._waited = 0
            self._broken_at = 0.0
            self._transition_sent = False
            self._current_error = None
            self._epoch += 1
            self.dead = False
        for old in (old_current, old_next):
            if old is not None and old is not source:
                old.cleanup()

    def prime(self, source: Any, expected: Optional[int]) -> None:
        """Deja la siguiente canción abierta por dentro, todavía sin mezclarla."""
        if hasattr(source, "volume"):
            source.volume = self._volume
        with self._lock:
            if self.dead or self._fading:
                rejected, previous = source, None
            else:
                rejected, previous = None, self._next
                self._next = source
                self._next_frames = expected
        if previous is not None and previous is not source:
            previous.cleanup()
        if rejected is not None:
            rejected.cleanup()

    def clear_next(self) -> None:
        with self._lock:
            if self._fading:
                return
            previous, self._next = self._next, None
            self._transition_sent = False
        if previous is not None:
            previous.cleanup()

    def advance_now(self, *, cut: bool = False) -> bool:
        """Pasa ya a la canción preparada. Con fundido, empieza la mezcla.

        ``cut`` corta en seco aunque haya fundido: es lo que toca cuando la siguiente todavía no
        tiene audio, porque un fundido contra silencio solo alarga la que se quiere quitar.
        """
        notify = False
        with self._lock:
            if self.dead or self._next is None:
                return False
            if self._fading and not cut:
                return True
            if self.crossfade <= 0 or cut:
                notify = not self._transition_sent
                self._swap_locked()
            else:
                self._fading = True
                self._fade_len = max(1, int(round(self.crossfade / FRAME_SECONDS)))
                self._fade_i = 0
                if not self._transition_sent:
                    self._transition_sent = True
                    notify = True
        if notify:
            self._notify()
        return True

    def cleanup(self) -> None:
        with self._lock:
            self.dead = True
            sources = (self._current, self._next)
            self._current = self._next = None
            self._epoch += 1
        for source in sources:
            if source is not None:
                source.cleanup()

    # ---- el hilo de audio
    def read(self) -> bytes:
        with self._lock:
            if self.dead or self._current is None:
                return b""
            epoch, current, nxt = self._epoch, self._current, self._next
            self._maybe_begin_fade_locked(nxt)
            fading = self._fading
        if fading:
            return self._read_fade(current, nxt, epoch)
        data = _pull(current)
        if data is None:
            return self._wait_current(epoch)
        with self._lock:
            if self._epoch != epoch:
                # Cambiaron de canción mientras se leía: este paquete ya no vale.
                return SILENCE if not self.dead else b""
            if data:
                self._played += 1
                self._waited = 0
                return data
        return self._ended(current, epoch)

    def _wait_current(self, epoch: int) -> bytes:
        """Falta audio de la canción actual: silencio, y la canción no avanza."""
        with self._lock:
            if self._epoch != epoch:
                return SILENCE
            self._waited += 1
            if self._waited == 10 and self._played:
                self.stalls += 1
                log.info("El audio se quedó sin colchón tras %.0f s de canción", self._played * FRAME_SECONDS)
            exhausted = self._waited * FRAME_SECONDS > (STALL_SECONDS if self._played else START_SECONDS)
            current = self._current
        if not exhausted:
            return SILENCE
        return self._ended(current, epoch, stalled=True)

    def _ended(self, current: Any, epoch: int, *, stalled: bool = False) -> bytes:
        """La canción actual no da más: por el final, o porque se cortó."""
        reason = "no llegó audio a tiempo" if stalled else str(getattr(current, "error_text", "") or "")
        broken = stalled or bool(getattr(current, "broken", False))
        with self._lock:
            if self._epoch != epoch or self.dead:
                return SILENCE if not self.dead else b""
            early = self._expected is None or self._played < self._expected - 150
            warn = broken and early and self._on_broken is not None
            if warn and not self._broken_at:
                self._broken_at = time.monotonic()
                notify = True
            else:
                notify = False
            hold = warn and time.monotonic() - self._broken_at < BROKEN_HOLD_SECONDS
        if notify:
            try:
                assert self._on_broken is not None
                self._on_broken(reason or "se cortó el audio")
            except Exception:
                log.exception("No pude avisar de que se cortó la canción")
        if hold:
            return SILENCE  # quien manda está reabriendo la canción por donde iba
        if broken and self._current_error is None and not self.has_next():
            self._current_error = RuntimeError(reason or "se cortó el audio")
        return self._handoff(epoch)

    def _handoff(self, epoch: int) -> bytes:
        with self._lock:
            if self._epoch != epoch or self.dead:
                return b"" if self.dead or self._current is None else SILENCE
            nxt = self._next
            if nxt is None:
                return b""
        incoming = _pull(nxt)
        if incoming is None:
            return self._wait_gap(epoch)
        if not incoming:
            # La siguiente venía vacía: que decida quien manda.
            self.clear_next()
            return b""
        self._notify_once()
        with self._lock:
            self._fade_i = 1
        return self._commit(incoming)

    def _maybe_begin_fade_locked(self, nxt: Any) -> None:
        if self._fading or nxt is None or self.crossfade <= 0 or self._expected is None:
            return
        fade_len = max(1, int(round(self.crossfade / FRAME_SECONDS)))
        if self._expected - self._played > fade_len or not _is_ready(nxt):
            return
        self._fading = True
        self._fade_len = fade_len
        self._fade_i = 0
        if not self._transition_sent:
            self._transition_sent = True
            self._notify()

    def _read_fade(self, current: Any, nxt: Any, epoch: int) -> bytes:
        outgoing = _pull(current)
        with self._lock:
            if self._epoch != epoch:
                return SILENCE if not self.dead else b""
            fade_i, fade_len = self._fade_i, max(1, self._fade_len)
        incoming = _pull(nxt)
        if outgoing == b"":
            if incoming:
                self._notify_once()
                return self._commit(incoming)
            if incoming == b"":
                with self._lock:
                    self._fading = False
                self.clear_next()
                return b""
            return self._wait_gap(epoch)
        mixed = mix_frames(outgoing or SILENCE, incoming or SILENCE, *fade_gains(fade_i / (fade_len - 1) if fade_len > 1 else 1.0))
        finished = False
        with self._lock:
            if self._epoch == epoch:
                self._fade_i += 1
                self._played += 1
                finished = self._fade_i >= self._fade_len
        if finished:
            self._commit(None)
        return mixed

    def _wait_gap(self, epoch: int) -> bytes:
        with self._lock:
            if self._epoch != epoch or self.dead:
                return SILENCE if not self.dead else b""
            self._gap_frames += 1
            if self._gap_frames > MAX_GAP_FRAMES:
                return b""
        return SILENCE

    def _commit(self, frame: Optional[bytes]) -> bytes:
        with self._lock:
            previous, incoming = self._current, self._next
            if incoming is None:
                return frame or b""
            self._current, self._next = incoming, None
            self._expected = self._next_frames
            self._played = max(self._fade_i, 1 if frame else 0)
            self._reset_locked()
        if previous is not None and previous is not incoming:
            threading.Thread(target=previous.cleanup, name="audio-cleanup", daemon=True).start()
        return frame if frame else SILENCE

    def _swap_locked(self) -> None:
        previous, incoming = self._current, self._next
        self._current, self._next = incoming, None
        self._expected = self._next_frames
        self._played = 0
        self._reset_locked()
        if previous is not None and previous is not incoming:
            threading.Thread(target=previous.cleanup, name="audio-cleanup", daemon=True).start()

    def _reset_locked(self) -> None:
        self._fading = False
        self._fade_i = 0
        self._gap_frames = 0
        self._waited = 0
        self._broken_at = 0.0
        self._current_error = None
        # El aviso de este cambio ya se mandó; el siguiente puede volver a avisar.
        self._transition_sent = False
        self._epoch += 1

    def _notify(self) -> None:
        try:
            self._on_transition()
        except Exception:
            log.exception("No pude avisar del cambio de canción")

    def _notify_once(self) -> None:
        with self._lock:
            if self._transition_sent:
                return
            self._transition_sent = True
        self._notify()


# --------------------------------------------------------------------- caché en disco

_AUDIO_EXT = {".webm", ".m4a", ".opus", ".ogg", ".mp3", ".mp4", ".mkv", ".aac", ".flac", ".wav", ".audio"}
# Una descarga a medias con más de estas horas se quedó colgada.
_PART_SECONDS = 12 * 3600


class Partial:
    """Una descarga en marcha: lo que ya está en el disco se puede ir leyendo."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.size = 0
        self.state = "running"  # running · done · failed
        self.reason = ""
        self._cond = threading.Condition()

    def grew(self, count: int) -> None:
        with self._cond:
            self.size += count
            self._cond.notify_all()

    def finish(self, path: Path) -> None:
        with self._cond:
            self.path = path
            self.state = "done"
            self._cond.notify_all()

    def fail(self, reason: str) -> None:
        with self._cond:
            if self.state == "running":
                self.state = "failed"
                self.reason = reason
            self._cond.notify_all()

    def chunks(self, cancelled: Callable[[], bool], block: int = 64 * 1024):
        """Los bytes según llegan. Termina al acabar la descarga, al fallar o al cancelar."""
        position = 0
        with open(self.path, "rb") as handle:
            while not cancelled():
                with self._cond:
                    while self.size <= position and self.state == "running" and not cancelled():
                        self._cond.wait(0.25)
                    available, state = self.size, self.state
                if available > position:
                    handle.seek(position)
                    data = handle.read(min(block, available - position))
                    if data:
                        position += len(data)
                        yield data
                        continue
                if state != "running":
                    return


class _Job:
    def __init__(self) -> None:
        self.cancelled = False
        self.process: Optional[subprocess.Popen] = None
        self.part: Optional[Partial] = None
        self.failure = ""


class AudioCache:
    """Canciones en disco. Una sola descarga por canción, y se pueden oír mientras bajan.

    En modo ``rolling`` solo quedan la que suena y la siguiente.
    """

    def __init__(
        self,
        root: Path | str,
        *,
        rolling: bool = False,
        remote_components: Optional[str] = None,
        cookie_file: Optional[Callable[[Optional[str]], Optional[str]]] = None,
    ) -> None:
        self.root = Path(root)
        self.rolling = rolling
        self.remote_components = remote_components
        self._cookie_file = cookie_file or (lambda source: source)
        self.enabled = False
        self._cond = threading.Condition()
        self._closed = False
        self._jobs: dict[str, _Job] = {}
        self._failures: dict[str, str] = {}
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            probe = self.root / ".write-ok"
            probe.write_text("ok", encoding="ascii")
            probe.unlink()
            self.enabled = True
        except OSError as exc:
            log.info("Sin caché de audio en %s: %s", self.root, exc)

    # ---- consultas
    def stored(self, video_id: Optional[str]) -> Optional[Path]:
        video_id = safe_video_id(video_id)
        if video_id is None or not self.enabled:
            return None
        best: Optional[Path] = None
        best_size = 1024  # menos que esto no es una canción
        try:
            for path in self.root.glob(video_id + ".*"):
                if ".part" in path.name or path.suffix.lower() not in _AUDIO_EXT:
                    continue
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                if size >= best_size:
                    best, best_size = path, size
        except OSError:
            return None
        return best

    def pending(self, video_id: Optional[str]) -> bool:
        video_id = safe_video_id(video_id)
        if video_id is None:
            return False
        with self._cond:
            return video_id in self._jobs

    def failure(self, video_id: Optional[str]) -> str:
        """Por qué falló la última descarga de esa canción."""
        with self._cond:
            return self._failures.get(video_id or "", "")

    def partial(self, video_id: str, *, after: Optional[Partial] = None, timeout: float = 20.0) -> Optional[Partial]:
        """La descarga en marcha de esa canción. Con ``after``, una posterior a esa."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                job = self._jobs.get(video_id)
                if job is None:
                    return None
                if job.part is not None and job.part is not after and job.part.state != "failed":
                    return job.part
                left = deadline - time.monotonic()
                if left <= 0 or self._closed:
                    return None
                self._cond.wait(min(left, 0.5))

    def wait_stored(self, video_id: Optional[str], timeout: float) -> Optional[Path]:
        """Espera a que termine la descarga que ya está en marcha."""
        video_id = safe_video_id(video_id)
        if video_id is None:
            return None
        deadline = time.monotonic() + max(0.0, timeout)
        with self._cond:
            while video_id in self._jobs and not self._closed:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self._cond.wait(min(left, 0.5))
        return self.stored(video_id)

    # ---- descargas
    def remember(
        self,
        video_id: Optional[str],
        url: str,
        cookies: Optional[str],
        label: str,
        delay: float = 0.0,
        info_file: Path | str | None = None,
    ) -> bool:
        """Empieza a guardar la canción. ``False`` si ya está o ya se está bajando."""
        video_id = safe_video_id(video_id)
        if video_id is None or not self.enabled or not url or self._closed:
            return False
        with self._cond:
            if video_id in self._jobs or self.stored(video_id) is not None:
                return False
            job = self._jobs[video_id] = _Job()
            self._failures.pop(video_id, None)
        threading.Thread(
            target=self._download,
            args=(job, video_id, url, cookies, label, max(0.0, delay), str(info_file) if info_file else None),
            name=f"cache-{video_id}",
            daemon=True,
        ).start()
        return True

    def retain(self, keep: set[str]) -> int:
        """En modo móvil borra lo que no sea la canción actual ni la siguiente."""
        if not self.rolling or not self.enabled:
            return 0
        wanted = {video_id for video_id in (safe_video_id(item) for item in keep) if video_id}
        with self._cond:
            for video_id in [video_id for video_id in self._jobs if video_id not in wanted]:
                self._cancel_locked(video_id)
        removed = 0
        try:
            entries = list(self.root.iterdir())
        except OSError as exc:
            log.info("No pude recortar la caché: %s", exc)
            return 0
        for path in entries:
            video_id = safe_video_id(path.name.split(".", 1)[0])
            if video_id is None or video_id in wanted or not path.is_file():
                continue
            if ".part" not in path.name and path.suffix.lower() not in _AUDIO_EXT:
                continue
            try:
                path.unlink()
                removed += 1
            except OSError:
                continue
        if removed:
            log.debug("Quité %s archivos que ya no son la actual ni la siguiente", removed)
        return removed

    def drop(self, path: Path) -> None:
        try:
            path.unlink()
        except OSError:
            pass

    def sweep(self, max_age: float) -> int:
        """Borra canciones sin usar desde hace ``max_age`` segundos (modo permanente)."""
        removed = 0
        now = time.time()
        try:
            for path in self.root.iterdir():
                if path.is_file() and now - path.stat().st_mtime > max_age:
                    path.unlink(missing_ok=True)
                    removed += 1
        except OSError as exc:
            log.debug("No pude limpiar la caché: %s", exc)
        return removed

    def sweep_incomplete(self) -> int:
        """Quita descargas a medias de hace horas. Las canciones guardadas no se tocan."""
        if not self.enabled:
            return 0
        removed = 0
        now = time.time()
        try:
            for path in list(self.root.iterdir()):
                if not path.is_file() or ".part" not in path.name:
                    continue
                if now - path.stat().st_mtime > _PART_SECONDS:
                    path.unlink(missing_ok=True)
                    removed += 1
        except OSError as exc:
            log.info("No pude revisar la caché: %s", exc)
        return removed

    def shutdown(self) -> None:
        with self._cond:
            self._closed = True
            for video_id in list(self._jobs):
                self._cancel_locked(video_id)
            self._cond.notify_all()

    def _cancel_locked(self, video_id: str) -> None:
        job = self._jobs.pop(video_id, None)
        if job is None:
            return
        job.cancelled = True
        if job.part is not None:
            job.part.fail("cancelada")
        if job.process is not None:
            _kill((job.process,))
        self._cond.notify_all()

    # ---- el hilo de cada descarga
    def _download(
        self,
        job: _Job,
        video_id: str,
        url: str,
        cookies: Optional[str],
        label: str,
        delay: float,
        info_file: Optional[str],
    ) -> None:
        started = time.monotonic()
        try:
            if delay:
                time.sleep(delay)
            if info_file and not job.cancelled and self._direct(job, video_id, info_file):
                log.info("Guardé en el disco: %s (%.1f s)", label, time.monotonic() - started)
                return
            for attempt in (1, 2):
                if job.cancelled or self._closed:
                    return
                if attempt == 2:
                    time.sleep(3)
                if self._with_ytdlp(job, video_id, watch_url(video_id, url), cookies):
                    log.info("Guardé en el disco con yt-dlp: %s (%.1f s)", label, time.monotonic() - started)
                    return
                if not job.cancelled:
                    log.info("No guardé %s (intento %s): %s", label, attempt, job.failure or "sin detalle")
        except Exception as exc:
            job.failure = f"{type(exc).__name__}: {exc}"
            log.exception("No pude guardar %s", label)
        finally:
            with self._cond:
                if job.part is not None:
                    job.part.fail(job.failure or "descarga interrumpida")
                if self._jobs.get(video_id) is job:
                    self._jobs.pop(video_id, None)
                if job.failure and not job.cancelled and self.stored(video_id) is None:
                    self._failures[video_id] = job.failure
                    while len(self._failures) > 200:
                        self._failures.pop(next(iter(self._failures)))
                self._cond.notify_all()

    def _open_part(self, job: _Job, video_id: str, ext: str) -> tuple[Partial, Any, Path]:
        final = self.root / f"{video_id}.{ext}"
        temporary = self.root / f"{video_id}.{ext}.part"
        handle = open(temporary, "wb")
        part = Partial(temporary)
        with self._cond:
            job.part = part
            self._cond.notify_all()
        return part, handle, final

    def _close_part(self, job: _Job, part: Partial, final: Path, minimum: int = 1024) -> bool:
        if job.cancelled or part.size < minimum:
            part.fail(job.failure or "descarga vacía")
            part.path.unlink(missing_ok=True)
            return False
        # Los bytes se pueden seguir leyendo por el descriptor ya abierto aunque cambie el nombre.
        os.replace(part.path, final)
        part.finish(final)
        with self._cond:
            self._cond.notify_all()
        return True

    def _direct(self, job: _Job, video_id: str, info_file: str) -> bool:
        """Pide el audio a YouTube por trozos, con la dirección que ya trae la ficha.

        YouTube responde 403 hasta que pasaría el anuncio. yt-dlp espera un tiempo fijo, de más;
        aquí se va probando, y suele dejar a los 2 segundos.
        """
        try:
            info = json.loads(Path(info_file).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            job.failure = f"ficha ilegible: {exc}"
            return False
        picked = pick_direct_format(info)
        if picked is None:
            return False
        total = picked.size
        if total and total > self._room():
            job.failure = "no cabe en la caché"
            return False
        now = time.time()
        patience = max(now + 6.0, min(picked.available_at + 3.0, now + 45.0))
        try:
            part, handle, final = self._open_part(job, video_id, picked.ext)
        except OSError as exc:
            job.failure = f"disco: {exc}"
            return False
        try:
            with handle:
                errors = 0
                step = 256 * 1024  # el primer trozo, corto: suena antes
                while not job.cancelled and not self._closed:
                    begin = part.size
                    if total is not None and begin >= total:
                        break
                    request = urllib.request.Request(
                        picked.url, headers={**picked.headers, "Range": f"bytes={begin}-{begin + step - 1}"}
                    )
                    try:
                        with _opener.open(request, timeout=10) as response:
                            if begin and response.status != 206:
                                raise OSError("el servidor no acepta seguir por donde iba")
                            total = _range_total(response, total, begin)
                            while not job.cancelled:
                                data = response.read(64 * 1024)
                                if not data:
                                    break
                                handle.write(data)
                                handle.flush()
                                part.grew(len(data))
                        if part.size == begin:
                            raise OSError("respuesta vacía")
                        errors = 0
                        step = 4 * 1024 * 1024
                        if total is None:
                            break
                    except urllib.error.HTTPError as exc:
                        if exc.code == 416 and begin:
                            break
                        if exc.code == 403 and not begin and time.time() < patience:
                            time.sleep(0.3)
                            continue
                        job.failure = f"YouTube respondió {exc.code}"
                        if exc.code in (401, 403, 404, 410):
                            break
                        errors += 1
                    except OSError as exc:
                        job.failure = f"corte de red: {exc}"
                        errors += 1
                    if errors:
                        if errors > 4:
                            break
                        time.sleep(min(3.0, 0.4 * 2**errors))
            complete = part.size > 0 and (total is None or part.size >= total)
            if complete and not job.cancelled:
                job.failure = ""
                return self._close_part(job, part, final)
            part.fail(job.failure or "descarga incompleta")
            part.path.unlink(missing_ok=True)
            if not job.cancelled:
                log.info("La descarga directa de %s falló (%s); pruebo con yt-dlp", video_id, job.failure or "incompleta")
            return False
        except OSError as exc:  # disco lleno, caché retirada…
            job.failure = f"disco: {exc}"
            part.fail(job.failure)
            part.path.unlink(missing_ok=True)
            return False

    def _with_ytdlp(self, job: _Job, video_id: str, url: str, cookies: Optional[str]) -> bool:
        """El camino largo: yt-dlp lo hace todo y aquí se guarda lo que va sacando."""
        command = ytdlp_command(
            cookies=self._cookie_file(cookies), remote_components=self.remote_components
        )
        command += ["--no-part", "-o", "-", url]
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with self._cond:
            job.process = process
        errors: list[bytes] = []
        drain = threading.Thread(target=lambda: errors.append(process.stderr.read()), daemon=True)
        drain.start()
        part, handle, final = self._open_part(job, video_id, "audio")
        try:
            with handle:
                while not job.cancelled and not self._closed:
                    data = process.stdout.read1(64 * 1024)  # type: ignore[union-attr]
                    if not data:
                        break
                    handle.write(data)
                    handle.flush()
                    part.grew(len(data))
            code = process.wait()
        except OSError as exc:
            _kill((process,))
            job.failure = f"disco: {exc}"
            part.fail(job.failure)
            part.path.unlink(missing_ok=True)
            return False
        finally:
            with self._cond:
                job.process = None
        drain.join(timeout=2)
        if code == 0 and self._close_part(job, part, final):
            job.failure = ""
            return True
        job.failure = _last_lines(errors, 180) or f"yt-dlp terminó con {code}"
        part.fail(job.failure)
        part.path.unlink(missing_ok=True)
        return False

    def _room(self) -> float:
        try:
            return shutil.disk_usage(self.root).free * 0.9
        except OSError:
            return float("inf")


class _IPv4Handler(urllib.request.HTTPSHandler):
    """YouTube ata la dirección del audio a la IP que pidió la ficha, que sale por IPv4.

    En una máquina con IPv6 la petición podría salir por ahí y YouTube la rechazaría siempre.
    """

    def https_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(
            http.client.HTTPSConnection, req, context=getattr(self, "_context", None), source_address=("0.0.0.0", 0)
        )


_opener = urllib.request.build_opener(_IPv4Handler())


def _range_total(response: Any, total: Optional[int], begin: int) -> Optional[int]:
    """Tamaño del archivo según ``Content-Range: bytes 0-99/12345``."""
    header = response.headers.get("Content-Range") or ""
    if "/" in header:
        tail = header.rsplit("/", 1)[1].strip()
        if tail.isdigit():
            return int(tail)
    length = response.headers.get("Content-Length")
    if response.status == 200 and length and length.isdigit():
        return begin + int(length)
    return total


@dataclass(frozen=True)
class DirectFormat:
    """El audio de una ficha, listo para pedirlo con una petición normal."""

    url: str
    headers: dict[str, str]
    size: Optional[int]
    ext: str
    available_at: float = 0.0


def pick_direct_format(info: Any) -> Optional[DirectFormat]:
    """El mejor audio que se puede pedir sin yt-dlp, o ``None``."""
    if not isinstance(info, dict) or info.get("is_live"):
        return None
    best: Optional[dict[str, Any]] = None
    best_score: tuple[bool, float] = (False, -1.0)
    for fmt in info.get("formats") or []:
        url = fmt.get("url")
        if not isinstance(url, str) or not url.startswith("https://"):
            continue
        if fmt.get("protocol") not in ("https", "http") or fmt.get("fragments") or fmt.get("has_drm"):
            continue
        if fmt.get("acodec") in (None, "none") or fmt.get("vcodec") not in (None, "none"):
            continue
        score = (fmt.get("acodec") == "opus", float(fmt.get("abr") or fmt.get("tbr") or 0))
        if best is None or score > best_score:
            best, best_score = fmt, score
    if best is None:
        return None
    raw = best.get("http_headers") or info.get("http_headers") or {}
    headers = {str(key): str(value) for key, value in raw.items() if isinstance(value, str)}
    headers.pop("Accept-Encoding", None)  # el audio, tal cual
    size = best.get("filesize")
    ext = str(best.get("ext") or "webm")
    return DirectFormat(
        url=best["url"],
        headers=headers,
        size=int(size) if size else None,
        ext=ext if f".{ext}" in _AUDIO_EXT else "audio",
        available_at=float(best.get("available_at") or 0),
    )


def announced_wait(info: Any) -> float:
    """Segundos que YouTube hace esperar por el anuncio antes de entregar el audio."""
    picked = pick_direct_format(info)
    return max(0.0, picked.available_at - time.time()) if picked is not None else 0.0


def info_expiry(info: dict[str, Any]) -> float:
    """Hasta cuándo valen las direcciones de la ficha (llevan la hora en ``expire=``)."""
    soonest: Optional[float] = None
    for fmt in info.get("formats") or []:
        url = fmt.get("url")
        if not isinstance(url, str) or fmt.get("acodec") in (None, "none"):
            continue
        try:
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            stamp = float((query.get("expire") or [""])[0])
        except ValueError:
            continue
        if soonest is None or stamp < soonest:
            soonest = stamp
    now = time.time()
    if soonest is None:
        return now + 2 * 3600
    # 20 minutos de margen: la canción tiene que poder sonar entera.
    return max(now + 60, min(soonest - 20 * 60, now + 5 * 3600))


# --------------------------------------------------------------- fichas de YouTube

# El cliente que hoy da el audio Opus en este servidor. Pedir solo ese ahorra un segundo; si
# YouTube lo retira, se prueba con los que yt-dlp trae por defecto.
FAST_CLIENTS = ["tv_samsung"]

PERMANENT_ERRORS = (
    "private video", "video is private", "video unavailable", "not available", "been removed",
    "copyright", "terminated", "members-only", "premieres in", "confirm your age",
    "vídeo es privado", "no está disponible", "está bloqueado",
)


def is_permanent(message: str) -> bool:
    lowered = message.lower()
    if "requested format" in lowered:
        return False  # ese cliente no tiene el audio (un directo, por ejemplo); otro sí puede
    return any(word in lowered for word in PERMANENT_ERRORS)


def needs_login(message: str) -> bool:
    """YouTube no se fía de este servidor: las cookies caducaron o faltan."""
    return "sign in to confirm" in message.lower() and "age" not in message.lower()


class _QuietLogger:
    def debug(self, message: str) -> None: ...
    def info(self, message: str) -> None: ...
    def warning(self, message: str) -> None: ...
    def error(self, message: str) -> None: ...


class InfoStore:
    """Fichas de yt-dlp ya extraídas, en disco, hasta que caducan sus direcciones.

    Reutiliza el extractor entre canciones (por hilo): así no se vuelve a abrir la conexión ni a
    bajar el reproductor de YouTube cada vez.
    """

    KEEP = 60

    def __init__(
        self,
        folder: Path | str,
        *,
        cookies: Optional[Callable[[], Optional[str]]] = None,
        remote_components: Optional[str] = None,
    ) -> None:
        self.folder = self._prepare(Path(folder))
        self._cookies = cookies or (lambda: None)
        self._remote = [part.strip() for part in (remote_components or "").split(",") if part.strip()]
        self._entries: dict[str, tuple[float, Path]] = {}
        self._lock = threading.Lock()
        self._local = threading.local()
        self.last_login_error = 0.0

    @staticmethod
    def _prepare(folder: Path) -> Path:
        for base in (folder, Path(tempfile.gettempdir()) / "dabot-info"):
            try:
                base.mkdir(parents=True, exist_ok=True)
                for pattern in ("*.json", "*.tmp"):
                    for old in base.glob(pattern):
                        old.unlink(missing_ok=True)
                probe = base / ".write-ok"
                probe.write_text("ok", encoding="ascii")
                probe.unlink()
                return base
            except OSError:
                continue
        return Path(tempfile.mkdtemp(prefix="dabot-info-"))

    def get(self, video_id: Optional[str]) -> Optional[Path]:
        if not video_id:
            return None
        with self._lock:
            entry = self._entries.get(video_id)
            if entry is None:
                return None
            expires, path = entry
            if expires > time.time() and path.is_file():
                return path
            self._entries.pop(video_id, None)
        return None

    def load(self, video_id: Optional[str]) -> Optional[dict[str, Any]]:
        path = self.get(video_id)
        if path is None:
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def put(self, info: Any) -> Optional[Path]:
        if not isinstance(info, dict) or info.get("_type") == "playlist" or not info.get("formats"):
            return None
        video_id = safe_video_id(info.get("id"))
        if video_id is None or info.get("is_live"):
            return None
        path = self.folder / f"{video_id}.json"
        try:
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(info), encoding="utf-8")
            temporary.replace(path)
        except (OSError, TypeError, ValueError) as exc:
            log.info("No pude guardar la ficha de %s: %s", video_id, exc)
            return None
        with self._lock:
            self._entries[video_id] = (info_expiry(info), path)
            extra = len(self._entries) - self.KEEP
            stale = sorted(self._entries, key=lambda key: self._entries[key][0])[:extra] if extra > 0 else []
            for key in stale:
                _, old = self._entries.pop(key)
                old.unlink(missing_ok=True)
        return path

    def forget(self, video_id: Optional[str]) -> None:
        with self._lock:
            entry = self._entries.pop(video_id or "", None)
        if entry is not None:
            try:
                entry[1].unlink(missing_ok=True)
            except OSError:
                pass

    # ---- extracción (en un hilo, nunca en el bucle del bot)
    def extract(self, video_id: str, *, clients: Optional[list[str]] = None) -> dict[str, Any]:
        """La ficha completa del vídeo. Lanza la excepción de yt-dlp si no se puede."""
        downloader = self._downloader(clients)
        try:
            info = downloader.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
            return downloader.sanitize_info(info)
        except Exception as exc:
            # Con un error, el extractor no se reutiliza: puede ser la sesión o el reproductor.
            self._drop(clients)
            if needs_login(str(exc)):
                self.last_login_error = time.time()
            raise

    def fetch(self, video_id: str) -> dict[str, Any]:
        """La ficha: la guardada, la del cliente rápido o la de los clientes normales."""
        ready = self.load(video_id)
        if ready is not None:
            return ready
        try:
            info = self.extract(video_id, clients=FAST_CLIENTS)
            if pick_direct_format(info) is None and not info.get("is_live"):
                raise RuntimeError("sin formato de audio directo")
        except Exception as exc:
            if is_permanent(str(exc)):
                raise
            log.info("El cliente rápido no sirvió para %s (%s); pruebo con los normales", video_id, str(exc)[-90:])
            info = self.extract(video_id)
        self.put(info)
        return info

    def _options(self, clients: Optional[list[str]]) -> dict[str, Any]:
        youtube: dict[str, Any] = {"skip": ["hls", "dash", "translated_subs"] if clients else ["translated_subs"]}
        if clients:
            youtube["player_client"] = list(clients)
        options: dict[str, Any] = {
            "quiet": True, "no_warnings": True, "noprogress": True, "skip_download": True, "logger": _QuietLogger(),
            "socket_timeout": 10, "extractor_retries": 1, "retries": 1, "noplaylist": True,
            "format": "bestaudio[acodec=opus]/bestaudio[ext=m4a]/bestaudio/best",
            "source_address": "0.0.0.0", "extractor_args": {"youtube": youtube},
        }
        if shutil.which("node"):
            options["js_runtimes"] = {"node": {}}
        if self._remote:
            options["remote_components"] = list(self._remote)
        try:
            from yt_dlp.networking.impersonate import ImpersonateTarget

            options["impersonate"] = ImpersonateTarget.from_str("chrome")
        except Exception:
            pass
        return options

    def _stamp(self) -> tuple[Optional[str], float]:
        path = self._cookies()
        try:
            return path, os.path.getmtime(path) if path else 0.0
        except OSError:
            return path, 0.0

    def _downloader(self, clients: Optional[list[str]]) -> Any:
        import yt_dlp

        pool = getattr(self._local, "pool", None)
        if pool is None:
            pool = self._local.pool = {}
        key = tuple(clients or ())
        path, stamp = self._stamp()
        held = pool.get(key)
        # Se renueva si cambiaron las cookies o si lleva un rato: YouTube cambia de reproductor.
        if held is not None and held[1] == (path, stamp) and time.monotonic() - held[2] < 1800:
            return held[0]
        self._drop(clients)
        options = self._options(clients)
        if path:
            options["cookiefile"] = path
        try:
            downloader = yt_dlp.YoutubeDL(options)
        except Exception as exc:
            if "impersonat" not in str(exc).lower():
                raise
            options.pop("impersonate", None)
            downloader = yt_dlp.YoutubeDL(options)
        pool[key] = (downloader, (path, self._stamp()[1]), time.monotonic())
        return downloader

    def _drop(self, clients: Optional[list[str]]) -> None:
        pool = getattr(self._local, "pool", None) or {}
        held = pool.pop(tuple(clients or ()), None)
        if held is not None:
            try:
                held[0].close()
            except Exception:
                pass


def open_track(
    *,
    cache: Optional[AudioCache],
    video_id: Optional[str],
    url: str,
    label: str,
    duration: Optional[float] = None,
    offset: float = 0.0,
    filter_name: Optional[str] = None,
    volume: float = 1.0,
    cookies: Optional[str] = None,
    remote_components: Optional[str] = None,
    info_file: Path | str | None = None,
    cookie_file: Optional[Callable[[Optional[str]], Optional[str]]] = None,
) -> PcmSource:
    """Abre una canción de la mejor forma posible: del disco, según baja, o en streaming."""
    graph = filter_graph(filter_name)
    resolve = cookie_file or (lambda source: source)

    def stream(position: float) -> PcmSource:
        return YTDLPSource(
            url,
            offset=position,
            audio_filter=graph,
            cookies=resolve(cookies),
            remote_components=remote_components,
            info_file=info_file,
        )

    stored = cache.stored(video_id) if cache is not None else None
    if stored is not None:
        return FileSource(stored, offset=offset, audio_filter=graph, volume=volume)
    short = duration is not None and 0 < duration <= MAX_CACHED_SECONDS
    if cache is None or not cache.enabled or not short or safe_video_id(video_id) is None:
        source = stream(offset)
        source.volume = volume
        return source
    cache.remember(video_id, url, cookies, label, info_file=info_file)
    return FollowSource(
        cache,
        str(video_id),
        offset=offset,
        audio_filter=graph,
        speed=filter_speed(filter_name),
        volume=volume,
        fallback=stream,
    )
