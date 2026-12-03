"""Laboratorio de voz: un Discord de mentira para comprobar que la música se oye de verdad.

No usa red ni tokens. Tiene tres piezas:

- ``FakeGateway``: la puerta de enlace principal (entrar y salir de un canal de voz).
- ``VoiceLab``: el servidor de voz (websocket v8, UDP y cifrado DAVE de extremo a extremo).
- ``Listener``: un oyente que descifra y decodifica cada paquete como haría un cliente
  de Discord. Si no puede abrirlo, para esa persona es silencio.

El código que se prueba es el real: discord.py, davey y los motores de música.
"""

from __future__ import annotations

import asyncio
import datetime
import itertools
import math
import struct
import time
from array import array
from dataclasses import dataclass, field
from typing import Any, Optional

import aiohttp
import davey
import discord
import nacl.secret
from aiohttp import web
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from discord.ext import commands

GUILD_ID = 9000
VOICE_ID = 9100
OTHER_VOICE_ID = 9101
TEXT_ID = 9200
BOT_ID = 4242
HUMAN_ID = 111

SILENCE = b"\xf8\xff\xfe"
FRAME_MS = 20
MODERN_DAVEY = hasattr(davey.DaveSession, "execute_transition")


# --------------------------------------------------------------------------- MLS


def _varint(n: int) -> bytes:
    if n < 0x40:
        return bytes([n])
    if n < 0x4000:
        return struct.pack(">H", 0x4000 | n)
    return struct.pack(">I", 0x80000000 | n)


def _vec(data: bytes) -> bytes:
    return _varint(len(data)) + data


class ExternalSender:
    """El remitente externo de MLS: lo que firma el servidor de voz de Discord."""

    def __init__(self, identity: bytes = b"\x00" * 8) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.pub = self.key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        self.identity = identity

    def package(self) -> bytes:
        return _vec(self.pub) + struct.pack(">H", 1) + _vec(self.identity)

    def _message(self, group_id: int, epoch: int, proposal: bytes) -> bytes:
        content = (
            _vec(struct.pack(">Q", group_id))
            + struct.pack(">Q", epoch)
            + b"\x02"
            + struct.pack(">I", 0)
            + _vec(b"")
            + b"\x02"
            + proposal
        )
        version, wire = struct.pack(">H", 1), struct.pack(">H", 1)
        signed = _vec(b"MLS 1.0 FramedContentTBS") + _vec(version + wire + content)
        signature = self.key.sign(signed, ec.ECDSA(hashes.SHA256()))
        return version + wire + content + _vec(signature)

    def add(self, group_id: int, epoch: int, key_package: bytes) -> bytes:
        return self._message(group_id, epoch, struct.pack(">H", 1) + key_package)

    def remove(self, group_id: int, epoch: int, leaf: int) -> bytes:
        return self._message(group_id, epoch, struct.pack(">HI", 3, leaf))


# ----------------------------------------------------------------------- oyentes


@dataclass
class Heard:
    """Un paquete tal y como le llegó a un oyente."""

    at: float
    seq: int
    timestamp: int
    ok: bool
    reason: str = ""
    rms: int = 0
    pcm: bytes = b""
    toc: int = -1
    size: int = 0
    silence: bool = False


