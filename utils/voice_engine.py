"""Motor de voz común de Dabot y de los Dabot's DJ.

Dabot lo importa como ``utils.voice_engine`` y los DJ lo montan en ``/app/voice_engine.py``,
igual que ``music_reco.py``. Todo lo que hay aquí va de una cosa: que lo que suena se oiga.

Por qué existe. El 2026-12-02 los DJ «avanzaban sin sonar». Discord cifra la voz de extremo a
extremo (protocolo DAVE, librería ``davey``). Al reconstruir la imagen entró ``davey`` 0.2, que
pide activar cada clave a mano (``prepare_transition`` y ``execute_transition``). discord.py
2.7.1 no lo hace: el bot mandaba el audio sin cifrar, los oyentes lo descartaban y nada fallaba.

Piezas:

- ``install()``: adapta discord.py. Activa las claves de DAVE con cualquier ``davey``, envía los
  paquetes sin que un error suelto mate la canción, lleva un reloj estable, reconecta en un segundo
  en vez de en treinta y cierra los bucles que echaban al bot del canal.
- La puerta (``why_unheard``): si nadie puede oír al bot, la canción espera en vez de gastarse.
- ``VoiceWatch``: lo vigila, intenta arreglarlo y, si no puede, avisa.
- ``play_options()``: Opus en modo música. Los ajustes de antes forzaban el códec de voz.
- ``describe_stack()`` y ``stack_problems()``: qué hay instalado y si va a sonar.
"""

from __future__ import annotations

import asyncio
import ctypes
import inspect
import logging
import select
import struct
import sys
import threading
import time
import weakref
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional

import discord
from discord.opus import Encoder

try:
    import davey
except ImportError:  # pragma: no cover - sin davey discord.py no conecta a voz
    davey = None  # type: ignore[assignment]

log = logging.getLogger("voice_engine")

FRAME_SECONDS = Encoder.FRAME_LENGTH / 1000.0
# Un retraso menor que esto es solo lo que tarda en codificarse un paquete.
MAX_LAG = 0.05
# Con gente en el canal, lo máximo que espera la canción a tener clave. Pasado ese tiempo se
# envía igual: si esta comprobación se equivocara, no puede ser ella quien deje mudo al bot.
HOLD_LIMIT = 12.0

# Motivos por los que nadie oiría al bot aunque siga enviando.
ALONE = "alone"  # no hay nadie más en el canal
MUTED = "muted"  # un moderador lo silenció
SUPPRESSED = "suppressed"  # no tiene permiso para hablar, o es público en un escenario
NO_KEY = "no_key"  # el cifrado todavía no tiene clave

REASON_TEXT = {
    ALONE: "no hay nadie más en el canal",
    MUTED: "estoy silenciado en este servidor",
    SUPPRESSED: "no tengo permiso para hablar en este canal",
    NO_KEY: "estoy esperando la clave de cifrado de Discord",
}


# --------------------------------------------------------------------------- estado


@dataclass
class VoiceHealth:
    """Lo que de verdad ha salido por el socket de un cliente de voz."""

    heard: int = 0  # paquetes que un oyente puede abrir
    unheard: int = 0  # paquetes enviados sin clave cuando el canal va cifrado
    encrypt_errors: int = 0
    socket_errors: int = 0
    held: int = 0  # veces que la canción esperó 20 ms
    last_heard: float = 0.0
    last_error: str = ""
    reason: Optional[str] = None  # por qué no se le oye ahora mismo
    reason_since: float = 0.0
    last_transition: int = 0
    overridden: bool = False  # se dejó de esperar: pasó HOLD_LIMIT
    confirmed: bool = False  # ya quedó apuntado que se le oye en esta conexión

    def note_reason(self, reason: Optional[str]) -> None:
        if reason != self.reason:
            self.reason = reason
            self.reason_since = time.monotonic()
            self.overridden = False

    def waiting_for(self) -> float:
        return time.monotonic() - self.reason_since if self.reason else 0.0


_health: "weakref.WeakKeyDictionary[Any, VoiceHealth]" = weakref.WeakKeyDictionary()
_health_lock = threading.Lock()


def health_of(client: Any) -> VoiceHealth:
    try:
        found = _health.get(client)
        if found is None:
            with _health_lock:
                found = _health.setdefault(client, VoiceHealth())
        return found
    except TypeError:  # un doble de pruebas que no admite referencias débiles
        return VoiceHealth()


def _session_has_key(session: Any) -> bool:
    if session is None or not session.ready:
        return False
    # davey 0.2 separa «el grupo está formado» de «ya tengo clave para enviar».
    return bool(getattr(session, "can_encrypt", True))


