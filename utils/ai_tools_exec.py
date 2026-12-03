"""LLM function-call tool dispatchers for Dabot's Chatbot cog."""

from __future__ import annotations

import asyncio
import datetime
import io
import ipaddress
import re
import socket
import time
import urllib.parse
from typing import Optional

import aiohttp
import discord

_COINGECKO_IDS = {
    "btc": "bitcoin", "eth": "ethereum", "sol": "solana", "ada": "cardano",
    "doge": "dogecoin", "xrp": "ripple", "bnb": "binancecoin", "matic": "matic-network",
    "dot": "polkadot", "avax": "avalanche-2", "link": "chainlink", "ltc": "litecoin",
    "shib": "shiba-inu", "uni": "uniswap", "atom": "cosmos",
}
_TIME_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


async def _handle_google_search(cog, msgs, fargs, message, thinking_msg, initial_response):
    query = fargs.get("query")
    initial = initial_response or ""
    search_result = await cog.hybrid_search(query)
    msgs.append({"role": "assistant", "content": initial or f"He realizado una búsqueda sobre: {query}..."})
    msgs.append({"role": "user", "content": f"SYSTEM: Search Result: {search_result}. Important: Answer the user's question directly using this info."})
    final_response, _, _ = await cog.ai.generate_response(msgs, use_tools=False)
    return False, (f"{initial}\n\n{final_response}" if initial else final_response)


