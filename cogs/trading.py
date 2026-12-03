"""
cogs/trading.py - Simulated Financial Exchange Cog for DaBot.
Provides 25 simulated assets (cryptos, precious metals, equities), stochastic price simulation,
Unicode sparklines, portfolio tracking, corporate dividends, and market shock events.
"""

from __future__ import annotations

import datetime
from datetime import timezone
import json
import logging
import math
import random
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from utils.economy_db import EconomyDB
from utils.economy.cog_guards import EconomyCogMixin

logger = logging.getLogger("Dabot.Trading")

SPARK_CHARS = [" ", "▂", "▃", "▄", "▅", "▆", "▇", "█"]

# 25-Asset initial universe
DEFAULT_ASSETS = [
    # Cryptocurrencies (8)
    {"asset_id": "btc", "name": "Bitcoin", "symbol": "BTC", "type": "cripto", "price": 90000.0},
    {"asset_id": "eth", "name": "Ethereum", "symbol": "ETH", "type": "cripto", "price": 3400.0},
    {"asset_id": "sol", "name": "Solana", "symbol": "SOL", "type": "cripto", "price": 175.0},
    {"asset_id": "xrp", "name": "XRP", "symbol": "XRP", "type": "cripto", "price": 2.5},
    {"asset_id": "ada", "name": "Cardano", "symbol": "ADA", "type": "cripto", "price": 0.8},
    {"asset_id": "doge", "name": "Dogecoin", "symbol": "DOGE", "type": "cripto", "price": 0.18},
    {"asset_id": "dot", "name": "Polkadot", "symbol": "DOT", "type": "cripto", "price": 7.5},
    {"asset_id": "link", "name": "Chainlink", "symbol": "LINK", "type": "cripto", "price": 18.0},
    # Precious Metals (4)
    {"asset_id": "oro", "name": "Oro (Oz)", "symbol": "ORO", "type": "metal", "price": 2550.0},
    {"asset_id": "plata", "name": "Plata (Oz)", "symbol": "PLATA", "type": "metal", "price": 32.0},
    {"asset_id": "platino", "name": "Platino (Oz)", "symbol": "PLATINO", "type": "metal", "price": 1020.0},
    {"asset_id": "paladio", "name": "Paladio (Oz)", "symbol": "PALADIO", "type": "metal", "price": 980.0},
    # Equities / Companies (13)
    {"asset_id": "aapl", "name": "Apple Inc.", "symbol": "AAPL", "type": "empresa", "price": 230.0},
    {"asset_id": "nvda", "name": "NVIDIA Corp.", "symbol": "NVDA", "type": "empresa", "price": 130.0},
    {"asset_id": "tsla", "name": "Tesla Inc.", "symbol": "TSLA", "type": "empresa", "price": 220.0},
    {"asset_id": "msft", "name": "Microsoft Corp.", "symbol": "MSFT", "type": "empresa", "price": 410.0},
    {"asset_id": "nexo", "name": "Nexo Corp", "symbol": "NEXO", "type": "empresa", "price": 650.0},
    {"asset_id": "amzn", "name": "Amazon.com Inc.", "symbol": "AMZN", "type": "empresa", "price": 185.0},
    {"asset_id": "googl", "name": "Alphabet Inc.", "symbol": "GOOGL", "type": "empresa", "price": 165.0},
    {"asset_id": "meta", "name": "Meta Platforms Inc.", "symbol": "META", "type": "empresa", "price": 510.0},
    {"asset_id": "dis", "name": "The Walt Disney Co.", "symbol": "DIS", "type": "empresa", "price": 95.0},
    {"asset_id": "amd", "name": "AMD Inc.", "symbol": "AMD", "type": "empresa", "price": 165.0},
    {"asset_id": "nflx", "name": "Netflix Inc.", "symbol": "NFLX", "type": "empresa", "price": 680.0},
    {"asset_id": "orcl", "name": "Oracle Corp.", "symbol": "ORCL", "type": "empresa", "price": 175.0},
    {"asset_id": "mcd", "name": "McDonald's Corp.", "symbol": "MCD", "type": "empresa", "price": 295.0},
]

# Daily dividend yield rates
COMPANY_DIVIDEND_RATES = {
    "nexo": {"rate": 0.030, "name": "Nexo Corp", "symbol": "NEXO"},
    "tsla": {"rate": 0.025, "name": "Tesla Inc.", "symbol": "TSLA"},
    "nvda": {"rate": 0.022, "name": "NVIDIA Corp.", "symbol": "NVDA"},
    "meta": {"rate": 0.020, "name": "Meta Platforms Inc.", "symbol": "META"},
    "amd": {"rate": 0.020, "name": "AMD Inc.", "symbol": "AMD"},
    "msft": {"rate": 0.019, "name": "Microsoft Corp.", "symbol": "MSFT"},
    "aapl": {"rate": 0.018, "name": "Apple Inc.", "symbol": "AAPL"},
    "orcl": {"rate": 0.018, "name": "Oracle Corp.", "symbol": "ORCL"},
    "amzn": {"rate": 0.017, "name": "Amazon.com Inc.", "symbol": "AMZN"},
    "googl": {"rate": 0.016, "name": "Alphabet Inc.", "symbol": "GOOGL"},
    "nflx": {"rate": 0.016, "name": "Netflix Inc.", "symbol": "NFLX"},
    "dis": {"rate": 0.015, "name": "The Walt Disney Co.", "symbol": "DIS"},
    "mcd": {"rate": 0.014, "name": "McDonald's Corp.", "symbol": "MCD"},
}

