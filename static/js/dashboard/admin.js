// Admin global (superusuario): diagnóstico, logs, anuncios, servidores del bot, consola en vivo, premium y privacidad.
// Parte de la dashboard (static/js/dashboard/*.js). Los ficheros se cargan en orden
// (core → moderation → tickets → discord → admin → music → economy) y comparten el ámbito global de la página.

function createRemoteInviteForCurrentGuild() {
    const g = guildsCache[currentGuildId];
    return createRemoteInvite(currentGuildId, g && g.name ? g.name : currentGuildId);
}

function showGlobalAdmin() {
    window.location.href = "/admin";
}

async function loadAdminDiagnostics() {
    try {
        const data = await (await fetch("/api/admin/diagnostics")).json();
        setText("diag-lvl-count", data.total_level_records);
        setText("diag-u-count", data.premium_users_count);
        setText("diag-g-count", data.premium_guilds_count);
        setText("diag-bot-guilds", data.bot_guilds);
        setText("diag-sys-cpu", data.sys_cpu + "%");
        setText("diag-sys-ram", data.sys_ram + "%");
        if ($("diag-cpu-bar")) $("diag-cpu-bar").style.width = Math.min(100, data.sys_cpu) + "%";
        if ($("diag-ram-bar")) $("diag-ram-bar").style.width = Math.min(100, data.sys_ram) + "%";
        setText("diag-alt-pending", data.alt_cases_pending);
        setText("diag-alt-sights", data.alt_sightings);
        setText("diag-verify-people", data.verifications_people);
        const plist = $("adm-premium-list");
        if (plist) {
            const g = data.premium_guilds || [];
            plist.innerHTML = g.length ? g.map(p => `<div class="switch-row"><div><b>${p.guild_id}</b><p>${p.label || p.plan} · ${p.active ? t("dash.active") : t("dash.expired")} · ${String(p.expires_at || "").slice(0,10)}</p></div></div>`).join("") : `<p class="sub">${t("dash.empty.premium_none")}</p>`;
        }
    } catch (e) { console.error(e); }
}

let liveLogsInterval = null;

let currentLogFilename = "";

async function loadAdminLiveLogs() {
    const term = $("live-logs-terminal");
    const linesSelect = $("live-logs-lines");
    const lines = linesSelect ? linesSelect.value : 200;
    try {
        const res = await fetch(`/api/admin/live-logs?lines=${lines}`);
        if (!res.ok) {
            if (term) term.innerText = `Error cargando logs: ${res.status} ${res.statusText}`;
            return;
        }
        const data = await res.json();
        currentLogFilename = data.filename || "";
        const sub = $("live-logs-sub");
        if (sub && data.filename) {
            sub.innerText = `Archivo activo: ${data.filename} (${data.returned_lines} de ${data.total_lines} líneas)`;
        }
        if (!term) return;
        if (!data.lines || data.lines.length === 0) {
            term.innerText = "No hay registros disponibles en este momento.";
            return;
        }

        const formatted = data.lines.map(line => {
            const escaped = htmlEscape(line);
            if (line.includes("[ERROR]") || line.includes("CRITICAL")) {
                return `<span style="color:#ff7b72">${escaped}</span>`;
            } else if (line.includes("[WARNING]")) {
                return `<span style="color:#d29922">${escaped}</span>`;
            } else if (line.includes("[INFO]")) {
                return `<span style="color:#7ee787">${escaped}</span>`;
            } else if (line.includes("[DEBUG]")) {
                return `<span style="color:#8b949e">${escaped}</span>`;
            }
            return escaped;
        }).join("\n");

        const wasAtBottom = term.scrollHeight - term.clientHeight <= term.scrollTop + 60;
        term.innerHTML = formatted;
        if (wasAtBottom) {
            term.scrollTop = term.scrollHeight;
        }
    } catch (e) {
        if (term) term.innerText = `Error de conexión: ${e.message}`;
    }
}

function toggleLiveLogsAuto(enable) {
    if (liveLogsInterval) {
        clearInterval(liveLogsInterval);
        liveLogsInterval = null;
    }
    const badge = $("live-logs-badge");
    const check = $("live-logs-auto");
    if (check) check.checked = Boolean(enable);
    if (enable) {
        if (badge) {
            badge.innerText = "En vivo";
            badge.style.color = "var(--green)";
            badge.style.background = "rgba(0,255,136,0.15)";
        }
        liveLogsInterval = setInterval(() => {
            const adminView = $("view-admin");
            if (adminView && !adminView.classList.contains("hidden")) {
                loadAdminLiveLogs();
            } else {
                clearInterval(liveLogsInterval);
                liveLogsInterval = null;
            }
        }, 5000);
    } else {
        if (badge) {
            badge.innerText = "Pausado";
            badge.style.color = "var(--warn)";
            badge.style.background = "rgba(255,193,7,0.15)";
        }
    }
}

