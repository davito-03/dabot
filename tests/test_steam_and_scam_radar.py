"""Unit tests for Steam URL handling and Hijack Scam Radar false-positive prevention."""
import unittest
from unittest.mock import AsyncMock, MagicMock
from utils import hijack as H
from cogs.hijack_guard import HijackGuard


class TestSteamAndScamRadar(unittest.IsolatedAsyncioTestCase):

    def test_steam_official_urls_are_safe(self):
        """Legitimate Steam store, community, CDN, and ecosystem domains must be recognized as safe."""
        safe_steam_urls = [
            "https://store.steampowered.com/app/4312190/CRACK/",
            "https://steampowered.com/app/12345/",
            "https://steamcommunity.com/id/gaben",
            "https://steamcommunity.com/sharedfiles/filedetails/?id=123",
            "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/4312190/header.jpg",
            "https://cdn.akamai.steamstatic.com/steam/apps/4312190/capsule_616x353.jpg",
            "https://shared.cloudflare.steamstatic.com/store_item_assets/steam/apps/4312190/header.jpg",
            "https://steamcdn-a.akamaihd.net/steam/apps/4312190/header.jpg",
            "https://steamdb.info/app/4312190/",
            "https://steamcardexchange.net/index.php?gamepage-appid-4312190",
            "https://steamstat.us/",
            "https://valvesoftware.com/en/",
            "https://steamgames.com/",
        ]
        for url in safe_steam_urls:
            pts, why = H.url_is_phishy(url)
            self.assertEqual(pts, 0, f"Legitimate Steam URL {url} got {pts} points ({why})")
            self.assertIsNone(why, f"Legitimate Steam URL {url} got reason {why}")
            self.assertTrue(H.is_safe_url(url), f"{url} should be recognized by is_safe_url")

    def test_all_protected_platforms_are_safe(self):
        """Roblox, Epic Games, Riot/Valorant, Minecraft, Spotify, Twitch, YouTube, Telegram, and Crypto official domains must be safe."""
        platform_urls = [
            # Roblox
            "https://www.roblox.com/games/1818/welcome",
            "https://tr.rbxcdn.com/30DAY-Avatar-1234.png",
            "https://www.rolimons.com/item/1234",
            # Epic & Fortnite
            "https://store.epicgames.com/en-US/p/game",
            "https://www.fortnite.com/news",
            "https://fortnite-tracker.com/profile/all/ninja",
            # Riot & Valorant
            "https://playvalorant.com/es-es/news/",
            "https://www.leagueoflegends.com/es-es/",
            "https://tracker.gg/valorant",
            # Minecraft & Xbox
            "https://www.minecraft.net/es-es/store",
            "https://www.xbox.com/es-ES/games/store/halo/123",
            # Spotify
            "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT",
            "https://i.scdn.co/image/ab67616d0000b273",
            # Twitch & YouTube
            "https://www.twitch.tv/ibai",
            "https://static-cdn.jtvnw.net/emoticons/v2/emotes.png",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://youtu.be/dQw4w9WgXcQ",
            # Telegram
            "https://t.me/durov",
            "https://telegram.org/blog",
            # Crypto official
            "https://metamask.io/download/",
            "https://opensea.io/collection/boredapeyachtclub",
            "https://www.binance.com/en/trade",
            "https://coinbase.com/price",
        ]
        for url in platform_urls:
            pts, why = H.url_is_phishy(url)
            self.assertEqual(pts, 0, f"Platform URL {url} got {pts} points ({why})")
            self.assertIsNone(why)
            self.assertTrue(H.is_safe_url(url))

    def test_known_phish_catalog_immediate_100_score(self):
        """Known illegitimate links catalog must return 100 points and url_known_scam immediately."""
        known_scams = [
            "https://dlscord-nitro.gift/claim",
            "https://steancommunity.com/tradeoffer/new",
            "https://steamcommunitiy.com/gift/free-skin",
            "https://roblox-gift.com/robux",
            "https://free-robux.com/claim",
            "https://fortnite-vbucks.com/free",
            "https://epic-games-gift.com/claim",
            "https://valorant-points.com/free-vp",
            "https://minecraft-capes.net/get",
            "https://free-gamepass.com/redeem",
            "https://spotify-premium-free.com/offer",
            "https://telegram-airdrop.com/free",
            "https://metamask-claim.io/airdrop",
            "https://mrbeast-giveaway.com/1000",
        ]
        for url in known_scams:
            pts, why = H.url_is_phishy(url)
            self.assertEqual(pts, 100, f"Known scam URL {url} score {pts} != 100")
            self.assertEqual(why, "url_known_scam", f"Known scam URL {url} reason was {why}")

    def test_custom_bad_domain_dynamic_block(self):
        """Staff can dynamically add and remove custom phishing domains scoped to their guild."""
        custom_domain = "evil-super-scam-domain.xyz"
        url = f"https://{custom_domain}/claim-gift"
        test_guild_id = 999123

        # Initially unknown
        H.remove_custom_phish_domain(custom_domain, test_guild_id)
        # Add to custom for test_guild_id
        H.add_custom_phish_domain(custom_domain, test_guild_id)

        # Scoped to test_guild_id -> 100 points
        pts, why = H.url_is_phishy(url, guild_id=test_guild_id)
        self.assertEqual(pts, 100)
        self.assertEqual(why, "url_known_scam")

        # In another guild, it is NOT recognized as known scam
        pts_other, why_other = H.url_is_phishy(url, guild_id=888456)
        self.assertNotEqual(why_other, "url_known_scam")

        # Global immutable domain is always in KNOWN_PHISH_DOMAINS
        self.assertIn("dlscord-nitro.gift", H.KNOWN_PHISH_DOMAINS)

        # Remove from test_guild_id
        H.remove_custom_phish_domain(custom_domain, test_guild_id)
        pts, why = H.url_is_phishy(url, guild_id=test_guild_id)
        self.assertNotEqual(why, "url_known_scam")

    def test_other_gaming_platforms_are_safe(self):
        """Epic Games, GOG, Itch.io, Xbox, PlayStation, and Nintendo should be recognized as safe."""
        gaming_urls = [
            "https://store.epicgames.com/en-US/p/game",
            "https://www.gog.com/en/game/cyberpunk_2077",
            "https://itch.io/games",
            "https://www.xbox.com/en-US/games/store/halo/123",
            "https://store.playstation.com/en-us/product/123",
            "https://www.nintendo.com/us/store/products/zelda/",
        ]
        for url in gaming_urls:
            pts, why = H.url_is_phishy(url)
            self.assertEqual(pts, 0, f"Gaming URL {url} got {pts} points ({why})")
            self.assertTrue(H.is_safe_url(url))

    def test_news_articles_with_keywords_in_path_not_flagged(self):
        """Articles, shop pages, or blogs with 'steam', 'gift', or 'claim' in the path must NOT be flagged as url_bait_host."""
        normal_urls_with_keywords = [
            "https://techcrunch.com/2026/05/10/steam-releases-new-update",
            "https://theverge.com/news/steam-deck-oled-review",
            "https://bbc.com/news/technology-claims-reported",
            "https://amazon.com/item/birthday-gift-box",
            "https://ign.com/articles/valve-steam-sale-announcement",
        ]
        for url in normal_urls_with_keywords:
            pts, why = H.url_is_phishy(url)
            self.assertEqual(pts, 0, f"Normal article {url} got {pts} points ({why})")
            self.assertIsNone(why)

    def test_phishing_and_bait_domains_detected(self):
        """Known phishing patterns, homoglyphs, and malicious hostnames must be caught with high scores."""
        scam_urls = [
            ("https://steancommunity.com/tradeoffer/new", 75, "url_phishing"),
            ("https://steamcommunitiy.com/gift/free-skin", 75, "url_phishing"),
            ("https://steamcommmunity.com/gift", 75, "url_phishing"),
            ("https://dlscord-nitro.gift/claim", 75, "url_phishing"),
            ("https://discord-app-nitro.ru/claim", 75, "url_phishing"),
            ("https://steam-promo.ru/free-skins", 75, "url_phishing"),
            ("https://mrbeast-gifts.xyz/claim", 75, "url_phishing"),
            ("https://free-nitro-claim.top/nitro", 75, "url_phishing"),
            ("https://fake-steam.org/login", 50, "url_bait_host"),
        ]
        for url, expected_min_score, expected_why in scam_urls:
            pts, why = H.url_is_phishy(url)
            self.assertGreaterEqual(pts, expected_min_score, f"Scam URL {url} score {pts} < {expected_min_score}")
            self.assertIn(why, (expected_why, "url_phishing", "url_bait_host", "url_homoglyph", "url_known_scam"))

    def test_combine_score_all_urls_safe_clamps(self):
        """When all external URLs are verified safe platforms, score is clamped to max 25 and cannot trigger action."""
        # Even with image=True, silent_member=True, staff=True
        score, extra = H.combine_score(
            text_score=0,
            url_score=0,
            image=True,
            known_hash=False,
            silent_member=True,
            everyone=False,
            staff=True,
            all_urls_safe=True,
        )
        self.assertLessEqual(score, 25)
        self.assertEqual(H.verdict(score), "low")

    async def test_analyze_steam_game_crack_link(self):
        """Simulate posting the CRACK Steam game link with embed thumbnail."""
        mock_bot = MagicMock()
        mock_bot.db = AsyncMock()
        mock_bot.db.fetch = AsyncMock(return_value=None)
        mock_bot.db.fetch_all = AsyncMock(return_value=[])

        guard = HijackGuard(mock_bot)

        # Mock discord message
        mock_msg = MagicMock()
        mock_msg.content = "https://store.steampowered.com/app/4312190/CRACK/"
        mock_msg.attachments = []
        mock_msg.mention_everyone = False

        # Embed generated by Discord for Steam store link
        mock_embed = MagicMock()
        mock_embed.title = "Save 20% on CRACK on Steam"
        mock_embed.description = "CRACK is an adrenaline-fueled physics-based platformer."
        mock_embed.url = "https://store.steampowered.com/app/4312190/CRACK/"
        mock_embed.footer = None
        mock_embed.author = None
        mock_embed.image = None

        mock_thumbnail = MagicMock()
        mock_thumbnail.url = "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/4312190/header.jpg"
        mock_embed.thumbnail = mock_thumbnail

        mock_msg.embeds = [mock_embed]

        # Author is a member in server > 14 days and has staff perms
        mock_author = MagicMock()
        mock_author.guild_permissions.manage_messages = True
        mock_author.guild_permissions.administrator = True
        import datetime
        mock_author.joined_at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=30)
        mock_author.created_at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=200)
        mock_msg.author = mock_author

        # Mock _download_image to return dummy PIL image
        from PIL import Image
        dummy_img = Image.new("RGB", (64, 64), color="red")
        guard._download_image = AsyncMock(return_value=(dummy_img, b"fake_bytes"))

        result = await guard.analyze(mock_msg)

        # Score must be low (<= 25), verdict 'low', and all_urls_safe must be True
        self.assertLessEqual(result["score"], 25)
        self.assertEqual(result["verdict"], "low")
        self.assertTrue(result["all_urls_safe"])
        self.assertNotIn("url_bait_host", result["reasons"])
        self.assertNotIn("url_phishing", result["reasons"])