class Listener:
    def __init__(self, lab: "VoiceLab", user_id: int, *, delay: float = 0.0) -> None:
        self.lab = lab
        self.user_id = user_id
        self.delay = delay  # lo que tardan en llegarle los avisos de cifrado
        self.session = davey.DaveSession(1, user_id, lab.channel_id)
        self.session.set_external_sender(lab.external.package())
        self.key_package = self.session.get_serialized_key_package()
        self.decoder = discord.opus.Decoder()
        self.heard: list[Heard] = []
        self.dave_on = True
        self.keep_pcm = False

    def restart(self) -> None:
        self.session.reinit(1, self.user_id, self.lab.channel_id)
        self.session.set_external_sender(self.lab.external.package())
        self.key_package = self.session.get_serialized_key_package()

    # avisos del servidor
    def process_proposals(self, optype: int, payload: bytes) -> Optional[bytes]:
        kind = davey.ProposalsOperationType.append if optype == 0 else davey.ProposalsOperationType.revoke
        result = self.session.process_proposals(kind, payload)
        if result is None:
            return None
        return result.commit + (result.welcome or b""), result.commit, result.welcome  # type: ignore[return-value]

    def process_commit(self, transition_id: int, commit: bytes) -> None:
        if self.session.process_commit(commit) is False:
            return
        if MODERN_DAVEY:
            self.session.prepare_transition(transition_id, 1)

    def process_welcome(self, transition_id: int, welcome: bytes) -> None:
        self.session.process_welcome(welcome)
        if MODERN_DAVEY:
            self.session.prepare_transition(transition_id, 1)

    def execute(self, transition_id: int) -> None:
        if MODERN_DAVEY and transition_id:
            try:
                self.session.execute_transition(transition_id)
            except Exception:
                pass

    # audio
    def receive(self, seq: int, timestamp: int, payload: bytes) -> None:
        now = time.perf_counter()
        if payload == SILENCE:
            self.heard.append(Heard(now, seq, timestamp, True, silence=True, size=len(payload)))
            return
        if not self.dave_on:
            plain, reason = payload, ""
        else:
            try:
                plain = bytes(self.session.decrypt(BOT_ID, davey.MediaType.audio, payload))
                reason = ""
            except Exception as exc:
                self.heard.append(Heard(now, seq, timestamp, False, reason=str(exc)[:120], size=len(payload)))
                return
            if plain == SILENCE:
                self.heard.append(Heard(now, seq, timestamp, True, silence=True, size=len(payload)))
                return
        try:
            pcm = self.decoder.decode(plain, fec=False)
        except Exception as exc:
            self.heard.append(Heard(now, seq, timestamp, False, reason=f"opus: {exc}"[:120], size=len(payload)))
            return
        self.heard.append(
            Heard(
                now,
                seq,
                timestamp,
                True,
                reason=reason,
                rms=_rms(pcm),
                pcm=pcm if self.keep_pcm else b"",
                toc=plain[0] >> 3 if plain else -1,
                size=len(plain),
            )
        )


def _rms(pcm: bytes) -> int:
    samples = array("h")
    samples.frombytes(pcm[: len(pcm) - len(pcm) % 2])
    if not samples:
        return 0
    step = samples[::4]
    return int(math.sqrt(sum(s * s for s in step) / len(step)))


@dataclass
class Report:
    """Resumen de lo que oyó una persona en un intervalo."""

    packets: int
    audible: int
    quiet: int
    broken: int
    audible_seconds: float
    longest_gap: float
    reasons: dict[str, int] = field(default_factory=dict)

    def __str__(self) -> str:
        why = f" · motivos {self.reasons}" if self.reasons else ""
        return (
            f"{self.packets} paquetes · audibles {self.audible} ({self.audible_seconds:.2f} s) · "
            f"silencio {self.quiet} · ilegibles {self.broken} · mayor hueco {self.longest_gap * 1000:.0f} ms{why}"
        )


def report(listener: Listener, since: float = 0.0, until: float = float("inf"), floor: int = 200) -> Report:
    items = [h for h in listener.heard if since <= h.at <= until]
    audible = [h for h in items if h.ok and not h.silence and h.rms >= floor]
    reasons: dict[str, int] = {}
    for h in items:
        if not h.ok:
            reasons[h.reason] = reasons.get(h.reason, 0) + 1
    gap = 0.0
    for before, after in zip(audible, audible[1:]):
        gap = max(gap, after.at - before.at - FRAME_MS / 1000)
    return Report(
        packets=len(items),
        audible=len(audible),
        quiet=sum(1 for h in items if h.ok and (h.silence or h.rms < floor)),
        broken=sum(1 for h in items if not h.ok),
        audible_seconds=len(audible) * FRAME_MS / 1000,
        longest_gap=max(0.0, gap),
        reasons=reasons,
    )


# --------------------------------------------------------------- servidor de voz


class _Udp(asyncio.DatagramProtocol):
    def __init__(self, lab: "VoiceLab") -> None:
        self.lab = lab

    def connection_made(self, transport) -> None:  # type: ignore[override]
        self.lab.udp = transport

    def datagram_received(self, data: bytes, addr) -> None:  # type: ignore[override]
        self.lab.on_udp(data, addr)


