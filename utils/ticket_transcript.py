import os
import re
import json
import html
import base64
import datetime
import mimetypes
from pathlib import Path
from typing import Optional, List, Dict, Any, Union
import aiohttp

def get_data_dir() -> Path:
    db_env = os.environ.get("DATABASE_PATH", "")
    if db_env:
        candidate = Path(db_env).parent
        if candidate.is_dir() or candidate.name == "data":
            return candidate
    if Path("/app/data").is_dir():
        return Path("/app/data")
    if Path("/opt/dabot/data").is_dir():
        return Path("/opt/dabot/data")
    return Path(__file__).resolve().parent.parent / "data"

TRANSCRIPTS_BASE_DIR = get_data_dir() / "transcripts"

SERVER_NAME = "Dabot"

_EMOJI_CACHE: Dict[str, str] = {}


def format_bytes(b: Optional[int]) -> str:
    if not b or b <= 0:
        return ""
    k = 1024
    sizes = ["B", "KB", "MB", "GB"]
    import math
    i = int(math.floor(math.log(b) / math.log(k)))
    i = min(i, len(sizes) - 1)
    val = b / (k ** i)
    return f" ({val:.1f} {sizes[i]})"


def format_date(dt_input: Union[int, float, str, datetime.datetime, None]) -> str:
    if not dt_input:
        return ""
    try:
        if isinstance(dt_input, (int, float)):
            # unix timestamp in seconds or milliseconds
            if dt_input > 1e11:
                dt_input = dt_input / 1000.0
            dt = datetime.datetime.fromtimestamp(dt_input, tz=datetime.timezone.utc)
        elif isinstance(dt_input, str):
            # ISO format string or timestamp
            clean = dt_input.replace("Z", "+00:00")
            if "T" in clean or "-" in clean:
                dt = datetime.datetime.fromisoformat(clean)
            else:
                ts = float(clean)
                if ts > 1e11:
                    ts = ts / 1000.0
                dt = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc)
        elif isinstance(dt_input, datetime.datetime):
            dt = dt_input
        else:
            return str(dt_input)
        return dt.strftime("%d/%m/%Y, %H:%M:%S")
    except Exception:
        return str(dt_input)[:19].replace("T", " ")


def parse_attachments(raw: Union[str, list, None]) -> List[Dict[str, Any]]:
    if not raw:
        return []
    if isinstance(raw, list):
        items = raw
    else:
        try:
            items = json.loads(raw)
            if not isinstance(items, list):
                return []
        except Exception:
            return []
    
    out = []
    for item in items:
        if isinstance(item, str):
            clean_name = item.split("/")[-1].split("?")[0] or "archivo_adjunto"
            out.append({"url": item, "name": clean_name, "content_type": "", "size": 0})
        elif isinstance(item, dict):
            url = item.get("url") or ""
            name = item.get("filename") or item.get("name") or (url.split("/")[-1].split("?")[0] if url else "archivo")
            ct = item.get("content_type") or item.get("contentType") or ""
            size = item.get("size") or 0
            out.append({"url": url, "name": name, "content_type": ct, "size": size})
    return out


def get_media_type(item: Dict[str, Any]) -> str:
    url_lower = (item.get("url") or "").lower()
    name_lower = (item.get("name") or "").lower()
    ct = (item.get("content_type") or "").lower()

    if ct.startswith("image/") or re.search(r"\.(png|jpe?g|gif|webp|bmp|svg)($|\?)", url_lower) or re.search(r"\.(png|jpe?g|gif|webp|bmp|svg)$", name_lower):
        return "image"
    if ct.startswith("video/") or re.search(r"\.(mp4|webm|mov|mkv|avi)($|\?)", url_lower) or re.search(r"\.(mp4|webm|mov|mkv|avi)$", name_lower):
        return "video"
    if ct.startswith("audio/") or re.search(r"\.(mp3|ogg|wav|m4a|aac|flac)($|\?)", url_lower) or re.search(r"\.(mp3|ogg|wav|m4a|aac|flac)$", name_lower):
        return "audio"
    return "file"


