"""Presentation for one guild.

The official Nexo guild uses Nexo's palette, footer and card assets.
Every other guild keeps Dabot's own name, color and currency label.
Nothing here changes the bot's global username or avatar.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from utils.nexo_scope import OFFICIAL_GUILD_ID

_ASSETS = Path(__file__).resolve().parents[1] / "assets" / "nexo"


@dataclass(frozen=True)
class Presentation:
    guild_id: str
    name: str
    footer: str
    currency: str
    currency_emoji: str
    color: int
    eco_color: int
    welcome: Path | None
    levelup: Path | None
    boost: Path | None
    font: Path | None
    nickname: str | None


def for_guild(guild_id: str | int | None) -> Presentation:
    gid = str(guild_id or "")
    if gid == str(OFFICIAL_GUILD_ID):
        images = _ASSETS / "images"
        fonts = _ASSETS / "fonts"
        return Presentation(
            guild_id=gid,
            name="Nexo",
            footer="Nexo · gatitos y caos",
            currency="nexocoin",
            currency_emoji="🪙",
            color=0xFF8FAB,
            eco_color=0xF4C430,
            welcome=images / "welcome.png",
            levelup=images / "levelup.png",
            boost=images / "boosts.png",
            font=fonts / "Inter-Regular.ttf",
            nickname="Nexo",
        )
    return Presentation(
        guild_id=gid,
        name="Dabot",
        footer="Dabot · dabot.davito.es",
        currency="monedas",
        currency_emoji="🪙",
        color=0x5865F2,
        eco_color=0x00FF88,
        welcome=None,
        levelup=None,
        boost=None,
        font=None,
        nickname=None,
    )
