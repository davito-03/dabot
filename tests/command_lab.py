"""Ejecuta todos los comandos de Dabot contra un Discord de mentira y apunta qué hace cada uno.

Usa el main.py de verdad y las clases de discord.py: los parámetros que Discord no admite fallan igual
que en producción. Sin red. Lo lanza tests/test_every_command.py; a mano, desde la raíz del código:

    DATABASE_PATH=/tmp/x.db python tests/command_lab.py salida.json [filtro]
"""
# ruff: noqa
import asyncio, itertools, json, os, random, re, sys, time, traceback

OUT, LAB_DIR = sys.argv[1], os.path.dirname(os.path.abspath(__file__))
FILTER = sys.argv[2] if len(sys.argv) > 2 else ""
os.environ["SUPER_OWNER_ID"] = "111"
sys.path.insert(0, os.getcwd())
sys.path.insert(0, LAB_DIR)

import logging, socket
logging.disable(logging.CRITICAL)
_lookup = socket.getaddrinfo
def _no_network(host, *a, **k):
    if host in ("127.0.0.1", "localhost", None):
        return _lookup(host, *a, **k)
    raise socket.gaierror("sin red en el laboratorio")
socket.getaddrinfo = _no_network
socket.gethostbyname = lambda h: (_ for _ in ()).throw(socket.gaierror("sin red en el laboratorio"))
import discord
from discord import app_commands
from discord.ext import commands, tasks
from discord.webhook import async_ as wh

# Las tareas de fondo no pintan nada aquí.
tasks.Loop.start = lambda self, *a, **k: None
discord.Client.wait_until_ready = lambda self: asyncio.sleep(0)
for name in ("_exit", "execv", "execl", "execve", "system"):
    setattr(os, name, lambda *a, **k: (_ for _ in ()).throw(RuntimeError("prohibido en el arnés")))

import main
import voice_lab as vl

logging.disable(logging.CRITICAL)
bot = main.bot
BOT, HUMAN, OTHER = vl.BOT_ID, vl.HUMAN_ID, 222
GUILD, TEXT, VOICE = vl.GUILD_ID, vl.TEXT_ID, vl.VOICE_ID
ROLE_A, ROLE_B, ROLE_BOT = 9501, 9502, 9503
ALL = str((1 << 53) - 1)
ids = itertools.count(10_000_000)
sent = []          # lo que el bot manda durante el comando actual
now_iso = lambda: discord.utils.utcnow().isoformat()


def role(rid, name, pos, perms="0"):
    return {"id": str(rid), "name": name, "permissions": perms, "color": 0, "hoist": False, "position": pos, "managed": False,
            "mentionable": True, "flags": 0, "icon": None, "unicode_emoji": None,
            "colors": {"primary_color": 0, "secondary_color": None, "tertiary_color": None}}


def channel(cid, kind, name, parent=None):
    base = {"id": str(cid), "type": kind, "name": name, "position": 1, "parent_id": parent, "topic": None, "guild_id": str(GUILD),
            "permission_overwrites": [], "nsfw": False, "rate_limit_per_user": 0}
    if kind == 2:
        base |= {"bitrate": 64000, "user_limit": 0, "rtc_region": None}
    return base


def member_payload(uid):
    data = vl._member(uid, f"persona{uid}")
    data["roles"] = [str(ROLE_A)] if uid == OTHER else []
    data["permissions"] = ALL
    return data


def msg_payload(body, mid=None, cid=TEXT, author=None):
    data = vl.message_payload(mid or next(ids), cid, body)
    data["components"] = body.get("components") or []
    if author:
        data["author"] = author
    return data


