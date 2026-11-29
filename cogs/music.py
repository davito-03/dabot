"""
Music Cog for Dabot.
Provides full-featured music streaming, queueing, Spotify/Deezer/Apple Music resolution,
gapless pre-downloading, YouTube suggestions autocomplete, Autoplay (unlimited for Premium,
20/day for Free), volume control, seeking, and dashboard IPC.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import os
import random
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import discord
from discord import app_commands
from discord.ext import commands, tasks

from utils.music_core import (
    MusicTrack,
    extract_track_info,
    download_track_file,
    fetch_autoplay_candidates,
    autoplay_ok,
    is_valid_music_track,
    get_music_suggestions,
    parse_time_str,
    clean_old_cache,
    RADIO_STATIONS,
    create_radio_track,
    fetch_track_lyrics,
)
from utils.music_reco import BOT_STATE_UPSERT
from utils.lyrics_provider import (
    get_lyrics_for_query,
    split_lyrics_to_pages,
)

logger = logging.getLogger("Dabot.Music")

# Segundos que vale una orden llegada desde la web. Pasado ese tiempo no se ejecuta.
COMMAND_MAX_AGE = 20.0
YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")

DJ_BOTS = [
    {
        "id": 981863217515094046,
        "name": "Dabot's DJ 1",
        "role": "Shogun Raiden",
        "label": "Invitar DJ 1 (Raiden)",
        "desc": "La soberana de la eternidad (Genshin Impact). Sonido contundente e impecable para salas principales.",
        "avatar": "https://cdn.discordapp.com/avatars/981863217515094046/303f5528d9002f06c419826699465679.png?size=256",
    },
    {
        "id": 1559685914584948876,
        "name": "Dabot's DJ 2",
        "role": "Lucyna Kushinada (Lucy)",
        "label": "Invitar DJ 2 (Lucy)",
        "desc": "Netrunner de Night City (Cyberpunk: Edgerunners). Ideal para ritmos urbanos, synthwave y noches de charla.",
        "avatar": "https://cdn.discordapp.com/avatars/1559685914584948876/37b61ae590ce29f3982b112328fa3521.png?size=256",
    },
    {
        "id": 1559694177946828870,
        "name": "Dabot's DJ 3",
        "role": "Marin Kitagawa",
        "label": "Invitar DJ 3 (Marin)",
        "desc": "Cosplayer alegre (My Dress-Up Darling). Perfecta para pop, anime, j-pop y energía positiva entre amigos.",
        "avatar": "https://cdn.discordapp.com/avatars/1559694177946828870/536541d3a8d3ac5a71996276ce462023.png?size=256",
    },
    {
        "id": 1559695075494199368,
        "name": "Dabot's DJ 4",
        "role": "L Lawliet",
        "label": "Invitar DJ 4 (L)",
        "desc": "El gran intelecto (Death Note). Diseñado para gaming táctico, lofi beats, estudio y concentración.",
        "avatar": "https://cdn.discordapp.com/avatars/1559695075494199368/2606910c95dc1aadb9d98496c6138fb9.png?size=256",
    },
]


def install_steady_clock():
    """
    Patch discord.player.AudioPlayer._do_run to eliminate packet burst playback.
    When network latency lags behind, standard discord.py loops with 0s delay,
    causing audio skips or chipmunk speedups. This steady clock resets whenever
    lag exceeds 50ms, maintaining pristine steady 20ms audio frame delivery.
    """
    try:
        from discord.player import AudioPlayer, _log
        from discord.enums import SpeakingState

        if getattr(AudioPlayer, "_steady_clock_installed", False):
            return

        def _steady_do_run(self):
            self.loops = 0
            self._start = time.perf_counter()
            client = self.client
            try:
                encoder = getattr(client, "_encoder", None) or getattr(client, "encoder", None)
                if encoder is not None:
                    encoder.set_fec(True)
                    encoder.set_expected_packet_loss_percent(0.15)
                    encoder.set_signal_type("music")
            except Exception:
                pass
            play_audio = client.send_audio_packet
            self._speak(SpeakingState.voice)

            while not self._end.is_set():
                if not self._resumed.is_set():
                    self.send_silence()
                    self._resumed.wait()
                    self.loops = 0
                    self._start = time.perf_counter()
                    continue

                data = self.source.read()

                if not data:
                    if self._current_error is None:
                        source_error = getattr(self.source, "_current_error", None)
                        if source_error:
                            self._current_error = source_error
                    self.stop()
                    break

                if not client.is_connected():
                    _log.debug("Not connected, waiting for %ss...", client.timeout)
                    connected = client.wait_until_connected(client.timeout)
                    if self._end.is_set() or not connected:
                        _log.debug("Aborting playback")
                        return
                    _log.debug("Reconnected, resuming playback")
                    self._speak(SpeakingState.voice)
                    self.loops = 0
                    self._start = time.perf_counter()

                play_audio(data, encode=not self.source.is_opus())
                self.loops += 1

                next_time = self._start + self.DELAY * self.loops
                diff = next_time - time.perf_counter()
                if diff < -0.05:
                    self.loops = 0
                    self._start = time.perf_counter()
                    delay = self.DELAY
                else:
                    delay = max(0.0, self.DELAY + diff)
                time.sleep(delay)

            if client.is_connected():
                self.send_silence()

        AudioPlayer._do_run = _steady_do_run
        AudioPlayer._steady_clock_installed = True
        logger.info("Steady clock installed for jitter-free audio playback.")
    except Exception as e:
        logger.warning(f"Could not patch AudioPlayer clock: {e}")


class MusicControlView(discord.ui.View):
    """Interactive Discord buttons for music player control."""

    def __init__(self, cog: Music, guild_id: int):
        super().__init__(timeout=None)
        self.cog = cog
        self.guild_id = guild_id

    def _get_player(self) -> Optional[GuildPlayer]:
        return self.cog.players.get(self.guild_id)

    @discord.ui.button(emoji="⏯️", style=discord.ButtonStyle.primary, custom_id="music_play_pause")
    async def btn_play_pause(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._get_player()
        if not player or not player.current:
            await interaction.response.send_message("❌ No hay ninguna canción reproduciéndose.", ephemeral=True)
            return
        if player.is_paused:
            player.resume()
            await interaction.response.send_message("▶️ Canción reanudada.", ephemeral=True)
        else:
            player.pause()
            await interaction.response.send_message("⏸️ Canción pausada.", ephemeral=True)
        await player.update_np_message()

    @discord.ui.button(emoji="⏭️", style=discord.ButtonStyle.secondary, custom_id="music_skip")
    async def btn_skip(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._get_player()
        if not player or not player.current:
            await interaction.response.send_message("❌ No hay ninguna canción para saltar.", ephemeral=True)
            return
        title = player.current.title
        player.skip()
        await interaction.response.send_message(f"⏭️ Saltada: **{title}**", ephemeral=True)

    @discord.ui.button(emoji="⏹️", style=discord.ButtonStyle.danger, custom_id="music_stop")
    async def btn_stop(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._get_player()
        if not player:
            await interaction.response.send_message("❌ El reproductor no está activo.", ephemeral=True)
            return
        await player.stop()
        await interaction.response.send_message("⏹️ Reproducción detenida y cola vaciada.", ephemeral=True)

    @discord.ui.button(emoji="🔁", style=discord.ButtonStyle.secondary, custom_id="music_loop")
    async def btn_loop(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._get_player()
        if not player:
            await interaction.response.send_message("❌ El reproductor no está activo.", ephemeral=True)
            return
        modes = ["off", "song", "queue"]
        cur_idx = modes.index(player.loop_mode) if player.loop_mode in modes else 0
        new_mode = modes[(cur_idx + 1) % len(modes)]
        player.loop_mode = new_mode
        labels = {"off": "Desactivado", "song": "Canción actual (1)", "queue": "Toda la cola"}
        await interaction.response.send_message(f"🔁 Modo bucle: **{labels[new_mode]}**", ephemeral=True)
        await player.update_np_message()

    @discord.ui.button(emoji="📻", style=discord.ButtonStyle.secondary, custom_id="music_autoplay")
    async def btn_autoplay(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._get_player()
        if not player:
            await interaction.response.send_message("❌ El reproductor no está activo.", ephemeral=True)
            return
        player.autoplay = not player.autoplay
        estado = "Activado" if player.autoplay else "Desactivado"
        await interaction.response.send_message(f"📻 Autoplay: **{estado}**", ephemeral=True)
        await player.update_np_message()

    @discord.ui.button(emoji="🔀", style=discord.ButtonStyle.secondary, custom_id="music_shuffle")
    async def btn_shuffle(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._get_player()
        if not player or not player.queue:
            await interaction.response.send_message("❌ La cola está vacía.", ephemeral=True)
            return
        player.shuffle()
        await interaction.response.send_message(f"🔀 Cola mezclada ({len(player.queue)} canciones).", ephemeral=True)

    @discord.ui.button(emoji="🔉", style=discord.ButtonStyle.secondary, custom_id="music_vol_down")
    async def btn_vol_down(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._get_player()
        if not player:
            await interaction.response.send_message("❌ El reproductor no está activo.", ephemeral=True)
            return
        cur_vol = int(player.volume * 100)
        new_vol = max(10, cur_vol - 15)
        player.set_volume(new_vol)
        await interaction.response.send_message(f"🔉 Volumen: **{new_vol}%**", ephemeral=True)
        await player.update_np_message()

    @discord.ui.button(emoji="🔊", style=discord.ButtonStyle.secondary, custom_id="music_vol_up")
    async def btn_vol_up(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._get_player()
        if not player:
            await interaction.response.send_message("❌ El reproductor no está activo.", ephemeral=True)
            return
        cur_vol = int(player.volume * 100)
        new_vol = min(150, cur_vol + 15)
        player.set_volume(new_vol)
        await interaction.response.send_message(f"🔊 Volumen: **{new_vol}%**", ephemeral=True)
        await player.update_np_message()

    @discord.ui.button(emoji="☕", label="Lofi", style=discord.ButtonStyle.secondary, custom_id="music_btn_lofi")
    async def btn_lofi(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._get_player()
        if not player:
            await interaction.response.send_message("❌ El reproductor no está activo.", ephemeral=True)
            return
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("❌ Debes estar conectado a un canal de voz.", ephemeral=True)
            return
        await player.connect_voice(interaction.user.voice.channel)
        lofi_track = create_radio_track("lofi", interaction.user)
        player.radio_mode = "lofi"
        player.queue.clear()
        await player.play_track(lofi_track)
        await interaction.response.send_message("☕ **Modo Lofi iniciado**: Transmisión 24/7 en directo.", ephemeral=True)

    @discord.ui.button(emoji="⭐", label="24/7", style=discord.ButtonStyle.success, custom_id="music_btn_247")
    async def btn_247(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._get_player()
        if not player:
            await interaction.response.send_message("❌ El reproductor no está activo.", ephemeral=True)
            return
        is_premium = await self.cog.bot.db.is_guild_premium(interaction.guild, self.cog.bot)
        if not is_premium:
            await interaction.response.send_message(
                "⭐ El **Modo 24/7** es una función exclusiva de **Dabot Premium**.\nConsíguelo en https://dabot.davito.es",
                ephemeral=True
            )
            return
        player.is_247 = not player.is_247
        if player.is_247:
            player.cancel_disconnect()
            await interaction.response.send_message("🟢 **Modo 24/7 activado**: Dabot no se desconectará por inactividad.", ephemeral=True)
        else:
            await interaction.response.send_message("⚪ **Modo 24/7 desactivado**.", ephemeral=True)
        await player.sync_state()

    @discord.ui.button(emoji="📜", label="Letra", style=discord.ButtonStyle.secondary, custom_id="music_btn_lyrics", row=2)
    async def btn_lyrics(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._get_player()
        if not player or not player.current:
            await interaction.response.send_message("❌ No hay ninguna canción reproduciéndose.", ephemeral=True)
            return
        track = player.current
        if track.platform == "radio":
            await interaction.response.send_message("📻 Las estaciones de radio en directo no tienen letra disponible.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        if not track.lyrics:
            await fetch_track_lyrics(track)

        if not track.lyrics:
            await interaction.followup.send(f"❌ No se encontró la letra de **{track.title}** en los proveedores.", ephemeral=True)
            return

        pages = split_lyrics_to_pages(track.lyrics)
        artist = track.lyrics_artist or track.uploader
        display_title = getattr(track, "lyrics_title", None) or track.title
        embed = self.cog.build_lyrics_embed(display_title, artist, pages, 0, track.thumbnail, track.lyrics_provider)
        if len(pages) > 1:
            view = LyricsPaginationView(self.cog, display_title, artist, pages, track.thumbnail, track.lyrics_provider)
            await interaction.followup.send(embed=embed, view=view, ephemeral=True)
        else:
            await interaction.followup.send(embed=embed, ephemeral=True)

    @discord.ui.button(emoji="✨", label="Similar", style=discord.ButtonStyle.secondary, custom_id="music_btn_similar", row=2)
    async def btn_similar(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = self._get_player()
        if not player or not player.current:
            await interaction.response.send_message("❌ No hay ninguna canción reproduciéndose.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        history_set = set(player.history)
        history_set.add(player.current.id)
        candidates = await fetch_autoplay_candidates(
            player.current,
            history_set,
            seed_offset=random.randint(1, 10),
            ai_context=player.ai_session_context,
            session=player.session_tracks(),
        )
        fresh = [c for c in candidates if c.id not in history_set][:5]
        if not fresh:
            await interaction.followup.send("❌ No se encontraron canciones similares en este momento.", ephemeral=True)
            return
        for t in fresh:
            t.requester_name = f"✨ Similar a {player.current.title[:20]}"
            player.queue.append(t)
        player.trigger_prefetch()
        await player.sync_state()
        await interaction.followup.send(f"✨ Añadidas **{len(fresh)} canciones similares** a la cola a partir de **{player.current.title}**.", ephemeral=True)


class LyricsPaginationView(discord.ui.View):
    """Interactive paginator for song lyrics."""

    def __init__(
        self,
        cog: Any,
        title: str,
        artist: str,
        pages: List[str],
        thumbnail: Optional[str] = None,
        provider: Optional[str] = "LRCLIB",
    ):
        super().__init__(timeout=180)
        self.cog = cog
        self.title = title
        self.artist = artist
        self.pages = pages
        self.thumbnail = thumbnail
        self.provider = provider or "LRCLIB"
        self.current_page = 0
        self._update_buttons()

    def _update_buttons(self):
        self.btn_prev.disabled = (self.current_page == 0)
        self.btn_next.disabled = (self.current_page >= len(self.pages) - 1)
        self.btn_counter.label = f"{self.current_page + 1}/{len(self.pages)}"

    @discord.ui.button(emoji="◀️", style=discord.ButtonStyle.secondary)
    async def btn_prev(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.current_page > 0:
            self.current_page -= 1
            self._update_buttons()
            embed = self.cog.build_lyrics_embed(
                self.title, self.artist, self.pages, self.current_page, self.thumbnail, self.provider
            )
            await interaction.response.edit_message(embed=embed, view=self)
        else:
            await interaction.response.defer()

    @discord.ui.button(label="1/1", style=discord.ButtonStyle.primary, disabled=True)
    async def btn_counter(self, interaction: discord.Interaction, button: discord.ui.Button):
        pass

    @discord.ui.button(emoji="▶️", style=discord.ButtonStyle.secondary)
    async def btn_next(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.current_page < len(self.pages) - 1:
            self.current_page += 1
            self._update_buttons()
            embed = self.cog.build_lyrics_embed(
                self.title, self.artist, self.pages, self.current_page, self.thumbnail, self.provider
            )
            await interaction.response.edit_message(embed=embed, view=self)
        else:
            await interaction.response.defer()


class QueuePaginatorView(discord.ui.View):
    """Paginador interactivo para la cola de música con botones de acción directa."""

    def __init__(self, cog: Any, player: Any, author: Any, timeout: float = 120.0):
        super().__init__(timeout=timeout)
        self.cog = cog
        self.player = player
        self.author = author
        self.page = 0
        self.per_page = 10
        self._update_buttons()

    def _total_pages(self) -> int:
        return max(1, (len(self.player.queue) + self.per_page - 1) // self.per_page)

    def _update_buttons(self):
        total = self._total_pages()
        self.btn_prev.disabled = (self.page == 0)
        self.btn_next.disabled = (self.page >= total - 1)
        self.btn_counter.label = f"{self.page + 1}/{total}"
        has_queue = len(self.player.queue) > 0
        self.btn_shuffle.disabled = (len(self.player.queue) <= 1)
        self.btn_clear.disabled = not has_queue

    def build_embed(self) -> discord.Embed:
        guild_name = getattr(self.player.guild, "name", "Servidor") if hasattr(self.player, "guild") else "Servidor"
        embed = discord.Embed(
            title=f"📜 Cola de Música · {guild_name}",
            color=discord.Color.blue()
        )
        if self.player.current:
            embed.add_field(
                name="🔊 Ahora sonando",
                value=f"**[{self.player.current.title}]({self.player.current.webpage_url})** (`{self.player.current.duration_formatted}`)",
                inline=False
            )
        if not self.player.queue:
            embed.description = "La cola está vacía." if not self.player.current else ""
            if self.player.autoplay and self.player.prefetched_track:
                embed.add_field(
                    name="📻 Próxima (Autoplay)",
                    value=f"**[{self.player.prefetched_track.title}]({self.player.prefetched_track.webpage_url})**",
                    inline=False
                )
        else:
            start = self.page * self.per_page
            chunk = self.player.queue[start : start + self.per_page]
            lines = []
            for i, t in enumerate(chunk, start + 1):
                clean_title = (t.title[:50] + "…") if len(t.title) > 50 else t.title
                lines.append(f"`{i}.` **[{clean_title}]({t.webpage_url})** (`{t.duration_formatted}`) • *{t.requester_name}*")
            queue_val = "\n".join(lines)
            if len(queue_val) > 1020:
                queue_val = queue_val[:1015] + "…"
            total_pages = self._total_pages()
            field_name = f"Próximas canciones (Pág {self.page + 1}/{total_pages})"
            embed.add_field(name=field_name, value=queue_val, inline=False)

        total_q = len(self.player.queue)
        autoplay_str = "Activado" if self.player.autoplay else "Desactivado"
        embed.set_footer(text=f"Total: {total_q} canciones en cola • Autoplay: {autoplay_str}")
        return embed

    async def _check_author(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == getattr(self.author, "id", 0):
            return True
        perms = getattr(interaction.user, "guild_permissions", None)
        if perms and (perms.manage_channels or perms.administrator or perms.manage_guild):
            return True
        await interaction.response.send_message("❌ Solo quien pidió la cola o un moderador pueden usar estos botones.", ephemeral=True)
        return False

    @discord.ui.button(emoji="◀️", style=discord.ButtonStyle.secondary)
    async def btn_prev(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._check_author(interaction):
            return
        if self.page > 0:
            self.page -= 1
            self._update_buttons()
            await interaction.response.edit_message(embed=self.build_embed(), view=self)
        else:
            await interaction.response.defer()

    @discord.ui.button(label="1/1", style=discord.ButtonStyle.primary, disabled=True)
    async def btn_counter(self, interaction: discord.Interaction, button: discord.ui.Button):
        pass

    @discord.ui.button(emoji="▶️", style=discord.ButtonStyle.secondary)
    async def btn_next(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._check_author(interaction):
            return
        if self.page < self._total_pages() - 1:
            self.page += 1
            self._update_buttons()
            await interaction.response.edit_message(embed=self.build_embed(), view=self)
        else:
            await interaction.response.defer()

    @discord.ui.button(label="Mezclar", emoji="🔀", style=discord.ButtonStyle.secondary)
    async def btn_shuffle(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._check_author(interaction):
            return
        import random
        random.shuffle(self.player.queue)
        self.page = 0
        self._update_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="Vaciar", emoji="🗑️", style=discord.ButtonStyle.danger)
    async def btn_clear(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._check_author(interaction):
            return
        self.player.queue.clear()
        self.page = 0
        self._update_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True


class GuildPlayer:
    """Manages audio playback, queueing, and pre-fetching for a Discord Guild."""

    def __init__(self, cog: Music, guild: discord.Guild):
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
        self.start_time: float = 0.0
        self.pause_time: float = 0.0
        self.seek_offset: float = 0.0
        self.is_paused: bool = False
        self.is_seeking: bool = False
        self.is_247: bool = False
        self.radio_mode: Optional[str] = None
        self.text_channel: Optional[discord.TextChannel] = None
        self.np_message: Optional[discord.Message] = None
        self.prefetched_track: Optional[MusicTrack] = None
        self.autoplay_pool: List[MusicTrack] = []
        self._autoplay_fetch_count: int = 0  # tracks how many times we've fetched to vary offset
        self._disconnect_task: Optional[asyncio.Task] = None
        self._prefetch_task: Optional[asyncio.Task] = None
        self._prefetching_autoplay: bool = False
        self._last_voice_status: Optional[tuple[int, Optional[str]]] = None
        self.ai_session_context: Optional[dict] = None
        # Cada reproducción lleva un número. El aviso de «terminó» de una reproducción
        # que ya fue sustituida (seek, replay, anterior, filtro) se ignora.
        self._play_token: int = 0
        self._play_request: int = 0

    @property
    def position(self) -> float:
        if not self.current:
            return 0.0
        if self.is_paused:
            return max(0.0, self.pause_time - self.start_time)
        return max(0.0, time.time() - self.start_time)

    def get_progress_bar(self, length: int = 14) -> str:
        if not self.current or self.current.duration <= 0:
            return "🔘" + "─" * (length - 1)
        pos = min(self.position, self.current.duration)
        ratio = pos / self.current.duration
        idx = int(round(ratio * (length - 1)))
        idx = max(0, min(length - 1, idx))
        bar = list("─" * length)
        bar[idx] = "🔘"
        return "".join(bar)

    def cancel_disconnect(self):
        if self._disconnect_task and not self._disconnect_task.done():
            self._disconnect_task.cancel()
        self._disconnect_task = None

    def schedule_disconnect(self, delay: float = 180.0):
        if self.is_247:
            return
        self.cancel_disconnect()

        async def _disconnect():
            try:
                await asyncio.sleep(delay)
                if self.voice_client and not self.current and not self.queue:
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

    def _tune_opus_encoder(self, channel: Optional[discord.VoiceChannel] = None):
        """Tune Discord Opus encoder for maximum music fidelity and packet loss resilience."""
        if not self.voice_client:
            return
        if not discord.opus.is_loaded():
            try:
                discord.opus.load_opus("libopus.so.0")
            except Exception:
                pass

        encoder = getattr(self.voice_client, "encoder", None)
        if encoder:
            try:
                encoder.set_fec(True)
                encoder.set_expected_packet_loss_percent(0.05)
                encoder.set_bandwidth("full")
                encoder.set_signal_type("music")
                ch = channel or getattr(self.voice_client, "channel", None)
                ch_bitrate = getattr(ch, "bitrate", 128000) if ch else 128000
                target_bitrate = min(384000, max(ch_bitrate, 128000))
                encoder.set_bitrate(target_bitrate)
                logger.info(f"Tuned Opus encoder: music mode, FEC=True, bandwidth=full, bitrate={target_bitrate}bps")
            except Exception as e:
                logger.debug(f"Encoder tuning exception: {e}")

    async def connect_voice(self, channel: discord.VoiceChannel) -> bool:
        self.cancel_disconnect()
        if not self.voice_client or not self.voice_client.is_connected():
            try:
                self.voice_client = await channel.connect(reconnect=True, timeout=20.0)
                self._tune_opus_encoder(channel)
                return True
            except Exception as e:
                logger.error(f"Error connecting to voice in guild {self.guild.id}: {e}")
                return False
        elif self.voice_client.channel.id != channel.id:
            try:
                await self.voice_client.move_to(channel)
                self._tune_opus_encoder(channel)
                return True
            except Exception as e:
                logger.error(f"Error moving voice channel: {e}")
                return False
        self._tune_opus_encoder(channel)
        return True

    def trigger_prefetch(self, force: bool = False):
        """Pre-fetch upcoming tracks and autoplay recommendations aggressively."""
        # If queue has items and existing task is running an autoplay prefetch, cancel it so user queue items get downloaded
        if self.queue:
            if self._prefetch_task and not self._prefetch_task.done():
                if force or getattr(self, "_prefetching_autoplay", False):
                    self._prefetch_task.cancel()
                else:
                    return
        elif self._prefetch_task and not self._prefetch_task.done():
            if not force:
                return

        async def _prefetch_worker():
            try:
                # 1. First priority: download tracks in queue
                if self.queue:
                    self._prefetching_autoplay = False
                    next_track = self.queue[0]
                    if not next_track.is_downloaded and not next_track.is_downloading:
                        await download_track_file(next_track)
                    if next_track.platform != "radio" and not next_track.lyrics:
                        asyncio.create_task(fetch_track_lyrics(next_track))

                    # If queue has a 2nd track, prefetch it too so fast skips are instant
                    if len(self.queue) > 1:
                        track_2 = self.queue[1]
                        if not track_2.is_downloaded and not track_2.is_downloading:
                            await download_track_file(track_2)

                # 2. Second priority: If queue has <= 1 track and autoplay is enabled, prefetch autoplay candidate
                if len(self.queue) <= 1 and self.autoplay and self.current:
                    self._prefetching_autoplay = True
                    history_set = set(self.history)
                    # Discard prefetched track if it's already in history (was played since prefetch)
                    if self.prefetched_track and self.prefetched_track.id in history_set:
                        self.prefetched_track = None

                    if not self.prefetched_track or not self.prefetched_track.is_downloaded:
                        cand = await self._pick_autoplay_track()
                        if cand and autoplay_ok(cand):
                            self.prefetched_track = cand
                            if not cand.is_downloaded and not cand.is_downloading:
                                await download_track_file(cand)
                            if cand.platform != "radio" and not cand.lyrics:
                                asyncio.create_task(fetch_track_lyrics(cand))

            except asyncio.CancelledError:
                pass
            except Exception as e:
                logger.debug(f"Prefetch task error: {e}")
            finally:
                self._prefetching_autoplay = False

        self._prefetch_task = asyncio.create_task(_prefetch_worker())

    async def play_track(self, track: MusicTrack, seek_seconds: float = 0.0):
        """Start playing a track with exact 48kHz stereo FFmpeg parameters."""
        if not self.voice_client or not self.voice_client.is_connected():
            logger.warning("Attempted to play track without voice_client connected.")
            return

        self.cancel_disconnect()
        self._play_request += 1
        request = self._play_request
        self.current = track
        self.is_paused = False
        self.seek_offset = seek_seconds
        self.start_time = time.time() - seek_seconds

        # Tune Opus encoder on every track playback
        self._tune_opus_encoder()

        # Ensure audio file or live stream source
        if track.platform == "radio":
            file_path = track.url
            before_opts = "-nostdin -reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 -probesize 10M -analyzeduration 10M"
        else:
            file_path = track.file_path
            if not file_path or not os.path.exists(file_path):
                file_path = await download_track_file(track)
                if request != self._play_request:
                    # Mientras bajaba pidieron otra cosa (otro salto, un stop): esa manda.
                    return
                if not self.voice_client or not self.voice_client.is_connected():
                    return

            if not file_path or not os.path.exists(file_path):
                logger.error(f"Could not download audio for {track.title}, skipping.")
                await self.play_next()
                return

            # Pristine FFmpeg options: 48000 Hz, stereo (ac 2), signed 16-bit PCM
            if seek_seconds > 0:
                before_opts = f"-ss {seek_seconds} -nostdin"
            else:
                before_opts = "-nostdin"

        # Studio-grade 28-bit SoX anti-aliasing resampling to 48kHz stereo, with optional filter from dabot-dj
        filter_map = {
            "bassboost": "bass=g=8:f=110:w=0.6",
            "nightcore": "asetrate=48000*1.25,aresample=48000",
            "vaporwave": "asetrate=44100*0.8,aresample=48000",
            "8d": "apulsator=hz=0.08",
        }
        resample_str = "aresample=48000:resampler=soxr:precision=28:cheby=1"
        if self.audio_filter and self.audio_filter in filter_map:
            af_str = f"{filter_map[self.audio_filter]},{resample_str}"
        else:
            af_str = resample_str
        ffmpeg_opts = f"-vn -ar 48000 -ac 2 -f s16le -threads 2 -af {af_str}"

        try:
            source = discord.FFmpegPCMAudio(file_path, before_options=before_opts, options=ffmpeg_opts)
            volume_transformer = discord.PCMVolumeTransformer(source, volume=self.volume)

            # stop() avisa del final desde el hilo de audio un instante después. Con el
            # número nuevo ese aviso ya no cuenta y no salta a la siguiente canción.
            self._play_token += 1
            token = self._play_token
            if self.voice_client.is_playing() or self.voice_client.is_paused():
                self.voice_client.stop()

            self.voice_client.play(volume_transformer, after=lambda error, token=token: self._after_playback(error, token))
            self.start_time = time.time() - seek_seconds
            logger.info(f"Started playback in {self.guild.name}: {track.title} (vol: {self.volume})")

            # Update live messages and voice status
            await self.update_voice_status(track)
            await self.update_np_message()
            await self.sync_state()
            if track.platform != "radio":
                if not track.lyrics:
                    asyncio.create_task(fetch_track_lyrics(track))
                self.trigger_prefetch(force=True)

        except Exception as e:
            logger.error(f"Error launching playback for {track.title}: {e}")
            await self.play_next()

    def _after_playback(self, error: Optional[Exception], token: Optional[int] = None):
        if error:
            logger.error(f"Playback error in guild {self.guild.id}: {error}")
        if self.is_seeking:
            return
        if token is not None and token != self._play_token:
            return
        # Schedule play_next on the main event loop
        asyncio.run_coroutine_threadsafe(self.on_track_end(token), self.bot.loop)

    async def on_track_end(self, token: Optional[int] = None):
        """Called automatically when a track finishes."""
        if token is not None and token != self._play_token:
            return
        if not self.current:
            return

        # 0. Live Radio stream auto-reconnect if dropped
        if self.current and self.current.platform == "radio" and self.radio_mode:
            if self.voice_client and self.voice_client.is_connected():
                radio_track = create_radio_track(self.radio_mode, "Dabot Radio 24/7")
                if radio_track:
                    await asyncio.sleep(1.0)
                    await self.play_track(radio_track)
                    return

        # Add to session history
        if self.current:
            if self.current.id:
                self.history.append(self.current.id)
                if len(self.history) > 60:  # Extended cap: fewer repeats in long sessions
                    self.history.pop(0)
            self.previous_tracks.append(self.current)
            if len(self.previous_tracks) > 60:
                self.previous_tracks.pop(0)

        # 1. Loop single song
        if self.loop_mode == "song":
            await self.play_track(self.current)
            return

        # 2. Loop queue
        if self.loop_mode == "queue":
            self.queue.append(self.current)

        # 3. Next in queue
        if self.queue:
            next_t = self.queue.pop(0)
            await self.play_track(next_t)
            return

        # 4. Autoplay (like Spotify)
        if self.autoplay:
            # Check autoplay daily limit (20 songs for free, unlimited for premium)
            can_autoplay = await self._check_autoplay_limit()
            if can_autoplay:
                # Use prefetched track first (already downloaded, 0-latency start)
                if self.prefetched_track and self.prefetched_track.id not in set(self.history):
                    if autoplay_ok(self.prefetched_track):
                        next_t = self.prefetched_track
                        self.prefetched_track = None
                        await self.play_track(next_t)
                        return
                    else:
                        self.prefetched_track = None
                else:
                    self.prefetched_track = None  # discard stale prefetch if it's in history
                    cand = await self._pick_autoplay_track()
                    if cand and autoplay_ok(cand):
                        await self.play_track(cand)
                        return

        # Queue finished and no autoplay
        self.current = None
        await self.update_np_message(finished=True)
        await self.sync_state()
        if not self.is_247:
            self.schedule_disconnect()

    def session_tracks(self) -> List[MusicTrack]:
        """Lo que ha sonado en la sesión, de antiguo a actual, para el recomendador."""
        tracks = list(self.previous_tracks)
        if self.current and (not tracks or tracks[-1] is not self.current):
            tracks.append(self.current)
        return tracks

    async def _pick_autoplay_track(self) -> Optional[MusicTrack]:
        """
        La siguiente canción del autoplay.

        Se le pide cada vez al recomendador con la sesión completa: parte de lo que la
        gente pidió (no de la última recomendación, para no ir desviándose de género),
        no repite canción ni encadena el mismo artista, y evita mixes y versiones raras.
        Las radios quedan en caché, así que de la segunda en adelante es inmediato.
        """
        base_track = self.current
        if not base_track:
            return None
        history_set = set(self.history)
        history_set.add(base_track.id)
        history_set.update(t.id for t in self.queue if t.id)

        # Lo que quedara de una búsqueda anterior (camino antiguo) se aprovecha primero.
        while self.autoplay_pool:
            candidate = self.autoplay_pool.pop(0)
            if candidate.id not in history_set and autoplay_ok(candidate):
                return candidate

        self._autoplay_fetch_count += 1
        seed_offset = (self._autoplay_fetch_count % 10) * 3
        candidates = await fetch_autoplay_candidates(
            base_track,
            history_set,
            seed_offset=seed_offset,
            ai_context=self.ai_session_context,
            session=self.session_tracks(),
            count=1,
        )
        fresh = [c for c in candidates if c.id not in history_set and autoplay_ok(c)]
        if not fresh:
            return None
        chosen = fresh[0]
        # Solo el camino antiguo devuelve varias sin tener en cuenta la sesión: esas sí se guardan.
        self.autoplay_pool = [c for c in fresh[1:] if not getattr(c, "vetted", False)]
        return chosen

    async def _check_autoplay_limit(self) -> bool:
        """Check if guild has remaining autoplay quota today."""
        is_premium = await self.bot.db.is_guild_premium(self.guild, self.bot)
        if is_premium:
            return True

        today_str = datetime.date.today().isoformat()
        row = await self.bot.db.fetch(
            "SELECT count FROM music_autoplay_usage WHERE guild_id = ? AND usage_date = ?",
            self.guild.id, today_str
        )
        current_count = row[0] if row else 0

        if current_count >= 20:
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
                await self.text_channel.send(embed=embed)
            return False

        # Increment count
        await self.bot.db.execute(
            """INSERT INTO music_autoplay_usage (guild_id, usage_date, count) VALUES (?, ?, 1)
               ON CONFLICT(guild_id, usage_date) DO UPDATE SET count = count + 1""",
            self.guild.id, today_str
        )
        return True

    async def play_next(self):
        """Force play next track in queue or autoplay."""
        if self.queue:
            next_t = self.queue.pop(0)
            await self.play_track(next_t)
        elif self.autoplay and self.current:
            can_autoplay = await self._check_autoplay_limit()
            if can_autoplay:
                if self.prefetched_track and self.prefetched_track.id not in set(self.history):
                    next_t = self.prefetched_track
                    self.prefetched_track = None
                    await self.play_track(next_t)
                    return
                else:
                    self.prefetched_track = None
                cand = await self._pick_autoplay_track()
                if cand:
                    await self.play_track(cand)
                    return
            self.current = None
            await self.sync_state()
            self.schedule_disconnect()
        else:
            self.current = None
            await self.sync_state()
            self.schedule_disconnect()

    def pause(self):
        if self.voice_client and self.voice_client.is_playing():
            self.voice_client.pause()
            self.is_paused = True
            self.pause_time = time.time()
            asyncio.create_task(self.sync_state())

    def resume(self):
        if self.voice_client and self.voice_client.is_paused():
            self.voice_client.resume()
            self.is_paused = False
            # Adjust start_time by duration of pause
            pause_duration = time.time() - self.pause_time
            self.start_time += pause_duration
            asyncio.create_task(self.sync_state())

    def skip(self):
        if self.voice_client and (self.voice_client.is_playing() or self.voice_client.is_paused()):
            current = self.current
            if current and not current.requester_id and current.platform != "radio":
                # Saltar una recomendación nada más empezar cuenta como «esta no».
                if self.position < 30 or (current.duration and self.position < 0.25 * current.duration):
                    current.skipped = True
            self.voice_client.stop()

    async def seek(self, seconds: float):
        if not self.current:
            return
        seconds = max(0.0, min(float(seconds), float(self.current.duration or 3600)))
        await self.play_track(self.current, seek_seconds=seconds)

    def set_volume(self, vol_percent: int):
        vol_percent = max(5, min(150, int(vol_percent)))
        self.volume = vol_percent / 100.0
        if self.voice_client and self.voice_client.source and isinstance(self.voice_client.source, discord.PCMVolumeTransformer):
            self.voice_client.source.volume = self.volume
        asyncio.create_task(self.sync_state())

    def shuffle(self):
        random.shuffle(self.queue)
        self.trigger_prefetch(force=True)
        asyncio.create_task(self.sync_state())

    def remove(self, index: int) -> Optional[MusicTrack]:
        if 0 <= index < len(self.queue):
            removed = self.queue.pop(index)
            self.trigger_prefetch(force=True)
            asyncio.create_task(self.sync_state())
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
        asyncio.create_task(self.sync_state())

    async def stop(self):
        self.queue.clear()
        self.current = None
        self.prefetched_track = None
        self.autoplay_pool.clear()
        self._autoplay_fetch_count = 0
        self.ai_session_context = None
        if self._prefetch_task and not self._prefetch_task.done():
            self._prefetch_task.cancel()
        self.cancel_disconnect()
        if self.voice_client and self.voice_client.channel:
            await self.update_voice_status(None, channel=self.voice_client.channel)
        if self.voice_client and self.voice_client.is_connected():
            try:
                self.voice_client.stop()
                await self.voice_client.disconnect(force=True)
            except Exception as e:
                logger.debug(f"Disconnect error: {e}")
        self.voice_client = None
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
        remaining_queries = [
            t.get("query") for t in tracks_meta
            if t.get("query")
        ]
        if remaining_queries:
            remaining_queries = remaining_queries[1:]

        resolved_batch = await resolve_ai_tracks_batch(remaining_queries, requester, max_concurrency=4)
        for t in resolved_batch:
            if t.id != first_track.id and t.id not in [q.id for q in self.queue]:
                self.queue.append(t)

        self.trigger_prefetch()
        await self.sync_state()
        await self.update_np_message()
        return first_track, resolved_batch

    async def update_voice_status(
        self,
        track: Optional[MusicTrack] = None,
        *,
        channel: Optional[discord.abc.GuildChannel] = None,
    ) -> None:
        """Actualiza el estado de la llamada (Voice Channel Status) con la canción y el artista."""
        status: Optional[str] = None
        if track is not None:
            label = getattr(track, "label", track.title)
            text = f"🎶 {label}"
            if len(text) > 500:
                text = text[:497] + "..."
            status = text

        if channel is None and self.voice_client:
            channel = self.voice_client.channel

        if not isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
            return

        target_key = (channel.id, status)
        if getattr(self, "_last_voice_status", None) == target_key:
            return

        try:
            await channel.edit(status=status)
            self._last_voice_status = target_key
            logger.info(f"Estado de la llamada actualizado en #{channel.name}: {status or '[limpio]'}")
        except (discord.Forbidden, discord.HTTPException, AttributeError, TypeError) as exc:
            logger.debug(f"No se pudo actualizar el estado de voz en #{getattr(channel, 'name', 'desconocido')}: {exc}")

    async def update_np_message(self, finished: bool = False):
        """Update or send the Now Playing embed in text channel."""
        if finished or not self.current:
            await self.update_voice_status(None)
        if not self.text_channel:
            return
        if finished or not self.current:
            if self.np_message:
                try:
                    embed = discord.Embed(
                        title="🎵 Cola finalizada",
                        description="Todas las canciones han terminado de reproducirse.",
                        color=discord.Color.dark_gray()
                    )
                    await self.np_message.edit(content=None, embed=embed, view=None)
                except Exception:
                    pass
                self.np_message = None
            return

        track = self.current
        embed = discord.Embed(
            title="🎶 Reproduciendo Ahora",
            description=f"**[{track.title}]({track.webpage_url})**\npor `{track.uploader}`",
            color=discord.Color.from_rgb(29, 185, 84) if not self.is_paused else discord.Color.gold()
        )
        if track.thumbnail:
            embed.set_thumbnail(url=track.thumbnail)

        cur_str = f"{int(self.position // 60)}:{int(self.position % 60):02d}"
        dur_str = track.duration_formatted
        bar = self.get_progress_bar()
        embed.add_field(name="Progreso", value=f"`{cur_str}` {bar} `{dur_str}`", inline=False)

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

        view = MusicControlView(self.cog, self.guild.id)
        try:
            if self.np_message:
                await self.np_message.edit(content=None, embed=embed, view=view)
            else:
                self.np_message = await self.text_channel.send(embed=embed, view=view)
        except (discord.NotFound, discord.HTTPException):
            try:
                self.np_message = await self.text_channel.send(embed=embed, view=view)
            except Exception:
                pass

    async def sync_state(self):
        """Persist live player state to SQLite for the web dashboard."""
        cur_track_json = json.dumps(self.current.to_dict()) if self.current else None
        queue_json = json.dumps([t.to_dict() for t in self.queue])
        vc_id = self.voice_client.channel.id if (self.voice_client and self.voice_client.channel) else None
        ch_id = self.text_channel.id if self.text_channel else None
        is_playing = 1 if (self.current and not self.is_paused) else 0
        is_paused = 1 if self.is_paused else 0

        is_247_int = 1 if self.is_247 else 0
        radio_str = self.radio_mode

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
            1 if self.autoplay else 0, self.position, is_247_int, radio_str, time.time()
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
                1 if self.autoplay else 0, self.position, is_247_int, radio_str,
                json.dumps(listeners), time.time()
            )
        except Exception as e:
            logger.debug(f"music_bot_state sync error: {e}")


class Music(commands.Cog):
    """Música avanzada con yt-dlp, soporte de Spotify/Deezer, Autoplay y Dashboard."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.players: Dict[int, GuildPlayer] = {}
        self.poll_commands_loop.start()
        self.cache_clean_loop.start()
        self._reconnect_task: Optional[asyncio.Task] = None

    async def cog_load(self):
        install_steady_clock()
        self._reconnect_task = asyncio.create_task(self._auto_reconnect_247_guilds())
        self.state_heartbeat_loop.start()

    def cog_unload(self):
        self.poll_commands_loop.cancel()
        self.cache_clean_loop.cancel()
        self.state_heartbeat_loop.cancel()
        try:
            from utils import music_reco
            asyncio.create_task(music_reco.get_engine().close())
        except Exception:
            pass
        if hasattr(self, "_reconnect_task") and not self._reconnect_task.done():
            self._reconnect_task.cancel()

    async def _auto_reconnect_247_guilds(self):
        """Restore 24/7 mode voice connections and radio streams on bot start."""
        await self.bot.wait_until_ready()
        try:
            # Tras un reinicio no queda ninguna sesión viva: que la web no enseñe las de antes.
            await self.bot.db.execute(
                "UPDATE music_bot_state SET is_playing = 0, is_paused = 0, current_track = NULL, queue = '[]', "
                "voice_channel_id = NULL, listeners = '[]', position = 0, updated_at = ? WHERE bot_id = ?",
                time.time(), str(self.bot.user.id),
            )
        except Exception as e:
            logger.debug(f"music_bot_state reset error: {e}")
        await asyncio.sleep(4.0)
        try:
            rows = await self.bot.db.fetch_all(
                "SELECT guild_id, voice_channel_id, channel_id, radio_mode FROM music_player_state WHERE is_247 = 1 AND voice_channel_id IS NOT NULL"
            )
            for gid, vc_id, ch_id, radio_st in rows:
                guild = self.bot.get_guild(gid)
                if not guild:
                    continue
                is_prem = await self.bot.db.is_guild_premium(guild, self.bot)
                if not is_prem:
                    continue
                vc = guild.get_channel(vc_id)
                if not vc or not isinstance(vc, discord.VoiceChannel):
                    continue
                player = self.get_player(guild)
                player.is_247 = True
                if ch_id:
                    player.text_channel = guild.get_channel(ch_id)
                connected = await player.connect_voice(vc)
                if connected:
                    logger.info(f"Reconnected 24/7 session in '{guild.name}' ({vc.name})")
                    if radio_st:
                        radio_t = create_radio_track(radio_st, "Dabot 24/7 Auto-Resume")
                        if radio_t:
                            player.radio_mode = radio_st
                            await player.play_track(radio_t)
        except Exception as e:
            logger.debug(f"_auto_reconnect_247_guilds error: {e}")

    def get_player(self, guild: discord.Guild) -> GuildPlayer:
        if guild.id not in self.players:
            self.players[guild.id] = GuildPlayer(self, guild)
        return self.players[guild.id]

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        """Auto-disconnect when left alone in a voice channel."""
        if member.id == self.bot.user.id and after.channel is None:
            # Bot was kicked or disconnected manually
            if member.guild.id in self.players:
                player = self.players[member.guild.id]
                player.queue.clear()
                player.current = None
                player.voice_client = None
                if before.channel:
                    asyncio.create_task(player.update_voice_status(None, channel=before.channel))
                await player.sync_state()
            return

        if member.id == self.bot.user.id and before.channel and after.channel and before.channel.id != after.channel.id:
            if member.guild.id in self.players:
                player = self.players[member.guild.id]
                asyncio.create_task(player.update_voice_status(None, channel=before.channel))
                if player.current:
                    asyncio.create_task(player.update_voice_status(player.current, channel=after.channel))

        # Alguien entró o salió del canal de Dabot: la web tiene que saberlo ya para
        # enseñarle (o dejar de enseñarle) este reproductor.
        if member.guild.id in self.players and not member.bot and before.channel != after.channel:
            watched = self.players[member.guild.id]
            mine = watched.voice_client.channel if (watched.voice_client and watched.voice_client.channel) else None
            if mine is not None and mine in (before.channel, after.channel):
                asyncio.create_task(watched.sync_state())

        # Check if bot is alone
        if member.guild.id in self.players:
            player = self.players[member.guild.id]
            if player.is_247:
                # 24/7 mode: Never disconnect even if channel is empty
                return
            if player.voice_client and player.voice_client.channel:
                channel = player.voice_client.channel
                human_members = [m for m in channel.members if not m.bot]
                if len(human_members) == 0:
                    player.schedule_disconnect(delay=60.0)
                else:
                    player.cancel_disconnect()

    musica = app_commands.Group(name="musica", description="Comandos del reproductor de música de Dabot")

    # ══════════════════════════════════════════════════════════════════════
    #  SLASH COMMAND AUTOCOMPLETE & SUGGESTIONS
    # ══════════════════════════════════════════════════════════════════════
    async def play_autocomplete(self, interaction: discord.Interaction, current: str) -> List[app_commands.Choice[str]]:
        """Real-time song suggestions autocomplete with queue position awareness."""
        choices: List[app_commands.Choice[str]] = []
        if interaction.guild:
            player = self.players.get(interaction.guild.id)
            if player and player.queue:
                for idx, t in enumerate(player.queue[:10], start=1):
                    num_str = str(idx)
                    if not current or current in num_str or current.casefold() in t.title.casefold():
                        choices.append(app_commands.Choice(name=f"#{idx}: {t.title[:80]}", value=num_str))
        if len(choices) >= 5:
            return choices[:10]
        if not current or len(current.strip()) < 2:
            return choices
        current = current.strip()
        suggestions = await get_music_suggestions(current)
        for name, value in suggestions:
            if len(choices) >= 25:
                break
            choices.append(app_commands.Choice(name=name[:100], value=value[:100]))
        return choices[:25]


    async def dispatch_to_dj(
        self,
        guild_id: int,
        voice_channel_id: int,
        text_channel_id: int,
        query: str,
        requester_id: int,
        requester_name: str,
        target_bot_id: Optional[int] = None,
    ) -> bool:
        """Dispatch a playback request to secondary bot Dabot's DJ via local IPC."""
        try:
            from pathlib import Path
            import json, time
            ipc_dirs = [Path("/app/data/dj_ipc"), Path("/opt/dabot/data/dj_ipc")]
            target_dir = None
            for p in ipc_dirs:
                if p.parent.exists():
                    p.mkdir(parents=True, exist_ok=True)
                    target_dir = p
                    break
            if not target_dir:
                target_dir = Path("/tmp/dj_ipc")
                target_dir.mkdir(parents=True, exist_ok=True)

            payload = {
                "id": f"dispatch_{int(time.time() * 1000)}_{requester_id}",
                "guild_id": guild_id,
                "voice_channel_id": voice_channel_id,
                "text_channel_id": text_channel_id,
                "query": query,
                "requester_id": requester_id,
                "requester_name": requester_name,
                "target_bot_id": target_bot_id,
                "status": "pending",
                "timestamp": time.time(),
            }
            target_suffix = f"_{target_bot_id}" if target_bot_id else ""
            req_file = target_dir / f"dispatch_{int(time.time() * 1000)}_{requester_id}{target_suffix}.json"
            req_file.write_text(json.dumps(payload), encoding="utf-8")
            logger.info(f"Dispatched request to Dabot's DJ for guild {guild_id}: {query} (target={target_bot_id})")
            return True
        except Exception as e:
            logger.error(f"Error dispatching to Dabot's DJ: {e}")
            return False

    async def try_delegate_to_dj(
        self,
        guild: discord.Guild,
        user_vc: discord.VoiceChannel,
        text_channel: discord.abc.Messageable,
        cancion: str,
        user: discord.Member,
        interaction: Optional[discord.Interaction] = None,
    ) -> bool:
        """Find an available DJ bot in the guild and dispatch playback, or offer invite buttons."""
        available_dj = None
        for dj in DJ_BOTS:
            member = guild.get_member(dj["id"])
            if member:
                # Check if this DJ is free (not connected in another channel or already in user_vc)
                if not member.voice or not member.voice.channel or member.voice.channel.id == user_vc.id:
                    available_dj = dj
                    break

        if available_dj:
            dispatched = await self.dispatch_to_dj(
                guild.id,
                user_vc.id,
                text_channel.id,
                cancion,
                user.id,
                user.display_name,
                target_bot_id=available_dj["id"],
            )
            if dispatched:
                embed = discord.Embed(
                    title=f"🎧 Dabot principal ocupado → Activando a {available_dj['name']}",
                    description=(
                        f"**Dabot 🦞** ya está ocupado reproduciendo en otro canal de voz.\n\n"
                        f"🚀 He delegado la música en **{available_dj['name']}** (*{available_dj['role']}*) para unirse a **{user_vc.name}** y poner **{cancion}**."
                    ),
                    color=discord.Color.blue(),
                )
                embed.set_footer(text="Multi-Bot Audio • Dabot y sus DJ bots sonando en múltiples salas a la vez")
                if interaction:
                    await interaction.followup.send(embed=embed)
                else:
                    await text_channel.send(embed=embed)
                return True
        else:
            embed = discord.Embed(
                title="🎧 Dabot principal ocupado en otro canal de voz",
                description=(
                    f"**Dabot 🦞** ya está ocupado reproduciendo música.\n\n"
                    f"Para poder reproducir música en **varios canales de voz a la vez** en este servidor, "
                    f"añade a los bots alternativos de **Dabot's DJ**.\n"
                    f"Una vez invitados, se unirán automáticamente a tus salas de voz cuando Dabot esté en uso."
                ),
                color=discord.Color.gold(),
            )
            embed.set_footer(text="Multi-Bot Audio • Haz clic en cualquiera de los botones de abajo para invitar un bot DJ")
            view = discord.ui.View()
            added_buttons = 0
            for dj in DJ_BOTS:
                if not guild.get_member(dj["id"]):
                    url = f"https://discord.com/oauth2/authorize?client_id={dj['id']}&permissions=37088832&scope=bot%20applications.commands"
                    view.add_item(discord.ui.Button(label=dj["label"], url=url, emoji="🤖"))
                    added_buttons += 1
            if added_buttons == 0:
                for dj in DJ_BOTS:
                    url = f"https://discord.com/oauth2/authorize?client_id={dj['id']}&permissions=37088832&scope=bot%20applications.commands"
                    view.add_item(discord.ui.Button(label=f"{dj['name']}", url=url, emoji="🎵"))
            view.add_item(discord.ui.Button(label="🎛️ Panel Web", url="https://dabot.davito.es/dashboard", emoji="🎛️"))
            if interaction:
                await interaction.followup.send(embed=embed, view=view)
            else:
                await text_channel.send(embed=embed, view=view)
            return True
        return False

    # Slash: /util djs (en cogs/utility.py). Prefijo: !djs.
    async def send_djs_panel(self, interaction: discord.Interaction):
        """Muestra la lista de DJs independientes y permite invitarlos."""
        guild = interaction.guild
        embed = discord.Embed(
            title="🎧 Red de Bots de Música — Dabot's DJs",
            description=(
                "¿Quieres tener música sonando en **varios canales de voz al mismo tiempo** en tu servidor?\n\n"
                "Disponemos de **4 DJs independientes** que funcionan de manera autónoma con su propio prefijo y comandos slash, "
                "o integrados con Dabot principal y el panel web:\n\n"
                "🌐 **Web Oficial:** [dabot.davito.es](https://dabot.davito.es)\n"
                "🎛️ **Reproductor Web:** [dabot.davito.es/dashboard](https://dabot.davito.es/dashboard)"
            ),
            color=0xEB459E,
        )
        view = discord.ui.View()
        for dj in DJ_BOTS:
            in_guild = bool(guild and guild.get_member(dj["id"]))
            status_text = "🟢 En el servidor" if in_guild else "⚪ No invitado"
            embed.add_field(
                name=f"🤖 {dj['name']} — {dj['role']}",
                value=f"_{dj['desc']}_\n• Estado: **{status_text}** · ID: `{dj['id']}`",
                inline=False,
            )
            url = f"https://discord.com/oauth2/authorize?client_id={dj['id']}&permissions=37088832&scope=bot%20applications.commands"
            label = dj["label"] if not in_guild else f"{dj['name']} (Invitar)"
            view.add_item(discord.ui.Button(label=label, url=url, emoji="🎵"))

        view.add_item(discord.ui.Button(label="Panel Web", url="https://dabot.davito.es/dashboard", style=discord.ButtonStyle.link, emoji="🎛️"))
        await interaction.response.send_message(embed=embed, view=view)

    @commands.command(name="djs", aliases=["invitardj", "dabotdj", "musicbots"])
    async def prefix_djs(self, ctx: commands.Context):
        """Muestra la lista de DJs independientes y permite invitarlos."""
        guild = ctx.guild
        embed = discord.Embed(
            title="🎧 Red de Bots de Música — Dabot's DJs",
            description=(
                "¿Quieres tener música sonando en **varios canales de voz al mismo tiempo** en tu servidor?\n\n"
                "Disponemos de **4 DJs independientes** que funcionan de manera autónoma con su propio prefijo y comandos slash, "
                "o integrados con Dabot principal y el panel web:\n\n"
                "🌐 **Web Oficial:** [dabot.davito.es](https://dabot.davito.es)\n"
                "🎛️ **Reproductor Web:** [dabot.davito.es/dashboard](https://dabot.davito.es/dashboard)"
            ),
            color=0xEB459E,
        )
        view = discord.ui.View()
        for dj in DJ_BOTS:
            in_guild = bool(guild and guild.get_member(dj["id"]))
            status_text = "🟢 En el servidor" if in_guild else "⚪ No invitado"
            embed.add_field(
                name=f"🤖 {dj['name']} — {dj['role']}",
                value=f"_{dj['desc']}_\n• Estado: **{status_text}** · ID: `{dj['id']}`",
                inline=False,
            )
            url = f"https://discord.com/oauth2/authorize?client_id={dj['id']}&permissions=37088832&scope=bot%20applications.commands"
            label = dj["label"] if not in_guild else f"{dj['name']} (Invitar)"
            view.add_item(discord.ui.Button(label=label, url=url, emoji="🎵"))

        view.add_item(discord.ui.Button(label="Panel Web", url="https://dabot.davito.es/dashboard", style=discord.ButtonStyle.link, emoji="🎛️"))
        await ctx.send(embed=embed, view=view)

    # ══════════════════════════════════════════════════════════════════════
    #  MUSIC COMMANDS
    # ══════════════════════════════════════════════════════════════════════
    @app_commands.command(name="play", description="Reproduce música desde YouTube, Spotify, Deezer, Apple Music o búsqueda.")
    @app_commands.describe(cancion="Título de la canción, autor o enlace (YouTube, Spotify, Deezer, etc.)")
    @app_commands.autocomplete(cancion=play_autocomplete)
    async def slash_play(self, interaction: discord.Interaction, cancion: str):
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("❌ Debes estar conectado a un canal de voz para poner música.", ephemeral=True)
            return

        await interaction.response.defer()
        player = self.get_player(interaction.guild)
        player.text_channel = interaction.channel
        user_vc = interaction.user.voice.channel

        # Delegación automática: si Dabot normal ya está sonando en OTRO canal de voz
        if (
            player.voice_client
            and player.voice_client.is_connected()
            and player.voice_client.channel.id != user_vc.id
            and (player.voice_client.is_playing() or player.current)
        ):
            handled = await self.try_delegate_to_dj(
                interaction.guild, user_vc, interaction.channel, cancion, interaction.user, interaction=interaction
            )
            if handled:
                return

        connected = await player.connect_voice(user_vc)
        if not connected:
            await interaction.followup.send("❌ No se pudo conectar a tu canal de voz. Revisa mis permisos.")
            return

        # Si no suena nada, la búsqueda baja ya el audio: la canción empieza antes.
        idle = not player.current and not player.voice_client.is_playing() and not player.is_paused
        tracks, err = await extract_track_info(cancion, interaction.user, predownload=idle)
        if err or not tracks:
            await interaction.followup.send(f"❌ {err or 'No se encontraron resultados.'}")
            return

        if len(tracks) == 1:
            track = tracks[0]
            if not player.current and not player.voice_client.is_playing() and not player.is_paused:
                await interaction.followup.send(f"🎶 Reproduciendo: **{track.title}** (`{track.duration_formatted}`)")
                await player.play_track(track)
            else:
                player.queue.append(track)
                pos = len(player.queue)
                embed = discord.Embed(
                    title="📥 Añadida a la cola",
                    description=f"**[{track.title}]({track.webpage_url})**\nPosición: `#{pos}` • Duración: `{track.duration_formatted}`",
                    color=discord.Color.green()
                )
                if track.thumbnail:
                    embed.set_thumbnail(url=track.thumbnail)
                embed.set_footer(text=f"Pedido por {interaction.user.display_name}")
                await interaction.followup.send(embed=embed)
                player.trigger_prefetch()
                await player.sync_state()
        else:
            # Playlist added
            first_play = not player.current and not player.voice_client.is_playing()
            if first_play:
                first_track = tracks.pop(0)
                player.queue.extend(tracks)
                await interaction.followup.send(f"📜 Lista añadida ({len(tracks) + 1} canciones). Reproduciendo: **{first_track.title}**")
                await player.play_track(first_track)
            else:
                player.queue.extend(tracks)
                await interaction.followup.send(f"📜 Se añadieron **{len(tracks)} canciones** a la cola.")
                player.trigger_prefetch()
                await player.sync_state()

    @musica.command(name="play", description="Reproduce música desde YouTube, Spotify, Deezer, etc.")
    @app_commands.describe(cancion="Título de la canción, autor o enlace (YouTube, Spotify, Deezer, etc.)")
    @app_commands.autocomplete(cancion=play_autocomplete)
    async def slash_musica_play(self, interaction: discord.Interaction, cancion: str):
        await self.slash_play(interaction, cancion)

    @commands.command(name="play", aliases=["p"])
    async def prefix_play(self, ctx: commands.Context, *, cancion: str):
        """Reproduce una canción o playlist con prefijo."""
        if not ctx.author.voice or not ctx.author.voice.channel:
            await ctx.send("❌ Debes estar conectado a un canal de voz para poner música.")
            return

        player = self.get_player(ctx.guild)
        player.text_channel = ctx.channel
        user_vc = ctx.author.voice.channel

        # Delegación automática si Dabot normal ya está sonando en otro canal
        if (
            player.voice_client
            and player.voice_client.is_connected()
            and player.voice_client.channel.id != user_vc.id
            and (player.voice_client.is_playing() or player.current)
        ):
            handled = await self.try_delegate_to_dj(
                ctx.guild, user_vc, ctx.channel, cancion, ctx.author
            )
            if handled:
                return

        connected = await player.connect_voice(user_vc)
        if not connected:
            await ctx.send("❌ No se pudo conectar a tu canal de voz. Revisa mis permisos.")
            return

        async with ctx.typing():
            idle = not player.current and not player.voice_client.is_playing() and not player.is_paused
            tracks, err = await extract_track_info(cancion, ctx.author, predownload=idle)
            if err or not tracks:
                await ctx.send(f"❌ {err or 'No se encontraron resultados.'}")
                return

            if len(tracks) == 1:
                track = tracks[0]
                if not player.current and not player.voice_client.is_playing() and not player.is_paused:
                    await ctx.send(f"🎶 Reproduciendo: **{track.title}** (`{track.duration_formatted}`)")
                    await player.play_track(track)
                else:
                    player.queue.append(track)
                    await ctx.send(f"📥 Añadida a la cola (#{len(player.queue)}): **{track.title}** (`{track.duration_formatted}`)")
                    player.trigger_prefetch()
                    await player.sync_state()
            else:
                first_play = not player.current and not player.voice_client.is_playing()
                if first_play:
                    first = tracks.pop(0)
                    player.queue.extend(tracks)
                    await ctx.send(f"📜 Lista añadida ({len(tracks) + 1} canciones). Reproduciendo: **{first.title}**")
                    await player.play_track(first)
                else:
                    player.queue.extend(tracks)
                    await ctx.send(f"📜 Se añadieron **{len(tracks)} canciones** a la cola.")
                    player.trigger_prefetch()
                    await player.sync_state()

    @musica.command(name="pause", description="Pausa la reproducción actual.")
    async def slash_pause(self, interaction: discord.Interaction):
        player = self.get_player(interaction.guild)
        if not player.current or not player.voice_client or not player.voice_client.is_playing():
            await interaction.response.send_message("❌ No hay nada reproduciéndose para pausar.", ephemeral=True)
            return
        player.pause()
        await interaction.response.send_message("⏸️ Canción pausada.")
        await player.update_np_message()

    @commands.command(name="pause")
    async def prefix_pause(self, ctx: commands.Context):
        player = self.get_player(ctx.guild)
        if not player.current or not player.voice_client or not player.voice_client.is_playing():
            await ctx.send("❌ No hay nada reproduciéndose para pausar.")
            return
        player.pause()
        await ctx.send("⏸️ Canción pausada.")
        await player.update_np_message()

    @musica.command(name="resume", description="Reanuda la canción pausada.")
    async def slash_resume(self, interaction: discord.Interaction):
        player = self.get_player(interaction.guild)
        if not player.is_paused:
            await interaction.response.send_message("❌ La canción no está pausada.", ephemeral=True)
            return
        player.resume()
        await interaction.response.send_message("▶️ Canción reanudada.")
        await player.update_np_message()

    @commands.command(name="resume")
    async def prefix_resume(self, ctx: commands.Context):
        player = self.get_player(ctx.guild)
        if not player.is_paused:
            await ctx.send("❌ La canción no está pausada.")
            return
        player.resume()
        await ctx.send("▶️ Canción reanudada.")
        await player.update_np_message()

    @musica.command(name="skip", description="Salta a la siguiente canción.")
    async def slash_skip(self, interaction: discord.Interaction):
        player = self.get_player(interaction.guild)
        if not player.current:
            await interaction.response.send_message("❌ No hay ninguna canción reproduciéndose.", ephemeral=True)
            return
        title = player.current.title
        player.skip()
        await interaction.response.send_message(f"⏭️ Saltada: **{title}**")

    @commands.command(name="skip", aliases=["s", "next"])
    async def prefix_skip(self, ctx: commands.Context):
        player = self.get_player(ctx.guild)
        if not player.current:
            await ctx.send("❌ No hay ninguna canción reproduciéndose.")
            return
        title = player.current.title
        player.skip()
        await ctx.send(f"⏭️ Saltada: **{title}**")

    @musica.command(name="stop", description="Detiene la música, vacía la cola y desconecta al bot.")
    async def slash_stop(self, interaction: discord.Interaction):
        player = self.get_player(interaction.guild)
        await player.stop()
        await interaction.response.send_message("⏹️ Música detenida y desconectado del canal de voz.")

    @commands.command(name="stop")
    async def prefix_stop(self, ctx: commands.Context):
        player = self.get_player(ctx.guild)
        await player.stop()
        await ctx.send("⏹️ Música detenida y desconectado del canal de voz.")

    @musica.command(name="queue", description="Muestra la lista de canciones en cola con controles interactivos.")
    async def slash_queue(self, interaction: discord.Interaction):
        player = self.get_player(interaction.guild)
        view = QueuePaginatorView(self, player, interaction.user)
        await interaction.response.send_message(embed=view.build_embed(), view=view if player.queue else None)

    @commands.command(name="queue", aliases=["q"])
    async def prefix_queue(self, ctx: commands.Context):
        player = self.get_player(ctx.guild)
        view = QueuePaginatorView(self, player, ctx.author)
        await ctx.send(embed=view.build_embed(), view=view if player.queue else None)

    @musica.command(name="nowplaying", description="Muestra la información de la canción que está sonando.")
    async def slash_nowplaying(self, interaction: discord.Interaction):
        player = self.get_player(interaction.guild)
        if not player.current:
            await interaction.response.send_message("❌ No hay ninguna canción reproduciéndose.", ephemeral=True)
            return
        player.text_channel = interaction.channel
        await interaction.response.send_message("🎵 Información actualizada:", ephemeral=True)
        await player.update_np_message()

    @commands.command(name="nowplaying")
    async def prefix_nowplaying(self, ctx: commands.Context):
        player = self.get_player(ctx.guild)
        if not player.current:
            await ctx.send("❌ No hay ninguna canción reproduciéndose.")
            return
        player.text_channel = ctx.channel
        await player.update_np_message()

    def build_lyrics_embed(
        self,
        title: str,
        artist: str,
        pages: List[str],
        page_index: int,
        thumbnail: Optional[str] = None,
        provider: Optional[str] = "LRCLIB",
    ) -> discord.Embed:
        page_text = pages[page_index] if (pages and page_index < len(pages)) else "No hay letra disponible."
        embed = discord.Embed(
            title=f"📜 {title[:200]}",
            description=page_text,
            color=discord.Color.from_rgb(29, 185, 84),
        )
        if artist:
            embed.set_author(name=f"Artista: {artist}")
        if thumbnail:
            embed.set_thumbnail(url=thumbnail)

        prov = provider or "LRCLIB"
        footer_text = f"Proveedor: {prov}"
        if len(pages) > 1:
            footer_text += f" • Página {page_index + 1} de {len(pages)}"
        embed.set_footer(text=footer_text)
        return embed

    async def _handle_lyrics_interaction(self, interaction: discord.Interaction, query: Optional[str] = None):
        await interaction.response.defer()
        player = self.get_player(interaction.guild)

        if not query:
            if not player.current:
                await interaction.followup.send("❌ No hay ninguna canción reproduciéndose actualmente en este servidor.")
                return
            track = player.current
            if track.platform == "radio":
                await interaction.followup.send("📻 Las estaciones de radio en directo no disponen de letras.")
                return

            if not track.lyrics:
                await fetch_track_lyrics(track)

            if not track.lyrics:
                await interaction.followup.send(f"❌ No se encontró la letra de **{track.title}** en los proveedores.")
                return

            pages = split_lyrics_to_pages(track.lyrics)
            artist = track.lyrics_artist or track.uploader
            display_title = getattr(track, "lyrics_title", None) or track.title
            embed = self.build_lyrics_embed(display_title, artist, pages, 0, track.thumbnail, track.lyrics_provider)
            if len(pages) > 1:
                view = LyricsPaginationView(self, display_title, artist, pages, track.thumbnail, track.lyrics_provider)
                await interaction.followup.send(embed=embed, view=view)
            else:
                await interaction.followup.send(embed=embed)
        else:
            res = await get_lyrics_for_query(title=query)
            if not res or not res.lyrics:
                await interaction.followup.send(f"❌ No se encontró la letra para la búsqueda: `{query}`.")
                return

            pages = split_lyrics_to_pages(res.lyrics)
            embed = self.build_lyrics_embed(res.title, res.artist, pages, 0, None, res.provider)
            if len(pages) > 1:
                view = LyricsPaginationView(self, res.title, res.artist, pages, None, res.provider)
                await interaction.followup.send(embed=embed, view=view)
            else:
                await interaction.followup.send(embed=embed)

    async def _handle_lyrics_prefix(self, ctx: commands.Context, query: Optional[str] = None):
        player = self.get_player(ctx.guild)

        if not query:
            if not player.current:
                await ctx.send("❌ No hay ninguna canción reproduciéndose actualmente en este servidor.")
                return
            track = player.current
            if track.platform == "radio":
                await ctx.send("📻 Las estaciones de radio en directo no disponen de letras.")
                return

            if not track.lyrics:
                async with ctx.typing():
                    await fetch_track_lyrics(track)

            if not track.lyrics:
                await ctx.send(f"❌ No se encontró la letra de **{track.title}** en los proveedores.")
                return

            pages = split_lyrics_to_pages(track.lyrics)
            artist = track.lyrics_artist or track.uploader
            display_title = getattr(track, "lyrics_title", None) or track.title
            embed = self.build_lyrics_embed(display_title, artist, pages, 0, track.thumbnail, track.lyrics_provider)
            if len(pages) > 1:
                view = LyricsPaginationView(self, display_title, artist, pages, track.thumbnail, track.lyrics_provider)
                await ctx.send(embed=embed, view=view)
            else:
                await ctx.send(embed=embed)
        else:
            async with ctx.typing():
                res = await get_lyrics_for_query(title=query)

            if not res or not res.lyrics:
                await ctx.send(f"❌ No se encontró la letra para la búsqueda: `{query}`.")
                return

            pages = split_lyrics_to_pages(res.lyrics)
            embed = self.build_lyrics_embed(res.title, res.artist, pages, 0, None, res.provider)
            if len(pages) > 1:
                view = LyricsPaginationView(self, res.title, res.artist, pages, None, res.provider)
                await ctx.send(embed=embed, view=view)
            else:
                await ctx.send(embed=embed)

    @musica.command(name="letra", description="Muestra la letra de la canción que está sonando o busca la de un tema.")
    @app_commands.describe(cancion="Canción o artista opcional para buscar su letra (deja vacío para la actual)")
    async def slash_lyrics(self, interaction: discord.Interaction, cancion: Optional[str] = None):
        await self._handle_lyrics_interaction(interaction, cancion)

    @commands.command(name="lyrics", aliases=["letra", "letras"])
    async def prefix_lyrics(self, ctx: commands.Context, *, cancion: Optional[str] = None):
        """Muestra la letra de la canción actual o busca la letra de cualquier tema."""
        await self._handle_lyrics_prefix(ctx, cancion)

    @musica.command(name="seek", description="Salta a un segundo o minuto específico de la canción.")
    @app_commands.describe(tiempo="Tiempo a donde saltar (ej. 1:30, 45, 02:15)")
    async def slash_seek(self, interaction: discord.Interaction, tiempo: str):
        player = self.get_player(interaction.guild)
        if not player.current:
            await interaction.response.send_message("❌ No hay ninguna canción reproduciéndose.", ephemeral=True)
            return

        secs = parse_time_str(tiempo)
        if secs is None:
            await interaction.response.send_message("❌ Formato de tiempo inválido. Usa segundos (ej. `90`) o `MM:SS` (ej. `1:30`).", ephemeral=True)
            return

        if player.current.duration and secs > player.current.duration:
            await interaction.response.send_message(f"❌ El tiempo excede la duración total ({player.current.duration_formatted}).", ephemeral=True)
            return

        await interaction.response.defer()
        await player.seek(secs)
        m, s = divmod(secs, 60)
        await interaction.followup.send(f"⏩ Saltado a **{m}:{s:02d}**.")

    @commands.command(name="seek")
    async def prefix_seek(self, ctx: commands.Context, tiempo: str):
        player = self.get_player(ctx.guild)
        if not player.current:
            await ctx.send("❌ No hay ninguna canción reproduciéndose.")
            return

        secs = parse_time_str(tiempo)
        if secs is None:
            await ctx.send("❌ Formato de tiempo inválido. Usa segundos (ej. `90`) o `MM:SS` (ej. `1:30`).")
            return

        await player.seek(secs)
        m, s = divmod(secs, 60)
        await ctx.send(f"⏩ Saltado a **{m}:{s:02d}**.")

    @musica.command(name="volume", description="Ajusta el volumen de la música (1-150%).")
    @app_commands.describe(porcentaje="Nivel de volumen del 1 al 150")
    async def slash_volume(self, interaction: discord.Interaction, porcentaje: int):
        player = self.get_player(interaction.guild)
        if porcentaje < 1 or porcentaje > 150:
            await interaction.response.send_message("❌ El volumen debe estar entre 1% y 150%.", ephemeral=True)
            return
        player.set_volume(porcentaje)
        await interaction.response.send_message(f"🔊 Volumen ajustado a **{porcentaje}%**.")

    @commands.command(name="volume", aliases=["vol"])
    async def prefix_volume(self, ctx: commands.Context, porcentaje: int):
        player = self.get_player(ctx.guild)
        if porcentaje < 1 or porcentaje > 150:
            await ctx.send("❌ El volumen debe estar entre 1% y 150%.")
            return
        player.set_volume(porcentaje)
        await ctx.send(f"🔊 Volumen ajustado a **{porcentaje}%**.")

    @musica.command(name="autoplay", description="Activa o desactiva la reproducción automática de canciones similares.")
    @app_commands.describe(activar="Activar o desactivar autoplay")
    async def slash_autoplay(self, interaction: discord.Interaction, activar: bool):
        player = self.get_player(interaction.guild)
        player.autoplay = activar
        estado = "activado" if activar else "desactivado"
        is_premium = await self.bot.db.is_guild_premium(interaction.guild, self.bot)
        quota_text = "Ilimitado 24/7 (Servidor Premium ⭐)" if is_premium else "Hasta 20 canciones al día (Gratuito)"
        await interaction.response.send_message(f"📻 Autoplay **{estado}** ({quota_text}).")
        await player.update_np_message()

    @commands.command(name="autoplay")
    async def prefix_autoplay(self, ctx: commands.Context, estado: Optional[str] = None):
        player = self.get_player(ctx.guild)
        if estado is None:
            player.autoplay = not player.autoplay
        else:
            player.autoplay = estado.lower() in ("on", "si", "true", "activar", "1")
        is_premium = await self.bot.db.is_guild_premium(ctx.guild, self.bot)
        quota_text = "Ilimitado 24/7 (Premium ⭐)" if is_premium else "Hasta 20 canciones al día (Gratis)"
        await ctx.send(f"📻 Autoplay **{'activado' if player.autoplay else 'desactivado'}** ({quota_text}).")
        await player.update_np_message()

    @musica.command(name="loop", description="Configura el modo bucle (desactivado, canción o cola).")
    @app_commands.describe(modo="Modo de repetición")
    @app_commands.choices(modo=[
        app_commands.Choice(name="Desactivado", value="off"),
        app_commands.Choice(name="Repetir Canción Actual", value="song"),
        app_commands.Choice(name="Repetir Toda la Cola", value="queue"),
    ])
    async def slash_loop(self, interaction: discord.Interaction, modo: app_commands.Choice[str]):
        player = self.get_player(interaction.guild)
        player.loop_mode = modo.value
        await interaction.response.send_message(f"🔁 Modo bucle establecido en: **{modo.name}**.")
        await player.update_np_message()

    @commands.command(name="loop")
    async def prefix_loop(self, ctx: commands.Context, modo: str = "song"):
        player = self.get_player(ctx.guild)
        if modo in ("off", "desactivar", "no", "0"):
            player.loop_mode = "off"
        elif modo in ("queue", "cola", "all"):
            player.loop_mode = "queue"
        else:
            player.loop_mode = "song"
        await ctx.send(f"🔁 Modo bucle establecido en: **{player.loop_mode}**.")
        await player.update_np_message()

    @musica.command(name="shuffle", description="Mezcla aleatoriamente las canciones de la cola.")
    async def slash_shuffle(self, interaction: discord.Interaction):
        player = self.get_player(interaction.guild)
        if not player.queue:
            await interaction.response.send_message("❌ La cola está vacía.", ephemeral=True)
            return
        player.shuffle()
        await interaction.response.send_message(f"🔀 Cola mezclada exitosamente ({len(player.queue)} canciones).")

    @commands.command(name="shuffle")
    async def prefix_shuffle(self, ctx: commands.Context):
        player = self.get_player(ctx.guild)
        if not player.queue:
            await ctx.send("❌ La cola está vacía.")
            return
        player.shuffle()
        await ctx.send(f"🔀 Cola mezclada exitosamente ({len(player.queue)} canciones).")

    @musica.command(name="clear", description="Vacía todas las canciones de la cola.")
    async def slash_clear(self, interaction: discord.Interaction):
        player = self.get_player(interaction.guild)
        player.clear()
        await interaction.response.send_message("🧹 Cola de canciones vaciada.")

    @commands.command(name="clear_queue", aliases=["cq"])
    async def prefix_clear_queue(self, ctx: commands.Context):
        player = self.get_player(ctx.guild)
        player.clear()
        await ctx.send("🧹 Cola de canciones vaciada.")

    @musica.command(name="remove", description="Elimina una canción específica de la cola.")
    @app_commands.describe(posicion="Número de posición en la cola (1, 2, ...)")
    async def slash_remove(self, interaction: discord.Interaction, posicion: int):
        player = self.get_player(interaction.guild)
        if posicion < 1 or posicion > len(player.queue):
            await interaction.response.send_message("❌ Posición inválida en la cola.", ephemeral=True)
            return
        removed = player.remove(posicion - 1)
        if removed:
            await interaction.response.send_message(f"🗑️ Eliminada de la cola: **{removed.title}**")
        else:
            await interaction.response.send_message("❌ No se pudo eliminar la canción.", ephemeral=True)

    @commands.command(name="remove")
    async def prefix_remove(self, ctx: commands.Context, posicion: int):
        player = self.get_player(ctx.guild)
        if posicion < 1 or posicion > len(player.queue):
            await ctx.send("❌ Posición inválida en la cola.")
            return
        removed = player.remove(posicion - 1)
        if removed:
            await ctx.send(f"🗑️ Eliminada de la cola: **{removed.title}**")
        else:
            await ctx.send("❌ No se pudo eliminar la canción.")

    async def _exec_playnext(self, interaction: discord.Interaction, cancion: str, saltar_ahora: bool = False):
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("❌ Debes estar conectado a un canal de voz.", ephemeral=True)
            return

        player = self.get_player(interaction.guild)
        player.text_channel = interaction.channel
        user_vc = interaction.user.voice.channel

        connected = await player.connect_voice(user_vc)
        if not connected:
            await interaction.response.send_message("❌ No se pudo conectar a tu canal de voz.", ephemeral=True)
            return

        # 1. Si el argumento es un número en la cola (ej. "2" o "3")
        if cancion.strip().isdigit():
            pos = int(cancion.strip())
            if 1 <= pos <= len(player.queue):
                target = player.queue.pop(pos - 1)
                player.queue.insert(0, target)
                player.trigger_prefetch(force=True)
                await player.sync_state()
                if saltar_ahora:
                    player.skip()
                    await interaction.response.send_message(f"⏭️ Saltando inmediatamente a: **{target.title}**")
                else:
                    await interaction.response.send_message(f"🔝 Movida a la posición #1 de la cola (siguiente en sonar): **{target.title}**")
                return
            else:
                await interaction.response.send_message(f"❌ La posición `{pos}` no existe en la cola (hay {len(player.queue)} canciones).", ephemeral=True)
                return

        # 2. Si es una búsqueda o enlace
        await interaction.response.defer()
        tracks, err = await extract_track_info(cancion, interaction.user)
        if err or not tracks:
            await interaction.followup.send(f"❌ {err or 'No se encontraron resultados.'}")
            return

        first_track = tracks[0]
        if not player.current and not player.voice_client.is_playing() and not player.is_paused:
            if len(tracks) > 1:
                player.queue = tracks[1:] + player.queue
            await interaction.followup.send(f"🎶 Reproduciendo ahora: **{first_track.title}**")
            await player.play_track(first_track)
        else:
            player.queue = tracks + player.queue
            player.trigger_prefetch(force=True)
            await player.sync_state()
            if saltar_ahora:
                player.skip()
                await interaction.followup.send(f"⏭️ Saltando inmediatamente a: **{first_track.title}**")
            else:
                await interaction.followup.send(f"🔝 Añadida al frente de la cola (siguiente en sonar): **{first_track.title}**" + (f" (+{len(tracks)-1} más)" if len(tracks) > 1 else ""))

    async def _exec_prefix_playnext(self, ctx: commands.Context, cancion: str, saltar_ahora: bool = False):
        if not ctx.author.voice or not ctx.author.voice.channel:
            await ctx.send("❌ Debes estar conectado a un canal de voz.")
            return

        player = self.get_player(ctx.guild)
        player.text_channel = ctx.channel
        connected = await player.connect_voice(ctx.author.voice.channel)
        if not connected:
            await ctx.send("❌ No se pudo conectar a tu canal de voz.")
            return

        if cancion.strip().isdigit():
            pos = int(cancion.strip())
            if 1 <= pos <= len(player.queue):
                target = player.queue.pop(pos - 1)
                player.queue.insert(0, target)
                player.trigger_prefetch(force=True)
                await player.sync_state()
                if saltar_ahora:
                    player.skip()
                    await ctx.send(f"⏭️ Saltando inmediatamente a: **{target.title}**")
                else:
                    await ctx.send(f"🔝 Movida a la posición #1 de la cola (siguiente en sonar): **{target.title}**")
                return
            else:
                await ctx.send(f"❌ La posición `{pos}` no existe en la cola (hay {len(player.queue)} canciones).")
                return

        tracks, err = await extract_track_info(cancion, ctx.author)
        if err or not tracks:
            await ctx.send(f"❌ {err or 'No se encontraron resultados.'}")
            return

        first_track = tracks[0]
        if not player.current and not player.voice_client.is_playing() and not player.is_paused:
            if len(tracks) > 1:
                player.queue = tracks[1:] + player.queue
            await ctx.send(f"🎶 Reproduciendo ahora: **{first_track.title}**")
            await player.play_track(first_track)
        else:
            player.queue = tracks + player.queue
            player.trigger_prefetch(force=True)
            await player.sync_state()
            if saltar_ahora:
                player.skip()
                await ctx.send(f"⏭️ Saltando inmediatamente a: **{first_track.title}**")
            else:
                await ctx.send(f"🔝 Añadida al frente de la cola (siguiente en sonar): **{first_track.title}**" + (f" (+{len(tracks)-1} más)" if len(tracks) > 1 else ""))

    @app_commands.command(name="playnext", description="Pone una canción o número de cola a sonar a continuación.")
    @app_commands.describe(
        cancion="Título, enlace o número en la cola (ej. 3 para mover la canción 3 al primer puesto)",
        saltar_ahora="Si es True, salta de inmediato a esta canción"
    )
    @app_commands.autocomplete(cancion=play_autocomplete)
    async def slash_top_playnext(self, interaction: discord.Interaction, cancion: str, saltar_ahora: bool = False):
        await self._exec_playnext(interaction, cancion, saltar_ahora=saltar_ahora)

    @musica.command(name="playnext", description="Pone una canción o una pista de la cola la primera para que suene a continuación.")
    @app_commands.describe(
        cancion="Título, enlace o número en la cola (ej. 3 para mover la canción 3 al primer puesto)",
        saltar_ahora="Si es True, salta de inmediato a esta canción"
    )
    @app_commands.autocomplete(cancion=play_autocomplete)
    async def slash_playnext(self, interaction: discord.Interaction, cancion: str, saltar_ahora: bool = False):
        await self._exec_playnext(interaction, cancion, saltar_ahora=saltar_ahora)

    @commands.command(name="playnext", aliases=["pn", "playtop", "playsiguiente", "siguiente"])
    async def prefix_playnext(self, ctx: commands.Context, cancion: str, saltar_ahora: bool = False):
        await self._exec_prefix_playnext(ctx, cancion, saltar_ahora=saltar_ahora)

    @musica.command(name="previous", description="Vuelve a reproducir la canción anterior.")
    async def slash_previous(self, interaction: discord.Interaction):
        player = self.get_player(interaction.guild)
        if not player.previous_tracks:
            await interaction.response.send_message("❌ No hay ninguna canción anterior en el historial reciente.", ephemeral=True)
            return
        prev = player.previous_tracks.pop()
        if player.current:
            player.queue.insert(0, player.current)
        await interaction.response.send_message(f"⏮️ Volviendo a la canción anterior: **{prev.title}**")
        await player.play_track(prev)

    @commands.command(name="previous", aliases=["anterior", "back"])
    async def prefix_previous(self, ctx: commands.Context):
        player = self.get_player(ctx.guild)
        if not player.previous_tracks:
            await ctx.send("❌ No hay ninguna canción anterior en el historial reciente.")
            return
        prev = player.previous_tracks.pop()
        if player.current:
            player.queue.insert(0, player.current)
        await ctx.send(f"⏮️ Volviendo a la canción anterior: **{prev.title}**")
        await player.play_track(prev)

    @musica.command(name="replay", description="Reinicia la reproducción de la canción actual desde el principio.")
    async def slash_replay(self, interaction: discord.Interaction):
        player = self.get_player(interaction.guild)
        if not player.current:
            await interaction.response.send_message("❌ No hay nada reproduciéndose.", ephemeral=True)
            return
        await interaction.response.send_message(f"🔄 Reiniciando: **{player.current.title}**")
        await player.seek(0)

    @commands.command(name="replay", aliases=["otra"])
    async def prefix_replay(self, ctx: commands.Context):
        player = self.get_player(ctx.guild)
        if not player.current:
            await ctx.send("❌ No hay nada reproduciéndose.")
            return
        await ctx.send(f"🔄 Reiniciando: **{player.current.title}**")
        await player.seek(0)

    @musica.command(name="move", description="Mueve una canción a otra posición dentro de la cola.")
    @app_commands.describe(desde="Posición actual de la canción (1, 2, ...)", hasta="Nueva posición en la cola")
    async def slash_move(self, interaction: discord.Interaction, desde: int, hasta: int):
        player = self.get_player(interaction.guild)
        if desde < 1 or desde > len(player.queue) or hasta < 1 or hasta > len(player.queue):
            await interaction.response.send_message("❌ Posición fuera de los límites de la cola.", ephemeral=True)
            return
        item = player.queue.pop(desde - 1)
        player.queue.insert(hasta - 1, item)
        player.trigger_prefetch()
        await player.sync_state()
        await interaction.response.send_message(f"🔀 Moví **{item.title}** de la posición `#{desde}` a la `#{hasta}`.")

    @commands.command(name="move", aliases=["mover"])
    async def prefix_move(self, ctx: commands.Context, desde: int, hasta: int):
        player = self.get_player(ctx.guild)
        if desde < 1 or desde > len(player.queue) or hasta < 1 or hasta > len(player.queue):
            await ctx.send("❌ Posición fuera de los límites de la cola.")
            return
        item = player.queue.pop(desde - 1)
        player.queue.insert(hasta - 1, item)
        player.trigger_prefetch()
        await player.sync_state()
        await ctx.send(f"🔀 Moví **{item.title}** de la posición `#{desde}` a la `#{hasta}`.")

    @musica.command(name="skipto", description="Salta directamente a una posición específica de la cola.")
    @app_commands.describe(posicion="Número de la canción a la que deseas saltar")
    async def slash_skipto(self, interaction: discord.Interaction, posicion: int):
        player = self.get_player(interaction.guild)
        if posicion < 1 or posicion > len(player.queue):
            await interaction.response.send_message("❌ Esa posición no existe en la cola.", ephemeral=True)
            return
        target = player.queue[posicion - 1]
        player.queue = player.queue[posicion - 1:]
        player.skip()
        await interaction.response.send_message(f"⏭️ Saltando directamente a: **{target.title}**")

    @commands.command(name="skipto", aliases=["jumpto"])
    async def prefix_skipto(self, ctx: commands.Context, posicion: int):
        player = self.get_player(ctx.guild)
        if posicion < 1 or posicion > len(player.queue):
            await ctx.send("❌ Esa posición no existe en la cola.")
            return
        target = player.queue[posicion - 1]
        player.queue = player.queue[posicion - 1:]
        player.skip()
        await ctx.send(f"⏭️ Saltando directamente a: **{target.title}**")

    @musica.command(name="filter", description="Aplica un filtro de audio profesional en tiempo real (dabot-dj).")
    @app_commands.describe(filtro="Filtro de audio a aplicar")
    @app_commands.choices(filtro=[
        app_commands.Choice(name="Sin filtro (Normal)", value="off"),
        app_commands.Choice(name="Bassboost (Graves profundos)", value="bassboost"),
        app_commands.Choice(name="Nightcore (Acelerado + Tono agudo)", value="nightcore"),
        app_commands.Choice(name="Vaporwave (Lento + Tono grave)", value="vaporwave"),
        app_commands.Choice(name="8D (Efecto envolvente espacial)", value="8d"),
    ])
    async def slash_filter(self, interaction: discord.Interaction, filtro: app_commands.Choice[str]):
        player = self.get_player(interaction.guild)
        val = filtro.value
        player.audio_filter = None if val == "off" else val
        await interaction.response.send_message(f"🎛️ Filtro de audio configurado en: **{filtro.name}**.")
        if player.current:
            cur_pos = player.position
            await player.seek(cur_pos)

    @commands.command(name="filter", aliases=["filtro"])
    async def prefix_filter(self, ctx: commands.Context, filtro: str = "off"):
        player = self.get_player(ctx.guild)
        val = filtro.lower()
        valid = {"off", "bassboost", "nightcore", "vaporwave", "8d"}
        if val not in valid:
            await ctx.send("❌ Filtros válidos: `off`, `bassboost`, `nightcore`, `vaporwave`, `8d`.")
            return
        player.audio_filter = None if val == "off" else val
        await ctx.send(f"🎛️ Filtro configurado en: **{val}**.")
        if player.current:
            cur_pos = player.position
            await player.seek(cur_pos)

    @musica.command(name="247", description="Activa o desactiva la permanencia 24/7 en el canal de voz (Exclusivo Premium ⭐).")
    @app_commands.describe(activar="Activar o desactivar el Modo 24/7")
    async def slash_247(self, interaction: discord.Interaction, activar: bool):
        is_premium = await self.bot.db.is_guild_premium(interaction.guild, self.bot)
        if not is_premium:
            embed = discord.Embed(
                title="⭐ Modo 24/7 · Exclusivo de Dabot Premium",
                description=(
                    "El **Modo 24/7** permite que Dabot permanezca en tu canal de voz **sin desconectarse nunca por inactividad** "
                    "y se reconecte automáticamente tras cualquier reinicio del servidor.\n\n"
                    "✨ **Mejora tu servidor a Premium** en **[dabot.davito.es](https://dabot.davito.es)** para desbloquear el Modo 24/7, Autoplay ilimitado y todas las ventajas exclusivas."
                ),
                color=discord.Color.gold()
            )
            embed.set_footer(text="Dabot Premium • dabot.davito.es")
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        player = self.get_player(interaction.guild)
        player.text_channel = interaction.channel
        player.is_247 = activar

        if activar:
            if interaction.user.voice and interaction.user.voice.channel:
                await player.connect_voice(interaction.user.voice.channel)
            player.cancel_disconnect()
            await player.sync_state()
            embed = discord.Embed(
                title="🟢 Modo 24/7 Activado ⭐",
                description=(
                    f"Dabot permanecerá conectado de forma ininterrumpida 24/7 en **{player.voice_client.channel.name if player.voice_client and player.voice_client.channel else 'tu canal de voz'}**.\n"
                    "No se desconectará por inactividad y se reconectará automáticamente tras reinicios."
                ),
                color=discord.Color.green()
            )
            embed.set_footer(text="Servidor Premium Activo ⭐")
            await interaction.response.send_message(embed=embed)
        else:
            await player.sync_state()
            if not player.current and not player.queue:
                player.schedule_disconnect(delay=10.0)
            await interaction.response.send_message("⚪ **Modo 24/7 desactivado**. Dabot volverá al comportamiento de desconexión por inactividad normal.")

    @commands.command(name="247", aliases=["24/7"])
    async def prefix_247(self, ctx: commands.Context, estado: Optional[str] = None):
        is_premium = await self.bot.db.is_guild_premium(ctx.guild, self.bot)
        if not is_premium:
            await ctx.send("⭐ El **Modo 24/7** es una función exclusiva de **Dabot Premium**. Consíguelo en https://dabot.davito.es")
            return

        player = self.get_player(ctx.guild)
        player.text_channel = ctx.channel
        if estado is None:
            player.is_247 = not player.is_247
        else:
            player.is_247 = estado.lower() in ("on", "si", "true", "activar", "1")

        if player.is_247:
            if ctx.author.voice and ctx.author.voice.channel:
                await player.connect_voice(ctx.author.voice.channel)
            player.cancel_disconnect()
            await player.sync_state()
            await ctx.send("🟢 **Modo 24/7 activado** ⭐. Dabot no se desconectará por inactividad.")
        else:
            await player.sync_state()
            if not player.current and not player.queue:
                player.schedule_disconnect(delay=10.0)
            await ctx.send("⚪ **Modo 24/7 desactivado**.")

    @musica.command(
        name="ai",
        description="Crea una sesión musical inteligente con IA según lo que te apetezca (⭐ Premium)"
    )
    @app_commands.describe(
        peticion="¿Qué te apetece escuchar? Ej: los mejores temas de Chase Atlantic y música del estilo"
    )
    async def slash_musica_ai(self, interaction: discord.Interaction, peticion: str):
        is_premium = await self.bot.db.is_guild_premium(interaction.guild, self.bot)
        if not is_premium:
            embed = discord.Embed(
                title="⭐ DJ IA Inteligente · Exclusivo de Dabot Premium",
                description=(
                    "El **DJ IA Inteligente** analiza tus gustos musicales en tiempo real a partir de cualquier frase o vibra "
                    "que le pidas, construyendo una sesión personalizada de 15 a 30 canciones y manteniendo un autoplay afinado en ese estilo.\n\n"
                    "✨ **Mejora tu servidor a Premium** en **[dabot.davito.es](https://dabot.davito.es)** para desbloquear el DJ IA y todas las ventajas exclusivas."
                ),
                color=discord.Color.gold()
            )
            embed.set_footer(text="Dabot Premium • dabot.davito.es")
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message(
                "❌ Debes estar conectado a un canal de voz para que Dabot pueda unirse a reproducir.",
                ephemeral=True
            )
            return

        await interaction.response.defer(thinking=True)

        from utils.ai_music import generate_ai_playlist

        ai_data = await generate_ai_playlist(peticion)
        if not ai_data or not ai_data.get("tracks"):
            await interaction.followup.send(
                "❌ No se pudo generar la sesión musical con IA en este momento. Inténtalo de nuevo con otra frase.",
                ephemeral=True
            )
            return

        player = self.get_player(interaction.guild)
        player.text_channel = interaction.channel
        connected = await player.connect_voice(interaction.user.voice.channel)
        if not connected:
            await interaction.followup.send("❌ No se pudo conectar a tu canal de voz. Revisa mis permisos.")
            return

        first_track, remaining_tracks = await player.start_ai_session(ai_data, interaction.user)
        if not first_track:
            await interaction.followup.send("❌ No se pudieron encontrar canciones para esta sesión en YouTube.")
            return

        total_tracks = 1 + len(remaining_tracks)
        title = ai_data.get("session_title", "Sesión Personalizada")
        desc = ai_data.get("description", "")
        main_artists = ", ".join(ai_data.get("main_artists") or [])
        genres = ", ".join(ai_data.get("genres") or [])

        embed = discord.Embed(
            title=f"🎧 DJ IA Inteligente: {title}",
            description=f"*{desc}*\n\n> 💬 **Petición:** {peticion[:150]}",
            color=discord.Color.blurple()
        )
        if main_artists:
            embed.add_field(name="🎤 Artistas Destacados", value=main_artists, inline=False)
        if genres:
            embed.add_field(name="🎵 Géneros / Vibra", value=genres, inline=True)
        embed.add_field(name="🎶 Canciones en Cola", value=f"**{total_tracks} temas** listos", inline=True)
        embed.add_field(name="▶️ Sonando Ahora", value=f"[{first_track.title}]({first_track.webpage_url})", inline=False)
        embed.add_field(
            name="📻 Autoplay Inteligente",
            value="Activado: Cuando termine la cola, Dabot continuará añadiendo canciones del mismo estilo y artistas.",
            inline=False
        )
        if first_track.thumbnail:
            embed.set_thumbnail(url=first_track.thumbnail)
        avatar_url = interaction.user.display_avatar.url if interaction.user.display_avatar else None
        embed.set_footer(text=f"Sesión generada para {interaction.user.display_name} • Dabot Premium ⭐", icon_url=avatar_url)

        await interaction.followup.send(embed=embed)

    @commands.command(name="musica-ai", aliases=["music-ai", "ai-music", "dj-ai"])
    async def prefix_musica_ai(self, ctx: commands.Context, *, peticion: str):
        is_premium = await self.bot.db.is_guild_premium(ctx.guild, self.bot)
        if not is_premium:
            embed = discord.Embed(
                title="⭐ DJ IA Inteligente · Exclusivo de Dabot Premium",
                description=(
                    "El **DJ IA Inteligente** analiza tus gustos musicales en tiempo real a partir de cualquier frase o vibra "
                    "que le pidas, construyendo una sesión personalizada de 15 a 30 canciones y manteniendo un autoplay afinado en ese estilo.\n\n"
                    "✨ **Mejora tu servidor a Premium** en **[dabot.davito.es](https://dabot.davito.es)** para desbloquear el DJ IA."
                ),
                color=discord.Color.gold()
            )
            embed.set_footer(text="Dabot Premium • dabot.davito.es")
            await ctx.send(embed=embed)
            return

        if not ctx.author.voice or not ctx.author.voice.channel:
            await ctx.send("❌ Debes estar conectado a un canal de voz para que Dabot pueda unirse a reproducir.")
            return

        async with ctx.typing():
            from utils.ai_music import generate_ai_playlist
            ai_data = await generate_ai_playlist(peticion)
            if not ai_data or not ai_data.get("tracks"):
                await ctx.send("❌ No se pudo generar la sesión musical con IA en este momento. Inténtalo de nuevo con otra frase.")
                return

            player = self.get_player(ctx.guild)
            player.text_channel = ctx.channel
            connected = await player.connect_voice(ctx.author.voice.channel)
            if not connected:
                await ctx.send("❌ No se pudo conectar a tu canal de voz. Revisa mis permisos.")
                return

            first_track, remaining_tracks = await player.start_ai_session(ai_data, ctx.author)
            if not first_track:
                await ctx.send("❌ No se pudieron encontrar canciones para esta sesión en YouTube.")
                return

            total_tracks = 1 + len(remaining_tracks)
            title = ai_data.get("session_title", "Sesión Personalizada")
            desc = ai_data.get("description", "")
            main_artists = ", ".join(ai_data.get("main_artists") or [])
            genres = ", ".join(ai_data.get("genres") or [])

            embed = discord.Embed(
                title=f"🎧 DJ IA Inteligente: {title}",
                description=f"*{desc}*\n\n> 💬 **Petición:** {peticion[:150]}",
                color=discord.Color.blurple()
            )
            if main_artists:
                embed.add_field(name="🎤 Artistas Destacados", value=main_artists, inline=False)
            if genres:
                embed.add_field(name="🎵 Géneros / Vibra", value=genres, inline=True)
            embed.add_field(name="🎶 Canciones en Cola", value=f"**{total_tracks} temas** listos", inline=True)
            embed.add_field(name="▶️ Sonando Ahora", value=f"[{first_track.title}]({first_track.webpage_url})", inline=False)
            embed.add_field(
                name="📻 Autoplay Inteligente",
                value="Activado: Cuando termine la cola, Dabot continuará añadiendo canciones del mismo estilo y artistas.",
                inline=False
            )
            if first_track.thumbnail:
                embed.set_thumbnail(url=first_track.thumbnail)
            avatar_url = ctx.author.display_avatar.url if ctx.author.display_avatar else None
            embed.set_footer(text=f"Sesión generada para {ctx.author.display_name} • Dabot Premium ⭐", icon_url=avatar_url)

            await ctx.send(embed=embed)

    @commands.command(name="similar", aliases=["parecidas", "mas-como-esta", "musica-similar"])
    async def cmd_similar(self, ctx: commands.Context):
        """Añade 5 canciones similares a la que está sonando ahora mismo a la cola."""
        player = self.get_player(ctx.guild)
        if not player.current:
            await ctx.send("❌ No hay ninguna canción reproduciéndose.")
            return
        async with ctx.typing():
            history_set = set(player.history)
            history_set.add(player.current.id)
            candidates = await fetch_autoplay_candidates(
                player.current,
                history_set,
                seed_offset=random.randint(1, 10),
                ai_context=player.ai_session_context,
                session=player.session_tracks(),
            )
            fresh = [c for c in candidates if c.id not in history_set and autoplay_ok(c)][:5]
            if not fresh:
                await ctx.send("❌ No se encontraron canciones similares en este momento.")
                return
            for t in fresh:
                t.requester_name = f"✨ Similar a {player.current.title[:20]}"
                player.queue.append(t)
            player.trigger_prefetch()
            await player.sync_state()

            embed = discord.Embed(
                title="✨ Canciones Similares Añadidas",
                description=f"Añadidas **{len(fresh)} canciones** similares a **{player.current.title}** a la cola:",
                color=discord.Color.green()
            )
            for i, t in enumerate(fresh, 1):
                embed.add_field(name=f"{i}. {t.title}", value=f"Canal: {t.uploader}", inline=False)
            await ctx.send(embed=embed)

    @musica.command(name="lofi", description="Reproduce música Lofi Hip Hop relajante en directo para estudiar o descansar.")
    async def slash_lofi(self, interaction: discord.Interaction):
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("❌ Debes estar conectado a un canal de voz para poner música.", ephemeral=True)
            return

        await interaction.response.defer()
        player = self.get_player(interaction.guild)
        player.text_channel = interaction.channel
        connected = await player.connect_voice(interaction.user.voice.channel)
        if not connected:
            await interaction.followup.send("❌ No se pudo conectar a tu canal de voz.")
            return

        lofi_track = create_radio_track("lofi", interaction.user)
        player.radio_mode = "lofi"
        player.queue.clear()
        await player.play_track(lofi_track)

        is_premium = await self.bot.db.is_guild_premium(interaction.guild, self.bot)
        footer_text = "Modo 24/7 activo o disponible con /musica 247 ⭐" if is_premium else "Servidor Estándar • Consigue 24/7 ininterrumpido con Premium"
        embed = discord.Embed(
            title="☕ Modo Lofi Activado",
            description="Reproduciendo **Lofi Hip Hop (Beats to relax/study)** en directo.\n¡Relájate y disfruta del estudio o descanso!",
            color=0xb58900
        )
        embed.set_thumbnail(url=lofi_track.thumbnail)
        embed.set_footer(text=footer_text)
        await interaction.followup.send(embed=embed)

    @commands.command(name="lofi", aliases=["chill"])
    async def prefix_lofi(self, ctx: commands.Context):
        if not ctx.author.voice or not ctx.author.voice.channel:
            await ctx.send("❌ Debes estar conectado a un canal de voz.")
            return

        player = self.get_player(ctx.guild)
        player.text_channel = ctx.channel
        connected = await player.connect_voice(ctx.author.voice.channel)
        if not connected:
            await ctx.send("❌ No se pudo conectar a tu canal de voz.")
            return

        lofi_track = create_radio_track("lofi", ctx.author)
        player.radio_mode = "lofi"
        player.queue.clear()
        await player.play_track(lofi_track)
        await ctx.send("☕ **Modo Lofi activado**: Reproduciendo Lofi Hip Hop 24/7 en directo.")

    @musica.command(name="radio", description="Elige y reproduce una estación de radio temática en directo.")
    @app_commands.describe(estacion="Estación de radio a sintonizar")
    @app_commands.choices(estacion=[
        app_commands.Choice(name="☕ Lofi Hip Hop (Chill & Relax)", value="lofi"),
        app_commands.Choice(name="🍃 Chillhop Relax & Study", value="chillhop"),
        app_commands.Choice(name="🔥 LOS40 (Top Éxitos España)", value="top_hits"),
        app_commands.Choice(name="🌴 LOS40 Urban (Reggaeton & Urbano)", value="urban"),
        app_commands.Choice(name="🎸 Rock Antenne (Clásicos del Rock)", value="rock"),
        app_commands.Choice(name="🌆 Nightride FM (Synthwave & Retro)", value="synthwave"),
        app_commands.Choice(name="🎧 Ibiza Global Radio (Electrónica)", value="edm"),
        app_commands.Choice(name="🎷 Smooth Jazz 24/7", value="jazz"),
    ])
    async def slash_radio(self, interaction: discord.Interaction, estacion: app_commands.Choice[str]):
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("❌ Debes estar conectado a un canal de voz.", ephemeral=True)
            return

        await interaction.response.defer()
        player = self.get_player(interaction.guild)
        player.text_channel = interaction.channel
        connected = await player.connect_voice(interaction.user.voice.channel)
        if not connected:
            await interaction.followup.send("❌ No se pudo conectar a tu canal de voz.")
            return

        radio_track = create_radio_track(estacion.value, interaction.user)
        if not radio_track:
            await interaction.followup.send("❌ Estación de radio no encontrada.")
            return

        player.radio_mode = estacion.value
        player.queue.clear()
        await player.play_track(radio_track)

        is_premium = await self.bot.db.is_guild_premium(interaction.guild, self.bot)
        footer_text = "Emisión continua 24/7 ⭐" if is_premium else "Servidor Estándar • Usa /musica 247 para streaming permanente ⭐"
        embed = discord.Embed(
            title=f"📻 Sintonizando: {radio_track.title}",
            description=f"**Género:** `{radio_track.uploader}`\n**Transmisión:** En directo (Audio PCM alta calidad)",
            color=discord.Color.purple()
        )
        if radio_track.thumbnail:
            embed.set_thumbnail(url=radio_track.thumbnail)
        embed.set_footer(text=footer_text)
        await interaction.followup.send(embed=embed)

    @commands.command(name="radio")
    async def prefix_radio(self, ctx: commands.Context, estacion: str = "lofi"):
        if not ctx.author.voice or not ctx.author.voice.channel:
            await ctx.send("❌ Debes estar conectado a un canal de voz.")
            return

        player = self.get_player(ctx.guild)
        player.text_channel = ctx.channel
        connected = await player.connect_voice(ctx.author.voice.channel)
        if not connected:
            await ctx.send("❌ No se pudo conectar a tu canal de voz.")
            return

        st_clean = estacion.lower().replace("-", "_")
        radio_track = create_radio_track(st_clean, ctx.author)
        if not radio_track:
            valid_list = ", ".join(f"`{k}`" for k in RADIO_STATIONS.keys())
            await ctx.send(f"❌ Estación desconocida. Estaciones disponibles: {valid_list}")
            return

        player.radio_mode = st_clean
        player.queue.clear()
        await player.play_track(radio_track)
        await ctx.send(f"📻 Sintonizando **{radio_track.title}** en directo.")


    # ══════════════════════════════════════════════════════════════════════
    #  IPC COMMAND CONSUMER (DASHBOARD WEB CONTROLS)
    # ══════════════════════════════════════════════════════════════════════
    @tasks.loop(seconds=0.35)
    async def poll_commands_loop(self):
        """Poll and execute pending commands initiated from the Web Dashboard."""
        try:
            # Solo órdenes recientes: un «stop» que nadie recogió hace un rato ya no viene a cuento.
            rows = await self.bot.db.fetch_all(
                "SELECT id, guild_id, command, payload FROM music_commands "
                "WHERE status = 'pending' AND created_at > ? ORDER BY id ASC LIMIT 5",
                time.time() - COMMAND_MAX_AGE,
            )
            if not rows:
                return

            for row in rows:
                cmd_id, gid, cmd, raw_payload = row[0], row[1], row[2], row[3]
                try:
                    payload = json.loads(raw_payload or "{}")
                except ValueError:
                    payload = {}
                guild = self.bot.get_guild(gid)
                result = {"status": "ok"}

                if not guild:
                    await self.bot.db.execute(
                        "UPDATE music_commands SET status = 'error', result = ? WHERE id = ? AND status = 'pending'",
                        json.dumps({"error": "Guild not found"}), cmd_id
                    )
                    continue

                player = self.get_player(guild)
                if not self._command_is_mine(guild, player, payload):
                    # La orden es para un Dabot's DJ que está sonando en ese servidor o canal.
                    continue

                # Dabot y los cuatro DJ leen la misma tabla. Reservar la fila solo si sigue
                # «pending» evita que dos bots ejecuten lo mismo (dos saltos por un clic).
                claimed = await self.bot.db.execute_returning(
                    "UPDATE music_commands SET status = 'processing' WHERE id = ? AND status = 'pending' RETURNING id",
                    cmd_id,
                )
                if not claimed:
                    continue

                try:
                    if cmd == "pause":
                        player.pause()
                    elif cmd == "resume":
                        player.resume()
                    elif cmd == "skip":
                        player.skip()
                    elif cmd == "stop":
                        await player.stop()
                    elif cmd == "seek":
                        pos = float(payload.get("position", 0))
                        await player.seek(pos)
                    elif cmd == "volume":
                        vol = int(payload.get("volume", 100))
                        player.set_volume(vol)
                    elif cmd == "autoplay":
                        val = bool(payload.get("enabled", True))
                        player.autoplay = val
                        if val:
                            player.trigger_prefetch()
                        else:
                            player.prefetched_track = None
                    elif cmd == "loop":
                        mode = str(payload.get("mode", "off")).lower()
                        mode = {"track": "song", "one": "song", "all": "queue"}.get(mode, mode)
                        player.loop_mode = mode if mode in ("off", "song", "queue") else "off"
                    elif cmd == "remove":
                        idx = int(payload.get("index", 0))
                        player.remove(idx)
                    elif cmd == "clear":
                        player.clear()
                    elif cmd == "shuffle":
                        player.shuffle()
                    elif cmd == "move":
                        from_idx = int(payload.get("from_index", payload.get("from", 0)))
                        to_idx = int(payload.get("to_index", payload.get("to", 0)))
                        if 0 <= from_idx < len(player.queue) and 0 <= to_idx < len(player.queue):
                            item = player.queue.pop(from_idx)
                            player.queue.insert(to_idx, item)
                            player.trigger_prefetch(force=True)
                            result["moved"] = item.title
                    elif cmd == "playnext":
                        idx = payload.get("index")
                        jump = bool(payload.get("jump", False))
                        if idx is not None:
                            idx = int(idx)
                            if 0 <= idx < len(player.queue):
                                item = player.queue.pop(idx)
                                player.queue.insert(0, item)
                                player.trigger_prefetch(force=True)
                                result["played_next"] = item.title
                                if jump:
                                    player.skip()
                        else:
                            q = payload.get("query", "").strip()
                            if q:
                                user_id = payload.get("user_id")
                                user = guild.get_member(user_id) if user_id else None
                                tracks, err = await extract_track_info(q, user or "Dashboard Web")
                                if tracks:
                                    player.queue = tracks + player.queue
                                    player.trigger_prefetch(force=True)
                                    result["played_next"] = tracks[0].title
                                    if jump:
                                        player.skip()
                    elif cmd == "play":
                        # «track» es el nombre que usaban las playlists guardadas.
                        query = str(payload.get("query") or payload.get("track") or "").strip()
                        if query:
                            user_id = payload.get("user_id")
                            user = guild.get_member(user_id) if user_id else None
                            # If bot is not in voice, try to connect to user's voice channel
                            if not (player.voice_client and player.voice_client.is_connected()) and user and user.voice and user.voice.channel:
                                await player.connect_voice(user.voice.channel)
                            user_vc = user.voice.channel if (user and user.voice and user.voice.channel) else None
                            busy_elsewhere = bool(
                                user_vc is not None
                                and player.voice_client and player.voice_client.is_connected()
                                and player.voice_client.channel.id != user_vc.id
                                and (player.current or player.voice_client.is_playing())
                            )
                            if busy_elsewhere:
                                # Dabot ya suena en otra sala: igual que /play, se lo pasa a un DJ libre.
                                free_dj = next(
                                    (
                                        dj for dj in DJ_BOTS
                                        if (m := guild.get_member(dj["id"]))
                                        and (not m.voice or not m.voice.channel or m.voice.channel.id == user_vc.id)
                                    ),
                                    None,
                                )
                                text_id = player.text_channel.id if player.text_channel else user_vc.id
                                if free_dj and await self.dispatch_to_dj(
                                    guild.id, user_vc.id, text_id, query, int(user_id or 0),
                                    str(payload.get("user_name") or "Dashboard Web"), target_bot_id=free_dj["id"],
                                ):
                                    result = {"status": "ok", "delegated": free_dj["name"], "title": f"{query[:60]} (con {free_dj['name']})"}
                                else:
                                    result = {"error": "Dabot está sonando en otro canal y no hay ningún Dabot's DJ libre en este servidor."}
                            elif not (player.voice_client and player.voice_client.is_connected()):
                                result = {"error": "Entra en un canal de voz para que Dabot pueda unirse."}
                            else:
                                idle = not player.current and not player.voice_client.is_playing()
                                tracks, err = await extract_track_info(query, user or "Dashboard Web", predownload=idle)
                                if tracks:
                                    if idle:
                                        first, rest = tracks[0], tracks[1:]
                                        player.queue.extend(rest)
                                        await player.play_track(first)
                                    else:
                                        player.queue.extend(tracks)
                                        player.trigger_prefetch()
                                    result = {"status": "ok", "added": len(tracks), "title": tracks[0].title}
                                else:
                                    result = {"error": err or "No tracks found"}
                    elif cmd == "load_tracks":
                        # Playlist guardada: las pistas vienen ya resueltas, no hay que buscarlas otra vez.
                        user_id = payload.get("user_id")
                        user = guild.get_member(user_id) if user_id else None
                        if not (player.voice_client and player.voice_client.is_connected()) and user and user.voice and user.voice.channel:
                            await player.connect_voice(user.voice.channel)
                        if not (player.voice_client and player.voice_client.is_connected()):
                            result = {"error": "Entra en un canal de voz para que Dabot pueda unirse."}
                        else:
                            loaded: List[MusicTrack] = []
                            for item in (payload.get("tracks") or [])[:200]:
                                if not isinstance(item, dict) or item.get("platform") == "radio":
                                    continue
                                vid = str(item.get("id") or "")
                                if not YOUTUBE_ID_RE.match(vid):
                                    continue
                                page = f"https://www.youtube.com/watch?v={vid}"
                                loaded.append(MusicTrack(
                                    id=vid,
                                    title=str(item.get("title") or "Canción")[:200],
                                    url=page,
                                    webpage_url=page,
                                    duration=int(item.get("duration") or 0),
                                    thumbnail=str(item.get("thumbnail") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"),
                                    uploader=str(item.get("uploader") or "YouTube")[:100],
                                    requester_id=int(user_id or 0),
                                    requester_name=str(payload.get("user_name") or "Dashboard Web")[:60],
                                    platform="youtube",
                                ))
                            if not loaded:
                                result = {"error": "La playlist no tiene canciones reproducibles."}
                            else:
                                idle = not player.current and not player.voice_client.is_playing()
                                if idle:
                                    first = loaded.pop(0)
                                    player.queue.extend(loaded)
                                    await player.play_track(first)
                                    result = {"status": "ok", "added": len(loaded) + 1}
                                else:
                                    player.queue.extend(loaded)
                                    player.trigger_prefetch()
                                    result = {"status": "ok", "added": len(loaded)}
                    elif cmd == "247":
                        is_prem = await self.bot.db.is_guild_premium(guild, self.bot)
                        if not is_prem:
                            result = {"error": "El Modo 24/7 requiere Dabot Premium ⭐"}
                        else:
                            val = bool(payload.get("enabled", not player.is_247))
                            player.is_247 = val
                            if val:
                                player.cancel_disconnect()
                            result = {"status": "ok", "is_247": player.is_247}
                    elif cmd == "lofi":
                        user_id = payload.get("user_id")
                        user = guild.get_member(user_id) if user_id else None
                        if not player.voice_client and user and user.voice and user.voice.channel:
                            await player.connect_voice(user.voice.channel)
                        lofi_t = create_radio_track("lofi", user or "Dashboard Lofi")
                        player.radio_mode = "lofi"
                        player.queue.clear()
                        await player.play_track(lofi_t)
                        result = {"status": "ok", "radio": "lofi"}
                    elif cmd == "radio":
                        station = str(payload.get("station", "lofi")).lower()
                        user_id = payload.get("user_id")
                        user = guild.get_member(user_id) if user_id else None
                        if not player.voice_client and user and user.voice and user.voice.channel:
                            await player.connect_voice(user.voice.channel)
                        radio_t = create_radio_track(station, user or "Dashboard Radio")
                        if radio_t:
                            player.radio_mode = station
                            player.queue.clear()
                            await player.play_track(radio_t)
                            result = {"status": "ok", "radio": station}
                        else:
                            result = {"error": f"Estación '{station}' no encontrada"}
                    elif cmd == "ai_session":
                        is_prem = await self.bot.db.is_guild_premium(guild, self.bot)
                        if not is_prem:
                            result = {"error": "El DJ IA Inteligente requiere Dabot Premium ⭐"}
                        else:
                            prompt = str(payload.get("prompt", "")).strip()
                            user_id = payload.get("user_id")
                            user = guild.get_member(user_id) if user_id else None
                            if not player.voice_client and user and user.voice and user.voice.channel:
                                await player.connect_voice(user.voice.channel)
                            from utils.ai_music import generate_ai_playlist
                            ai_data = await generate_ai_playlist(prompt)
                            if ai_data and ai_data.get("tracks"):
                                first_t, rem_t = await player.start_ai_session(ai_data, user or "Dashboard DJ IA")
                                result = {
                                    "status": "ok",
                                    "session_title": ai_data.get("session_title", "Sesión IA"),
                                    "tracks_count": (1 if first_t else 0) + len(rem_t),
                                    "now_playing": first_t.title if first_t else None
                                }
                            else:
                                result = {"error": "No se pudieron obtener temas para esta petición con IA"}
                    elif cmd == "similar":
                        if not player.current:
                            result = {"error": "No hay ninguna canción en reproducción"}
                        else:
                            history_set = set(player.history)
                            history_set.add(player.current.id)
                            candidates = await fetch_autoplay_candidates(
                                player.current,
                                history_set,
                                seed_offset=random.randint(1, 10),
                                ai_context=player.ai_session_context,
                                session=player.session_tracks(),
                            )
                            fresh = [c for c in candidates if c.id not in history_set and autoplay_ok(c)][:5]
                            for t in fresh:
                                t.requester_name = f"✨ Similar a {player.current.title[:20]}"
                                player.queue.append(t)
                            player.trigger_prefetch()
                            result = {"status": "ok", "added": len(fresh)}
                    await player.update_np_message()
                    await player.sync_state()
                    await self.bot.db.execute(
                        "UPDATE music_commands SET status = 'done', result = ? WHERE id = ?",
                        json.dumps(result), cmd_id
                    )
                except Exception as ex:
                    logger.error(f"Error handling IPC command {cmd}: {ex}")
                    await self.bot.db.execute(
                        "UPDATE music_commands SET status = 'error', result = ? WHERE id = ?",
                        json.dumps({"error": str(ex)}), cmd_id
                    )
        except Exception as e:
            logger.debug(f"poll_commands_loop error: {e}")

    def _command_is_mine(self, guild: discord.Guild, player: "GuildPlayer", payload: dict) -> bool:
        """¿Le toca a Dabot esta orden de la web, o a un Dabot's DJ del mismo servidor?

        Manda el canal de voz de quien pulsa: si está con un DJ, la orden es del DJ. Si no
        está en voz, la orden es del bot que esté sonando.
        """
        target = payload.get("target_bot_id")
        if target:
            # La web ya sabe qué bot está viendo el usuario y manda la orden a ese.
            me = getattr(self.bot, "user", None)
            return me is not None and str(target) == str(me.id)
        connected = bool(player.voice_client and player.voice_client.is_connected())
        my_channel = player.voice_client.channel if connected else None
        try:
            member = guild.get_member(int(payload.get("user_id") or 0))
        except (TypeError, ValueError):
            member = None
        user_channel = member.voice.channel if member and member.voice and member.voice.channel else None
        dj_channels = {
            m.voice.channel.id
            for dj in DJ_BOTS
            if (m := guild.get_member(dj["id"])) and m.voice and m.voice.channel
        }
        if user_channel is not None:
            if my_channel is not None and my_channel.id == user_channel.id:
                return True
            if user_channel.id in dj_channels:
                return False
            # Canal sin bot de música: Dabot entra si está libre.
            return True
        if connected:
            return True
        return not dj_channels

    @tasks.loop(seconds=15)
    async def state_heartbeat_loop(self):
        """Refresca en la base de datos el estado de los reproductores que están en voz.

        La web descarta el estado de un bot si lleva más de 45 s sin refrescarse: así una
        caída no deja un «sonando» fantasma para siempre.
        """
        for player in list(self.players.values()):
            if player.voice_client and player.voice_client.is_connected():
                try:
                    await player.sync_state()
                except Exception as e:
                    logger.debug(f"state heartbeat error: {e}")

    @state_heartbeat_loop.before_loop
    async def _before_state_heartbeat(self):
        await self.bot.wait_until_ready()

    @tasks.loop(hours=6)
    async def cache_clean_loop(self):
        """Clean old audio cache files periodically."""
        clean_old_cache(max_age_hours=12)
        try:
            # Las órdenes de la web ya atendidas (o caducadas) no hacen falta pasado un día.
            await self.bot.db.execute("DELETE FROM music_commands WHERE created_at < ?", time.time() - 86400)
        except Exception as e:
            logger.debug(f"music_commands cleanup error: {e}")


async def setup(bot: commands.Bot):
    await bot.add_cog(Music(bot))
