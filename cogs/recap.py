import logging
from datetime import datetime, timezone, timedelta
import discord
from discord.ext import commands
from discord import app_commands

from utils.gemini_client import generate_text
from utils.helpers import guild_lang
from utils import ai_quota

log = logging.getLogger("Dabot.Recap")


class Recap(commands.Cog):
    """Cog para generar resúmenes inteligentes de conversaciones en canales usando IA."""

    def __init__(self, bot):
        self.bot = bot

    async def _generate_summary_ai(self, prompt: str, is_premium: bool = True) -> str | None:
        """Query AI using Chatbot cog swarm with fallback to gemini_client."""
        # 1. Try Chatbot AI engine
        chatbot = self.bot.get_cog("Chatbot")
        if chatbot and hasattr(chatbot, "ai"):
            try:
                msgs = [{"role": "user", "content": prompt}]
                res, _, _ = await chatbot.ai.generate_response(msgs, use_tools=False, is_premium=is_premium)
                if res and res.strip():
                    return res.strip()
            except Exception as e:
                log.warning(f"Chatbot swarm generation error: {e}")

        # 2. Fallback to Gemini rotation client
        try:
            res = await generate_text(prompt, timeout=18)
            if res and res.strip():
                return res.strip()
        except Exception as e:
            log.error(f"Gemini rotation client error: {e}")

        return None

    async def _run_summary(
        self,
        target,
        horas: int | None = 2,
        mensajes: int = 60,
        privado: bool = False,
    ):
        is_interaction = isinstance(target, discord.Interaction)
        guild = target.guild
        channel = target.channel
        author = target.user if is_interaction else target.author

        async def _send(content=None, *, embed=None, use_followup=False):
            if is_interaction:
                if use_followup or target.response.is_done():
                    await target.followup.send(content=content, embed=embed, ephemeral=privado)
                else:
                    await target.response.send_message(content=content, embed=embed, ephemeral=True)
            else:
                await target.send(content=content, embed=embed)

        if not guild or not channel:
            await _send("❌ Este comando solo se puede usar en un servidor.")
            return

        if hasattr(channel, "permissions_for"):
            perms = channel.permissions_for(author)
            if not perms.read_message_history:
                await _send("❌ Necesitas permiso para ver el historial de este canal.")
                return

        is_premium = await self.bot.db.is_guild_premium(guild.id, self.bot)
        allowed, used, max_lim, info_msg = await ai_quota.check_and_consume_quota(
            self.bot, guild.id, "recap", is_premium=is_premium, consume=True
        )
        if not allowed:
            await _send(
                f"⏳ {info_msg}\n💡 *Pasa a Dabot Premium para resúmenes ilimitados de hasta 200 mensajes.*"
            )
            return

        max_allowed_msgs = 200 if is_premium else 60
        mensajes = max(10, min(max_allowed_msgs, mensajes))
        if horas is not None:
            horas = max(1, min(48 if is_premium else 12, horas))

        if is_interaction:
            await target.response.defer(ephemeral=privado)

        valid_messages = []
        prefixes = ("!", "/", "-", "?", "$", ".")

        try:
            cutoff = (datetime.now(timezone.utc) - timedelta(hours=horas)) if horas else None

            if cutoff:
                async for msg in channel.history(limit=mensajes, after=cutoff):
                    if not msg.content or msg.author.bot or msg.content.startswith(prefixes):
                        continue
                    valid_messages.append(f"[{msg.author.display_name}]: {msg.content.strip()[:200]}")
            else:
                async for msg in channel.history(limit=mensajes):
                    if not msg.content or msg.author.bot or msg.content.startswith(prefixes):
                        continue
                    valid_messages.append(f"[{msg.author.display_name}]: {msg.content.strip()[:200]}")
                valid_messages.reverse()

        except discord.Forbidden:
            await _send("⚠️ No tengo permisos para leer el historial de este canal.", use_followup=True)
            return
        except Exception as e:
            log.error(f"Error reading channel history in #{channel.name}: {e}")
            await _send("⚠️ Ocurrió un error al intentar leer los mensajes del canal.", use_followup=True)
            return

        if len(valid_messages) < 3:
            period_text = f"las últimas {horas}h" if horas else f"los últimos {mensajes} mensajes"
            await _send(
                f"⚠️ No se encontraron suficientes mensajes de conversación en {period_text} para generar un resumen.",
                use_followup=True,
            )
            return

        # Limit token footprint
        conversation = "\n".join(valid_messages[:120])
        lang = guild_lang(self.bot, guild.id)
        is_es = not str(lang).lower().startswith("en")

        if is_es:
            prompt = (
                "Eres Dabot, el asistente inteligente de la comunidad. "
                "Analiza la siguiente conversación de Discord y proporciona un resumen conciso, dinámico y bien estructurado.\n\n"
                "Formato requerido:\n"
                "📌 **Temas Principales**: (2 a 4 puntos clave tratados)\n"
                "💡 **Decisiones o Puntos Clave**: (acuerdos, avisos o novedades)\n"
                "🔥 **Momentos Destacados**: (debates o anécdotas más activas)\n"
                "❓ **Preguntas o Pendientes**: (dudas que quedaron en el aire, si las hay)\n\n"
                "Reglas: Sé directo, profesional pero cercano, no inventes nada y usa formato Markdown de Discord.\n\n"
                f"CONVERSACIÓN:\n{conversation}"
            )
        else:
            prompt = (
                "You are Dabot, an intelligent community Discord assistant. "
                "Analyze the following Discord conversation and provide a concise, structured, and engaging summary.\n\n"
                "Required format:\n"
                "📌 **Main Topics**: (2 to 4 key discussion points)\n"
                "💡 **Key Decisions / Announcements**: (agreements, updates, or decisions made)\n"
                "🔥 **Highlights & Debates**: (notable moments, discussions or jokes)\n"
                "❓ **Pending Questions**: (unresolved questions or open topics, if any)\n\n"
                "Rules: Be concise, direct, do not hallucinate, use Discord Markdown.\n\n"
                f"CONVERSATION:\n{conversation}"
            )

        summary = await self._generate_summary_ai(prompt, is_premium=True)

        if not summary:
            await _send(
                "⚠️ El servicio de Inteligencia Artificial no está disponible en este momento. Inténtalo de nuevo en unos segundos.",
                use_followup=True,
            )
            return

        embed = discord.Embed(
            title=f"📝 Resumen de #{channel.name}" if is_es else f"📝 Summary of #{channel.name}",
            description=summary[:4000],
            color=discord.Color.from_rgb(0, 255, 136),
            timestamp=discord.utils.utcnow(),
        )
        time_info = f"{horas}h" if horas else "reciente"
        embed.set_footer(
            text=f"Analizados {len(valid_messages)} mensajes ({time_info}) · Cuota hoy: {used}/{max_lim} · {author.display_name}",
            icon_url=author.display_avatar.url,
        )

        await _send(embed=embed, use_followup=True)

    @commands.command(name="resumen")
    @commands.cooldown(1, 30.0, commands.BucketType.channel)
    async def resumen_prefix(self, ctx: commands.Context, horas: int = 2, mensajes: int = 60):
        await self._run_summary(ctx, horas=horas, mensajes=mensajes, privado=False)


async def setup(bot):
    await bot.add_cog(Recap(bot))
