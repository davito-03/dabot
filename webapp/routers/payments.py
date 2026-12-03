"""Webhooks de pago (Stripe, Sellix) y de entitlements de Discord que activan Premium.

Movido desde dashboard_server.py. Lo que sigue en el núcleo se usa como core.NOMBRE
(se resuelve en cada llamada, así que los monkeypatch de los tests siguen valiendo).
"""
from starlette.concurrency import run_in_threadpool
import datetime
import hashlib
import hmac
import json
import os
import sqlite3
import time
from fastapi import Depends, HTTPException, Request
from utils import premium as premium_lib
from fastapi import APIRouter

import dashboard_server as core

router = APIRouter()

def _valid_hmac_webhook(payload: bytes, signature: str | None, secret: str | None) -> bool:
    if not secret or not signature:
        return False
    supplied = signature.strip()
    if supplied.startswith("sha256="):
        supplied = supplied.split("=", 1)[1]
    expected = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(supplied, expected)


def _valid_stripe_signature(payload: bytes, header: str | None) -> bool:
    secret = os.environ.get("STRIPE_WEBHOOK_SECRET")
    if not secret or not header:
        return False
    parts = {}
    for item in header.split(","):
        if "=" in item:
            key, value = item.split("=", 1)
            parts.setdefault(key.strip(), []).append(value.strip())
    try:
        timestamp = int((parts.get("t") or ["0"])[0])
    except ValueError:
        return False
    if abs(time.time() - timestamp) > 300:
        return False
    signed = f"{timestamp}.".encode() + payload
    expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(sig, expected) for sig in parts.get("v1", []))


def _claim_webhook_event(db: sqlite3.Connection, provider: str, event_id: str | None) -> bool:
    """Claim an event once so provider retries cannot grant Premium repeatedly."""
    if not event_id:
        return True
    cursor = db.cursor()
    cursor.execute(
        "INSERT OR IGNORE INTO webhook_events (provider, event_id, received_at) VALUES (?, ?, ?)",
        (provider, str(event_id), datetime.datetime.now().isoformat()),
    )
    db.commit()
    return cursor.rowcount == 1


def _payment_fields(value) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        result = {}
        for item in value:
            if not isinstance(item, dict):
                continue
            key = item.get("key") or item.get("name") or item.get("label")
            if key:
                result[str(key)] = item.get("value")
        return result
    return {}


def _stripe_plan(session: dict, metadata: dict) -> str:
    raw_plan = str(metadata.get("plan") or "").strip().lower()
    if raw_plan in premium_lib.PLANS:
        return premium_lib.normalize_plan(raw_plan)
    amount = session.get("amount_subtotal") or session.get("amount_total")
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        amount = 0
    amount_plans = {
        int(os.environ.get("STRIPE_MONTHLY_AMOUNT_CENTS", "500")): "monthly",
        int(os.environ.get("STRIPE_YEARLY_AMOUNT_CENTS", "5000")): "yearly",
        int(os.environ.get("STRIPE_LIFETIME_AMOUNT_CENTS", "20000")): "lifetime",
    }
    return amount_plans.get(amount, "monthly")


