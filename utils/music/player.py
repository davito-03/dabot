"""Reproductor de un servidor de Discord en Dabot.

Cola, encadenado sin huecos, autoplay y recuperación. El sonido sale de ``audio_pipeline`` y que se
oiga lo asegura ``voice_engine``; los dos los comparten los Dabot's DJ.

Reglas que sigue:

- La posición sale de los paquetes que han sonado, no del reloj. Si el audio se para, la barra también.
- Nada falla en silencio: si una canción no se puede poner, se dice en el canal y se pasa a la otra.
- Un corte de voz no borra la cola. Que echen al bot a propósito, sí.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import random
import time
from typing import Any, Dict, List, Optional, Tuple

import discord

from utils import audio_pipeline, voice_engine
from utils.audio_pipeline import FRAME_SECONDS, BridgeSource, expected_frames, filter_speed
from utils.music_core import (
    MusicTrack,
    audio_cache,
    autoplay_ok,
    create_radio_track,
    download_track_file,
    fetch_autoplay_candidates,
    fetch_track_lyrics,
    info_store,
    open_source,
    prepare_track,
)
from utils.music.views import MusicControlView
from utils.music_reco import BOT_STATE_UPSERT

logger = logging.getLogger("Dabot.Music")

# Canciones seguidas que pueden fallar antes de rendirse.
MAX_FAILS = 4
# Veces que se reabre una canción que se corta antes de pasar a la siguiente.
MAX_REOPENS = 2
# Segundos sin nadie en el canal antes de irse (salvo en modo 24/7).
EMPTY_SECONDS = 90.0
IDLE_SECONDS = 180.0
# Si lo sacan del canal otra vez en este rato, es que no lo quieren ahí.
KICK_WINDOW = 60.0
# Cada cuánto se refresca la barra de progreso del mensaje.
TICK_SECONDS = 12.0
AUTOPLAY_FREE_LIMIT = 20


class GuildPlayer:
    """Manages audio playback, queueing, and pre-fetching for a Discord Guild."""

    def __init__(self, cog: Any, guild: discord.Guild):
        self.cog = cog
        self.guild = guild
        self.bot = cog.bot
        self.voice_client: Optional[discord.VoiceClient] = None
        self.queue: List[MusicTrack] = []
        self.history: List[str] = []
        self.previous_tracks: List[MusicTrack] = []
        self.current: Optional[MusicTrack] = None
        self.volume: float = 1.0
        self.loop_mode: str = "off"  # "off", "song", "queue"
        self.audio_filter: Optional[str] = None
        self.autoplay: bool = True
        self.seek_offset: float = 0.0
        self.is_paused: bool = False
        self.is_seeking: bool = False
        self.is_247: bool = False
        self.radio_mode: Optional[str] = None
        self.text_channel: Optional[discord.TextChannel] = None
        self.np_message: Optional[discord.Message] = None
        self.prefetched_track: Optional[MusicTrack] = None
        self.autoplay_pool: List[MusicTrack] = []
        self.ai_session_context: Optional[dict] = None
        self.last_error: Optional[str] = None  # por qué no se pudo entrar al canal
        self.last_channel_id: Optional[int] = None
        self._autoplay_fetch_count: int = 0
        self._disconnect_task: Optional[asyncio.Task] = None
        self._empty_task: Optional[asyncio.Task] = None
        self._prefetch_task: Optional[asyncio.Task] = None
        self._prime_task: Optional[asyncio.Task] = None
        self._ticker: Optional[asyncio.Task] = None
        self._prefetching_autoplay: bool = False
        self._last_voice_status: Optional[tuple[int, Optional[str]]] = None
        self._bridge: Optional[BridgeSource] = None
        self._primed: Optional[MusicTrack] = None
        self._skip_requested: bool = False
        self._loading: bool = False  # se está preparando la canción: aún no suena
        self._fails: int = 0
        self._reopens: int = 0
        self._unplayable: set[str] = set()
        self._last_removed: float = 0.0
        self._recovering: bool = False
        self._end_error: Optional[Exception] = None  # con qué error terminó la última canción
        self._connect_lock = asyncio.Lock()
        self._np_lock = asyncio.Lock()
        # Cada reproducción lleva un número. El aviso de «terminó» de una que ya fue sustituida
        # (seek, replay, anterior, filtro) se ignora.
        self._play_token: int = 0
        self._play_request: int = 0

    # ------------------------------------------------------------------ estado

    @property
    def position(self) -> float:
        """Segundo por el que va la canción, según lo que de verdad ha sonado."""
        if not self.current:
            return 0.0
        if self._loading or self._bridge is None:
            return max(0.0, self.seek_offset)
        return max(0.0, self.seek_offset + self._bridge.played * FRAME_SECONDS * filter_speed(self.audio_filter))

    def get_progress_bar(self, length: int = 14) -> str:
        if not self.current or self.current.duration <= 0:
            return "🔘" + "─" * (length - 1)
        ratio = min(self.position, self.current.duration) / self.current.duration
        idx = max(0, min(length - 1, int(round(ratio * (length - 1)))))
        bar = list("─" * length)
        bar[idx] = "🔘"
        return "".join(bar)

    def unheard_reason(self) -> Optional[str]:
        """Por qué nadie oye la canción ahora mismo, o ``None``."""
        client = self.voice_client
        if client is None or self.current is None or not client.is_connected() or not client.is_playing():
            return None
        return voice_engine.why_unheard(client)

    def session_tracks(self) -> List[MusicTrack]:
        """Lo que ha sonado en la sesión, de antiguo a actual, para el recomendador."""
        tracks = list(self.previous_tracks)
        if self.current and (not tracks or tracks[-1] is not self.current):
            tracks.append(self.current)
        return tracks

    def _spawn(self, coro: Any) -> Optional[asyncio.Task]:
        """Lanza una tarea desde código que no es async. Sin bucle (pruebas) no hace nada."""
        try:
            task = asyncio.get_running_loop().create_task(coro)
        except RuntimeError:
            coro.close()
            return None
        task.add_done_callback(_log_failure)
        return task

    async def _say(self, text: str) -> None:
        if self.text_channel is None:
            return
        try:
            await self.text_channel.send(text)
        except discord.DiscordException as exc:
            logger.info(f"No pude avisar en el canal: {exc}")

    # ---------------------------------------------------------------- conexión

    def channel_problem(self, channel: Any) -> Optional[str]:
        """Por qué el bot no podría sonar en ese canal, antes de intentarlo."""
        me = getattr(self.guild, "me", None)
        if me is None or not hasattr(channel, "permissions_for"):
            return None
        perms = channel.permissions_for(me)
        if perms.connect is False or perms.view_channel is False:
            return "No tengo permiso para entrar en tu canal de voz."
        if perms.speak is False:
            return "No tengo permiso para **hablar** en tu canal de voz: entraría, pero nadie me oiría."
        limit = getattr(channel, "user_limit", 0)
        states = getattr(channel, "voice_states", None)
        if isinstance(limit, int) and limit and isinstance(states, dict) and perms.move_members is False:
            inside = self.bot.user is not None and self.bot.user.id in states
            if len(states) >= limit and not inside:
                return "Tu canal de voz está lleno."
        return None

    async def connect_voice(self, channel: discord.VoiceChannel) -> bool:
        self.cancel_disconnect()
        problem = self.channel_problem(channel)
        if problem:
            self.last_error = problem
            return False
        async with self._connect_lock:  # dos /play a la vez no abren dos conexiones
            self.last_error = None
            await self._wait_rejoin()
            client = self.voice_client
            try:
                if client is not None and client.is_connected():
                    if client.channel is None or client.channel.id != channel.id:
                        await client.move_to(channel)
                else:
                    await voice_engine.drop_dead_clients(self.bot, self.guild.id)
                    # Con reconexión: ante un corte, el motor de voz vuelve solo y la canción espera.
                    self.voice_client = await channel.connect(reconnect=True, timeout=20.0, self_deaf=True)
            except asyncio.TimeoutError:
                self.last_error = "Discord no respondió al entrar en el canal de voz. Inténtalo otra vez."
            except discord.DiscordException as exc:
                self.last_error = f"No pude entrar en el canal de voz: {exc}"
            except Exception as exc:
                logger.exception("Error connecting to voice")
                self.last_error = f"No pude entrar en el canal de voz: {exc}"
            if self.last_error:
                logger.error(f"Voz en {self.guild.id}: {self.last_error}")
                return False
            self.last_channel_id = channel.id
            return True

    async def ensure_voice(self, channel: Any) -> Optional[str]:
        """Que Dabot esté en un canal de voz. Devuelve el motivo si no puede."""
        if self._connected():
            return None
        if channel is None:
            return "Entra en un canal de voz para que Dabot pueda unirse."
        if await self.connect_voice(channel):
            return None
        return self.last_error or "No se pudo entrar en tu canal de voz."

    def busy_elsewhere(self, channel: Any) -> bool:
        """¿Está Dabot sonando en otro canal de voz de este servidor?"""
        client = self.voice_client
        return bool(
            client and client.is_connected() and client.channel and client.channel.id != channel.id
            and (client.is_playing() or self.current)
        )

    def _connected(self) -> bool:
        return bool(self.voice_client and self.voice_client.is_connected())

    async def _wait_rejoin(self, timeout: float = 20.0) -> bool:
        """Si el motor de voz está volviendo al canal él solo, espera a que termine."""
        deadline = time.monotonic() + timeout
        while not self._connected() and voice_engine.is_rejoining(self.guild) and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
        return self._connected()

    def cancel_disconnect(self):
        if self._disconnect_task and not self._disconnect_task.done():
            self._disconnect_task.cancel()
        self._disconnect_task = None

    def schedule_disconnect(self, delay: float = IDLE_SECONDS):
        """Se va si en ``delay`` segundos no suena nada."""
        if self.is_247:
            return
        self.cancel_disconnect()

        async def _disconnect():
            try:
                await asyncio.sleep(delay)
                if self.voice_client and not self.current and not self.queue and not self.is_247:
                    await self.stop()
                    if self.text_channel:
                        embed = discord.Embed(
                            title="💤 Desconectado por inactividad",
                            description="No se reprodujo ninguna canción en 3 minutos. ¡Hasta pronto!",
                            color=discord.Color.dark_gray()
                        )
                        await self.text_channel.send(embed=embed)
            except asyncio.CancelledError:
                pass
            except Exception as e:
                logger.debug(f"Disconnect task error: {e}")

        self._disconnect_task = asyncio.create_task(_disconnect())

    def listeners(self) -> Optional[int]:
        """Personas (no bots) en el canal de Dabot. ``None`` si no se sabe."""
        channel = self.voice_client.channel if self.voice_client else None
        states = getattr(channel, "voice_states", None)
        if not isinstance(states, dict):
            return None
        count = 0
        for user_id in states:
            member = self.guild.get_member(user_id)
            if user_id == getattr(self.bot.user, "id", None) or (member is not None and member.bot):
                continue
            count += 1
        return count

    def note_listeners(self) -> None:
        """Alguien entró o salió: si el canal se quedó vacío, empieza la cuenta para irse."""
        alone = self.listeners() == 0
        running = self._empty_task is not None and not self._empty_task.done()
        if not alone or self.is_247:
            if running:
                self._empty_task.cancel()
            return
        if running:
            return

        async def leave_if_empty() -> None:
            await asyncio.sleep(EMPTY_SECONDS)
            if self.is_247 or self.listeners() != 0:
                return
            await self.stop()
            await self._say("👋 Me salí porque el canal se quedó vacío.")

        self._empty_task = self._spawn(leave_if_empty())

    async def removed_from_voice(self, channel: Any) -> None:
        """El bot salió del canal sin pedirlo: o un corte de Discord, o alguien lo echó."""
        if self.voice_client is not None and self.voice_client.is_connected():
            return  # aviso atrasado: ya está dentro otra vez
        if self.voice_client is None and self.current is None:
            return  # salió porque se lo pidieron (stop); no hay nada que recoger
        now = time.monotonic()
        again = now - self._last_removed < KICK_WINDOW
        self._last_removed = now
        alive = self.current is not None or self.is_247
        if not alive or again or await self._kicked_by_someone():
            await self.stop()
            if channel is not None:
                await self.update_voice_status(None, channel=channel)
            return
        self.last_channel_id = getattr(channel, "id", None) or self.last_channel_id
        self._play_token += 1
        await self.recover_voice()

    async def _kicked_by_someone(self) -> bool:
        """¿Hay constancia de que un moderador desconectó a alguien ahora mismo?"""
        me = getattr(self.guild, "me", None)
        if me is None or not me.guild_permissions.view_audit_log:
            return False
        try:
            async for entry in self.guild.audit_logs(limit=2, action=discord.AuditLogAction.member_disconnect):
                if (discord.utils.utcnow() - entry.created_at).total_seconds() < 12:
                    return True
        except Exception as exc:
            logger.info(f"No pude mirar el registro de auditoría: {exc or type(exc).__name__}")
        return False

    async def recover_voice(self) -> bool:
        """Vuelve al canal y sigue la misma canción por donde iba."""
        if self._recovering:
            return False
        self._recovering = True
        try:
            track, position, paused = self.current, self.position, self.is_paused
            channel = self.guild.get_channel(self.last_channel_id) if self.last_channel_id else None
            if channel is None:
                await self.stop()
                return False
            for attempt in range(4):
                await asyncio.sleep(0.6 if attempt == 0 else min(8.0, 1.5 * 2**attempt))
                if self.current is not track:
                    return False  # mientras tanto lo pararon
                if await self.connect_voice(channel):
                    break
            else:
                await self._say("⚠️ Discord me cortó la voz y no consigo volver al canal. Ponme la canción otra vez cuando quieras.")
                await self.stop()
                return False
            logger.info(f"Volví a la voz en {self.guild.name}")
            if track is None or self.current is not track:
                return True
            started = await self.play_track(track, seek_seconds=0.0 if track.platform == "radio" else position)
            if started and paused:
                self.pause()
            return started
        finally:
            self._recovering = False

    async def warn_unheard(self, reason: str, text: str) -> None:
        """Lo que suena no se oye: se dice en el canal y se enseña en el reproductor."""
        logger.warning(f"No se me oye en {self.guild.name}: {voice_engine.REASON_TEXT.get(reason, reason)}")
        await self._say(text)
        await self.update_np_message()
        await self.sync_state()

    # ------------------------------------------------------------- reproducción

    async def play_track(self, track: MusicTrack, seek_seconds: float = 0.0) -> bool:
        """Pone una canción. Devuelve si ha empezado; si no, ya habrá dicho por qué."""
        self.cancel_disconnect()
        self._play_request += 1
        request = self._play_request
        if not await self._voice_for(track) or request != self._play_request:
            return False

        self.current = track
        self.is_paused = False
        self.seek_offset = max(0.0, seek_seconds)
        self._skip_requested = False
        if track.platform != "radio":
            self.radio_mode = None
        # Mientras carga, ni el final de la canción anterior ni la que hubiera preparada cuentan.
        self._loading = True
        self._drop_primed()

        reason = await prepare_track(track)
        if request != self._play_request:
            return False  # mientras se preparaba pidieron otra cosa: esa manda
        if reason is not None:
            await self._failed(track, reason)
            return False
        if not await self._voice_for(track) or request != self._play_request:
            return False
        self.current = track
        try:
            self._start(track, self.seek_offset)
        except Exception as exc:
            logger.exception(f"Error launching playback for {track.title}")
            await self._failed(track, str(exc) or type(exc).__name__)
            return False
        logger.info(f"Started playback in {self.guild.name}: {track.title} (vol: {self.volume})")
        await self._announce(track)
        return True

    async def _voice_for(self, track: MusicTrack) -> bool:
        """Que haya voz para poner ``track``. Si no la hay, la canción queda la primera de la cola."""
        if self._connected() or await self._wait_rejoin():
            return True
        channel = self.guild.get_channel(self.last_channel_id) if self.last_channel_id else None
        if channel is not None and await self.connect_voice(channel):
            return True
        logger.warning(f"No puedo poner {track.title}: no estoy en un canal de voz")
        if track not in self.queue:
            self.queue.insert(0, track)
        self.current = None
        self._loading = False
        await self.sync_state()
        return False

    def _drop_primed(self) -> None:
        """Olvida la canción que hubiera preparada para encadenar."""
        self._primed = None
        if self._bridge is not None and not self._bridge.dead:
            self._bridge.clear_next()

    def _start(self, track: MusicTrack, offset: float) -> None:
        """Abre la canción y la pone a sonar, sin parar el reproductor si ya estaba en marcha."""
        client = self.voice_client
        assert client is not None
        source = open_source(track, offset=offset, filter_name=self.audio_filter, volume=self.volume)
        frames = expected_frames(track.duration, offset, filter_speed(self.audio_filter))
        self._primed = None
        self._reopens = 0
        bridge = self._bridge
        active = client.is_playing() or client.is_paused()
        if bridge is not None and not bridge.dead and active:
            bridge.volume = self.volume
            bridge.use(source, frames)
            if client.is_paused():
                client.resume()
        else:
            # stop() avisa del final desde el hilo de audio un instante después. Con el número
            # nuevo ese aviso ya no cuenta y no salta a la siguiente canción.
            self._play_token += 1
            token = self._play_token
            bridge = BridgeSource(self._signal_transition, self._signal_broken)
            bridge.volume = self.volume
            bridge.use(source, frames)
            self._bridge = bridge
            if active:
                client.stop()
            client.play(
                bridge,
                after=lambda error, token=token: self._after_playback(error, token),
                **voice_engine.play_options(client.channel),
            )
        self.seek_offset = offset
        self.is_paused = False
        self._loading = False

    async def _announce(self, track: MusicTrack) -> None:
        """Lo que va después de empezar una canción: mensajes, web, letra y la siguiente."""
        if track.platform != "radio":
            if not track.lyrics:
                self._spawn(fetch_track_lyrics(track))
            self.trigger_prefetch(force=True)
        # Discord limita los cambios de estado del canal: que esa espera no frene lo demás.
        self._spawn(self.update_voice_status(track))
        await self.update_np_message()
        await self.sync_state()
        self._ensure_ticker()

    async def _failed(self, track: MusicTrack, reason: str) -> None:
        """No se pudo poner una canción: se dice y se pasa a la siguiente (sin insistir para siempre)."""
        self._loading = False
        self._fails += 1
        if track.id:
            self._unplayable.add(track.id)
        info_store().forget(track.id)
        logger.warning(f"No pude reproducir {track.title}: {reason}")
        if self._fails >= MAX_FAILS:
            self.current = None
            await self._say(f"⚠️ No pude poner **{track.title}** ({reason}). Van {self._fails} seguidas, así que paro aquí.")
            self._fails = 0
            await self._idle()
            return
        await self._say(f"⚠️ Salto **{track.title}**: {reason}.")
        await self._advance()

    async def _idle(self) -> None:
        """Se acabó lo que había que poner."""
        self.current = None
        self._loading = False
        self._drop_primed()
        await self.update_np_message(finished=True)
        await self.sync_state()
        if not self.is_247:
            self.schedule_disconnect()

    # ---- avisos que llegan desde el hilo de audio
    def _after_playback(self, error: Optional[Exception], token: Optional[int] = None):
        if error:
            logger.error(f"Playback error in guild {self.guild.id}: {error}")
        if self.is_seeking:
            return
        if token is not None and token != self._play_token:
            return
        self._end_error = error
        asyncio.run_coroutine_threadsafe(self.on_track_end(token), self.bot.loop)

    def _signal_transition(self) -> None:
        self.bot.loop.call_soon_threadsafe(lambda: self._spawn(self._on_transition()))

    def _signal_broken(self, reason: str) -> None:
        self.bot.loop.call_soon_threadsafe(lambda: self._spawn(self._reopen(reason)))

    async def _reopen(self, reason: str) -> None:
        """La canción se cortó a mitad: se abre otra vez por donde iba."""
        track, bridge = self.current, self._bridge
        if track is None or bridge is None or bridge.dead:
            return
        if self._reopens >= MAX_REOPENS:
            logger.info(f"{track.title} se cortó otra vez ({reason}); paso a la siguiente")
            return
        self._reopens += 1
        position = self.position
        logger.info(f"{track.title} se cortó en {position:.0f} s ({reason}); sigo por ahí")
        info_store().forget(track.id)
        failure = await prepare_track(track, timeout=12.0)
        if failure is not None or self.current is not track or bridge is not self._bridge or bridge.dead:
            return
        source = open_source(track, offset=position, filter_name=self.audio_filter, volume=self.volume)
        frames = expected_frames(track.duration, position, filter_speed(self.audio_filter))
        bridge.use(source, frames, keep_next=True)
        self.seek_offset = position

    async def _on_transition(self) -> None:
        """El encadenador ya está sonando la siguiente: se actualiza todo lo demás."""
        new, bridge = self._primed, self._bridge
        if new is None or bridge is None or bridge.dead or self._loading:
            return
        old, replay = self.current, self.current is new
        if old is not None and not replay:
            self._remember(old)
            if self.loop_mode == "queue":
                self.queue.append(old)
        if not replay:
            if self.queue and self.queue[0].id == new.id:
                self.queue.pop(0)
            elif self.prefetched_track is not None and self.prefetched_track.id == new.id:
                self.prefetched_track = None
                await self._count_autoplay()
        self._primed = None
        self._skip_requested = False
        self._fails = 0
        self._reopens = 0
        self.current = new
        self.seek_offset = 0.0
        self.is_paused = False
        logger.info(f"Encadené {new.title}")
        await self._announce(new)

    async def on_track_end(self, token: Optional[int] = None):
        """Called automatically when a track finishes."""
        if token is not None and token != self._play_token:
            return
        error, self._end_error = self._end_error, None
        if not self.current or self._loading:
            return  # nada que cerrar, o ya se está preparando otra
        client = self.voice_client
        if client is None or not client.is_connected():
            # La voz murió: no es el final de la canción. Si lo echaron, ``removed_from_voice`` lo
            # sabrá antes; esto es por si el aviso de salida no llega.
            track = self.current
            await asyncio.sleep(2.0)
            client = self.voice_client
            alive = client is not None and client.is_connected()
            if self.current is track and not alive and not voice_engine.is_rejoining(self.guild):
                await self.recover_voice()
            return

        finished = self.current
        skipping, self._skip_requested = self._skip_requested, False

        # 0. La emisora se cayó y no volvió sola
        if finished.platform == "radio" and self.radio_mode and not skipping:
            self._fails += 1
            radio_track = create_radio_track(self.radio_mode, "Dabot Radio 24/7")
            if radio_track and self._fails < MAX_FAILS:
                await asyncio.sleep(min(15.0, 2.0**self._fails))
                if self.current is finished:
                    station = self.radio_mode
                    await self.play_track(radio_track)
                    self.radio_mode = station
                return
            await self._say(f"⚠️ La emisora **{finished.title}** no responde.")

        if error:
            await self._say(f"⚠️ **{finished.title}** se cortó: {str(error)[:150]}")
            info_store().forget(finished.id)
        else:
            self._fails = 0

        # 1. Loop single song (si la saltan, se pasa a la siguiente)
        if self.loop_mode == "song" and not skipping and not error:
            await self.play_track(finished)
            return

        self._remember(finished)

        # 2. Loop queue
        if self.loop_mode == "queue" and not error:
            self.queue.append(finished)

        await self._advance()

    def _remember(self, track: MusicTrack) -> None:
        if track.id and track.platform != "radio":
            self.history.append(track.id)
            del self.history[:-60]
        if track.platform != "radio":
            self.previous_tracks.append(track)
            del self.previous_tracks[:-60]

    async def _advance(self) -> None:
        """Pone lo que toque: la cola o, si está vacía, el autoplay."""
        if self.queue:
            await self.play_track(self.queue.pop(0))
            return
        if self.autoplay and self.previous_tracks and await self._check_autoplay_limit():
            request = self._play_request
            chosen = self.prefetched_track
            self.prefetched_track = None
            if chosen is None or chosen.id in self.history or chosen.id in self._unplayable or not autoplay_ok(chosen):
                chosen = await self._pick_autoplay_track()
            if request != self._play_request:
                return  # mientras se buscaba pidieron otra cosa
            if chosen is not None and autoplay_ok(chosen):
                await self._count_autoplay()
                await self.play_track(chosen)
                return
        await self._idle()

    async def play_next(self):
        """Force play next track in queue or autoplay."""
        await self._advance()

    # ------------------------------------------------------------ lo siguiente

    def _peek_next(self) -> Optional[MusicTrack]:
        """Qué sonará después, sin sacarlo de la cola."""
        if self.loop_mode == "song" and self.current is not None and not self._skip_requested:
            return self.current
        if self.queue:
            return self.queue[0]
        if self.loop_mode == "queue" and self.current is not None:
            return self.current
        if self.autoplay and self.loop_mode == "off":
            return self.prefetched_track
        return None

    def trigger_prefetch(self, force: bool = False):
        """Deja preparado lo que viene: baja las dos siguientes y elige la del autoplay."""
        if self._prefetch_task and not self._prefetch_task.done():
            if not (force or (self.queue and self._prefetching_autoplay)):
                self._schedule_prime()
                return
            self._prefetch_task.cancel()
        self._prefetch_task = self._spawn(self._prefetch())
        self._schedule_prime()

    async def _prefetch(self) -> None:
        try:
            for track in self.queue[:2]:
                if track.platform == "radio" or track.id in self._unplayable:
                    continue
                if not track.lyrics:
                    self._spawn(fetch_track_lyrics(track))
                if audio_cache().stored(track.id) is None:
                    await download_track_file(track)
            if len(self.queue) <= 1 and self.autoplay and self.current and self.current.platform != "radio":
                self._prefetching_autoplay = True
                held = self.prefetched_track
                if held is not None and (held.id in self.history or held.id in self._unplayable):
                    held = self.prefetched_track = None
                if held is None:
                    held = await self._pick_autoplay_track()
                    if held is not None and autoplay_ok(held):
                        self.prefetched_track = held
                        await self.update_np_message()
                if self.prefetched_track is not None:
                    if not self.prefetched_track.lyrics:
                        self._spawn(fetch_track_lyrics(self.prefetched_track))
                    await download_track_file(self.prefetched_track)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.info(f"No pude adelantar la siguiente canción: {e or type(e).__name__}")
        finally:
            self._prefetching_autoplay = False

    def _schedule_prime(self) -> None:
        """Prepara el encadenado sin hueco con la siguiente canción."""
        if self._prime_task is not None and not self._prime_task.done():
            return
        self._prime_task = self._spawn(self._prime_loop())

    async def _prime_loop(self) -> None:
        while True:
            bridge = self._bridge
            if bridge is None or bridge.dead or self.current is None:
                return
            if not self._loading:
                await self._prime_once(bridge)
            await asyncio.sleep(0.5)

    async def _prime_once(self, bridge: BridgeSource) -> None:
        nxt = self._peek_next()
        if self._primed is not None and (nxt is None or nxt.id != self._primed.id or not bridge.has_next()):
            if bridge.fading:
                return
            bridge.clear_next()
            self._primed = None
        if nxt is None or self._primed is not None or bridge.fading or bridge.has_next():
            return
        if nxt.platform == "radio" or self.current is None or self.current.platform == "radio" or nxt.id in self._unplayable:
            return
        if nxt is self.prefetched_track and not await self._autoplay_left():
            return
        stored = audio_cache().stored(nxt.id) is not None
        if not stored:
            if not self.current.duration:
                return
            # Sin archivo se espera al final: si es un directo o muy largo, se abre en streaming.
            remaining = (self.current.duration - self.position) / filter_speed(self.audio_filter)
            if remaining > audio_pipeline.PRIME_AHEAD:
                return
        reason = await prepare_track(nxt)
        if reason is not None:
            self._unplayable.add(nxt.id)
            if nxt is self.prefetched_track:
                self.prefetched_track = None
                self.trigger_prefetch(force=True)
            return
        if self._loading or bridge is not self._bridge or bridge.dead or bridge.has_next() or self._peek_next() is not nxt:
            return
        source = open_source(nxt, filter_name=self.audio_filter, volume=self.volume)
        bridge.prime(source, expected_frames(nxt.duration, 0.0, filter_speed(self.audio_filter)))
        self._primed = nxt

    # ---------------------------------------------------------------- autoplay

    async def _pick_autoplay_track(self) -> Optional[MusicTrack]:
        """
        La siguiente canción del autoplay.

        Se le pide cada vez al recomendador con la sesión completa: parte de lo que la
        gente pidió (no de la última recomendación, para no ir desviándose de género),
        no repite canción ni encadena el mismo artista, y evita mixes y versiones raras.
        Las radios quedan en caché, así que de la segunda en adelante es inmediato.
        """
        base_track = self.current or (self.previous_tracks[-1] if self.previous_tracks else None)
        if not base_track:
            return None
        history_set = set(self.history) | self._unplayable
        history_set.add(base_track.id)
        history_set.update(t.id for t in self.queue if t.id)

        # Lo que quedara de una búsqueda anterior (camino antiguo) se aprovecha primero.
        while self.autoplay_pool:
            candidate = self.autoplay_pool.pop(0)
            if candidate.id not in history_set and autoplay_ok(candidate):
                return candidate

        self._autoplay_fetch_count += 1
        candidates = await fetch_autoplay_candidates(
            base_track,
            history_set,
            seed_offset=(self._autoplay_fetch_count % 10) * 3,
            ai_context=self.ai_session_context,
            session=self.session_tracks(),
            count=1,
        )
        fresh = [c for c in candidates if c.id not in history_set and autoplay_ok(c)]
        if not fresh:
            return None
        # Solo el camino antiguo devuelve varias sin tener en cuenta la sesión: esas sí se guardan.
        self.autoplay_pool = [c for c in fresh[1:] if not getattr(c, "vetted", False)]
        return fresh[0]

    async def _autoplay_used(self) -> int:
        row = await self.bot.db.fetch(
            "SELECT count FROM music_autoplay_usage WHERE guild_id = ? AND usage_date = ?",
            self.guild.id, datetime.date.today().isoformat()
        )
        return row[0] if row else 0

    async def _autoplay_left(self) -> bool:
        """¿Queda autoplay gratis hoy? Solo mira, no gasta."""
        if await self.bot.db.is_guild_premium(self.guild, self.bot):
            return True
        return await self._autoplay_used() < AUTOPLAY_FREE_LIMIT

    async def _count_autoplay(self) -> None:
        if await self.bot.db.is_guild_premium(self.guild, self.bot):
            return
        await self.bot.db.execute(
            """INSERT INTO music_autoplay_usage (guild_id, usage_date, count) VALUES (?, ?, 1)
               ON CONFLICT(guild_id, usage_date) DO UPDATE SET count = count + 1""",
            self.guild.id, datetime.date.today().isoformat()
        )

    async def _check_autoplay_limit(self) -> bool:
        """Check if guild has remaining autoplay quota today (and say so if it does not)."""
        if not await self._autoplay_left():
            if self.text_channel:
                embed = discord.Embed(
                    title="🛑 Límite de Autoplay Diario Alcanzado",
                    description=(
                        "Has alcanzado el límite gratuito de **20 canciones de autoplay por día** en este servidor.\n"
                        "⭐ Con **Dabot Premium**, el autoplay de canciones similares es **100% ilimitado 24/7**.\n"
                        "Puedes seguir añadiendo canciones manualmente con `/play`."
                    ),
                    color=discord.Color.orange()
                )
                try:
                    await self.text_channel.send(embed=embed)
                except discord.DiscordException:
                    pass
            return False
        return True

    # ----------------------------------------------------------------- mandos

    def pause(self):
        if self.voice_client and self.voice_client.is_playing():
            self.voice_client.pause()
            self.is_paused = True
            self._spawn(self.sync_state())

    def resume(self):
        if self.voice_client and self.voice_client.is_paused():
            self.voice_client.resume()
            self.is_paused = False
            self._spawn(self.sync_state())

    def skip(self):
        client = self.voice_client
        if client is None:
            return
        current = self.current
        active = client.is_playing() or client.is_paused()
        if current is not None and not active:
            # Todavía se está preparando: se deja y se pasa a la siguiente.
            self._play_request += 1
            self._spawn(self._advance())
            return
        if not active:
            return
        if current and not current.requester_id and current.platform != "radio":
            # Saltar una recomendación nada más empezar cuenta como «esta no».
            if self.position < 30 or (current.duration and self.position < 0.25 * current.duration):
                current.skipped = True
        self._skip_requested = True
        bridge = self._bridge
        if bridge is not None and not bridge.dead and self._primed is not None:
            upcoming = self._peek_next()
            if upcoming is None or upcoming.id != self._primed.id:
                # Lo preparado ya no es lo que toca: acaban de cambiar la cola, o era la misma otra vez.
                bridge.clear_next()
                self._primed = None
            elif bridge.has_next() and bridge.advance_now(cut=not bridge.next_ready()):
                # La siguiente ya está abierta: cambio inmediato.
                if client.is_paused():
                    client.resume()
                return
        client.stop()

    async def seek(self, seconds: float):
        if not self.current or self.current.platform == "radio":
            return
        seconds = max(0.0, min(float(seconds), max(0.0, float(self.current.duration or 3600) - 1.0)))
        await self.play_track(self.current, seek_seconds=seconds)

    def set_volume(self, vol_percent: int):
        vol_percent = max(5, min(150, int(vol_percent)))
        self.volume = vol_percent / 100.0
        if self._bridge is not None:
            self._bridge.volume = self.volume
        self._spawn(self.sync_state())

    def shuffle(self):
        random.shuffle(self.queue)
        self.trigger_prefetch(force=True)
        self._spawn(self.sync_state())

    def remove(self, index: int) -> Optional[MusicTrack]:
        if 0 <= index < len(self.queue):
            removed = self.queue.pop(index)
            self.trigger_prefetch(force=True)
            self._spawn(self.sync_state())
            return removed
        return None

    def clear(self):
        self.queue.clear()
        self.prefetched_track = None
        self.autoplay_pool.clear()
        self._autoplay_fetch_count = 0
        self.ai_session_context = None
        if self._prefetch_task and not self._prefetch_task.done():
            self._prefetch_task.cancel()
        if self.current is not None:
            self.trigger_prefetch(force=True)
        self._spawn(self.sync_state())

    async def stop(self):
        self._play_request += 1
        self._play_token += 1
        self._loading = False
        self.queue.clear()
        self.current = None
        self.radio_mode = None
        self.is_paused = False
        self.prefetched_track = None
        self._primed = None
        self._fails = 0
        self.autoplay_pool.clear()
        self._autoplay_fetch_count = 0
        self.ai_session_context = None
        me = asyncio.current_task()
        for task in (self._prefetch_task, self._prime_task, self._ticker, self._empty_task, self._disconnect_task):
            if task is not None and task is not me and not task.done():
                task.cancel()
        self._disconnect_task = None
        client, self.voice_client = self.voice_client, None
        bridge, self._bridge = self._bridge, None
        if client is not None and client.channel:
            await self.update_voice_status(None, channel=client.channel)
        if client is not None:
            try:
                client.stop()
                await voice_engine.leave(client)
            except Exception as e:
                logger.debug(f"Disconnect error: {e}")
        if bridge is not None:
            bridge.cleanup()
        await self.update_np_message(finished=True)
        await self.sync_state()

    async def start_ai_session(self, ai_data: dict, requester: Any) -> Tuple[Optional[MusicTrack], List[MusicTrack]]:
        """
        Starts an AI-curated music session. Resolves the first track immediately to begin playback
        instantly, then resolves remaining tracks in parallel and populates the queue.
        Also sets ai_session_context to ensure autoplay continues adhering to this style.
        """
        self.ai_session_context = ai_data
        tracks_meta = ai_data.get("tracks") or []
        if not tracks_meta:
            return None, []

        from utils.ai_music import resolve_single_flat_track, resolve_ai_tracks_batch

        # 1. Resolve first track fast for immediate playback
        first_track = None
        for t_meta in tracks_meta[:3]:
            cand = await resolve_single_flat_track(t_meta.get("query", ""), requester)
            if cand:
                first_track = cand
                break

        if not first_track:
            return None, []

        # Play or enqueue first track
        was_playing = self.current or (self.voice_client and self.voice_client.is_playing())
        if not was_playing:
            await self.play_track(first_track)
        else:
            self.queue.append(first_track)

        # 2. Resolve remaining tracks in parallel
        remaining_queries = [t.get("query") for t in tracks_meta if t.get("query")][1:]
        resolved_batch = await resolve_ai_tracks_batch(remaining_queries, requester, max_concurrency=4)
        for t in resolved_batch:
            if t.id != first_track.id and t.id not in [q.id for q in self.queue]:
                self.queue.append(t)

        self.trigger_prefetch()
        await self.sync_state()
        await self.update_np_message()
        return first_track, resolved_batch

    # --------------------------------------------------------------- mensajes

    def _ensure_ticker(self) -> None:
        if self._ticker is None or self._ticker.done():
            self._ticker = self._spawn(self._tick())

    async def _tick(self) -> None:
        """Mueve la barra de progreso del mensaje mientras suena."""
        while self.current is not None:
            await asyncio.sleep(TICK_SECONDS)
            if self.current is not None and self.np_message is not None and not self.is_paused:
                await self.update_np_message()

    async def update_voice_status(
        self,
        track: Optional[MusicTrack] = None,
        *,
        channel: Optional[discord.abc.GuildChannel] = None,
    ) -> None:
        """Actualiza el estado de la llamada (Voice Channel Status) con la canción y el artista."""
        status: Optional[str] = None
        if track is not None:
            text = f"🎶 {getattr(track, 'label', track.title)}"
            status = text if len(text) <= 500 else text[:497] + "..."

        if channel is None and self.voice_client:
            channel = self.voice_client.channel
        if not isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
            return
        target_key = (channel.id, status)
        if self._last_voice_status == target_key:
            return
        try:
            await channel.edit(status=status)
            self._last_voice_status = target_key
            logger.info(f"Estado de la llamada actualizado en #{channel.name}: {status or '[limpio]'}")
        except (discord.Forbidden, discord.HTTPException, AttributeError, TypeError) as exc:
            logger.debug(f"No se pudo actualizar el estado de voz en #{getattr(channel, 'name', 'desconocido')}: {exc}")

    async def update_np_message(self, finished: bool = False):
        """Update or send the Now Playing embed in text channel."""
        async with self._np_lock:
            await self._update_np_message(finished)

    async def _update_np_message(self, finished: bool):
        if finished or not self.current:
            self._spawn(self.update_voice_status(None))
        if not self.text_channel:
            return
        if finished or not self.current:
            if self.np_message:
                message, self.np_message = self.np_message, None
                try:
                    embed = discord.Embed(
                        title="🎵 Cola finalizada",
                        description="Todas las canciones han terminado de reproducirse.",
                        color=discord.Color.dark_gray()
                    )
                    await message.edit(content=None, embed=embed, view=None)
                except Exception:
                    pass
            return

        embed = self._now_embed(self.current)
        view = MusicControlView(self.cog, self.guild.id)
        try:
            if self.np_message:
                await self.np_message.edit(content=None, embed=embed, view=view)
            else:
                self.np_message = await self.text_channel.send(embed=embed, view=view)
        except discord.NotFound:
            # Borraron el mensaje: se publica otro.
            try:
                self.np_message = await self.text_channel.send(embed=embed, view=view)
            except discord.DiscordException:
                self.np_message = None
        except discord.DiscordException as exc:
            logger.debug(f"No pude actualizar el reproductor: {exc}")

    def _now_embed(self, track: MusicTrack) -> discord.Embed:
        reason = self.unheard_reason()
        playing = not self.is_paused and reason is None
        embed = discord.Embed(
            title="🎶 Reproduciendo Ahora" if reason is None else "⏳ En espera",
            description=f"**[{track.title}]({track.webpage_url})**\npor `{track.uploader}`",
            color=discord.Color.from_rgb(29, 185, 84) if playing else discord.Color.gold()
        )
        if track.thumbnail:
            embed.set_thumbnail(url=track.thumbnail)
        if reason is not None:
            embed.add_field(name="La canción espera", value=f"{voice_engine.REASON_TEXT[reason].capitalize()}.", inline=False)

        position = self.position
        cur_str = f"{int(position // 60)}:{int(position % 60):02d}"
        embed.add_field(name="Progreso", value=f"`{cur_str}` {self.get_progress_bar()} `{track.duration_formatted}`", inline=False)

        loop_icons = {"off": "❌", "song": "🔂 Canción", "queue": "🔁 Cola"}
        embed.add_field(name="Volumen", value=f"🔊 {int(self.volume * 100)}%", inline=True)
        embed.add_field(name="Bucle", value=loop_icons.get(self.loop_mode, "❌"), inline=True)
        embed.add_field(name="Autoplay", value="📻 Sí" if self.autoplay else "⚪ No", inline=True)

        if self.queue:
            embed.add_field(name="Siguiente en cola", value=f"**{self.queue[0].title}**", inline=False)
        elif self.autoplay and self.prefetched_track:
            embed.add_field(name="Siguiente (Autoplay)", value=f"📻 **{self.prefetched_track.title}**", inline=False)

        embed.set_footer(
            text=f"Pedido por {track.requester_name} • Cola: {len(self.queue)} canciones",
            icon_url=self.guild.icon.url if self.guild.icon else None
        )
        return embed

    # ------------------------------------------------------------------- web

    def _state_track(self) -> Optional[Dict[str, Any]]:
        if self.current is None:
            return None
        data = self.current.to_dict()
        reason = self.unheard_reason()
        if reason is not None:
            data["notice"] = voice_engine.REASON_TEXT[reason]
        return data

    async def sync_state(self):
        """Persist live player state to SQLite for the web dashboard."""
        current = self._state_track()
        cur_track_json = json.dumps(current) if current else None
        queue_json = json.dumps([t.to_dict() for t in self.queue])
        vc_id = self.voice_client.channel.id if (self.voice_client and self.voice_client.channel) else None
        ch_id = self.text_channel.id if self.text_channel else None
        # En espera cuenta como pausa: la barra de la web no puede correr si no suena.
        waiting = self.unheard_reason() is not None
        is_playing = 1 if (self.current and not self.is_paused and not waiting) else 0
        is_paused = 1 if (self.is_paused or waiting) else 0
        is_247_int = 1 if self.is_247 else 0

        await self.bot.db.execute(
            """INSERT INTO music_player_state (
                   guild_id, channel_id, voice_channel_id, is_playing, is_paused,
                   current_track, queue, volume, loop_mode, autoplay, position,
                   is_247, radio_mode, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(guild_id) DO UPDATE SET
                   channel_id = excluded.channel_id,
                   voice_channel_id = excluded.voice_channel_id,
                   is_playing = excluded.is_playing,
                   is_paused = excluded.is_paused,
                   current_track = excluded.current_track,
                   queue = excluded.queue,
                   volume = excluded.volume,
                   loop_mode = excluded.loop_mode,
                   autoplay = excluded.autoplay,
                   position = excluded.position,
                   is_247 = excluded.is_247,
                   radio_mode = excluded.radio_mode,
                   updated_at = excluded.updated_at""",
            self.guild.id, ch_id, vc_id, is_playing, is_paused,
            cur_track_json, queue_json, int(self.volume * 100), self.loop_mode,
            1 if self.autoplay else 0, self.position, is_247_int, self.radio_mode, time.time()
        )
        # Fila propia de este bot, con quién está en su canal: la web enseña a cada usuario
        # solo el bot del canal de voz en el que está.
        me = getattr(self.bot, "user", None)
        if me is None:
            return
        listeners: List[str] = []
        channel = self.voice_client.channel if (self.voice_client and self.voice_client.channel) else None
        if channel is not None:
            try:
                listeners = [str(m.id) for m in channel.members if not m.bot]
            except Exception:
                listeners = []
        try:
            await self.bot.db.execute(
                BOT_STATE_UPSERT,
                self.guild.id, str(me.id), "Dabot", ch_id, vc_id, is_playing, is_paused,
                cur_track_json, queue_json, int(self.volume * 100), self.loop_mode,
                1 if self.autoplay else 0, self.position, is_247_int, self.radio_mode,
                json.dumps(listeners), time.time()
            )
        except Exception as e:
            logger.debug(f"music_bot_state sync error: {e}")

    async def restore(self, row: Dict[str, Any]) -> bool:
        """Sigue donde iba tras un reinicio del bot, si todavía hay alguien escuchando."""
        channel = self.guild.get_channel(row.get("voice_channel_id") or 0)
        if not isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
            return False
        people = [uid for uid in channel.voice_states if not getattr(self.guild.get_member(uid), "bot", False)]
        self.is_247 = bool(row.get("is_247"))
        if not people and not self.is_247:
            return False
        try:
            current = json.loads(row.get("current_track") or "null")
            queue = json.loads(row.get("queue") or "[]")
        except ValueError:
            current, queue = None, []
        radio = row.get("radio_mode")
        if not current and not radio:
            return False
        if row.get("channel_id"):
            self.text_channel = self.guild.get_channel(row["channel_id"])
        self.volume = max(0.05, min(1.5, (row.get("volume") or 100) / 100))
        self.loop_mode = row.get("loop_mode") if row.get("loop_mode") in ("off", "song", "queue") else "off"
        self.autoplay = bool(row.get("autoplay", 1))
        if not await self.connect_voice(channel):
            return False
        if radio and (not current or current.get("platform") == "radio"):
            track = create_radio_track(radio, "Dabot 24/7 Auto-Resume")
            if track is None:
                return False
            started = await self.play_track(track)
            self.radio_mode = radio
            return started
        self.queue = [MusicTrack.from_dict(item) for item in queue if isinstance(item, dict)][:200]
        track = MusicTrack.from_dict(current)
        track.file_path, track.is_downloaded, track.is_downloading = None, False, False
        for item in self.queue:
            item.file_path, item.is_downloaded, item.is_downloading = None, False, False
        position = float(row.get("position") or 0)
        if track.duration and position > track.duration - 3:
            position = 0.0
        return await self.play_track(track, seek_seconds=position)


def _log_failure(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception() is not None:
        logger.error("Falló una tarea del reproductor", exc_info=task.exception())
