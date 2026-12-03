"""Economía del servidor en la dashboard: monedas, tienda, transacciones y juegos.

Movido desde dashboard_server.py. Lo que sigue en el núcleo se usa como core.NOMBRE
(se resuelve en cada llamada, así que los monkeypatch de los tests siguen valiendo).
"""
import json
import sqlite3
import utils.economy as eco
from fastapi import Body, Depends, HTTPException, Query
from starlette.concurrency import run_in_threadpool
from typing import Optional
from fastapi import APIRouter

import dashboard_server as core
from webapp.models import (
    LotteryBuyRequest,
    ShopItemModel,
)

router = APIRouter()

@router.get("/api/guilds/{guild_id}/economy")
async def get_economy_overview(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    """Read-only economy ranking, currency configuration, and shop catalog from Langosta."""
    await core.require_guild_member(user, guild_id)
    def _read():
        gid_str = str(guild_id)
        cfg = eco.get_guild_config(db, gid_str)
        raw_ranking = eco.get_leaderboard(db, gid_str, limit=50)
        ranking = [
            {
                "user_id": str(r["user_id"]),
                "wallet": r["wallet"],
                "balance": r["wallet"],  # backward compatibility
                "bank": r["bank"],
                "total": r["total"],
                "daily_streak": r.get("daily_streak", 0),
                "rank": r.get("rank", idx + 1),
            }
            for idx, r in enumerate(raw_ranking)
        ]
        catalog = eco.get_store_catalog(db, gid_str)
        shop = [
            {
                "id": str(item.get("id", item.get("item_id", ""))),
                "item_name": item.get("name", item.get("item_name", "")),
                "name": item.get("name", item.get("item_name", "")),
                "price": item.get("price", 0),
                "description": item.get("description", ""),
                "category": item.get("category", "general"),
                "icon": item.get("emoji", item.get("icon", "📦")),
                "type": item.get("type", "item"),
            }
            for item in catalog
        ]
        return {
            "guild_id": gid_str,
            "currency_symbol": cfg.currency_symbol,
            "currency_name": cfg.currency_name,
            "currency_singular": cfg.currency_singular,
            "enabled": cfg.enabled,
            "ranking": ranking,
            "shop": shop,
        }

    return await run_in_threadpool(_read)


@router.get("/api/guilds/{guild_id}/economy/settings")
async def get_economy_settings(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    """Retrieve full Langosta economy settings for a guild."""
    await core.require_guild_member(user, guild_id)
    def _read():
        cfg = eco.get_guild_config(db, str(guild_id))
        return {
            "guild_id": str(guild_id),
            "enabled": cfg.enabled,
            "currency_name": cfg.currency_name,
            "currency_singular": cfg.currency_singular,
            "currency_symbol": cfg.currency_symbol,
            "daily_reward": cfg.daily_reward,
            "daily_amount": cfg.daily_reward,  # backward compatibility
            "daily_streak_bonus": cfg.daily_streak_bonus,
            "weekly_reward": cfg.weekly_reward,
            "work_min": cfg.work_min,
            "work_max": cfg.work_max,
            "work_cooldown": cfg.work_cooldown,
            "crime_min": cfg.crime_min,
            "crime_max": cfg.crime_max,
            "crime_cooldown": cfg.crime_cooldown,
            "rob_cooldown": cfg.rob_cooldown,
            "rob_min_target_balance": cfg.rob_min_target_balance,
            "rob_max_percent": cfg.rob_max_percent,
            "market_tax_rate": cfg.market_tax_rate,
            "transfer_tax_rate": cfg.transfer_tax_rate,
            "bank_initial_capacity": cfg.bank_initial_capacity,
            "max_casino_bet": cfg.max_casino_bet,
        }
    return await run_in_threadpool(_read)


@router.post("/api/guilds/{guild_id}/economy/settings")
async def update_economy_settings(guild_id: int, payload: dict = Body(...), user=Depends(core.get_current_user),
                                  db: sqlite3.Connection = Depends(core.get_db)):
    """Update Langosta economy settings with server-side validation."""
    await core._require_manage_guild(user, guild_id, db)
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Payload inválido")

    updates = {}
    if "enabled" in payload:
        updates["enabled"] = core._as_bool(payload["enabled"])
    if "currency_name" in payload:
        updates["currency_name"] = str(payload["currency_name"]).strip()[:32]
    if "currency_singular" in payload:
        updates["currency_singular"] = str(payload["currency_singular"]).strip()[:32]
    if "currency_symbol" in payload:
        updates["currency_symbol"] = str(payload["currency_symbol"]).strip()[:8]
    if "daily_reward" in payload or "daily_amount" in payload:
        updates["daily_reward"] = max(0, int(payload.get("daily_reward", payload.get("daily_amount", 250))))
    if "daily_streak_bonus" in payload:
        updates["daily_streak_bonus"] = max(0, int(payload["daily_streak_bonus"]))
    if "weekly_reward" in payload:
        updates["weekly_reward"] = max(0, int(payload["weekly_reward"]))
    if "work_min" in payload:
        updates["work_min"] = max(0, int(payload["work_min"]))
    if "work_max" in payload:
        updates["work_max"] = max(updates.get("work_min", 0), int(payload["work_max"]))
    if "work_cooldown" in payload:
        updates["work_cooldown"] = max(0, int(payload["work_cooldown"]))
    if "crime_min" in payload:
        updates["crime_min"] = max(0, int(payload["crime_min"]))
    if "crime_max" in payload:
        updates["crime_max"] = max(updates.get("crime_min", 0), int(payload["crime_max"]))
    if "crime_cooldown" in payload:
        updates["crime_cooldown"] = max(0, int(payload["crime_cooldown"]))
    if "rob_cooldown" in payload:
        updates["rob_cooldown"] = max(0, int(payload["rob_cooldown"]))
    if "market_tax_rate" in payload:
        updates["market_tax_rate"] = max(0.0, min(0.5, float(payload["market_tax_rate"])))
    elif "transfer_tax" in payload:
        updates["market_tax_rate"] = max(0.0, min(0.5, float(payload["transfer_tax"])))
    if "bank_initial_capacity" in payload:
        updates["bank_initial_capacity"] = max(1000, int(payload["bank_initial_capacity"]))
    elif "bank_max" in payload:
        updates["bank_initial_capacity"] = max(1000, int(payload["bank_max"]))
    if "max_casino_bet" in payload:
        updates["max_casino_bet"] = max(100, int(payload["max_casino_bet"]))

    def _save():
        cfg = eco.update_guild_config(db, str(guild_id), **updates)
        # Keep legacy economy_settings in sync for compatibility
        try:
            db.execute(
                """INSERT INTO economy_settings (guild_id, currency_name, daily_amount, work_min, work_max)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(guild_id) DO UPDATE SET
                     currency_name = excluded.currency_name,
                     daily_amount = excluded.daily_amount,
                     work_min = excluded.work_min,
                     work_max = excluded.work_max""",
                (guild_id, cfg.currency_name, cfg.daily_reward, cfg.work_min, cfg.work_max)
            )
            if "enabled" in updates:
                row = db.execute("SELECT config_json FROM guild_configs WHERE guild_id = ?", (guild_id,)).fetchone()
                if row and row[0]:
                    import json as _json
                    gc = _json.loads(row[0])
                    if isinstance(gc, dict):
                        gc.setdefault("economy", {})["enabled"] = bool(cfg.enabled)
                        db.execute("UPDATE guild_configs SET config_json = ? WHERE guild_id = ?", (_json.dumps(gc), guild_id))
            db.commit()
        except Exception:
            pass
        return {
            "status": "ok",
            "guild_id": str(guild_id),
            "enabled": cfg.enabled,
            "currency_name": cfg.currency_name,
            "currency_singular": cfg.currency_singular,
            "currency_symbol": cfg.currency_symbol,
            "daily_reward": cfg.daily_reward,
            "daily_amount": cfg.daily_reward,
            "daily_streak_bonus": cfg.daily_streak_bonus,
            "weekly_reward": cfg.weekly_reward,
            "work_min": cfg.work_min,
            "work_max": cfg.work_max,
            "work_cooldown": cfg.work_cooldown,
            "crime_min": cfg.crime_min,
            "crime_max": cfg.crime_max,
            "crime_cooldown": cfg.crime_cooldown,
            "rob_cooldown": cfg.rob_cooldown,
            "market_tax_rate": cfg.market_tax_rate,
            "bank_initial_capacity": cfg.bank_initial_capacity,
            "max_casino_bet": cfg.max_casino_bet,
        }

    return await run_in_threadpool(_save)


@router.post("/api/guilds/{guild_id}/economy/users/{user_id}/balance")
async def adjust_economy_balance(guild_id: int, user_id: int, payload: dict = Body(...),
                                 user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    """Administrative atomic balance adjustment with auditable ledger transaction."""
    await core._require_manage_guild(user, guild_id, db)
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Payload inválido")

    cash_delta = int(payload.get("cash_delta", payload.get("balance_delta", 0)))
    bank_delta = int(payload.get("bank_delta", 0))
    reason = str(payload.get("reason", "Ajuste administrativo desde panel web")).strip()[:200]
    admin_uid = str(user.get("user_id", "admin"))

    if abs(cash_delta) > 100_000_000 or abs(bank_delta) > 100_000_000:
        raise HTTPException(status_code=400, detail="El ajuste excede los límites permitidos.")

    def _adjust():
        try:
            res = eco.modify_balance(
                db,
                guild_id=str(guild_id),
                user_id=str(user_id),
                cash_delta=cash_delta,
                bank_delta=bank_delta,
                source=f"web_admin:{admin_uid}",
                reason=reason,
                allow_negative=False,
            )
            w = res.get("new_wallet", res.get("wallet", 0))
            b = res.get("new_bank", res.get("bank", 0))
            return {
                "status": "ok",
                "user_id": str(user_id),
                "guild_id": str(guild_id),
                "wallet": w,
                "balance": w,  # backward compatibility
                "bank": b,
                "total": res.get("total", w + b),
            }
        except eco.InsufficientFundsError:
            raise HTTPException(status_code=400, detail="El saldo del usuario no puede quedar en negativo.")
        except Exception as e:
            core.logger.error("Error adjusting balance: %s", e, exc_info=True)
            raise HTTPException(status_code=500, detail="Error interno al modificar el saldo.")

    return await run_in_threadpool(_adjust)


@router.get("/api/guilds/{guild_id}/economy/ledger")
async def get_economy_ledger(guild_id: int, user_id: Optional[int] = Query(None),
                             limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                             user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    """Read-only transaction ledger with audit trail and privacy enforcement."""
    await core.require_guild_member(user, guild_id)
    perm_data = await core.get_user_permissions(user, guild_id, db)
    is_staff = perm_data.get("is_admin") or "manage_config" in perm_data.get("permissions", [])
    current_uid = int(user["user_id"])
    target_uid = current_uid if not is_staff else user_id

    def _read():
        cursor = db.cursor()
        if target_uid is not None:
            cursor.execute(
                """SELECT id, guild_id, user_id, delta_wallet, delta_bank, net_delta,
                          new_wallet, new_bank, source, created_at, reference_id
                   FROM economy_transactions
                   WHERE guild_id = ? AND user_id = ?
                   ORDER BY id DESC LIMIT ? OFFSET ?""",
                (str(guild_id), str(target_uid), limit, offset)
            )
        else:
            cursor.execute(
                """SELECT id, guild_id, user_id, delta_wallet, delta_bank, net_delta,
                          new_wallet, new_bank, source, created_at, reference_id
                   FROM economy_transactions
                   WHERE guild_id = ?
                   ORDER BY id DESC LIMIT ? OFFSET ?""",
                (str(guild_id), limit, offset)
            )
        rows = cursor.fetchall()
        return [
            {
                "id": r["id"],
                "guild_id": str(r["guild_id"]),
                "user_id": str(r["user_id"]),
                "delta_wallet": r["delta_wallet"],
                "delta_bank": r["delta_bank"],
                "net_delta": r["net_delta"],
                "new_wallet": r["new_wallet"],
                "new_bank": r["new_bank"],
                "source": r["source"],
                "reference_id": r["reference_id"] or "",
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    transactions = await run_in_threadpool(_read)
    return {"guild_id": str(guild_id), "transactions": transactions, "ledger": transactions, "is_staff": is_staff}


@router.get("/api/guilds/{guild_id}/economy/market")
async def get_economy_market(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    """Active P2P marketplace listings with escrow status."""
    await core.require_guild_member(user, guild_id)
    def _read():
        cursor = db.cursor()
        cursor.execute(
            """SELECT m.id, m.guild_id, m.seller_id, m.item_id,
                      COALESCE(m.qty, m.quantity, 1) as amount,
                      COALESCE(m.price, m.price_per_unit, 0) as price,
                      COALESCE(s.name, m.item_id) as item_name,
                      COALESCE(s.category, 'general') as category,
                      COALESCE(s.emoji, '🏷️') as emoji,
                      m.created_at
               FROM market_listings m
               LEFT JOIN shop_items s ON (m.guild_id = s.guild_id AND m.item_id = s.item_id)
               WHERE m.guild_id = ? AND (m.status IS NULL OR m.status = 'active')
                 AND COALESCE(m.qty, m.quantity, 0) > 0
               ORDER BY m.id DESC LIMIT 50""",
            (str(guild_id),)
        )
        return [
            {
                "id": r["id"],
                "seller_id": str(r["seller_id"]),
                "item_id": str(r["item_id"]),
                "item_name": r["item_name"] or r["item_id"],
                "amount": r["amount"],
                "quantity": r["amount"],
                "price": r["price"],
                "price_per_unit": r["price"],
                "total_price": (r["amount"] or 1) * (r["price"] or 0),
                "category": r["category"],
                "emoji": r["emoji"],
                "created_at": r["created_at"],
            }
            for r in cursor.fetchall()
        ]
    listings = await run_in_threadpool(_read)
    return {"guild_id": str(guild_id), "listings": listings, "market": listings}


@router.get("/api/guilds/{guild_id}/economy/inventory/{user_id}")
async def get_economy_user_inventory(guild_id: int, user_id: int, user=Depends(core.get_current_user),
                                     db: sqlite3.Connection = Depends(core.get_db)):
    """User inventory for a specific guild."""
    await core.require_guild_member(user, guild_id)
    perm_data = await core.get_user_permissions(user, guild_id, db)
    is_staff = perm_data.get("is_admin") or "manage_config" in perm_data.get("permissions", [])
    if int(user["user_id"]) != user_id and not is_staff:
        raise HTTPException(status_code=403, detail="No autorizado para ver inventario ajeno.")

    def _read():
        items = eco.get_user_inventory(db, str(guild_id), str(user_id))
        return items
    items = await run_in_threadpool(_read)
    return {"guild_id": str(guild_id), "user_id": str(user_id), "inventory": items}


@router.get("/api/guilds/{guild_id}/economy/gangs")
async def get_economy_gangs(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    """Active organizations, levels, shared vault funds, and member counts."""
    await core.require_guild_member(user, guild_id)
    def _read():
        cursor = db.cursor()
        cursor.execute(
            """SELECT COALESCE(g.id, g.rowid) as id, g.name, g.tag, g.leader_id, g.level,
                      COALESCE(g.bank, g.balance, 0) as vault,
                      COALESCE(g.bank, g.balance, 0) as vault_balance,
                      COALESCE(g.description, '') as description,
                      g.created_at,
                      (SELECT COUNT(*) FROM gang_members gm WHERE (gm.gang_id = g.id OR gm.gang_id = g.gang_id) AND gm.guild_id = g.guild_id) as member_count
               FROM gangs g
               WHERE g.guild_id = ?
               ORDER BY g.level DESC, vault DESC LIMIT 50""",
            (str(guild_id),)
        )
        return [
            {
                "id": str(r["id"]),
                "name": r["name"],
                "tag": r["tag"],
                "leader_id": str(r["leader_id"]),
                "level": r["level"] or 1,
                "vault": r["vault"] or 0,
                "vault_balance": r["vault_balance"] or 0,
                "description": r["description"],
                "member_count": r["member_count"] or 1,
                "created_at": r["created_at"],
            }
            for r in cursor.fetchall()
        ]
    gangs = await run_in_threadpool(_read)
    return {"guild_id": str(guild_id), "gangs": gangs}


@router.get("/api/guilds/{guild_id}/economy/properties")
async def get_economy_properties(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    """Server properties, real estate levels, rent income, and catalog."""
    await core.require_guild_member(user, guild_id)
    def _read():
        cursor = db.cursor()
        cursor.execute(
            """SELECT p.rowid as id, p.user_id, COALESCE(p.property_id, p.property_type) as property_type,
                      p.level, p.last_collect, p.purchased_at
               FROM properties p
               WHERE p.guild_id = ?
               ORDER BY p.level DESC LIMIT 50""",
            (str(guild_id),)
        )
        catalog = eco.get_property_catalog()
        user_props = []
        for r in cursor.fetchall():
            ptype = r["property_type"]
            meta = catalog.get(ptype, {})
            user_props.append({
                "id": r["id"],
                "owner_id": str(r["user_id"]),
                "property_type": ptype,
                "name": meta.get("name", ptype.capitalize()),
                "level": r["level"] or 1,
                "base_rent": meta.get("base_rent", 0),
                "last_collect": r["last_collect"],
                "purchased_at": r["purchased_at"],
            })
        return {
            "properties": user_props,
            "catalog": [
                {
                    "id": k,
                    "name": v.get("name", k),
                    "base_price": v.get("base_price", 0),
                    "base_rent": v.get("base_rent", 0),
                    "icon": v.get("icon", "🏢"),
                }
                for k, v in catalog.items()
            ]
        }
    data = await run_in_threadpool(_read)
    return {"guild_id": str(guild_id), **data}


@router.get("/api/guilds/{guild_id}/economy/loans")
async def get_economy_loans(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    """Active bank loans and fixed term deposits."""
    await core.require_guild_member(user, guild_id)
    perm_data = await core.get_user_permissions(user, guild_id, db)
    is_staff = perm_data.get("is_admin") or "manage_config" in perm_data.get("permissions", [])
    current_uid = int(user["user_id"])

    def _read():
        cursor = db.cursor()
        if is_staff:
            cursor.execute(
                """SELECT id, user_id, principal,
                          COALESCE(owed, total_due, principal) as owed,
                          COALESCE(paid_amount, 0) as paid_amount,
                          COALESCE(rate, interest_rate, 0.05) as rate,
                          COALESCE(due_at, due_date, 0) as due_at,
                          COALESCE(status, 'active') as status,
                          COALESCE(taken_at, created_at, 0) as created_at
                   FROM loans WHERE guild_id = ? ORDER BY id DESC LIMIT 50""",
                (str(guild_id),)
            )
        else:
            cursor.execute(
                """SELECT id, user_id, principal,
                          COALESCE(owed, total_due, principal) as owed,
                          COALESCE(paid_amount, 0) as paid_amount,
                          COALESCE(rate, interest_rate, 0.05) as rate,
                          COALESCE(due_at, due_date, 0) as due_at,
                          COALESCE(status, 'active') as status,
                          COALESCE(taken_at, created_at, 0) as created_at
                   FROM loans WHERE guild_id = ? AND user_id = ? ORDER BY id DESC LIMIT 50""",
                (str(guild_id), str(current_uid))
            )
        loans = [
            {
                "id": r["id"],
                "borrower_id": str(r["user_id"]),
                "principal": r["principal"],
                "owed": r["owed"],
                "paid_amount": r["paid_amount"],
                "rate": r["rate"],
                "due_at": r["due_at"],
                "status": r["status"],
                "created_at": r["created_at"],
            }
            for r in cursor.fetchall()
        ]

        if is_staff:
            cursor.execute(
                """SELECT id, user_id, COALESCE(principal, amount, 0) as amount,
                          COALESCE(term_days, plan_days, 7) as term_days,
                          COALESCE(interest_rate, 0.05) as interest_rate,
                          COALESCE(mature_at, ends_at, 0) as mature_at,
                          COALESCE(claimed, 0) as claimed,
                          COALESCE(status, 'active') as status
                   FROM bank_fixed_deposits WHERE guild_id = ? ORDER BY id DESC LIMIT 50""",
                (str(guild_id),)
            )
        else:
            cursor.execute(
                """SELECT id, user_id, COALESCE(principal, amount, 0) as amount,
                          COALESCE(term_days, plan_days, 7) as term_days,
                          COALESCE(interest_rate, 0.05) as interest_rate,
                          COALESCE(mature_at, ends_at, 0) as mature_at,
                          COALESCE(claimed, 0) as claimed,
                          COALESCE(status, 'active') as status
                   FROM bank_fixed_deposits WHERE guild_id = ? AND user_id = ? ORDER BY id DESC LIMIT 50""",
                (str(guild_id), str(current_uid))
            )
        deposits = [
            {
                "id": r["id"],
                "user_id": str(r["user_id"]),
                "amount": r["amount"],
                "term_days": r["term_days"],
                "interest_rate": r["interest_rate"],
                "mature_at": r["mature_at"],
                "claimed": bool(r["claimed"]),
                "status": r["status"],
            }
            for r in cursor.fetchall()
        ]
        return {"loans": loans, "deposits": deposits, "fixed_deposits": deposits}

    data = await run_in_threadpool(_read)
    return {"guild_id": str(guild_id), **data}


@router.get("/api/guilds/{guild_id}/economy/trading")
async def get_economy_trading(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    """Simulated internal asset prices and registered cryptocurrency miner rigs."""
    await core.require_guild_member(user, guild_id)
    def _read():
        assets = eco.get_market_assets(db, str(guild_id))
        cursor = db.cursor()
        cursor.execute(
            """SELECT rowid as id, user_id, COALESCE(rig_tier, miner_type, 'basic') as rig_type,
                      COALESCE(miner_type, 'basic') as miner_model,
                      COALESCE(target_asset, 'LOBSTER') as target_asset,
                      COALESCE(total_mined, 0) as total_mined,
                      COALESCE(hashrate, 10) as hashrate,
                      last_claim as last_mined_at,
                      last_claim
               FROM crypto_miners WHERE guild_id = ? ORDER BY rowid DESC LIMIT 25""",
            (str(guild_id),)
        )
        miners = [
            {
                "id": r["id"],
                "user_id": str(r["user_id"]),
                "rig_type": r["rig_type"],
                "miner_model": r["miner_model"],
                "hashrate": r["hashrate"],
                "target_asset": r["target_asset"],
                "total_mined": r["total_mined"],
                "last_claim": r["last_claim"],
                "last_mined_at": r["last_mined_at"],
            }
            for r in cursor.fetchall()
        ]
        return {
            "assets": [
                {
                    "asset_id": a.get("asset_id", a.get("symbol", "")),
                    "name": a.get("name", ""),
                    "symbol": a.get("symbol", ""),
                    "current_price": a.get("current_price", a.get("previous_price", 100)),
                    "type": a.get("type", a.get("asset_type", "crypto")),
                    "is_simulated": True,
                }
                for a in assets
            ],
            "miners": miners,
        }
    data = await run_in_threadpool(_read)
    return {"guild_id": str(guild_id), **data}


@router.get("/api/guilds/{guild_id}/economy/casino")
async def get_economy_casino(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    """Progressive casino jackpot pot and active multiplayer tables."""
    await core.require_guild_member(user, guild_id)
    def _read():
        jackpot = eco.get_or_init_jackpot(db, str(guild_id))
        cursor = db.cursor()
        cursor.execute(
            """SELECT id, game_type, host_id, rival_id, bet_amount, state, expires_at, created_at
               FROM casino_active_tables
               WHERE guild_id = ?
               ORDER BY id DESC LIMIT 20""",
            (str(guild_id),)
        )
        active_tables = [
            {
                "id": r["id"],
                "game_type": r["game_type"],
                "host_id": str(r["host_id"]),
                "rival_id": str(r["rival_id"]) if r["rival_id"] else None,
                "bet_amount": r["bet_amount"],
                "state": r["state"],
                "expires_at": r["expires_at"],
                "created_at": r["created_at"],
            }
            for r in cursor.fetchall()
        ]
        return {"jackpot_pool": jackpot, "jackpot": jackpot, "active_tables": active_tables}
    data = await run_in_threadpool(_read)
    return {"guild_id": str(guild_id), **data}


@router.get("/api/guilds/{guild_id}/economy/pets")
async def get_economy_pets(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    """Registered pets in the guild and species catalog."""
    await core.require_guild_member(user, guild_id)
    def _read():
        cursor = db.cursor()
        cursor.execute(
            """SELECT id, user_id, species_id, species_name, nickname, level, experience, hp, attack, defense, speed, is_active
               FROM user_pets
               WHERE guild_id = ?
               ORDER BY level DESC, experience DESC LIMIT 50""",
            (str(guild_id),)
        )
        pets = [
            {
                "id": r["id"],
                "user_id": str(r["user_id"]),
                "owner_id": str(r["user_id"]),
                "name": r["nickname"] or r["species_name"],
                "species_id": r["species_id"],
                "species": r["species_name"],
                "species_name": r["species_name"],
                "nickname": r["nickname"] or r["species_name"],
                "level": r["level"],
                "hp": r["hp"],
                "attack": r["attack"],
                "defense": r["defense"],
                "speed": r["speed"],
                "is_active": bool(r["is_active"]),
            }
            for r in cursor.fetchall()
        ]
        species_dict = getattr(eco, "SPECIES_CATALOG", None)
        if not species_dict:
            try:
                from utils.economy.pets import SPECIES_CATALOG as _sc
                species_dict = _sc
            except Exception:
                species_dict = {}
        catalog = [
            {
                "id": k,
                "name": v.get("name", k),
                "tier": v.get("tier", "common"),
                "emoji": v.get("emoji", "🐾"),
                "catch_rate": v.get("catch_rate", 0.5),
            }
            for k, v in species_dict.items()
        ]
        return {"pets": pets, "species_catalog": catalog}
    data = await run_in_threadpool(_read)
    return {"guild_id": str(guild_id), **data}


@router.get("/api/guilds/{guild_id}/economy/missions")
async def get_economy_missions(guild_id: int, user=Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    """User active missions and server achievements catalog."""
    await core.require_guild_member(user, guild_id)
    current_uid = str(user["user_id"])
    def _read():
        cursor = db.cursor()
        cursor.execute(
            """SELECT id, user_id, mission_id, title, description, objective_type,
                      target_amount, current_amount, reward_cash, reward_item, claimed, expires_at
               FROM user_missions
               WHERE guild_id = ? AND user_id = ?
               ORDER BY claimed ASC, id DESC LIMIT 20""",
            (str(guild_id), current_uid)
        )
        missions = [
            {
                "id": r["id"],
                "user_id": str(r["user_id"]),
                "mission_id": r["mission_id"],
                "title": r["title"],
                "description": r["description"],
                "objective_type": r["objective_type"],
                "target_amount": r["target_amount"],
                "current_amount": r["current_amount"],
                "reward_cash": r["reward_cash"],
                "reward_item": r["reward_item"],
                "claimed": bool(r["claimed"]),
                "expires_at": r["expires_at"],
            }
            for r in cursor.fetchall()
        ]
        achievements_dict = getattr(eco, "ACHIEVEMENTS_CATALOG", None)
        if not achievements_dict:
            try:
                from utils.economy.missions import ACHIEVEMENTS_CATALOG as _ac
                achievements_dict = _ac
            except Exception:
                achievements_dict = {}
        achievements = [
            {
                "id": k,
                "name": v.get("title", v.get("name", k)),
                "title": v.get("title", v.get("name", k)),
                "description": v.get("description", v.get("desc", "")),
                "desc": v.get("description", v.get("desc", "")),
                "reward": v.get("reward", 500),
                "icon": v.get("icon", "🏆"),
            }
            for k, v in achievements_dict.items()
        ]
        return {"user_missions": missions, "missions": missions, "achievements_catalog": achievements, "achievements": achievements}
    data = await run_in_threadpool(_read)
    return {"guild_id": str(guild_id), **data}


@router.get("/api/guilds/{guild_id}/economy/lottery")
async def get_guild_lottery(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    gid = int(guild_id)
    await core.require_guild_member(user, gid)

    def _read_lottery():
        cur = db.cursor()
        cur.execute("SELECT pot, last_draw FROM lottery WHERE guild_id = ?", (str(gid),))
        row = cur.fetchone()
        cur.execute("SELECT inventory, wallet FROM economy WHERE guild_id = ? AND user_id = ?", (str(gid), str(user["user_id"])))
        return row, cur.fetchone()

    row, erow = await run_in_threadpool(_read_lottery)
    pot = row["pot"] if row else 0
    user_tickets = 0
    balance = 0
    if erow:
        inv = json.loads(erow["inventory"] or "{}")
        user_tickets = inv.get("boleto", 0)
        balance = erow["wallet"] or 0
    return {
        "pot": pot,
        "ticket_price": 200,
        "max_tickets": 10,
        "user_tickets": user_tickets,
        "user_balance": balance,
        "draw_schedule": "Todos los domingos a las 20:00 CEST"
    }


@router.post("/api/guilds/{guild_id}/economy/lottery/buy")
async def buy_guild_lottery_tickets(guild_id: int, req: LotteryBuyRequest, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    gid = int(guild_id)
    await core.require_guild_member(user, gid)
    uid = str(user["user_id"])
    total_cost = req.amount * 200

    def _buy():
        # Transacción con bloqueo de escritura: dos compras a la vez no pueden gastar el mismo saldo.
        cur = db.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            cur.execute("SELECT wallet, inventory FROM economy WHERE guild_id = ? AND user_id = ?", (str(gid), uid))
            erow = cur.fetchone()
            if not erow:
                raise HTTPException(status_code=400, detail="No tienes perfil de economía en este servidor. ¡Usa /daily o /work primero!")
            balance = erow["wallet"] or 0
            inv = json.loads(erow["inventory"] or "{}")
            curr_tickets = inv.get("boleto", 0)
            if curr_tickets + req.amount > 10:
                raise HTTPException(status_code=400, detail=f"No puedes poseer más de 10 boletos (ya tienes {curr_tickets}).")
            if balance < total_cost:
                raise HTTPException(status_code=400, detail=f"Saldo insuficiente. Necesitas {total_cost:,} 🪙 (tienes {balance:,} 🪙).")
            inv["boleto"] = curr_tickets + req.amount
            cur.execute("UPDATE economy SET wallet = wallet - ?, inventory = ? WHERE guild_id = ? AND user_id = ?",
                        (total_cost, json.dumps(inv), str(gid), uid))
            cur.execute("INSERT INTO lottery (guild_id, pot, last_draw) VALUES (?, ?, 0) ON CONFLICT(guild_id) DO UPDATE SET pot = pot + ?",
                        (str(gid), total_cost, total_cost))
            db.commit()
            return inv, balance - total_cost
        except BaseException:
            db.rollback()
            raise

    inv, new_balance = await run_in_threadpool(_buy)
    return {
        "ok": True,
        "bought": req.amount,
        "total_tickets": inv["boleto"],
        "new_balance": new_balance,
        "message": f"¡Has comprado {req.amount} boleto(s) de lotería con éxito!"
    }


@router.get("/api/guilds/{guild_id}/shop")
async def api_get_guild_shop(guild_id: int, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    def _read_shop():
        cursor = db.cursor()
        cursor.execute("""
            SELECT item_name, price, description
            FROM guild_shop
            WHERE guild_id = ?
            ORDER BY price ASC
        """, (guild_id,))
        rows = cursor.fetchall()
        if rows:
            return rows, True
        try:
            cursor.execute("SELECT item_name, price, description FROM shop ORDER BY price ASC LIMIT 10")
            return cursor.fetchall(), False
        except Exception:
            return [], False

    rows, is_custom = await run_in_threadpool(_read_shop)

    items = []
    for r in rows:
        items.append({
            "name": r[0],
            "price": r[1],
            "description": r[2] or ("Sin descripción." if is_custom else "Artículo estándar del sistema."),
            "is_custom": is_custom,
        })

    return {"status": "ok", "guild_id": str(guild_id), "shop": items, "total": len(items)}


@router.post("/api/guilds/{guild_id}/shop/items")
async def api_add_shop_item(guild_id: int, payload: ShopItemModel, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "manage_economy" not in perm_data["permissions"]:
        raise HTTPException(status_code=403, detail="No tienes permisos para gestionar la tienda del servidor.")

    name = (payload.item_name or payload.name or "").strip()
    if not name or len(name) < 2 or len(name) > 60:
        raise HTTPException(status_code=400, detail="El nombre del artículo debe tener entre 2 y 60 caracteres.")
    if payload.price <= 0:
        raise HTTPException(status_code=400, detail="El precio debe ser un número positivo.")

    def _save_shop_item():
        db.execute("""
            INSERT INTO guild_shop (guild_id, item_name, price, description)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id, item_name) DO UPDATE SET
                price = excluded.price,
                description = excluded.description
        """, (guild_id, name, payload.price, payload.description or ""))
        db.commit()
        core.log_web_audit(db, guild_id, "shop_item_upsert", user["user_id"], f"Artículo '{name}' añadido/modificado por {payload.price} langostitas")

    await run_in_threadpool(_save_shop_item)
    return {"status": "success", "message": f"Artículo '{name}' guardado correctamente en la tienda."}


@router.delete("/api/guilds/{guild_id}/shop/items/{item_name}")
async def api_delete_shop_item(guild_id: int, item_name: str, user = Depends(core.get_current_user), db: sqlite3.Connection = Depends(core.get_db)):
    perm_data = await core.get_user_permissions(user, guild_id, db)
    if not perm_data["is_admin"] and "manage_economy" not in perm_data["permissions"]:
        raise HTTPException(status_code=403, detail="No tienes permisos para gestionar la tienda del servidor.")

    def _delete_shop_item():
        cursor = db.execute("DELETE FROM guild_shop WHERE guild_id = ? AND item_name = ?", (guild_id, item_name))
        deleted = cursor.rowcount
        db.commit()
        if deleted:
            core.log_web_audit(db, guild_id, "shop_item_delete", user["user_id"], f"Artículo '{item_name}' eliminado de la tienda")
        return deleted

    deleted = await run_in_threadpool(_delete_shop_item)

    if deleted == 0:
        raise HTTPException(status_code=404, detail="Artículo no encontrado en la tienda de este servidor.")

    return {"status": "success", "message": f"Artículo '{item_name}' eliminado correctamente."}