class Rest(vl.FakeRest):
    async def request(self, route, *, files=None, form=None, **kw):
        m, path = route.method, route.path
        body = kw.get("json") or {}
        if not body and form:
            for part in form:
                if part.get("name") == "payload_json":
                    body = discord.utils._from_json(part["value"])
        url = route.url.split("/api/v10", 1)[-1].split("?")[0]
        sent.append((f"{m} {path}", body if isinstance(body, (dict, list)) else {}))
        if m == "POST" and path.endswith("/messages"):
            return msg_payload(body, cid=int(route.channel_id or TEXT))
        if m == "PATCH" and "/messages/" in path:
            return msg_payload(body, mid=int(url.rsplit("/", 1)[1]), cid=int(route.channel_id or TEXT))
        if m == "GET" and re.search(r"/messages/\d+$", url):
            return msg_payload({"content": "mensaje"}, mid=int(url.rsplit("/", 1)[1]))
        if m == "GET" and path.endswith("/messages"):
            return [msg_payload({"content": f"mensaje {i}"}, author=vl._user(OTHER, "persona222")) for i in range(5)]
        if m == "POST" and path.endswith("/channels") and "guilds" in path:
            return channel(next(ids), body.get("type", 0), body.get("name", "canal"))
        if path == "/channels/{channel_id}" and m in ("PATCH", "DELETE", "GET"):
            return channel(int(route.channel_id or TEXT), 0, body.get("name", "texto"))
        if m == "POST" and path.endswith("/roles"):
            return role(next(ids), body.get("name", "rol"), 1)
        if m == "PATCH" and "/roles/" in path:
            return role(ROLE_A, body.get("name", "rol A"), 1)
        if m == "PATCH" and path.endswith("/roles"):
            return []
        if m == "POST" and path.endswith("/threads"):
            return channel(next(ids), 11, body.get("name", "hilo"), str(TEXT)) | {
                "owner_id": str(BOT), "message_count": 0, "member_count": 1,
                "thread_metadata": {"archived": False, "auto_archive_duration": 1440, "archive_timestamp": now_iso(), "locked": False}}
        if m == "POST" and path.endswith("/invites"):
            return {"code": "abc", "guild": {"id": str(GUILD), "name": "x", "features": [], "icon": None, "splash": None, "verification_level": 0, "vanity_url_code": None, "description": None, "banner": None, "nsfw_level": 0},
                    "channel": {"id": str(TEXT), "name": "texto", "type": 0}, "uses": 0, "max_uses": 0, "max_age": 0, "temporary": False, "created_at": now_iso(), "type": 0}
        if m == "GET" and path.endswith("/invites"):
            return []
        if m == "GET" and path == "/users/{user_id}":
            return vl._user(int(url.rsplit("/", 1)[1]), "persona")
        if m == "GET" and path == "/guilds/{guild_id}/members/{member_id}":
            return member_payload(int(url.rsplit("/", 1)[1]))
        if path == "/guilds/{guild_id}/members/{user_id}" or path == "/guilds/{guild_id}/members/{member_id}":
            return member_payload(OTHER) if m == "PATCH" else None
        if m == "POST" and path == "/users/@me/channels":
            return {"id": "9900", "type": 1, "recipients": [vl._user(OTHER, "persona222")], "last_message_id": None}
        if m == "GET" and path.endswith("/bans"):
            return [{"user": vl._user(777, "baneado"), "reason": "x"}]
        if m == "GET" and "/bans/" in path:
            return {"user": vl._user(777, "baneado"), "reason": "x"}
        if m == "POST" and path.endswith("/webhooks"):
            return {"id": str(next(ids)), "type": 1, "token": "tok", "name": "w", "channel_id": str(TEXT), "guild_id": str(GUILD), "avatar": None, "application_id": None}
        if m == "GET" and (path.endswith("/webhooks") or path.endswith("/emojis") or path.endswith("/stickers") or path.endswith("/auto-moderation/rules") or path.endswith("/integrations") or path.endswith("/scheduled-events")):
            return []
        if m == "POST" and path.endswith("/auto-moderation/rules"):
            return body | {"id": str(next(ids)), "guild_id": str(GUILD), "creator_id": str(BOT), "enabled": True, "exempt_roles": [], "exempt_channels": [], "trigger_metadata": body.get("trigger_metadata") or {}}
        if path.endswith("/audit-logs"):
            return {"audit_log_entries": [], "users": [], "integrations": [], "webhooks": [], "threads": [], "guild_scheduled_events": [], "auto_moderation_rules": [], "application_commands": []}
        if "application" in path and path.endswith("/commands"):
            return []
        return {} if m == "GET" else None


