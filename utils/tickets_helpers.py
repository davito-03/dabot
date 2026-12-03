"""Pure configuration, category normalization, permissions, and panel payload helpers for Tickets."""

from __future__ import annotations

import re

import discord

from utils.helpers import DASHBOARD_URL

TICKET_CATEGORIES = [
    {"id": "support", "label": "Soporte", "emoji": "📩", "description": "Ayuda general", "category": "Tickets · Soporte"},
    {"id": "report", "label": "Reporte", "emoji": "🚨", "description": "Reportar a un usuario", "category": "Tickets · Reportes"},
    {"id": "idea", "label": "Sugerencia", "emoji": "💡", "description": "Proponer una idea", "category": "Tickets · Sugerencias"},
    {"id": "other", "label": "Otro", "emoji": "💬", "description": "Cualquier otra consulta", "category": "Tickets · General"},
]


def slug_ticket_id(name: str) -> str:
    """Normalize a ticket category label into a URL/ID slug."""
    raw = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:40]
    return raw or "cat"


def _parse_select_emoji(raw: str | None):
    text = (raw or "").strip()
    if not text:
        return "📩"
    m = re.match(r"<a?:([\w~]+):(\d+)>", text)
    if m:
        return discord.PartialEmoji(name=m.group(1), id=int(m.group(2)), animated=text.startswith("<a:"))
    return text[:32]


def normalize_ticket_category(item: dict, fallback_id: str | None = None) -> dict | None:
    """Sanitize and clamp a configured ticket category object."""
    if not isinstance(item, dict):
        return None
    label = str(item.get("label") or item.get("name") or "").strip()
    if not label:
        return None
    cat_id = str(item.get("id") or slug_ticket_id(label) or fallback_id or "cat")[:90]
    emoji = str(item.get("emoji") or "📩").strip() or "📩"
    desc = str(item.get("description") or item.get("desc") or label).strip()
    folder = str(item.get("category") or item.get("folder") or f"Tickets · {label}").strip()
    image = str(item.get("image") or item.get("image_url") or "").strip()
    if image and not image.startswith("https://"):
        image = ""
    price = str(item.get("price") or "").strip()[:80]
    details = str(item.get("details") or item.get("body") or "").strip()[:1000]
    color_raw = item.get("color")
    try:
        if isinstance(color_raw, str) and color_raw.startswith("#"):
            color = int(color_raw[1:], 16)
        else:
            color = int(color_raw) if color_raw not in (None, "") else None
    except Exception:
        color = None
    out = {
        "id": cat_id,
        "label": label[:100],
        "emoji": emoji[:64],
        "description": desc[:100],
        "category": folder[:100],
    }
    if image:
        out["image"] = image[:400]
    if price:
        out["price"] = price
    if details:
        out["details"] = details
    if color is not None:
        out["color"] = color
    return out


def categories_from_cfg(tickets_cfg: dict | None) -> list[dict]:
    """Return deduplicated ticket categories from guild tickets config (or defaults)."""
    cfg = tickets_cfg or {}
    raw = cfg.get("categories")
    out = []
    seen = set()
    if isinstance(raw, list):
        for item in raw:
            cat = normalize_ticket_category(item)
            if not cat or cat["id"] in seen:
                continue
            seen.add(cat["id"])
            out.append(cat)
            if len(out) >= 125:
                break
    return out or [dict(c) for c in TICKET_CATEGORIES]


def guild_ticket_categories(bot, guild_id) -> list[dict]:
    """Read normalized ticket categories from bot config for a guild."""
    try:
        cfg = bot.config.get(int(guild_id), "tickets") or {}
    except Exception:
        cfg = {}
    return categories_from_cfg(cfg)


def ticket_category(cat_id: str, bot=None, guild_id=None) -> dict:
    """Resolve category metadata by ID with graceful fallback."""
    cats = guild_ticket_categories(bot, guild_id) if bot and guild_id else TICKET_CATEGORIES
    for item in cats:
        if item["id"] == cat_id:
            return item
    for item in TICKET_CATEGORIES:
        if item["id"] == cat_id:
            return item
    label = cat_id.replace("-", " ").strip() or "Ticket"
    return {"id": cat_id[:90], "label": label[:100], "emoji": "📩", "description": label[:100], "category": f"Tickets · {label}"[:100]}


def _chunks(items, size=25):
    for i in range(0, len(items), size):
        yield i // size, items[i : i + size]


def _select_option(item: dict) -> discord.SelectOption:
    kwargs = {
        "label": item["label"][:100],
        "value": item["id"][:100],
        "description": (item.get("description") or item["label"])[:100],
    }
    try:
        kwargs["emoji"] = _parse_select_emoji(item.get("emoji"))
        return discord.SelectOption(**kwargs)
    except Exception:
        kwargs.pop("emoji", None)
        return discord.SelectOption(**kwargs)