def encryption_ready(client: Any) -> bool:
    """¿Puede abrir un oyente lo que se mande ahora mismo?"""
    state = getattr(client, "_connection", None)
    if state is None or not getattr(state, "dave_protocol_version", 0):
        return True
    return _session_has_key(state.dave_session)


def _others_in_channel(client: Any) -> bool:
    channel = getattr(client, "channel", None)
    try:
        states = getattr(channel, "voice_states", None)
    except RuntimeError:
        return True  # el bucle del bot está cambiando la lista justo ahora
    if not isinstance(states, dict):
        return True  # no se sabe: mejor suponer que hay alguien
    me = getattr(getattr(client, "user", None), "id", None)
    return any(user_id != me for user_id in states)


def why_unheard(client: Any) -> Optional[str]:
    """Por qué nadie oiría al bot ahora mismo. ``None`` si se le oye."""
    guild = getattr(client, "guild", None)
    me = getattr(guild, "me", None)
    voice = getattr(me, "voice", None)
    if voice is not None:
        if getattr(voice, "mute", False) is True:
            return MUTED
        if getattr(voice, "suppress", False) is True:
            return SUPPRESSED
    if encryption_ready(client):
        return None
    return NO_KEY if _others_in_channel(client) else ALONE


def should_hold(client: Any, health: VoiceHealth) -> bool:
    """¿Espera la canción? Sí mientras nadie pueda oírla (con tope si hay gente esperando).

    Se llama desde el hilo de audio: pase lo que pase, no puede ser ella quien pare la música.
    """
    try:
        reason = why_unheard(client)
    except Exception:
        log.debug("No pude comprobar si se me oye", exc_info=True)
        return False
    health.note_reason(reason)
    if reason is None:
        return False
    if reason == NO_KEY and health.waiting_for() >= HOLD_LIMIT:
        if not health.overridden:
            health.overridden = True
            log.error("Sigo sin clave de cifrado tras %.0f s: envío el audio aunque quizá no se oiga", HOLD_LIMIT)
        return False
    return True


# ----------------------------------------------------------------------- reloj de audio


def playback_pause(loops: int, start: float, now: float) -> tuple[int, float, float]:
    """Cuánto esperar hasta el siguiente paquete, cuando ya se han enviado ``loops`` desde ``start``.

    Si el hilo se quedó atrás (pausa, corte de voz, máquina cargada), discord.py enviaría de golpe
    lo atrasado y Discord lo reproduciría acelerado. Aquí se pone el reloj a cero y se sigue.
    """
    delay = start + FRAME_SECONDS * loops - now
    if delay < -MAX_LAG:
        return 0, now, 0.0
    return loops, start, max(0.0, delay)


def _steady_do_run(self: Any) -> None:
    """Bucle del hilo de audio: un paquete cada 20 ms, y solo si se puede oír."""
    from discord.enums import SpeakingState

    self.loops = 0
    self._start = time.perf_counter()
    client = self.client
    health = health_of(client)
    play_audio = client.send_audio_packet
    self._speak(SpeakingState.voice)

    def restart_clock() -> None:
        self.loops = 0
        self._start = time.perf_counter()

    while not self._end.is_set():
        if not self._resumed.is_set():
            self.send_silence()
            self._resumed.wait()
            restart_clock()
            continue

        # La conexión se mira antes de leer: así no se pierde el paquete leído mientras no la hay.
        if not client.is_connected():
            connected = client.wait_until_connected(client.timeout)
            if self._end.is_set() or not connected:
                return
            self._speak(SpeakingState.voice)
            restart_clock()
            continue

        if should_hold(client, health):
            health.held += 1
            if getattr(self.source, "live", False):
                # Una radio no se puede pausar: se sigue leyendo para no quedarse atrás.
                if not self.source.read():
                    self._current_error = self._current_error or getattr(self.source, "_current_error", None)
                    self.stop()
                    break
            time.sleep(FRAME_SECONDS)
            restart_clock()
            continue

        data = self.source.read()
        if not data:
            if self._current_error is None:
                source_error = getattr(self.source, "_current_error", None)
                if source_error:
                    self._current_error = source_error
            self.stop()
            break

        if self._end.is_set():
            break
        if not client.is_connected():
            continue

        play_audio(data, encode=not self.source.is_opus())
        self.loops += 1
        self.loops, self._start, delay = playback_pause(self.loops, self._start, time.perf_counter())
        if delay:
            time.sleep(delay)

    if client.is_connected():
        self.send_silence()


# ------------------------------------------------------------------ envío de paquetes