async def adapter_request(self, route, session, *, payload=None, multipart=None, proxy=None, proxy_auth=None, files=None, reason=None, auth_token=None, params=None):
    body = payload or {}
    if multipart:
        for part in multipart:
            if part.get("name") == "payload_json":
                body = discord.utils._from_json(part["value"])
    sent.append((f"{route.method} {route.path}", body))
    if route.path.endswith("/callback"):
        kind = body.get("type")
        res = {"interaction": {"id": str(next(ids)), "type": 2, "response_message_id": str(next(ids)), "response_message_loading": kind == 5, "response_message_ephemeral": False}}
        if kind in (4, 5, 7):
            mid = int(res["interaction"]["response_message_id"])
            res["resource"] = {"type": kind, "message": msg_payload(body.get("data") or {}, mid=mid)}
        return res
    if route.method == "DELETE":
        return None
    return msg_payload(body)


wh.AsyncWebhookAdapter.request = adapter_request
errors = []


def note(where, exc):
    exc = getattr(exc, "original", exc)
    tb = traceback.extract_tb(exc.__traceback__)
    mine = [f for f in tb if "/site-packages/" not in f.filename and "/lib/python" not in f.filename and "command_lab" not in f.filename and "voice_lab" not in f.filename]
    at = f"{os.path.relpath(mine[-1].filename)}:{mine[-1].name}" if mine else ""
    errors.append({"where": where, "type": type(exc).__name__, "msg": str(exc)[:300], "at": at,
                   "line": mine[-1].lineno if mine else 0})


async def view_error(self, interaction, error, item):
    note("botón", error)

async def modal_error(self, interaction, error):
    note("formulario", error)

discord.ui.View.on_error = view_error
discord.ui.Modal.on_error = modal_error
if hasattr(discord.ui, "LayoutView"):
    discord.ui.LayoutView.on_error = view_error


def interaction_payload(kind, data, message=None, user=HUMAN):
    out = {"id": str(next(ids)), "application_id": str(BOT), "type": kind, "data": data, "guild_id": str(GUILD), "channel_id": str(TEXT),
           "channel": channel(TEXT, 0, "texto"), "member": member_payload(user), "token": f"tok{next(ids)}", "version": 1,
           "locale": "es-ES", "guild_locale": "es-ES", "app_permissions": ALL, "entitlements": [], "authorizing_integration_owners": {"0": str(GUILD)},
           "context": 0, "attachment_size_limit": 10485760, "guild": {"id": str(GUILD), "features": [], "locale": "es-ES"}}
    if message:
        out["message"] = message
    return out


STRINGS = {"duracion": "1h", "duración": "1h", "tiempo": "0:30", "time": "10m", "duration": "10m", "url": "https://example.com/a.png", "enlace": "https://example.com",
           "link": "https://example.com", "color": "#ff0000", "emoji": "🦞", "apuesta": "100", "cantidad": "100", "amount": "100", "bet": "100", "fecha": "2026-12-24",
           "hora": "12:00", "idioma": "es", "lang": "en", "dominio": "example.com", "domain": "example.com", "mensaje_id": "123456789012345678", "message_id": "123456789012345678",
           "id": "1", "codigo": "ABC123", "code": "ABC123", "ip": "1.1.1.1", "hex": "ff0000", "prefijo": "!", "prefix": "!", "expresion": "2+2", "expression": "2+2",
           "zona": "Europe/Madrid", "tag": "PNZ", "sigla": "PNZ", "siglas": "PNZ", "nombre": "Los Pinzas", "user_id": "222", "usuario_id": "222"}


