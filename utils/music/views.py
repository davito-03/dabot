"""Interactive Discord UI views and embed builders for music playback, lyrics, and queue."""

from __future__ import annotations

import random
from typing import Any, List, Optional

import discord

from utils.lyrics_provider import split_lyrics_to_pages
from utils.music_core import (
    create_radio_track,
    fetch_autoplay_candidates,
    fetch_track_lyrics,
)


def build_lyrics_embed(
    title: str,
    artist: str,
    pages: List[str],
    page_index: int,
    thumbnail: Optional[str] = None,
    provider: Optional[str] = "LRCLIB",
) -> discord.Embed:
    """Build a paginated lyrics embed with artist/provider metadata."""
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


class MusicControlView(discord.ui.View):
    """Interactive Discord buttons for music player control.

    Con ``guild_id`` a 0 es la copia que atiende los botones de mensajes anteriores a un reinicio.
    """

    def __init__(self, cog: Any, guild_id: int):
        super().__init__(timeout=None)
        self.cog = cog
        self.guild_id = guild_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not self.guild_id and interaction.guild_id:
            # Cada pulsación usa su propia copia: dos servidores a la vez no se mezclan.
            view = MusicControlView(self.cog, interaction.guild_id)
            custom_id = (interaction.data or {}).get("custom_id")
            for item in view.children:
                if getattr(item, "custom_id", None) == custom_id:
                    await item.callback(interaction)
                    break
            return False
        return True

    def _get_player(self):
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
        await interaction.response.defer(ephemeral=True)
        if not await player.connect_voice(interaction.user.voice.channel):
            await interaction.followup.send(f"❌ {player.last_error}", ephemeral=True)
            return
        lofi_track = create_radio_track("lofi", interaction.user)
        player.radio_mode = "lofi"
        player.queue.clear()
        await player.play_track(lofi_track)
        await interaction.followup.send("☕ **Modo Lofi iniciado**: Transmisión 24/7 en directo.", ephemeral=True)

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
                ephemeral=True,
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
        await interaction.followup.send(
            f"✨ Añadidas **{len(fresh)} canciones similares** a la cola a partir de **{player.current.title}**.",
            ephemeral=True,
        )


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
        self.btn_prev.disabled = self.current_page == 0
        self.btn_next.disabled = self.current_page >= len(self.pages) - 1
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
        self.btn_prev.disabled = self.page == 0
        self.btn_next.disabled = self.page >= total - 1
        self.btn_counter.label = f"{self.page + 1}/{total}"
        has_queue = len(self.player.queue) > 0
        self.btn_shuffle.disabled = len(self.player.queue) <= 1
        self.btn_clear.disabled = not has_queue

    def build_embed(self) -> discord.Embed:
        guild_name = getattr(self.player.guild, "name", "Servidor") if hasattr(self.player, "guild") else "Servidor"
        embed = discord.Embed(title=f"📜 Cola de Música · {guild_name}", color=discord.Color.blue())
        if self.player.current:
            embed.add_field(
                name="🔊 Ahora sonando",
                value=f"**[{self.player.current.title}]({self.player.current.webpage_url})** (`{self.player.current.duration_formatted}`)",
                inline=False,
            )
        if not self.player.queue:
            embed.description = "La cola está vacía." if not self.player.current else ""
            if self.player.autoplay and self.player.prefetched_track:
                embed.add_field(
                    name="📻 Próxima (Autoplay)",
                    value=f"**[{self.player.prefetched_track.title}]({self.player.prefetched_track.webpage_url})**",
                    inline=False,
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
            embed.add_field(name=f"Próximas canciones (Pág {self.page + 1}/{total_pages})", value=queue_val, inline=False)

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
        self.player.shuffle()
        self.page = 0
        self._update_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="Vaciar", emoji="🗑️", style=discord.ButtonStyle.danger)
    async def btn_clear(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._check_author(interaction):
            return
        self.player.clear()
        self.page = 0
        self._update_buttons()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