def _voice_packet(self: Any, data: bytes) -> bytes:
    """Cifra y envuelve un paquete. Anota si alguien podrá abrirlo."""
    state = self._connection
    health = health_of(self)
    if state.dave_protocol_version and state.dave_session is not None:
        if _session_has_key(state.dave_session):
            packet = state.dave_session.encrypt_opus(data)
            health.heard += 1
            health.last_heard = time.monotonic()
        else:
            packet = data
            health.unheard += 1
    else:
        packet = data
        health.heard += 1
        health.last_heard = time.monotonic()

    header = bytearray(12)
    header[0] = 0x80
    header[1] = 0x78
    struct.pack_into(">H", header, 2, self.sequence)
    struct.pack_into(">I", header, 4, self.timestamp)
    struct.pack_into(">I", header, 8, self.ssrc)
    encrypt_packet = getattr(self, "_encrypt_" + self.mode)
    return encrypt_packet(header, bytes(packet))


def _send_audio_packet(self: Any, data: bytes, *, encode: bool = True) -> None:
    """Como en discord.py, pero un error suelto pierde 20 ms y no la canción entera."""
    health = health_of(self)
    self.checked_add("sequence", 1, 65535)
    if encode:
        data = self.encoder.encode(data, self.encoder.SAMPLES_PER_FRAME)
    try:
        packet = self._get_voice_packet(data)
    except Exception as exc:
        health.encrypt_errors += 1
        health.last_error = f"{type(exc).__name__}: {exc}"
        if health.encrypt_errors in (1, 50, 500):
            log.warning("No pude cifrar un paquete de voz (van %s): %s", health.encrypt_errors, health.last_error)
    else:
        try:
            self._connection.send_packet(packet)
        except OSError as exc:
            health.socket_errors += 1
            health.last_error = f"{type(exc).__name__}: {exc}"
    self.checked_add("timestamp", Encoder.SAMPLES_PER_FRAME, 4294967295)


# ------------------------------------------------------------------------- DAVE


def dave_needs_transitions() -> bool:
    """¿Es un ``davey`` que obliga a activar las claves a mano (0.2 o posterior)?"""
    return davey is not None and hasattr(davey.DaveSession, "execute_transition")


def discord_runs_transitions() -> bool:
    """¿Esta versión de discord.py ya las activa ella sola?"""
    import discord.gateway as gateway

    handler = gateway.DiscordVoiceWebSocket.received_binary_message
    # Con el motor instalado hay que mirar la función original, no la nuestra.
    handler = getattr(handler, "_voice_engine_original", handler)
    try:
        return ".prepare_transition(" in inspect.getsource(handler)
    except (OSError, TypeError, AttributeError):
        return False


def _patch_dave() -> None:
    """Activa las claves de DAVE al ritmo que marca Discord.

    Es lo mismo que hace ``@discordjs/voice`` desde que existe davey 0.2: preparar la clave cuando
    llega el commit o la bienvenida y cambiar a ella cuando el servidor manda ejecutarla.
    """
    from discord.gateway import DiscordVoiceWebSocket
    from discord.voice_state import VoiceConnectionState

    modern = dave_needs_transitions() and not discord_runs_transitions()
    orig_message = DiscordVoiceWebSocket.received_message
    orig_binary = DiscordVoiceWebSocket.received_binary_message
    orig_execute = VoiceConnectionState._execute_transition

    async def received_message(self: Any, msg: dict) -> None:
        state = self._connection
        op = msg["op"]
        if op == self.SESSION_DESCRIPTION:
            # Sesión de voz nueva: las claves de la anterior ya no las tiene nadie. davey 0.2 las
            # conserva al reiniciar y parecería que se puede cifrar cuando no.
            state.dave_session = None
            state.dave_pending_transitions.clear()
            state.dave_downgraded = False
        elif op == self.RESUMED:
            # Al retomar no llega una clave nueva: sigue valiendo la de antes. Sin esto discord.py
            # se queda esperándola y a los 30 s abandona el canal.
            self.secret_key = state.secret_key
        elif modern and op == self.DAVE_PREPARE_TRANSITION and state.dave_session is not None:
            data = msg["d"]
            try:
                state.dave_session.prepare_transition(data["transition_id"], data["protocol_version"])
            except Exception as exc:
                log.warning("DAVE: no pude preparar la transición %s: %s", data["transition_id"], exc)
        await orig_message(self, msg)

    async def received_binary_message(self: Any, msg: bytes) -> None:
        state = self._connection
        session = state.dave_session
        op = msg[2]
        is_commit = op == self.MLS_ANNOUNCE_COMMIT_TRANSITION
        if session is None or not (is_commit or op == self.MLS_WELCOME):
            await orig_binary(self, msg)
            return
        transition_id = struct.unpack_from(">H", msg, 3)[0]
        health_of(state.voice_client).last_transition = transition_id
        if not modern:
            await orig_binary(self, msg)
            return
        self.seq_ack = struct.unpack_from(">H", msg, 0)[0]
        try:
            if is_commit:
                if session.process_commit(msg[5:]) is False:
                    log.info("DAVE: commit %s ignorado (no es de mi grupo)", transition_id)
                    return
            else:
                session.process_welcome(msg[5:])
            session.prepare_transition(transition_id, session.protocol_version)
        except Exception as exc:
            log.warning("DAVE: transición %s rechazada (%s). Pido entrar de nuevo al grupo.", transition_id, exc)
            await state._recover_from_invalid_commit(transition_id)
            return
        if transition_id != 0:
            state.dave_pending_transitions[transition_id] = state.dave_protocol_version
            await self.send_transition_ready(transition_id)

    async def _execute_transition(self: Any, transition_id: int) -> None:
        await orig_execute(self, transition_id)
        # La 0 ya la ejecuta davey al prepararla.
        if modern and transition_id != 0 and self.dave_session is not None:
            try:
                self.dave_session.execute_transition(transition_id)
            except Exception as exc:
                log.warning("DAVE: no pude ejecutar la transición %s: %s", transition_id, exc)

    def can_encrypt(self: Any) -> bool:
        return self.dave_protocol_version != 0 and _session_has_key(self.dave_session)

    received_binary_message._voice_engine_original = orig_binary  # type: ignore[attr-defined]
    DiscordVoiceWebSocket.received_message = received_message  # type: ignore[method-assign]
    DiscordVoiceWebSocket.received_binary_message = received_binary_message  # type: ignore[method-assign]
    VoiceConnectionState._execute_transition = _execute_transition  # type: ignore[method-assign]
    VoiceConnectionState.can_encrypt = property(can_encrypt)  # type: ignore[assignment,method-assign]