class TestDashboardRadarAPI(unittest.TestCase):
    def setUp(self):
        import sqlite3
        import tempfile
        import dashboard_server
        from fastapi.testclient import TestClient

        self.fd, self.temp_db_path = tempfile.mkstemp(suffix=".db", prefix="test_radar_dash_")
        self.conn = sqlite3.connect(self.temp_db_path, check_same_thread=False)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS hijack_bad_domains (
                guild_id INTEGER NOT NULL DEFAULT 0,
                domain TEXT NOT NULL,
                reason TEXT,
                added_by TEXT,
                added_at TEXT NOT NULL,
                PRIMARY KEY (guild_id, domain)
            )
        """)
        self.conn.commit()

        self.mock_user = {"user_id": 12345, "username": "AdminTest", "discriminator": "0001"}
        self.csrf_token = "test_csrf_token_secret"
        self.headers = {"x-csrf-token": self.csrf_token}
        self.cookies = {"csrf_token": self.csrf_token}

        dashboard_server.app.dependency_overrides[dashboard_server.get_current_user] = lambda: self.mock_user
        dashboard_server.app.dependency_overrides[dashboard_server.get_db] = lambda: self.conn

        self.old_get_user_permissions = dashboard_server.get_user_permissions

        async def mock_perms(user, guild_id, db):
            return {"is_admin": True, "permissions": ["manage_config"]}

        dashboard_server.get_user_permissions = mock_perms
        self.client = TestClient(dashboard_server.app, cookies=self.cookies)

    def tearDown(self):
        import os
        import dashboard_server
        dashboard_server.get_user_permissions = self.old_get_user_permissions
        dashboard_server.app.dependency_overrides.clear()
        self.conn.close()
        try:
            os.close(self.fd)
        except OSError:
            pass
        if os.path.exists(self.temp_db_path):
            os.remove(self.temp_db_path)

    def test_get_radar_domains(self):
        res = self.client.get("/api/guilds/5001/radar/domains")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["status"], "success")
        self.assertIn("stats", data)
        self.assertGreater(data["stats"]["global_blocked_count"], 100)
        self.assertGreater(data["stats"]["safe_platforms_count"], 30)
        self.assertEqual(data["stats"]["guild_blocked_count"], 0)

    def test_add_custom_domain_and_scoping(self):
        # Add to guild 5001
        res = self.client.post("/api/guilds/5001/radar/domains", json={"domain": "custom-phish-guild5001.xyz"}, headers=self.headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["domain"], "custom-phish-guild5001.xyz")

        # Verify it appears in guild 5001
        res_list_5001 = self.client.get("/api/guilds/5001/radar/domains")
        domains_5001 = [d["domain"] for d in res_list_5001.json()["domains"]]
        self.assertIn("custom-phish-guild5001.xyz", domains_5001)

        # Verify it does NOT appear in guild 5002
        res_list_5002 = self.client.get("/api/guilds/5002/radar/domains")
        domains_5002 = [d["domain"] for d in res_list_5002.json()["domains"]]
        self.assertNotIn("custom-phish-guild5001.xyz", domains_5002)

    def test_cannot_block_safe_platform(self):
        # Attempt to block legitimate Steam store
        res = self.client.post("/api/guilds/5001/radar/domains", json={"domain": "store.steampowered.com"}, headers=self.headers)
        self.assertEqual(res.status_code, 400)
        self.assertIn("dominio oficial protegido", res.json()["detail"])

    def test_cannot_delete_global_immutable_scam(self):
        # Attempt to delete global scam
        res = self.client.delete("/api/guilds/5001/radar/domains/dlscord-nitro.gift", headers=self.headers)
        self.assertEqual(res.status_code, 400)
        self.assertIn("lista negra global", res.json()["detail"])

    def test_delete_custom_domain(self):
        # Add first
        self.client.post("/api/guilds/5001/radar/domains", json={"domain": "to-delete.com"}, headers=self.headers)
        # Then delete
        res = self.client.delete("/api/guilds/5001/radar/domains/to-delete.com", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], "success")

        # Check it is removed
        res_list = self.client.get("/api/guilds/5001/radar/domains")
        domains = [d["domain"] for d in res_list.json()["domains"]]
        self.assertNotIn("to-delete.com", domains)


if __name__ == "__main__":
    unittest.main()
