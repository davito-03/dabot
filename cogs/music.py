"""
Music Cog for Dabot.
Provides full-featured music streaming, queueing, Spotify/Deezer/Apple Music resolution,
gapless pre-downloading, YouTube suggestions autocomplete, Autoplay (unlimited for Premium,
20/day for Free), volume control, seeking, and dashboard IPC.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import time
from typing import Any, AsyncIterator, Dict, List, Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from utils import music_core, voice_engine
from utils.lyrics_provider import get_lyrics_for_query, split_lyrics_to_pages
from utils.music.dj import build_djs_panel_payload, dispatch_to_dj, try_delegate_to_dj
from utils.music.ipc import command_is_mine, poll_ipc_commands
from utils.music.player import GuildPlayer
from utils.music.views import LyricsPaginationView, MusicControlView, QueuePaginatorView, build_lyrics_embed
from utils.music_core import (
    RADIO_STATIONS,
    autoplay_ok,
    clean_old_cache,
    create_radio_track,
    extract_track_info,
    fetch_autoplay_candidates,
    fetch_track_lyrics,
    get_music_suggestions,
    parse_time_str,
    warm_up,
)

logger = logging.getLogger("Dabot.Music")

# Sesiones más viejas que esto no se retoman al reiniciar el bot.
RESUME_MAX_AGE = 900.0
# Canal donde Dabot manda sus avisos de errores (el mismo que usa main.py).
ALERT_CHANNEL_ID = 1559622862044795042
ALERT_EVERY = 12 * 3600.0

# Los comandos de barra llegan como Interaction y los de prefijo como Context. Cada orden se
# escribe una sola vez y estas tres funciones se ocupan de la diferencia.
Target = discord.Interaction | commands.Context


def _is_slash(target: Target) -> bool:
    return isinstance(target, discord.Interaction)


def _requester(target: Target) -> discord.Member | discord.User:
    return target.user if _is_slash(target) else target.author


async def _reply(
    target: Target,
    content: Optional[str] = None,
    *,
    embed: Optional[discord.Embed] = None,
    view: Optional[discord.ui.View] = None,
    ephemeral: bool = False,
    deferred: bool = False,
) -> None:
    """Contesta. ``deferred`` es si la respuesta de barra ya se aplazó (``_working``)."""
    text = () if content is None else (content,)
    options: Dict[str, Any] = {}
    if embed is not None:
        options["embed"] = embed
    if view is not None:
        options["view"] = view
    if not _is_slash(target):
        await target.send(*text, **options)
        return
    if ephemeral:
        options["ephemeral"] = True
    send = target.followup.send if deferred else target.response.send_message
    await send(*text, **options)


@contextlib.asynccontextmanager
async def _working(target: Target) -> AsyncIterator[None]:
    """Avisa de que la respuesta tarda: aplaza la de barra, o enseña «escribiendo…»."""
    if _is_slash(target):
        await target.response.defer()
        yield
    else:
        async with target.typing():
            yield


class Music(commands.Cog):
    """Música avanzada con yt-dlp, soporte de Spotify/Deezer, Autoplay y Dashboard."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.players: Dict[int, GuildPlayer] = {}
        self.poll_commands_loop.start()
        self.cache_clean_loop.start()
        self._reconnect_task: Optional[asyncio.Task] = None
        self._warm_task: Optional[asyncio.Task] = None
        self.watch: Optional[voice_engine.VoiceWatch] = None
        self._alerts: Dict[str, float] = {}

    async def cog_load(self):
        voice_engine.install()
        self.watch = voice_engine.VoiceWatch(self.bot, on_alert=self._on_unheard, on_dead=self._on_voice_dead)
        self.watch.start()
        try:
            # Los botones de mensajes anteriores a un reinicio siguen funcionando.
            self.bot.add_view(MusicControlView(self, 0))
        except Exception as e:
            logger.debug(f"No pude registrar los botones del reproductor: {e}")
        self._reconnect_task = asyncio.create_task(self._resume_sessions())
        self._warm_task = asyncio.create_task(self._warm_up_later())
        self.state_heartbeat_loop.start()

    async def _warm_up_later(self):
        await self.bot.wait_until_ready()
        problems = voice_engine.stack_problems()
        if problems:
            await self._alert_owner("motor", "🔇 Con lo instalado no se me va a oír: " + "; ".join(problems))
        await asyncio.sleep(random.uniform(8, 20))
        await warm_up()

    async def _on_unheard(self, client: discord.VoiceClient, reason: str, text: str):
        player = self.players.get(client.guild.id)
        if player is not None and player.current is not None:
            await player.warn_unheard(reason, text)
        if reason == voice_engine.NO_KEY:
            await self._alert_owner(
                "voz",
                f"🔇 No se me oye en **{client.guild.name}**: Discord no da la clave de cifrado.\n`{voice_engine.describe_stack()}`",
            )

    async def _alert_owner(self, kind: str, text: str):
        """Avisa en el canal de errores, como mucho una vez cada 12 horas por motivo."""
        now = time.time()
        if now - self._alerts.get(kind, 0.0) < ALERT_EVERY:
            return
        self._alerts[kind] = now
        channel = self.bot.get_channel(ALERT_CHANNEL_ID)
        if channel is None:
            return
        try:
            await channel.send(text)
        except discord.DiscordException as e:
            logger.info(f"No pude avisar en el canal de errores: {e}")

    async def _on_voice_dead(self, client: discord.VoiceClient):
        """El motor no consiguió reconectar: se vuelve a entrar de cero."""
        player = self.players.get(client.guild.id)
        if player is not None and player.current is not None:
            await player.recover_voice()

    async def cog_unload(self):
        self.poll_commands_loop.cancel()
        self.cache_clean_loop.cancel()
        self.state_heartbeat_loop.cancel()
        for task in (self._reconnect_task, self._warm_task):
            if task is not None and not task.done():
                task.cancel()
        if self.watch is not None:
            self.watch.stop()
        try:
            from utils import music_reco

            await music_reco.get_engine().close()
        except Exception:
            pass
        try:
            from utils.lyrics_provider import lyrics_provider

            await lyrics_provider.close()
        except Exception:
            pass

    async def _resume_sessions(self):
        """Tras un reinicio: retoma lo que sonaba hace poco y las salas en modo 24/7."""
        await self.bot.wait_until_ready()
        rows: List[Dict[str, Any]] = []
        columns = (
            "guild_id", "voice_channel_id", "channel_id", "radio_mode", "is_247", "is_playing",
            "current_track", "queue", "volume", "loop_mode", "autoplay", "position", "updated_at",
        )
        try:
            found = await self.bot.db.fetch_all(
                f"SELECT {', '.join(columns)} FROM music_player_state "
                "WHERE voice_channel_id IS NOT NULL AND (is_247 = 1 OR (is_playing = 1 AND updated_at > ?))",
                time.time() - RESUME_MAX_AGE,
            )
            rows = [dict(zip(columns, row)) for row in found]
            # Las de ahora ya están leídas; que la web no enseñe las de antes del reinicio.
            await self.bot.db.execute(
                "UPDATE music_bot_state SET is_playing = 0, is_paused = 0, current_track = NULL, queue = '[]', "
                "voice_channel_id = NULL, listeners = '[]', position = 0, updated_at = ? WHERE bot_id = ?",
                time.time(), str(self.bot.user.id),
            )
        except Exception as e:
            logger.warning(f"No pude leer las sesiones de música guardadas: {e}")
        await asyncio.sleep(4.0)
        for row in rows:
            guild = self.bot.get_guild(row["guild_id"])
            if not guild:
                continue
            try:
                if row["is_247"] and not await self.bot.db.is_guild_premium(guild, self.bot):
                    row["is_247"] = 0
                if (row["updated_at"] or 0) < time.time() - RESUME_MAX_AGE:
                    row["current_track"] = None if not row["radio_mode"] else row["current_track"]
                player = self.get_player(guild)
                if player.current is not None:
                    continue
                if await player.restore(row):
                    logger.info(f"Retomada la música en '{guild.name}'")
                elif row["is_247"]:
                    channel = guild.get_channel(row["voice_channel_id"])
                    if isinstance(channel, discord.VoiceChannel) and await player.connect_voice(channel):
                        player.is_247 = True
                        logger.info(f"Reconnected 24/7 session in '{guild.name}' ({channel.name})")
            except Exception:
                logger.exception(f"No pude retomar la música de {guild.name}")

    def get_player(self, guild: discord.Guild) -> GuildPlayer:
        if guild.id not in self.players:
            self.players[guild.id] = GuildPlayer(self, guild)
        return self.players[guild.id]

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        """Sigue lo que pasa en el canal de Dabot: que lo muevan, que lo echen o que se quede solo."""
        player = self.players.get(member.guild.id)
        if player is None:
            return
        if member.id == self.bot.user.id:
            if after.channel is None:
                # Aviso repetido, o el motor de voz saliendo y entrando él solo por un corte.
                if before.channel is None or voice_engine.is_rejoining(member.guild):
                    return
                await player.removed_from_voice(before.channel)
                return
            if before.channel and before.channel.id != after.channel.id:
                player.last_channel_id = after.channel.id
                asyncio.create_task(player.update_voice_status(None, channel=before.channel))
                if player.current:
                    asyncio.create_task(player.update_voice_status(player.current, channel=after.channel))

        mine = player.voice_client.channel if (player.voice_client and player.voice_client.channel) else None
        if mine is None or mine not in (before.channel, after.channel):
            return
        player.note_listeners()
        # Alguien entró o salió del canal de Dabot: la web tiene que saberlo ya para
        # enseñarle (o dejar de enseñarle) este reproductor.
        if not member.bot and before.channel != after.channel:
            asyncio.create_task(player.sync_state())

    musica = app_commands.Group(name="musica", description="Comandos del reproductor de música de Dabot")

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
        if len(choices) >= 5 or not current or len(current.strip()) < 2:
            return choices[:10] if len(choices) >= 5 else choices
        suggestions = await get_music_suggestions(current.strip())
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
        return await dispatch_to_dj(
            guild_id, voice_channel_id, text_channel_id, query, requester_id, requester_name, target_bot_id
        )

    async def try_delegate_to_dj(
        self,
        guild: discord.Guild,
        user_vc: discord.VoiceChannel,
        text_channel: discord.abc.Messageable,
        cancion: str,
        user: discord.Member,
        interaction: Optional[discord.Interaction] = None,
    ) -> bool:
        return await try_delegate_to_dj(self, guild, user_vc, text_channel, cancion, user, interaction=interaction)

    # Slash: /util djs (en cogs/utility.py). Prefijo: !djs.
    async def send_djs_panel(self, interaction: discord.Interaction):
        """Muestra la lista de DJs independientes y permite invitarlos."""
        embed, view = build_djs_panel_payload(interaction.guild)
        await interaction.response.send_message(embed=embed, view=view)

    @commands.command(name="djs", aliases=["invitardj", "dabotdj", "musicbots"])
    async def prefix_djs(self, ctx: commands.Context):
        """Muestra la lista de DJs independientes y permite invitarlos."""
        embed, view = build_djs_panel_payload(ctx.guild)
        await ctx.send(embed=embed, view=view)

    def build_lyrics_embed(
        self,
        title: str,
        artist: str,
        pages: List[str],
        page_index: int,
        thumbnail: Optional[str] = None,
        provider: Optional[str] = "LRCLIB",
    ) -> discord.Embed:
        return build_lyrics_embed(title, artist, pages, page_index, thumbnail, provider)

    # ══════════════════════════════════════════════════════════════════════
    #  SHARED COMMAND IMPLEMENTATIONS
    # ══════════════════════════════════════════════════════════════════════
    async def _exec_play(self, target: Target, cancion: str) -> None:
        """Busca y pone (o encola) lo que piden. Lo usan /play, /musica play y !play."""
        user = _requester(target)
        if not user.voice or not user.voice.channel:
            await _reply(target, "❌ Debes estar conectado a un canal de voz para poner música.", ephemeral=True)
            return
        async with _working(target):
            player = self.get_player(target.guild)
            user_vc = user.voice.channel

            # Delegación automática: si Dabot normal ya está sonando en OTRO canal de voz
            if player.busy_elsewhere(user_vc) and await self.try_delegate_to_dj(
                target.guild, user_vc, target.channel, cancion, user, interaction=target if _is_slash(target) else None
            ):
                return

            player.text_channel = target.channel
            # Entrar al canal y buscar la canción a la vez: se ahorra la espera de la más corta.
            joining = asyncio.create_task(player.connect_voice(user_vc))
            tracks, err = await extract_track_info(cancion, user, predownload=not player.current)
            if not await joining:
                await _reply(
                    target, f"❌ {player.last_error or 'No se pudo conectar a tu canal de voz. Revisa mis permisos.'}", deferred=True
                )
                return
            if err or not tracks:
                await _reply(target, f"❌ {err or 'No se encontraron resultados.'}", deferred=True)
                if not player.current and not player.queue:
                    player.schedule_disconnect()
                return
            await self._play_or_queue(target, player, user, tracks)

    async def _play_or_queue(self, target: Target, player: GuildPlayer, user: Any, tracks: List[Any]) -> None:
        first = tracks[0]
        if not player.current:
            player.queue.extend(tracks[1:])
            if len(tracks) == 1:
                await _reply(target, f"🎶 Reproduciendo: **{first.title}** (`{first.duration_formatted}`)", deferred=True)
            else:
                await _reply(target, f"📜 Lista añadida ({len(tracks)} canciones). Reproduciendo: **{first.title}**", deferred=True)
            await player.play_track(first)
            return
        player.queue.extend(tracks)
        if len(tracks) == 1:
            embed = discord.Embed(
                title="📥 Añadida a la cola",
                description=f"**[{first.title}]({first.webpage_url})**\nPosición: `#{len(player.queue)}` • Duración: `{first.duration_formatted}`",
                color=discord.Color.green(),
            )
            if first.thumbnail:
                embed.set_thumbnail(url=first.thumbnail)
            embed.set_footer(text=f"Pedido por {user.display_name}")
            await _reply(target, embed=embed, deferred=True)
        else:
            await _reply(target, f"📜 Se añadieron **{len(tracks)} canciones** a la cola.", deferred=True)
        player.trigger_prefetch()
        await player.sync_state()

    async def _exec_playnext(self, target: Target, cancion: str, saltar_ahora: bool = False) -> None:
        """Pone algo el primero de la cola: un número de la cola, una búsqueda o un enlace."""
        user = _requester(target)
        if not user.voice or not user.voice.channel:
            await _reply(target, "❌ Debes estar conectado a un canal de voz.", ephemeral=True)
            return
        player = self.get_player(target.guild)
        user_vc = user.voice.channel
        if player.busy_elsewhere(user_vc):
            await _reply(
                target,
                f"❌ Estoy sonando en **{player.voice_client.channel.name}**. Usa `/play` y te mando un DJ libre.",
                ephemeral=True,
            )
            return
        player.text_channel = target.channel

        # Mover algo de la cola es inmediato; buscar tarda, y Discord solo espera 3 segundos.
        if cancion.strip().isdigit():
            pos = int(cancion.strip())
            if not 1 <= pos <= len(player.queue):
                await _reply(
                    target, f"❌ La posición `{pos}` no existe en la cola (hay {len(player.queue)} canciones).", ephemeral=True
                )
                return
            item = player.queue.pop(pos - 1)
            player.queue.insert(0, item)
            player.trigger_prefetch(force=True)
            await player.sync_state()
            if saltar_ahora:
                player.skip()
                await _reply(target, f"⏭️ Saltando inmediatamente a: **{item.title}**")
            else:
                await _reply(target, f"🔝 Movida a la posición #1 de la cola (siguiente en sonar): **{item.title}**")
            return

        async with _working(target):
            joining = asyncio.create_task(player.connect_voice(user_vc))
            tracks, err = await extract_track_info(cancion, user, predownload=not player.current)
            if not await joining:
                await _reply(target, f"❌ {player.last_error or 'No se pudo conectar a tu canal de voz.'}", deferred=True)
                return
            if err or not tracks:
                await _reply(target, f"❌ {err or 'No se encontraron resultados.'}", deferred=True)
                return
            first = tracks[0]
            if not player.current:
                player.queue = tracks[1:] + player.queue
                await _reply(target, f"🎶 Reproduciendo ahora: **{first.title}**", deferred=True)
                await player.play_track(first)
                return
            player.queue = tracks + player.queue
            player.trigger_prefetch(force=True)
            await player.sync_state()
            if saltar_ahora:
                player.skip()
                await _reply(target, f"⏭️ Saltando inmediatamente a: **{first.title}**", deferred=True)
                return
            extra = f" (+{len(tracks) - 1} más)" if len(tracks) > 1 else ""
            await _reply(
                target, f"🔝 Añadida al frente de la cola (siguiente en sonar): **{first.title}**{extra}", deferred=True
            )

    async def _handle_lyrics(self, target: Target, query: Optional[str] = None) -> None:
        """Letra de la canción que suena o, con ``query``, de la que pidan."""
        async with _working(target):
            player = self.get_player(target.guild)
            if query:
                found = await get_lyrics_for_query(title=query)
                if not found or not found.lyrics:
                    await _reply(target, f"❌ No se encontró la letra para la búsqueda: `{query}`.", deferred=True)
                    return
                pages = split_lyrics_to_pages(found.lyrics)
                title, artist, thumb, provider = found.title, found.artist, None, found.provider
            else:
                track = player.current
                if not track:
                    await _reply(target, "❌ No hay ninguna canción reproduciéndose actualmente en este servidor.", deferred=True)
                    return
                if track.platform == "radio":
                    await _reply(target, "📻 Las estaciones de radio en directo no disponen de letras.", deferred=True)
                    return
                if not track.lyrics:
                    await fetch_track_lyrics(track)
                if not track.lyrics:
                    await _reply(target, f"❌ No se encontró la letra de **{track.title}** en los proveedores.", deferred=True)
                    return
                pages = split_lyrics_to_pages(track.lyrics)
                title = getattr(track, "lyrics_title", None) or track.title
                artist, thumb, provider = track.lyrics_artist or track.uploader, track.thumbnail, track.lyrics_provider

            embed = self.build_lyrics_embed(title, artist, pages, 0, thumb, provider)
            view = LyricsPaginationView(self, title, artist, pages, thumb, provider) if len(pages) > 1 else None
            await _reply(target, embed=embed, view=view, deferred=True)

    async def _exec_ai_session(self, target: Target, peticion: str) -> None:
        user = _requester(target)
        if not await self.bot.db.is_guild_premium(target.guild, self.bot):
            embed = discord.Embed(
                title="⭐ DJ IA Inteligente · Exclusivo de Dabot Premium",
                description=(
                    "El **DJ IA Inteligente** analiza tus gustos musicales en tiempo real a partir de cualquier frase o vibra "
                    "que le pidas, construyendo una sesión personalizada de 15 a 30 canciones y manteniendo un autoplay afinado en ese estilo.\n\n"
                    "✨ **Mejora tu servidor a Premium** en **[dabot.davito.es](https://dabot.davito.es)** para desbloquear el DJ IA y todas las ventajas exclusivas."
                ),
                color=discord.Color.gold(),
            )
            embed.set_footer(text="Dabot Premium • dabot.davito.es")
            await _reply(target, embed=embed, ephemeral=True)
            return

        if not user.voice or not user.voice.channel:
            await _reply(
                target,
                "❌ Debes estar conectado a un canal de voz para que Dabot pueda unirse a reproducir.",
                ephemeral=True,
            )
            return

        async with _working(target):
            from utils.ai_music import generate_ai_playlist

            ai_data = await generate_ai_playlist(peticion)
            if not ai_data or not ai_data.get("tracks"):
                await _reply(
                    target,
                    "❌ No se pudo generar la sesión musical con IA en este momento. Inténtalo de nuevo con otra frase.",
                    deferred=True,
                )
                return

            player = self.get_player(target.guild)
            player.text_channel = target.channel
            if not await player.connect_voice(user.voice.channel):
                await _reply(
                    target, f"❌ {player.last_error or 'No se pudo conectar a tu canal de voz. Revisa mis permisos.'}", deferred=True
                )
                return

            first_track, remaining_tracks = await player.start_ai_session(ai_data, user)
            if not first_track:
                await _reply(target, "❌ No se pudieron encontrar canciones para esta sesión en YouTube.", deferred=True)
                return

            embed = discord.Embed(
                title=f"🎧 DJ IA Inteligente: {ai_data.get('session_title', 'Sesión Personalizada')}",
                description=f"*{ai_data.get('description', '')}*\n\n> 💬 **Petición:** {peticion[:150]}",
                color=discord.Color.blurple(),
            )
            main_artists = ", ".join(ai_data.get("main_artists") or [])
            genres = ", ".join(ai_data.get("genres") or [])
            if main_artists:
                embed.add_field(name="🎤 Artistas Destacados", value=main_artists, inline=False)
            if genres:
                embed.add_field(name="🎵 Géneros / Vibra", value=genres, inline=True)
            embed.add_field(name="🎶 Canciones en Cola", value=f"**{1 + len(remaining_tracks)} temas** listos", inline=True)
            embed.add_field(name="▶️ Sonando Ahora", value=f"[{first_track.title}]({first_track.webpage_url})", inline=False)
            embed.add_field(
                name="📻 Autoplay Inteligente",
                value="Activado: Cuando termine la cola, Dabot continuará añadiendo canciones del mismo estilo y artistas.",
                inline=False,
            )
            if first_track.thumbnail:
                embed.set_thumbnail(url=first_track.thumbnail)
            avatar_url = user.display_avatar.url if user.display_avatar else None
            embed.set_footer(text=f"Sesión generada para {user.display_name} • Dabot Premium ⭐", icon_url=avatar_url)
            await _reply(target, embed=embed, deferred=True)

    async def _exec_radio(self, target: Target, estacion: str, *, is_lofi: bool = False) -> None:
        user = _requester(target)
        if not user.voice or not user.voice.channel:
            await _reply(target, "❌ Debes estar conectado a un canal de voz.", ephemeral=True)
            return
        station = estacion.lower().replace("-", "_")
        track = create_radio_track(station, user)
        if not track:
            names = ", ".join(f"`{name}`" for name in RADIO_STATIONS)
            await _reply(target, f"❌ Estación desconocida. Estaciones disponibles: {names}", ephemeral=True)
            return

        async with _working(target):
            player = self.get_player(target.guild)
            player.text_channel = target.channel
            if not await player.connect_voice(user.voice.channel):
                await _reply(target, f"❌ {player.last_error or 'No se pudo conectar a tu canal de voz.'}", deferred=True)
                return
            player.radio_mode = station
            player.queue.clear()
            if not await player.play_track(track):
                await _reply(target, f"❌ No pude poner **{track.title}** ahora mismo.", deferred=True)
                return

            if not _is_slash(target):
                text = (
                    "☕ **Modo Lofi activado**: Reproduciendo Lofi Hip Hop 24/7 en directo."
                    if is_lofi else f"📻 Sintonizando **{track.title}** en directo."
                )
                await _reply(target, text)
                return

            is_premium = await self.bot.db.is_guild_premium(target.guild, self.bot)
            if is_lofi:
                footer = "Modo 24/7 activo o disponible con /musica 247 ⭐" if is_premium else "Servidor Estándar • Consigue 24/7 ininterrumpido con Premium"
                embed = discord.Embed(
                    title="☕ Modo Lofi Activado",
                    description="Reproduciendo **Lofi Hip Hop (Beats to relax/study)** en directo.\n¡Relájate y disfruta del estudio o descanso!",
                    color=0xB58900,
                )
            else:
                footer = "Emisión continua 24/7 ⭐" if is_premium else "Servidor Estándar • Usa /musica 247 para streaming permanente ⭐"
                embed = discord.Embed(
                    title=f"📻 Sintonizando: {track.title}",
                    description=f"**Género:** `{track.uploader}`\n**Transmisión:** En directo (Audio PCM alta calidad)",
                    color=discord.Color.purple(),
                )
            if track.thumbnail:
                embed.set_thumbnail(url=track.thumbnail)
            embed.set_footer(text=footer)
            await _reply(target, embed=embed, deferred=True)

    # ══════════════════════════════════════════════════════════════════════
    #  SLASH & PREFIX COMMAND DEFINITIONS (Preserves 25 /musica children)
    # ══════════════════════════════════════════════════════════════════════
    @app_commands.command(name="play", description="Reproduce música desde YouTube, Spotify, Deezer, Apple Music o búsqueda.")
    @app_commands.describe(cancion="Título de la canción, autor o enlace (YouTube, Spotify, Deezer, etc.)")
    @app_commands.autocomplete(cancion=play_autocomplete)
    async def slash_play(self, interaction: discord.Interaction, cancion: str):
        await self._exec_play(interaction, cancion)

    @musica.command(name="play", description="Reproduce música desde YouTube, Spotify, Deezer, etc.")
    @app_commands.describe(cancion="Título de la canción, autor o enlace (YouTube, Spotify, Deezer, etc.)")
    @app_commands.autocomplete(cancion=play_autocomplete)
    async def slash_musica_play(self, interaction: discord.Interaction, cancion: str):
        await self._exec_play(interaction, cancion)

    @commands.command(name="play", aliases=["p"])
    async def prefix_play(self, ctx: commands.Context, *, cancion: str):
        """Reproduce una canción o playlist con prefijo."""
        await self._exec_play(ctx, cancion)

    async def _cmd_pause(self, target: Target) -> None:
        player = self.get_player(target.guild)
        if not player.current or not player.voice_client or not player.voice_client.is_playing():
            await _reply(target, "❌ No hay nada reproduciéndose para pausar.", ephemeral=True)
            return
        player.pause()
        await _reply(target, "⏸️ Canción pausada.")
        await player.update_np_message()

    @musica.command(name="pause", description="Pausa la reproducción actual.")
    async def slash_pause(self, interaction: discord.Interaction):
        await self._cmd_pause(interaction)

    @commands.command(name="pause")
    async def prefix_pause(self, ctx: commands.Context):
        await self._cmd_pause(ctx)

    async def _cmd_resume(self, target: Target) -> None:
        player = self.get_player(target.guild)
        if not player.is_paused:
            await _reply(target, "❌ La canción no está pausada.", ephemeral=True)
            return
        player.resume()
        await _reply(target, "▶️ Canción reanudada.")
        await player.update_np_message()

    @musica.command(name="resume", description="Reanuda la canción pausada.")
    async def slash_resume(self, interaction: discord.Interaction):
        await self._cmd_resume(interaction)

    @commands.command(name="resume")
    async def prefix_resume(self, ctx: commands.Context):
        await self._cmd_resume(ctx)

    async def _cmd_skip(self, target: Target) -> None:
        player = self.get_player(target.guild)
        if not player.current:
            await _reply(target, "❌ No hay ninguna canción reproduciéndose.", ephemeral=True)
            return
        title = player.current.title
        player.skip()
        await _reply(target, f"⏭️ Saltada: **{title}**")

    @musica.command(name="skip", description="Salta a la siguiente canción.")
    async def slash_skip(self, interaction: discord.Interaction):
        await self._cmd_skip(interaction)

    @commands.command(name="skip", aliases=["s", "next"])
    async def prefix_skip(self, ctx: commands.Context):
        await self._cmd_skip(ctx)

    @musica.command(name="stop", description="Detiene la música, vacía la cola y desconecta al bot.")
    async def slash_stop(self, interaction: discord.Interaction):
        await self.get_player(interaction.guild).stop()
        await interaction.response.send_message("⏹️ Música detenida y desconectado del canal de voz.")

    @commands.command(name="stop")
    async def prefix_stop(self, ctx: commands.Context):
        await self.get_player(ctx.guild).stop()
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

    @musica.command(name="letra", description="Muestra la letra de la canción que está sonando o busca la de un tema.")
    @app_commands.describe(cancion="Canción o artista opcional para buscar su letra (deja vacío para la actual)")
    async def slash_lyrics(self, interaction: discord.Interaction, cancion: Optional[str] = None):
        await self._handle_lyrics(interaction, cancion)

    @commands.command(name="lyrics", aliases=["letra", "letras"])
    async def prefix_lyrics(self, ctx: commands.Context, *, cancion: Optional[str] = None):
        await self._handle_lyrics(ctx, cancion)

    async def _cmd_seek(self, target: Target, tiempo: str) -> None:
        player = self.get_player(target.guild)
        if not player.current:
            await _reply(target, "❌ No hay ninguna canción reproduciéndose.", ephemeral=True)
            return
        secs = parse_time_str(tiempo)
        if secs is None:
            await _reply(target, "❌ Formato de tiempo inválido. Usa segundos (ej. `90`) o `MM:SS` (ej. `1:30`).", ephemeral=True)
            return
        if player.current.duration and secs > player.current.duration:
            await _reply(target, f"❌ El tiempo excede la duración total ({player.current.duration_formatted}).", ephemeral=True)
            return
        async with _working(target):
            await player.seek(secs)
            m, s = divmod(secs, 60)
            await _reply(target, f"⏩ Saltado a **{m}:{s:02d}**.", deferred=True)

    @musica.command(name="seek", description="Salta a un segundo o minuto específico de la canción.")
    @app_commands.describe(tiempo="Tiempo a donde saltar (ej. 1:30, 45, 02:15)")
    async def slash_seek(self, interaction: discord.Interaction, tiempo: str):
        await self._cmd_seek(interaction, tiempo)

    @commands.command(name="seek")
    async def prefix_seek(self, ctx: commands.Context, tiempo: str):
        await self._cmd_seek(ctx, tiempo)

    async def _cmd_volume(self, target: Target, porcentaje: int) -> None:
        if porcentaje < 1 or porcentaje > 150:
            await _reply(target, "❌ El volumen debe estar entre 1% y 150%.", ephemeral=True)
            return
        self.get_player(target.guild).set_volume(porcentaje)
        await _reply(target, f"🔊 Volumen ajustado a **{porcentaje}%**.")

    @musica.command(name="volume", description="Ajusta el volumen de la música (1-150%).")
    @app_commands.describe(porcentaje="Nivel de volumen del 1 al 150")
    async def slash_volume(self, interaction: discord.Interaction, porcentaje: int):
        await self._cmd_volume(interaction, porcentaje)

    @commands.command(name="volume", aliases=["vol"])
    async def prefix_volume(self, ctx: commands.Context, porcentaje: int):
        await self._cmd_volume(ctx, porcentaje)

    @musica.command(name="autoplay", description="Activa o desactiva la reproducción automática de canciones similares.")
    @app_commands.describe(activar="Activar o desactivar autoplay")
    async def slash_autoplay(self, interaction: discord.Interaction, activar: bool):
        player = self.get_player(interaction.guild)
        player.autoplay = activar
        is_premium = await self.bot.db.is_guild_premium(interaction.guild, self.bot)
        quota = "Ilimitado 24/7 (Servidor Premium ⭐)" if is_premium else "Hasta 20 canciones al día (Gratuito)"
        await interaction.response.send_message(f"📻 Autoplay **{'activado' if activar else 'desactivado'}** ({quota}).")
        await player.update_np_message()

    @commands.command(name="autoplay")
    async def prefix_autoplay(self, ctx: commands.Context, estado: Optional[str] = None):
        player = self.get_player(ctx.guild)
        player.autoplay = (not player.autoplay) if estado is None else estado.lower() in ("on", "si", "true", "activar", "1")
        is_premium = await self.bot.db.is_guild_premium(ctx.guild, self.bot)
        quota = "Ilimitado 24/7 (Premium ⭐)" if is_premium else "Hasta 20 canciones al día (Gratis)"
        await ctx.send(f"📻 Autoplay **{'activado' if player.autoplay else 'desactivado'}** ({quota}).")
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

    async def _cmd_shuffle(self, target: Target) -> None:
        player = self.get_player(target.guild)
        if not player.queue:
            await _reply(target, "❌ La cola está vacía.", ephemeral=True)
            return
        player.shuffle()
        await _reply(target, f"🔀 Cola mezclada exitosamente ({len(player.queue)} canciones).")

    @musica.command(name="shuffle", description="Mezcla aleatoriamente las canciones de la cola.")
    async def slash_shuffle(self, interaction: discord.Interaction):
        await self._cmd_shuffle(interaction)

    @commands.command(name="shuffle")
    async def prefix_shuffle(self, ctx: commands.Context):
        await self._cmd_shuffle(ctx)

    @musica.command(name="clear", description="Vacía todas las canciones de la cola.")
    async def slash_clear(self, interaction: discord.Interaction):
        self.get_player(interaction.guild).clear()
        await interaction.response.send_message("🧹 Cola de canciones vaciada.")

    @commands.command(name="clear_queue", aliases=["cq"])
    async def prefix_clear_queue(self, ctx: commands.Context):
        self.get_player(ctx.guild).clear()
        await ctx.send("🧹 Cola de canciones vaciada.")

    async def _cmd_remove(self, target: Target, posicion: int) -> None:
        player = self.get_player(target.guild)
        if posicion < 1 or posicion > len(player.queue):
            await _reply(target, "❌ Posición inválida en la cola.", ephemeral=True)
            return
        removed = player.remove(posicion - 1)
        if removed:
            await _reply(target, f"🗑️ Eliminada de la cola: **{removed.title}**")
        else:
            await _reply(target, "❌ No se pudo eliminar la canción.", ephemeral=True)

    @musica.command(name="remove", description="Elimina una canción específica de la cola.")
    @app_commands.describe(posicion="Número de posición en la cola (1, 2, ...)")
    async def slash_remove(self, interaction: discord.Interaction, posicion: int):
        await self._cmd_remove(interaction, posicion)

    @commands.command(name="remove")
    async def prefix_remove(self, ctx: commands.Context, posicion: int):
        await self._cmd_remove(ctx, posicion)

    @musica.command(name="playnext", description="Pone una canción o una pista de la cola la primera para que suene a continuación.")
    @app_commands.describe(
        cancion="Título, enlace o número en la cola (ej. 3 para mover la canción 3 al primer puesto)",
        saltar_ahora="Si es True, salta de inmediato a esta canción",
    )
    @app_commands.autocomplete(cancion=play_autocomplete)
    async def slash_playnext(self, interaction: discord.Interaction, cancion: str, saltar_ahora: bool = False):
        await self._exec_playnext(interaction, cancion, saltar_ahora=saltar_ahora)

    @commands.command(name="playnext", aliases=["pn", "playtop", "playsiguiente", "siguiente"])
    async def prefix_playnext(self, ctx: commands.Context, *, cancion: str):
        await self._exec_playnext(ctx, cancion)

    async def _cmd_previous(self, target: Target) -> None:
        player = self.get_player(target.guild)
        if not player.previous_tracks:
            await _reply(target, "❌ No hay ninguna canción anterior en el historial reciente.", ephemeral=True)
            return
        prev = player.previous_tracks.pop()
        if player.current:
            player.queue.insert(0, player.current)
        await _reply(target, f"⏮️ Volviendo a la canción anterior: **{prev.title}**")
        await player.play_track(prev)

    @musica.command(name="previous", description="Vuelve a reproducir la canción anterior.")
    async def slash_previous(self, interaction: discord.Interaction):
        await self._cmd_previous(interaction)

    @commands.command(name="previous", aliases=["anterior", "back"])
    async def prefix_previous(self, ctx: commands.Context):
        await self._cmd_previous(ctx)

    async def _cmd_replay(self, target: Target) -> None:
        player = self.get_player(target.guild)
        if not player.current:
            await _reply(target, "❌ No hay nada reproduciéndose.", ephemeral=True)
            return
        await _reply(target, f"🔄 Reiniciando: **{player.current.title}**")
        await player.seek(0)

    @musica.command(name="replay", description="Reinicia la reproducción de la canción actual desde el principio.")
    async def slash_replay(self, interaction: discord.Interaction):
        await self._cmd_replay(interaction)

    @commands.command(name="replay", aliases=["otra"])
    async def prefix_replay(self, ctx: commands.Context):
        await self._cmd_replay(ctx)

    async def _cmd_move(self, target: Target, desde: int, hasta: int) -> None:
        player = self.get_player(target.guild)
        if desde < 1 or desde > len(player.queue) or hasta < 1 or hasta > len(player.queue):
            await _reply(target, "❌ Posición fuera de los límites de la cola.", ephemeral=True)
            return
        item = player.queue.pop(desde - 1)
        player.queue.insert(hasta - 1, item)
        player.trigger_prefetch()
        await player.sync_state()
        await _reply(target, f"🔀 Moví **{item.title}** de la posición `#{desde}` a la `#{hasta}`.")

    @musica.command(name="move", description="Mueve una canción a otra posición dentro de la cola.")
    @app_commands.describe(desde="Posición actual de la canción (1, 2, ...)", hasta="Nueva posición en la cola")
    async def slash_move(self, interaction: discord.Interaction, desde: int, hasta: int):
        await self._cmd_move(interaction, desde, hasta)

    @commands.command(name="move", aliases=["mover"])
    async def prefix_move(self, ctx: commands.Context, desde: int, hasta: int):
        await self._cmd_move(ctx, desde, hasta)

    async def _cmd_skipto(self, target: Target, posicion: int) -> None:
        player = self.get_player(target.guild)
        if posicion < 1 or posicion > len(player.queue):
            await _reply(target, "❌ Esa posición no existe en la cola.", ephemeral=True)
            return
        dest = player.queue[posicion - 1]
        player.queue = player.queue[posicion - 1 :]
        player.skip()
        await _reply(target, f"⏭️ Saltando directamente a: **{dest.title}**")

    @musica.command(name="skipto", description="Salta directamente a una posición específica de la cola.")
    @app_commands.describe(posicion="Número de la canción a la que deseas saltar")
    async def slash_skipto(self, interaction: discord.Interaction, posicion: int):
        await self._cmd_skipto(interaction, posicion)

    @commands.command(name="skipto", aliases=["jumpto"])
    async def prefix_skipto(self, ctx: commands.Context, posicion: int):
        await self._cmd_skipto(ctx, posicion)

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
        player.audio_filter = None if filtro.value == "off" else filtro.value
        await interaction.response.send_message(f"🎛️ Filtro de audio configurado en: **{filtro.name}**.")
        if player.current:
            await player.seek(player.position)

    @commands.command(name="filter", aliases=["filtro"])
    async def prefix_filter(self, ctx: commands.Context, filtro: str = "off"):
        player = self.get_player(ctx.guild)
        val = filtro.lower()
        if val not in {"off", "bassboost", "nightcore", "vaporwave", "8d"}:
            await ctx.send("❌ Filtros válidos: `off`, `bassboost`, `nightcore`, `vaporwave`, `8d`.")
            return
        player.audio_filter = None if val == "off" else val
        await ctx.send(f"🎛️ Filtro configurado en: **{val}**.")
        if player.current:
            await player.seek(player.position)

    @musica.command(name="247", description="Activa o desactiva la permanencia 24/7 en el canal de voz (Exclusivo Premium ⭐).")
    @app_commands.describe(activar="Activar o desactivar el Modo 24/7")
    async def slash_247(self, interaction: discord.Interaction, activar: bool):
        if not await self.bot.db.is_guild_premium(interaction.guild, self.bot):
            embed = discord.Embed(
                title="⭐ Modo 24/7 · Exclusivo de Dabot Premium",
                description=(
                    "El **Modo 24/7** permite que Dabot permanca en tu canal de voz **sin desconectarse nunca por inactividad** "
                    "y se reconecte automáticamente tras cualquier reinicio del servidor.\n\n"
                    "✨ **Mejora tu servidor a Premium** en **[dabot.davito.es](https://dabot.davito.es)** para desbloquear el Modo 24/7, Autoplay ilimitado y todas las ventajas exclusivas."
                ),
                color=discord.Color.gold(),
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
            vc_name = player.voice_client.channel.name if (player.voice_client and player.voice_client.channel) else "tu canal de voz"
            embed = discord.Embed(
                title="🟢 Modo 24/7 Activado ⭐",
                description=(
                    f"Dabot permanecerá conectado de forma ininterrumpida 24/7 en **{vc_name}**.\n"
                    "No se desconectará por inactividad y se reconectará automáticamente tras reinicios."
                ),
                color=discord.Color.green(),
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
        if not await self.bot.db.is_guild_premium(ctx.guild, self.bot):
            await ctx.send("⭐ El **Modo 24/7** es una función exclusiva de **Dabot Premium**. Consíguelo en https://dabot.davito.es")
            return
        player = self.get_player(ctx.guild)
        player.text_channel = ctx.channel
        player.is_247 = (not player.is_247) if estado is None else estado.lower() in ("on", "si", "true", "activar", "1")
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

    @musica.command(name="ai", description="Crea una sesión musical inteligente con IA según lo que te apetezca (⭐ Premium)")
    @app_commands.describe(peticion="¿Qué te apetece escuchar? Ej: los mejores temas de Chase Atlantic y música del estilo")
    async def slash_musica_ai(self, interaction: discord.Interaction, peticion: str):
        await self._exec_ai_session(interaction, peticion)

    @commands.command(name="musica-ai", aliases=["music-ai", "ai-music", "dj-ai"])
    async def prefix_musica_ai(self, ctx: commands.Context, *, peticion: str):
        await self._exec_ai_session(ctx, peticion)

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
                color=discord.Color.green(),
            )
            for i, t in enumerate(fresh, 1):
                embed.add_field(name=f"{i}. {t.title}", value=f"Canal: {t.uploader}", inline=False)
            await ctx.send(embed=embed)

    @musica.command(name="lofi", description="Reproduce música Lofi Hip Hop relajante en directo para estudiar o descansar.")
    async def slash_lofi(self, interaction: discord.Interaction):
        await self._exec_radio(interaction, "lofi", is_lofi=True)

    @commands.command(name="lofi", aliases=["chill"])
    async def prefix_lofi(self, ctx: commands.Context):
        await self._exec_radio(ctx, "lofi", is_lofi=True)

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
        await self._exec_radio(interaction, estacion.value)

    @commands.command(name="radio")
    async def prefix_radio(self, ctx: commands.Context, estacion: str = "lofi"):
        await self._exec_radio(ctx, estacion)

    # ══════════════════════════════════════════════════════════════════════
    #  IPC & BACKGROUND MAINTENANCE LOOPS
    # ══════════════════════════════════════════════════════════════════════
    @tasks.loop(seconds=0.35)
    async def poll_commands_loop(self):
        """Poll and execute pending commands initiated from the Web Dashboard."""
        await poll_ipc_commands(self)

    def _command_is_mine(self, guild: discord.Guild, player: GuildPlayer, payload: dict) -> bool:
        return command_is_mine(self, guild, player, payload)

    @tasks.loop(seconds=15)
    async def state_heartbeat_loop(self):
        """Refresh active players' state so web doesn't discard them as stale."""
        for player in list(self.players.values()):
            if player.voice_client and player.voice_client.is_connected():
                try:
                    await player.sync_state()
                except Exception as e:
                    logger.debug(f"state heartbeat error: {e}")
        store = music_core._info_store
        if store is not None and time.time() - store.last_login_error < 60:
            await self._alert_owner(
                "cookies", "🍪 YouTube rechaza las cookies de Dabot: hay que renovar `cookies.txt` o la música dejará de bajar."
            )

    @state_heartbeat_loop.before_loop
    async def _before_state_heartbeat(self):
        await self.bot.wait_until_ready()

    @tasks.loop(hours=6)
    async def cache_clean_loop(self):
        """Clean old audio cache files and expired web commands periodically."""
        clean_old_cache(max_age_hours=12)
        try:
            await self.bot.db.execute("DELETE FROM music_commands WHERE created_at < ?", time.time() - 86400)
        except Exception as e:
            logger.debug(f"music_commands cleanup error: {e}")


async def setup(bot: commands.Bot):
    await bot.add_cog(Music(bot))