MARKET_EVENT_DEFINITIONS = [
    {"title": "Adopción institucional cripto", "description": "Grandes fondos anuncian nuevas compras de activos digitales.", "sentiment": "positive", "impact": 0.10, "target": "cripto", "label": "criptomonedas"},
    {"title": "Regulación favorable", "description": "Varios países preparan un marco claro para operar con criptomonedas.", "sentiment": "positive", "impact": 0.08, "target": "cripto", "label": "criptomonedas"},
    {"title": "Fiebre de las memecoins", "description": "La comunidad se lanza a comprar activos especulativos y contagia al mercado cripto.", "sentiment": "positive", "impact": 0.07, "target": "cripto", "label": "criptomonedas"},
    {"title": "Demanda industrial de metales", "description": "La fabricación mundial aumenta sus pedidos de materias primas.", "sentiment": "positive", "impact": 0.06, "target": "metal", "label": "metales"},
    {"title": "Boom tecnológico", "description": "Nuevos avances en IA disparan las expectativas del sector tecnológico.", "sentiment": "positive", "impact": 0.07, "target": "empresa", "label": "acciones"},
    {"title": "Rally de Nexo Corp", "description": "La comunidad anuncia una expansión y los inversores se vuelcan con NEXO.", "sentiment": "positive", "impact": 0.14, "target": "all", "label": "mercado completo"},
    {"title": "Fallo en un gran exchange", "description": "Un incidente de seguridad provoca ventas rápidas en los activos digitales.", "sentiment": "negative", "impact": -0.11, "target": "cripto", "label": "criptomonedas"},
    {"title": "Restricción minera global", "description": "Suben los costes energéticos y los mineros liquidan parte de sus reservas.", "sentiment": "negative", "impact": -0.09, "target": "cripto", "label": "criptomonedas"},
    {"title": "Recesión corporativa", "description": "Los analistas rebajan sus previsiones y las empresas sufren una ola de ventas.", "sentiment": "negative", "impact": -0.07, "target": "empresa", "label": "acciones"},
    {"title": "Crisis de materias primas", "description": "La demanda industrial cae y los metales pierden atractivo temporalmente.", "sentiment": "negative", "impact": -0.06, "target": "metal", "label": "metales"},
    {"title": "Pánico de mercado", "description": "Una cadena de rumores hace que los inversores reduzcan posiciones en todos los sectores.", "sentiment": "negative", "impact": -0.08, "target": "all", "label": "mercado completo"},
]


def render_sparkline(history: list[float]) -> str:
    """Render a Unicode sparkline from a price history array."""
    if not history or len(history) < 2:
        return "——"
    low = min(history)
    high = max(history)
    rng = high - low or 1.0
    res = []
    for val in history:
        idx = int(math.floor(((val - low) / rng) * (len(SPARK_CHARS) - 1)))
        idx = max(0, min(len(SPARK_CHARS) - 1, idx))
        res.append(SPARK_CHARS[idx])
    return "".join(res)