# ------------------------------------------------------------------ reconexiones


def _patch_voice_state() -> None:
    """Corta los bucles de reconexión y las expulsiones a los 30 segundos de discord.py.

    Una conexión vieja podía quedarse esperando y, al rendirse, mandar «sácame del canal»,
    echando a la conexión nueva que sí estaba sonando.
    """
    from discord.voice_state import ConnectionFlowState, VoiceConnectionState

    if getattr(VoiceConnectionState, "_safety_patches_installed", False):
        return
    orig_voice_disconnect = VoiceConnectionState._voice_disconnect
    orig_disconnect = VoiceConnectionState.disconnect
    orig_potential_reconnect = VoiceConnectionState._potential_reconnect

    def is_stale(self: Any) -> bool:
        guild = getattr(self, "guild", None)
        active = guild.voice_client if guild else None
        return active is not None and active is not getattr(self, "voice_client", None)

    async def safe_voice_disconnect(self: Any) -> None:
        if is_stale(self):
            log.info("Una conexión de voz vieja se cerró sin sacar al bot del canal")
            self.state = ConnectionFlowState.disconnected
            self._expecting_disconnect = False
            return
        await orig_voice_disconnect(self)

    async def safe_disconnect(self: Any, *, force: bool = True, cleanup: bool = True, wait: bool = False) -> None:
        runner = getattr(self, "_runner", None)
        if runner and not runner.done() and not self._inside_runner():
            runner.cancel()
            self._runner = None
        connector = getattr(self, "_connector", None)
        if connector and not connector.done() and asyncio.current_task() != connector:
            connector.cancel()
            self._connector = None
        await orig_disconnect(self, force=force, cleanup=cleanup, wait=wait)

    async def safe_potential_reconnect(self: Any) -> bool:
        if is_stale(self):
            return False
        saved = self.timeout
        self.timeout = min(self.timeout, 5.0)
        try:
            return await orig_potential_reconnect(self)
        finally:
            self.timeout = saved

    VoiceConnectionState._voice_disconnect = safe_voice_disconnect  # type: ignore[method-assign]
    VoiceConnectionState.disconnect = safe_disconnect  # type: ignore[method-assign]
    VoiceConnectionState._potential_reconnect = safe_potential_reconnect  # type: ignore[method-assign]
    VoiceConnectionState._safety_patches_installed = True  # type: ignore[attr-defined]


# Códigos tras los que la sesión de voz sigue viva y se puede retomar sin salir del canal.
_LOST_FOREVER = {4001, 4002, 4003, 4004, 4005, 4006, 4009, 4011, 4012, 4016, 4020}
REJOIN_ATTEMPTS = 5


def is_rejoining(guild: Any) -> bool:
    """¿Está el bot saliendo y volviendo a entrar él solo por un corte de Discord?

    Durante ese rato llega un «el bot salió del canal» que no es una expulsión.
    """
    client = getattr(guild, "voice_client", None)
    until = getattr(client, "_engine_rejoin_until", 0.0)
    return isinstance(until, float) and time.monotonic() < until


