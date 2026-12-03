import discord
import os
import asyncio
import logging
import time
import traceback
from datetime import datetime, timezone, timedelta, time as dtime
from discord.ext import commands
from dotenv import load_dotenv
from utils.envcheck import require_runtime_env
from utils.database import Database
from utils.config import ConfigManager
from utils.i18n import I18n, DiscordTranslator
from utils.permissions import patch_permissions
from utils.helpers import DASHBOARD_URL, HTTP_TIMEOUT, tr, guild_lang
from utils.abuse import AbuseGuard
import aiohttp
from discord import app_commands

# Setup logging with 24-hour cycle and midnight rollover
if not os.path.exists('logs'):
    os.makedirs('logs')


class DailySessionFileHandler(logging.Handler):
    """Writes logs to logs/session_YYYY-MM-DD_HH-MM-SS.txt.
    - Starts at launch/restart time and writes until 00:00:00 midnight.
    - Rotates automatically at 00:00 midnight to a new file for the next 24-hour window.
    - If restarted in the middle of the day, ends the previous file and starts a new one
      from restart time until 00:00.
    """
    def __init__(self, log_dir='logs', encoding='utf-8'):
        super().__init__()
        self.log_dir = log_dir
        self.encoding = encoding
        os.makedirs(self.log_dir, exist_ok=True)
        self.stream = None
        self.current_filename = None
        self._rollover_at = 0
        self._open_new_file()

    def _next_midnight_timestamp(self, now):
        tomorrow = (now + timedelta(days=1)).date()
        next_midnight = datetime.combine(tomorrow, dtime.min)
        return next_midnight.timestamp()

    def _open_new_file(self):
        if self.stream:
            try:
                self.stream.flush()
                self.stream.close()
            except Exception:
                pass
        now = datetime.now()
        ts_str = now.strftime('%Y-%m-%d_%H-%M-%S')
        self.current_filename = os.path.join(self.log_dir, f"session_{ts_str}.txt")
        self.stream = open(self.current_filename, 'a', encoding=self.encoding)
        self._rollover_at = self._next_midnight_timestamp(now)

    def emit(self, record):
        try:
            if time.time() >= self._rollover_at:
                self._open_new_file()
            msg = self.format(record)
            self.stream.write(msg + '\n')
            self.stream.flush()
        except Exception:
            self.handleError(record)

    def close(self):
        if self.stream:
            try:
                self.stream.flush()
                self.stream.close()
            except Exception:
                pass
        super().close()


daily_log_handler = DailySessionFileHandler('logs', encoding='utf-8')

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    handlers=[
        daily_log_handler,
        logging.StreamHandler()
    ]
)
logger = logging.getLogger('Dabot')

# Load environment variables
load_dotenv()
require_runtime_env("bot")
TOKEN = os.getenv('DISCORD_TOKEN')
SUPER_OWNER_ID = int(os.environ['SUPER_OWNER_ID'])

# Apply Permission Patch
patch_permissions(SUPER_OWNER_ID)

# Bot Configuration — explicit intents (not Intents.all())
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.presences = True
intents.moderation = True
intents.voice_states = True
intents.invites = True
intents.webhooks = True
intents.auto_moderation_configuration = True
intents.auto_moderation_execution = True


class LocalizedContext(commands.Context):
    """Compatibility layer for older cogs that still call ``ctx.send`` directly."""
    async def send(self, content=None, *args, **kwargs):
        if getattr(self, "guild", None):
            content, kwargs = _localize_payload(self.bot, self.guild.id, content, kwargs)
        try:
            return await super().send(content, *args, **kwargs)
        except AttributeError as e:
            if "has no attribute 'resource'" in str(e) and getattr(self, "interaction", None):
                try:
                    if self.interaction.response.is_done():
                        return await self.interaction.followup.send(content, *args, **kwargs)
                except Exception:
                    pass
                if getattr(self, "channel", None):
                    channel_kwargs = {k: v for k, v in kwargs.items() if k not in ("ephemeral", "silent")}
                    return await self.channel.send(content, *args, **channel_kwargs)
            raise
        except (discord.NotFound, discord.HTTPException) as e:
            if getattr(self, "interaction", None) and getattr(self, "channel", None):
                try:
                    channel_kwargs = {k: v for k, v in kwargs.items() if k not in ("ephemeral", "silent")}
                    return await self.channel.send(content, *args, **channel_kwargs)
                except Exception:
                    pass
            raise


def _localize_payload(client, guild_id, content, kwargs):
    """Localize every plain-text/embed output path used by legacy cogs."""
    if not client or not getattr(client, "i18n", None) or not guild_id:
        return content, kwargs
    try:
        lang = guild_lang(client, guild_id)
        if isinstance(content, str):
            content = client.i18n.translate_text(content, lang)
        payload = dict(kwargs or {})
        embed_val = payload.get("embed")
        if embed_val is not None and embed_val is not discord.utils.MISSING:
            payload["embed"] = client.i18n.translate_embed(embed_val, lang)
        embeds_val = payload.get("embeds")
        if embeds_val and embeds_val is not discord.utils.MISSING:
            payload["embeds"] = [client.i18n.translate_embed(embed, lang) for embed in embeds_val if embed is not discord.utils.MISSING]
        view_val = payload.get("view")
        if view_val is not None and view_val is not discord.utils.MISSING:
            payload["view"] = client.i18n.translate_view(view_val, lang)
        return content, payload
    except Exception:
        return content, kwargs


def _without_empty_view(kwargs):
    """Al enviar, discord.py no admite ``view=None`` (al editar sí: quita los botones)."""
    return {k: v for k, v in kwargs.items() if k != "view" or v is not None}