function downloadCurrentLog() {
    const term = $("live-logs-terminal");
    if (!term) return;
    const text = term.innerText;
    const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = currentLogFilename || "dabot_session.log";
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}

async function loadAdminAnnouncements() {
    const list = $("adm-announcement-guilds");
    if (!list) return;
    try {
        const res = await fetch("/api/admin/announcements");
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || t("dash.config_load_fail"));
        list.innerHTML = data.length ? data.map(g => {
            const options = [`<option value="">Predeterminado (general)</option>`].concat((g.channels || []).map(ch =>
                `<option value="${htmlEscape(ch.id)}" ${String(ch.id) === String(g.configured_channel_id || "") ? "selected" : ""}>#${htmlEscape(ch.name)} (${htmlEscape(ch.id)})</option>`
            )).join("");
            const effective = g.effective_channel ? t("dash.now_channel", {name: htmlEscape(g.effective_channel.name)}) : t("dash.no_channel");
            return `<div class="switch-row"><div><b>${htmlEscape(g.guild_name)}</b><p class="mono">${htmlEscape(g.guild_id)} · ${effective}</p></div><div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><select id="adm-ann-channel-${htmlEscape(g.guild_id)}">${options}</select><button class="btn btn-ghost btn-sm" data-onclick="saveAnnouncementChannel('${htmlEscape(g.guild_id)}')">Guardar</button></div></div>`;
        }).join("") : `<div class="empty">${t("dash.bot_no_guilds")}</div>`;
        loadRecentAnnouncements();
    } catch (e) {
        list.innerHTML = `<div class="empty">${htmlEscape(e.message || t("dash.empty.load_fail"))}</div>`;
    }
}

async function loadRecentAnnouncements() {
    const list = $("adm-announcement-recent");
    if (!list) return;
    try {
        const res = await fetch("/api/admin/announcements/recent");
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || t("dash.history_load_fail"));
        list.innerHTML = data.length ? `<h4 style="margin-bottom:0">${t("dash.announce.recent")}</h4>` + data.map(a =>
            `<div class="switch-row"><div style="flex:1;min-width:240px"><p class="mono">${htmlEscape(a.created_at)} · ${t("dash.announce.delivered_line", {sent:a.sent, total:a.total})}</p><textarea id="adm-ann-edit-${htmlEscape(a.source_message_id)}" rows="2" maxlength="2000">${htmlEscape(a.content)}</textarea></div><button class="btn btn-ghost btn-sm" data-onclick="editGlobalAnnouncement('${htmlEscape(a.source_message_id)}')">Guardar edición</button></div>`
        ).join("") : "";
    } catch (e) { console.error(e); }
}

async function editGlobalAnnouncement(sourceId) {
    const input = document.getElementById(`adm-ann-edit-${sourceId}`);
    const content = (input?.value || "").trim();
    if (!content) return toast("El anuncio no puede estar vacío", "warning");
    const res = await fetch(`/api/admin/announcements/${encodeURIComponent(sourceId)}`, {
        method: "PATCH", headers: {"Content-Type": "application/json"}, body: JSON.stringify({content})
    });
    const data = await res.json().catch(() => ({}));
    toast(res.ok ? `Edición aplicada: ${data.edited || 0} correctos, ${data.failed || 0} fallidos` : (data.detail || t("dash.edit_fail")), res.ok ? "success" : "error");
    if (res.ok) loadRecentAnnouncements();
}

async function saveAnnouncementChannel(guildId) {
    const select = document.getElementById(`adm-ann-channel-${guildId}`);
    const res = await fetch(`/api/admin/announcements/config/${guildId}`, {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({channel_id: select ? (select.value || null) : null})
    });
    const data = await res.json().catch(() => ({}));
    toast(res.ok ? t("dash.announce.channel_saved") : (data.detail || "No se pudo guardar"), res.ok ? "success" : "error");
    if (res.ok) loadAdminAnnouncements();
}

