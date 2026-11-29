import asyncio
import os
import sys
import discord
from discord.ext import commands

async def audit():
    import main
    bot = main.bot
    # Database is initialized in main
    await bot.db.setup()
    import aiohttp
    bot.session = aiohttp.ClientSession()

    await main.load_extensions()

    print(f"Total cogs loaded: {len(bot.cogs)}")

    # 1. Audit Help Initial Embed
    print("\n--- 1. Auditing Initial /help Embed ---")
    from cogs.utility import HIDDEN_COGS, COG_EMOJIS, HELP_COG_NOTES, _one_line, HelpSelectView, HelpSelect
    
    # Mock author
    class MockUser:
        id = 123456789
        display_name = "TestUser"
        guild = None
        display_avatar = type("Avatar", (), {"url": "https://example.com/avatar.png"})()

    user = MockUser()

    # Test initial embed for 'es' and 'en'
    for lang in ['es', 'en']:
        ping = 25
        cogs_count = len([c for c in bot.cogs if c not in HIDDEN_COGS])
        embed = discord.Embed(
            title=bot.i18n.get("help.title", lang) or "Ayuda Dabot",
            description=bot.i18n.get("help.description", lang) or "Elige una categoría en el menú.",
            color=discord.Color.from_rgb(43, 45, 49)
        )
        if lang == 'es':
            embed.add_field(
                name="Cómo usarlo",
                value=(
                    "Elige una categoría abajo. Los **nombres slash van en inglés** (Discord no acepta tildes en el nombre).\n"
                    "`/start` configura el servidor · `/dashboard` abre el panel."
                ),
                inline=False
            )
            embed.add_field(
                name="Web — dabot.davito.es",
                value=(
                    "• Panel: módulos, Discord, sanciones, backups, plantillas\n"
                    "• Verificación: `/verify` + rastreo de multicuentas\n"
                    "• **Tickets**: el historial se guarda en la web, no hace falta canal de transcripciones\n"
                    "• Admin global (creador): todos los servidores y casos de alts\n"
                    "• Premium: [dabot.davito.es/premium](https://dabot.davito.es/premium)"
                ),
                inline=False
            )
            embed.add_field(
                name="Seguridad",
                value=(
                    "• `/radar status` — cuentas hackeadas (MrBeast / Nitro). Clic derecho → **Hijack check**\n"
                    "• Clic derecho en un usuario → **Warn / Timeout / Ban**\n"
                    "• `/sugerir` — ideas para Dabot (owners/admins). Te responden por MD\n"
                    "• `/panic` — lockdown inmediato · `/mod timeleft` · `/mod appeal`\n"
                    "• `/recovered` — si te silenciaron por secuestro y ya cambiaste la contraseña\n"
                    "• `/verification setup` — verificación por navegador\n"
                    "• `/antiraid setup` · AutoMod en el panel"
                ),
                inline=False
            )
            embed.add_field(
                name="Premium",
                value=(
                    "Gratis: tickets, niveles, economía, automod, radar, logs, panel.\n"
                    "**De pago** (mensual / anual / vitalicio): IA al mencionar a Dabot, `/tldr`, backups completos, comandos custom, cartas a medida.\n"
                    "`/premium status` · el creador activa con `/premium grant`"
                ),
                inline=False
            )
            embed.add_field(
                name="Estado",
                value=f"Latencia `{ping}ms` · {cogs_count} módulos · {len(bot.guilds)} servidores",
                inline=False
            )

        print(f"Initial Embed ({lang}): title={len(embed.title or '')}, desc={len(embed.description or '')}, total_len={len(embed)}, fields={len(embed.fields)}")
        for f in embed.fields:
            if len(f.name) > 256:
                print(f"  [ERROR] Field name > 256: {f.name[:30]}")
            if len(f.value) > 1024:
                print(f"  [ERROR] Field value > 1024 ({len(f.value)}): {f.name}")
        if len(embed) > 6000:
            print(f"  [ERROR] Total embed length > 6000 ({len(embed)})")

    # 2. Audit HelpSelectView component rows and options
    print("\n--- 2. Auditing HelpSelectView ---")
    view = HelpSelectView(bot, user)
    print(f"HelpSelectView total items: {len(view.children)}")
    # Check action rows
    # Discord allows max 5 action rows.
    # Each Select item occupies 1 full row.
    # Button items can share a row (up to 5 buttons per row).
    select_count = sum(1 for item in view.children if isinstance(item, discord.ui.Select))
    button_count = sum(1 for item in view.children if isinstance(item, discord.ui.Button))
    button_rows = (button_count + 4) // 5 if button_count > 0 else 0
    total_rows = select_count + button_rows
    print(f"Selects: {select_count}, Buttons: {button_count}, Total Estimated Rows: {total_rows}")
    if total_rows > 5:
        print(f"  [CRITICAL ERROR] HelpSelectView has {total_rows} rows (> 5 allowed by Discord)!")

    # Check each select option length
    for item in view.children:
        if isinstance(item, discord.ui.Select):
            if len(item.options) > 25:
                print(f"  [ERROR] Select has > 25 options: {len(item.options)}")
            for opt in item.options:
                if len(opt.label) > 100:
                    print(f"  [ERROR] SelectOption label > 100 ({len(opt.label)}): {opt.label}")
                if len(opt.value) > 100:
                    print(f"  [ERROR] SelectOption value > 100 ({len(opt.value)}): {opt.value}")
                if opt.description and len(opt.description) > 100:
                    print(f"  [ERROR] SelectOption description > 100 ({len(opt.description)}): {opt.description}")

    # 3. Audit every Cog's Help callback embed
    print("\n--- 3. Auditing Help callback embed for every Cog ---")
    oversized_cogs = []
    for cog_name, cog in bot.cogs.items():
        if cog_name in HIDDEN_COGS:
            continue
        emoji = COG_EMOJIS.get(cog_name, "📂")
        title_fmt = f"{emoji} {cog_name}"
        embed = discord.Embed(title=_one_line(str(title_fmt), 256), color=discord.Color.blurple())
        footer_text = f"Solicitado por {user.display_name}"
        embed.set_footer(text=_one_line(str(footer_text), 200))

        commands_list = cog.get_commands()
        processed_text = []
        processed_names = set()

        def get_command_signature(cmd, parent_name=""):
            prefix = "/" if getattr(cmd, "app_command", None) is not None else "!"
            full_name = f"{parent_name} {cmd.name}".strip()
            if isinstance(cmd, commands.Group):
                lines = []
                for child in cmd.commands:
                    lines.extend(get_command_signature(child, full_name))
                return lines
            desc = cmd.description or "—"
            params = []
            try:
                for name, param in cmd.clean_params.items():
                    params.append(f"<{name}>" if param.required else f"[{name}]")
            except Exception:
                pass
            param_str = (" " + " ".join(params)) if params else ""
            return [f"`{prefix}{full_name}{param_str}`\n↳ *{desc}*"]

        for command in commands_list:
            if command.hidden:
                continue
            try:
                processed_text.extend(get_command_signature(command))
                processed_names.add(command.name.lower())
            except Exception:
                continue

        if hasattr(cog, "__cog_app_commands__"):
            for app_cmd in cog.__cog_app_commands__:
                if app_cmd.name.lower() in processed_names:
                    continue
                try:
                    if isinstance(app_cmd, discord.app_commands.Group):
                        for sub in app_cmd.commands:
                            desc = sub.description or "—"
                            params = []
                            for p in getattr(sub, "parameters", []) or []:
                                params.append(f"<{p.name}>" if p.required else f"[{p.name}]")
                            param_str = (" " + " ".join(params)) if params else ""
                            processed_text.append(f"`/{app_cmd.name} {sub.name}{param_str}`\n↳ *{desc}*")
                    else:
                        desc = getattr(app_cmd, "description", None) or "—"
                        params = []
                        for p in getattr(app_cmd, "parameters", []) or []:
                            params.append(f"<{p.name}>" if p.required else f"[{p.name}]")
                        param_str = (" " + " ".join(params)) if params else ""
                        processed_text.append(f"`/{app_cmd.name}{param_str}`\n↳ *{desc}*")
                except Exception:
                    continue

        extras = HELP_COG_NOTES.get(cog_name)
        if extras:
            processed_text.insert(0, extras)
        total_content = "\n\n".join(processed_text)
        raw_len = len(total_content)
        if len(total_content) > 3900:
            total_content = total_content[:3900] + "\n\n… el resto está en dabot.davito.es/help"
        embed.description = total_content or "*No hay comandos en esta categoría.*"

        embed_len = len(embed)
        if raw_len > 3900:
            print(f"  [NOTE] Cog '{cog_name}' exceeded 3900 chars (raw={raw_len}), successfully truncated to {len(embed.description)} chars.")
        if len(embed.description) > 4096:
            print(f"  [ERROR] Cog '{cog_name}' embed.description > 4096 ({len(embed.description)})")
            oversized_cogs.append(cog_name)
        if embed_len > 6000:
            print(f"  [ERROR] Cog '{cog_name}' total embed length > 6000 ({embed_len})")
            oversized_cogs.append(cog_name)

    print(f"Audit completed. Oversized cogs: {oversized_cogs}")

    await bot.session.close()
    await bot.db.close()

if __name__ == "__main__":
    asyncio.run(audit())