def _install_interaction_localization():
    """Cover initial responses, followups and embeds in legacy cogs."""
    if not hasattr(discord.WebhookMessage, "resource"):
        setattr(discord.WebhookMessage, "resource", property(lambda self: None))

    original_response = discord.InteractionResponse.send_message
    if not getattr(original_response, "_dabot_localized", False):
        async def localized_send(response, content=None, *args, **kwargs):
            interaction = getattr(response, "_parent", None)
            client = getattr(interaction, "client", None)
            guild_id = getattr(interaction, "guild_id", None)
            content, kwargs = _localize_payload(client, guild_id, content, _without_empty_view(kwargs))
            try:
                if not response.is_done():
                    return await original_response(response, content, *args, **kwargs)
            except discord.InteractionResponded:
                pass
            except discord.HTTPException:
                if not response.is_done():
                    raise
            return await _followup_after_ack(interaction, content, args, kwargs)

        localized_send._dabot_localized = True
        discord.InteractionResponse.send_message = localized_send

    original_edit = discord.InteractionResponse.edit_message
    if not getattr(original_edit, "_dabot_localized", False):
        async def localized_edit(response, *args, **kwargs):
            interaction = getattr(response, "_parent", None)
            client = getattr(interaction, "client", None)
            guild_id = getattr(interaction, "guild_id", None)
            content = kwargs.pop("content", None) if "content" in kwargs else None
            content, localized = _localize_payload(client, guild_id, content, kwargs)
            if content is not None or "content" in kwargs:
                localized["content"] = content
            try:
                if not response.is_done():
                    return await original_edit(response, *args, **localized)
            except (discord.InteractionResponded, discord.HTTPException):
                if not response.is_done():
                    raise
            if interaction is None:
                raise RuntimeError("No interaction to edit")
            return await interaction.edit_original_response(**localized)

        localized_edit._dabot_localized = True
        discord.InteractionResponse.edit_message = localized_edit

    original_modal = discord.InteractionResponse.send_modal
    if not getattr(original_modal, "_dabot_localized", False):
        async def localized_modal(response, modal, *args, **kwargs):
            interaction = getattr(response, "_parent", None)
            client = getattr(interaction, "client", None)
            guild_id = getattr(interaction, "guild_id", None)
            if client and getattr(client, "i18n", None) and guild_id:
                try:
                    client.i18n.translate_modal(modal, guild_lang(client, guild_id))
                except Exception:
                    pass
            return await original_modal(response, modal, *args, **kwargs)

        localized_modal._dabot_localized = True
        discord.InteractionResponse.send_modal = localized_modal

    original_webhook = discord.Webhook.send
    if not getattr(original_webhook, "_dabot_localized", False):
        async def localized_webhook_send(webhook, content=discord.utils.MISSING, *args, **kwargs):
            kwargs = _without_empty_view(kwargs)
            webhook_type = getattr(webhook, "type", None)
            if webhook_type == discord.WebhookType.application:
                state = getattr(webhook, "_state", None)
                client = getattr(state, "_client", None)
                if client is None and state is not None and hasattr(state, "_get_client"):
                    client = state._get_client()
                guild_id = getattr(webhook, "guild_id", None)
                if content is not discord.utils.MISSING:
                    content, kwargs = _localize_payload(client, guild_id, content, kwargs)
                else:
                    _, kwargs = _localize_payload(client, guild_id, None, kwargs)
            return await original_webhook(webhook, content, *args, **kwargs)

        localized_webhook_send._dabot_localized = True
        discord.Webhook.send = localized_webhook_send

    original_messageable = discord.abc.Messageable.send
    if not getattr(original_messageable, "_dabot_localized", False):
        async def localized_messageable_send(messageable, content=None, *args, **kwargs):
            if content is discord.utils.MISSING:
                content = None
            state = getattr(messageable, "_state", None)
            client = getattr(state, "_client", None)
            if client is None and state is not None and hasattr(state, "_get_client"):
                client = state._get_client()
            guild_id = getattr(getattr(messageable, "guild", None), "id", None)
            if guild_id:
                if content is not None:
                    content, kwargs = _localize_payload(client, guild_id, content, kwargs)
                else:
                    _, kwargs = _localize_payload(client, guild_id, None, kwargs)
            return await original_messageable(messageable, content, *args, **kwargs)

        localized_messageable_send._dabot_localized = True
        discord.abc.Messageable.send = localized_messageable_send

    original_message_edit = discord.Message.edit
    if not getattr(original_message_edit, "_dabot_localized", False):
        async def localized_message_edit(message, *args, **kwargs):
            state = getattr(message, "_state", None)
            client = getattr(state, "_client", None)
            if client is None and state is not None and hasattr(state, "_get_client"):
                client = state._get_client()
            guild_id = getattr(getattr(message, "guild", None), "id", None)
            if guild_id:
                content = kwargs.pop("content", None) if "content" in kwargs else None
                content, localized = _localize_payload(client, guild_id, content, kwargs)
                if content is not None or "content" in kwargs:
                    localized["content"] = content
                kwargs = localized
            return await original_message_edit(message, *args, **kwargs)

        localized_message_edit._dabot_localized = True
        discord.Message.edit = localized_message_edit


async def _followup_after_ack(interaction, content, args, kwargs):
    """If a slash was already deferred, send_message must become a followup."""
    if interaction is None:
        raise RuntimeError("No interaction to follow up")
    delete_after = kwargs.pop("delete_after", None)
    try:
        msg = await interaction.followup.send(content, *args, **kwargs)
    except Exception:
        edit_kw = {}
        if content is not None:
            edit_kw["content"] = content
        for key in ("embed", "embeds", "view", "allowed_mentions"):
            if key in kwargs:
                edit_kw[key] = kwargs[key]
        msg = await interaction.edit_original_response(**edit_kw)
        delete_after = None
    if delete_after and msg is not None:
        async def _delete_later():
            await asyncio.sleep(float(delete_after))
            try:
                await msg.delete()
            except Exception:
                pass
        asyncio.create_task(_delete_later())
    return msg


def get_prefix(bot, message):
    if not message.guild:
        return '!'
    try:
        prefix = bot.config.get(message.guild.id, 'prefix')
        return prefix or '!'
    except Exception:
        return '!'

bot = commands.Bot(command_prefix=get_prefix, intents=intents, help_command=None, context_class=LocalizedContext)
_install_interaction_localization()

# Store Super Owner ID on bot instance
bot.super_owner_id = SUPER_OWNER_ID
bot.started_at = datetime.now(timezone.utc).isoformat()
bot._synced_commands = False
bot._sync_error = None
bot.command_uses = 0


@bot.listen("on_interaction")
async def slash_ack_watchdog(interaction: discord.Interaction):
    """Slash commands expire in 3s. If a command is still working, ACK it."""
    if interaction.type is not discord.InteractionType.application_command:
        return

    async def _defer_if_slow():
        try:
            await asyncio.sleep(1.15)
            if interaction.response.is_done():
                return
            await interaction.response.defer()
        except Exception:
            pass

    asyncio.create_task(_defer_if_slow(), name="slash-ack-watchdog")