async def resolve_media_src(
    session: Optional[aiohttp.ClientSession],
    url: str,
    mime: str = "",
    max_bytes: int = 22 * 1024 * 1024,
) -> str:
    """
    Descarga y convierte un archivo multimedia (foto, vídeo, audio o documento)
    a Data URI en Base64 para que el archivo HTML sea 100% autónomo y funcione offline.
    Si ya es data URI o falla, devuelve la url original.
    """
    if not url or url.startswith("data:"):
        return url
    
    close_session = False
    if session is None:
        session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30))
        close_session = True

    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=25)) as resp:
            if resp.status == 200:
                data = await resp.read()
                if len(data) <= max_bytes:
                    b64 = base64.b64encode(data).decode("ascii")
                    detected_mime = resp.headers.get("Content-Type") or mime
                    if not detected_mime or detected_mime == "application/octet-stream":
                        guessed, _ = mimetypes.guess_type(url.split("?")[0])
                        detected_mime = guessed or "application/octet-stream"
                    return f"data:{detected_mime};base64,{b64}"
    except Exception:
        pass
    finally:
        if close_session:
            await session.close()
    
    return url


async def resolve_emoji_src(
    session: Optional[aiohttp.ClientSession],
    emoji_id: str,
    is_animated: bool,
) -> str:
    key = f"{emoji_id}_{is_animated}"
    if key in _EMOJI_CACHE:
        return _EMOJI_CACHE[key]

    ext = "gif" if is_animated else "webp"
    url = f"https://cdn.discordapp.com/emojis/{emoji_id}.{ext}?size=48&quality=lossless"
    close_session = False
    if session is None:
        session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4))
        close_session = True

    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=3)) as resp:
            if resp.status == 200:
                buf = await resp.read()
                if len(buf) <= 512 * 1024:
                    b64 = base64.b64encode(buf).decode("ascii")
                    mime = "image/gif" if is_animated else "image/webp"
                    data_uri = f"data:{mime};base64,{b64}"
                    _EMOJI_CACHE[key] = data_uri
                    return data_uri
    except Exception:
        pass
    finally:
        if close_session:
            await session.close()

    _EMOJI_CACHE[key] = url
    return url


