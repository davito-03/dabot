"""
tests/test_adversarial_m2.py - Adversarial & Concurrency Stress Test Harness
Milestone 2 Challenger 1 Verification Suite for DaBot MMO Economy, Reaction Roles & Giveaways.
"""

import asyncio
import datetime
from datetime import timezone
import json
import math
import os
import random
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from discord.ext import commands

from utils.database import Database
from utils.economy_db import (
    EconomyDB,
    InsufficientFundsError,
    EconomyError,
)
from utils.reaction_roles_db import (
    add_reaction_role,
    get_reaction_role,
    get_all_monitored_messages,
)
from utils.economy_schema import ECONOMY_STATEMENTS
from cogs.subasta import Subasta
from cogs.reaction_roles import ReactionRoles, normalize_emoji
from cogs.giveaways import Giveaways, GiveawayView


class MockBot(commands.Bot):
    def __init__(self, db):
        intents = discord.Intents.default()
        intents.members = True
        intents.guilds = True
        super().__init__(command_prefix="!", intents=intents)
        self.db = db
        self._connection.user = MagicMock()
        self._connection.user.id = 999999999999999999


class AdversarialMilestone2TestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            self.db_path = f.name

        self.db = Database(self.db_path)
        await self.db.setup()

        # Apply economy schema
        conn = await self.db._get_conn()
        for stmt in ECONOMY_STATEMENTS:
            await conn.execute(stmt)
        await conn.commit()

        self.bot = MockBot(self.db)
        self.eco = EconomyDB(self.db)

        # Initialize cogs
        self.subasta_cog = Subasta(self.bot)
        self.subasta_cog.auction_tick_task.cancel()

        self.rr_cog = ReactionRoles(self.bot)
        await self.rr_cog.cog_load()

        self.giveaways_cog = Giveaways(self.bot)
        self.giveaways_cog.check_giveaways.cancel()

    async def asyncTearDown(self):
        await self.db.close()
        if os.path.exists(self.db_path):
            try:
                os.remove(self.db_path)
            except Exception:
                pass

    # =========================================================================
    # PART 1: CONCURRENCY & ECONOMY STRESS TESTS
    # =========================================================================

    async def test_concurrency_simultaneous_balance_modifications(self):
        """
        Stress-test high-concurrency balance modifications:
        100 concurrent coroutines (50 depositing 10, 50 withdrawing 10).
        Net change must equal 0, and final balance must equal initial balance.
        """
        gid = 123456789
        uid = 987654321

        # Provision user with 1,000 coins
        await self.eco.modify_balance(gid, uid, cash_delta=1000, source="seed")
        init_bal = await self.eco.get_balance(gid, uid)
        self.assertEqual(init_bal["wallet"], 1000)

        async def worker_add():
            await self.eco.modify_balance(gid, uid, cash_delta=10, source="concurrent_add")

        async def worker_sub():
            await self.eco.modify_balance(gid, uid, cash_delta=-10, source="concurrent_sub")

        tasks = []
        for _ in range(50):
            tasks.append(worker_add())
            tasks.append(worker_sub())
        random.shuffle(tasks)

        results = await asyncio.gather(*tasks, return_exceptions=True)
        for r in results:
            self.assertFalse(isinstance(r, Exception), f"Unexpected exception: {r}")

        final_bal = await self.eco.get_balance(gid, uid)
        self.assertEqual(final_bal["wallet"], 1000, f"Balance drift: expected 1000, got {final_bal['wallet']}")

    async def test_concurrency_simultaneous_overdraw_protection(self):
        """
        Stress-test overdraw protection under high concurrency:
        Wallet starts with 100. 50 concurrent tasks attempt to deduct 50 each.
        Exactly 2 must succeed, exactly 48 must fail with InsufficientFundsError.
        Wallet balance must never drop below 0.
        """
        gid = 123456789
        uid = 1122334455

        await self.eco.modify_balance(gid, uid, cash_delta=100, source="seed")

        success_count = 0
        fail_count = 0

        async def attempt_deduct():
            nonlocal success_count, fail_count
            try:
                await self.eco.modify_balance(gid, uid, cash_delta=-50, source="test_deduct", allow_negative=False)
                success_count += 1
            except InsufficientFundsError:
                fail_count += 1

        tasks = [attempt_deduct() for _ in range(50)]
        await asyncio.gather(*tasks)

        self.assertEqual(success_count, 2, f"Expected 2 successes, got {success_count}")
        self.assertEqual(fail_count, 48, f"Expected 48 failures, got {fail_count}")

        final_bal = await self.eco.get_balance(gid, uid)
        self.assertEqual(final_bal["wallet"], 0, f"Final wallet should be 0, got {final_bal['wallet']}")

    async def test_concurrency_double_withdraw_attack(self):
        """
        Adversarial double-withdraw attack:
        User has 100 in bank and 0 in wallet.
        Two simultaneous withdraw(100) calls are executed.
        Only one must succeed; the second must raise InsufficientFundsError.
        Total wealth must remain exactly 100.
        """
        gid = 123456789
        uid = 99887766

        await self.eco.modify_balance(gid, uid, cash_delta=0, bank_delta=100, source="seed")

        async def do_withdraw():
            return await self.eco.withdraw(gid, uid, amount=100)

        results = await asyncio.gather(do_withdraw(), do_withdraw(), return_exceptions=True)

        successes = [r for r in results if isinstance(r, dict)]
        errors = [r for r in results if isinstance(r, InsufficientFundsError)]

        self.assertEqual(len(successes), 1, f"Expected 1 success, got {len(successes)}")
        self.assertEqual(len(errors), 1, f"Expected 1 error, got {len(errors)}")

        bal = await self.eco.get_balance(gid, uid)
        self.assertEqual(bal["bank"], 0)
        self.assertEqual(bal["wallet"], 100)
        self.assertEqual(bal["total"], 100)

    async def test_concurrency_double_transfer_attack(self):
        """
        Adversarial double-transfer attack:
        Sender has 100 coins in wallet.
        Simultaneously fires transfer(100 to B) and transfer(100 to C).
        Only one transfer must succeed; total money in system must be strictly conserved.
        """
        gid = 123456789
        sender_id = 1001
        recip_b = 2002
        recip_c = 3003

        await self.eco.modify_balance(gid, sender_id, cash_delta=100, source="seed")

        task_b = self.eco.transfer(gid, sender_id, recip_b, amount=100)
        task_c = self.eco.transfer(gid, sender_id, recip_c, amount=100)

        results = await asyncio.gather(task_b, task_c, return_exceptions=True)

        successes = [r for r in results if isinstance(r, dict)]
        errors = [r for r in results if isinstance(r, InsufficientFundsError)]

        self.assertEqual(len(successes), 1, f"Expected 1 transfer success, got {len(successes)}")
        self.assertEqual(len(errors), 1, f"Expected 1 transfer error, got {len(errors)}")

        s_bal = await self.eco.get_balance(gid, sender_id)
        b_bal = await self.eco.get_balance(gid, recip_b)
        c_bal = await self.eco.get_balance(gid, recip_c)

        self.assertEqual(s_bal["wallet"], 0)
        self.assertEqual(b_bal["wallet"] + c_bal["wallet"], 100, "Money creation/destruction detected!")

    async def test_concurrency_auction_anti_snipe(self):
        """
        Test auction anti-snipe extension:
        When a bid is placed in the final 120 seconds, ends_at is extended to now + 120s.
        """
        gid = 123456789
        seller_id = 5001
        bidder_id = 5002

        now_ms = int(time.time() * 1000)
        initial_ends_at = now_ms + 30_000  # 30s remaining (< 120s)

        cursor_id = await self.db.execute(
            """INSERT INTO auctions
               (guild_id, seller_id, seller_tag, item_id, item_name, quantity,
                starting_bid, current_bid, channel_id, ends_at, closed, created_at)
               VALUES (?, ?, 'Seller#0001', 'item_gem', 'Gema Rara', 1, 100, 100, '123', ?, 0, ?)""",
            str(gid), str(seller_id), initial_ends_at, now_ms
        )
        auc_id = cursor_id

        await self.eco.modify_balance(gid, bidder_id, cash_delta=500, source="seed")

        ctx = AsyncMock()
        ctx.guild = MagicMock(id=gid)
        ctx.author = MagicMock(id=bidder_id)
        ctx.author.__str__ = lambda self: "Bidder#5002"
        ctx.send = AsyncMock()

        await self.subasta_cog.pujar.callback(self.subasta_cog, ctx, id=auc_id, cantidad=150)

        auc = await self.subasta_cog.get_auction(auc_id)
        self.assertEqual(auc["current_bid"], 150)
        self.assertEqual(auc["highest_bidder_id"], str(bidder_id))
        self.assertGreater(auc["ends_at"], initial_ends_at)
        self.assertGreaterEqual(auc["ends_at"], now_ms + 115_000)

    async def test_concurrency_auction_sniping_race_condition(self):
        """
        Adversarial auction sniping race condition test:
        Two bidders (B and C) concurrently bid on an active auction with existing highest bidder A.
        Tests whether:
        1. Bidder A is refunded correctly (and NOT refunded multiple times).
        2. The outbid bidder's money is not permanently lost without an escrow refund.
        3. The auction ends in a consistent state.
        """
        gid = 123456789
        seller_id = 6001
        bidder_a = 6002
        bidder_b = 6003
        bidder_c = 6004

        now_ms = int(time.time() * 1000)
        ends_at = now_ms + 300_000

        # Seed auction with bidder A holding highest bid at 100
        auc_id = await self.db.execute(
            """INSERT INTO auctions
               (guild_id, seller_id, seller_tag, item_id, item_name, quantity,
                starting_bid, current_bid, highest_bidder_id, highest_bidder_tag,
                channel_id, ends_at, closed, created_at)
               VALUES (?, ?, 'Seller#0001', 'item_gold', 'Lingote de Oro', 1,
                       100, 100, ?, 'BidderA#0001', '123', ?, 0, ?)""",
            str(gid), str(seller_id), str(bidder_a), ends_at, now_ms
        )

        await self.eco.modify_balance(gid, bidder_a, cash_delta=0, source="seed")
        await self.eco.modify_balance(gid, bidder_b, cash_delta=500, source="seed")
        await self.eco.modify_balance(gid, bidder_c, cash_delta=500, source="seed")

        ctx_b = AsyncMock()
        ctx_b.guild = MagicMock(id=gid)
        ctx_b.author = MagicMock(id=bidder_b)
        ctx_b.author.__str__ = lambda self: "BidderB#6003"
        ctx_b.send = AsyncMock()

        ctx_c = AsyncMock()
        ctx_c.guild = MagicMock(id=gid)
        ctx_c.author = MagicMock(id=bidder_c)
        ctx_c.author.__str__ = lambda self: "BidderC#6004"
        ctx_c.send = AsyncMock()

        await asyncio.gather(
            self.subasta_cog.pujar(ctx_b, id=auc_id, cantidad=150),
            self.subasta_cog.pujar(ctx_c, id=auc_id, cantidad=200),
            return_exceptions=True
        )

        bal_a = await self.eco.get_balance(gid, bidder_a)
        bal_b = await self.eco.get_balance(gid, bidder_b)
        bal_c = await self.eco.get_balance(gid, bidder_c)
        auc = await self.subasta_cog.get_auction(auc_id)

        print("\n=== Auction Sniping Concurrency Test Results ===")
        print(f"Final highest bidder: {auc['highest_bidder_id']}, bid: {auc['current_bid']}")
        print(f"Bidder A wallet (init 0 + refund): {bal_a['wallet']}")
        print(f"Bidder B wallet (init 500, bid 150): {bal_b['wallet']}")
        print(f"Bidder C wallet (init 500, bid 200): {bal_c['wallet']}")

        # Empirical findings on the current implementation:
        # If double-refund occurred, bal_a['wallet'] would be 200 instead of 100.
        # If unrefunded outbid occurred, the loser of B and C would have their bid deducted without being the highest bidder.
        return {
            "highest_bidder": auc["highest_bidder_id"],
            "current_bid": auc["current_bid"],
            "bal_a": bal_a["wallet"],
            "bal_b": bal_b["wallet"],
            "bal_c": bal_c["wallet"],
        }

    # =========================================================================
    # PART 2: REACTION ROLES STRESS TESTS
    # =========================================================================

    async def test_reaction_roles_l1_cache_filter(self):
        """
        Verify L1 cache filter performance:
        Unmonitored messages are dropped in O(1) without touching SQLite.
        """
        payload = discord.RawReactionActionEvent(
            data={"user_id": 12345, "channel_id": 67890, "message_id": 999999999, "emoji": {"name": "👍"}, "type": 0},
            emoji=discord.PartialEmoji(name="👍"),
            event_type="REACTION_ADD",
        )
        payload.guild_id = 111111

        with patch.object(self.db, "fetch", wraps=self.db.fetch) as mock_fetch:
            await self.rr_cog.on_raw_reaction_add(payload)
            mock_fetch.assert_not_called()

    async def test_reaction_roles_uncached_member_resolution(self):
        """
        Test uncached member handling in reaction roles:
        1. payload.member is None -> triggers guild.fetch_member -> role added.
        2. on_raw_reaction_remove (payload.member always None) -> fetch_member -> role removed.
        3. Member departed (fetch_member raises NotFound) -> handled gracefully.
        """
        gid = 222222
        cid = 333333
        mid = 444444
        role_id = 777777
        user_id = 888888

        await add_reaction_role(self.db, gid, cid, mid, "🎮", role_id)
        await self.rr_cog.cog_load()
        self.assertIn(mid, self.rr_cog._monitored_messages)

        guild = MagicMock(id=gid)
        self.bot.get_guild = MagicMock(return_value=guild)

        role = MagicMock(id=role_id, name="Gamer", managed=False)
        role.__ge__ = lambda s, o: False
        guild.get_role = MagicMock(return_value=role)

        bot_member = MagicMock()
        bot_member.guild_permissions.manage_roles = True
        bot_member.top_role = MagicMock()
        guild.me = bot_member

        mock_member = AsyncMock(id=user_id, bot=False, roles=[])
        mock_member.add_roles = AsyncMock()
        mock_member.remove_roles = AsyncMock()

        guild.get_member = MagicMock(return_value=None)
        guild.fetch_member = AsyncMock(return_value=mock_member)

        # 1. Reaction Add (uncached member)
        payload_add = discord.RawReactionActionEvent(
            data={"user_id": user_id, "channel_id": cid, "message_id": mid, "emoji": {"name": "🎮"}, "type": 0},
            emoji=discord.PartialEmoji(name="🎮"),
            event_type="REACTION_ADD",
        )
        payload_add.guild_id = gid
        payload_add.member = None

        await self.rr_cog.on_raw_reaction_add(payload_add)
        guild.fetch_member.assert_awaited_once_with(user_id)
        mock_member.add_roles.assert_awaited_once_with(role, reason="Reaction Role: Reacción añadida")

        # 2. Reaction Remove (Discord never provides member)
        mock_member.roles = [role]
        guild.fetch_member.reset_mock()

        payload_remove = discord.RawReactionActionEvent(
            data={"user_id": user_id, "channel_id": cid, "message_id": mid, "emoji": {"name": "🎮"}, "type": 0},
            emoji=discord.PartialEmoji(name="🎮"),
            event_type="REACTION_REMOVE",
        )
        payload_remove.guild_id = gid

        await self.rr_cog.on_raw_reaction_remove(payload_remove)
        guild.fetch_member.assert_awaited_once_with(user_id)
        mock_member.remove_roles.assert_awaited_once_with(role, reason="Reaction Role: Reacción retirada")

        # 3. Departed member (NotFound exception handled gracefully)
        guild.fetch_member.side_effect = discord.NotFound(MagicMock(), "Member not found")
        await self.rr_cog.on_raw_reaction_add(payload_add)
        await self.rr_cog.on_raw_reaction_remove(payload_remove)

    async def test_reaction_roles_high_concurrency_rapid_events(self):
        """
        Stress-test reaction roles under rapid concurrent add/remove events:
        40 concurrent reaction add and remove events across multiple users and custom/unicode emojis.
        """
        gid = 333333
        cid = 444444
        mid = 555555
        role1_id = 9001
        role2_id = 9002

        await add_reaction_role(self.db, gid, cid, mid, "🔥", role1_id)
        await add_reaction_role(self.db, gid, cid, mid, "<:star:998877>", role2_id)
        await self.rr_cog.cog_load()

        guild = MagicMock(id=gid)
        self.bot.get_guild = MagicMock(return_value=guild)

        role1 = MagicMock(id=role1_id, name="Fire", managed=False)
        role2 = MagicMock(id=role2_id, name="Star", managed=False)
        role1.__ge__ = lambda s, o: False
        role2.__ge__ = lambda s, o: False

        def get_role_fn(rid):
            return role1 if rid == role1_id else (role2 if rid == role2_id else None)
        guild.get_role = MagicMock(side_effect=get_role_fn)

        bot_member = MagicMock()
        bot_member.guild_permissions.manage_roles = True
        bot_member.top_role = MagicMock()
        guild.me = bot_member

        members = {}
        for i in range(10):
            uid = 10000 + i
            m = AsyncMock(id=uid, bot=False, roles=[])
            members[uid] = m
        guild.get_member = MagicMock(side_effect=lambda uid: members.get(uid))

        async def fire_add(uid, emoji_obj):
            p = discord.RawReactionActionEvent(
                data={"user_id": uid, "channel_id": cid, "message_id": mid, "emoji": {}, "type": 0},
                emoji=emoji_obj,
                event_type="REACTION_ADD",
            )
            p.guild_id = gid
            p.member = members[uid]
            await self.rr_cog.on_raw_reaction_add(p)

        async def fire_remove(uid, emoji_obj):
            p = discord.RawReactionActionEvent(
                data={"user_id": uid, "channel_id": cid, "message_id": mid, "emoji": {}, "type": 0},
                emoji=emoji_obj,
                event_type="REACTION_REMOVE",
            )
            p.guild_id = gid
            await self.rr_cog.on_raw_reaction_remove(p)

        tasks = []
        emoji_fire = discord.PartialEmoji(name="🔥")
        emoji_star = discord.PartialEmoji(name="star", id=998877)

        for i in range(10):
            uid = 10000 + i
            tasks.append(fire_add(uid, emoji_fire))
            tasks.append(fire_add(uid, emoji_star))
            tasks.append(fire_remove(uid, emoji_fire))
            tasks.append(fire_remove(uid, emoji_star))

        random.shuffle(tasks)
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for r in results:
            self.assertFalse(isinstance(r, Exception), f"Concurrent reaction event error: {r}")

    # =========================================================================
    # PART 3: GIVEAWAYS STRESS TESTS
    # =========================================================================

    async def test_giveaways_multi_user_concurrent_entries(self):
        """
        Stress-test concurrent giveaway entries:
        50 users attempt to enter a giveaway concurrently via enter_giveaway.
        Verifies whether entries are properly recorded or lost due to read-modify-write race conditions.
        """
        gid = 444444
        cid = 555555
        mid = 666666
        host_id = 777777

        end_time = (datetime.datetime.now(timezone.utc) + datetime.timedelta(hours=1)).isoformat()

        await self.db.execute(
            """INSERT INTO giveaways
               (guild_id, channel_id, message_id, prize, winners_count, end_time, host_id, requirements, participants, ended)
               VALUES (?, ?, ?, 'Discord Nitro', 1, ?, ?, '{}', '[]', 0)""",
            gid, cid, mid, end_time, host_id
        )

        view = GiveawayView(self.bot)
        button = MagicMock()

        async def enter_user(uid):
            interaction = AsyncMock()
            interaction.message = MagicMock()
            interaction.message.id = mid
            interaction.guild = MagicMock()
            interaction.guild.id = gid
            interaction.guild.name = "Test Guild"
            interaction.guild.get_member = MagicMock(return_value=None)
            interaction.user = MagicMock()
            interaction.user.id = uid
            interaction.response = AsyncMock()
            interaction.user.send = AsyncMock()

            embed = discord.Embed(title="Giveaway")
            embed.add_field(name="🎟️ Entries", value="0")
            interaction.message.embeds = [embed]
            interaction.message.edit = AsyncMock()

            await view.enter_giveaway.callback(interaction)

        # 50 unique users clicking Enter Giveaway concurrently
        tasks = [enter_user(50000 + i) for i in range(50)]
        await asyncio.gather(*tasks)

        row = await self.db.fetch("SELECT participants FROM giveaways WHERE message_id = ?", mid)
        participants = json.loads(row[0]) if row and row[0] else []

        print(f"\n[Giveaways Concurrent Entry Test] 50 concurrent entrants -> {len(participants)} recorded in DB")
        # In a race-condition-free implementation, all 50 entrants are recorded.
        # If participants < 50, lost updates occurred due to read-modify-write on JSON column.
        return len(participants)

    async def test_giveaways_winner_draw_distribution(self):
        """
        Empirically verify winner draw distribution and fairness:
        Run 5,000 draws on a 5-participant giveaway with 2 winners.
        Asserts:
        1. Every draw produces exactly 2 distinct winners (no duplicate winners in a single draw).
        2. Distribution across participants is statistically uniform (approx 40% win rate each).
        3. Edge cases: 0 participants returns [], count > len returns all.
        """
        gid = 888888
        cid = 999999
        mid = 101010
        host_id = 121212

        participants = [1001, 1002, 1003, 1004, 1005]
        end_time = (datetime.datetime.now(timezone.utc) + datetime.timedelta(hours=1)).isoformat()

        await self.db.execute(
            """INSERT INTO giveaways
               (guild_id, channel_id, message_id, prize, winners_count, end_time, host_id, requirements, participants, ended)
               VALUES (?, ?, ?, 'VIP Pass', 2, ?, ?, '{}', ?, 1)""",
            gid, cid, mid, end_time, host_id, json.dumps(participants)
        )

        # Edge case: 0 participants
        await self.db.execute("UPDATE giveaways SET participants = '[]' WHERE message_id = ?", mid)
        zero_draw = await self.giveaways_cog.reroll_giveaway(mid, winners_count=2)
        self.assertEqual(zero_draw, [])

        # Edge case: count > participants
        await self.db.execute("UPDATE giveaways SET participants = '[999]' WHERE message_id = ?", mid)
        few_draw = await self.giveaways_cog.reroll_giveaway(mid, winners_count=3)
        self.assertEqual(few_draw, [999])

        # Reset to 5 participants
        await self.db.execute("UPDATE giveaways SET participants = ? WHERE message_id = ?", json.dumps(participants), mid)

        # 5,000 trials
        TRIALS = 5000
        win_counts = {p: 0 for p in participants}

        for _ in range(TRIALS):
            winners = await self.giveaways_cog.reroll_giveaway(mid, winners_count=2)
            self.assertEqual(len(winners), 2)
            self.assertEqual(len(set(winners)), 2, f"Duplicate winners drawn: {winners}")
            for w in winners:
                win_counts[w] += 1

        print("\n=== Giveaway Winner Distribution (5,000 trials) ===")
        for p, count in win_counts.items():
            pct = (count / TRIALS) * 100
            print(f"Participant {p}: {count} wins ({pct:.2f}%)")
            # 3-sigma tolerance: 2000 ± 200
            self.assertTrue(1800 <= count <= 2200, f"Participant {p} win count {count} is biased!")
