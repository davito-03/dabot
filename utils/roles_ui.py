"""Reusable UI components for interactive autorole button and dropdown panels."""

from __future__ import annotations

import discord


def _parse_emoji(raw: str | None):
    if not raw:
        return None
    raw = raw.strip()
    if not raw:
        return None
    try:
        return discord.PartialEmoji.from_str(raw)
    except Exception:
        return raw


class AutoroleButton(discord.ui.Button):
    """Persistent-ID role toggle button (`rr_<role_id>`)."""

    def __init__(self, role: discord.Role, label: str, emoji: str | None = None):
        kwargs = {
            "style": discord.ButtonStyle.secondary,
            "label": (label or role.name)[:80],
            "custom_id": f"rr_{role.id}",
        }
        parsed = _parse_emoji(emoji)
        if parsed:
            kwargs["emoji"] = parsed
        super().__init__(**kwargs)


def build_autorole_view(title: str, description: str, options: list) -> tuple[discord.Embed, discord.ui.View]:
    """Build an embed + View pair populated with AutoroleButton toggles."""
    embed = discord.Embed(title=title[:256], description=description[:4000], color=0xE23D28)
    embed.set_footer(text="Pulsa de nuevo para quitar el rol · Dabot")
    view = discord.ui.View(timeout=None)
    for name, role, emoji in options[:25]:
        if not role:
            continue
        view.add_item(AutoroleButton(role, name, emoji))
        mention = role.mention if hasattr(role, "mention") else str(role)
        embed.add_field(name=f"{emoji or '•'} {name}", value=mention, inline=True)
    return embed, view


class RoleDropdownSelect(discord.ui.Select):
    """Persistent-ID role selection dropdown (`dabot:roleselect`)."""

    def __init__(self, options: list[discord.SelectOption], placeholder: str = "Elige tus roles...", max_values: int = 1):
        super().__init__(
            placeholder=placeholder[:100],
            min_values=0,
            max_values=min(max(1, max_values), len(options)),
            options=options[:25],
            custom_id="dabot:roleselect",
        )


def build_dropdown_view(
    title: str,
    description: str,
    options: list[discord.SelectOption],
    placeholder: str,
    max_values: int,
) -> tuple[discord.Embed, discord.ui.View]:
    """Build an embed + View pair containing a RoleDropdownSelect menu."""
    embed = discord.Embed(title=title[:256], description=description[:4000], color=0x3498DB)
    embed.set_footer(text="Despliega el menú para obtener o quitar roles · Dabot")
    view = discord.ui.View(timeout=None)
    view.add_item(RoleDropdownSelect(options, placeholder=placeholder, max_values=max_values))
    return embed, view


async def handle_role_selection(interaction: discord.Interaction, selected_values: list[str]) -> None:
    """Toggle roles matching `selected_values` from a `dabot:roleselect` dropdown."""
    guild = interaction.guild
    member = interaction.user
    if not isinstance(member, discord.Member) or not guild:
        return

    menu_role_ids = set()
    if interaction.message and interaction.message.components:
        for action_row in interaction.message.components:
            for comp in getattr(action_row, "children", []):
                if getattr(comp, "custom_id", "").startswith("dabot:roleselect") and hasattr(comp, "options"):
                    for opt in comp.options:
                        try:
                            menu_role_ids.add(int(opt.value))
                        except Exception:
                            pass

    selected_ids = {int(v) for v in selected_values if v.isdigit()}
    if not menu_role_ids:
        menu_role_ids = selected_ids

    bot_top_role = guild.me.top_role

    to_add = []
    to_remove = []
    skipped = []

    for r_id in menu_role_ids:
        role = guild.get_role(r_id)
        if not role:
            continue
        if role >= bot_top_role or role.managed or role.permissions.administrator:
            skipped.append(role.name)
            continue

        if r_id in selected_ids:
            if role not in member.roles:
                to_add.append(role)
        else:
            if role in member.roles:
                to_remove.append(role)

    try:
        if to_add:
            await member.add_roles(*to_add, reason="Selección interactiva de roles en dropdown Dabot")
        if to_remove:
            await member.remove_roles(*to_remove, reason="Selección interactiva de roles en dropdown Dabot")
    except discord.Forbidden:
        await interaction.response.send_message(
            "❌ Error de permisos: No puedo gestionar algunos roles debido a la jerarquía.",
            ephemeral=True,
        )
        return

    lines = ["**Roles actualizados:**"]
    if to_add:
        lines.append("➕ **Añadidos:** " + ", ".join(r.mention for r in to_add))
    if to_remove:
        lines.append("➖ **Retirados:** " + ", ".join(r.mention for r in to_remove))
    if skipped:
        lines.append(f"⚠️ *(Sin permisos para gestionar: {', '.join(skipped)})*")
    if not to_add and not to_remove and not skipped:
        lines.append("No hubo cambios en tus roles.")

    await interaction.response.send_message("\n".join(lines), ephemeral=True)