def render_discord_markdown(text: str, ctx: Optional[Dict[str, Any]] = None) -> str:
    if not text:
        return ""

    ctx = ctx or {}
    users_map = ctx.get("users", {})
    roles_map = ctx.get("roles", {})
    channels_map = ctx.get("channels", {})
    emoji_map = ctx.get("emoji_map", {})

    # 1. Escapar HTML base contra inyecciones XSS
    out = html.escape(text)

    # 2. Bloques de código con triple backtick
    def _code_block(m):
        lang = m.group(1) or ""
        code = m.group(2)
        lang_attr = f' class="language-{lang}"' if lang else ""
        return f'<pre><code{lang_attr}>{code}</code></pre>'
    out = re.sub(r"```(?:([a-zA-Z0-9_-]+)\n)?([\s\S]*?)```", _code_block, out)

    # 3. Código en línea
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)

    # 4. Spoilers de Discord ||spoiler|| (interactivos: clic para desvelar)
    out = re.sub(
        r"\|\|(.*?)\|\|",
        r'<span class="spoiler" tabindex="0" title="Clic para desvelar spoiler">\1</span>',
        out,
    )

    # 5. Citas de bloque (> texto)
    out = re.sub(r"^(&gt; .+)$", lambda m: f"<blockquote>{m.group(1)[5:]}</blockquote>", out, flags=re.MULTILINE)

    # 6. Emojis personalizados de Discord: <:name:id> y <a:name:id>
    def _emoji_sub(m):
        anim = bool(m.group(1))
        name = m.group(2)
        eid = m.group(3)
        key = f"{eid}_{anim}"
        src = emoji_map.get(key) or f"https://cdn.discordapp.com/emojis/{eid}.{'gif' if anim else 'webp'}?size=48&quality=lossless"
        return f'<img class="discord-emoji" src="{src}" alt=":{name}:" title=":{name}:" loading="lazy" />'
    out = re.sub(r"&lt;(a)?:([a-zA-Z0-9_~]+):([0-9]+)&gt;", _emoji_sub, out)

    # 7. Menciones de usuario: <@!id> y <@id>
    def _user_sub(m):
        uid = m.group(1)
        uname = users_map.get(uid) or f"Usuario ({uid})"
        return f'<span class="mention mention-user">@{html.escape(uname)}</span>'
    out = re.sub(r"&lt;@!?([0-9]+)&gt;", _user_sub, out)

    # 8. Menciones de rol: <@&id>
    def _role_sub(m):
        rid = m.group(1)
        rname = roles_map.get(rid) or f"Rol ({rid})"
        return f'<span class="mention mention-role">@{html.escape(rname)}</span>'
    out = re.sub(r"&lt;@&amp;([0-9]+)&gt;", _role_sub, out)

    # 9. Menciones de canal: <#id>
    def _channel_sub(m):
        cid = m.group(1)
        cname = channels_map.get(cid) or "canal"
        return f'<span class="mention mention-channel">#{html.escape(cname)}</span>'
    out = re.sub(r"&lt;#([0-9]+)&gt;", _channel_sub, out)

    # 10. Timestamps de Discord: <t:1234567890(:format)?>
    def _ts_sub(m):
        try:
            sec = int(m.group(1))
            dt_str = format_date(sec)
            return f'<span class="discord-timestamp" title="Unix: {sec}">📅 {dt_str}</span>'
        except Exception:
            return m.group(0)
    out = re.sub(r"&lt;t:([0-9]+)(?::([tTdDfFR]))?&gt;", _ts_sub, out)

    # 11. Estilos tipográficos (negrita, cursiva, subrayado, tachado)
    out = re.sub(r"\*\*\*(.*?)\*\*\*", r"<strong><em>\1</em></strong>", out)
    out = re.sub(r"\*\*(.*?)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"__(.*?)__", r"<u>\1</u>", out)
    out = re.sub(r"\*(.*?)\*", r"<em>\1</em>", out)
    out = re.sub(r"(?<!\w)_(.*?)_(?!\w)", r"<em>\1</em>", out)
    out = re.sub(r"~~(.*?)~~", r"<s>\1</s>", out)

    # 12. Enlaces URL directos (que no estén dentro de una etiqueta ya procesada)
    out = re.sub(r'(?<!href=")(https?://[^\s<]+)', r'<a href="\1" target="_blank" rel="noopener noreferrer">\1</a>', out)

    return out


async def generate_ticket_transcript_html(
    ticket: Dict[str, Any],
    messages: List[Dict[str, Any]],
    guild: Optional[Any] = None,
    bot: Optional[Any] = None,
    guild_name: Optional[str] = None,
) -> str:
    """
    Construye una transcripción HTML completa y 100% autónoma.
    Descarga fotos, vídeos, audios y emojis en Base64 para que el archivo
    funcione offline y no requiera ficheros sueltos en el VPS.
    """
    ticket_id = ticket.get("id") or 0
    category = ticket.get("category") or "General"
    opener_id = str(ticket.get("opener_id") or "")
    opener_name = ticket.get("opener_name") or opener_id or "Usuario"

    g_name = guild_name or (guild.name if guild else "Servidor Discord")

    roles_map: Dict[str, str] = {}
    channels_map: Dict[str, str] = {}
    users_map: Dict[str, str] = {}

    if guild:
        try:
            for r in getattr(guild, "roles", []):
                roles_map[str(r.id)] = r.name
            for c in getattr(guild, "channels", []):
                channels_map[str(c.id)] = c.name
            for m in getattr(guild, "members", []):
                users_map[str(m.id)] = getattr(m, "display_name", None) or m.name
        except Exception:
            pass

    for m in messages:
        author_id = str(m.get("user_id") or m.get("author_id") or "")
        author_name = m.get("username") or m.get("author_name") or m.get("author_tag") or ""
        if author_id and author_name and author_id not in users_map:
            users_map[author_id] = author_name.split("#")[0]

    # Pre-escanear y descargar emojis personalizados de Discord a Base64
    emoji_map: Dict[str, str] = {}
    emoji_regex = re.compile(r"<(a)?:([a-zA-Z0-9_~]+):([0-9]+)>")

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=45)) as session:
        for m in messages:
            raw = (m.get("content") or "") + " " + (m.get("previous_content") or "")
            for match in emoji_regex.finditer(raw):
                is_anim = bool(match.group(1))
                eid = match.group(3)
                key = f"{eid}_{is_anim}"
                if key not in emoji_map:
                    base64_src = await resolve_emoji_src(session, eid, is_anim)
                    emoji_map[key] = base64_src

        format_ctx = {
            "users": users_map,
            "roles": roles_map,
            "channels": channels_map,
            "emoji_map": emoji_map,
        }

        edits_count = 0
        deletes_count = 0
        media_count = 0

        rows = []
        for m in messages:
            when = format_date(m.get("created_at"))
            is_edited = bool(m.get("edited") or m.get("edited_at"))
            is_deleted = bool(m.get("deleted") or m.get("deleted_at"))

            if is_edited:
                edits_count += 1
            if is_deleted:
                deletes_count += 1

            files = parse_attachments(m.get("attachments"))
            if files:
                media_count += len(files)

            rendered_attachments = []
            for item in files:
                m_type = get_media_type(item)
                name = html.escape(item.get("name") or "archivo_adjunto")
                size_str = format_bytes(item.get("size"))
                url = item.get("url") or ""

                if m_type == "image":
                    src = await resolve_media_src(session, url, item.get("content_type") or "image/png")
                    rendered_attachments.append(f"""
                    <div class="media-card media-image">
                      <a href="{src}" target="_blank" rel="noopener noreferrer" title="Clic para ver en tamaño completo">
                        <img src="{src}" alt="{name}" loading="lazy" />
                      </a>
                      <div class="media-footer">
                        <span class="media-icon">🖼️</span>
                        <span class="media-title">{name}{size_str}</span>
                        <a href="{src}" target="_blank" rel="noopener noreferrer" class="media-direct-link" download="{name}">Guardar</a>
                      </div>
                    </div>""")
                elif m_type == "video":
                    src = await resolve_media_src(session, url, item.get("content_type") or "video/mp4")
                    ct = item.get("content_type") or "video/mp4"
                    rendered_attachments.append(f"""
                    <div class="media-card media-video">
                      <video controls preload="metadata">
                        <source src="{src}" type="{ct}">
                        Tu navegador no soporta reproductor de vídeo directo.
                      </video>
                      <div class="media-footer">
                        <span class="media-icon">🎥</span>
                        <span class="media-title">{name}{size_str}</span>
                        <a href="{src}" target="_blank" rel="noopener noreferrer" class="media-direct-link" download="{name}">Descargar vídeo</a>
                      </div>
                    </div>""")
                elif m_type == "audio":
                    src = await resolve_media_src(session, url, item.get("content_type") or "audio/mpeg")
                    ct = item.get("content_type") or "audio/mpeg"
                    rendered_attachments.append(f"""
                    <div class="media-card media-audio">
                      <audio controls preload="metadata">
                        <source src="{src}" type="{ct}">
                      </audio>
                      <div class="media-footer">
                        <span class="media-icon">🎵</span>
                        <span class="media-title">{name}{size_str}</span>
                        <a href="{src}" target="_blank" rel="noopener noreferrer" class="media-direct-link" download="{name}">Descargar audio</a>
                      </div>
                    </div>""")
                else:
                    src = await resolve_media_src(session, url, item.get("content_type") or "application/octet-stream")
                    rendered_attachments.append(f"""
                    <div class="media-card media-file">
                      <div class="file-icon">📄</div>
                      <div class="file-meta">
                        <span class="file-title">{name}{size_str}</span>
                        <a href="{src}" target="_blank" rel="noopener noreferrer" class="media-direct-link" download="{name}">Descargar archivo offline</a>
                      </div>
                    </div>""")

            file_html = f'<div class="attachments-grid">{"".join(rendered_attachments)}</div>' if rendered_attachments else ""

            author_tag = m.get("username") or m.get("author_name") or m.get("author_tag") or users_map.get(author_id) or author_id
            author = html.escape(str(author_tag))
            is_bot = bool(m.get("is_bot") or False)

            cls_parts = ["msg", "bot" if is_bot else "user"]
            if is_deleted:
                cls_parts.append("msg-deleted")
            if is_edited:
                cls_parts.append("msg-edited")
            cls = " ".join(cls_parts)

            badges_html = ""
            if is_bot:
                badges_html += '<span class="badge badge-bot">BOT</span>'
            if is_edited:
                badges_html += '<span class="badge badge-edited" title="Mensaje editado">✏️ Editado</span>'
            if is_deleted:
                badges_html += '<span class="badge badge-deleted" title="Mensaje eliminado">🗑️ Mensaje Eliminado</span>'

            # Historial de edición anterior
            edit_history_html = ""
            prev_content = m.get("previous_content")
            if is_edited and prev_content:
                parsed_prev = render_discord_markdown(prev_content, format_ctx)
                edit_history_html = f"""
                <details class="history-accordion">
                  <summary>Ver versión original anterior a la edición</summary>
                  <div class="original-diff">
                    <span class="diff-tag">Original:</span>
                    <div class="diff-body">{parsed_prev}</div>
                  </div>
                </details>"""

            # Contenido
            content = m.get("content") or ""
            if is_deleted:
                del_text = render_discord_markdown(content or prev_content or "(sin texto)", format_ctx)
                content_html = f"""
                <div class="deleted-banner">
                  <span class="deleted-icon">⚠️</span>
                  <span>Este mensaje fue eliminado en el canal de soporte. Su contenido original ha sido resguardado:</span>
                </div>
                <div class="body deleted-text">{del_text}</div>"""
            else:
                parsed_content = render_discord_markdown(content, format_ctx)
                content_html = f'<div class="body">{parsed_content}</div>'

            msg_id = m.get("id") or m.get("discord_message_id") or ""
            rows.append(f"""
            <div class="{cls}" id="msg-{msg_id}">
              <div class="meta">
                <span class="author-pill">{author}</span>
                <span class="author-id">ID: {author_id}</span>
                <span class="timestamp">{when}</span>
                {badges_html}
              </div>
              {edit_history_html}
              {content_html}
              {file_html}
            </div>""")

    archive_date = format_date(datetime.datetime.utcnow())

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Transcripción Ticket #{ticket_id} · {html.escape(g_name)}</title>
  <style>
    :root {{
      /* Colores de Dabot (dabot.css). Este HTML se descarga suelto: no puede cargar la hoja */
      --bg: #100b09;
      --card-bg: #19120f;
      --card-bot: #1b1420;
      --border: #302520;
      --accent: #ff5a36;
      --accent-rgb: 255, 90, 54;
      --violet: #8b7bff;
      --text: #f4ebdf;
      --text-muted: #c0b0a0;
      --bot-border: #5865f2;
      --edited-badge: #f59e0b;
      --deleted-badge: #ef4444;
      --deleted-bg: rgba(239, 68, 68, 0.12);
      --deleted-border: #dc2626;
      --code-bg: #0c0806;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      font-family: "Bricolage Grotesque", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      background: var(--bg);
      color: var(--text);
      margin: 0;
      padding: 32px 20px;
      line-height: 1.55;
    }}
    .container {{
      max-width: 980px;
      margin: 0 auto;
    }}
    .header-card {{
      background: var(--card-bg);
      border: 2px solid var(--text);
      border-left: 8px solid var(--accent);
      border-radius: 22px;
      padding: 24px 28px;
      margin-bottom: 30px;
      box-shadow: 8px 8px 0 var(--violet);
    }}
    .header-title {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 12px;
      margin-bottom: 16px;
    }}
    h1 {{
      margin: 0;
      font-size: 26px;
      color: var(--accent);
      font-weight: 800;
      letter-spacing: -0.03em;
    }}
    .stats-pills {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
    }}
    .pill {{
      background: rgba(255, 255, 255, 0.08);
      border: 1px solid rgba(255, 255, 255, 0.12);
      border-radius: 20px;
      padding: 4px 12px;
      font-size: 13px;
      color: var(--text-muted);
    }}
    .pill strong {{ color: var(--text); }}
    .header-details {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
      gap: 14px;
      font-size: 14px;
      color: var(--text-muted);
      border-top: 1px solid rgba(255,255,255,0.08);
      padding-top: 16px;
    }}
    .header-details strong {{ color: #fff; }}

    /* Mensajes */
    .msg {{
      background: var(--card-bg);
      border: 2px solid var(--border);
      border-radius: 14px;
      padding: 14px 18px;
      margin: 12px 0;
      transition: border-color 0.2s;
    }}
    .msg:hover {{ border-color: rgba(var(--accent-rgb), 0.5); }}
    .msg.bot {{
      background: var(--card-bot);
      border-left: 4px solid var(--bot-border);
    }}
    .msg.msg-deleted {{
      background: var(--deleted-bg);
      border-color: var(--deleted-border);
    }}
    .msg.msg-edited {{
      border-left: 4px solid var(--edited-badge);
    }}

    .meta {{
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      font-size: 13px;
      color: var(--text-muted);
      margin-bottom: 8px;
    }}
    .author-pill {{
      color: #fff;
      font-weight: 600;
      font-size: 14px;
    }}
    .author-id {{
      font-size: 11px;
      background: var(--code-bg);
      padding: 2px 6px;
      border-radius: 4px;
      font-family: monospace;
    }}
    .timestamp {{ font-size: 12px; margin-left: auto; }}

    .badge {{
      font-size: 11px;
      font-weight: 600;
      padding: 2px 8px;
      border-radius: 10px;
      text-transform: uppercase;
      letter-spacing: 0.4px;
    }}
    .badge-bot {{ background: #5865f2; color: #fff; }}
    .badge-edited {{ background: rgba(245, 158, 11, 0.2); color: #fbbf24; border: 1px solid rgba(245, 158, 11, 0.4); }}
    .badge-deleted {{ background: rgba(239, 68, 68, 0.25); color: #f87171; border: 1px solid rgba(239, 68, 68, 0.5); }}

    .body {{
      white-space: pre-wrap;
      word-break: break-word;
      font-size: 15px;
      color: #f3e9f0;
    }}
    .body:empty {{ display: none; }}

    /* Emojis de Discord y formato */
    .discord-emoji {{
      width: 22px;
      height: 22px;
      vertical-align: -4px;
      object-fit: contain;
      display: inline-block;
    }}
    .mention {{
      border-radius: 4px;
      padding: 0 5px;
      font-weight: 500;
      font-size: 14px;
      display: inline-block;
    }}
    .mention-user {{
      background: rgba(88, 101, 242, 0.25);
      color: #c9cdfb;
    }}
    .mention-role {{
      background: rgba(245, 158, 11, 0.2);
      color: #fde68a;
    }}
    .mention-channel {{
      background: rgba(59, 130, 246, 0.2);
      color: #93c5fd;
    }}
    .discord-timestamp {{
      background: rgba(255, 255, 255, 0.08);
      border-radius: 4px;
      padding: 1px 6px;
      font-size: 13px;
      color: #cbd5e1;
    }}
    .spoiler {{
      background: #2b2d31;
      color: transparent;
      border-radius: 4px;
      padding: 0 6px;
      cursor: pointer;
      user-select: none;
      transition: background 0.2s, color 0.2s;
    }}
    .spoiler:hover, .spoiler.revealed {{
      background: rgba(255, 255, 255, 0.12);
      color: inherit;
      user-select: text;
    }}
    blockquote {{
      border-left: 4px solid #4e5058;
      margin: 4px 0;
      padding-left: 12px;
      color: #b5bac1;
    }}
    pre {{
      background: #111214;
      border: 1px solid #232428;
      border-radius: 8px;
      padding: 12px 16px;
      overflow-x: auto;
      font-family: 'Consolas', 'Courier New', monospace;
      font-size: 13px;
      margin: 8px 0;
    }}
    code {{
      background: #111214;
      border-radius: 4px;
      padding: 2px 5px;
      font-family: 'Consolas', 'Courier New', monospace;
      font-size: 13px;
      color: #e3e5e8;
    }}
    pre code {{ background: none; padding: 0; }}

    /* Mensajes eliminados y editados */
    .deleted-banner {{
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 13px;
      color: #f87171;
      font-weight: 600;
      margin-bottom: 6px;
      padding: 6px 10px;
      background: rgba(239, 68, 68, 0.15);
      border-radius: 6px;
    }}
    .deleted-text {{
      color: #fca5a5;
      font-style: italic;
    }}
    .history-accordion {{
      margin-bottom: 8px;
      font-size: 13px;
    }}
    .history-accordion summary {{
      cursor: pointer;
      color: #fbbf24;
      font-size: 12px;
      user-select: none;
    }}
    .original-diff {{
      background: rgba(245, 158, 11, 0.08);
      border: 1px dashed rgba(245, 158, 11, 0.3);
      padding: 8px 12px;
      border-radius: 6px;
      margin-top: 6px;
      color: #fde68a;
    }}
    .diff-tag {{ font-weight: bold; color: #f59e0b; margin-bottom: 4px; display: block; }}
    .diff-body {{ white-space: pre-wrap; font-size: 14px; }}

    /* Multimedia y adjuntos */
    .attachments-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
      gap: 14px;
      margin-top: 12px;
    }}
    .media-card {{
      background: rgba(0, 0, 0, 0.25);
      border: 1px solid var(--border);
      border-radius: 10px;
      overflow: hidden;
      display: flex;
      flex-direction: column;
    }}
    .media-card img {{
      max-width: 100%;
      max-height: 420px;
      object-fit: contain;
      display: block;
      background: #090710;
      transition: transform 0.2s;
    }}
    .media-card img:hover {{ transform: scale(1.01); }}
    .media-card video {{
      width: 100%;
      max-height: 400px;
      background: #000;
      border-radius: 8px 8px 0 0;
    }}
    .media-card audio {{
      width: 100%;
      padding: 10px;
    }}
    .media-footer {{
      display: flex;
      align-items: center;
      gap: 8px;
      padding: 8px 12px;
      font-size: 12px;
      background: rgba(255, 255, 255, 0.03);
      border-top: 1px solid rgba(255, 255, 255, 0.06);
    }}
    .media-title {{
      flex: 1;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      color: var(--text-muted);
    }}
    .media-direct-link {{
      color: var(--accent);
      text-decoration: none;
      font-weight: 600;
    }}
    .media-direct-link:hover {{ text-decoration: underline; }}

    .media-file {{
      display: flex;
      flex-direction: row;
      align-items: center;
      padding: 12px 14px;
      gap: 12px;
    }}
    .file-icon {{ font-size: 28px; }}
    .file-meta {{ display: flex; flex-direction: column; flex: 1; }}
    .file-title {{ font-size: 14px; font-weight: 600; color: #fff; word-break: break-all; }}

    footer {{
      text-align: center;
      margin-top: 40px;
      font-size: 13px;
      color: var(--text-muted);
    }}
  </style>
</head>
<body>
<div class="container">
  <div class="header-card">
    <div class="header-title">
      <h1>🎫 Ticket #{ticket_id} · {html.escape(category)}</h1>
      <div class="stats-pills">
        <span class="pill">Mensajes: <strong>{len(messages)}</strong></span>
        <span class="pill">Archivos: <strong>{media_count}</strong></span>
        {f'<span class="pill">✏️ Editados: <strong>{edits_count}</strong></span>' if edits_count > 0 else ''}
        {f'<span class="pill">🗑️ Eliminados: <strong>{deletes_count}</strong></span>' if deletes_count > 0 else ''}
      </div>
    </div>
    <div class="header-details">
      <div>Servidor: <strong>{html.escape(g_name)}</strong></div>
      <div>Sistema: <strong>{html.escape(SERVER_NAME)}</strong></div>
      <div>Abierto por: <strong>{html.escape(opener_name)}</strong></div>
      <div>Fecha de Archivo: <strong>{archive_date}</strong></div>
    </div>
  </div>

  <div class="chat-transcript">
    {''.join(rows) if rows else "<p style='color: var(--text-muted); text-align: center;'>No se registraron mensajes en este ticket.</p>"}
  </div>

  <footer>
    Transcripción oficial generada por <a href="https://dabot.davito.es" target="_blank" style="color:var(--accent);text-decoration:none;font-weight:600;">Dabot 🦞</a> · Gestiona tus tickets y tu servidor en <a href="https://dabot.davito.es" target="_blank" style="color:var(--accent);text-decoration:underline;">dabot.davito.es</a>
  </footer>
</div>
<script>
document.addEventListener("click", function (e) {{
  var s = e.target.closest && e.target.closest(".spoiler");
  if (s) s.classList.toggle("revealed");
}});
</script>
</body>
</html>"""


def save_transcript_file(guild_id: Union[int, str], ticket_id: int, html_content: str) -> str:
    """
    Guarda la transcripción HTML en data/transcripts/{guild_id}/ticket-{ticket_id}.html
    y devuelve la ruta absoluta del fichero.
    """
    dir_path = TRANSCRIPTS_BASE_DIR / str(guild_id)
    dir_path.mkdir(parents=True, exist_ok=True)
    file_path = dir_path / f"ticket-{ticket_id}.html"
    file_path.write_text(html_content, encoding="utf-8")
    try:
        os.chmod(file_path, 0o640)
    except Exception:
        pass
    return str(file_path)


def get_transcript_file_path(guild_id: Union[int, str], ticket_id: int) -> Optional[str]:
    file_path = TRANSCRIPTS_BASE_DIR / str(guild_id) / f"ticket-{ticket_id}.html"
    if file_path.is_file():
        return str(file_path)
    return None


def read_transcript_file(guild_id: Union[int, str], ticket_id: int) -> Optional[str]:
    path = get_transcript_file_path(guild_id, ticket_id)
    if path:
        try:
            return Path(path).read_text(encoding="utf-8")
        except Exception:
            return None
    return None
