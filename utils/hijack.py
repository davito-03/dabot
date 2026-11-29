"""Hijacked-account / giveaway-scam detector.

The 2024–2026 wave of compromised Discord tokens posts a fake MrBeast (or
Nitro / Steam) giveaway *image* plus a phishing URL. Text-only automod misses
it. This module scores the message, hashes the image, and compares it to a
shared memory of known scam pictures.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from urllib.parse import urlparse

from PIL import Image

CUSTOM_PHISH_DOMAINS: dict[int, set[str]] = {}


def add_custom_phish_domain(domain: str, guild_id: int = 0) -> None:
    host = host_of(domain) or domain.strip().lower()
    if host:
        CUSTOM_PHISH_DOMAINS.setdefault(guild_id, set()).add(host)


def remove_custom_phish_domain(domain: str, guild_id: int = 0) -> None:
    host = host_of(domain) or domain.strip().lower()
    if guild_id in CUSTOM_PHISH_DOMAINS:
        CUSTOM_PHISH_DOMAINS[guild_id].discard(host)


def is_custom_phish_domain(host: str, guild_id: int = 0) -> bool:
    if not host:
        return False
    # 1. Global custom domains (guild_id = 0)
    for d in CUSTOM_PHISH_DOMAINS.get(0, set()):
        if host == d or host.endswith("." + d):
            return True
    # 2. Guild-specific custom domains
    if guild_id:
        for d in CUSTOM_PHISH_DOMAINS.get(guild_id, set()):
            if host == d or host.endswith("." + d):
                return True
    return False

KNOWN_PHISH_DOMAINS: set[str] = {
    # Discord Nitro phishing & token grabbers
    "dlscord-nitro.gift", "dlscord.gift", "dlscord-app.info", "dlscord.com", "dlscord.net", "dlscord.org",
    "discrod.com", "discorcl.com", "discorclapp.com", "discorde.com", "discord-app.com",
    "discord-nitro.su", "discord-nitro.com", "discordgift.site", "discordgift.net", "discordgift.com",
    "discord.gifts", "discord-drop.net", "discord-drop.com", "discord-airdrop.com", "free-discord-nitro.ru",
    "nitro-gift.top", "claim-discord.com", "discordc-nitro.com", "discordl-gift.com", "discorb-nitro.com",
    "discord-halloween.com", "discord-christmas.gift", "discord-boost.me", "discord-subscription.net",
    "discordevent.info", "discord-giftcard.com", "discord-stream.com", "discordpromo.com",
    "discord-claim.fun", "discord-promo.xyz", "discord-free.ru", "gift-discord.org", "nitrodiscord.com",
    "get-nitro.gift", "claimnitro.com", "giftcard-discord.com", "nitro-gen.online", "nitrogenerator.xyz",
    "discocd.com", "discordl.com", "discordnitro.info", "discrod-app.com", "dlscord-app.com",
    "discord-gift.me", "discord-hypesquad.com", "discord-gifts.me", "discord-promo.ru",
    "nitro-drop.discord-nitro.com", "discorde-airdrop.com", "discort.com", "discorcl.link", "discrod.link",
    "discordnitro.click", "discord-gift.ru", "discord-promo.site", "discord-app.su", "nitro-claim.xyz",

    # Steam phishing, fake trades & inventory stealers
    "steancommunity.com", "steamcommunitiy.com", "steamcommmunity.com", "steamcomrnunity.com",
    "steamconmunity.com", "steamcommunitya.com", "steamcommunty.com", "steamcommuniti.com",
    "steamcoommunity.com", "steamcomminuty.com", "steamcommunlty.com", "steamcommunitty.com",
    "steamecommunity.com", "steam-community.link", "steamcommunity-trade.com", "steamcommunity-market.com",
    "steam-powered.com", "steampowered-store.com", "steam-gifts.ru", "steam-promo.ru", "steam-drop.com",
    "steam-trade.me", "steampromos.com", "steamgivenitro.com", "steam-wallet-code.com",
    "steampowered-drop.com", "steamgift.su", "steamcommunity-id.com", "steamcommuniti-trade.com",
    "steam-login.com", "trade-steam.com", "steamdrop.me", "steamcard.gift", "steam-trade.com",
    "steamtrade.net", "steampowered-free.com", "steampowered-gift.com", "steamcommynity.com",
    "steamcommuniity.com", "steamcommunity-login.com", "steamcommunity-market.ru", "steam-community.ru",

    # Roblox phishing & fake Robux
    "roblx.com", "robloox.com", "robloxx.com", "roblox-gift.com", "roblox-promo.com",
    "roblox-trade.com", "free-robux.com", "roblox-claim.com", "roblox-drop.com",
    "rbx-free.com", "rbxboost.com", "roblox-security.com", "roblox-login.com",
    "rbx-claim.com", "robux-generator.com", "free-rbx.net", "get-robux.com", "roblox-gifts.me",
    "robloxgiftcard.org", "freerobux.online", "rbx-gift.com", "roblox-promocodes.com",
    "roblox-promos.com", "rbxrewards.com", "rbx-drop.com",

    # Epic Games / Fortnite scams (free V-Bucks, fake accounts)
    "epicganes.com", "epic-games-store.com", "fortnite-vbucks.com", "free-vbucks.net",
    "epicgames-gift.com", "epic-games-gift.com", "epic-drop.com", "fortnite-skin.com", "epic-claim.com",
    "freevbucks.club", "vbucks-generator.com", "fortnite-gift.com", "epic-free-games.com",
    "fortnite-vbucks.org", "free-fortnite-skins.com", "fortnite-skins.club", "epicgames-promo.com",

    # Riot Games (Valorant VP, LoL RP scams)
    "rlotgames.com", "riotganes.com", "valorant-points.com", "free-vp.net",
    "league-skins.com", "riot-gift.com", "riot-claim.com", "riot-drop.com",
    "valorant-skins.me", "free-riotpoints.com", "valorant-gift.com", "riot-promo.com",

    # Minecraft / Microsoft / Xbox stealers
    "minecraff.net", "minecraft-capes.net", "free-gamepass.com", "xbox-giftcard.net",
    "minecraft-nitro.com", "mine-craft.gift", "claim-gamepass.com", "minecraft-gift.com",

    # Spotify / Streaming fake accounts
    "spotlfy.com", "spotify-premium-free.com", "free-spotify.com", "spotify-gift.com",
    "netflix-free.club", "free-netflix-account.com", "disneyplus-free.net", "spotify-free.org",

    # Twitch / Social / Telegram phishing
    "twltch.tv", "twtich.tv", "twitch-drop.me", "twitch-gift.com", "free-twitch-bits.com",
    "youtube-gift.com", "youtube-premium-free.net", "telegam.org", "telegrann.org",
    "t-me.org", "telegram-airdrop.com", "free-telegram-premium.com",

    # Crypto drainers, fake wallets & airdrop phishing
    "metamask-claim.io", "metamask-airdrop.com", "opensea-drop.com", "binance-airdrop.com",
    "phantom-claim.com", "claim-airdrop.xyz", "crypto-drop.net", "drainer-claim.com",
    "solana-airdrop.me", "eth-airdrop.top", "tether-claim.com", "airdrop-solana.com",
    "claim-tokens.xyz", "airdrop-claim.net", "phantom-app.net",

    # MrBeast & Celebrity lure scams
    "mrbeast-giveaway.com", "mrbeast-promo.com", "mrbeast-nitro.com", "mrbeast-drop.com",
    "mrbeast-crypto.com", "mrbeastcasino.com", "misterbeast-gift.com", "mrbeast-free.xyz",
    "mrbeast-claim.club", "beast-promo.net", "mrbeastgifts.com", "mrbeast-cash.com",
}

SAFE_HOSTS: set[str] = {
    # Discord ecosystem
    "discord.com", "discordapp.com", "discord.gg", "discordapp.net",
    "discordcdn.com", "discord.media", "discord.gift", "discordstatus.com", "discord.co",
    "cdn.discordapp.com", "media.discordapp.net",
    "images-ext-1.discordapp.net", "images-ext-2.discordapp.net",

    # Steam & Valve ecosystem
    "steampowered.com", "steamcommunity.com", "steamstatic.com",
    "steamgames.com", "steamcontent.com", "valvesoftware.com",
    "steamcdn-a.akamaihd.net", "steamuserimages-a.akamaihd.net", "steamcommunity-a.akamaihd.net",
    "steamdb.info", "steamcardexchange.net", "steamstat.us",

    # Roblox ecosystem
    "roblox.com", "rbxcdn.com", "roblox.cn", "rbx.com", "robloxdev.com", "rolimons.com",

    # Epic Games, Fortnite & Unreal
    "epicgames.com", "unrealengine.com", "fortnite.com", "epicgames.net", "epicgames.org",
    "fortnite-tracker.com",

    # Riot Games (Valorant, LoL, TFT)
    "riotgames.com", "leagueoflegends.com", "playvalorant.com", "valorantesports.com",
    "riotcdn.net", "tracker.gg", "op.gg", "vlr.gg",

    # Minecraft, Microsoft & Xbox
    "minecraft.net", "xbox.com", "microsoft.com", "live.com", "office.com",
    "xboxlive.com", "gamepass.com", "msftauth.net", "microsoftonline.com", "mojang.com",

    # Sony PlayStation
    "playstation.com", "sony.com", "playstationnetwork.com", "psncdn.com", "playstation.net",

    # Nintendo
    "nintendo.com", "nintendo.es", "nintendo.co.uk", "nintendo.co.jp", "nintendo.net",

    # Blizzard / Battle.net
    "battle.net", "blizzard.com", "blz-contentstack.com",

    # EA & Ubisoft
    "ea.com", "origin.com", "electronicarts.com", "ubisoft.com", "ubi.com",

    # Spotify
    "spotify.com", "scdn.co", "spotifycdn.com", "spoti.fi",

    # Video, streaming & Live
    "youtube.com", "youtu.be", "m.youtube.com", "www.youtube.com", "ytimg.com",
    "googlevideo.com", "ggpht.com", "googleusercontent.com",
    "twitch.tv", "ttvnw.net", "jtvnw.net", "twitchcdn.net", "kick.com",
    "netflix.com", "nflxext.com", "nflximg.net", "disneyplus.com", "primevideo.com",

    # Social media
    "twitter.com", "x.com", "twimg.com", "instagram.com", "cdninstagram.com",
    "tiktok.com", "tiktokcdn.com", "facebook.com", "fbcdn.net",
    "reddit.com", "redd.it", "redditmedia.com",
    "t.me", "telegram.org", "telegram.me", "telesco.pe", "telegra.ph",

    # Crypto (official)
    "binance.com", "coinbase.com", "metamask.io", "opensea.io", "kraken.com", "solana.com", "ethereum.org",

    # Dev, Storefronts & Media
    "github.com", "githubassets.com", "githubusercontent.com", "gitlab.com",
    "gog.com", "itch.io",
    "google.com", "wikipedia.org", "tenor.com", "giphy.com",
    "davito.es", "dabot.davito.es",
}

# Hosts / patterns that almost never appear in a legitimate post.
PHISH_HOST_RE = re.compile(
    r"("
    # Discord variants & lures
    r"disc[o0]rd[\-.]?(nitro|gift|nltro|premium|giftcard|promo|drop|claim|airdrop|event|gifts|boost|rewards|free)|"
    r"dlscord|discrod|discorcl|discorclapp|discorde|discord\-app|discord\-nitro|discordgift|discorb|discocd|discordl|discrodapp|dlscordapp|"
    # Steam variants & lures
    r"stea[mn](community|powered|trade|gift|promo|drop|community[a-z0-9]+)|"
    r"steamcommmunity|steamcomrnunity|steancommunity|steamconmunity|steam-community|steam-powered|steam-trade|steam-drop|"
    # Roblox & Robux lures
    r"robl[o0]x[\-.]?(gift|robux|free|promo|drop|claim|trade|login|security|rewards)|"
    r"roblx|robloox|robloxx|rbx[\-.]?(free|claim|boost|rewards|drop|gift)|"
    # Epic Games & Fortnite lures
    r"epic[\-.]?games[\-.]?(gift|free|promo|drop|claim|store)|"
    r"fortnite[\-.]?(vbucks|free|skin|gift|claim|drop)|epicganes|"
    # Riot Games & Valorant lures
    r"riot[\-.]?games[\-.]?(gift|free|vp|points|claim|drop)|"
    r"valorant[\-.]?(points|free|vp|skin|gift|claim)|rlotgames|riotganes|"
    # Minecraft & Xbox lures
    r"minecra[tf]t[\-.]?(free|cape|nitro|gift|claim)|"
    r"xbox[\-.]?(gift|gamepass|free|claim)|free[\-.]?gamepass|"
    # Spotify, Twitch & Telegram lures
    r"spot[li]fy[\-.]?(premium|gift|free)|"
    r"tw[li]tch[\-.]?(drop|gift|bits|subs)|"
    r"telegr[an]m[\-.]?(airdrop|gift|premium|free)|t\-me[\-.]?(gift|airdrop)|"
    # Crypto drainer & wallet lures
    r"(binance|metamask|opensea|solana|phantom)[\-.]?(airdrop|claim|drop|gift|rewards)|"
    # Generic giveaway lure bait
    r"nitro[\-.]?(gift|free|discord|airdrop|promo|boost)|"
    r"free[\-.]?(nitro|discord|steam|robux|skin|vbucks|vp|gamepass)|"
    r"gift[\-.]?(nitro|steam|skin|robux|vbucks|spotify)|"
    r"mr[\-.]?bea?st[\-.]?(gift|nitro|give|promo|free|crypto|drop|claim)|"
    r"claim[\-.]?(nitro|prize|gift|steam|discord|robux|vbucks|airdrop|reward)"
    r")",
    re.I,
)

SHORTENER_HOSTS = {
    "bit.ly", "tinyurl.com", "t.co", "goo.gl", "ow.ly", "is.gd", "cutt.ly",
    "rb.gy", "rebrand.ly", "shorturl.at", "s.id", "tiny.cc", "b.link",
}

CELEBRITY_RE = re.compile(
    r"\b(mr\.?\s*bea?st|mister\s*beast|mrbeas+t|ishowspeed|kai\s*cenat|"
    r"xqc|ninja\b|pewdiepie|karmaland)\b",
    re.I,
)

GIVEAWAY_RE = re.compile(
    r"\b(giveaway|sorteo|regalo|nitro|steam\s*gift|gift\s*card|giftcard|"
    r"free\s*nitro|discord\s*nitro|3\s*months|1\s*year|claim\s*(now|here)|"
    r"click\s*(the|this)?\s*link|ending\s*soon|from\s*my\s*(last\s*)?video|"
    r"i('?m| am)\s*giving|últim[oa]\s*en\s*salir|ultimo\s*en\s*salir|"
    r"100,?000|1,?000,?000|iphone\s*1[456]|airpods|ps5)\b",
    re.I,
)

CLAIM_RE = re.compile(
    r"(click|pulsa|entra|claim|reclama|coge|cógele).{0,24}(link|enlace|aqui|aquí|here)",
    re.I,
)

URL_RE = re.compile(r"https?://[^\s<>\]\)\"']+", re.I)
INVITE_OBFUSCATED_RE = re.compile(
    r"(discord\s*[\.\[\(]*\s*(gg|com)|dsc\.gg|discord\.gift)",
    re.I,
)

# Mixed-script / homoglyph bait inside a supposed Discord URL.
CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")


def normalize(text: str) -> str:
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(ch if unicodedata.category(ch) != "Mn" else "" for ch in text)
    return text.lower()


def zalgo_ratio(text: str) -> float:
    if not text:
        return 0.0
    comb = sum(1 for c in text if unicodedata.combining(c))
    return comb / max(len(text), 1)


def extract_urls(*parts: str) -> list[str]:
    found: list[str] = []
    for part in parts:
        if not part:
            continue
        found.extend(URL_RE.findall(part))
    # de-dupe preserving order
    out, seen = [], set()
    for u in found:
        u = u.rstrip(").,]}>\"'")
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def host_of(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def is_safe_url(url: str) -> bool:
    host = host_of(url)
    if not host:
        return False
    if host in SAFE_HOSTS:
        return True
    return any(host.endswith("." + s) for s in SAFE_HOSTS)


def url_is_phishy(url: str, guild_id: int = 0) -> tuple[int, str | None]:
    if is_safe_url(url):
        return 0, None
    host = host_of(url)
    if not host:
        return 0, None

    # 1. Immediate match in global immutable known scam catalog
    if host in KNOWN_PHISH_DOMAINS or any(host.endswith("." + d) for d in KNOWN_PHISH_DOMAINS):
        return 100, "url_known_scam"

    # 2. Custom blocked domains (global or specific to this guild)
    if is_custom_phish_domain(host, guild_id):
        return 100, "url_known_scam"

    path = ""
    try:
        path = (urlparse(url).path or "") + "?" + (urlparse(url).query or "")
    except Exception:
        pass
    blob = f"{host}{path}"
    norm = normalize(url)

    # 3. Cyrillic / homoglyph impersonations of top brands
    brand_keywords = (
        "discord", "nitro", "steam", "roblox", "epicgames", "fortnite",
        "spotify", "riot", "valorant", "twitch", "telegram", "minecraft", "xbox"
    )
    if CYRILLIC_RE.search(url) and any(b in norm for b in brand_keywords):
        return 85, "url_homoglyph"

    # 4. Phishing and domain typosquats
    if PHISH_HOST_RE.search(blob):
        return 80, "url_phishing"

    # 5. URL shorteners
    if host in SHORTENER_HOSTS:
        return 22, "url_shortener"

    # 6. Suspicious host containing scam bait words
    bait_keywords = ("nitro", "gift", "steam", "mrbeast", "claim", "robux", "vbucks", "airdrop")
    if any(k in host for k in bait_keywords):
        return 50, "url_bait_host"
    return 0, None


def dhash(image: Image.Image, size: int = 16) -> str:
    """Difference hash; stable across Discord recompression of the same PNG."""
    gray = image.convert("L").resize((size + 1, size), Image.Resampling.LANCZOS)
    pixels = list(gray.get_flattened_data()) if hasattr(gray, "get_flattened_data") else list(gray.getdata())
    bits = []
    width = size + 1
    for y in range(size):
        row = pixels[y * width:(y + 1) * width]
        bits.extend("1" if row[x] > row[x + 1] else "0" for x in range(size))
    value = int("".join(bits), 2)
    return f"{value:0{size * size // 4}x}"


def hamming(a: str, b: str) -> int:
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except Exception:
        return 64


def content_md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def score_text(text: str) -> tuple[int, list[str]]:
    reasons: list[str] = []
    score = 0
    if not text:
        return 0, reasons
    n = normalize(text)
    if CELEBRITY_RE.search(n):
        score += 28
        reasons.append("celebridad_giveaway")
    if GIVEAWAY_RE.search(n):
        score += 24
        reasons.append("lenguaje_sorteo")
    if CLAIM_RE.search(n):
        score += 18
        reasons.append("cta_reclamar")
    if INVITE_OBFUSCATED_RE.search(n) and "nitro" in n:
        score += 20
        reasons.append("invite_nitro")
    if zalgo_ratio(text) > 0.25:
        score += 12
        reasons.append("zalgo")
    # @everyone / @here in a giveaway pitch
    if ("@everyone" in n or "@here" in n) and score:
        score += 12
        reasons.append("ping_masivo")
    return score, reasons


def score_urls(urls: list[str], guild_id: int = 0) -> tuple[int, list[str]]:
    score = 0
    reasons: list[str] = []
    risky = 0
    for url in urls:
        pts, why = url_is_phishy(url, guild_id=guild_id)
        if pts:
            score += pts
            risky += 1
            if why and why not in reasons:
                reasons.append(why)
        elif is_safe_url(url):
            # Official YouTube/Twitter/Steam/Roblox links are not the malware kit.
            score -= 8
            reasons.append("url_legitima")
    if risky >= 2:
        score += 10
        reasons.append("varios_enlaces_raros")
    if not risky:
        return 0, []
    return max(0, score), reasons


def combine_score(*, text_score: int, url_score: int, image: bool, known_hash: bool,
                  silent_member: bool, everyone: bool, staff: bool,
                  all_urls_safe: bool = False) -> tuple[int, list[str]]:
    """Final 0–100 score. Need bait + delivery so talking about MrBeast is safe."""
    extra: list[str] = []
    score = text_score + url_score
    delivery = url_score >= 20 or known_hash
    bait = text_score >= 20 or known_hash
    if image and delivery:
        score += 18
        extra.append("imagen_mas_enlace")
    if known_hash:
        score += 45
        extra.append("imagen_conocida")
    if silent_member and image and (delivery or bait):
        score += 16
        extra.append("cuenta_callada")
    if everyone and (delivery or bait):
        score += 10
        extra.append("everyone")
    if staff and score >= 40:
        score += 8
        extra.append("cuenta_staff")  # stolen admin tokens are the worst case
    # If direct phishing link was confirmed, ensure it meets high/critical threshold even without an image
    if url_score >= 70:
        score = max(score, url_score)
    # If all links are verified safe platforms and no phishing host → clamp hard to prevent false alarms
    elif all_urls_safe and url_score == 0 and not known_hash:
        score = min(score, 25)
    # Talking about MrBeast with a YouTube link and no phishing host → clamp
    elif url_score == 0 and not known_hash and not delivery:
        score = min(score, 35)
    return min(100, max(0, score)), extra


def verdict(score: int) -> str:
    if score >= 80:
        return "critical"
    if score >= 62:
        return "high"
    if score >= 45:
        return "medium"
    return "low"