def value_for(p):
    t = p.type
    if p.choices:
        return p.choices[0].value
    if t is discord.AppCommandOptionType.string:
        return STRINGS.get(p.name, "prueba")
    if t is discord.AppCommandOptionType.integer:
        low = int(p.min_value) if p.min_value is not None else None
        high = int(p.max_value) if p.max_value is not None else None
        v = 100 if any(k in p.name for k in ("cant", "amount", "apuesta", "bet", "precio", "price")) else 2
        if low is not None: v = max(v, low)
        if high is not None: v = min(v, high)
        return v
    if t is discord.AppCommandOptionType.number:
        return max(2.0, float(p.min_value or 0))
    if t is discord.AppCommandOptionType.boolean:
        return True
    if t in (discord.AppCommandOptionType.user, discord.AppCommandOptionType.mentionable):
        return str(OTHER)
    if t is discord.AppCommandOptionType.role:
        return str(ROLE_A)
    if t is discord.AppCommandOptionType.channel:
        kinds = [c.value for c in (p.channel_types or [])]
        if kinds and 0 not in kinds:
            return str(9600) if 4 in kinds else str(VOICE)
        return str(TEXT)
    return None


RESOLVED = {
    "users": {str(OTHER): vl._user(OTHER, "persona222")}, "members": {str(OTHER): {k: v for k, v in member_payload(OTHER).items() if k != "user"}},
    "roles": {str(ROLE_A): role(ROLE_A, "rol A", 2)},
    "channels": {str(TEXT): channel(TEXT, 0, "texto") | {"permissions": ALL}, str(VOICE): channel(VOICE, 2, "sala") | {"permissions": ALL}, "9600": channel(9600, 4, "categoría") | {"permissions": ALL}},
}


SUGGESTED = {}


async def suggest(cmd):
    """Valores que el propio comando propone al escribir."""
    for p in cmd.parameters:
        if not p.autocomplete:
            continue
        payload = slash_payload(cmd, False) or slash_payload(cmd, True)
        if not payload:
            continue
        payload["type"] = 4
        inter = discord.Interaction(data=payload, state=bot._connection)
        ns = app_commands.Namespace(inter, {}, [])
        ns.__dict__[p.name] = ""
        inter._cs_namespace = ns; inter._cs_command = cmd
        try:
            await asyncio.wait_for(cmd._invoke_autocomplete(inter, p.name, ns), 3)
        except BaseException:
            pass
        got, _, _ = take()
        for a, b in got:
            if isinstance(b, dict) and b.get("type") == 8:
                ch = (b.get("data") or {}).get("choices") or []
                if ch:
                    SUGGESTED[(cmd.qualified_name, p.name)] = ch[0]["value"]


def refill():
    """Dinero, libertad y sin esperas: que cada comando empiece en buenas condiciones."""
    import sqlite3
    con = sqlite3.connect(os.environ["DATABASE_PATH"], timeout=20)
    cols = [r[1] for r in con.execute("pragma table_info(economy)") if r[1].startswith("last_")]
    con.execute("UPDATE economy SET wallet = 5000000, bank = 5000000, jailed_until = 0" + "".join(f", {c} = 0" for c in cols) + " WHERE guild_id = ?", (str(GUILD),))
    con.commit(); con.close()
    for cog in bot.cogs.values():
        eco = getattr(cog, "eco", None) or getattr(bot, "economy_db", None)
        cache = getattr(eco, "cooldown_cache", None)
        if cache is not None:
            cache._cache.clear()


def slash_payload(cmd, optional):
    path = cmd.qualified_name.split()
    opts = []
    for p in cmd.parameters:
        if not p.required and not optional:
            continue
        v = SUGGESTED.get((cmd.qualified_name, p.name), value_for(p))
        if v is None:
            if p.required:
                return None
            continue
        opts.append({"name": p.name, "type": p.type.value, "value": v})
    for i, name in enumerate(reversed(path[1:])):
        opts = [{"name": name, "type": 1 if i == 0 else 2, "options": opts}]
    return interaction_payload(2, {"id": "1", "name": path[0], "type": 1, "options": opts, "resolved": RESOLVED})


VOLATILE = [(re.compile(r"<t:\d+(:\w)?>"), "<t>"), (re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(:\d\d)?(\.\d+)?(\+\d\d:\d\d|Z)?"), "<fecha>"),
            (re.compile(r"\b\d{8,}\b"), "<id>"), (re.compile(r"\b[0-9a-f]{16,}\b"), "<hex>"), (re.compile(r"\d+(\.\d+)? ?ms\b"), "<ms>"), (re.compile(r"\b\d\d?:\d\d(:\d\d)?\b"), "<hora>")]


def clean(x):
    if isinstance(x, str):
        for rx, rep in VOLATILE:
            x = rx.sub(rep, x)
        return x
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items() if k not in ("nonce", "timestamp", "attachments", "allowed_mentions")}
    if isinstance(x, list):
        return [clean(v) for v in x]
    return x