class Trading(EconomyCogMixin, commands.Cog):
    """Simulated Financial Exchange, Cryptos, Metals, Equities and Dividends."""

    economy_module_label = "trading"

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.eco = EconomyDB(bot.db)
        self.active_event: Optional[dict] = None
        self.active_event_expires: float = 0.0
        self.active_event_applied: bool = False
        # Chat Sentiment & Volume tracking per asset
        self.sentiment_scores: dict[str, float] = {}  # asset_id -> cumulative sentiment shock
        self.chat_mentions_window: dict[str, int] = {}  # asset_id -> count in current tick window

    async def cog_load(self):
        # Seed asset_prices if empty
        await self._seed_assets_if_empty()
        # Start background loops
        if not self.price_tick.is_running():
            self.price_tick.start()
        if not self.dividend_loop.is_running():
            self.dividend_loop.start()

    def cog_unload(self):
        if self.price_tick.is_running():
            self.price_tick.cancel()
        if self.dividend_loop.is_running():
            self.dividend_loop.cancel()

    async def _seed_assets_if_empty(self):
        """Seed the 25 standard financial assets if asset_prices is empty."""
        count_row = await self.bot.db.fetch("SELECT COUNT(*) FROM asset_prices")
        count = count_row[0] if count_row else 0
        if count == 0:
            now_ms = int(datetime.datetime.now(timezone.utc).timestamp() * 1000)
            for a in DEFAULT_ASSETS:
                await self.bot.db.execute(
                    """INSERT OR IGNORE INTO asset_prices
                       (asset_id, name, symbol, type, current_price, open_24h_price, high_24h_price, low_24h_price, history, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    a["asset_id"], a["name"], a["symbol"], a["type"],
                    a["price"], a["price"], a["price"], a["price"],
                    json.dumps([a["price"]]), now_ms
                )
            logger.info(f"Seeded {len(DEFAULT_ASSETS)} financial assets into asset_prices.")

    def get_current_market_event(self) -> Optional[dict]:
        """Return active market shock event if not expired."""
        now = datetime.datetime.now(timezone.utc).timestamp()
        if self.active_event and now < self.active_event_expires:
            return self.active_event
        self.active_event = None
        return None

    # =========================================================================
    # Background Price Simulation Task (Every 5 minutes)
    # =========================================================================

    @tasks.loop(minutes=5)
    async def price_tick(self):
        """Stochastic financial simulation: price shocks, volatility ticks, and sparklines."""
        try:
            now_ms = int(datetime.datetime.now(timezone.utc).timestamp() * 1000)
            now_sec = now_ms / 1000.0

            # 10% chance to trigger random market event
            event = self.get_current_market_event()
            if not event and random.random() < 0.10:
                ev_def = random.choice(MARKET_EVENT_DEFINITIONS)
                self.active_event = ev_def
                self.active_event_expires = now_sec + (10 * 60)  # 10 mins
                self.active_event_applied = False
                event = self.active_event

            rows = await self.bot.db.fetch_all(
                """SELECT asset_id, name, symbol, type, current_price,
                          open_24h_price, high_24h_price, low_24h_price, history, updated_at
                   FROM asset_prices"""
            )

            for r in rows:
                asset_id, name, symbol, a_type, current_price, open_24h, high_24h, low_24h, hist_json, updated_at = r

                # Volatility by asset class
                vol = 0.015
                if a_type == "cripto":
                    vol = 0.035
                elif a_type == "metal":
                    vol = 0.008
                elif a_type == "empresa":
                    vol = 0.020

                # Event shock impact
                shock = 0.0
                if event and not self.active_event_applied:
                    if event["target"] == "all" or event["target"] == a_type:
                        shock = event["impact"]

                # Chat Sentiment shock impact (bounded between -0.06 and +0.06)
                chat_sent = max(-0.06, min(0.06, self.sentiment_scores.get(asset_id, 0.0)))

                change_pct = (random.random() - 0.49) * vol + shock + chat_sent
                new_price = max(0.01, round(current_price * (1.0 + change_pct), 4))

                # Update rolling 20-entry price history
                try:
                    hist = json.loads(hist_json) if hist_json else []
                except Exception:
                    hist = []
                hist.append(new_price)
                if len(hist) > 20:
                    hist = hist[-20:]

                high = max(high_24h or new_price, new_price)
                low = min(low_24h or new_price, new_price)

                # Reset 24h open if more than 24 hours passed
                open_p = open_24h
                if (now_ms - updated_at) > (24 * 3600 * 1000):
                    open_p = new_price

                await self.bot.db.execute(
                    """UPDATE asset_prices
                       SET current_price = ?, open_24h_price = ?, high_24h_price = ?,
                           low_24h_price = ?, history = ?, updated_at = ?
                       WHERE asset_id = ?""",
                    new_price, open_p, high, low, json.dumps(hist), now_ms, asset_id
                )

            # Natural decay on chat sentiment and clear window counts
            for a_id in list(self.sentiment_scores.keys()):
                self.sentiment_scores[a_id] *= 0.5  # 50% decay per 5min tick
                if abs(self.sentiment_scores[a_id]) < 0.001:
                    del self.sentiment_scores[a_id]
            self.chat_mentions_window.clear()

            if event and not self.active_event_applied:
                self.active_event_applied = True

        except Exception as e:
            logger.error(f"Error in price_tick task: {e}")

    @price_tick.before_loop
    async def before_price_tick(self):
        await self.bot.wait_until_ready()

    # =========================================================================
    # Background Dividends Task (Daily 12:00 Check)
    # =========================================================================

    @tasks.loop(minutes=30)
    async def dividend_loop(self):
        """Distribute corporate dividends daily at 12:00 UTC to equity holders."""
        try:
            now = datetime.datetime.now(timezone.utc)
            # Only trigger between 12:00 and 13:00 UTC
            if now.hour != 12:
                return

            date_key = now.strftime("%Y-%m-%d")

            # Check distinct guilds
            guild_rows = await self.bot.db.fetch_all("SELECT DISTINCT guild_id FROM user_portfolio")
            for g_row in guild_rows:
                guild_id = g_row[0]

                # Check if already distributed today
                check = await self.bot.db.fetch(
                    "SELECT 1 FROM daily_dividends_log WHERE date_key = ? AND guild_id = ?",
                    date_key, guild_id
                )
                if check:
                    continue

                # Query all equity holdings for this guild
                holdings = await self.bot.db.fetch_all(
                    """SELECT up.user_id, up.asset_id, up.amount, ap.current_price
                       FROM user_portfolio up
                       JOIN asset_prices ap ON up.asset_id = ap.asset_id
                       WHERE up.guild_id = ? AND up.amount > 0.0001 AND ap.type = 'empresa'""",
                    guild_id
                )

                if not holdings:
                    continue

                user_payouts: dict[int, float] = {}
                for u_id, a_id, amount, price in holdings:
                    rate_info = COMPANY_DIVIDEND_RATES.get(a_id)
                    if not rate_info:
                        continue
                    val = amount * price
                    div_coins = math.floor(val * rate_info["rate"])
                    if div_coins > 0:
                        user_payouts[u_id] = user_payouts.get(u_id, 0) + div_coins

                total_distributed = 0
                recipients = 0
                for u_id, coins in user_payouts.items():
                    if coins > 0:
                        # Deposit directly to bank
                        await self.eco.modify_balance(
                            guild_id, u_id, cash_delta=0, bank_delta=coins, source="daily_dividend"
                        )
                        total_distributed += coins
                        recipients += 1

                now_ms = int(now.timestamp() * 1000)
                await self.bot.db.execute(
                    """INSERT OR IGNORE INTO daily_dividends_log
                       (date_key, guild_id, total_distributed, recipients_count, paid_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    date_key, guild_id, total_distributed, recipients, now_ms
                )
                logger.info(
                    f"Distributed {total_distributed:,} 🪙 in dividends to {recipients} investors in guild {guild_id}."
                )

        except Exception as e:
            logger.error(f"Error in dividend_loop: {e}")

    @dividend_loop.before_loop
    async def before_dividend_loop(self):
        await self.bot.wait_until_ready()

    # =========================================================================
    # Slash / Hybrid Group: /trading
    # =========================================================================

    @commands.hybrid_group(name="trading", description="📈 Simulador de mercado financiero, activos, cartera y dividendos.")
    async def trading(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            await self.trading_mercado(ctx)

    # -------------------------------------------------------------------------
    # 1. /trading mercado
    # -------------------------------------------------------------------------
    @trading.command(name="mercado", description="Ver cotizaciones actuales del mercado financiero.")
    async def trading_mercado(self, ctx: commands.Context):
        assets = await self.eco.get_asset_prices()
        if not assets:
            await self._seed_assets_if_empty()
            assets = await self.eco.get_asset_prices()

        embed = discord.Embed(
            title="📈 Dabot Exchange · Mercado Financiero",
            description="Cotizaciones en vivo simuladas. Fluctúan dinámicamente con deriva estocástica.",
            color=discord.Color.from_rgb(88, 101, 242),
            timestamp=datetime.datetime.now(timezone.utc),
        )

        event = self.get_current_market_event()
        if event:
            icon = "📈" if event["sentiment"] == "positive" else "📉"
            sign = "+" if event["impact"] >= 0 else ""
            rem_sec = max(0, int(self.active_event_expires - datetime.datetime.now(timezone.utc).timestamp()))
            embed.add_field(
                name=f"{icon} Evento Activo: {event['title']}",
                value=(
                    f"{event['description']}\n"
                    f"Impacto: **{sign}{event['impact'] * 100:.0f}%** en {event['label']}. "
                    f"Expira en `{rem_sec // 60}m {rem_sec % 60}s`."
                ),
                inline=False,
            )

        groups = {
            "🪙 Criptomonedas": [a for a in assets if a["type"] == "cripto"],
            "🥇 Materias Primas": [a for a in assets if a["type"] == "metal"],
            "🏢 Acciones de Empresas": [a for a in assets if a["type"] == "empresa"],
        }

        for title, a_list in groups.items():
            if not a_list:
                continue
            lines = []
            for a in a_list:
                spark = render_sparkline(a.get("history", []))
                open_p = a.get("open_24h_price", a["current_price"]) or a["current_price"]
                diff = ((a["current_price"] - open_p) / open_p) * 100.0 if open_p > 0 else 0.0
                sign = "+" if diff >= 0 else ""
                color_emoji = "🟢" if diff >= 0 else "🔴"
                price_fmt = f"{a['current_price']:,.2f}" if a["current_price"] < 100 else f"{a['current_price']:,.0f}"

                lines.append(
                    f"**{a['symbol']}** (`{a['name']}`): **{price_fmt} 🪙** {color_emoji} `{sign}{diff:.2f}%`\n"
                    f"`[{spark}]`"
                )

            # Chunk into fields of max 7 items
            chunk_size = 7
            for i in range(0, len(lines), chunk_size):
                chunk = lines[i : i + chunk_size]
                field_title = title if i == 0 else f"{title} (cont.)"
                embed.add_field(name=field_title, value="\n\n".join(chunk), inline=False)

        embed.set_footer(text="Compra con /trading comprar · Vende con /trading vender")
        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # 2. /trading comprar
    # -------------------------------------------------------------------------
    @trading.command(name="comprar", description="Comprar un activo financiero con monedas.")
    @app_commands.describe(
        activo="Símbolo o ID del activo financiero",
        monedas="Cantidad total de monedas a invertir",
        unidades="O número exacto de unidades del activo a comprar",
    )
    async def trading_comprar(
        self, ctx: commands.Context, activo: str, monedas: Optional[int] = None, unidades: Optional[float] = None
    ):
        gid = ctx.guild.id
        uid = ctx.author.id

        if not monedas and not unidades:
            await ctx.send("❌ Debes indicar cuántas `monedas` quieres invertir o el número de `unidades` a comprar.", ephemeral=True)
            return

        clean_id = activo.strip().lower()
        asset = await self.eco.get_asset_price(clean_id)
        if not asset:
            # Try symbol match
            assets = await self.eco.get_asset_prices()
            asset = next((a for a in assets if a["symbol"].lower() == clean_id), None)
            if not asset:
                await ctx.send(f"❌ El activo '{activo}' no existe en el exchange.", ephemeral=True)
                return

        curr_price = asset["current_price"]
        bal = await self.eco.get_balance(gid, uid)
        total_funds = bal["wallet"] + bal["bank"]

        if monedas is not None and monedas > 0:
            cost = min(total_funds, monedas)
            if cost < 1:
                await ctx.send("❌ Cantidad de monedas a invertir no válida.", ephemeral=True)
                return
            qty = cost / curr_price
        elif unidades is not None and unidades > 0:
            qty = unidades
            cost = math.ceil(qty * curr_price)
        else:
            await ctx.send("❌ Especifica un valor positivo para monedas o unidades.", ephemeral=True)
            return

        if total_funds < cost:
            await ctx.send(
                f"❌ Fondos insuficientes. Se requieren **{cost:,} 🪙** y tienes **{total_funds:,} 🪙** "
                f"(Cartera: {bal['wallet']:,} | Banco: {bal['bank']:,}).",
                ephemeral=True,
            )
            return

        # Deduct funds (wallet first, then bank)
        cash_deduct = min(bal["wallet"], cost)
        bank_deduct = cost - cash_deduct
        await self.eco.modify_balance(
            gid, uid, cash_delta=-cash_deduct, bank_delta=-bank_deduct, source=f"trade_buy:{asset['asset_id']}"
        )

        # Upsert portfolio
        await self.bot.db.execute(
            """INSERT INTO user_portfolio (guild_id, user_id, asset_id, amount, invested)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(guild_id, user_id, asset_id) DO UPDATE SET
                   amount = amount + excluded.amount,
                   invested = invested + excluded.invested""",
            gid, uid, asset["asset_id"], qty, cost
        )

        embed = discord.Embed(
            title="📈 Orden de Compra Ejecutada",
            description=f"Has adquirido **{qty:.4f} {asset['symbol']}** ({asset['name']}).",
            color=discord.Color.green(),
        )
        embed.add_field(name="💰 Inversión Total", value=f"{cost:,} 🪙", inline=True)
        embed.add_field(name="🏷️ Precio de Ejecución", value=f"{curr_price:,.2f} 🪙 / {asset['symbol']}", inline=True)
        embed.set_footer(text="Consulta tu cartera con /trading cartera")
        await ctx.send(embed=embed)

    @trading_comprar.autocomplete("activo")
    async def comprar_activo_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        assets = await self.eco.get_asset_prices()
        q = current.lower()
        matches = [
            a for a in assets
            if not q or q in a["name"].lower() or q in a["symbol"].lower() or q in a["asset_id"].lower()
        ]
        return [
            app_commands.Choice(name=f"{a['symbol']} · {a['name']} ({a['current_price']:,} 🪙)"[:100], value=a["asset_id"])
            for a in matches[:25]
        ]

    # -------------------------------------------------------------------------
    # 3. /trading vender
    # -------------------------------------------------------------------------
    @trading.command(name="vender", description="Vender un activo de tu cartera a precio de mercado.")
    @app_commands.describe(
        activo="Activo a vender",
        unidades="Unidades a vender (-1 = vender todas las poseídas)",
    )
    async def trading_vender(self, ctx: commands.Context, activo: str, unidades: float):
        gid = ctx.guild.id
        uid = ctx.author.id

        clean_id = activo.strip().lower()
        asset = await self.eco.get_asset_price(clean_id)
        if not asset:
            assets = await self.eco.get_asset_prices()
            asset = next((a for a in assets if a["symbol"].lower() == clean_id), None)
            if not asset:
                await ctx.send(f"❌ El activo '{activo}' no existe.", ephemeral=True)
                return

        row = await self.bot.db.fetch(
            "SELECT amount, invested FROM user_portfolio WHERE guild_id = ? AND user_id = ? AND asset_id = ?",
            gid, uid, asset["asset_id"]
        )
        if not row or row[0] <= 0:
            await ctx.send(f"❌ No posees unidades de **{asset['name']}** en tu cartera.", ephemeral=True)
            return

        owned_amount, invested = row[0], row[1]
        qty_to_sell = owned_amount if unidades == -1 else min(owned_amount, unidades)
        if qty_to_sell <= 0:
            await ctx.send("❌ Cantidad de unidades a vender no válida.", ephemeral=True)
            return

        revenue = math.floor(qty_to_sell * asset["current_price"])
        cost_portion = invested * (qty_to_sell / owned_amount)
        pnl = revenue - cost_portion
        remaining_qty = owned_amount - qty_to_sell
        remaining_invested = max(0.0, invested - cost_portion)

        if remaining_qty <= 0.00001:
            await self.bot.db.execute(
                "DELETE FROM user_portfolio WHERE guild_id = ? AND user_id = ? AND asset_id = ?",
                gid, uid, asset["asset_id"]
            )
        else:
            await self.bot.db.execute(
                "UPDATE user_portfolio SET amount = ?, invested = ? WHERE guild_id = ? AND user_id = ? AND asset_id = ?",
                remaining_qty, remaining_invested, gid, uid, asset["asset_id"]
            )

        # Credit proceeds to wallet
        await self.eco.modify_balance(gid, uid, cash_delta=revenue, source=f"trade_sell:{asset['asset_id']}")

        sign = "+" if pnl >= 0 else ""
        pnl_color = "🟢" if pnl >= 0 else "🔴"
        embed = discord.Embed(
            title="📉 Orden de Venta Ejecutada",
            description=f"Has vendido **{qty_to_sell:.4f} {asset['symbol']}** ({asset['name']}).",
            color=discord.Color.green() if pnl >= 0 else discord.Color.red(),
        )
        embed.add_field(name="💰 Ingreso Obtenido", value=f"+{revenue:,} 🪙", inline=True)
        embed.add_field(name="📊 Rendimiento (P&L)", value=f"{pnl_color} {sign}{pnl:,.0f} 🪙", inline=True)
        await ctx.send(embed=embed)

    @trading_vender.autocomplete("activo")
    async def vender_activo_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        if not interaction.guild:
            return []
        portfolio = await self.eco.get_user_portfolio(interaction.guild.id, interaction.user.id)
        q = current.lower()
        matches = [
            p for p in portfolio
            if not q or q in p["name"].lower() or q in p["symbol"].lower() or q in p["asset_id"].lower()
        ]
        return [
            app_commands.Choice(
                name=f"{p['symbol']} · {p['name']} (tienes {p['amount']:.4f})"[:100],
                value=p["asset_id"]
            )
            for p in matches[:25]
        ]

    # -------------------------------------------------------------------------
    # 4. /trading cartera
    # -------------------------------------------------------------------------
    @trading.command(name="cartera", description="Ver tu cartera de inversiones o la de otro usuario.")
    @app_commands.describe(usuario="Usuario cuya cartera deseas consultar")
    async def trading_cartera(self, ctx: commands.Context, usuario: Optional[discord.Member] = None):
        target = usuario or ctx.author
        gid = ctx.guild.id
        port = await self.eco.get_user_portfolio(gid, target.id)

        if not port:
            await ctx.send(
                f"ℹ️ {target.mention} no tiene activos en cartera actualmente.\n"
                f"Explora el mercado con `/trading mercado` y adquiere posiciones con `/trading comprar`.",
                ephemeral=True,
            )
            return

        total_val = sum(h["current_value"] for h in port)
        total_inv = sum(h["invested"] for h in port)
        total_pnl = total_val - total_inv
        total_pnl_pct = (total_pnl / total_inv) * 100.0 if total_inv > 0 else 0.0

        sign = "+" if total_pnl >= 0 else ""
        pnl_emoji = "🟢" if total_pnl >= 0 else "🔴"

        embed = discord.Embed(
            title=f"💼 Cartera de Inversión · {target.display_name}",
            description=(
                f"**Valor total:** **{math.floor(total_val):,} 🪙**\n"
                f"**Invertido:** **{math.floor(total_inv):,} 🪙**\n"
                f"**P&L Total:** {pnl_emoji} **{sign}{total_pnl:,.0f} 🪙 ({sign}{total_pnl_pct:.2f}%)**"
            ),
            color=discord.Color.from_rgb(88, 101, 242),
            timestamp=datetime.datetime.now(timezone.utc),
        )
        if target.display_avatar:
            embed.set_thumbnail(url=target.display_avatar.url)

        # Estimated dividends from equities
        est_divs = 0
        for h in port:
            rate_info = COMPANY_DIVIDEND_RATES.get(h["asset_id"])
            if rate_info:
                est_divs += math.floor(h["current_value"] * rate_info["rate"])

            item_sign = "+" if h["pnl"] >= 0 else ""
            item_emoji = "🟢" if h["pnl"] >= 0 else "🔴"
            item_pnl_pct = (h["pnl"] / h["invested"]) * 100.0 if h["invested"] > 0 else 0.0

            embed.add_field(
                name=f"{h['symbol']} · {h['name']}",
                value=(
                    f"Posición: **{h['amount']:.4f} {h['symbol']}**\n"
                    f"Valor actual: **{math.floor(h['current_value']):,} 🪙** (Coste: {math.floor(h['invested']):,} 🪙)\n"
                    f"Rendimiento: {item_emoji} `{item_sign}{item_pnl_pct:.2f}%`"
                ),
                inline=False,
            )

        if est_divs > 0:
            embed.add_field(
                name="🏛️ Dividendos Diarios Estimados (12:00 UTC)",
                value=f"💸 Recibirás aprox. **+{est_divs:,} 🪙** directos a tu banco por tus acciones de empresas.",
                inline=False,
            )

        embed.set_footer(text="Compra más activos con /trading comprar")
        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # 5. /trading dividendos
    # -------------------------------------------------------------------------
    @trading.command(name="dividendos", description="Información de rendimientos y cobro de dividendos corporativos.")
    async def trading_dividendos(self, ctx: commands.Context):
        gid = ctx.guild.id
        uid = ctx.author.id

        port = await self.eco.get_user_portfolio(gid, uid)
        user_div_lines = []
        total_est = 0

        for h in port:
            div_info = COMPANY_DIVIDEND_RATES.get(h["asset_id"])
            if div_info:
                div_val = math.floor(h["current_value"] * div_info["rate"])
                total_est += div_val
                user_div_lines.append(
                    f"• **{div_info['symbol']}**: {h['amount']:.2f} acc. → **+{div_val:,} 🪙**"
                )

        rates_lines = [
            "👑 **Nexo Corp (NEXO)**: `3.0%` diario *(Empresa insignia)*",
            "⚡ **Tesla Inc. (TSLA)**: `2.5%` diario",
            "🟢 **NVIDIA Corp. (NVDA)**: `2.2%` diario",
            "🌐 **Meta Platforms (META)**: `2.0%` diario",
            "🔧 **AMD Inc. (AMD)**: `2.0%` diario",
            "🪟 **Microsoft Corp. (MSFT)**: `1.9%` diario",
            "🍏 **Apple Inc. (AAPL)**: `1.8%` diario",
            "🗄️ **Oracle Corp. (ORCL)**: `1.8%` diario",
            "📦 **Amazon.com Inc. (AMZN)**: `1.7%` diario",
            "🔍 **Alphabet Inc. (GOOGL)**: `1.6%` diario",
            "🎬 **Netflix Inc. (NFLX)**: `1.6%` diario",
            "🏰 **The Walt Disney Co. (DIS)**: `1.5%` diario",
            "🍔 **McDonald's Corp. (MCD)**: `1.4%` diario",
        ]

        embed = discord.Embed(
            title="🏛️ Dividendos de Empresas · Dabot Exchange",
            description=(
                "Las empresas cotizadas en el mercado reparten **dividendos diarios a las 12:00 UTC** "
                "a todos los poseedores de sus acciones.\n"
                "El pago se acredita automáticamente de forma directa en tu **cuenta bancaria**."
            ),
            color=discord.Color.gold(),
        )
        embed.add_field(name="📊 Rendimientos Diarios Garantizados", value="\n".join(rates_lines), inline=False)

        if total_est > 0:
            embed.add_field(
                name="💸 Tu Estimación para Hoy a las 12:00 UTC",
                value=f"**+{total_est:,} 🪙** garantizados.\n" + "\n".join(user_div_lines),
                inline=False,
            )
        else:
            embed.add_field(
                name="💸 Tu Estimación para Hoy",
                value="Actualmente no tienes acciones de empresas.\nUsa `/trading comprar <activo>` para adquirir acciones y empezar a generar dividendos diarios.",
                inline=False,
            )

        embed.set_footer(text="Los dividendos se abonan automáticamente cada día a las 12:00 UTC.")
        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # 6. /trading top
    # -------------------------------------------------------------------------
    @trading.command(name="top", description="Ranking de los mayores inversores del servidor.")
    async def trading_top(self, ctx: commands.Context):
        gid = ctx.guild.id
        rows = await self.bot.db.fetch_all(
            """SELECT up.user_id, SUM(up.amount * ap.current_price) as total_val
               FROM user_portfolio up
               JOIN asset_prices ap ON up.asset_id = ap.asset_id
               WHERE up.guild_id = ? AND up.amount > 0.0001
               GROUP BY up.user_id
               ORDER BY total_val DESC
               LIMIT 10""",
            gid
        )

        if not rows:
            await ctx.send("ℹ️ Aún no hay inversores registrados en este servidor.", ephemeral=True)
            return

        lines = []
        medals = ["🥇", "🥈", "🥉"]
        for i, (u_id, total_val) in enumerate(rows):
            medal = medals[i] if i < 3 else f"**#{i + 1}**"
            lines.append(f"{medal} <@{u_id}> — **{math.floor(total_val):,} 🪙**")

        embed = discord.Embed(
            title="🏆 Top Inversores del Servidor",
            description="\n".join(lines),
            color=discord.Color.gold(),
            timestamp=datetime.datetime.now(timezone.utc),
        )
        await ctx.send(embed=embed)

    # -------------------------------------------------------------------------
    # 7. /trading sentimiento
    # -------------------------------------------------------------------------
    @trading.command(name="sentimiento", description="Monitor de sentimiento social y tendencia de chat sobre los activos.")
    async def trading_sentimiento(self, ctx: commands.Context):
        """Muestra el impacto del chat comunitario sobre las fluctuaciones de precios."""
        assets = await self.eco.get_asset_prices()
        if not assets:
            await ctx.send("ℹ️ No hay activos disponibles en el exchange.", ephemeral=True)
            return

        lines = []
        for a in assets:
            a_id = a["asset_id"]
            score = self.sentiment_scores.get(a_id, 0.0)
            mentions = self.chat_mentions_window.get(a_id, 0)
            if abs(score) >= 0.005 or mentions > 0:
                trend = "🚀 Bullish (+)" if score > 0.01 else ("📉 Bearish (-)" if score < -0.01 else "⚖️ Neutral")
                pct = score * 100
                lines.append(f"• **{a['symbol']}** ({a['name']}): {trend} · Sesgo: `{pct:+.1f}%` (Menciones recientes: {mentions})")

        embed = discord.Embed(
            title="📊 Sentimiento Social del Mercado",
            description=(
                "Los mensajes de los usuarios en el chat influyen en la cotización de los activos.\n"
                "Comentarios eufóricos (e.g. *to the moon, comprar, subir, alcista*) empujan el precio al alza, "
                "mientras que el pánico (e.g. *vender, crash, estafa, bajista*) crea presión a la baja.\n\n"
                + ("\n".join(lines) if lines else "*El mercado se encuentra en equilibrio neutral sin euforia ni pánico detectado.*")
            ),
            color=discord.Color.blue(),
            timestamp=datetime.datetime.now(timezone.utc),
        )
        embed.set_footer(text="El sesgo de sentimiento decae automáticamente cada 5 minutos.")
        await ctx.send(embed=embed)

    # =========================================================================
    # Listener de Sentimiento en Chat
    # =========================================================================
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Analiza menciones de criptos/acciones para alterar el sentimiento bursátil en micro-dosis."""
        if not message.guild or message.author.bot:
            return
        content = message.content.lower()
        if len(content) < 4:
            return

        # Palabras clave alcistas y bajistas
        bullish_words = ("moon", "subir", "alcista", "comprar", "hold", "rico", "ganar", "pump", "verde", "gem", "bulla")
        bearish_words = ("crash", "bajar", "bajista", "vender", "dump", "estafa", "perder", "scam", "rojo", "arruinado")

        # Mapeo rápido de tokens/activos comunes
        tracked = {
            "btc": "btc", "bitcoin": "btc",
            "eth": "eth", "ethereum": "eth",
            "sol": "sol", "solana": "sol",
            "doge": "doge", "dogecoin": "doge",
            "oro": "oro", "gold": "oro",
            "plata": "plata", "silver": "plata",
            "aapl": "aapl", "apple": "aapl",
            "nvda": "nvda", "nvidia": "nvda",
            "tsla": "tsla", "tesla": "tsla",
            "nexo": "nexo",
        }

        matched_assets = set()
        words = set(content.split())
        for kw, a_id in tracked.items():
            if kw in words or f"${kw}" in content:
                matched_assets.add(a_id)

        if not matched_assets:
            return

        has_bull = any(bw in content for bw in bullish_words)
        has_bear = any(bw in content for bw in bearish_words)

        delta = 0.0
        if has_bull and not has_bear:
            delta = 0.004  # +0.4% boost
        elif has_bear and not has_bull:
            delta = -0.004  # -0.4% dip
        else:
            delta = 0.001  # Leve interés positivo por volumen

        for a_id in matched_assets:
            self.chat_mentions_window[a_id] = self.chat_mentions_window.get(a_id, 0) + 1
            curr_score = self.sentiment_scores.get(a_id, 0.0)
            self.sentiment_scores[a_id] = max(-0.06, min(0.06, curr_score + delta))


async def setup(bot: commands.Bot):
    await bot.add_cog(Trading(bot))
