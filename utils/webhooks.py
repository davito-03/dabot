import asyncio
import discord
import os
import time
import logging
from typing import Optional

logger = logging.getLogger('Dabot.Webhooks')

# In-memory LRU/TTL cache for channel webhooks to avoid repetitive Discord API calls
# channel_id -> (webhook_instance, cached_at)
_CHANNEL_WEBHOOK_CACHE: dict[int, tuple[discord.Webhook, float]] = {}

# In-memory cache for guild personas: guild_id -> (custom_name, custom_avatar, cached_at)
_GUILD_PERSONA_CACHE: dict[int, tuple[Optional[str], Optional[str], float]] = {}


def invalidate_persona_cache(guild_id: int):
    """Call when persona is updated in dashboard or via command."""
    _GUILD_PERSONA_CACHE.pop(int(guild_id), None)


async def get_guild_persona(bot, guild_id: int) -> tuple[Optional[str], Optional[str]]:
    """Retrieve custom bot name and avatar for a premium guild (cached for 60s)."""
    now = time.time()
    cached = _GUILD_PERSONA_CACHE.get(int(guild_id))
    if cached and (now - cached[2]) < 60:
        return cached[0], cached[1]

    custom_name = None
    custom_avatar = None
    try:
        data = await bot.db.fetch(
            "SELECT custom_bot_name, custom_bot_avatar FROM premium_guilds WHERE guild_id = ?",
            int(guild_id)
        )
        if data:
            if isinstance(data, (tuple, list)):
                custom_name = data[0] if len(data) > 0 else None
                custom_avatar = data[1] if len(data) > 1 else None
            elif hasattr(data, "get"):
                custom_name = data.get("custom_bot_name")
                custom_avatar = data.get("custom_bot_avatar")
    except Exception as e:
        logger.debug("Error fetching persona for %s: %s", guild_id, e)

    _GUILD_PERSONA_CACHE[int(guild_id)] = (custom_name, custom_avatar, now)
    return custom_name, custom_avatar


async def send_webhook(bot, channel, content=None, *args, **kwargs) -> discord.Message:
    """
    Send a message via webhook with custom persona (if guild has Dabot Premium + custom persona).
    Gracefully and safely falls back to standard channel.send() when:
      - Channel has no guild (DM)
      - Guild is not Premium
      - Guild has no custom persona configured
      - Bot lacks manage_webhooks permission
      - Any webhook error occurs
    Supports all discord.abc.Messageable.send arguments (embed, embeds, file, files, view, etc.),
    properly handles discord.Thread targets, and returns the sent Message object.
    """
    guild = getattr(channel, "guild", None)
    if not guild:
        return await channel.send(content, *args, **kwargs)

    try:
        # 1. Check Premium
        if not await bot.db.is_guild_premium(guild, bot):
            try:
                me = guild.me
                if me and me.nick:
                    await me.edit(nick=None, reason="Dabot Premium persona disabled")
            except Exception:
                pass
            return await channel.send(content, *args, **kwargs)

        # 2. Check Persona
        custom_name, custom_avatar = await get_guild_persona(bot, guild.id)
        if not custom_name and not custom_avatar:
            return await channel.send(content, *args, **kwargs)

        # 3. Synchronize Bot Guild Nickname (non-blocking, best-effort)
        try:
            me = guild.me
            desired_nick = (custom_name or "").strip()[:32] or None
            if me and (me.nick or None) != desired_nick:
                await me.edit(nick=desired_nick, reason="Dabot Premium persona synchronization")
        except Exception:
            pass

        # 4. Resolve Target Channel (handle discord.Thread)
        target_channel = channel
        thread_arg = None
        if isinstance(channel, discord.Thread):
            target_channel = channel.parent
            thread_arg = channel

        if not target_channel or not hasattr(target_channel, "create_webhook"):
            return await channel.send(content, *args, **kwargs)

        # Check permissions
        perms = target_channel.permissions_for(guild.me)
        if not perms.manage_webhooks:
            return await channel.send(content, *args, **kwargs)

        # 5. Fetch or Create Webhook (with memory cache)
        webhook = None
        now = time.time()
        cached = _CHANNEL_WEBHOOK_CACHE.get(target_channel.id)
        if cached and (now - cached[1]) < 3600:
            webhook = cached[0]
        else:
            try:
                webhooks = await target_channel.webhooks()
                for wh in webhooks:
                    if wh.name == "Dabot Persona" and wh.user == bot.user:
                        webhook = wh
                        break
                if not webhook:
                    webhook = await target_channel.create_webhook(
                        name="Dabot Persona",
                        reason="Dabot Premium Persona Webhook"
                    )
                _CHANNEL_WEBHOOK_CACHE[target_channel.id] = (webhook, now)
            except Exception as e:
                logger.debug("Failed to acquire persona webhook for channel %s: %s", target_channel.id, e)
                return await channel.send(content, *args, **kwargs)

        # 6. Prepare Webhook payload
        username = (custom_name or bot.user.name).strip()[:80]
        avatar_url = custom_avatar or (bot.user.display_avatar.url if bot.user else None)

        send_kwargs = dict(kwargs)
        if content is not None:
            send_kwargs["content"] = content
        send_kwargs["username"] = username
        if thread_arg:
            send_kwargs["thread"] = thread_arg
        send_kwargs["wait"] = True

        if custom_avatar and os.path.exists(str(custom_avatar)):
            try:
                def _read_avatar():
                    with open(custom_avatar, "rb") as avatar_file:
                        return avatar_file.read()

                avatar_bytes = await asyncio.to_thread(_read_avatar)
                await webhook.edit(avatar=avatar_bytes)
            except Exception:
                pass
        elif avatar_url and str(avatar_url).startswith(("http://", "https://")):
            send_kwargs["avatar_url"] = avatar_url

        def _reset_fp():
            if "file" in kwargs and hasattr(kwargs["file"], "fp") and hasattr(kwargs["file"].fp, "seek"):
                try:
                    kwargs["file"].fp.seek(0)
                except Exception:
                    pass
            if "files" in kwargs and isinstance(kwargs["files"], (list, tuple)):
                for f in kwargs["files"]:
                    if hasattr(f, "fp") and hasattr(f.fp, "seek"):
                        try:
                            f.fp.seek(0)
                        except Exception:
                            pass

        try:
            return await webhook.send(*args, **send_kwargs)
        except (discord.NotFound, discord.HTTPException) as e:
            _CHANNEL_WEBHOOK_CACHE.pop(target_channel.id, None)
            logger.debug("Webhook send failed (%s), falling back to channel.send", e)
            _reset_fp()
            return await channel.send(content, *args, **kwargs)

    except Exception as e:
        logger.debug("Webhook send unexpected error: %s, falling back to channel.send", e)
        if "file" in kwargs and hasattr(kwargs["file"], "fp") and hasattr(kwargs["file"].fp, "seek"):
            try:
                kwargs["file"].fp.seek(0)
            except Exception:
                pass
        return await channel.send(content, *args, **kwargs)