def find_components(body):
    out = []
    def walk(c):
        if isinstance(c, dict):
            if c.get("type") in (2, 3, 5, 6, 7, 8) and c.get("custom_id") and not c.get("disabled"):
                out.append(c)
            for k in ("components", "accessory", "component"):
                v = c.get(k)
                for x in (v if isinstance(v, list) else [v] if v else []):
                    walk(x)
    data = body.get("data", body) if isinstance(body, dict) else {}
    for c in (data or {}).get("components") or []:
        walk(c)
    return out


def waiting(t):
    # La caducidad de los botones no es trabajo pendiente.
    return "__timeout_task_impl" in getattr(t.get_coro(), "__qualname__", "") or "slash-ack" in t.get_name()


async def settle(limit):
    """Espera a que terminen las tareas que el comando haya dejado lanzadas."""
    end = time.monotonic() + limit
    while time.monotonic() < end:
        busy = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and t not in base_tasks and not t.done() and not waiting(t)]
        if not busy:
            return
        await asyncio.sleep(0.01)
    for t in [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and t not in base_tasks and not t.done() and not waiting(t)]:
        stack = t.get_stack(limit=1)
        hung.append(getattr(t.get_coro(), "__qualname__", str(t.get_coro())) + (f"@{os.path.basename(stack[0].f_code.co_filename)}" if stack else ""))
        t.cancel()
    await asyncio.sleep(0)


hung = []
base_tasks = set()


def take():
    got = list(sent); sent.clear()
    err = list(errors); errors.clear()
    h = sorted(set(hung)); hung.clear()
    return got, err, h


async def guarded(coro, where, limit=8.0):
    try:
        await asyncio.wait_for(coro, limit)
    except asyncio.TimeoutError:
        hung.append(where + ":timeout")
    except (Exception, SystemExit) as exc:
        note(where, exc)


async def press(component, message_body, depth):
    """Pulsa un botón o elige la primera opción de un menú."""
    data = {"custom_id": component["custom_id"], "component_type": component["type"]}
    if component["type"] == 3:
        data["values"] = [o["value"] for o in (component.get("options") or [])[:max(1, component.get("min_values") or 1)]]
        if not data["values"]:
            return None
    elif component["type"] in (5, 6, 7, 8):
        v = {5: str(OTHER), 6: str(ROLE_A), 7: str(OTHER), 8: str(TEXT)}[component["type"]]
        data |= {"values": [v], "resolved": RESOLVED}
    payload = interaction_payload(3, data, message=message_body)
    inter = discord.Interaction(data=payload, state=bot._connection)
    try:
        bot._connection._view_store.dispatch_view(component["type"], component["custom_id"], inter)
        bot.dispatch("interaction", inter)
    except Exception as exc:
        note("botón", exc)
    await settle(2.5)
    got, err, h = take()
    return record(got, err, h) | {"raw": got}


async def submit(modal):
    """Rellena un formulario y lo envía."""
    comps = []
    for row in modal.get("components") or []:
        inner = row.get("components") or ([row["component"]] if row.get("component") else [])
        kids = []
        for c in inner:
            if c.get("type") == 4:
                txt = "10" if (c.get("max_length") or 99) < 30 else "texto de prueba largo 10"
                if c.get("min_length") and len(txt) < c["min_length"]:
                    txt = (txt * 40)[: c["min_length"]]
                kids.append({"type": 4, "custom_id": c["custom_id"], "value": txt, "id": c.get("id", 1)})
            elif c.get("type") == 3:
                kids.append({"type": 3, "custom_id": c["custom_id"], "values": [c["options"][0]["value"]], "id": c.get("id", 1)})
        if row.get("component"):
            comps.append({"type": 18, "component": kids[0], "id": row.get("id", 1)} if kids else row)
        else:
            comps.append({"type": 1, "components": kids, "id": row.get("id", 1)})
    payload = interaction_payload(5, {"custom_id": modal["custom_id"], "components": comps}, message=msg_payload({}))
    inter = discord.Interaction(data=payload, state=bot._connection)
    try:
        bot._connection._view_store.dispatch_modal(modal["custom_id"], inter, comps, {})
    except Exception as exc:
        note("formulario", exc)
    await settle(2.5)
    got, err, h = take()
    return record(got, err, h) | {"raw": got}