def runtime_text(ctx, key, fallback, **kwargs):
    guild_id = getattr(getattr(ctx, "guild", None), "id", None)
    return tr(bot, guild_id, key, fallback, **kwargs)

# Database & Config instance
bot.db = Database()
bot.config = ConfigManager(bot)
bot.i18n = I18n(bot)
bot.i18n.load_languages()


@bot.command(hidden=True)
async def sync(ctx):
    if ctx.author.id != SUPER_OWNER_ID and not await bot.is_owner(ctx.author):
        await ctx.send("⛔ Solo el propietario puede sincronizar comandos.")
        return
    try:
        synced = await bot.tree.sync()
        await ctx.send(f"✅ Sincronizados {len(synced)} comandos globalmente.")
    except Exception as e:
        await ctx.send(f"❌ Error al sincronizar: {e}")


async def persist_runtime():
    """Shared SQLite heartbeat so the dashboard always knows if the bot is alive."""
    try:
        import math
        import json
        lat = getattr(bot, "latency", None)
        if isinstance(lat, (int, float)) and math.isfinite(lat) and lat >= 0:
            latency_ms = int(lat * 1000)
        else:
            latency_ms = 0
        now = datetime.now(timezone.utc).isoformat()
        username = str(bot.user) if bot.user else "Dabot"
        user_id = str(bot.user.id) if bot.user else "1413169797759238244"

        # 1. Ensure bot_fleet_runtime table exists
        await bot.db.execute("""
            CREATE TABLE IF NOT EXISTS bot_fleet_runtime (
                bot_id TEXT PRIMARY KEY,
                name TEXT,
                bot_type TEXT,
                latency_ms INTEGER DEFAULT 0,
                guild_count INTEGER DEFAULT 0,
                member_count INTEGER DEFAULT 0,
                guilds_json TEXT DEFAULT '[]',
                updated_at TEXT
            )
        """)

        # 2. Persist Dabot Main in bot_fleet_runtime
        main_g_data = [
            {
                "id": str(g.id),
                "name": g.name,
                "member_count": g.member_count or 0,
                "icon": g.icon.url if g.icon else None
            }
            for g in bot.guilds
        ]
        await bot.db.execute("""
            INSERT INTO bot_fleet_runtime (bot_id, name, bot_type, latency_ms, guild_count, member_count, guilds_json, updated_at)
            VALUES (?, 'Dabot 🦞', 'main', ?, ?, ?, ?, ?)
            ON CONFLICT(bot_id) DO UPDATE SET
                name = excluded.name,
                bot_type = excluded.bot_type,
                latency_ms = excluded.latency_ms,
                guild_count = excluded.guild_count,
                member_count = excluded.member_count,
                guilds_json = excluded.guilds_json,
                updated_at = excluded.updated_at
        """, (
            user_id,
            latency_ms,
            len(bot.guilds),
            sum((g.member_count or 0) for g in bot.guilds),
            json.dumps(main_g_data),
            now
        ))

        # 3. Aggregate unique deduplicated network totals
        fleet_rows = await bot.db.fetch_all("SELECT bot_id, name, bot_type, latency_ms, guild_count, member_count, guilds_json, updated_at FROM bot_fleet_runtime")


        unique_guilds = {}
        now_dt = datetime.now(timezone.utc)
        for r in fleet_rows:
            try:
                upd_dt = datetime.fromisoformat(r[7])
                if upd_dt.tzinfo is None:
                    upd_dt = upd_dt.replace(tzinfo=timezone.utc)
                if (now_dt - upd_dt).total_seconds() > 300:
                    continue
            except Exception:
                continue

            try:
                g_list = json.loads(r[6] or "[]")
                for g in g_list:
                    gid = str(g["id"])
                    mc = int(g.get("member_count") or 0)
                    if gid not in unique_guilds:
                        unique_guilds[gid] = {
                            "name": g.get("name"),
                            "member_count": mc,
                            "bots": [r[1]]
                        }
                    else:
                        unique_guilds[gid]["bots"].append(r[1])
                        if mc > unique_guilds[gid]["member_count"]:
                            unique_guilds[gid]["member_count"] = mc
            except Exception:
                pass

        total_guilds = len(unique_guilds) if unique_guilds else len(bot.guilds)
        total_users = sum(info["member_count"] for info in unique_guilds.values()) if unique_guilds else sum((g.member_count or 0) for g in bot.guilds)
        bot._network_guilds = total_guilds
        bot._network_users = total_users
        bot._network_unique_map = unique_guilds

        # 4. Save aggregated totals to bot_runtime
        await bot.db.execute(
            """INSERT INTO bot_runtime
               (id, latency_ms, guilds, users, commands, started_at, updated_at, version, user_id, username)
               VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 latency_ms = excluded.latency_ms,
                 guilds = excluded.guilds,
                 users = excluded.users,
                 commands = excluded.commands,
                 updated_at = excluded.updated_at,
                 version = excluded.version,
                 user_id = excluded.user_id,
                 username = excluded.username,
                 started_at = COALESCE(bot_runtime.started_at, excluded.started_at)""",
            latency_ms, total_guilds, total_users, getattr(bot, "command_uses", 0),
            getattr(bot, "started_at", now), now, "3.1.0", user_id, username
        )
        def _write_alive():
            with open('/tmp/bot_alive', 'w') as f:
                f.write(str(int(time.time())))

        try:
            await asyncio.to_thread(_write_alive)
        except Exception:
            pass
    except Exception as e:
        logger.warning(f"Heartbeat write failed: {e}")


async def _runtime_heartbeat_loop():
    """Independent of discord.ext.tasks so Discord HTTP rate-limits cannot stall it."""
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            await persist_runtime()
        except Exception as e:
            logger.warning("Heartbeat loop iteration failed: %s", e)
        await asyncio.sleep(15)