async function sendGlobalAnnouncement() {
    const input = $("adm-announcement-content");
    const content = (input?.value || "").trim();
    if (!content) return toast("Escribe un anuncio", "warning");
    const result = await Swal.fire({title: t("dash.announce.send_all_title"), text: t("dash.announce.send_all_text"), icon: "warning", showCancelButton: true, background: "#111a30", color: "#fff"});
    if (!result.isConfirmed) return;
    const res = await fetch("/api/admin/announcements/send", {
        method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({content})
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok) {
        input.value = "";
        const extra = (data.failures && data.failures.length)
            ? " · " + data.failures.slice(0, 3).map(f => `${f.guild_name || f.guild_id}: ${(f.error || "").slice(0, 80)}`).join(" · ")
            : "";
        toast(`Anuncio enviado: ${data.delivered || 0} correctos, ${data.failed || 0} fallidos${extra}`, data.failed ? "warning" : "success");
    } else toast(data.detail || t("dash.announce_fail"), "error");
}

let adminGuildsCache = {};

async function loadAdminBotGuilds() {
    try {
        const guilds = await (await fetch("/api/admin/bot-guilds")).json();
        const list = document.getElementById("admin-bot-guilds-list");
        if (!list) return;
        list.innerHTML = "";
        if (!Array.isArray(guilds) || !guilds.length) {
            list.innerHTML = `<div class="empty">${t("dash.bot_no_guilds")}</div>`;
            return;
        }
        guilds.forEach(g => {
            adminGuildsCache[g.id] = g;
            guildsCache[g.id] = Object.assign({}, guildsCache[g.id] || {}, g, { user_role: "owner", via_bot: g.via_bot !== false });
            const iconUrl = g.icon
                ? `https://cdn.discordapp.com/icons/${g.id}/${g.icon}.png`
                : "https://cdn.discordapp.com/embed/avatars/0.png";
            const pending = g.pending_alts ? `<span class="pill risk-high">${g.pending_alts} pendientes</span>` : "";
            const members = g.member_count ? `${g.member_count} miembros` : `${g.active_users} XP`;
            const safeName = (g.name || "").replace(/</g, "").replace(/'/g, "");
            const premiumBtn = g.is_premium
                ? `<button class="btn btn-ghost btn-sm" data-onclick="quickGuildPremium('${g.id}', false)">Quitar Premium</button>`
                : `<button class="btn btn-primary btn-sm" data-onclick="quickGuildPremium('${g.id}', true)">Dar Premium</button>`;
            list.insertAdjacentHTML("beforeend", `<div class="switch-row adm-guild-row" data-name="${htmlEscape((g.name || "").toLowerCase())} ${htmlEscape(g.id)}">
                <div style="display:flex;gap:10px;align-items:center;min-width:0">
                    <img src="${iconUrl}" width="32" height="32" style="border-radius:8px" alt="" data-onerror="this.onerror=null;this.src='https://cdn.discordapp.com/embed/avatars/0.png'">
                    <div style="min-width:0"><b>${safeName}</b><div class="mono">${g.id} · ${members}</div></div>
                    ${g.is_premium ? '<span class="pill vip">Premium</span>' : ""}
                    ${pending}
                </div>
                <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
                    <label class="sub" style="margin:0;display:flex;gap:6px;align-items:center">
                        <input type="checkbox" ${g.alt_share ? "checked" : ""} data-onchange="toggleAltShare('${g.id}', this.checked)"> Red alts
                    </label>
                    ${premiumBtn}
                    <button class="btn btn-primary btn-sm" data-onclick="openAdminGuild('${g.id}')">Abrir panel</button>
                    <button class="btn btn-ghost btn-sm" data-onclick="createRemoteInvite('${g.id}')"><i class="fas fa-user-plus"></i> Invitación</button>
                    <button class="btn btn-ghost btn-sm" data-onclick="liveSelectGuild('${g.id}')">Ver chat</button>
                    <button class="btn btn-danger btn-sm" data-onclick="forceLeaveGuild('${g.id}')">Salir</button>
                </div>
            </div>`);
        });
        fillLiveGuildSelect(guilds);
        const q = $("adm-guild-search");
        if (q && q.value) filterAdminGuilds(q.value);
    } catch (e) { console.error(e); }
}

async function createRemoteInvite(guildId, guildName) {
    guildName = guildName || (guildsCache[guildId] && guildsCache[guildId].name) || (adminGuildsCache[guildId] && adminGuildsCache[guildId].name) || guildId;
    toast("Generando invitación remota...", "info");
    try {
        const res = await fetch(`/api/admin/guilds/${guildId}/create-invite`, { method: "POST" });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
            Swal.fire({
                title: "Error al crear invitación",
                text: data.detail || "No se pudo generar la invitación para este servidor.",
                icon: "error",
                background: "#111a30",
                color: "#fff"
            });
            return;
        }

        const inviteUrl = data.url;
        const isExisting = data.source === "existing";
        const subtitle = isExisting ? "Invitación existente en el servidor:" : "Enlace de invitación generado (válido por 24h):";

        Swal.fire({
            title: `🎉 Invitación para ${htmlEscape(guildName)}`,
            html: `
                <p style="margin-bottom:12px;font-size:14px;color:#94a3b8;">${subtitle}</p>
                <input id="swal-invite-url" readonly value="${htmlEscape(inviteUrl)}" style="width:100%;padding:10px;border-radius:8px;border:1px solid #334155;background:#1e293b;color:#38bdf8;font-family:monospace;text-align:center;font-size:15px;margin-bottom:14px;">
                <div style="display:flex;gap:10px;justify-content:center">
                    <button type="button" class="btn btn-primary btn-sm" data-onclick="navigator.clipboard.writeText(${jsArg(inviteUrl)}); toast('¡Enlace copiado al portapapeles!', 'success');">📋 Copiar enlace</button>
                    <a href="${htmlEscape(inviteUrl)}" target="_blank" class="btn btn-ghost btn-sm" style="text-decoration:none">🚀 Abrir enlace</a>
                </div>
            `,
            showConfirmButton: false,
            showCloseButton: true,
            background: "#111a30",
            color: "#fff"
        });
    } catch (e) {
        toast("Error de conexión al generar la invitación.", "error");
    }
}

function filterAdminGuilds(q) {
    q = (q || "").toLowerCase();
    document.querySelectorAll(".adm-guild-row").forEach(row => {
        row.style.display = !q || (row.dataset.name || "").includes(q) ? "" : "none";
    });
}

function openAdminGuild(guildId) {
    if (window.location.pathname.startsWith("/admin")) {
        window.location.href = `/dashboard?guild=${encodeURIComponent(guildId)}#overview`;
        return;
    }
    const g = adminGuildsCache[guildId] || guildsCache[guildId] || { id: guildId, name: guildId, user_role: "owner", via_bot: true };
    selectGuild(guildId, g);
}

async function forceLeaveGuild(guildId, guildName) {
    guildName = guildName || (adminGuildsCache[guildId] && adminGuildsCache[guildId].name) || (guildsCache[guildId] && guildsCache[guildId].name) || guildId;
    const { isConfirmed } = await Swal.fire({
        title: t("dash.leave_title"), text: guildName, icon: "warning",
        showCancelButton: true, confirmButtonColor: "#fb7185", background: "#111a30", color: "#fff"
    });
    if (!isConfirmed) return;
    const res = await fetch(`/api/admin/guilds/${guildId}/leave`, { method: "POST" });
    toast(res.ok ? "El bot ha salido" : "Error", res.ok ? "success" : "error");
    if (res.ok) loadAdminBotGuilds();
}

async function quickGuildPremium(guildId, grant) {
    const payload = {
        guild_id: String(guildId),
        action: grant ? "grant" : "revoke",
        plan: "lifetime",
        duration_days: 30
    };
    const res = await fetch("/api/admin/premium/guild", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) return toast(data.detail || "No se pudo cambiar Premium", "error");
    toast(data.message || (grant ? "Premium activado" : "Premium quitado"), "success");
    loadAdminDiagnostics();
    loadAdminBotGuilds();
}

let liveState = { guildId: null, channelId: null, after: null, timer: null, sending: false, gen: 0 };

function fillLiveGuildSelect(guilds) {
    const sel = $("live-guild");
    if (!sel) return;
    const current = liveState.guildId || sel.value;
    sel.innerHTML = `<option value="">Elige servidor…</option>` + (guilds || []).map(g =>
        `<option value="${g.id}">${esc(g.name || g.id)}</option>`
    ).join("");
    if (current && [...sel.options].some(o => o.value === current)) sel.value = current;
}

function liveAvatar(author) {
    if (author && author.id && author.avatar) {
        return `https://cdn.discordapp.com/avatars/${author.id}/${author.avatar}.png?size=64`;
    }
    return "https://cdn.discordapp.com/embed/avatars/0.png";
}

function renderLiveMessage(m) {
    const when = m.timestamp ? new Date(m.timestamp).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" }) : "";
    const atts = (m.attachments || []).map(a => {
        const url = (a.url || "").replace(/"/g, "");
        const isImg = (a.content_type || "").startsWith("image/") || /\.(png|jpe?g|gif|webp)(\?|$)/i.test(url);
        return isImg ? `<img class="att" src="${esc(url)}" alt="">` : `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(a.filename || "archivo")}</a>`;
    }).join("");
    return `<div class="live-msg" data-id="${esc(m.id)}">
        <img class="av" src="${esc(liveAvatar(m.author))}" alt="">
        <div>
            <div><span class="who">${esc((m.author && m.author.username) || "Usuario")}</span>${m.author && m.author.bot ? '<span class="bot">BOT</span>' : ""}<span class="when">${esc(when)}</span></div>
            <div class="body">${esc(m.content || "")}</div>
            ${atts}
        </div>
    </div>`;
}

function stopLivePoll() {
    liveState.gen = (liveState.gen || 0) + 1;
    if (liveState.timer) {
        clearInterval(liveState.timer);
        liveState.timer = null;
    }
}

async function liveSelectGuild(guildId) {
    stopLivePoll();
    liveState.guildId = guildId || null;
    liveState.channelId = null;
    liveState.after = null;
    const sel = $("live-guild");
    if (sel && guildId) sel.value = guildId;
    const box = $("live-channels");
    const msgs = $("live-messages");
    if ($("live-input")) $("live-input").disabled = true;
    if ($("live-send-btn")) $("live-send-btn").disabled = true;
    if ($("live-channel-title")) $("live-channel-title").innerText = "Ningún canal";
    if ($("live-channel-sub")) $("live-channel-sub").innerText = "Elige un canal";
    if (msgs) msgs.innerHTML = `<div class="empty">Selecciona un canal a la izquierda</div>`;
    if (!guildId) {
        if (box) box.innerHTML = `<div class="empty">Elige un servidor</div>`;
        return;
    }
    if (box) box.innerHTML = `<div class="empty">Cargando canales…</div>`;
    try {
        const res = await fetch(`/api/admin/live/guilds/${guildId}/channels`);
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
            if (box) box.innerHTML = `<div class="empty">${esc(data.detail || "No se pudieron cargar los canales. Espera unos segundos y reintenta.")}</div>`;
            return;
        }
        const channels = data.channels || [];
        if (!channels.length) {
            if (box) box.innerHTML = `<div class="empty">No hay canales de texto (o Discord no los listó). Reintenta en 10 s.</div>`;
            return;
        }
        let html = "";
        let lastCat = "__none__";
        channels.forEach(ch => {
            const cat = ch.category || "Canales";
            if (cat !== lastCat) {
                html += `<div class="live-cat">${esc(cat)}</div>`;
                lastCat = cat;
            }
            html += `<button type="button" class="live-ch" data-id="${ch.id}" data-name="${esc(ch.name)}" data-onclick="liveSelectChannel(this)"># ${esc(ch.name)}</button>`;
        });
        if (box) box.innerHTML = html;
        const panel = document.getElementById("view-admin");
        if (panel) panel.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) {
        if (box) box.innerHTML = `<div class="empty">No se pudieron cargar los canales</div>`;
    }
}

async function liveSelectChannel(btnOrId, name) {
    const channelId = (btnOrId && btnOrId.dataset) ? btnOrId.dataset.id : btnOrId;
    name = (btnOrId && btnOrId.dataset) ? (btnOrId.dataset.name || name) : name;
    stopLivePoll();
    liveState.channelId = channelId;
    liveState.after = null;
    document.querySelectorAll(".live-ch").forEach(btn => btn.classList.toggle("active", btn.dataset.id === String(channelId)));
    if ($("live-channel-title")) $("live-channel-title").innerText = `# ${name || channelId}`;
    if ($("live-channel-sub")) $("live-channel-sub").innerText = "En vivo · se actualiza solo";
    if ($("live-input")) { $("live-input").disabled = false; $("live-input").focus(); }
    if ($("live-send-btn")) $("live-send-btn").disabled = false;
    fetch(`/api/admin/live/watch/${channelId}`, { method: "POST" }).catch(() => {});
    await liveLoadMessages(true);
    const gen = liveState.gen;
    liveState.timer = setInterval(() => {
        if (liveState.gen !== gen) return;
        if (document.hidden) return;
        liveLoadMessages(false);
    }, 2000);
}

async function liveLoadMessages(reset) {
    if (!liveState.channelId) return;
    const box = $("live-messages");
    if (!box) return;
    try {
        const q = liveState.after && !reset ? `?after=${encodeURIComponent(liveState.after)}` : "";
        const data = await (await fetch(`/api/admin/live/channels/${liveState.channelId}/messages${q}`)).json();
        const messages = data.messages || [];
        if (reset) {
            box.innerHTML = messages.length ? messages.map(renderLiveMessage).join("") : `<div class="empty">No hay mensajes recientes</div>`;
            box.scrollTop = box.scrollHeight;
        } else if (messages.length) {
            const empty = box.querySelector(".empty");
            if (empty) empty.remove();
            messages.forEach(m => {
                if (!box.querySelector(`[data-id="${m.id}"]`)) box.insertAdjacentHTML("beforeend", renderLiveMessage(m));
            });
            const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
            if (nearBottom) box.scrollTop = box.scrollHeight;
        }
        if (messages.length) liveState.after = messages[messages.length - 1].id;
    } catch (e) {
        if (reset) box.innerHTML = `<div class="empty">No se pudieron leer los mensajes</div>`;
    }
}

async function liveSend(ev) {
    if (ev) ev.preventDefault();
    if (!liveState.channelId || liveState.sending) return;
    const input = $("live-input");
    const content = (input && input.value || "").trim();
    if (!content) return;
    liveState.sending = true;
    try {
        const res = await fetch(`/api/admin/live/channels/${liveState.channelId}/messages`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ content })
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || "No se pudo enviar");
        if (input) input.value = "";
        const box = $("live-messages");
        if (box && data.message) {
            const empty = box.querySelector(".empty");
            if (empty) empty.remove();
            if (!box.querySelector(`[data-id="${data.message.id}"]`)) box.insertAdjacentHTML("beforeend", renderLiveMessage(data.message));
            box.scrollTop = box.scrollHeight;
            liveState.after = data.message.id;
        }
        setTimeout(() => liveLoadMessages(false), 800);
    } catch (e) {
        toast(e.message || "No se pudo enviar", "error");
    } finally {
        liveState.sending = false;
    }
}