def record(got, err, h):
    return {"sent": [[a, clean(b)] for a, b in got], "errors": err, "hung": h}


def modals_in(got):
    return [b["data"] for a, b in got if isinstance(b, dict) and b.get("type") == 9 and isinstance(b.get("data"), dict)]


async def explore(got, depth=0, budget=None):
    """Pulsa lo que haya salido en las respuestas (una vez cada cosa, con un tope)."""
    out = []
    for m in modals_in(got):
        r = await submit(m)
        raw = r.pop("raw")
        out.append({"form": clean(m.get("title")), **r, "next": await explore(raw, depth + 1, budget) if depth < 1 else []})
    seen = set()
    for a, b in got:
        if not isinstance(b, dict):
            continue
        for c in find_components(b)[:14]:
            key = c["custom_id"]
            if key in seen or budget[0] <= 0:
                continue
            seen.add(key); budget[0] -= 1
            data = b.get("data", b)
            # El mensaje al que pertenece: hay que encontrar con qué id guardó discord.py la vista.
            mid = next((m for m, items in bot._connection._view_store._views.items() if m and (c["type"], key) in items), None)
            body = msg_payload(data or {}, mid=mid)
            random.seed(1)
            r = await press(c, body, depth)
            if r is None:
                continue
            raw = r.pop("raw")
            label = c.get("label") or (c.get("emoji") or {}).get("name") or c.get("placeholder") or f"tipo{c['type']}"
            out.append({"press": clean(str(label)), **r, "next": await explore(raw, depth + 1, budget) if depth < 1 else []})
    return out


OPEN = []


def check_open(name):
    """¿Dejó el comando una escritura a medias en la conexión del bot?"""
    conn = bot.db._conn
    if conn is not None and conn.in_transaction:
        OPEN.append(name)
        print("ABIERTA tras", name, flush=True)
        return True
    return False


async def run_slash(cmd, optional):
    if check_open(f"antes de /{cmd.qualified_name}"):
        await bot.db._conn.rollback()
    refill()
    if not optional:
        await suggest(cmd)
    payload = slash_payload(cmd, optional)
    if payload is None:
        return None
    random.seed(1)
    inter = discord.Interaction(data=payload, state=bot._connection)

    async def on_error(interaction, error):
        note("comando", error)
        try:
            await real_tree_error(interaction, error)
        except Exception as exc:
            note("avisador de errores", exc)

    bot.tree.on_error = on_error
    await guarded(bot.tree._call(inter), "comando")
    await settle(1.5)
    got, err, h = take()
    rec = record(got, err, h)
    rec["more"] = await explore(got, 0, [18])
    take()
    return rec


def prefix_args(cmd):
    words = []
    for name, p in cmd.clean_params.items():
        ann = p.annotation
        if not p.required:
            continue
        text = str(ann)
        if ann in (discord.Member, discord.User) or "Member" in text or "User" in text: words.append(f"<@{OTHER}>")
        elif ann is discord.Role or "Role" in text: words.append(f"<@&{ROLE_A}>")
        elif "VoiceChannel" in text: words.append(str(VOICE))
        elif "Channel" in text: words.append(f"<#{TEXT}>")
        elif ann is int or "int" in text: words.append("100" if any(k in name for k in ("cant", "amount", "apuesta", "bet", "precio")) else "2")
        elif ann is float: words.append("2")
        elif ann is bool: words.append("true")
        else: words.append(STRINGS.get(name, "prueba"))
    return " ".join(words)