async def _presence_loop():
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            guilds = getattr(bot, "_network_guilds", len(bot.guilds))
            members = getattr(bot, "_network_users", sum(g.member_count or 0 for g in bot.guilds))
            options = [
                discord.Activity(type=discord.ActivityType.watching, name=f"{guilds} servidores 🦞"),
                discord.Activity(type=discord.ActivityType.playing, name="dabot.davito.es"),
                discord.Activity(type=discord.ActivityType.listening, name="/help · /start"),
                discord.Activity(type=discord.ActivityType.watching, name=f"{members:,} miembros"),
            ]
            idx = int(datetime.now().timestamp() // 45) % len(options)
            await bot.change_presence(status=discord.Status.online, activity=options[idx])
        except Exception:
            pass
        await asyncio.sleep(45)


def _ensure_background_loops():
    hb = getattr(bot, "_runtime_hb_task", None)
    if hb is None or hb.done():
        bot._runtime_hb_task = asyncio.create_task(_runtime_heartbeat_loop(), name="runtime-heartbeat")
    pr = getattr(bot, "_presence_task", None)
    if pr is None or pr.done():
        bot._presence_task = asyncio.create_task(_presence_loop(), name="presence-rotate")


@bot.event
async def on_ready():
    logger.info(f'Logged in as {bot.user} (ID: {bot.user.id})')
    logger.info('------')

    logger.info("Checking guild configurations...")
    for guild in bot.guilds:
        bot.config.load_config(guild.id)

    logger.info('Database and Configs initialized.')

    _ensure_background_loops()

    # Unregister removed slash commands (NSFW names) and publish new ones.
    if not bot._synced_commands:
        try:
            synced = await bot.tree.sync()
            bot._synced_commands = True
            bot._sync_error = None
            chat = [c for c in synced if getattr(getattr(c, "type", None), "value", 1) == 1]
            ctx_n = len(synced) - len(chat)
            logger.info(
                "Slash commands synced: %s (chat input=%s, context menus=%s)",
                len(synced), len(chat), ctx_n,
            )
            logger.info("Chat input names (%s): %s", len(chat), ", ".join(sorted(c.name for c in chat)))
        except discord.HTTPException as e:
            bot._sync_error = f"{e.status} {getattr(e, 'code', '')}: {getattr(e, 'text', e)}"
            logger.error("Failed to sync slash commands: %s", bot._sync_error)
        except Exception as e:
            bot._sync_error = str(e)
            logger.error(f"Failed to sync slash commands: {e}")

    await persist_runtime()
    logger.info('Runtime heartbeat and presence started.')


@bot.event
async def on_command(ctx):
    bot.command_uses = getattr(bot, "command_uses", 0) + 1


@bot.event
async def on_app_command_completion(interaction, command):
    bot.command_uses = getattr(bot, "command_uses", 0) + 1


async def _reply_command_error(ctx, msg, *, delete_after=None):
    try:
        await ctx.send(msg, delete_after=delete_after)
    except Exception:
        inter = getattr(ctx, "interaction", None)
        if inter is None:
            return
        try:
            if inter.response.is_done():
                await inter.followup.send(msg, ephemeral=True)
            else:
                await inter.response.send_message(msg, ephemeral=True)
        except Exception:
            pass


def _user_facing_command_error(ctx, error):
    """Return a reply for expected user errors, or None to log+generic."""
    if isinstance(error, commands.CommandNotFound):
        return False
    if isinstance(error, commands.CommandOnCooldown):
        return runtime_text(ctx, "common.cooldown_seconds", "⏳ Espera {seconds:.1f}s antes de volver a usar este comando.", seconds=error.retry_after), {"delete_after": 8}
    if isinstance(error, (commands.MissingPermissions, commands.MissingRole, commands.MissingAnyRole, commands.NotOwner)):
        return runtime_text(ctx, "common.missing_permissions", "⛔ No tienes permisos para usar este comando."), {}
    if isinstance(error, (commands.BotMissingPermissions, commands.BotMissingRole)):
        missing = ", ".join(getattr(error, "missing_permissions", None) or getattr(error, "missing_roles", None) or [])
        return runtime_text(ctx, "common.bot_missing_permissions", "⛔ Me faltan permisos: `{missing}`.", missing=missing or "required"), {}
    if isinstance(error, commands.MissingRequiredArgument):
        prefix = getattr(ctx, "prefix", "/") or "/"
        command = getattr(ctx, "command", None)
        signature = getattr(command, "signature", "") if command else ""
        name = getattr(command, "qualified_name", None) or getattr(command, "name", "")
        return runtime_text(ctx, "common.usage", "ℹ️ Uso: `{prefix}{command} {signature}`", prefix=prefix, command=name, signature=signature), {}
    if isinstance(error, commands.NSFWChannelRequired):
        return runtime_text(ctx, "common.nsfw_only", "🔞 Este comando solo se puede usar en canales NSFW."), {}
    if isinstance(error, commands.NoPrivateMessage):
        return runtime_text(ctx, "common.guild_only", "ℹ️ Este comando se usa dentro de un servidor."), {}
    if isinstance(error, commands.PrivateMessageOnly):
        return runtime_text(ctx, "common.dm_only", "ℹ️ Este comando solo se puede usar por MD."), {}
    if isinstance(error, commands.MaxConcurrencyReached):
        return runtime_text(ctx, "common.busy", "⏳ Ese comando ya se está usando. Espera un momento."), {}
    if isinstance(error, commands.DisabledCommand):
        return runtime_text(ctx, "common.disabled", "⛔ Ese comando está desactivado."), {}
    if isinstance(error, (
        commands.BadArgument, commands.BadUnionArgument, commands.BadLiteralArgument,
        commands.UserNotFound, commands.MemberNotFound, commands.ChannelNotFound,
        commands.RoleNotFound, commands.MessageNotFound, commands.EmojiNotFound,
        commands.GuildNotFound, commands.ThreadNotFound, commands.ConversionError,
        commands.BadBoolArgument, commands.RangeError, commands.ArgumentParsingError,
        commands.UnexpectedQuoteError, commands.InvalidEndOfQuotedStringError,
        commands.ExpectedClosingQuoteError, commands.TooManyArguments,
    )):
        return runtime_text(ctx, "common.bad_argument", "❌ Argumento no válido. Revisa el comando e inténtalo de nuevo."), {}
    if isinstance(error, commands.CheckFailure):
        return runtime_text(ctx, "common.missing_permissions", "⛔ No tienes permisos para usar este comando."), {}
    return None


ERROR_REPORT_GUILD_ID = 1413959468365905962
ERROR_REPORT_CHANNEL_ID = 1559622862044795042


def _diagnose_command_error(error: Exception, command_name: str) -> tuple[str, str, str]:
    """Provide structured (what_happened, why_failed, how_to_solve) for any command error."""
    err_str = str(error)

    if isinstance(error, (app_commands.CommandOnCooldown, commands.CommandOnCooldown)):
        retry_after = getattr(error, "retry_after", 0)
        return (
            "Comando en enfriamiento (Cooldown)",
            f"Has intentado ejecutar `{command_name}` antes de que finalice el tiempo de espera.",
            f"Por favor espera **{retry_after:.1f} segundos** antes de volver a utilizarlo."
        )

    if isinstance(error, (app_commands.MissingPermissions, commands.MissingPermissions)):
        missing = ", ".join(getattr(error, "missing_permissions", [])) or "Permisos requeridos"
        return (
            "Permisos de usuario insuficientes",
            f"Tu cuenta no dispone de los siguientes permisos en Discord para este comando: `{missing}`.",
            "Solicita a un administrador o moderador del servidor que te otorgue los permisos o roles necesarios."
        )

    if isinstance(error, (app_commands.BotMissingPermissions, commands.BotMissingPermissions)):
        missing = ", ".join(getattr(error, "missing_permissions", [])) or "Permisos requeridos"
        return (
            "Permisos insuficientes en Dabot",
            f"Dabot no tiene los permisos necesarios en este servidor o canal para completar la acción: `{missing}`.",
            "Un administrador debe ir a **Ajustes del Servidor > Roles**, subir el rol de Dabot y concederle los permisos correspondientes."
        )

    if isinstance(error, discord.Forbidden):
        return (
            "Acción bloqueada por Discord (Error 403 Forbidden)",
            "Dabot no tiene permisos en el canal o la jerarquía de roles de Discord impide la acción (el objetivo tiene un rol superior o igual al de Dabot).",
            "1. Ve a **Ajustes del Servidor > Roles**.\n2. Sube el rol de **Dabot** por encima de los miembros/roles a gestionar.\n3. Asegúrate de que el bot tenga permisos de Moderar Miembros / Administrador en el canal."
        )

    if isinstance(error, discord.NotFound):
        return (
            "Recurso no encontrado (Error 404 Not Found)",
            "El miembro, canal, mensaje, rol o recurso solicitado ya no existe en Discord o fue eliminado.",
            "Verifica la ID o mención indicada y asegúrate de que el objetivo siga estando en el servidor."
        )

    if isinstance(error, commands.MissingRequiredArgument):
        param_name = getattr(getattr(error, "param", None), "name", "argumento")
        return (
            "Faltan argumentos obligatorios",
            f"El comando requiere el parámetro obligatorio `{param_name}` para procesar tu solicitud.",
            f"Vuelve a escribir el comando e introduce todos los datos requeridos. Puedes usar `/help {command_name}` para ver la sintaxis."
        )

    if isinstance(error, (commands.BadArgument, commands.BadUnionArgument, app_commands.TransformerError)):
        return (
            "Argumento o formato no válido",
            "Uno de los parámetros introducidos no coincide con el tipo esperado (número, mención, canal o formato de texto).",
            "Revisa los valores introducidos y vuelve a enviar el comando con el formato adecuado."
        )

    if isinstance(error, (commands.NoPrivateMessage, app_commands.NoPrivateMessage)):
        return (
            "Comando exclusivo de servidores",
            "Este comando no se puede ejecutar a través de Mensajes Directos (MD).",
            "Ejecuta el comando en un canal de texto dentro de un servidor de Discord donde esté Dabot."
        )

    if isinstance(error, app_commands.CommandSignatureMismatch):
        return (
            "Comando desincronizado en la app de Discord",
            "La caché local de comandos de tu cliente de Discord no coincide con la versión actual del bot.",
            "Reinicia tu cliente de Discord (**Ctrl+R** en PC o cierra y vuelve a abrir la app móvil) para que se actualice la lista de comandos."
        )

    if isinstance(error, (commands.CheckFailure, app_commands.CheckFailure)):
        return (
            "Requisito de ejecución no superado",
            "No cumples con las condiciones requeridas para ejecutar este comando (ej: módulo desactivado en el dashboard, comando restringido a staff o nivel insuficiente).",
            "Verifica que el módulo esté activo en **dabot.davito.es** o consulta con los administradores del servidor."
        )

    if isinstance(error, discord.HTTPException):
        status = getattr(error, "status", None)
        if status == 429:
            return (
                "Límite de peticiones de Discord (Rate Limit)",
                "Discord está limitando temporalmente las solicitudes para este servidor.",
                "Espera unos segundos antes de volver a intentarlo."
            )
        if status == 400:
            return (
                "Petición rechazada por Discord (Bad Request 400)",
                f"Discord rechazó los parámetros enviados: {err_str[:150]}",
                "Comprueba la longitud de los textos, nombres de canales o caracteres especiales utilizados."
            )

    if isinstance(error, (asyncio.TimeoutError, aiohttp.ClientError)):
        return (
            "Tiempo de espera agotado en servicio externo",
            "Una API externa conectada (IA Gemini, Spotify, Last.fm o servicio web) tardó demasiado en responder.",
            "Espera unos momentos y vuelve a intentarlo. El sistema suele reanudarse automáticamente."
        )

    return (
        f"Excepción interna ({type(error).__name__})",
        f"Ocurrió un error inesperado durante la ejecución: `{err_str[:140] or 'Sin detalles adicionales'}`",
        "El error ha sido registrado y reportado de forma automática al equipo de desarrollo en el servidor central de pruebas para su revisión inmediata."
    )


def _build_user_error_embed(command_name: str, what: str, why: str, how: str) -> discord.Embed:
    """Creates a private/ephemeral embed guiding the user with diagnosis and solution."""
    embed = discord.Embed(
        title=f"⚠️ Incidencia en el comando: `/{command_name}`",
        description="Ocurrió un problema al procesar la solicitud.",
        color=discord.Color.from_str("#ef4444"),
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="📌 ¿Qué ha sucedido?", value=what, inline=False)
    embed.add_field(name="❓ ¿Por qué ha fallado?", value=why, inline=False)
    embed.add_field(name="💡 ¿Cómo solucionarlo?", value=how, inline=False)
    embed.set_footer(text="Dabot Error Shield • Soporte técnico notificado automáticamente")
    return embed


class CommandErrorActionView(discord.ui.View):
    """Interactive buttons attached to error messages for immediate user guidance."""
    def __init__(self, command_name: str, error: Exception, *, timeout: float = 120.0):
        super().__init__(timeout=timeout)
        self.command_name = command_name
        self.error = error

        # 1. Support server link
        self.add_item(discord.ui.Button(
            label="Servidor de Soporte",
            url="https://discord.gg/C7xP5eJ8h9",
            style=discord.ButtonStyle.link,
            emoji="💬"
        ))

        # 2. Permissions guide button if error is permission-related
        is_perm = isinstance(error, (
            app_commands.MissingPermissions, commands.MissingPermissions,
            app_commands.BotMissingPermissions, commands.BotMissingPermissions,
            discord.Forbidden
        )) or "permission" in str(error).lower() or "403" in str(error)

        if is_perm:
            perm_btn = discord.ui.Button(
                label="Guía de Permisos",
                style=discord.ButtonStyle.secondary,
                emoji="📖",
                custom_id=f"err_guide_{int(time.time() * 1000)}"
            )
            perm_btn.callback = self._permissions_guide_callback
            self.add_item(perm_btn)

    async def _permissions_guide_callback(self, interaction: discord.Interaction):
        guide_embed = discord.Embed(
            title="📖 Guía de Solución de Permisos y Jerarquía",
            description=(
                "Para que Dabot pueda ejecutar acciones como moderar miembros, gestionar canales o asignar roles:\n\n"
                "**1. Jerarquía de Roles de Discord:**\n"
                "• En *Ajustes del Servidor > Roles*, arrastra el rol de **Dabot** por encima de los roles de los miembros que debe gestionar.\n"
                "• Discord impide a cualquier bot o moderador modificar a usuarios con un rol igual o superior.\n\n"
                "**2. Permisos del Canal:**\n"
                "• Revisa que Dabot tenga permisos explícitos de *Ver Canal*, *Enviar Mensajes* y *Adjuntar Archivos* en la categoría o canal actual.\n\n"
                "**3. Reinvitar con Permisos Completos:**\n"
                "• Si faltan permisos de administrador, puedes usar `/util invitar` para renovar los accesos de la aplicación."
            ),
            color=discord.Color.blue()
        )
        guide_embed.set_footer(text="Dabot Asistente de Permisos")
        await interaction.response.send_message(embed=guide_embed, ephemeral=True)


def dispatch_command_error_report(command_name: str, guild, channel, author, error: Exception):
    """Sends a complete diagnostic embed to server 1413959468365905962, channel 1559622862044795042."""
    async def _send():
        try:
            target_guild = bot.get_guild(ERROR_REPORT_GUILD_ID)
            if not target_guild:
                try:
                    target_guild = await bot.fetch_guild(ERROR_REPORT_GUILD_ID)
                except Exception:
                    target_guild = None
            if not target_guild:
                return

            log_channel = target_guild.get_channel(ERROR_REPORT_CHANNEL_ID)
            if not log_channel:
                try:
                    log_channel = await bot.fetch_channel(ERROR_REPORT_CHANNEL_ID)
                except Exception:
                    log_channel = None
            if not log_channel or not hasattr(log_channel, "send"):
                return

            what, why, how = _diagnose_command_error(error, command_name)
            guild_str = f"{guild.name} (`{guild.id}`)" if guild else "Mensaje Directo (DM)"
            channel_str = f"#{getattr(channel, 'name', 'desconocido')} (`{getattr(channel, 'id', 0)}`)" if channel else "Canal desconocido"
            author_name = getattr(author, "name", None) or str(author)
            author_str = f"{author_name} (`{getattr(author, 'id', 0)}`)" if author else "Usuario desconocido"

            tb = "".join(traceback.format_exception(type(error), error, error.__traceback__))
            if len(tb) > 950:
                tb = tb[-950:]  # Keep the most relevant trailing traceback lines

            report_embed = discord.Embed(
                title="🚨 Error de Comando Registrado",
                color=discord.Color.brand_red(),
                timestamp=datetime.now(timezone.utc),
            )
            report_embed.add_field(name="🛠️ Comando", value=f"`/{command_name}`", inline=True)
            report_embed.add_field(name="🏠 Servidor", value=guild_str, inline=True)
            report_embed.add_field(name="💬 Canal", value=channel_str, inline=True)
            report_embed.add_field(name="👤 Usuario", value=author_str, inline=True)
            report_embed.add_field(name="⚠️ Tipo de Error", value=f"`{type(error).__name__}`", inline=True)
            report_embed.add_field(name="📌 Diagnóstico", value=f"**Suceso:** {what}\n**Causa:** {why}\n**Solución:** {how}", inline=False)

            err_msg = str(error) or "Sin mensaje de error"
            report_embed.add_field(name="📄 Mensaje de Excepción", value=f"```{err_msg[:950]}```", inline=False)
            if tb.strip():
                report_embed.add_field(name="📜 Traceback", value=f"```py\n{tb}\n```", inline=False)

            report_embed.set_footer(text="Dabot Central Error Logging System")
            await log_channel.send(embed=report_embed)
        except Exception as e:
            logger.debug(f"Failed to dispatch error report to central channel: {e}")

    asyncio.create_task(_send())


@bot.event
async def on_command_error(ctx, error):
    orig = getattr(error, "original", error)
    if isinstance(orig, commands.CommandNotFound):
        return

    name = getattr(ctx.command, "qualified_name", None) or getattr(ctx.command, "name", "desconocido")

    if isinstance(orig, (commands.CheckFailure, app_commands.CheckFailure)):
        if getattr(ctx, "_economy_disabled_replied", False):
            return
        what, why, how = _diagnose_command_error(orig, name)
        user_embed = _build_user_error_embed(name, what, why, how)
        try:
            await ctx.reply(embed=user_embed, delete_after=20, mention_author=False)
        except Exception:
            pass
        return

    if isinstance(orig, (commands.CommandOnCooldown, app_commands.CommandOnCooldown)):
        what, why, how = _diagnose_command_error(orig, name)
        user_embed = _build_user_error_embed(name, what, why, how)
        try:
            await ctx.reply(embed=user_embed, delete_after=15, mention_author=False)
        except Exception:
            pass
        return

    logger.error(f"Command error in {name}: {orig}", exc_info=orig)

    what, why, how = _diagnose_command_error(orig, name)
    user_embed = _build_user_error_embed(name, what, why, how)
    user_view = CommandErrorActionView(name, orig)

    # Respond privately/ephemerally as requested
    sent_dm = False
    try:
        if ctx.guild:
            await ctx.author.send(embed=user_embed, view=user_view)
            sent_dm = True
    except Exception:
        pass

    if not sent_dm:
        try:
            await ctx.reply(embed=user_embed, view=user_view, delete_after=25, mention_author=False)
        except Exception:
            try:
                await ctx.send(embed=user_embed, view=user_view, delete_after=25)
            except Exception:
                pass

    if not isinstance(orig, (commands.CommandOnCooldown, app_commands.CommandOnCooldown, commands.CheckFailure, app_commands.CheckFailure)):
        dispatch_command_error_report(name, ctx.guild, ctx.channel, ctx.author, orig)


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    """Slash commands must always reply or Discord shows 'esta aplicación no responde'."""
    orig = getattr(error, "original", error)
    name = getattr(interaction.command, "qualified_name", None) or getattr(interaction.command, "name", "desconocido")

    # Routine check failure or cooldowns: reply ephemerally if not done, and do not log/report as fatal errors
    if isinstance(orig, (app_commands.CheckFailure, commands.CheckFailure)):
        if not interaction.response.is_done():
            what, why, how = _diagnose_command_error(orig, name)
            user_embed = _build_user_error_embed(name, what, why, how)
            try:
                await interaction.response.send_message(embed=user_embed, ephemeral=True)
            except Exception:
                pass
        return

    if isinstance(orig, (app_commands.CommandOnCooldown, commands.CommandOnCooldown)):
        what, why, how = _diagnose_command_error(orig, name)
        user_embed = _build_user_error_embed(name, what, why, how)
        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=user_embed, ephemeral=True)
            else:
                await interaction.response.send_message(embed=user_embed, ephemeral=True)
        except Exception:
            pass
        return

    logger.error("Slash error in %s: %s", name, orig, exc_info=orig)

    what, why, how = _diagnose_command_error(orig, name)
    user_embed = _build_user_error_embed(name, what, why, how)
    user_view = CommandErrorActionView(name, orig)

    try:
        if interaction.response.is_done():
            await interaction.followup.send(embed=user_embed, view=user_view, ephemeral=True)
        else:
            await interaction.response.send_message(embed=user_embed, view=user_view, ephemeral=True)
    except Exception:
        try:
            await interaction.followup.send(embed=user_embed, view=user_view, ephemeral=True)
        except Exception:
            pass

    # Send detailed telemetry to central logging channel 1559622862044795042
    if not isinstance(orig, (app_commands.CommandOnCooldown, commands.CommandOnCooldown, app_commands.CheckFailure, commands.CheckFailure)):
        dispatch_command_error_report(name, interaction.guild, interaction.channel, interaction.user, orig)


