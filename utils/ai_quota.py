"""
Dabot AI Quota Manager — Free Tier vs Premium Tier
Gestión y control de consumo para servicios de IA (Triage de Tickets, Auto-Mod Semántico, /ai recap y Voz).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
import sqlite3
from typing import Optional, Tuple, Dict, Any

from utils.premium import is_active

logger = logging.getLogger("Dabot.AIQuota")

QUOTA_LIMITS: Dict[str, Dict[str, Any]] = {
    "tickets": {
        "period_type": "monthly",  # YYYY-MM
        "free_limit": 25,
        "premium_limit": 5000,
        "name_es": "Triage de Tickets con IA",
        "name_en": "AI Ticket Triage",
        "unit_es": "tickets",
        "unit_en": "tickets",
    },
    "automod": {
        "period_type": "daily",    # YYYY-MM-DD
        "free_limit": 150,
        "premium_limit": 10000,
        "name_es": "Auto-Mod Semántico con IA",
        "name_en": "Semantic AI Auto-Mod",
        "unit_es": "mensajes analizados",
        "unit_en": "analyzed messages",
    },
    "recap": {
        "period_type": "daily",    # YYYY-MM-DD
        "free_limit": 3,
        "premium_limit": 100,
        "name_es": "Resumen Inteligente de Chat (/ai recap)",
        "name_en": "Smart Chat Summary (/ai recap)",
        "unit_es": "resúmenes",
        "unit_en": "summaries",
    },
    "voice": {
        "period_type": "daily",    # YYYY-MM-DD
        "free_limit": 30,
        "premium_limit": 500,
        "name_es": "Síntesis y Transcripción de Voz IA",
        "name_en": "AI Voice TTS & Transcription",
        "unit_es": "peticiones",
        "unit_en": "requests",
    },
}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS ai_usage_quotas (
    guild_id INTEGER NOT NULL,
    feature TEXT NOT NULL,
    period TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    last_used TEXT NOT NULL,
    PRIMARY KEY (guild_id, feature, period)
);
CREATE INDEX IF NOT EXISTS idx_ai_usage_guild_feat ON ai_usage_quotas(guild_id, feature);
"""


def current_period(period_type: str = "monthly") -> str:
    now = datetime.now(timezone.utc)
    if period_type == "daily":
        return now.strftime("%Y-%m-%d")
    return now.strftime("%Y-%m")


def ensure_schema_sync(conn: sqlite3.Connection):
    cur = conn.cursor()
    cur.executescript(SCHEMA_SQL)
    conn.commit()


async def ensure_schema_async(bot):
    try:
        db = getattr(bot, "db", None)
        if hasattr(db, "execute"):
            await db.execute("""
                CREATE TABLE IF NOT EXISTS ai_usage_quotas (
                    guild_id INTEGER NOT NULL,
                    feature TEXT NOT NULL,
                    period TEXT NOT NULL,
                    count INTEGER NOT NULL DEFAULT 0,
                    last_used TEXT NOT NULL,
                    PRIMARY KEY (guild_id, feature, period)
                )
            """)
            await db.execute("""
                CREATE INDEX IF NOT EXISTS idx_ai_usage_guild_feat ON ai_usage_quotas(guild_id, feature)
            """)
    except Exception as e:
        logger.warning(f"Error asegurando esquema ai_usage_quotas: {e}")


async def is_guild_premium(bot, guild_id: int) -> bool:
    """Verifica si un servidor tiene plan Premium activo."""
    if not guild_id:
        return False
    try:
        db = getattr(bot, "db", None)
        if not db:
            return False
        row = await db.fetch("SELECT expires_at, plan FROM premium_guilds WHERE guild_id = ?", guild_id)
        if row:
            exp, plan = row[0], row[1] if len(row) > 1 else "monthly"
            return is_active(exp, plan)
    except Exception as e:
        logger.warning(f"Error comprobando premium para guild {guild_id}: {e}")
    return False


async def check_and_consume_quota(
    bot,
    guild_id: int,
    feature: str,
    is_premium: Optional[bool] = None,
    consume: bool = True,
) -> Tuple[bool, int, int, str]:
    """
    Comprueba si un servidor tiene cuota disponible para una función de IA.
    Si consume=True y hay cuota, incrementa el contador.

    Retorna: (permitido, uso_actual, limite_maximo, mensaje_informativo)
    """
    spec = QUOTA_LIMITS.get(feature)
    if not spec:
        return True, 0, 999999, "Función sin límites definidos"

    if is_premium is None:
        is_premium = await is_guild_premium(bot, guild_id)

    max_limit = spec["premium_limit"] if is_premium else spec["free_limit"]
    period = current_period(spec["period_type"])
    now_iso = datetime.now(timezone.utc).isoformat()
    db = getattr(bot, "db", None)

    try:
        # 1. Obtener uso actual
        row = await db.fetch(
            "SELECT count FROM ai_usage_quotas WHERE guild_id = ? AND feature = ? AND period = ?",
            guild_id, feature, period
        )
        current_count = int(row[0]) if row and row[0] is not None else 0

        if current_count >= max_limit:
            period_name = "este mes" if spec["period_type"] == "monthly" else "hoy"
            tier_name = "Premium" if is_premium else "Gratuito (Free Tier)"
            msg = (
                f"Has alcanzado el límite de {spec['name_es']} para {period_name} "
                f"({current_count}/{max_limit} {spec['unit_es']}) en tu plan {tier_name}."
            )
            return False, current_count, max_limit, msg

        if consume:
            new_count = current_count + 1
            await db.execute(
                """INSERT INTO ai_usage_quotas (guild_id, feature, period, count, last_used)
                   VALUES (?, ?, ?, 1, ?)
                   ON CONFLICT(guild_id, feature, period) DO UPDATE SET
                       count = count + 1,
                       last_used = excluded.last_used""",
                guild_id, feature, period, now_iso
            )
            current_count = new_count

        return True, current_count, max_limit, "Cuota disponible"

    except Exception as e:
        logger.error(f"Error consultando cuota de IA ({feature}) para guild {guild_id}: {e}")
        # En caso de error de BD, permitir continuar para no bloquear usuarios
        return True, 0, max_limit, "Fallback por error de cuota"


async def get_guild_quota_status(bot, guild_id: int, feature: str) -> Dict[str, Any]:
    """Obtiene el estado detallado de cuota de una función para un servidor."""
    spec = QUOTA_LIMITS.get(feature, {})
    is_premium = await is_guild_premium(bot, guild_id)
    max_limit = spec.get("premium_limit" if is_premium else "free_limit", 100)
    period = current_period(spec.get("period_type", "monthly"))
    db = getattr(bot, "db", None)

    count = 0
    try:
        row = await db.fetch(
            "SELECT count FROM ai_usage_quotas WHERE guild_id = ? AND feature = ? AND period = ?",
            guild_id, feature, period
        )
        if row and row[0] is not None:
            count = int(row[0])
    except Exception:
        pass

    remaining = max(0, max_limit - count)
    percent = min(100.0, round((count / max_limit) * 100.0, 1)) if max_limit > 0 else 0.0

    return {
        "feature": feature,
        "name": spec.get("name_es", feature),
        "is_premium": is_premium,
        "period": period,
        "period_type": spec.get("period_type", "monthly"),
        "used": count,
        "max": max_limit,
        "remaining": remaining,
        "percent_used": percent,
        "unit": spec.get("unit_es", "usos"),
    }