async function submitAdminGrant() {
    const targetType = document.getElementById("adm-target-type").value;
    const targetId = document.getElementById("adm-target-id").value;
    const action = document.getElementById("adm-target-action").value;
    const durationDays = parseInt(document.getElementById("adm-target-days").value) || 30;
    const plan = ($("adm-target-plan") && $("adm-target-plan").value) || "monthly";
    if (!targetId) return toast("ID inválido", "warning");
    const payload = { action, duration_days: durationDays, plan };
    if (targetType === "user") payload.user_id = String(targetId).trim();
    else payload.guild_id = String(targetId).trim();
    const res = await fetch(`/api/admin/premium/${targetType}`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload)
    });
    const data = await res.json();
    toast(data.message || "Hecho", data.status === "success" ? "success" : "error");
    loadAdminDiagnostics();
    loadAdminBotGuilds();
}

function downloadDbBackup() { window.open("/api/admin/backup/download", "_blank"); }

async function loadAdminAlts() {
    const body = $("adm-alts-body");
    if (body) body.innerHTML = `<tr><td colspan="7" class="empty">${t("dash.empty.loading")}</td></tr>`;
    try {
        const status = ($("adm-alts-status") && $("adm-alts-status").value) || "";
        const q = ($("adm-alts-query") && $("adm-alts-query").value.trim()) || "";
        const params = new URLSearchParams();
        if (status) params.set("status", status);
        if (q) params.set("q", q);
        const data = await (await fetch("/api/admin/alts?" + params.toString())).json();
        const cases = data.cases || [];
        if (body) {
            body.innerHTML = cases.length ? cases.map(c => `<tr>
                <td class="mono">#${c.id}<div class="mono">${(c.created_at || "").replace("T"," ").slice(0,16)}</div></td>
                <td><a href="#" data-onclick="event.preventDefault();openAdminGuild('${c.guild_id}')">${(c.guild_name || c.guild_id || "").replace(/</g,"")}</a><div class="mono">${c.guild_id || ""}</div></td>
                <td class="mono"><a href="#" data-onclick="event.preventDefault();adminLookupAlt('${c.user_id}')">${(c.username || c.user_id || "").replace(/</g,"")}</a><div class="mono">${c.user_id}</div><div class="mono">${matchesSummary(c)}</div></td>
                <td>${riskPill(c)}</td>
                <td>${sightingCell(c)}</td>
                <td>${statusPill(c.status)}</td>
                <td>${caseActionsHtml(c, true)}</td>
            </tr>`).join("") : `<tr><td colspan="7" class="empty">${status === "pending" ? t("dash.empty.pending_none") : t("dash.empty.filter_none")}</td></tr>`;
        }
        if (data.dossier) renderDossier(data.dossier, "adm-alts-dossier", true);
        else if ($("adm-alts-dossier") && !q) $("adm-alts-dossier").innerHTML = "";
    } catch (e) {
        console.error(e);
        if (body) body.innerHTML = `<tr><td colspan="7" class="empty">${t("dash.empty.cases_fail")}</td></tr>`;
    }
}