@bot.event
async def on_guild_join(guild):
    logger.info(f"Joined new guild: {guild.name} ({guild.id})")
    try:
        banned = await bot.db.fetch(
            "SELECT guild_id FROM guild_blacklist WHERE guild_id = ?", guild.id
        )
        if banned:
            logger.warning("Leaving blacklisted guild %s (%s)", guild.name, guild.id)
            await guild.leave()
            return
    except Exception as e:
        logger.warning("Guild blacklist check failed: %s", e)
    bot.config.load_config(guild.id)

    has_admin = False
    try:
        if guild.me and getattr(guild.me, "guild_permissions", None):
            has_admin = guild.me.guild_permissions.administrator
    except Exception:
        has_admin = False

    is_hierarchy_low = False
    try:
        if guild.me and getattr(guild.me, "top_role", None):
            bot_pos = guild.me.top_role.position
            max_pos = max((r.position for r in guild.roles if not r.managed and not r.is_default()), default=0)
            if bot_pos < max_pos:
                is_hierarchy_low = True
    except Exception:
        is_hierarchy_low = False

    channel = guild.system_channel
    if not channel or not channel.permissions_for(guild.me).send_messages:
        channel = next((c for c in guild.text_channels if c.permissions_for(guild.me).send_messages), None)

    if channel:
        try:
            embed = discord.Embed(
                title="¡Dabot ya está en tu servidor! 🦞",
                description=(
                    "Soy **Dabot**, el bot de [davito.es](https://davito.es): moderación, niveles, economía, "
                    "tickets, IA y un panel web para configurarlo sin comandos raros."
                ),
                color=discord.Color.from_str("#00FF88") if (has_admin and not is_hierarchy_low) else discord.Color.gold()
            )
            if bot.user and bot.user.avatar:
                embed.set_thumbnail(url=bot.user.avatar.url)

            if not has_admin:
                embed.add_field(
                    name="⚠️ Acción Requerida: Asignar Rol de Administrador",
                    value=(
                        "Dabot actualmente **no tiene el permiso de Administrador** en este servidor.\n"
                        "Para que los módulos de moderación (`/mod ban`, `tempban`, `kick`), tickets, autoroles, "
                        "bienvenidas y protección anti-raid funcionen sin fallos:\n"
                        "👉 Ve a **Ajustes del Servidor ➔ Roles**, asigna a Dabot un rol con el permiso **Administrador** "
                        "y colócalo **arriba** en la lista de roles."
                    ),
                    inline=False
                )
            elif is_hierarchy_low:
                embed.add_field(
                    name="👑 Jerarquía de Roles: Coloca a Dabot en la Cima",
                    value=(
                        "El rol de Dabot está actualmente **por debajo de otros roles** de miembros.\n"
                        "Por limitaciones de seguridad de Discord, un bot no puede sancionar, expulsar ni cambiar el apodo a ningún usuario con un rol superior al suyo.\n"
                        "👉 Ve a **Ajustes del Servidor ➔ Roles** y arrastra el rol **@Dabot** hasta la parte superior de la lista (justo debajo del rol del Dueño)."
                    ),
                    inline=False
                )

            embed.add_field(
                name="1. Panel web",
                value=f"Entra en **[{DASHBOARD_URL.replace('https://', '')}]({DASHBOARD_URL})** con Discord y elige este servidor.",
                inline=False
            )
            embed.add_field(
                name="2. Asistente in-server",
                value="Un administrador puede usar `/start` o `/setup` y el panel **dabot.davito.es**.",
                inline=False
            )
            embed.add_field(
                name="3. Comandos",
                value="`/help` · `/util ping` · `/interact` · `/eco` · `/poll`\nMencióname para hablar con la IA.",
                inline=False
            )
            embed.set_footer(text="Davito · dabot.davito.es · Política de privacidad en /privacy")
            for attempt in (1, 2):
                try:
                    await channel.send(embed=embed)
                    break
                except (aiohttp.ServerDisconnectedError, aiohttp.ClientError, OSError) as net_err:
                    if attempt == 1:
                        await asyncio.sleep(1.0)
                        continue
                    logger.warning(f"Transient error sending welcome message to guild {guild.id}: {net_err}")
        except (discord.Forbidden, discord.HTTPException) as e:
            logger.warning(f"Could not send welcome message to guild {guild.id}: {e}")
        except Exception as e:
            logger.error(f"Error sending welcome message to guild {guild.id}: {e}")

    # Si el bot no tiene permisos de administrador o su rol ha quedado bajo en la jerarquía, avisar al dueño por MD
    if (not has_admin or is_hierarchy_low) and guild.owner_id:
        try:
            owner = guild.owner
            if not owner:
                try:
                    owner = await guild.fetch_member(guild.owner_id)
                except Exception:
                    owner = await bot.fetch_user(guild.owner_id)

            if owner:
                desc_lines = [
                    f"¡Hola! **Dabot** se acaba de unir a tu servidor **{guild.name}**.\n",
                    "⚠️ **Configuración inicial importante para un funcionamiento óptimo:**\n"
                ]
                if not has_admin:
                    desc_lines.append("❌ **Permisos:** Dabot no tiene permisos de Administrador. Asígnalo desde **Ajustes del Servidor ➔ Roles**.")
                if is_hierarchy_low:
                    desc_lines.append("👑 **Jerarquía de Roles:** El rol **@Dabot** ha quedado por debajo de otros roles de miembros. Discord impide a cualquier bot moderar, sancionar o asignar roles a usuarios con roles superiores al suyo. **Arrastra el rol de Dabot a lo más alto de la lista** (justo debajo del rol del Dueño).\n")
                desc_lines.append(f"🌐 También puedes configurar todos los módulos y ver el diagnóstico de seguridad en el [Panel Web]({DASHBOARD_URL}).")

                owner_embed = discord.Embed(
                    title="🦞 Dabot se ha unido a tu servidor — Ajustes de Jerarquía y Permisos",
                    description="\n".join(desc_lines),
                    color=discord.Color.gold()
                )
                if bot.user and bot.user.avatar:
                    owner_embed.set_thumbnail(url=bot.user.avatar.url)
                owner_embed.set_footer(text="Dabot · dabot.davito.es")
                await owner.send(embed=owner_embed)
                logger.info(f"Notified owner of {guild.name} ({guild.owner_id}) about admin and role hierarchy.")
        except Exception as e:
            logger.debug(f"Could not send admin/hierarchy request DM to owner of {guild.id}: {e}")
            logger.debug(f"Could not send admin request DM to owner of {guild.id}: {e}")