@router.post("/webhooks/stripe")
async def stripe_webhook(request: Request, db: sqlite3.Connection = Depends(core.get_db)):
    payload = await request.body()
    if not _valid_stripe_signature(payload, request.headers.get("stripe-signature")):
        raise HTTPException(status_code=401, detail="Webhook no autorizado")
    try:
        event = json.loads(payload)
        event_type = event.get("type")
        if not await run_in_threadpool(_claim_webhook_event, db, "stripe", event.get("id")):
            return {"status": "duplicate"}
        
        if event_type in ["checkout.session.completed", "invoice.payment_succeeded"]:
            session = event.get("data", {}).get("object", {})
            metadata = dict(session.get("metadata") or {})
            for key, value in _payment_fields(session.get("custom_fields")).items():
                metadata.setdefault(key, value)
            user_id = metadata.get("discord_user_id")
            guild_id = metadata.get("discord_guild_id")
            subscription_id = session.get("subscription")
            if event_type == "invoice.payment_succeeded" and subscription_id and not (user_id or guild_id):
                cursor = await run_in_threadpool(db.cursor)
                await run_in_threadpool(cursor.execute, 
                    "SELECT user_id, guild_id, plan FROM premium_subscriptions WHERE subscription_id = ?",
                    (str(subscription_id),),
                )
                subscription = await run_in_threadpool(cursor.fetchone)
                if subscription:
                    user_id = subscription[0]
                    guild_id = subscription[1]
                    metadata["plan"] = subscription[2]
            
            cursor = await run_in_threadpool(db.cursor)
            plan = _stripe_plan(session, metadata)
            if user_id:
                rec = await run_in_threadpool(premium_lib.grant_user_sync, db, int(user_id), plan)
                core.logger.info(f"💳 Stripe webhook: Premium {rec['plan']} for User {user_id}")
            if guild_id:
                rec = await run_in_threadpool(premium_lib.grant_guild_sync, db, int(guild_id), plan)
                core.logger.info(f"💳 Stripe webhook: Premium {rec['plan']} for Server {guild_id}")
            if subscription_id and (user_id or guild_id):
                await run_in_threadpool(cursor.execute, 
                    "INSERT INTO premium_subscriptions (subscription_id, user_id, guild_id, plan, created_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT(subscription_id) DO UPDATE SET user_id = excluded.user_id, guild_id = excluded.guild_id, plan = excluded.plan",
                    (str(subscription_id), int(user_id) if user_id else None, int(guild_id) if guild_id else None, plan, datetime.datetime.now().isoformat()),
                )
                await run_in_threadpool(db.commit)
                
        return {"status": "success"}
    except Exception as e:
        core.logger.error(f"Error handling Stripe webhook: {e}")
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/webhooks/sellix")
async def sellix_webhook(request: Request, db: sqlite3.Connection = Depends(core.get_db)):
    payload = await request.body()
    if not _valid_hmac_webhook(payload, request.headers.get("x-sellix-signature"), os.environ.get("SELLIX_WEBHOOK_SECRET")):
        raise HTTPException(status_code=401, detail="Webhook no autorizado")
    try:
        data = json.loads(payload)
        event = str(data.get("event") or request.headers.get("x-sellix-event") or "").lower()
        event_id = data.get("id") or request.headers.get("x-sellix-event-id")
        if not await run_in_threadpool(_claim_webhook_event, db, "sellix", event_id):
            return {"status": "duplicate"}
        
        if event in {"order.paid", "order:paid", "order_paid"}:
            payload_data = data.get("data") or {}
            order_data = payload_data.get("order") if isinstance(payload_data, dict) else {}
            order_data = order_data if isinstance(order_data, dict) else payload_data
            custom_fields = _payment_fields(
                order_data.get("custom_fields")
                or order_data.get("metadata")
                or data.get("custom_fields")
                or data.get("metadata")
            )
            user_id = custom_fields.get("discord_user_id")
            guild_id = custom_fields.get("discord_guild_id")
            
            plan = custom_fields.get("plan") or "monthly"
            if user_id:
                rec = await run_in_threadpool(premium_lib.grant_user_sync, db, int(user_id), plan)
                core.logger.info(f"🛍️ Sellix webhook: Premium {rec['plan']} for User {user_id}")
            if guild_id:
                rec = await run_in_threadpool(premium_lib.grant_guild_sync, db, int(guild_id), plan)
                core.logger.info(f"🛍️ Sellix webhook: Premium {rec['plan']} for Server {guild_id}")
                
        return {"status": "success"}
    except Exception as e:
        core.logger.error(f"Error handling Sellix webhook: {e}")
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/webhooks/discord")
async def discord_entitlements_webhook(request: Request, db: sqlite3.Connection = Depends(core.get_db)):
    payload = await request.body()
    expected_secret = os.environ.get("DISCORD_ENTITLEMENTS_WEBHOOK_SECRET")
    supplied_secret = request.headers.get("x-dabot-webhook-secret")
    if not expected_secret or not supplied_secret or not hmac.compare_digest(supplied_secret, expected_secret):
        raise HTTPException(status_code=401, detail="Webhook no autorizado")
    try:
        data = json.loads(payload)
        event_type = data.get("type")
        
        entitlement = data.get("data", {}).get("entitlement", {})
        if not entitlement:
            entitlement = data.get("entitlement", {})
            
        if event_type in ["ENTITLEMENT_CREATE", 4]:
            user_id = entitlement.get("user_id")
            guild_id = entitlement.get("guild_id")
            
            cursor = await run_in_threadpool(db.cursor)
            now = datetime.datetime.now()
            expires = now + datetime.timedelta(days=32)
            
            if user_id:
                user_id = int(user_id)
                await run_in_threadpool(cursor.execute, 
                    "INSERT INTO premium_users (user_id, tier, activated_at, expires_at) VALUES (?, 'premium', ?, ?) ON CONFLICT(user_id) DO UPDATE SET expires_at = excluded.expires_at",
                    (user_id, now.isoformat(), expires.isoformat())
                )
                await run_in_threadpool(db.commit)
                core.logger.info(f"👾 Discord native entitlement: Premium granted to User {user_id}")
                
            if guild_id:
                guild_id = int(guild_id)
                await run_in_threadpool(cursor.execute, 
                    "INSERT INTO premium_guilds (guild_id, activated_at, expires_at) VALUES (?, ?, ?) ON CONFLICT(guild_id) DO UPDATE SET expires_at = excluded.expires_at",
                    (guild_id, now.isoformat(), expires.isoformat())
                )
                await run_in_threadpool(db.commit)
                core.logger.info(f"👾 Discord native entitlement: Premium granted to Server {guild_id}")
                
        return {"status": "success"}
    except Exception as e:
        core.logger.error(f"Error handling Discord entitlement webhook: {e}")
        raise HTTPException(status_code=400, detail=str(e))