function adminLookupAlt(id) {
    if ($("adm-alts-query")) $("adm-alts-query").value = id;
    loadAdminAlts();
}

function adminLookupVerify(id) {
    if ($("adm-verify-query")) $("adm-verify-query").value = id;
    loadAdminVerifications();
}

async function loadAdminVerifications() {
    const body = $("adm-verify-body");
    if (!body) return;
    body.innerHTML = `<tr><td colspan="7" class="empty">${t("dash.empty.loading")}</td></tr>`;
    try {
        const status = ($("adm-verify-status") && $("adm-verify-status").value) || "";
        const method = ($("adm-verify-method") && $("adm-verify-method").value) || "";
        const q = ($("adm-verify-query") && $("adm-verify-query").value.trim()) || "";
        const params = new URLSearchParams();
        if (status) params.set("status", status);
        if (method) params.set("method", method);
        if (q) params.set("q", q);
        const data = await (await fetch("/api/admin/verifications?" + params.toString())).json();
        const events = data.events || [];
        body.innerHTML = events.length ? events.map(e => `<tr>
            <td class="mono"><a href="#" data-onclick="event.preventDefault();openAdminVerify(${e.id})">#${e.id}</a></td>
            <td><a href="#" data-onclick="event.preventDefault();openAdminGuild('${e.guild_id}')">${String(e.guild_name || e.guild_id || "").replace(/</g, "")}</a><div class="mono">${e.guild_id || ""}</div></td>
            <td>${verifyUserCell(e, true)}</td>
            <td>${VERIFY_METHOD[e.method] || e.method || "—"}</td>
            <td>${verifyStatusPill(e.status)}</td>
            <td>${verifyNetCell(e)}</td>
            <td class="mono">${(e.created_at || "").replace("T", " ").slice(0, 16)}</td>
        </tr>`).join("") : `<tr><td colspan="7" class="empty">${t("dash.empty.verifs_filter")}</td></tr>`;
    } catch (e) {
        console.error(e);
        body.innerHTML = `<tr><td colspan="7" class="empty">${t("dash.empty.verifs_fail")}</td></tr>`;
    }
}

