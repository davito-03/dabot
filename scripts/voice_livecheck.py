"""Prueba real: un bot pone música en un canal de Discord y otro comprueba que se oye.

El que escucha hace lo mismo que un cliente de Discord: entra en el grupo cifrado, descifra cada
paquete y lo decodifica. Si algo no se puede abrir, para una persona sería silencio.

Se lanza en un contenedor desechable (nunca dentro de los de producción):

    docker run --rm --network host -v /opt/dabot/utils:/u:ro -v /opt/dabot/scripts:/s:ro \
        -e SPEAKER_TOKEN=… -e LISTENER_TOKEN=… -e GUILD_NAME=… \
        --entrypoint python dabot-dj:local /s/voice_livecheck.py

Con ``GUILD_NAME`` elige solo un canal de voz vacío; con ``CHANNEL_ID`` usa ese. Si hay gente
dentro, no entra. Sale con 0 si se oye. No escribe nada en ningún chat.
"""

from __future__ import annotations

import asyncio
import math
import os
import struct
import sys
import time
from array import array

sys.path.insert(0, os.environ.get("UTILS_DIR", "/u"))

import davey
import discord
import nacl.secret
import voice_engine

SECONDS = float(os.environ.get("SECONDS", "8"))
CHANNEL_ID = int(os.environ.get("CHANNEL_ID") or 0)
GUILD_NAME = os.environ.get("GUILD_NAME", "")
SILENCE = b"\xf8\xff\xfe"


class Beep(discord.AudioSource):
    """Pitido suave y continuo."""

    def __init__(self) -> None:
        block = array("h")
        for i in range(48000):
            value = int(2500 * math.sin(2 * math.pi * 440 * i / 48000))
            block.extend((value, value))
        self._pcm, self.sent = block.tobytes(), 0

    def read(self) -> bytes:
        start = (self.sent % 50) * 3840
        self.sent += 1
        return self._pcm[start:start + 3840]


class Ear:
    """Escucha lo que manda un usuario concreto, descifrando como un cliente."""

    def __init__(self, client: discord.VoiceClient, speaker_id: int) -> None:
        self.client, self.speaker = client, speaker_id
        self.decoder = discord.opus.Decoder()
        self.total = self.loud = self.transport = 0
        self.reasons: dict[str, int] = {}
        client._connection.add_socket_listener(self.feed)

    def feed(self, data: bytes) -> None:
        if len(data) < 30 or data[0] >> 6 != 2 or (data[1] & 0x7F) != 0x78:
            return
        csrc = data[0] & 0x0F
        head = 12 + 4 * csrc + (4 if data[0] & 0x10 else 0)
        try:
            box = nacl.secret.Aead(bytes(self.client._connection.secret_key))
            body = box.decrypt(data[head:-4], bytes(data[:head]), data[-4:] + bytes(20))
        except Exception:
            self.transport += 1
            return
        if data[0] & 0x10:
            body = body[4 * struct.unpack_from(">H", data, head - 2)[0]:]
        self.total += 1
        if body == SILENCE:
            return
        state = self.client._connection
        try:
            if state.dave_protocol_version and state.dave_session is not None:
                body = bytes(state.dave_session.decrypt(self.speaker, davey.MediaType.audio, body))
            if body == SILENCE:
                return
            pcm = array("h")
            pcm.frombytes(self.decoder.decode(body, fec=False))
        except Exception as exc:
            reason = str(exc)[:90]
            self.reasons[reason] = self.reasons.get(reason, 0) + 1
            return
        if math.sqrt(sum(s * s for s in pcm[::8]) / max(1, len(pcm[::8]))) > 150:
            self.loud += 1


def pick_channel(speaker: discord.Client, listener: discord.Client) -> discord.VoiceChannel | None:
    """Un canal de voz vacío donde los dos pueden entrar y el primero puede hablar."""
    if CHANNEL_ID:
        channel = speaker.get_channel(CHANNEL_ID)
        return channel if isinstance(channel, discord.VoiceChannel) else None
    guild = next((g for g in speaker.guilds if g.name == GUILD_NAME), None)
    other = listener.get_guild(guild.id) if guild is not None else None
    if guild is None or other is None:
        return None
    for channel in guild.voice_channels:
        twin = other.get_channel(channel.id)
        if twin is None or channel.voice_states or channel == guild.afk_channel:
            continue
        mine, theirs = channel.permissions_for(guild.me), twin.permissions_for(other.me)
        if mine.view_channel and mine.connect and mine.speak and theirs.view_channel and theirs.connect:
            return channel
    return None


def make_client() -> discord.Client:
    intents = discord.Intents.none()
    intents.guilds = intents.voice_states = True
    return discord.Client(intents=intents)


async def main() -> int:
    if not discord.opus.is_loaded():
        discord.opus.load_opus("libopus.so.0")
    voice_engine.install()
    print("Instalado:", voice_engine.describe_stack(), "· problemas:", voice_engine.stack_problems() or "ninguno")
    speaker, listener = make_client(), make_client()
    tasks = [
        asyncio.create_task(speaker.start(os.environ["SPEAKER_TOKEN"])),
        asyncio.create_task(listener.start(os.environ["LISTENER_TOKEN"])),
    ]
    voices: list[discord.VoiceClient] = []
    try:
        await asyncio.wait_for(asyncio.gather(speaker.wait_until_ready(), listener.wait_until_ready()), 40)
        chosen = pick_channel(speaker, listener)
        channels = [chosen, listener.get_channel(chosen.id) if chosen is not None else None]
        if not all(isinstance(channel, discord.VoiceChannel) for channel in channels):
            print("No hay un canal de voz vacío en el que puedan entrar los dos bots")
            return 2
        print(f"Canal: #{chosen.name} de «{chosen.guild.name}»")
        people = [uid for uid in channels[0].voice_states if uid not in (speaker.user.id, listener.user.id)]
        if people and os.environ.get("FORCE") != "1":
            print(f"Hay {len(people)} persona(s) en el canal: no molesto")
            return 3
        ear_voice = await channels[1].connect(timeout=20, reconnect=False, self_deaf=False, self_mute=True)
        voices.append(ear_voice)
        ear = Ear(ear_voice, speaker.user.id)
        mouth = await channels[0].connect(timeout=20, reconnect=False, self_deaf=True)
        voices.append(mouth)
        started = time.monotonic()
        mouth.play(Beep(), **voice_engine.play_options(mouth.channel))
        while time.monotonic() - started < 10 and voice_engine.why_unheard(mouth) is not None:
            await asyncio.sleep(0.05)
        ready = time.monotonic() - started
        await asyncio.sleep(0.5)
        ear.total = ear.loud = 0
        ear.reasons.clear()
        await asyncio.sleep(SECONDS)
        health = voice_engine.health_of(mouth)
        wanted = int(SECONDS * 50)
        state = mouth._connection
        print(f"Cifrado DAVE: versión {state.dave_protocol_version}, clave lista a los {ready:.2f} s, servidor {state.endpoint}")
        print(f"Enviados con clave {health.heard}, sin clave {health.unheard}, errores {health.encrypt_errors + health.socket_errors}")
        print(f"Oídos {ear.loud} de {wanted} paquetes ({ear.total} recibidos). Ilegibles: {sum(ear.reasons.values())} {ear.reasons or ''}")
        return 0 if ear.loud >= wanted * 0.9 else 1
    finally:
        for voice in voices:
            await voice_engine.leave(voice)
        for bot in (speaker, listener):
            await bot.close()
        for task in tasks:
            task.cancel()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