async def _resume_voice(state: Any) -> bool:
    """Retoma la sesión de voz con otro websocket. El audio no se corta: el UDP sigue abierto."""
    from discord.errors import ConnectionClosed
    from discord.gateway import DiscordVoiceWebSocket

    old = state.ws
    try:
        ws = await asyncio.wait_for(
            DiscordVoiceWebSocket.from_connection_state(state, resume=True, hook=state.hook, seq_ack=old.seq_ack), 6
        )
    except Exception as exc:
        log.info("No pude abrir el websocket para retomar la voz: %s", exc or type(exc).__name__)
        return False
    try:

        async def until_resumed() -> None:
            while ws.secret_key is None:
                await ws.poll_event()

        await asyncio.wait_for(until_resumed(), 6)
    except (ConnectionClosed, asyncio.TimeoutError, OSError) as exc:
        log.info("Discord no dejó retomar la voz: %s", exc or type(exc).__name__)
        try:
            await ws.close()
        except Exception:
            pass
        return False
    state.ws = ws
    keep_alive = getattr(old, "_keep_alive", None)
    if keep_alive is not None:
        keep_alive.stop()
    return True


async def _rejoin(state: Any, *, first_delay: float = 0.3) -> bool:
    """Sale del canal y vuelve a entrar sin soltar la canción."""
    client = state.voice_client
    voice = state.self_voice_state
    flags = {"self_deaf": getattr(voice, "self_deaf", True), "self_mute": getattr(voice, "self_mute", False)}
    client._engine_rejoin_until = time.monotonic() + 90.0
    try:
        for attempt in range(REJOIN_ATTEMPTS):
            await asyncio.sleep(first_delay if attempt == 0 else min(8.0, 2.0**attempt))
            try:
                await state.disconnect(cleanup=False)
                await state._connect(reconnect=True, timeout=12.0, resume=False, **flags)
                return True
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("No pude volver al canal (intento %s): %s", attempt + 1, exc or type(exc).__name__)
        return False
    finally:
        # Un poco de margen: los avisos de la salida llegan después que la reconexión.
        client._engine_rejoin_until = time.monotonic() + 2.0


async def rejoin(client: discord.VoiceClient) -> bool:
    """Reconecta la voz desde fuera (lo usa el vigilante). La canción espera y sigue."""
    state = client._connection
    runner = state._runner
    if runner is not None and not runner.done():
        runner.cancel()
    state._runner = None
    try:
        return await _rejoin(state)
    except Exception as exc:
        log.warning("No pude reconectar la voz: %s", exc or type(exc).__name__)
        return False


async def leave(client: Any, *, limit: float = 4.0) -> None:
    """Sale del canal sin quedarse esperando una confirmación que puede no llegar nunca."""
    try:
        await asyncio.wait_for(client.disconnect(force=True), limit)
    except (discord.DiscordException, asyncio.TimeoutError, OSError, RuntimeError) as exc:
        log.info("Salí del canal sin confirmación: %s", exc or type(exc).__name__)
        client.stop()
        client.cleanup()


async def drop_dead_clients(bot: discord.Client, guild_id: int, *, limit: float = 3.0) -> int:
    """Suelta las conexiones de voz muertas de un servidor: si queda una, no deja abrir otra.

    Con tope de tiempo: discord.py espera hasta 30 s la confirmación de una salida que, en una
    conexión muerta, no llega nunca.
    """
    dropped = 0
    for client in list(bot.voice_clients):
        guild = getattr(client, "guild", None)
        if guild is None or guild.id != guild_id or client.is_connected() or is_rejoining(guild):
            continue
        await leave(client, limit=limit)
        client.cleanup()
        dropped += 1
    return dropped


def _patch_poll_loop() -> None:
    """Qué hacer cuando Discord corta el websocket de voz.

    Primero se retoma la sesión (no se nota). Si no se puede y la conexión se abrió con
    ``reconnect=True``, se sale y se vuelve a entrar con la canción en espera.
    """
    from discord.errors import ConnectionClosed
    from discord.voice_state import ConnectionFlowState, VoiceConnectionState

    async def _poll_voice_ws(self: Any, reconnect: bool) -> None:
        while True:
            try:
                await self.ws.poll_event()
                continue
            except asyncio.CancelledError:
                return
            except (ConnectionClosed, asyncio.TimeoutError) as exc:
                code = exc.code if isinstance(exc, ConnectionClosed) else None

            if code == 1000:
                if not self._expecting_disconnect:
                    log.info("Discord cerró la voz con normalidad (1000)")
                    await self.disconnect()
                return

            if code in (4014, 4022):
                # Nos sacaron, se borró el canal o nos movieron a otro.
                if self._disconnected.is_set():
                    await self.disconnect()
                    return
                if await self._potential_reconnect():
                    continue
                if self.state is not ConnectionFlowState.disconnected:
                    await self.disconnect()
                return

            if code == 4021:
                log.warning("Discord limita las conexiones de voz (4021)")
                if self.state is not ConnectionFlowState.disconnected:
                    await self.disconnect()
                return

            if code not in _LOST_FOREVER and await _resume_voice(self):
                log.info("Voz retomada tras un corte (%s)", code)
                continue

            if not reconnect:
                log.info("Corte de voz (%s) sin reconexión automática", code)
                await self.disconnect()
                return

            log.info("Corte de voz (%s): vuelvo a entrar al canal", code)
            if not await _rejoin(self):
                if self.state is not ConnectionFlowState.disconnected:
                    await self.disconnect()
                else:
                    self.voice_client.stop()
                    self.voice_client.cleanup()
                return

    VoiceConnectionState._poll_voice_ws = _poll_voice_ws  # type: ignore[method-assign]