async def load_extensions():
    for filename in sorted(os.listdir('./cogs')):
        if not filename.endswith('.py'):
            continue
        try:
            await bot.load_extension(f'cogs.{filename[:-3]}')
            logger.info(f'Loaded extension: {filename}')
        except Exception as e:
            logger.error(f'Failed to load extension {filename}: {e}', exc_info=True)

async def main():
    if not TOKEN:
        logger.error("Error: DISCORD_TOKEN not found in .env")
        return

    async with bot:
        bot.session = aiohttp.ClientSession(timeout=HTTP_TIMEOUT)
        await bot.db.setup()
        bot.abuse = AbuseGuard(bot)
        await bot.abuse.setup()
        # Descriptions follow the Discord client language. Names stay English
        # (Spanish names like "configuración" fail Discord's charset rules).
        await bot.tree.set_translator(DiscordTranslator(bot.i18n))
        await load_extensions()
        try:
            await bot.start(TOKEN)
        finally:
            if not bot.session.closed:
                await bot.session.close() # Ensure session is closed
                logger.info("Shared ClientSession closed.")
            await bot.db.close()
            logger.info("Database connection closed.")

if __name__ == '__main__':
    # --- CRASH LOOP PROTECTION ---
    import json as _json
    _restart_state_file = 'restart_state.json'
    _MAX_RESTARTS = 3
    _RESTART_WINDOW = 60  # seconds

    def _check_restart_loop():
        """Returns True if safe to restart, False if in a crash loop."""
        import time
        now = time.time()
        state = {'restarts': [], 'last_check': now}
        if os.path.exists(_restart_state_file):
            try:
                with open(_restart_state_file, 'r') as f:
                    state = _json.load(f)
            except Exception:
                pass
        # Filter restarts within the window
        recent = [t for t in state.get('restarts', []) if now - t < _RESTART_WINDOW]
        if len(recent) >= _MAX_RESTARTS:
            return False
        recent.append(now)
        with open(_restart_state_file, 'w') as f:
            _json.dump({'restarts': recent, 'last_check': now}, f)
        return True

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user.")
    except Exception as e:
        logger.critical(f"🔥 FATAL ERROR: {e}")
        
        # --- CRASH RECOVERY SYSTEM ---
        from utils.ai_repair import RepairEngine
        # We can pass None for bot since restore_backup doesn't need it
        engine = RepairEngine(None)
        state = engine.check_repair_state()
        
        if state and state.get('status') == 'pending_restart':
            logger.warning("🔄 Crash detected after repair! Initiating ROLLBACK...")
            
            backup_ids = state.get('backup_ids', [])
            success = True
            for bid in reversed(backup_ids):
                ok, msg = engine.restore_backup(bid)
                if ok:
                    logger.info(f"✅ Restored backup {bid}")
                else:
                    logger.error(f"❌ Failed to restore {bid}: {msg}")
                    success = False
            
            if success:
                logger.info("✨ Rollback complete. Restarting bot to stable state...")
                engine.mark_repair_faulty()
                
                # Check for crash loop before restarting
                if _check_restart_loop():
                    import sys
                    os.execv(sys.executable, [sys.executable] + sys.argv)
                else:
                    logger.critical("💀 Crash loop detected! Too many restarts in a short period. Halting.")
            else:
                 logger.critical("💀 Rollback failed. Manual intervention required.")
        else:
             # Standard crash, just log it
             logger.critical("💀 Bot crashed (No repair in progress).")
             raise e
