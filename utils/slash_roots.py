"""Helpers for composing Discord app_commands groups across multiple cogs."""

from __future__ import annotations

import os
from typing import Dict, Optional

import discord
from discord import app_commands
from discord.ext import commands


class PermissionGroup(app_commands.Group):
    """Subgroup enforcing guild/custom-staff permissions cleanly when nested."""

    def __init__(self, *, required_perms: Optional[dict[str, bool]] = None, **kwargs):
        super().__init__(**kwargs)
        self._required_perms: dict[str, bool] = dict(required_perms or {})

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not self._required_perms:
            return True

        bot_owner = getattr(interaction.client, "super_owner_id", None)
        if not bot_owner:
            try:
                bot_owner = int(os.environ.get("SUPER_OWNER_ID", "0") or 0)
            except ValueError:
                bot_owner = 0
        if bot_owner and interaction.user and interaction.user.id == bot_owner:
            return True

        perms = interaction.permissions
        missing = [p for p, req in self._required_perms.items() if getattr(perms, p, False) != req]
        if not missing:
            return True

        try:
            from utils.permissions import check_custom_staff_permission, map_discord_perms_to_custom

            custom_perm = map_discord_perms_to_custom(self._required_perms)
            if custom_perm and interaction.guild:
                if check_custom_staff_permission(interaction.guild_id, interaction.user, custom_perm, interaction.channel):
                    return True
        except Exception:
            pass

        raise app_commands.MissingPermissions(missing or list(self._required_perms.keys()))


SECURITY_ROOT_NAME = "security"
SECURITY_ROOT_DESCRIPTION = "Protección y moderación automatizada del servidor."
SECURITY_ROOT_PERMISSIONS = discord.Permissions(manage_guild=True)


def attach_security_subgroup(
    bot: commands.Bot,
    cog: commands.Cog,
    subgroup: app_commands.Group,
) -> app_commands.Group:
    """Attach a security module subgroup under `/security`."""
    return attach_subgroup(
        bot,
        cog,
        subgroup,
        root_name=SECURITY_ROOT_NAME,
        root_description=SECURITY_ROOT_DESCRIPTION,
        root_permissions=SECURITY_ROOT_PERMISSIONS,
    )


def _registry(bot: commands.Bot) -> Dict[str, list[app_commands.Command]]:
    reg = getattr(bot, "_slash_subcommand_registry", None)
    if reg is None:
        reg = {}
        setattr(bot, "_slash_subcommand_registry", reg)
    return reg


def get_or_create_root(
    tree: app_commands.CommandTree,
    name: str,
    description: str,
    default_permissions: Optional[discord.Permissions] = None,
) -> app_commands.Group:
    """Return an existing top-level app_commands.Group or register a new one."""
    existing = tree.get_command(name)
    if isinstance(existing, app_commands.Group):
        return existing
    root = app_commands.Group(
        name=name,
        description=description,
        default_permissions=default_permissions,
    )
    tree.add_command(root)
    return root


def attach_subgroup(
    bot: commands.Bot,
    cog: commands.Cog,
    subgroup: app_commands.Group,
    *,
    root_name: str,
    root_description: str,
    root_permissions: Optional[discord.Permissions] = None,
) -> app_commands.Group:
    """Attach a cog-bound subgroup under a shared root group without top-level registration."""
    root = get_or_create_root(
        bot.tree,
        root_name,
        root_description,
        default_permissions=root_permissions,
    )
    cog.__cog_app_commands__ = [c for c in cog.__cog_app_commands__ if c is not subgroup]
    subgroup.parent = None
    root.add_command(subgroup, override=True)
    return root


def detach_subgroup(bot: commands.Bot, root_name: str, subgroup_name: str) -> None:
    """Remove a subgroup from a shared root, pruning the root if it becomes empty."""
    root = bot.tree.get_command(root_name)
    if isinstance(root, app_commands.Group):
        root.remove_command(subgroup_name)
        if not root.commands:
            bot.tree.remove_command(root_name)


def attach_subcommand(
    bot: commands.Bot,
    cog: commands.Cog,
    command: app_commands.Command,
    *,
    root_name: str,
) -> None:
    """Attach a cog-bound app_commands.Command onto a group owned by another cog."""
    cog.__cog_app_commands__ = [c for c in cog.__cog_app_commands__ if c is not command]
    command.parent = None

    reg = _registry(bot)
    entries = reg.setdefault(root_name, [])
    entries[:] = [c for c in entries if c.name != command.name]
    entries.append(command)

    root = bot.tree.get_command(root_name)
    if isinstance(root, app_commands.Group):
        root.add_command(command, override=True)


def detach_subcommand(bot: commands.Bot, root_name: str, command_name: str) -> None:
    """Detach an externally registered subcommand when its owning cog unloads."""
    reg = _registry(bot)
    if root_name in reg:
        reg[root_name] = [c for c in reg[root_name] if c.name != command_name]
    root = bot.tree.get_command(root_name)
    if isinstance(root, app_commands.Group):
        root.remove_command(command_name)


def flush_root_attachments(bot: commands.Bot, root_group: app_commands.Group) -> None:
    """Attach any pending external subcommands waiting for `root_group` to be loaded."""
    reg = _registry(bot)
    for cmd in reg.get(root_group.name, []):
        cmd.parent = None
        root_group.add_command(cmd, override=True)