def _patch_socket_reader() -> None:
    """El hilo que lee el socket de voz se entera enseguida de que el socket cambió.

    discord.py espera hasta 30 s sobre el socket viejo, ya cerrado, así que tras un corte la
    reconexión se quedaba ese tiempo sin recibir la respuesta de Discord y caducaba.
    """
    from discord.voice_state import SocketReader

    def _do_run(self: Any) -> None:
        while not self._end.is_set():
            if not self._running.is_set():
                self._running.wait()
                continue
            sock = self.state.socket
            try:
                readable, _, _ = select.select([sock], [], [], 0.25)
            except (ValueError, TypeError, OSError):
                # Socket cerrado o sin crear todavía: se espera un poco, no un bucle a tope.
                time.sleep(0.02)
                continue
            if not readable or sock is not self.state.socket:
                continue
            try:
                data = sock.recv(2048)
            except OSError:
                continue
            for callback in list(self._callbacks):
                try:
                    callback(data)
                except Exception:
                    log.exception("Falló un lector del socket de voz")

    SocketReader._do_run = _do_run  # type: ignore[method-assign]


def is_installed() -> bool:
    from discord.voice_state import VoiceConnectionState

    return bool(getattr(VoiceConnectionState, "_voice_engine", False))


def load_opus() -> bool:
    """Carga libopus al arrancar, en vez de confiar en que discord.py la encuentre al sonar."""
    if not discord.opus.is_loaded():
        try:
            discord.opus.load_opus("libopus.so.0")
        except OSError as exc:
            log.warning("No pude cargar libopus.so.0: %s", exc)
    return discord.opus.is_loaded()


def install() -> None:
    """Prepara discord.py para que la música se oiga. Se puede llamar varias veces."""
    load_opus()
    if is_installed():
        return
    from discord.player import AudioPlayer
    from discord.voice_state import VoiceConnectionState

    _patch_dave()
    _patch_voice_state()
    _patch_socket_reader()
    _patch_poll_loop()
    discord.VoiceClient._get_voice_packet = _voice_packet  # type: ignore[method-assign]
    discord.VoiceClient.send_audio_packet = _send_audio_packet  # type: ignore[method-assign]
    AudioPlayer._do_run = _steady_do_run  # type: ignore[method-assign]
    AudioPlayer._steady_clock = True  # type: ignore[attr-defined]
    VoiceConnectionState._voice_engine = True  # type: ignore[attr-defined]
    # Con el turno de 5 ms de fábrica, un hilo ocupado (extraer una ficha de YouTube, leer un JSON
    # grande) puede retrasar al de audio varios turnos seguidos y el oyente nota el tirón.
    sys.setswitchinterval(0.001)
    log.info("Motor de voz listo: %s", describe_stack())
    for problem in stack_problems():
        log.critical("VOZ: %s", problem)


# ------------------------------------------------------------------- calidad de Opus

# Suelo y techo en kbps. YouTube da Opus a unos 130-160; recodificar a 192 casi no pierde nada.
MIN_BITRATE = 192
MAX_BITRATE = 384