async def run_prefix(cmd):
    if check_open(f"antes de !{cmd.qualified_name}"):
        await bot.db._conn.rollback()
    refill()
    random.seed(1)
    author = vl._user(HUMAN, "oyente")
    data = msg_payload({"content": f"!{cmd.qualified_name} {prefix_args(cmd)}".strip()}, author=author)
    data["guild_id"] = str(GUILD)
    data["member"] = {k: v for k, v in member_payload(HUMAN).items() if k != "user"}
    data["mentions"] = [vl._user(OTHER, "persona222") | {"member": {k: v for k, v in member_payload(OTHER).items() if k != "user"}}]
    message = discord.Message(state=bot._connection, channel=bot.get_channel(TEXT), data=data)

    async def go():
        ctx = await bot.get_context(message)
        if ctx.command is None:
            raise RuntimeError("no encuentra el comando")
        try:
            if await bot.can_run(ctx, call_once=True):
                await ctx.command.invoke(ctx)
        except commands.CommandError as exc:
            note("comando", exc)
            await ctx.command.dispatch_error(ctx, exc) if ctx.command.has_error_handler() else None

    await guarded(go(), "comando")
    await settle(1.5)
    got, err, h = take()
    rec = record(got, err, h)
    rec["more"] = await explore(got, 0, [10])
    take()
    return rec


RENAMED = {}  # los nombres nuevos se traducen al viejo en el comparador