async def _handle_draw_image(cog, msgs, fargs, message, thinking_msg, initial_response):
    img_prompt = fargs.get("prompt")
    enhanced = f"{img_prompt}, 8k resolution, cinematic lighting, highly detailed masterpiece, aesthetic"
    image_url = f"https://image.pollinations.ai/prompt/{urllib.parse.quote(enhanced)}?width=1024&height=1024&nologo=true&private=true"
    embed = discord.Embed(
        title="🎨 Imagen Generada por Dabot",
        description=f'Aquí tienes lo que me pediste dibujar: *"{img_prompt}"*',
        color=discord.Color.from_rgb(224, 86, 253),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_image(url=image_url)
    embed.set_footer(text="Dabot Art Swarm • Pollinations AI", icon_url=cog.bot.user.display_avatar.url)
    try:
        await thinking_msg.delete()
    except discord.HTTPException:
        pass
    await message.reply(embed=embed)
    return True, None


async def _handle_get_crypto_price(cog, msgs, fargs, message, thinking_msg, initial_response):
    symbol = fargs.get("symbol", "").lower().strip()
    coin_id = _COINGECKO_IDS.get(symbol, symbol)
    try:
        url = f"https://api.coingecko.com/api/v3/simple/price?ids={coin_id}&vs_currencies=usd&include_24hr_change=true&include_market_cap=true"
        async with cog.bot.session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status != 200:
                raise ValueError("API error")
            data = await resp.json()
        if coin_id in data:
            info = data[coin_id]
            result = f"Precio actual de {symbol.upper()}: ${info.get('usd', 0):,.4f} USD (Cambio 24h: {info.get('usd_24h_change', 0):+.2f}%)"
        else:
            result = f"Moneda {symbol.upper()} no encontrada en CoinGecko."
    except Exception as e:
        result = f"Error obteniendo precio para {symbol.upper()}: {e}"
    msgs.append({"role": "user", "content": f"SYSTEM: {result}. Explícaselo al usuario de forma clara."})
    text, _, _ = await cog.ai.generate_response(msgs, use_tools=False)
    return False, text


async def _handle_check_website_status(cog, msgs, fargs, message, thinking_msg, initial_response):
    url = fargs.get("url", "").strip()
    if not url.startswith("http"):
        url = "https://" + url
    try:
        hostname = urllib.parse.urlparse(url).netloc or urllib.parse.urlparse(url).path
        loop = asyncio.get_event_loop()
        ip_str = await asyncio.wait_for(loop.run_in_executor(None, socket.gethostbyname, hostname), timeout=4)
        ip_obj = ipaddress.ip_address(ip_str)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
            result = "SSRF Alert: Cannot scan private, internal, or reserved IP addresses."
        else:
            start_time = time.time()
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
                async with session.get(url) as resp:
                    resp_time = round((time.time() - start_time) * 1000)
                    result = f"Sitio: {hostname} | Status HTTP: {resp.status} | Tiempo de respuesta: {resp_time}ms | Servidor Web: {resp.headers.get('Server', 'Unknown')}"
    except Exception as e:
        result = f"Error al escanear sitio web: {e}"
    msgs.append({"role": "user", "content": f"SYSTEM: {result}. Explica el análisis técnico de forma clara."})
    text, _, _ = await cog.ai.generate_response(msgs, use_tools=False)
    return False, text


async def _handle_generate_qr_code(cog, msgs, fargs, message, thinking_msg, initial_response):
    text = fargs.get("text", "").strip()
    try:
        import qrcode

        qr = qrcode.QRCode(border=2)
        qr.add_data(text)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        buffer = io.BytesIO()
        img.save(buffer, format="PNG")
        buffer.seek(0)
        file = discord.File(buffer, filename="qr.png")
        embed = discord.Embed(
            title="📱 Código QR Generado",
            description=f"Aquí tienes el código QR solicitado para:\n`{text[:100]}`",
            color=discord.Color.dark_grey(),
        )
        embed.set_image(url="attachment://qr.png")
        embed.set_footer(text="Generado autónomamente por Dabot QR Agent")
        try:
            await thinking_msg.delete()
        except discord.HTTPException:
            pass
        await message.reply(embed=embed, file=file)
        return True, None
    except Exception as e:
        msgs.append({"role": "user", "content": f"SYSTEM: Error generando código QR: {e}"})
        resp_text, _, _ = await cog.ai.generate_response(msgs, use_tools=False)
        return False, resp_text


async def _handle_set_user_reminder(cog, msgs, fargs, message, thinking_msg, initial_response):
    rem_time = fargs.get("time", "").lower().strip()
    msg_content = fargs.get("message", "").strip()
    match = re.match(r"(\d+)([smhd])", rem_time)
    if not match:
        result = "Invalid time format. Use: 10s, 5m, 2h, 1d"
    else:
        amount, unit = match.groups()
        expires_at = datetime.datetime.now() + datetime.timedelta(seconds=int(amount) * _TIME_UNITS[unit])
        try:
            await cog.bot.db.execute(
                "INSERT INTO reminders (user_id, guild_id, channel_id, message, expires_at, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                message.author.id,
                message.guild.id if message.guild else None,
                message.channel.id,
                msg_content,
                expires_at.isoformat(),
                datetime.datetime.now().isoformat(),
            )
            result = f"Recordatorio guardado con éxito. Se activará en {rem_time} con el mensaje: '{msg_content}'."
        except Exception as e:
            result = f"Error guardando recordatorio en base de datos: {e}"
    msgs.append({"role": "user", "content": f"SYSTEM: {result}. Confírmale al usuario de forma muy amigable que ha sido programado con éxito."})
    text, _, _ = await cog.ai.generate_response(msgs, use_tools=False)
    return False, text


async def _handle_get_weather_info(cog, msgs, fargs, message, thinking_msg, initial_response):
    location = fargs.get("location", "").strip()
    try:
        encoded_loc = urllib.parse.quote(location)
        async with cog.bot.session.get(f"https://wttr.in/{encoded_loc}?format=j1", timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status == 200:
                data = await resp.json()
                cond = data["current_condition"][0]
                nearest_area = data["nearest_area"][0]
                result = (
                    f"Clima en {nearest_area['areaName'][0]['value']}, {nearest_area['country'][0]['value']}: "
                    f"{cond['weatherDesc'][0]['value']} | Temperatura: {cond['temp_C']}°C ({cond['temp_F']}°F) "
                    f"| Humedad: {cond['humidity']}% | Viento: {cond['windspeedKmph']} km/h"
                )
            else:
                async with cog.bot.session.get(f"https://wttr.in/{encoded_loc}?format=3", timeout=aiohttp.ClientTimeout(total=5)) as resp2:
                    result = (await resp2.text()).strip() if resp2.status == 200 else f"No se pudo obtener el clima para '{location}'."
    except Exception as e:
        result = f"Error al obtener el clima: {e}"
    msgs.append({"role": "user", "content": f"SYSTEM: {result}. Explica el clima al usuario de forma muy amigable y detallada."})
    text, _, _ = await cog.ai.generate_response(msgs, use_tools=False)
    return False, text


async def _handle_search_wikipedia(cog, msgs, fargs, message, thinking_msg, initial_response):
    query = fargs.get("query", "").strip()
    try:
        import wikipedia

        wikipedia.set_lang("es")
        search_results = wikipedia.search(query, results=3)
        if not search_results:
            wikipedia.set_lang("en")
            search_results = wikipedia.search(query, results=3)
        if search_results:
            try:
                summary = wikipedia.summary(search_results[0], sentences=4)
                result = f"Resultado de Wikipedia para '{search_results[0]}': {summary}\n(Búsquedas relacionadas: {', '.join(search_results[1:])})"
            except wikipedia.DisambiguationError as de:
                result = f"La búsqueda '{query}' es ambigua. Opciones: {', '.join(de.options[:5])}"
            except wikipedia.PageError:
                result = f"No se encontró la página para '{query}'."
        else:
            result = f"No se encontraron resultados en Wikipedia para '{query}'."
    except Exception as e:
        result = f"Error al buscar en Wikipedia: {e}"
    msgs.append({"role": "user", "content": f"SYSTEM: {result}. Explica y resume la información de Wikipedia al usuario de forma clara y educativa."})
    text, _, _ = await cog.ai.generate_response(msgs, use_tools=False)
    return False, text


async def _handle_convert_currency(cog, msgs, fargs, message, thinking_msg, initial_response):
    from_curr = fargs.get("from_currency", "").upper().strip()
    to_curr = fargs.get("to_currency", "").upper().strip()
    try:
        amount = float(fargs.get("amount", 1.0))
    except ValueError:
        amount = 1.0
    try:
        async with cog.bot.session.get("https://open.er-api.com/v6/latest/USD", timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status != 200:
                raise ValueError("Error en la API de tasas de cambio.")
            rates = (await resp.json()).get("rates", {})
        if from_curr in rates and to_curr in rates:
            converted = (amount / rates[from_curr]) * rates[to_curr]
            result = f"{amount:,.2f} {from_curr} equivalen a {converted:,.2f} {to_curr} (Tasa: {rates[to_curr] / rates[from_curr]:.4f})"
        else:
            missing = [c for c in (from_curr, to_curr) if c not in rates]
            result = f"Monedas no soportadas: {', '.join(missing)}"
    except Exception as e:
        result = f"Error al convertir divisas: {e}"
    msgs.append({"role": "user", "content": f"SYSTEM: {result}. Explica el resultado de la conversión de forma amigable y clara."})
    text, _, _ = await cog.ai.generate_response(msgs, use_tools=False)
    return False, text


_TOOL_HANDLERS = {
    "google_search": _handle_google_search,
    "draw_image": _handle_draw_image,
    "get_crypto_price": _handle_get_crypto_price,
    "check_website_status": _handle_check_website_status,
    "generate_qr_code": _handle_generate_qr_code,
    "set_user_reminder": _handle_set_user_reminder,
    "get_weather_info": _handle_get_weather_info,
    "search_wikipedia": _handle_search_wikipedia,
    "convert_currency": _handle_convert_currency,
}


async def execute_tool_call(
    cog,
    msgs: list[dict],
    fname: str,
    fargs: dict,
    message: discord.Message,
    thinking_msg: discord.Message,
    initial_response: Optional[str],
    *,
    is_owner: bool,
) -> tuple[bool, Optional[str]]:
    """Run an LLM tool call and return `(already_replied, updated_response_text)`."""
    if fname in _TOOL_HANDLERS:
        return await _TOOL_HANDLERS[fname](cog, msgs, fargs, message, thinking_msg, initial_response)

    if fname in ("write_file", "restart_bot", "run_shell", "sudo"):
        msgs.append({"role": "user", "content": "SYSTEM ERROR: that tool does not exist. Cannot write files or restart the process."})
        text, _, _ = await cog.ai.generate_response(msgs, use_tools=False)
        return False, text

    if fname in ("read_file", "list_dir"):
        if not is_owner:
            msgs.append({"role": "user", "content": "SYSTEM ERROR: ACCESS DENIED. User is not authorized to use this tool."})
        else:
            from utils import llm_fs

            out = llm_fs.read_text(fargs.get("path") or "") if fname == "read_file" else llm_fs.list_names(fargs.get("path") or ".")
            msgs.append({"role": "user", "content": f"SYSTEM: Tool Output: {out}"})
        text, _, _ = await cog.ai.generate_response(msgs, use_tools=False)
        return False, text

    return False, initial_response