def play_options(channel: Any = None) -> dict[str, Any]:
    """Ajustes de Opus para ``VoiceClient.play``.

    Con FEC y un 15 % de pérdida esperada (lo de fábrica), libopus pasa la música al modo híbrido,
    que por debajo de 8 kHz usa el códec de voz. Sin FEC se queda en el modo de música y, con el
    mismo tamaño, gana unos 15 dB de fidelidad entre 3 y 8 kHz.
    """
    bitrate = getattr(channel, "bitrate", None)
    kbps = int(bitrate // 1000) if isinstance(bitrate, (int, float)) and not isinstance(bitrate, bool) else 0
    return {
        "application": "audio",
        "bitrate": max(MIN_BITRATE, min(MAX_BITRATE, kbps)),
        "fec": False,
        "expected_packet_loss": 0.02,
        "bandwidth": "full",
        "signal_type": "music",
    }


# -------------------------------------------------------------------- autodiagnóstico


def _opus_version() -> str:
    try:
        lib = discord.opus._lib
        call = lib.opus_get_version_string
        call.restype = ctypes.c_char_p
        return call().decode().replace("libopus ", "")
    except Exception:
        return "sin cargar"


def describe_stack() -> str:
    """Una línea con lo que hay instalado, para el registro."""
    version = getattr(davey, "__version__", "falta") if davey is not None else "falta"
    if dave_needs_transitions():
        version += " (claves: discord.py)" if discord_runs_transitions() else " (claves: motor propio)"
    try:
        import nacl

        sodium = nacl.__version__
    except ImportError:
        sodium = "falta"
    return f"discord.py {discord.__version__} · davey {version} · PyNaCl {sodium} · libopus {_opus_version()}"


def stack_problems() -> list[str]:
    """Motivos por los que, con lo instalado, la música no se oiría."""
    problems = []
    if davey is None:
        problems.append("falta la librería davey: Discord no deja conectar a voz sin ella")
    else:
        if getattr(davey, "DAVE_PROTOCOL_VERSION", 0) < 1:
            problems.append("davey no soporta el protocolo DAVE 1")
        if dave_needs_transitions() and not discord_runs_transitions() and not is_installed():
            problems.append(
                f"davey {davey.__version__} con discord.py {discord.__version__} envía el audio sin cifrar: "
                "nadie lo oiría. Hay que llamar a voice_engine.install()"
            )
    try:
        import nacl  # noqa: F401
    except ImportError:
        problems.append("falta PyNaCl: no se puede cifrar el transporte")
    if not discord.opus.is_loaded():
        problems.append("libopus no está cargada")
    return problems


# ------------------------------------------------------------------------- vigilante

AlertCallback = Callable[[discord.VoiceClient, str, str], Awaitable[None]]
DeadCallback = Callable[[discord.VoiceClient], Awaitable[None]]


@dataclass
class _Case:
    """Seguimiento de un cliente de voz al que no se le oye."""

    reason: str
    since: float
    rekeyed_at: float = 0.0
    reconnected_at: float = 0.0
    reconnects: int = 0
    alerted: bool = False


class VoiceWatch:
    """Comprueba cada segundo que lo que suena se puede oír y, si no, lo arregla.

    Sin clave de cifrado: pide entrar otra vez al grupo, luego reconecta la voz sin soltar la
    canción y, si nada funciona, avisa. Silenciado o sin permiso: avisa (y en un escenario pide
    hablar).
    """

    REKEY_AFTER = 3.0
    RECONNECT_AFTER = 7.0
    ALERT_AFTER = 16.0
    RECONNECT_EVERY = 25.0
    MAX_RECONNECTS = 4
    MUTE_ALERT_AFTER = 2.0

    def __init__(
        self,
        bot: discord.Client,
        *,
        on_alert: Optional[AlertCallback] = None,
        on_dead: Optional[DeadCallback] = None,
        interval: float = 1.0,
    ) -> None:
        self.bot = bot
        self.on_alert = on_alert
        self.on_dead = on_dead
        self.interval = interval
        self._cases: dict[int, _Case] = {}
        self._last_counts: dict[int, tuple[int, int]] = {}
        self._checks: dict[int, asyncio.Task] = {}
        self._task: Optional[asyncio.Task] = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="voice-watch")

    def stop(self) -> None:
        for task in (self._task, *self._checks.values()):
            if task is not None and not task.done():
                task.cancel()
        self._task = None
        self._checks.clear()

    async def _run(self) -> None:
        try:
            while not self.bot.is_closed():
                await asyncio.sleep(self.interval)
                live = set()
                for client in list(self.bot.voice_clients):
                    if not isinstance(client, discord.VoiceClient):
                        continue
                    key = id(client)
                    live.add(key)
                    # Cada servidor por su lado: reconectar uno no hace esperar a los demás.
                    running = self._checks.get(key)
                    if running is None or running.done():
                        self._checks[key] = asyncio.create_task(self._guarded(client))
                for store in (self._cases, self._last_counts, self._checks):
                    for key in [key for key in store if key not in live]:
                        del store[key]
        except asyncio.CancelledError:
            return

    async def _guarded(self, client: discord.VoiceClient) -> None:
        try:
            await self.check(client)
        except Exception:
            log.exception("El vigilante de voz falló en un servidor")

    async def check(self, client: discord.VoiceClient) -> None:
        key = id(client)
        health = health_of(client)
        if not client.is_connected() or not client.is_playing():
            self._cases.pop(key, None)
            return
        reason = why_unheard(client)
        if reason is None:
            reason = self._sending_fails(client, health, key)
        if reason is None or reason == ALONE:
            self._recovered(key, health)
            if reason is None and not health.confirmed and health.heard >= 100:
                health.confirmed = True
                state = client._connection
                log.info(
                    "Se me oye en #%s: %s, %s paquetes buenos, %s sin clave, %s errores",
                    client.channel, f"cifrado DAVE {state.dave_protocol_version}" if state.dave_protocol_version else "sin cifrado DAVE",
                    health.heard, health.unheard, health.encrypt_errors + health.socket_errors,
                )
            return
        now = time.monotonic()
        case = self._cases.get(key)
        if case is None or case.reason != reason:
            case = self._cases[key] = _Case(reason=reason, since=now)
        waiting = now - case.since
        if reason in (MUTED, SUPPRESSED):
            if waiting >= self.MUTE_ALERT_AFTER and not case.alerted:
                case.alerted = True
                if reason == SUPPRESSED:
                    await self._ask_to_speak(client)
                await self._alert(client, reason)
            return
        await self._fix_key(client, health, case, now, waiting)

    def _sending_fails(self, client: discord.VoiceClient, health: VoiceHealth, key: int) -> Optional[str]:
        """Hay clave, pero los paquetes no salen: más errores que paquetes buenos desde la última vuelta."""
        errors = health.encrypt_errors + health.socket_errors
        before_errors, before_heard = self._last_counts.get(key, (errors, health.heard))
        self._last_counts[key] = (errors, health.heard)
        failed, good = errors - before_errors, health.heard - before_heard
        return NO_KEY if failed >= 10 and failed >= good else None

    def _recovered(self, key: int, health: VoiceHealth) -> None:
        case = self._cases.pop(key, None)
        if case is not None and case.reason == NO_KEY and time.monotonic() - case.since > self.REKEY_AFTER:
            log.info("Se me vuelve a oír (estuve %.1f s sin clave)", time.monotonic() - case.since)

    async def _fix_key(
        self, client: discord.VoiceClient, health: VoiceHealth, case: _Case, now: float, waiting: float
    ) -> None:
        if waiting >= self.REKEY_AFTER and not case.rekeyed_at:
            case.rekeyed_at = now
            log.warning("Llevo %.0f s sin poder cifrar con gente escuchando: pido entrar otra vez al grupo", waiting)
            await self._rekey(client, health)
            return
        due = waiting >= self.RECONNECT_AFTER and (
            not case.reconnected_at or now - case.reconnected_at >= self.RECONNECT_EVERY
        )
        if due and case.reconnects < self.MAX_RECONNECTS:
            case.reconnected_at = now
            case.reconnects += 1
            log.warning("Sigo sin que se me oiga tras %.0f s: reconecto la voz (intento %s)", waiting, case.reconnects)
            if not await rejoin(client) and self.on_dead is not None:
                await self.on_dead(client)
            return
        if waiting >= self.ALERT_AFTER and not case.alerted:
            case.alerted = True
            log.error("No consigo que se me oiga: %s · %s", health.last_error or "sin clave de cifrado", describe_stack())
            await self._alert(client, NO_KEY)

    @staticmethod
    async def _rekey(client: discord.VoiceClient, health: VoiceHealth) -> None:
        state = client._connection
        try:
            if state.dave_session is None:
                await state.reinit_dave_session()
            else:
                await state._recover_from_invalid_commit(health.last_transition)
        except Exception as exc:
            log.info("No pude pedir la clave otra vez: %s", exc)

    @staticmethod
    async def _ask_to_speak(client: discord.VoiceClient) -> None:
        if not isinstance(client.channel, discord.StageChannel):
            return
        me = client.guild.me
        try:
            await me.edit(suppress=False)
        except discord.DiscordException:
            try:
                await me.request_to_speak()
            except discord.DiscordException:
                pass

    async def _alert(self, client: discord.VoiceClient, reason: str) -> None:
        if self.on_alert is None:
            return
        try:
            await self.on_alert(client, reason, alert_text(reason))
        except Exception:
            log.exception("No pude avisar de que no se me oye")


def alert_text(reason: str) -> str:
    if reason == MUTED:
        return "🔇 Estoy **silenciado** en este servidor y nadie puede oírme. He parado la canción: sigue en cuanto me quiten el silencio."
    if reason == SUPPRESSED:
        return "🔇 No tengo permiso para **hablar** en este canal, así que nadie puede oírme. He parado la canción hasta que lo tenga."
    return (
        "⚠️ Discord no me está dando la clave de cifrado de este canal y no se me oye. "
        "Sigo intentándolo; si no vuelve, sácame del canal y ponme la canción otra vez."
    )
