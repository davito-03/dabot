"""Modelos Pydantic de la API de la dashboard (peticiones y respuestas).

Viven aparte para que cualquier router pueda usarlos al registrarse sin
importar a otros routers (FastAPI evalúa las anotaciones al decorar).
"""
from typing import Any, Optional

from pydantic import BaseModel, Field


class AppealSubmissionRequest(BaseModel):
    infraction_id: int
    appeal_reason: str


class LastFMSetRequest(BaseModel):
    username: str


class PremiumUserModel(BaseModel):
    user_id: str | int
    action: str
    duration_days: int = 30
    plan: str = "monthly"


class PremiumGuildModel(BaseModel):
    guild_id: str | int
    action: str
    duration_days: int = 30
    plan: str = "lifetime"


class LiveSendModel(BaseModel):
    content: str = Field(min_length=1, max_length=2000)


class AnnouncementConfigModel(BaseModel):
    channel_id: str | int | None = None


class AnnouncementSendModel(BaseModel):
    content: str = Field(min_length=1, max_length=2000)


class AnnouncementEditModel(BaseModel):
    content: str = Field(min_length=1, max_length=2000)
    plan: str = "monthly"


class AltNetworkPayload(BaseModel):
    guild_id: int
    enabled: bool = True
    note: str = ""


class TemplateApplyPayload(BaseModel):
    template_id: str
    lang: str = "es"
    wipe: bool = True


class ClientErrorReport(BaseModel):
    kind: str = Field("error", max_length=32)
    message: str = Field(..., min_length=1, max_length=500)
    source: str = Field("", max_length=300)
    line: int = Field(0, ge=0, le=10_000_000)
    column: int = Field(0, ge=0, le=10_000_000)
    stack: str = Field("", max_length=1500)
    page: str = Field("", max_length=300)


class LotteryBuyRequest(BaseModel):
    amount: int = Field(1, ge=1, le=10)


class ShopItemModel(BaseModel):
    item_name: Optional[str] = None
    name: Optional[str] = None
    price: int
    description: Optional[str] = ""
    role_id: Optional[Any] = None


class PanelPayload(BaseModel):
    channel_id: str
    message: str | None = None


class RolePayload(BaseModel):
    name: str | None = None
    color: int | None = None
    hoist: bool | None = None
    mentionable: bool | None = None
    permissions: str | None = None


class MemberPatchPayload(BaseModel):
    nick: str | None = None
    roles: list[str] | None = None
    timeout_minutes: int | None = None
    reason: str | None = None


class KickBanPayload(BaseModel):
    reason: str = "Acción desde el panel de Dabot"


class GuildDiscordPayload(BaseModel):
    name: str | None = None
    verification_level: int | None = None
    default_message_notifications: int | None = None
    afk_timeout: int | None = None
    rules: str | None = None


class WebhookCreatePayload(BaseModel):
    channel_id: str
    name: str
    avatar: str | None = None


class WebhookSendPayload(BaseModel):
    webhook_url: str | None = None
    webhook_id: str | None = None
    content: str | None = None
    username: str | None = None
    avatar_url: str | None = None
    embed_title: str | None = None
    embed_description: str | None = None
    embed_color: str | None = None


class EmbedFieldModel(BaseModel):
    name: str
    value: str
    inline: bool = False


class SendEmbedRequest(BaseModel):
    channel_id: str
    content: Optional[str] = None
    title: Optional[str] = None
    title_url: Optional[str] = None
    description: Optional[str] = None
    color: Optional[str] = "#5865F2"
    author_name: Optional[str] = None
    author_icon: Optional[str] = None
    author_url: Optional[str] = None
    thumbnail_url: Optional[str] = None
    image_url: Optional[str] = None
    footer_text: Optional[str] = None
    footer_icon: Optional[str] = None
    include_timestamp: bool = False
    fields: Optional[list[EmbedFieldModel]] = None


class RolePermissionsPayload(BaseModel):
    role_id: int
    permissions: list[str]
    scope_type: str
    scoped_channels: list[str] | None = None


class CanvasCardConfig(BaseModel):
    background_url: Optional[str] = None
    overlay_opacity: float = Field(default=0.4, ge=0.0, le=1.0)
    primary_color: str = Field(default="#5865F2")
    accent_color: str = Field(default="#00FF88")
    font_family: str = Field(default="Poppins")
    badge_style: str = Field(default="modern")
    welcome_text: Optional[str] = "¡Bienvenido a la comunidad!"


class InfractionPayload(BaseModel):
    user_id: int
    type: str
    reason: str


class AppealPayload(BaseModel):
    infraction_id: int
    reason: str


class AppealResolvePayload(BaseModel):
    action: str
    response: str


class NukePayload(BaseModel):
    confirm_name: str


class AntiraidPayload(BaseModel):
    enabled: bool = False
    join_threshold: int = 10
    window_seconds: int = 10
    alert_channel_id: str | None = None
    lockdown_minutes: int = 5


class AppealMessageRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=1500)


class MusicCommandModel(BaseModel):
    command: str
    payload: dict = Field(default_factory=dict)


class AiMusicSessionRequest(BaseModel):
    prompt: str = Field(..., min_length=2, max_length=500)


class InternalAiPlaylistRequest(BaseModel):
    prompt: str = Field(..., min_length=2, max_length=500)


class PlaylistCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    tracks: list[dict] = []


class VerifyFingerprint(BaseModel):
    guild_id: str | int
    timezone: str = ""
    timezone_offset: int | None = None
    lang: str = ""
    platform: str = ""
    hardware: int | float = 0
    memory: int | float = 0
    screen: str = ""
    touch: int | float = 0
    canvas: str = ""
    webgl: str = ""
    audio: str = ""
    webrtc_ips: list[str] = Field(default_factory=list)
    js_device_id: str = ""
    challenge_token: str = ""
    challenge_pick: int | None = None
    turnstile_token: str = ""
    website: str = ""  # honeypot; must be empty


class VerificationSettingsPayload(BaseModel):
    security_level: str = "normal"
    min_account_age_days: int = 0
    block_default_avatar: bool = False
    quarantine_alts: bool = True
    cross_server_check: bool = True


class AltCaseActionPayload(BaseModel):
    action: str


class GuildConfigModel(BaseModel):
    prefix: str
    language: str
    leveling_enabled: bool
    text_xp_min: int
    text_xp_max: int
    voice_xp_min: int
    voice_xp_max: int
    level_up_channel: str | None = None
    leaderboard_channel: str | None = None


class ChannelPayload(BaseModel):
    name: str | None = None
    type: int = 0
    topic: str | None = None
    parent_id: str | None = None
    nsfw: bool | None = None
    rate_limit_per_user: int | None = None
    bitrate: int | None = None
    user_limit: int | None = None
    position: int | None = None


class RulesPayload(BaseModel):
    rules: str