async def go():
    global real_tree_error
    results = {"slash": {}, "slash_opt": {}, "prefix": {}, "context": {}, "autocomplete": {}}
    await bot._async_setup_hook()
    state = bot._connection
    user = discord.ClientUser(state=state, data=vl._user(BOT, "bot", True) | {"verified": True, "mfa_enabled": False})
    state.user = user; state._users[BOT] = user
    bot._application = None
    lab = vl.VoiceLab()
    bot.ws = vl.FakeGateway(bot, lab)
    rest = Rest(); bot.rest = rest
    bot.http.request = rest.request
    bot.http.token = "x"
    guild = vl.guild_payload()
    guild["roles"] += [role(ROLE_A, "rol A", 2), role(ROLE_B, "rol B", 3), role(ROLE_BOT, "bot", 9, ALL)]
    guild["channels"] += [channel(9600, 4, "categoría"), channel(9601, 0, "registros"), channel(9602, 15, "foro")]
    for m in guild["members"]:
        if m["user"]["id"] == str(BOT): m["roles"] = [str(ROLE_BOT)]
        if m["user"]["id"] == str(OTHER): m["roles"] = [str(ROLE_A)]
    state._add_guild_from_data(guild)
    import aiohttp
    bot.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2))
    await bot.db.setup()
    try:
        bot.abuse = main.AbuseGuard(bot); await bot.abuse.setup()
    except Exception as exc:
        print("abuse:", exc)
    await bot.tree.set_translator(main.DiscordTranslator(bot.i18n))
    await main.load_extensions()
    bot._ready.set()
    real_tree_error = bot.tree.on_error
    # dinero para poder jugar
    import sqlite3
    con = sqlite3.connect(os.environ["DATABASE_PATH"], timeout=20)
    for uid in (HUMAN, OTHER, 333):
        con.execute("INSERT OR REPLACE INTO economy (guild_id, user_id, wallet, bank, week_id, created_at) VALUES (?,?,?,?,?,?)", (str(GUILD), str(uid), 5_000_000, 5_000_000, "2026-W49", 1))
    con.commit(); con.close()
    await asyncio.sleep(0.3)
    real_dispatch = bot.dispatch
    def dispatch(event, *a, **k):
        if event in ("command_error",):
            note("comando", a[1]); return
        if event in ("app_command_completion", "command", "command_completion"):
            return
        return real_dispatch(event, *a, **k)
    bot.dispatch = dispatch
    async def no_close():
        sent.append(("bot.close()", {}))
    bot.close = no_close
    base_tasks.update(asyncio.all_tasks())
    slash = sorted((c for c in bot.tree.walk_commands() if isinstance(c, app_commands.Command)), key=lambda c: RENAME(c.qualified_name))
    t0 = time.time()
    for c in slash:
        if FILTER and not re.search(FILTER, RENAME(c.qualified_name)): continue
        r = await run_slash(c, False)
        results["slash"][c.qualified_name] = r
        if any(not p.required for p in c.parameters):
            results["slash_opt"][c.qualified_name] = await run_slash(c, True)
        for p in c.parameters:
            if p.autocomplete:
                payload = slash_payload(c, True)
                if payload:
                    payload["type"] = 4
                    def mark(opts):
                        for o in opts or []:
                            if o["name"] == p.name and "value" in o: o["focused"] = True; o["value"] = "a"
                            mark(o.get("options"))
                    mark(payload["data"]["options"])
                    inter = discord.Interaction(data=payload, state=state)
                    # _call se traga los fallos del autocompletado: se llama por dentro.
                    async def auto():
                        cmd, options = bot.tree._get_app_command_options(payload["data"])
                        ns = app_commands.Namespace(inter, {}, options)
                        inter._cs_namespace = ns; inter._cs_command = cmd
                        await cmd._invoke_autocomplete(inter, p.name, ns)
                    await guarded(auto(), "autocompletar")
                    got, err, h = take()
                    results["autocomplete"][f"{c.qualified_name}.{p.name}"] = record(got, err, h)
    results["again"] = {}
    for c in slash:
        if c.qualified_name.split()[0] in ("eco", "banda", "casino", "tienda", "trading", "cartas", "mineria", "propiedad", "trabajo", "oferta", "subasta", "mercado", "crimen", "asalto", "policia", "mascotas", "misiones", "titulos", "lottery", "loteria", "roles", "roleshop"):
            if FILTER and not re.search(FILTER, RENAME(c.qualified_name)): continue
            results["again"][c.qualified_name] = await run_slash(c, True)
    print("barra", len(slash), round(time.time() - t0), "s", flush=True)
    for kind, tname in ((discord.AppCommandType.user, 2), (discord.AppCommandType.message, 3)):
        for c in sorted(bot.tree.get_commands(type=kind), key=lambda c: c.name):
            if FILTER and not re.search(FILTER, c.name): continue
            mid = str(next(ids))
            res = dict(RESOLVED) | {"messages": {mid: msg_payload({"content": "hola mundo"}, mid=int(mid), author=vl._user(OTHER, "persona222"))}}
            payload = interaction_payload(2, {"id": "1", "name": c.name, "type": tname, "target_id": str(OTHER) if tname == 2 else mid, "resolved": res})
            inter = discord.Interaction(data=payload, state=state)
            await guarded(bot.tree._call(inter), "comando"); await settle(1.5)
            got, err, h = take()
            rec = record(got, err, h); rec["more"] = await explore(got, 0, [12]); take()
            results["context"][c.name] = rec
    t0 = time.time()
    pref = sorted({c.qualified_name: c for c in bot.walk_commands()}.values(), key=lambda c: c.qualified_name)
    for c in pref:
        if FILTER and not re.search(FILTER, c.qualified_name): continue
        if isinstance(c, commands.Group) and not c.invoke_without_command and False: continue
        results["prefix"][c.qualified_name] = await run_prefix(c)
    print("prefijo", len(pref), round(time.time() - t0), "s", flush=True)
    json.dump(results, open(OUT, "w"), ensure_ascii=False, indent=1, default=str)
    os.sync()


def RENAME(name):
    for new, old in (("security ", ""), ("roles autoroles", "autoroles"), ("roles tienda", "roleshop"), ("game battle", "minigame battle"), ("game hangman", "minigame hangman"),
                     ("game wordle", "minigame wordle"), ("game duelo", "duelo"), ("misiones galeria", "galeria"), ("misiones vitrina", "logros")):
        if name.startswith(new):
            return old + name[len(new):]
    return name


import signal
def die(*a):
    sys.stdout.flush(); os.kill(os.getpid(), signal.SIGKILL)

try:
    asyncio.run(go())
except BaseException:
    traceback.print_exc()
sys.stdout.flush()
os.kill(os.getpid(), signal.SIGKILL)