class VoiceLab:
    """Servidor de voz falso con un canal, un bot y los oyentes que hagan falta."""

    def __init__(self, *, dave: bool = True, winner: str = "human", channel_id: int = VOICE_ID) -> None:
        self.dave = dave
        self.winner = winner  # quién cierra el grupo cifrado: "human" o "bot"
        self.channel_id = channel_id
        self.external = ExternalSender()
        self.listeners: dict[int, Listener] = {}
        self.leaves: list[Optional[int]] = []
        self.epoch = 0
        self.bot_in_group = False
        self.bot_key_package: Optional[bytes] = None
        self.bot_ready: dict[int, asyncio.Event] = {}
        self.ws: Optional[web.WebSocketResponse] = None
        self.ws_seq = 0
        self.ws_count = 0
        self.udp: Any = None
        self.secret = bytes(range(32))
        self.box = nacl.secret.Aead(self.secret)
        self.ssrc = 5150
        self.speaking: list[int] = []
        self.client_ops: list[int] = []
        self.invalid_commits = 0
        self.transport_errors = 0
        self.udp_dead = False
        self.resumed = 0
        self._tid = itertools.count(1)
        self._runner: Optional[web.AppRunner] = None
        self._group_lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self.port = 0
        self.udp_port = 0

    # ---- arranque y parada
    async def start(self) -> "VoiceLab":
        app = web.Application()
        app.router.add_get("/", self._ws_handler)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        loop = asyncio.get_running_loop()
        transport, _ = await loop.create_datagram_endpoint(lambda: _Udp(self), local_addr=("127.0.0.1", 0))
        self.udp_port = transport.get_extra_info("sockname")[1]
        return self

    async def stop(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        if self.ws is not None and not self.ws.closed:
            await self.ws.close()
        if self.udp is not None:
            self.udp.close()
        if self._runner is not None:
            await self._runner.cleanup()

    def _spawn(self, coro) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # ---- websocket de voz
    async def _ws_handler(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.ws = ws
        self.ws_count += 1
        await ws.send_json({"op": 8, "d": {"heartbeat_interval": 13750, "v": 8}})
        async for msg in ws:
            if msg.type is aiohttp.WSMsgType.TEXT:
                await self._on_json(ws, msg.json())
            elif msg.type is aiohttp.WSMsgType.BINARY:
                await self._on_binary(ws, msg.data)
        return ws

    async def _on_json(self, ws: web.WebSocketResponse, msg: dict) -> None:
        op, data = msg["op"], msg["d"]
        self.client_ops.append(op)
        if op == 0:
            await ws.send_json({"op": 2, "d": {
                "ssrc": self.ssrc, "ip": "127.0.0.1", "port": self.udp_port,
                "modes": ["aead_aes256_gcm_rtpsize", "aead_xchacha20_poly1305_rtpsize"],
            }})
        elif op == 1:
            self.forget_bot()
            await ws.send_json({"op": 4, "d": {
                "mode": data["data"]["mode"], "secret_key": list(self.secret),
                "dave_protocol_version": 1 if self.dave else 0,
            }})
            if self.dave:
                await self.send_binary(25, self.external.package())
        elif op == 3:
            await ws.send_json({"op": 6, "d": {"t": data.get("t") if isinstance(data, dict) else data}})
        elif op == 5:
            self.speaking.append(data.get("speaking", 0))
        elif op == 7:
            self.resumed += 1
            await ws.send_json({"op": 9, "d": None})
        elif op == 23:
            self.bot_ready.setdefault(data["transition_id"], asyncio.Event()).set()
        elif op == 31:
            self.invalid_commits += 1

    async def _on_binary(self, ws: web.WebSocketResponse, data: bytes) -> None:
        op = data[0]
        self.client_ops.append(op)
        if op == 26:
            # discord.py manda el paquete tal cual; davey ya lo serializa sin envoltorio.
            self.bot_key_package = data[1:]
            self._spawn(self._bot_wants_in())
        elif op == 28:
            waiter = getattr(self, "_bot_commit", None)
            if waiter is not None and not waiter.done():
                waiter.set_result(data[1:])

    async def send_json(self, op: int, data: dict) -> None:
        if self.ws is None or self.ws.closed:
            return
        self.ws_seq += 1
        await self.ws.send_json({"op": op, "d": data, "seq": self.ws_seq})

    async def send_binary(self, op: int, payload: bytes) -> None:
        if self.ws is None or self.ws.closed:
            return
        self.ws_seq += 1
        await self.ws.send_bytes(struct.pack(">HB", self.ws_seq & 0xFFFF, op) + payload)

    def move_to(self, channel_id: int) -> None:
        """Todos pasan a otro canal: el grupo cifrado lleva el número del canal."""
        self.channel_id = channel_id
        self.bot_in_group = False
        self.bot_key_package = None
        for human in self.listeners.values():
            human.restart()
        self.leaves = list(self.listeners)[:1]
        self.epoch = 0

    async def drop_ws(self, code: int) -> None:
        """Corta el websocket de voz con ese código, como hace Discord."""
        if self.ws is not None and not self.ws.closed:
            await self.ws.close(code=code)

    # ---- grupo cifrado (DAVE)
    def forget_bot(self) -> None:
        """El bot salió (o empieza una sesión nueva): el servidor lo borra del grupo de los demás."""
        self.bot_in_group = False
        self.bot_key_package = None
        if BOT_ID not in self.leaves:
            return
        leaf = self.leaves.index(BOT_ID)
        self.leaves[leaf] = None
        while self.leaves and self.leaves[-1] is None:
            self.leaves.pop()
        humans = [self.listeners[m] for m in self.leaves if m is not None and m in self.listeners]
        if len(humans) <= 1:
            # Queda una sola persona: empieza un grupo nuevo, como hace Discord.
            for human in humans:
                human.restart()
            self.leaves = [human.user_id for human in humans]
            self.epoch = 0
            return
        proposal = _vec(self.external.remove(self.channel_id, self.epoch, leaf))
        commits = [made for made in (human.process_proposals(0, proposal) for human in humans) if made]
        self.epoch += 1
        tid = next(self._tid)
        for human in humans:
            human.process_commit(tid, commits[0][1])  # type: ignore[index]
            human.execute(tid)

    def _take_leaf(self, user_id: int) -> None:
        for index, member in enumerate(self.leaves):
            if member is None:
                self.leaves[index] = user_id
                return
        self.leaves.append(user_id)

    async def join(self, user_id: int, *, delay: float = 0.0) -> Listener:
        """Un oyente entra en el canal."""
        async with self._group_lock:
            listener = Listener(self, user_id, delay=delay)
            listener.dave_on = self.dave
            self.listeners[user_id] = listener
            if not self.dave:
                return listener
            members = [m for m in self.leaves if m is not None]
            if not members:
                # Solo en el canal: su grupo local queda en la época 0.
                self.leaves = [user_id]
                self.epoch = 0
                if self.bot_key_package is not None and self.ws is not None and not self.ws.closed:
                    await self._found_group(listener)
                return listener
            await self._commit_add(user_id, listener.key_package)
            return listener

    async def leave(self, user_id: int) -> None:
        async with self._group_lock:
            listener = self.listeners.pop(user_id, None)
            if listener is None or not self.dave or user_id not in self.leaves:
                return
            others = [m for m in self.leaves if m not in (None, user_id)]
            leaf = self.leaves.index(user_id)
            if not others:
                self.leaves, self.epoch = [], 0
                return
            if others == [BOT_ID]:
                await self._sole_member_reset()
                return
            proposal = _vec(self.external.remove(self.channel_id, self.epoch, leaf))
            self.leaves[leaf] = None
            while self.leaves and self.leaves[-1] is None:
                self.leaves.pop()
            await self._run_commit(proposal, welcome_for=None)

    async def _sole_member_reset(self) -> None:
        """Se fueron todos menos el bot: Discord le hace empezar un grupo nuevo."""
        self.leaves, self.epoch, self.bot_in_group = [], 0, False
        self.bot_key_package = None
        await self.send_json(24, {"protocol_version": 1, "epoch": 1})
        await self.send_json(21, {"transition_id": 0, "protocol_version": 1})

    async def _bot_wants_in(self) -> None:
        async with self._group_lock:
            members = [m for m in self.leaves if m is not None]
            if BOT_ID in members or self.bot_key_package is None:
                return
            if not members:
                return  # solo en el canal: nadie con quien cifrar todavía
            if len(members) == 1 and self.epoch == 0:
                await self._found_group(self.listeners[members[0]])
                return
            await self._commit_add(BOT_ID, self.bot_key_package)

    async def _found_group(self, human: Listener) -> None:
        """Primer grupo entre un humano y el bot. Gana quien diga ``winner``."""
        bot_kp = self.bot_key_package
        assert bot_kp is not None
        tid = next(self._tid)
        if self.winner == "bot":
            proposal = _vec(self.external.add(self.channel_id, 0, human.key_package))
            raw = await self._ask_bot_commit(proposal)
            commit, welcome = _split_commit_welcome(raw)
            self.leaves = [BOT_ID, human.user_id]
            human.process_welcome(tid, welcome)
            await self.send_binary(29, struct.pack(">H", tid) + commit)
        else:
            proposal = _vec(self.external.add(self.channel_id, 0, bot_kp))
            _, commit, welcome = human.process_proposals(0, proposal)  # type: ignore[misc]
            self.leaves = [human.user_id, BOT_ID]
            human.process_commit(tid, commit)
            await self.send_binary(30, struct.pack(">H", tid) + welcome)
        self.epoch = 1
        self.bot_in_group = True
        await self._finish_transition(tid)

    async def _commit_add(self, user_id: int, key_package: bytes) -> None:
        proposal = _vec(self.external.add(self.channel_id, self.epoch, key_package))
        await self._run_commit(proposal, welcome_for=user_id)
        self._take_leaf(user_id)
        if user_id == BOT_ID:
            self.bot_in_group = True

    async def _run_commit(self, proposal: bytes, *, welcome_for: Optional[int]) -> None:
        """Propuesta → commit del ganador → anuncio a todos → ejecución de la transición."""
        tid = next(self._tid)
        optype = 0  # «añadir propuesta»; que sea de entrada o de salida va dentro de ella
        humans = [
            self.listeners[m] for m in self.leaves
            if m is not None and m != BOT_ID and m in self.listeners and m != welcome_for
        ]
        bot_member = self.bot_in_group and welcome_for != BOT_ID
        commit: Optional[bytes] = None
        welcome: Optional[bytes] = None
        bot_commit: Optional[asyncio.Future] = None
        if bot_member:
            bot_commit = asyncio.get_running_loop().create_future()
            self._bot_commit = bot_commit
            await self.send_binary(27, bytes([optype]) + proposal)
        commits = []
        for human in humans:
            made = human.process_proposals(optype, proposal)
            if made is not None:
                commits.append((made[1], made[2]))  # type: ignore[index]
        if bot_commit is not None:
            raw = await asyncio.wait_for(bot_commit, 5)
            if self.winner == "bot" or not commits:
                commit, welcome = _split_commit_welcome(raw)
        if commit is None and commits:
            commit, welcome = commits[0]
        assert commit is not None, "nadie cerró el grupo"
        self.epoch += 1
        for human in humans:
            self._later(human.delay, human.process_commit, tid, commit)
        if welcome_for is not None and welcome_for != BOT_ID:
            newcomer = self.listeners[welcome_for]
            self._later(newcomer.delay, newcomer.process_welcome, tid, welcome)
        if welcome_for == BOT_ID:
            await self.send_binary(30, struct.pack(">H", tid) + (welcome or b""))
        elif bot_member:
            await self.send_binary(29, struct.pack(">H", tid) + commit)
        await self._finish_transition(tid)

    def _later(self, delay: float, func, *args) -> None:
        if delay <= 0:
            func(*args)
        else:
            asyncio.get_running_loop().call_later(delay, func, *args)

    async def _ask_bot_commit(self, proposal: bytes) -> bytes:
        self._bot_commit = asyncio.get_running_loop().create_future()
        await self.send_binary(27, b"\x00" + proposal)
        return await asyncio.wait_for(self._bot_commit, 5)

    async def _finish_transition(self, tid: int) -> None:
        ready = self.bot_ready.setdefault(tid, asyncio.Event())
        slowest = max([l.delay for l in self.listeners.values()] or [0.0])
        if slowest:
            await asyncio.sleep(slowest)
        try:
            await asyncio.wait_for(ready.wait(), 2)
        except asyncio.TimeoutError:
            pass
        await self.send_json(22, {"transition_id": tid})
        for listener in list(self.listeners.values()):
            self._later(listener.delay, listener.execute, tid)

    # ---- UDP
    def on_udp(self, data: bytes, addr) -> None:
        if len(data) == 74 and data[1] == 1:
            answer = bytearray(74)
            struct.pack_into(">HHI", answer, 0, 2, 70, self.ssrc)
            answer[8:8 + len(b"127.0.0.1")] = b"127.0.0.1"
            struct.pack_into(">H", answer, 72, addr[1])
            self.udp.sendto(bytes(answer), addr)
            return
        if self.udp_dead or len(data) < 16:
            return
        header, body, nonce4 = data[:12], data[12:-4], data[-4:]
        seq, timestamp = struct.unpack_from(">HI", header, 2)
        try:
            payload = self.box.decrypt(body, header, nonce4 + bytes(20))
        except Exception:
            self.transport_errors += 1
            return
        for listener in list(self.listeners.values()):
            listener.receive(seq, timestamp, payload)


def _split_commit_welcome(raw: bytes) -> tuple[bytes, bytes]:
    """discord.py manda commit y welcome pegados; se separan leyendo el mensaje MLS."""
    end = _mls_message_length(raw)
    return raw[:end], raw[end:]


def _read_vec(buf: bytes, pos: int) -> tuple[int, int]:
    first = buf[pos]
    kind = first >> 6
    if kind == 0:
        return first & 0x3F, pos + 1
    if kind == 1:
        return struct.unpack_from(">H", buf, pos)[0] & 0x3FFF, pos + 2
    return struct.unpack_from(">I", buf, pos)[0] & 0x3FFFFFFF, pos + 4


def _skip_vec(buf: bytes, pos: int) -> int:
    size, start = _read_vec(buf, pos)
    return start + size


def _mls_message_length(buf: bytes) -> int:
    """Longitud del commit público que va al principio de ``buf``."""
    pos = 4  # versión + formato
    pos = _skip_vec(buf, pos)  # group_id
    pos += 8  # época
    sender = buf[pos]
    pos += 1 + (4 if sender in (1, 2) else 0)
    pos = _skip_vec(buf, pos)  # authenticated_data
    content_type = buf[pos]
    pos += 1
    assert content_type == 3, f"no es un commit ({content_type})"
    pos = _skip_vec(buf, pos)  # propuestas
    has_path = buf[pos]
    pos += 1
    if has_path:
        pos = _skip_leaf_node(buf, pos)
        pos = _skip_vec(buf, pos)  # nodos del camino
    pos = _skip_vec(buf, pos)  # firma
    pos = _skip_vec(buf, pos)  # confirmation_tag
    if sender == 1:
        pos = _skip_vec(buf, pos)  # membership_tag
    return pos


def _skip_leaf_node(buf: bytes, pos: int) -> int:
    pos = _skip_vec(buf, pos)  # encryption_key
    pos = _skip_vec(buf, pos)  # signature_key
    pos += 2  # tipo de credencial
    pos = _skip_vec(buf, pos)  # identidad
    for _ in range(5):  # capacidades
        pos = _skip_vec(buf, pos)
    source = buf[pos]
    pos += 1
    if source == 1:
        pos += 16
    elif source == 3:
        pos = _skip_vec(buf, pos)
    pos = _skip_vec(buf, pos)  # extensiones
    return _skip_vec(buf, pos)  # firma


# -------------------------------------------------------- puerta de enlace y bot


class FakeGateway:
    """El websocket principal de Discord, solo lo que hace falta para la voz."""

    def __init__(self, bot: commands.Bot, lab: VoiceLab) -> None:
        self.bot = bot
        self.lab = lab
        self.latency = 0.05
        self.session = 0
        self.calls: list[Optional[int]] = []
        self.refuse = False
        self.current: Optional[int] = None

    async def voice_state(self, guild_id, channel_id, self_mute=False, self_deaf=False) -> None:
        self.calls.append(channel_id)
        if self.refuse and channel_id is not None:
            return
        asyncio.get_running_loop().call_later(0.01, self._deliver, guild_id, channel_id, self_mute, self_deaf)

    def _deliver(self, guild_id, channel_id, mute, deaf) -> None:
        state = self.bot._connection
        same = channel_id is not None and channel_id == self.current
        self.current = channel_id
        if channel_id is not None and not same:
            self.session += 1
        state.parse_voice_state_update(self.voice_payload(BOT_ID, channel_id, guild_id, mute, deaf))
        if channel_id is None:
            self.lab.forget_bot()
            return
        if same:
            return  # ya estaba en ese canal: Discord no reparte otro servidor de voz
        state.parse_voice_server_update(
            {"token": f"t{self.session}", "guild_id": str(guild_id), "endpoint": f"127.0.0.1:{self.lab.port}"}
        )

    def voice_payload(self, user_id, channel_id, guild_id=GUILD_ID, mute=False, deaf=False) -> dict:
        return {
            "guild_id": str(guild_id),
            "channel_id": str(channel_id) if channel_id is not None else None,
            "user_id": str(user_id),
            "session_id": f"s{self.session}",
            "deaf": False, "mute": False, "self_deaf": deaf, "self_mute": mute,
            "self_video": False, "suppress": False, "request_to_speak_timestamp": None,
        }

    def kick_bot(self) -> None:
        """Alguien desconecta al bot del canal a mano."""
        self.current = None
        self.bot._connection.parse_voice_state_update(self.voice_payload(BOT_ID, None))
        self.lab.forget_bot()

    def human_moves(self, user_id: int, channel_id: Optional[int]) -> None:
        self.bot._connection.parse_voice_state_update(self.voice_payload(user_id, channel_id))


class FakeRest:
    """Responde a lo que los bots piden por HTTP y lo apunta."""

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.edited: list[dict] = []
        self.other: list[tuple[str, str]] = []
        self._ids = itertools.count(700000)
        self.audit_entries: list[dict] = []

    async def request(self, route, *, files=None, form=None, **kwargs):
        method, path = route.method, route.path
        body = kwargs.get("json") or {}
        if not body and form:
            for part in form:
                if part.get("name") == "payload_json":
                    body = discord.utils._from_json(part["value"])
        if method == "POST" and path.endswith("/messages"):
            payload = message_payload(next(self._ids), route.channel_id or TEXT_ID, body)
            self.sent.append(body)
            return payload
        if method == "PATCH" and "/messages/" in path:
            self.edited.append(body)
            return message_payload(next(self._ids), route.channel_id or TEXT_ID, body)
        if method == "GET" and "/messages/" in path:
            return message_payload(int(route.url.rsplit("/", 1)[1]), route.channel_id or TEXT_ID, {})
        self.other.append((method, path))
        if path.endswith("/audit-logs"):
            found, self.audit_entries = self.audit_entries, []
            return {
                "audit_log_entries": found, "users": [], "integrations": [], "webhooks": [], "threads": [],
                "guild_scheduled_events": [], "auto_moderation_rules": [], "application_commands": [],
            }
        return {} if method == "GET" else None

    @property
    def texts(self) -> list[str]:
        out = []
        for body in self.sent + self.edited:
            out.append(str(body.get("content") or ""))
            for embed in body.get("embeds") or []:
                out.append(f"{embed.get('title') or ''} {embed.get('description') or ''}")
        return out


def disconnect_entry() -> dict:
    """Apunte del registro de auditoría: «alguien desconectó a alguien de la voz», ahora mismo."""
    return {
        "id": str(discord.utils.time_snowflake(discord.utils.utcnow())), "action_type": 27, "user_id": str(HUMAN_ID),
        "target_id": None, "options": {"count": "1"}, "changes": [], "reason": None,
    }


def message_payload(message_id: int, channel_id: int, body: dict) -> dict:
    return {
        "id": str(message_id), "channel_id": str(channel_id), "type": 0, "content": body.get("content") or "",
        "author": {"id": str(BOT_ID), "username": "bot", "discriminator": "0", "avatar": None, "bot": True},
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(), "edited_timestamp": None,
        "tts": False, "mention_everyone": False, "mentions": [], "mention_roles": [], "attachments": [],
        "embeds": body.get("embeds") or [], "pinned": False, "components": [], "flags": 0,
    }


def _user(user_id: int, name: str, bot: bool = False) -> dict:
    return {"id": str(user_id), "username": name, "discriminator": "0", "avatar": None, "bot": bot, "global_name": name}


def _member(user_id: int, name: str, bot: bool = False) -> dict:
    return {
        "user": _user(user_id, name, bot), "nick": None, "roles": [], "joined_at": "2024-01-01T00:00:00+00:00",
        "deaf": False, "mute": False, "flags": 0, "avatar": None, "premium_since": None, "pending": False,
    }


def _voice_channel(channel_id: int, name: str, bitrate: int = 64000) -> dict:
    return {
        "id": str(channel_id), "type": 2, "name": name, "position": 0, "parent_id": None, "bitrate": bitrate,
        "user_limit": 0, "rtc_region": None, "permission_overwrites": [], "nsfw": False, "rate_limit_per_user": 0,
    }


def guild_payload(bitrate: int = 64000, extra_humans: tuple[int, ...] = (222, 333)) -> dict:
    people = [_member(BOT_ID, "bot", True), _member(HUMAN_ID, "oyente")]
    people += [_member(uid, f"persona{uid}") for uid in extra_humans]
    return {
        "id": str(GUILD_ID), "name": "Servidor de pruebas", "icon": None, "splash": None, "discovery_splash": None,
        "owner_id": str(HUMAN_ID), "afk_channel_id": None, "afk_timeout": 300, "verification_level": 0,
        "default_message_notifications": 0, "explicit_content_filter": 0, "emojis": [], "features": [],
        "mfa_level": 0, "system_channel_id": None, "premium_tier": 0, "preferred_locale": "es-ES",
        "nsfw_level": 0, "member_count": len(people), "large": False, "joined_at": "2024-01-01T00:00:00+00:00",
        "stickers": [], "threads": [], "presences": [], "stage_instances": [], "guild_scheduled_events": [],
        "voice_states": [], "members": people,
        "roles": [{
            "id": str(GUILD_ID), "name": "@everyone", "permissions": str((1 << 53) - 1), "color": 0, "hoist": False,
            "position": 0, "managed": False, "mentionable": False, "flags": 0, "icon": None, "unicode_emoji": None,
            "colors": {"primary_color": 0, "secondary_color": None, "tertiary_color": None},
        }],
        "channels": [
            _voice_channel(VOICE_ID, "sala", bitrate),
            _voice_channel(OTHER_VOICE_ID, "otra sala", bitrate),
            {
                "id": str(TEXT_ID), "type": 0, "name": "texto", "position": 1, "parent_id": None, "topic": None,
                "permission_overwrites": [], "nsfw": False, "rate_limit_per_user": 0,
            },
        ],
    }


class LabBot(commands.Bot):
    """Un bot real de discord.py conectado al Discord de mentira."""

    def __init__(self, lab: VoiceLab, *, bitrate: int = 64000) -> None:
        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents, help_command=None)
        self.lab = lab
        self.rest = FakeRest()
        self._bitrate = bitrate
        self._lab_session: Optional[aiohttp.ClientSession] = None

    async def boot(self) -> "LabBot":
        await self._async_setup_hook()
        state = self._connection
        user = discord.ClientUser(state=state, data=_user(BOT_ID, "bot", True) | {"verified": True, "mfa_enabled": False})  # type: ignore[arg-type]
        state.user = user
        state._users[BOT_ID] = user  # type: ignore[assignment]
        self.ws = FakeGateway(self, self.lab)  # type: ignore[assignment]
        self._lab_session = aiohttp.ClientSession()

        async def ws_connect(url, *, compress=0):
            assert self._lab_session is not None
            return await self._lab_session.ws_connect(f"http://127.0.0.1:{self.lab.port}/?v=8", autoclose=False, max_msg_size=0)

        self.http.ws_connect = ws_connect  # type: ignore[method-assign]
        self.http.request = self.rest.request  # type: ignore[method-assign]
        state._add_guild_from_data(guild_payload(self._bitrate))
        self._ready.set()
        return self

    @property
    def gateway(self) -> FakeGateway:
        return self.ws  # type: ignore[return-value]

    @property
    def guild(self) -> discord.Guild:
        guild = self.get_guild(GUILD_ID)
        assert guild is not None
        return guild

    def voice_channel(self, channel_id: int = VOICE_ID) -> discord.VoiceChannel:
        channel = self.guild.get_channel(channel_id)
        assert isinstance(channel, discord.VoiceChannel)
        return channel

    async def human_joins(self, user_id: int = HUMAN_ID, *, delay: float = 0.0, channel_id: int = VOICE_ID) -> Listener:
        """Alguien entra en el canal: lo ve el bot y empieza a escuchar."""
        self.gateway.human_moves(user_id, channel_id)
        return await self.lab.join(user_id, delay=delay)

    async def human_leaves(self, user_id: int = HUMAN_ID) -> None:
        self.gateway.human_moves(user_id, None)
        await self.lab.leave(user_id)

    async def shutdown(self) -> None:
        for client in list(self.voice_clients):
            try:
                await asyncio.wait_for(client.disconnect(force=True), 3)
            except Exception:
                pass
        for name in list(self.cogs):
            try:
                await self.remove_cog(name)
            except Exception:
                pass
        if self._lab_session is not None:
            await self._lab_session.close()


class Tone(discord.AudioSource):
    """Un pitido continuo en PCM. ``seconds=None`` no se acaba nunca."""

    def __init__(self, hz: float = 440.0, seconds: Optional[float] = None, level: float = 0.3) -> None:
        samples = 960
        self.frames = None if seconds is None else int(seconds * 50)
        block = array("h")
        # 440 Hz no cuadra en 20 ms: se prepara un segundo entero y se recorta.
        for i in range(48000):
            value = int(32767 * level * math.sin(2 * math.pi * hz * i / 48000))
            block.append(value)
            block.append(value)
        self._block = block.tobytes()
        self._size = samples * 4
        self.sent = 0

    def read(self) -> bytes:
        if self.frames is not None and self.sent >= self.frames:
            return b""
        start = (self.sent % 50) * self._size
        self.sent += 1
        return self._block[start:start + self._size]

    def is_opus(self) -> bool:
        return False


async def wait_for(predicate, timeout: float = 5.0, step: float = 0.02) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        await asyncio.sleep(step)
    return bool(predicate())