def format_ticket_content(message: discord.Message) -> str:
    """Make mentions, roles, and channels human-readable in transcripts."""
    content = message.content or ""
    for member in message.mentions:
        for token in (f"<@{member.id}>", f"<@!{member.id}>"):
            content = content.replace(token, f"@{member.display_name} (`{member.id}`)")
    for role in message.role_mentions:
        content = content.replace(f"<@&{role.id}>", f"@{role.name} (`{role.id}`)")
    for channel in message.channel_mentions:
        content = content.replace(f"<#{channel.id}>", f"#{channel.name} (`{channel.id}`)")
    return content


async def _get_or_create_webhook(channel: discord.TextChannel, name: str = "Dabot Ticket Log") -> discord.Webhook:
    """Return existing ticket log webhook on channel or create one."""
    webhooks = await channel.webhooks()
    for wh in webhooks:
        if wh.name == name:
            return wh
    return await channel.create_webhook(name=name, reason="Dabot – sistema de logs de tickets")


def is_ticket_staff_member(member: discord.Member, bot, guild_id: int) -> bool:
    """Return True if member is permitted to manage/close tickets."""
    if not isinstance(member, discord.Member):
        return False
    if getattr(member.guild, "owner_id", None) and member.id == member.guild.owner_id:
        return True
    perms = getattr(member, "guild_permissions", None)
    if perms and (perms.administrator or perms.manage_guild or perms.manage_channels):
        return True

    cfg_fn = getattr(bot.config, "get_config", None) or getattr(bot.config, "get", None)
    tickets_cfg = cfg_fn(guild_id, "tickets") if callable(cfg_fn) else {}
    if not isinstance(tickets_cfg, dict):
        tickets_cfg = {}
    staff_roles = set(tickets_cfg.get("staff_roles") or ["Staff", "Moderator", "Support"])
    staff_role_ids = set()
    for rid in tickets_cfg.get("staff_role_ids") or []:
        try:
            staff_role_ids.add(int(rid))
        except (ValueError, TypeError):
            pass

    mod_cfg = cfg_fn(guild_id, "moderation") if callable(cfg_fn) else {}
    if not isinstance(mod_cfg, dict):
        mod_cfg = {}
    for r in mod_cfg.get("staff_roles") or []:
        staff_roles.add(r)
    for rid in mod_cfg.get("staff_role_ids") or []:
        try:
            staff_role_ids.add(int(rid))
        except (ValueError, TypeError):
            pass

    for role in getattr(member, "roles", []):
        if role.id in staff_role_ids or role.name in staff_roles:
            return True
    return False


def parse_embed_color(val, default=0x00FF88) -> int:
    """Parse hex color strings or ints safely into a 24-bit integer color."""
    try:
        if isinstance(val, str) and val.startswith("#"):
            return int(val[1:], 16)
        if val in (None, ""):
            return default
        return int(val)
    except Exception:
        return default


def ticket_panel_payloads(tickets_cfg: dict | None, *, extra: str | None = None) -> list[dict]:
    """Build Discord embed dictionaries for a guild's ticket launcher panel."""
    cfg = tickets_cfg or {}
    panel = cfg.get("panel") if isinstance(cfg.get("panel"), dict) else {}
    cats = categories_from_cfg(cfg)
    listed = cats[:20]
    lines = [f"{c.get('emoji') or '📩'} **{c['label']}** — {c.get('description') or c.get('price') or c['label']}" for c in listed]
    if len(cats) > len(listed):
        lines.append(f"… y {len(cats) - len(listed)} más en el menú")
    desc = (panel.get("description") or "").strip() or "Elige una opción en el **desplegable**. También puedes abrir ticket sin verificar."
    if extra:
        desc = extra.strip() + "\n\n" + desc
    parts = [desc]
    if lines:
        parts.append("\n".join(lines))
    if panel.get("show_log_link"):
        parts.append(f"Registro: {DASHBOARD_URL} → Tickets")
    desc = "\n\n".join(parts)
    color = parse_embed_color(panel.get("color"))
    main = {
        "title": (panel.get("title") or "🎫 Tickets")[:256],
        "description": desc[:4096],
        "color": color,
    }
    footer = panel.get("footer")
    footer = "Dabot · dabot.davito.es" if footer is None else str(footer).strip()
    if footer:
        main["footer"] = {"text": footer[:2048]}
    img = str(panel.get("image") or "").strip()
    if img.startswith("https://"):
        main["image"] = {"url": img[:400]}
    thumb = str(panel.get("thumbnail") or "").strip()
    if thumb.startswith("https://"):
        main["thumbnail"] = {"url": thumb[:400]}
    embeds = [main]
    for c in cats:
        if not (c.get("image") or c.get("price") or c.get("details")):
            continue
        body = c.get("details") or c.get("description") or c["label"]
        if c.get("price"):
            body = f"**{c['price']}**\n{body}"
        card = {
            "title": f"{c.get('emoji') or '📩'}  {c['label']}"[:256],
            "description": str(body)[:4096],
            "color": parse_embed_color(c.get("color"), color),
            "footer": {"text": (c.get("category") or "Tickets")[:2048]},
        }
        pimg = str(c.get("image") or "").strip()
        if pimg.startswith("https://"):
            card["image"] = {"url": pimg[:400]}
        embeds.append(card)
        if len(embeds) >= 10:
            break
    return embeds
