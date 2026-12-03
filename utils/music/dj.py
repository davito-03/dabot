"""DJ fleet metadata, multi-bot delegation IPC, and invite panel builder."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Optional

import discord

logger = logging.getLogger("Dabot.Music")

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


async def dispatch_to_dj(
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
    cog,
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
            if not member.voice or not member.voice.channel or member.voice.channel.id == user_vc.id:
                available_dj = dj
                break

    if available_dj:
        dispatched = await cog.dispatch_to_dj(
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
                    "**Dabot 🦞** ya está ocupado reproduciendo en otro canal de voz.\n\n"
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
                "**Dabot 🦞** ya está ocupado reproduciendo música.\n\n"
                "Para poder reproducir música en **varios canales de voz a la vez** en este servidor, "
                "añade a los bots alternativos de **Dabot's DJ**.\n"
                "Una vez invitados, se unirán automáticamente a tus salas de voz cuando Dabot esté en uso."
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


def build_djs_panel_payload(guild: Optional[discord.Guild]) -> tuple[discord.Embed, discord.ui.View]:
    """Build the embed and invite link buttons for the DJs panel (/util djs and !djs)."""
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

    view.add_item(
        discord.ui.Button(label="Panel Web", url="https://dabot.davito.es/dashboard", style=discord.ButtonStyle.link, emoji="🎛️")
    )
    return embed, view