async function openAdminVerify(id) {
    const box = $("adm-verify-detail");
    if (!box) return;
    box.innerHTML = `<p class="sub">${t("dash.empty.loading_id", {id})}</p>`;
    try {
        const e = await (await fetch(`/api/admin/verifications/${id}`)).json();
        if (e.detail && !e.id) {
            box.innerHTML = `<p class="sub">${esc(e.detail)}</p>`;
            return;
        }
        const extra = e.extra || {};
        const proxy = extra.proxy || {};
        const rows = [
            ["#", e.id],
            ["Servidor", `${e.guild_name || ""} · ${e.guild_id || ""}`],
            ["Usuario", `${e.username || ""} · ${e.user_id || ""}`],
            [t("dash.table.method"), e.method || ""],
            ["Estado", e.status || ""],
            [t("dash.raw.when"), (e.created_at || "").replace("T", " ")],
            ["IP completa", e.ip && !String(e.ip).startsWith("ip:") ? e.ip : ""],
            [t("dash.verify.field.exact"), e.ip_code || ""],
            [t("dash.verify.field.net"), e.net_code || ""],
            [t("dash.verify.field.country"), e.country || proxy.cf_country || ""],
            ["Ciudad", e.city || proxy.city || ""],
            ["ISP", e.isp || proxy.isp || ""],
            ["Org", e.org || proxy.org || ""],
            ["ASN", e.asn || proxy.asn || ""],
            [t("dash.verify.vpn_proxy"), (e.vpn || proxy.blocked) ? t("dash.verify.vpn_yes", {kinds: (e.vpn_kinds || proxy.kinds || []).join(", ")}) : t("dash.verify.no")],
            ["Motivos", (e.vpn_reasons || proxy.reasons || []).join(" · ")],
            [t("dash.verify.hosting_flag"), t("dash.verify.hosting_line", {hosting: proxy.hosting ? "hosting" : "—", proxy: proxy.proxy_flag ? "proxy" : "—", mobile: proxy.mobile ? t("dash.verify.yes") : t("dash.verify.no")})],
            ["WebRTC", (proxy.webrtc || []).join(", ")],
            ["Dispositivo", e.device_id || ""],
            ["User-Agent", e.ua || extra.ua || ""],
            ["Timezone", e.timezone || extra.timezone || ""],
            ["Idioma", extra.lang || ""],
            ["Plataforma", e.platform || extra.platform || ""],
            ["Pantalla", e.screen || extra.screen || ""],
            ["Riesgo", e.risk_score != null ? `${e.risk_score}/100 ${e.risk_label || ""}` : "—"],
            ["Caso alt", e.case_id || "—"],
            ["Staff", e.actor_id || "—"],
        ];
        box.innerHTML = `<div class="panel glass" style="margin-top:12px">
            <div class="toolbar" style="margin-bottom:8px">
                <h3 style="margin:0">${t("dash.verify.detail_h", {id: esc(e.id)})}</h3>
                <button class="btn btn-ghost btn-sm" data-onclick="$('adm-verify-detail').innerHTML=''">Cerrar</button>
            </div>
            <div style="overflow:auto">
                <table>
                    <tbody>${rows.map(([k, v]) => `<tr><th style="width:180px">${esc(k)}</th><td class="mono" style="white-space:normal;word-break:break-word">${esc(v)}</td></tr>`).join("")}</tbody>
                </table>
            </div>
        </div>`;
        box.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (err) {
        box.innerHTML = `<p class="sub">${t("dash.empty.detail_fail")}</p>`;
    }
}

async function loadAdminPrivacyRequests() {
    const tbody = document.getElementById("adm-privacy-body");
    if (!tbody) return;
    const filter = (document.getElementById("adm-privacy-filter") && document.getElementById("adm-privacy-filter").value) || "";
    tbody.innerHTML = `<tr><td colspan="7" class="empty">Cargando solicitudes RGPD…</td></tr>`;
    try {
        const url = filter ? `/api/admin/privacy_requests?status=${encodeURIComponent(filter)}` : `/api/admin/privacy_requests`;
        const res = await fetch(url);
        if (!res.ok) throw new Error("Error al cargar solicitudes");
        const data = await res.json();
        const reqs = data.requests || [];
        if (!reqs.length) {
            tbody.innerHTML = `<tr><td colspan="7" class="empty">No hay solicitudes que coincidan con este filtro.</td></tr>`;
            return;
        }
        tbody.innerHTML = reqs.map(r => {
            const isPending = r.status === "pending";
            const isDeletion = r.request_type === "deletion";
            const typeLabel = isDeletion ? `<span class="pill risk-high"><i class="fas fa-user-slash"></i> Supresión (Art. 17)</span>` : `<span class="pill risk-low"><i class="fas fa-file-export"></i> Exportación (Art. 15)</span>`;
            
            let statusLabel = `<span class="pill">${r.status}</span>`;
            if (r.status === "pending") statusLabel = `<span class="pill st-pending">⏳ Pendiente</span>`;
            else if (r.status === "approved" || r.status === "completed") statusLabel = `<span class="pill st-ok">✅ Procesado</span>`;
            else if (r.status === "rejected") statusLabel = `<span class="pill st-fail">❌ Rechazado</span>`;
            
            const backupBadge = r.encrypted_ip_backup ? `<span class="mono" style="font-size:0.75rem;color:var(--cyan)">🔒 ${esc(r.encrypted_ip_backup)}</span>` : `<span style="opacity:0.5">—</span>`;
            
            let actions = ``;
            if (isPending && isDeletion) {
                actions = `
                    <button class="btn btn-danger btn-xs" data-onclick="approvePrivacyDeletion(${Number(r.id)}, ${jsArg(r.user_id)}, ${jsArg(r.user_name || '')})" title="Borrar datos personales y respaldar IP encriptada"><i class="fas fa-check"></i> Borrar y Encriptar IP</button>
                    <button class="btn btn-secondary btn-xs" data-onclick="rejectPrivacyRequest(${r.id})" title="Rechazar solicitud"><i class="fas fa-times"></i></button>
                `;
            } else {
                actions = `<span class="sub" style="font-size:0.75rem">${esc(r.admin_notes || "Completado")}</span>`;
            }

            return `
                <tr>
                    <td class="mono">#${r.id}</td>
                    <td><b>${esc(r.user_name || "Usuario")}</b><div class="mono" style="font-size:0.75rem">${r.user_id}</div></td>
                    <td>${htmlEscape(typeLabel)}</td>
                    <td class="mono" style="font-size:0.8rem">${esc(r.requested_at || "").slice(0, 16).replace("T", " ")}</td>
                    <td>${statusLabel}</td>
                    <td>${backupBadge}</td>
                    <td>${actions}</td>
                </tr>
            `;
        }).join("");
    } catch (e) {
        tbody.innerHTML = `<tr><td colspan="7" class="empty error">Error: ${esc(e.message)}</td></tr>`;
    }
}

async function approvePrivacyDeletion(id, userId, userName) {
    if (!confirm(`¿Estás seguro de que deseas APROBAR y EJECUTAR la eliminación de datos del usuario ${userName || userId}?\n\nDe acuerdo con la directiva, se respaldará su IP encriptada con HMAC-SHA256 para prevenir multicuentas/abusos y se borrarán todos sus datos personales (perfil, cumpleaños, logros, etc.).`)) {
        return;
    }
    try {
        const res = await fetch(`/api/admin/privacy_requests/${id}/approve`, {
            method: "POST",
            headers: {"Content-Type": "application/json"}
        });
        const d = await res.json();
        if (!res.ok || !d.ok) throw new Error(d.detail || d.message || "Error al procesar");
        alert("✅ " + (d.message || "Eliminación ejecutada con éxito."));
        loadAdminPrivacyRequests();
    } catch (e) {
        alert("❌ Error: " + e.message);
    }
}

async function rejectPrivacyRequest(id) {
    const reason = prompt("Motivo del rechazo de la solicitud:", "No procede de conformidad con las políticas de seguridad");
    if (reason === null) return;
    try {
        const res = await fetch(`/api/admin/privacy_requests/${id}/reject`, {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({ reason })
        });
        const d = await res.json();
        if (!res.ok || !d.ok) throw new Error(d.detail || "Error al rechazar");
        loadAdminPrivacyRequests();
    } catch (e) {
        alert("❌ Error: " + e.message);
    }
}

async function executeManualPrivacyDeletion() {
    const uidInput = document.getElementById("adm-manual-privacy-uid");
    const notesInput = document.getElementById("adm-manual-privacy-notes");
    if (!uidInput) return;
    const uid = uidInput.value.trim();
    if (!uid) {
        alert("Por favor introduce el ID de usuario de Discord.");
        return;
    }
    const notes = (notesInput && notesInput.value.trim()) || "Eliminación forzosa manual desde panel superusuario";
    
    if (!confirm(`¿Confirmas la ELIMINACIÓN DIRECTA de datos personales para el usuario ID ${uid}?\n\nSe purgarán sus datos personales y se almacenará el hash encriptado de su IP para protección del sistema.`)) {
        return;
    }
    
    try {
        const res = await fetch("/api/admin/privacy/manual_deletion", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({ user_id: uid, notes: notes })
        });
        const d = await res.json();
        if (!res.ok || !d.ok) throw new Error(d.detail || d.message || "Error al ejecutar");
        alert("✅ " + (d.message || "Eliminación forzosa ejecutada correctamente."));
        uidInput.value = "";
        if (notesInput) notesInput.value = "";
        loadAdminPrivacyRequests();
    } catch (e) {
        alert("❌ Error: " + e.message);
    }
}
