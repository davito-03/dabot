// Gestión del servidor de Discord: canales, roles, miembros, webhooks, autorespuestas, comandos, embeds, backups y plantillas.
// Parte de la dashboard (static/js/dashboard/*.js). Los ficheros se cargan en orden
// (core → moderation → tickets → discord → admin → music → economy) y comparten el ámbito global de la página.

async function loadGuildBackupInfo() {
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/backup`);
        if (!res.ok) return;
        const data = await res.json();
        const gate = document.getElementById("backup-premium-gate");
        const controls = document.getElementById("backup-controls");
        const statusText = document.getElementById("backup-status-text");
        const btnRestore = document.getElementById("btn-restore-backup");
        if (data.is_premium) {
            gate.classList.add("hidden");
            controls.classList.remove("hidden");
            if (data.status === "running") {
                statusText.innerHTML = t("dash.backup.in_progress");
                btnRestore.disabled = true;
            } else if (data.has_backup) {
                const kind = data.kind === "full" ? "completa (mensajes + archivos)" : "estructura";
                statusText.innerHTML = t("dash.backup.last", {kind, when: new Date(data.created_at).toLocaleString()});
                btnRestore.disabled = false;
                if (data.backups && data.backups[0]) {
                    const id = data.backups[0].id;
                    statusText.innerHTML += ` · <a href="/api/guilds/${currentGuildId}/backup/${id}/download">descargar zip</a>`;
                }
            } else {
                statusText.innerHTML = t("dash.backup.none");
                btnRestore.disabled = true;
            }

            const historyList = document.getElementById("backup-history-list");
            if (historyList) {
                const backups = data.backups || [];
                if (!backups.length) {
                    historyList.innerHTML = `<p class="sub" style="font-size:0.85rem;margin-top:10px;">No hay instantáneas guardadas actualmente.</p>`;
                } else {
                    historyList.innerHTML = `
                        <div style="font-weight:600;margin-bottom:8px;font-size:0.9rem;display:flex;align-items:center;gap:6px;">
                            <i class="fas fa-history" style="color:var(--accent,#00ff88);"></i> Historial de Copias de Seguridad (${backups.length})
                        </div>
                        <table style="width:100%;font-size:0.85rem;border-collapse:collapse;">
                            <thead>
                                <tr style="border-bottom:1px solid rgba(255,255,255,0.08);text-align:left;">
                                    <th style="padding:6px 8px;">Fecha</th>
                                    <th style="padding:6px 8px;">Tipo</th>
                                    <th style="padding:6px 8px;text-align:right;">Acción</th>
                                </tr>
                            </thead>
                            <tbody>
                                ${backups.map(b => `
                                    <tr style="border-bottom:1px solid rgba(255,255,255,0.04);">
                                        <td style="padding:8px;">${b.created_at ? new Date(b.created_at).toLocaleString() : (b.id || '—')}</td>
                                        <td style="padding:8px;"><span class="badge" style="background:rgba(255,255,255,0.08);">${esc(b.kind === 'full' ? 'Completo' : 'Estructura')}</span></td>
                                        <td style="padding:8px;text-align:right;">
                                            <a class="btn btn-ghost btn-sm" href="/api/guilds/${currentGuildId}/backup/${b.id}/download" style="padding:3px 8px;font-size:0.8rem;">
                                                <i class="fas fa-download"></i> Descargar .zip
                                            </a>
                                        </td>
                                    </tr>
                                `).join('')}
                            </tbody>
                        </table>
                    `;
                }
            }
        } else {
            gate.classList.remove("hidden");
            controls.classList.add("hidden");
        }
    } catch (e) { console.error(e); }
}

async function createGuildBackup() {
    showLoading();
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/backup/create`, { method: "POST" });
        hideLoading();
        const err = res.ok ? null : await res.json();
        toast(res.ok ? "Backup creado" : (err.detail || "Error"), res.ok ? "success" : "error");
        if (res.ok) loadGuildBackupInfo();
    } catch {
        hideLoading();
        toast("Error de red", "error");
    }
}

async function restoreGuildBackup() {
    const confirmation = await Swal.fire({
        title: t("dash.restore_title"),
        text: t("dash.restore_text"),
        icon: "warning", showCancelButton: true, confirmButtonColor: "#fb7185",
        background: "#111a30", color: "#fff"
    });
    if (!confirmation.isConfirmed) return;
    showLoading();
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/backup/restore`, { method: "POST" });
        hideLoading();
        toast(res.ok ? t("dash.restore_started") : t("toast.error"), res.ok ? "success" : "error");
    } catch {
        hideLoading();
        toast("Error de red", "error");
    }
}

async function exportDabotConfig() {
    if (!currentGuildId) return;
    showLoading();
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/config/export`);
        hideLoading();
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            toast(err.detail || "Error al exportar configuración", "error");
            return;
        }
        const blob = await res.blob();
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `dabot-config-${currentGuildId}-${new Date().toISOString().slice(0, 10)}.json`;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        window.URL.revokeObjectURL(url);
        toast("Configuración exportada correctamente", "success");
    } catch (e) {
        hideLoading();
        toast("Error de red al exportar", "error");
    }
}

async function importDabotConfig(event) {
    const file = event.target.files && event.target.files[0];
    if (!file || !currentGuildId) return;
    event.target.value = "";

    const confirm = await Swal.fire({
        title: "¿Restaurar configuración?",
        text: `Se aplicarán los ajustes del archivo "${file.name}" a este servidor. La configuración actual será reemplazada.`,
        icon: "warning",
        showCancelButton: true,
        confirmButtonText: "Sí, restaurar",
        cancelButtonText: "Cancelar",
        confirmButtonColor: "#3b82f6",
        background: "#111a30",
        color: "#fff"
    });
    if (!confirm.isConfirmed) return;

    showLoading();
    try {
        const text = await file.text();
        const payload = JSON.parse(text);

        const res = await fetch(`/api/guilds/${currentGuildId}/config/import`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        hideLoading();
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
            toast(data.detail || "Error al importar configuración", "error");
            return;
        }
        await Swal.fire({
            title: "¡Configuración Restaurada!",
            text: "Los ajustes, respuestas automáticas y módulos de Dabot han sido importados con éxito.",
            icon: "success",
            background: "#111a30",
            color: "#fff"
        });
        if (typeof loadConfig === "function") loadConfig();
    } catch (e) {
        hideLoading();
        toast("Archivo JSON inválido o error al procesar", "error");
    }
}

let templateLang = (localStorage.getItem("dabot_lang") || "es").startsWith("en") ? "en" : "es";

function setTemplateLang(lang) {
    templateLang = lang === "en" ? "en" : "es";
    loadTemplates();
}

async function loadTemplates() {
    const grid = $("templates-grid");
    if (!grid) return;
    grid.innerHTML = `<div class="empty">${t("dash.empty.templates")}</div>`;
    const esBtn = $("tpl-lang-es");
    const enBtn = $("tpl-lang-en");
    if (esBtn) esBtn.classList.toggle("active", templateLang === "es");
    if (enBtn) enBtn.classList.toggle("active", templateLang === "en");
    try {
        const data = await (await fetch(`/api/templates?lang=${templateLang}`)).json();
        grid.innerHTML = "";
        (data.templates || []).forEach(t => {
            const card = document.createElement("div");
            card.className = "server-card glass";
            const safeName = (t.name || "").replace(/'/g, "").replace(/</g, "");
            card.innerHTML = `<div style="font-size:2rem">${t.icon}</div>
                <h3>${safeName}</h3>
                <p class="sub" style="margin:0">${(t.description || "").replace(/</g, "")}</p>
                <div class="pill">${t.roles} roles · ${t.channels} canales</div>
                <button class="btn btn-primary btn-block btn-sm" data-onclick="applyTemplate('${t.id}', '${safeName}')">Aplicar</button>`;
            grid.appendChild(card);
        });
    } catch (e) {
        grid.innerHTML = `<div class="empty">No se pudieron cargar las plantillas.</div>`;
    }
}

async function applyTemplate(id, name) {
    if (!currentGuildId) {
        toast("Selecciona primero un servidor para aplicar la plantilla", "warning");
        return;
    }
    const { isConfirmed } = await Swal.fire({
        title: t("dash.template.apply_title", {name}),
        text: templateLang === "en"
            ? "This WIPES current channels and roles, then builds logs, verification, welcome, rules and tickets from the template."
            : t("dash.template.apply_text"),
        icon: "question",
        showCancelButton: true,
        confirmButtonColor: "#ff5a36",
        background: "#111a30",
        color: "#fff"
    });
    if (!isConfirmed) return;
    showLoading();
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/templates/apply`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ template_id: id, lang: templateLang })
        });
        hideLoading();
        const data = await res.json();
        toast(data.message || (res.ok ? "Plantilla en marcha" : "Error"), res.ok ? "success" : "error");
    } catch {
        hideLoading();
        toast("Error de red", "error");
    }
}

async function nukeGuild() {
    const g = guildsCache[currentGuildId] || {};
    const name = g.name || "";
    const { value } = await Swal.fire({
        title: t("dash.nuke_title"),
        html: `Se borran <b>todos</b> los canales y roles de <b>${(name || "").replace(/</g, "")}</b>.<br>Escribe el nombre exacto para confirmar.`,
        input: "text",
        inputPlaceholder: name,
        showCancelButton: true,
        confirmButtonColor: "#fb7185",
        background: "#111a30",
        color: "#fff",
        icon: "warning"
    });
    if (value == null) return;
    showLoading();
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/nuke`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ confirm_name: value })
        });
        hideLoading();
        const data = await res.json().catch(() => ({}));
        toast(res.ok ? (data.message || "Nuke en marcha") : (data.detail || "No autorizado"), res.ok ? "success" : "error");
    } catch {
        hideLoading();
        toast("Error de red", "error");
    }
}

function switchDiscord(pane) {
    ["server", "channels", "roles", "members", "rules", "webhooks", "embeds"].forEach(p => {
        const el = $("d-pane-" + p);
        const btn = $("d-nav-" + p);
        if (el) el.classList.toggle("hidden", p !== pane);
        if (btn) btn.classList.toggle("active", p === pane);
    });
    if (pane === "channels") renderChannels();
    if (pane === "roles") renderRoles();
    if (pane === "members") loadMembers();
    if (pane === "webhooks") loadWebhooks();
    if (pane === "embeds") initEmbedBuilder();
}

async function loadDiscord() {
    if (!currentGuildId) return;
    try {
        const g = await (await fetch(`/api/guilds/${currentGuildId}/discord`)).json();
        if ($("d-guild-name")) $("d-guild-name").value = g.name || "";
        if ($("d-guild-verify")) $("d-guild-verify").value = String(g.verification_level ?? 0);
        if ($("d-guild-notif")) $("d-guild-notif").value = String(g.default_message_notifications ?? 1);
        if ($("d-rules")) $("d-rules").value = g.rules || "";
        if ($("d-guild-meta")) $("d-guild-meta").innerText = `${g.member_count || "?"} miembros · boost nivel ${g.premium_tier || 0}`;
        const chans = await (await fetch(`/api/guilds/${currentGuildId}/channels`)).json();
        serverChannels = Array.isArray(chans) ? chans : [];
        const roles = await (await fetch(`/api/guilds/${currentGuildId}/roles`)).json();
        window._roles = Array.isArray(roles) ? roles : [];
        switchDiscord("server");
    } catch (e) { console.error(e); }
}

async function saveGuildDiscord() {
    const res = await fetch(`/api/guilds/${currentGuildId}/discord`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            name: $("d-guild-name").value,
            verification_level: parseInt($("d-guild-verify").value),
            default_message_notifications: parseInt($("d-guild-notif").value),
            rules: $("d-rules").value
        })
    });
    toast(res.ok ? "Servidor actualizado" : t("dash.save_perm_error"), res.ok ? "success" : "error");
}

function renderChannels() {
    const box = $("d-ch-list");
    if (!box) return;
    const cats = serverChannels.filter(c => c.type === 4);
    const texts = serverChannels.filter(c => c.type === 0 || c.type === 5 || c.type === 2);
    box.innerHTML = texts.map(c => {
        const kind = c.type === 2 ? "voz" : (c.type === 4 ? "cat" : "texto");
        return `<div class="switch-row">
            <div><b># ${htmlEscape(c.name)}</b> <span class="pill">${kind}</span></div>
            <div class="mini-actions">
                <button class="btn btn-ghost btn-sm" data-onclick="editChannel('${htmlEscape(c.id)}')">Editar</button>
                <button class="btn btn-danger btn-sm" data-onclick="deleteChannel('${htmlEscape(c.id)}')">Borrar</button>
            </div>
        </div>`;
    }).join("") || `<div class="empty">${t("dash.empty.channels")}</div>`;
}

async function createChannel() {
    const name = $("d-ch-name").value;
    const type = parseInt($("d-ch-type").value);
    if (!name) return toast("Pon un nombre", "warning");
    const res = await fetch(`/api/guilds/${currentGuildId}/channels`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, type })
    });
    toast(res.ok ? "Canal creado" : "Error al crear", res.ok ? "success" : "error");
    if (res.ok) {
        serverChannels = await (await fetch(`/api/guilds/${currentGuildId}/channels`)).json();
        renderChannels();
    }
}

async function editChannel(id, name, topic) {
    const ch = (serverChannels || []).find(c => String(c.id) === String(id)) || {};
    name = name || ch.name || "";
    topic = topic || ch.topic || "";
    const slowmode = ch.rate_limit_per_user || 0;

    const { value } = await Swal.fire({
        title: "Editar canal",
        html: `<input id="sw-n" class="swal2-input" value="${htmlEscape(name)}"><textarea id="sw-t" class="swal2-textarea" placeholder="Tema">${htmlEscape(topic)}</textarea>
               <input id="sw-s" class="swal2-input" type="number" placeholder="Slowmode segundos" value="${slowmode}">`,
        background: "#1e1713", color: "#f5ead9", confirmButtonColor: "#ff5a36",
        preConfirm: () => ({
            name: document.getElementById("sw-n").value,
            topic: document.getElementById("sw-t").value,
            rate_limit_per_user: parseInt(document.getElementById("sw-s").value) || 0
        })
    });
    if (!value) return;
    const res = await fetch(`/api/channels/${id}`, {
        method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value)
    });
    toast(res.ok ? "Canal actualizado" : "Error", res.ok ? "success" : "error");
}

async function deleteChannel(id) {
    const { isConfirmed } = await Swal.fire({ title: t("dash.delete_channel_title"), icon: "warning", showCancelButton: true, background: "#1e1713", color: "#f5ead9", confirmButtonColor: "#fb7185" });
    if (!isConfirmed) return;
    const res = await fetch(`/api/channels/${id}`, { method: "DELETE" });
    toast(res.ok ? "Canal borrado" : "Error", res.ok ? "success" : "error");
    if (res.ok) {
        serverChannels = await (await fetch(`/api/guilds/${currentGuildId}/channels`)).json();
        renderChannels();
    }
}

function renderRoles() {
    const box = $("d-role-list");
    if (!box) return;
    const roles = window._roles || [];
    box.innerHTML = roles.map(r => `<div class="switch-row">
        <div><b style="color:${r.color ? '#' + Number(r.color).toString(16).padStart(6,'0') : '#fff'}">${htmlEscape(r.name)}</b></div>
        <button class="btn btn-danger btn-sm" data-onclick="deleteRole(${jsArg(r.id)})">Borrar</button>
    </div>`).join("") || '<div class="empty">Sin roles.</div>';
}

async function createRole() {
    const name = $("d-role-name").value;
    const hex = ($("d-role-color").value || "#00ff88").replace("#", "");
    if (!name) return toast("Nombre del rol", "warning");
    const res = await fetch(`/api/guilds/${currentGuildId}/roles`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, color: parseInt(hex, 16), hoist: true })
    });
    toast(res.ok ? "Rol creado" : "Error", res.ok ? "success" : "error");
    if (res.ok) {
        window._roles = await (await fetch(`/api/guilds/${currentGuildId}/roles`)).json();
        renderRoles();
    }
}

async function deleteRole(id) {
    const res = await fetch(`/api/guilds/${currentGuildId}/roles/${id}`, { method: "DELETE" });
    toast(res.ok ? "Rol borrado" : "Error", res.ok ? "success" : "error");
    if (res.ok) {
        window._roles = await (await fetch(`/api/guilds/${currentGuildId}/roles`)).json();
        renderRoles();
    }
}

async function loadMembers() {
    const box = $("d-member-list");
    if (!box) return;
    const q = ($("d-member-q") && $("d-member-q").value) || "";
    box.innerHTML = t("dash.empty.loading");
    try {
        const data = await (await fetch(`/api/guilds/${currentGuildId}/members?q=${encodeURIComponent(q)}`)).json();
        const members = data.members || [];
        box.innerHTML = members.map(m => {
            const av = m.avatar ? `https://cdn.discordapp.com/avatars/${encodeURIComponent(m.id)}/${encodeURIComponent(m.avatar)}.png` : "https://cdn.discordapp.com/embed/avatars/0.png";
            const name = m.nick || m.global_name || m.username;
            return `<div class="switch-row">
                <div class="user-cell"><img src="${av}" alt="" data-onerror="this.onerror=null;this.src='https://cdn.discordapp.com/embed/avatars/0.png'"><div><b>${htmlEscape(name)}</b><div class="mono">${htmlEscape(m.username)}</div></div></div>
                <div class="mini-actions">
                    <button class="btn btn-ghost btn-sm" data-onclick="memberAction('${m.id}','nick')">Nick</button>
                    <button class="btn btn-ghost btn-sm" data-onclick="memberAction('${m.id}','timeout')">Timeout</button>
                    <button class="btn btn-danger btn-sm" data-onclick="memberAction('${m.id}','kick')">Kick</button>
                    <button class="btn btn-danger btn-sm" data-onclick="memberAction('${m.id}','ban')">Ban</button>
                </div>
            </div>`;
        }).join("") || '<div class="empty">Sin resultados. Prueba a buscar un nick.</div>';
    } catch {
        box.innerHTML = '<div class="empty">No se pudieron listar miembros (intents / permisos).</div>';
    }
}

async function memberAction(id, kind) {
    if (kind === "nick") {
        const { value } = await Swal.fire({ title: "Nuevo nick", input: "text", background: "#1e1713", color: "#f5ead9", confirmButtonColor: "#ff5a36" });
        if (value == null) return;
        const res = await fetch(`/api/guilds/${currentGuildId}/members/${id}`, {
            method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ nick: value })
        });
        toast(res.ok ? "Nick cambiado" : "Error", res.ok ? "success" : "error");
        return;
    }
    if (kind === "timeout") {
        const { value } = await Swal.fire({ title: "Minutos de timeout", input: "number", inputValue: 10, background: "#1e1713", color: "#f5ead9", confirmButtonColor: "#a855f7" });
        if (!value) return;
        const res = await fetch(`/api/guilds/${currentGuildId}/members/${id}`, {
            method: "PATCH", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ timeout_minutes: parseInt(value), reason: "Timeout desde el panel" })
        });
        toast(res.ok ? "Timeout aplicado" : "Error", res.ok ? "success" : "error");
        return;
    }
    const { value: reason } = await Swal.fire({ title: kind === "ban" ? "Banear" : "Expulsar", input: "text", inputPlaceholder: "Motivo", background: "#1e1713", color: "#f5ead9", confirmButtonColor: "#fb7185" });
    if (reason === undefined) return;
    let res;
    if (kind === "kick") {
        res = await fetch(`/api/guilds/${currentGuildId}/members/${id}`, {
            method: "DELETE", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason: reason || "Kick desde el panel" })
        });
    } else {
        res = await fetch(`/api/guilds/${currentGuildId}/bans/${id}`, {
            method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason: reason || "Ban desde el panel" })
        });
    }
    toast(res.ok ? "Hecho" : t("dash.role_hierarchy_error"), res.ok ? "success" : "error");
}

let guildWebhooks = [];

async function loadWebhooks() {
    if (!currentGuildId) return;
    const list = $("d-wh-list");
    const selectTarget = $("d-wh-send-target");
    const channelSelect = $("d-wh-channel");

    if (list) list.innerHTML = `<div class="sub" style="padding:10px;"><i class="fas fa-spinner fa-spin"></i> Cargando webhooks...</div>`;

    if (channelSelect && (!serverChannels || !serverChannels.length)) {
        try {
            const chans = await (await fetch(`/api/guilds/${currentGuildId}/channels`)).json();
            serverChannels = Array.isArray(chans) ? chans : [];
        } catch (e) {}
    }

    if (channelSelect && serverChannels && serverChannels.length) {
        channelSelect.innerHTML = serverChannels
            .filter(c => c.type === 0 || c.type === 5)
            .map(c => `<option value="${htmlEscape(c.id)}"># ${htmlEscape(c.name)}</option>`)
            .join("");
    }

    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/webhooks`);
        if (!res.ok) throw new Error("Error HTTP " + res.status);
        guildWebhooks = await res.json();
        renderWebhooks();
    } catch (e) {
        console.error("Error cargando webhooks:", e);
        if (list) list.innerHTML = `<div class="empty">Error al cargar webhooks. Asegúrate de que el bot tiene permisos para gestionar webhooks.</div>`;
    }
}

function renderWebhooks() {
    const list = $("d-wh-list");
    const selectTarget = $("d-wh-send-target");
    if (!list) return;

    if (!guildWebhooks || !guildWebhooks.length) {
        list.innerHTML = `<div class="empty">No hay webhooks creados en este servidor.</div>`;
    } else {
        list.innerHTML = guildWebhooks.map(wh => {
            const avatarImg = wh.avatar 
                ? `https://cdn.discordapp.com/avatars/${wh.id}/${wh.avatar}.png?size=64` 
                : "https://cdn.discordapp.com/embed/avatars/0.png";
            return `
            <div class="switch-row" style="align-items:center; padding:10px; background:rgba(255,255,255,0.02); border-radius:8px; margin-bottom:6px;">
                <div style="display:flex; align-items:center; gap:12px;">
                    <img src="${avatarImg}" style="width:36px; height:36px; border-radius:50%; object-fit:cover;" data-onerror="this.src='https://cdn.discordapp.com/embed/avatars/0.png'">
                    <div>
                        <b>${htmlEscape(wh.name)}</b> <span class="pill">#${htmlEscape(wh.channel_name || wh.channel_id)}</span>
                        <div class="sub" style="font-size:0.75rem; margin-top:2px;">ID: ${htmlEscape(wh.id)}</div>
                    </div>
                </div>
                <div class="mini-actions" style="display:flex; gap:6px;">
                    <button class="btn btn-ghost btn-sm" data-onclick="selectWebhookForSend('${htmlEscape(wh.id)}')">Usar para enviar</button>
                    ${wh.url ? `<button class="btn btn-ghost btn-sm" data-onclick="copyWebhookUrl(${jsArg(wh.url)})">Copiar URL</button>` : ''}
                    <button class="btn btn-danger btn-sm" data-onclick="deleteWebhook('${htmlEscape(wh.id)}')">Borrar</button>
                </div>
            </div>`;
        }).join("");
    }

    if (selectTarget) {
        let opts = `<option value="">-- Selecciona un Webhook --</option>`;
        if (guildWebhooks && guildWebhooks.length) {
            opts += guildWebhooks.map(wh => `<option value="${htmlEscape(wh.id)}">${htmlEscape(wh.name)} (#${htmlEscape(wh.channel_name || wh.channel_id)})</option>`).join("");
        }
        opts += `<option value="custom">URL personalizada...</option>`;
        selectTarget.innerHTML = opts;
    }
}

function onWebhookTargetChange() {
    const val = $("d-wh-send-target")?.value;
    const urlInput = $("d-wh-send-url");
    if (urlInput) {
        urlInput.style.display = (val === "custom") ? "block" : "none";
    }
}

function selectWebhookForSend(id) {
    const select = $("d-wh-send-target");
    if (select) {
        select.value = id;
        onWebhookTargetChange();
        select.scrollIntoView({ behavior: "smooth" });
    }
}

function copyWebhookUrl(url) {
    if (navigator.clipboard) {
        navigator.clipboard.writeText(url).then(() => toast("URL copiada al portapapeles", "success"));
    } else {
        prompt("Copia la URL del Webhook:", url);
    }
}

async function createWebhook() {
    const channelId = $("d-wh-channel")?.value;
    const name = $("d-wh-name")?.value.trim();
    if (!channelId) return toast("Selecciona un canal", "warning");
    if (!name) return toast("Escribe un nombre para el webhook", "warning");

    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/webhooks`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ channel_id: channelId, name: name })
        });
        if (res.ok) {
            toast("Webhook creado con éxito", "success");
            if ($("d-wh-name")) $("d-wh-name").value = "";
            await loadWebhooks();
        } else {
            const err = await res.json().catch(() => ({}));
            toast("Error al crear webhook: " + (err.detail || res.statusText), "error");
        }
    } catch (e) {
        console.error(e);
        toast("Error de red al crear webhook", "error");
    }
}

async function deleteWebhook(webhookId) {
    if (!confirm("¿Seguro que deseas eliminar este webhook?")) return;
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/webhooks/${webhookId}`, {
            method: "DELETE"
        });
        if (res.ok) {
            toast("Webhook eliminado", "success");
            await loadWebhooks();
        } else {
            const err = await res.json().catch(() => ({}));
            toast("Error al eliminar: " + (err.detail || res.statusText), "error");
        }
    } catch (e) {
        console.error(e);
        toast("Error de red al eliminar webhook", "error");
    }
}

async function sendWebhookMessage() {
    const target = $("d-wh-send-target")?.value;
    if (!target) return toast("Selecciona un webhook de destino", "warning");

    let webhookUrl = null;
    let webhookId = null;

    if (target === "custom") {
        webhookUrl = $("d-wh-send-url")?.value.trim();
        if (!webhookUrl) return toast("Pega una URL de webhook válida", "warning");
    } else {
        webhookId = target;
    }

    const content = $("d-wh-send-content")?.value.trim() || null;
    const username = $("d-wh-send-user")?.value.trim() || null;
    const avatarUrl = $("d-wh-send-avatar")?.value.trim() || null;
    const embedTitle = $("d-wh-embed-title")?.value.trim() || null;
    const embedDesc = $("d-wh-embed-desc")?.value.trim() || null;
    const embedColor = $("d-wh-embed-color")?.value || null;

    if (!content && !embedTitle && !embedDesc) {
        return toast("Escribe un mensaje de texto o completa el Embed", "warning");
    }

    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/webhooks/send`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                webhook_id: webhookId,
                webhook_url: webhookUrl,
                content: content,
                username: username,
                avatar_url: avatarUrl,
                embed_title: embedTitle,
                embed_description: embedDesc,
                embed_color: embedColor
            })
        });

        if (res.ok) {
            toast("¡Mensaje enviado mediante Webhook!", "success");
            if ($("d-wh-send-content")) $("d-wh-send-content").value = "";
            if ($("d-wh-embed-title")) $("d-wh-embed-title").value = "";
            if ($("d-wh-embed-desc")) $("d-wh-embed-desc").value = "";
        } else {
            const err = await res.json().catch(() => ({}));
            toast("Error al enviar: " + (err.detail || res.statusText), "error");
        }
    } catch (e) {
        console.error(e);
        toast("Error de red al enviar por webhook", "error");
    }
}

async function loadAutoResponses() {
    const box = $("autoresponses-table-container");
    if (!box || !currentGuildId) return;
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/autoresponses`);
        if (!res.ok) return;
        const items = await res.json();
        if (!items || !items.length) {
            box.innerHTML = '<div class="empty" style="padding:12px;">No hay auto-respuestas configuradas en este servidor.</div>';
            return;
        }
        box.innerHTML = `
            <table class="glass" style="margin-top:8px;">
                <thead><tr><th>Palabra clave</th><th>Respuesta del bot</th><th style="width:70px;text-align:center;">Acción</th></tr></thead>
                <tbody>
                    ${items.map(it => `
                        <tr>
                            <td><code style="background:rgba(255,255,255,0.08);padding:3px 8px;border-radius:6px;color:#22d3ee;">${escapeHtml(it.trigger)}</code></td>
                            <td style="max-width:350px;word-break:break-word;">${escapeHtml(it.response)}</td>
                            <td style="text-align:center;">
                                <button class="btn btn-danger btn-sm" data-onclick="deleteAutoResponseWeb(${it.id})" title="Eliminar auto-respuesta" style="padding:4px 8px;">
                                    <i class="fas fa-trash"></i>
                                </button>
                            </td>
                        </tr>
                    `).join('')}
                </tbody>
            </table>
        `;
    } catch (e) {
        console.error(e);
        box.innerHTML = '<div class="empty" style="color:#ef4444;">Error al cargar auto-respuestas.</div>';
    }
}

async function addAutoResponseWeb(e) {
    e.preventDefault();
    if (!currentGuildId) return;
    const trigger = $("ar-trigger")?.value.trim();
    const response = $("ar-response")?.value.trim();
    if (!trigger || !response) return;

    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/autoresponses`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ trigger, response })
        });
        if (res.ok) {
            toast("Auto-respuesta añadida correctamente.");
            if ($("ar-trigger")) $("ar-trigger").value = "";
            if ($("ar-response")) $("ar-response").value = "";
            loadAutoResponses();
        } else {
            const err = await res.json();
            toast(err.detail || "Error al añadir", "error");
        }
    } catch (e) {
        toast("Error de conexión", "error");
    }
}

async function deleteAutoResponseWeb(id) {
    if (!confirm("¿Deseas eliminar esta auto-respuesta?")) return;
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/autoresponses/${id}`, { method: "DELETE" });
        if (res.ok) {
            toast("Auto-respuesta eliminada.");
            loadAutoResponses();
        }
    } catch (e) {
        toast("Error al eliminar", "error");
    }
}

async function loadCustomCommands() {
    const box = $("customcommands-table-container");
    if (!box || !currentGuildId) return;
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/customcommands`);
        if (!res.ok) return;
        const items = await res.json();
        if (!items || !items.length) {
            box.innerHTML = '<div class="empty" style="padding:12px;">No hay comandos personalizados registrados aún.</div>';
            return;
        }
        box.innerHTML = `
            <table class="glass" style="margin-top:8px;">
                <thead><tr><th>Comando</th><th>Respuesta</th><th>Usos</th><th style="width:70px;text-align:center;">Acción</th></tr></thead>
                <tbody>
                    ${items.map(it => `
                        <tr>
                            <td><code style="background:rgba(255,255,255,0.08);padding:3px 8px;border-radius:6px;color:#38bdf8;">!${escapeHtml(it.trigger)}</code></td>
                            <td style="max-width:350px;word-break:break-word;">${escapeHtml(it.response)}</td>
                            <td><span class="badge" style="background:rgba(255,255,255,0.06);">${it.usage_count || 0}</span></td>
                            <td style="text-align:center;">
                                <button class="btn btn-danger btn-sm" data-onclick="deleteCustomCommandWeb(${jsArg(it.trigger)})" title="Eliminar comando" style="padding:4px 8px;">
                                    <i class="fas fa-trash"></i>
                                </button>
                            </td>
                        </tr>
                    `).join('')}
                </tbody>
            </table>
        `;
    } catch (e) {
        console.error(e);
        box.innerHTML = '<div class="empty" style="color:#ef4444;">Error al cargar comandos.</div>';
    }
}

async function addCustomCommandWeb(e) {
    e.preventDefault();
    if (!currentGuildId) return;
    const trigger = $("cc-trigger")?.value.trim();
    const response = $("cc-response")?.value.trim();
    if (!trigger || !response) return;

    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/customcommands`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ trigger, response })
        });
        if (res.ok) {
            toast("Comando personalizado creado.");
            if ($("cc-trigger")) $("cc-trigger").value = "";
            if ($("cc-response")) $("cc-response").value = "";
            loadCustomCommands();
        } else {
            const err = await res.json();
            toast(err.detail || "Error al crear", "error");
        }
    } catch (e) {
        toast("Error de conexión", "error");
    }
}

async function deleteCustomCommandWeb(trigger) {
    if (!confirm(`¿Deseas eliminar el comando !${trigger}?`)) return;
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/customcommands/${encodeURIComponent(trigger)}`, { method: "DELETE" });
        if (res.ok) {
            toast("Comando eliminado.");
            loadCustomCommands();
        }
    } catch (e) {
        toast("Error al eliminar", "error");
    }
}

function initEmbedBuilder() {
    const sel = $("d-em-channel");
    if (sel && serverChannels && serverChannels.length) {
        const textChannels = serverChannels.filter(c => c.type === 0 || c.type === "text" || !c.type);
        sel.innerHTML = textChannels.map(c => `<option value="${c.id}">#${esc(c.name)}</option>`).join("");
    }
    updateLiveEmbedPreview();
}

function setEmbedColorPreset(colorHex) {
    const input = $("d-em-color");
    if (input) {
        input.value = colorHex;
        updateLiveEmbedPreview();
    }
}

function updateLiveEmbedPreview() {
    const content = $("d-em-content")?.value?.trim() || "";
    const title = $("d-em-title")?.value?.trim() || "";
    const titleUrl = $("d-em-title-url")?.value?.trim() || "";
    const color = $("d-em-color")?.value || "#5865F2";
    const desc = $("d-em-desc")?.value || "";
    const authorName = $("d-em-author-name")?.value?.trim() || "";
    const authorIcon = $("d-em-author-icon")?.value?.trim() || "";
    const thumbUrl = $("d-em-thumb")?.value?.trim() || "";
    const imgUrl = $("d-em-image")?.value?.trim() || "";
    const footerText = $("d-em-footer")?.value?.trim() || "";
    const footerIcon = $("d-em-footer-icon")?.value?.trim() || "";
    const includeTs = $("d-em-timestamp")?.checked;

    // Outer content
    const prevContent = $("prev-content");
    if (prevContent) {
        if (content) {
            prevContent.innerText = content;
            prevContent.style.display = "block";
        } else {
            prevContent.style.display = "none";
        }
    }

    // Embed card border
    const card = $("prev-embed-card");
    if (card) {
        card.style.borderLeftColor = color;
    }

    // Timestamp
    const tsEl = $("prev-discord-timestamp");
    if (tsEl) {
        const now = new Date();
        tsEl.innerText = `Hoy a las ${now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`;
    }

    // Author
    const authWrap = $("prev-author-wrap");
    const authNameEl = $("prev-author-name");
    const authIconEl = $("prev-author-icon");
    if (authWrap && authNameEl && authIconEl) {
        if (authorName) {
            authWrap.style.display = "flex";
            authNameEl.innerText = authorName;
            if (authorIcon) {
                authIconEl.src = authorIcon;
                authIconEl.style.display = "block";
            } else {
                authIconEl.style.display = "none";
            }
        } else {
            authWrap.style.display = "none";
        }
    }

    // Title
    const titleEl = $("prev-title");
    if (titleEl) {
        if (title) {
            titleEl.style.display = "block";
            if (titleUrl) {
                titleEl.innerHTML = `<a href="${esc(titleUrl)}" target="_blank" style="color:#00a8fc;text-decoration:none;">${esc(title)}</a>`;
            } else {
                titleEl.innerText = title;
            }
        } else {
            titleEl.style.display = "none";
        }
    }

    // Description
    const descEl = $("prev-desc");
    if (descEl) {
        if (desc.trim()) {
            descEl.innerText = desc;
            descEl.style.fontStyle = "normal";
            descEl.style.opacity = "1";
        } else if (!title && !authorName) {
            descEl.innerText = "(Escribe en el formulario para previsualizar el Embed...)";
            descEl.style.fontStyle = "italic";
            descEl.style.opacity = "0.6";
        } else {
            descEl.innerText = "";
        }
    }

    // Thumbnail
    const thumbEl = $("prev-thumb");
    if (thumbEl) {
        if (thumbUrl) {
            thumbEl.src = thumbUrl;
            thumbEl.style.display = "block";
            thumbEl.onerror = () => { thumbEl.style.display = "none"; };
        } else {
            thumbEl.style.display = "none";
        }
    }

    // Image
    const imgEl = $("prev-image");
    if (imgEl) {
        if (imgUrl) {
            imgEl.src = imgUrl;
            imgEl.style.display = "block";
            imgEl.onerror = () => { imgEl.style.display = "none"; };
        } else {
            imgEl.style.display = "none";
        }
    }

    // Dynamic Fields
    const fieldsGrid = $("prev-fields-grid");
    if (fieldsGrid) {
        const rows = document.querySelectorAll(".embed-field-row");
        const renderedFields = [];
        rows.forEach(r => {
            const fName = r.querySelector(".field-name-input")?.value?.trim() || "";
            const fVal = r.querySelector(".field-val-input")?.value?.trim() || "";
            const fInline = r.querySelector(".field-inline-input")?.checked;
            if (fName || fVal) {
                renderedFields.push({ name: fName || "—", value: fVal || "—", inline: fInline });
            }
        });

        if (renderedFields.length) {
            fieldsGrid.style.display = "grid";
            fieldsGrid.innerHTML = renderedFields.map(f => `
                <div style="grid-column: ${f.inline ? 'span 1' : 'span 2'}; margin-bottom:4px;">
                    <div style="font-weight:700; font-size:13px; color:#f2f3f5; margin-bottom:2px;">${esc(f.name)}</div>
                    <div style="font-size:13px; color:#dbdee1; white-space:pre-wrap; word-break:break-word;">${esc(f.value)}</div>
                </div>
            `).join("");
        } else {
            fieldsGrid.style.display = "none";
            fieldsGrid.innerHTML = "";
        }
    }

    // Footer
    const footerWrap = $("prev-footer-wrap");
    const footerTextEl = $("prev-footer-text");
    const footerIconEl = $("prev-footer-icon");
    if (footerWrap && footerTextEl && footerIconEl) {
        let fullFooter = footerText;
        if (includeTs) {
            const timeStr = `Hoy a las ${new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`;
            fullFooter = fullFooter ? `${fullFooter} • ${timeStr}` : timeStr;
        }

        if (fullFooter) {
            footerWrap.style.display = "flex";
            footerTextEl.innerText = fullFooter;
            if (footerIcon) {
                footerIconEl.src = footerIcon;
                footerIconEl.style.display = "block";
            } else {
                footerIconEl.style.display = "none";
            }
        } else {
            footerWrap.style.display = "none";
        }
    }
}

function addEmbedFieldRow(name = "", value = "", inline = false) {
    const container = $("embed-fields-container");
    if (!container) return;
    const row = document.createElement("div");
    row.className = "embed-field-row panel glass";
    row.style.padding = "10px";
    row.style.borderRadius = "8px";
    row.style.position = "relative";
    row.style.background = "rgba(255,255,255,0.02)";
    row.innerHTML = `
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
            <label style="font-size:0.75rem; text-transform:uppercase; color:#94a3b8; font-weight:700;">Campo del Embed</label>
            <button type="button" class="btn btn-ghost btn-sm" data-onclick="this.closest('.embed-field-row').remove(); updateLiveEmbedPreview();" style="color:#ef4444; padding:2px 6px; font-size:0.75rem;">
                <i class="fas fa-trash"></i>
            </button>
        </div>
        <div class="row" style="margin-bottom:6px;">
            <div class="field">
                <input class="field-name-input" placeholder="Nombre / Título del campo" value="${esc(name)}" data-oninput="updateLiveEmbedPreview()">
            </div>
            <div class="field">
                <input class="field-val-input" placeholder="Valor / Contenido" value="${esc(value)}" data-oninput="updateLiveEmbedPreview()">
            </div>
        </div>
        <label style="display:flex; align-items:center; gap:6px; font-size:0.8rem; cursor:pointer;">
            <input type="checkbox" class="field-inline-input" ${inline ? "checked" : ""} data-onchange="updateLiveEmbedPreview()">
            <span>En la misma fila (Inline)</span>
        </label>
    `;
    container.appendChild(row);
    updateLiveEmbedPreview();
}

function resetEmbedBuilder() {
    if ($("d-em-content")) $("d-em-content").value = "";
    if ($("d-em-title")) $("d-em-title").value = "";
    if ($("d-em-title-url")) $("d-em-title-url").value = "";
    if ($("d-em-color")) $("d-em-color").value = "#5865F2";
    if ($("d-em-desc")) $("d-em-desc").value = "";
    if ($("d-em-author-name")) $("d-em-author-name").value = "";
    if ($("d-em-author-icon")) $("d-em-author-icon").value = "";
    if ($("d-em-thumb")) $("d-em-thumb").value = "";
    if ($("d-em-image")) $("d-em-image").value = "";
    if ($("d-em-footer")) $("d-em-footer").value = "";
    if ($("d-em-footer-icon")) $("d-em-footer-icon").value = "";
    if ($("d-em-timestamp")) $("d-em-timestamp").checked = true;
    const container = $("embed-fields-container");
    if (container) container.innerHTML = "";
    updateLiveEmbedPreview();
}

async function submitSendEmbed() {
    if (!currentGuildId) return;
    const channelId = $("d-em-channel")?.value;
    if (!channelId) {
        return toast("Por favor selecciona un canal de destino para el embed", "warning");
    }

    const content = $("d-em-content")?.value?.trim() || "";
    const title = $("d-em-title")?.value?.trim() || "";
    const titleUrl = $("d-em-title-url")?.value?.trim() || "";
    const color = $("d-em-color")?.value || "#5865F2";
    const desc = $("d-em-desc")?.value?.trim() || "";
    const authorName = $("d-em-author-name")?.value?.trim() || "";
    const authorIcon = $("d-em-author-icon")?.value?.trim() || "";
    const thumbUrl = $("d-em-thumb")?.value?.trim() || "";
    const imgUrl = $("d-em-image")?.value?.trim() || "";
    const footerText = $("d-em-footer")?.value?.trim() || "";
    const footerIcon = $("d-em-footer-icon")?.value?.trim() || "";
    const includeTs = $("d-em-timestamp")?.checked;

    const fieldRows = document.querySelectorAll(".embed-field-row");
    const fields = [];
    fieldRows.forEach(r => {
        const name = r.querySelector(".field-name-input")?.value?.trim();
        const val = r.querySelector(".field-val-input")?.value?.trim();
        const inline = !!r.querySelector(".field-inline-input")?.checked;
        if (name && val) {
            fields.push({ name, value: val, inline });
        }
    });

    if (!content && !title && !desc && fields.length === 0 && !imgUrl && !thumbUrl) {
        return toast("El embed o mensaje debe tener al menos título, descripción, campos o imagen", "warning");
    }

    const payload = {
        channel_id: channelId,
        content: content,
        embed: {
            title: title || undefined,
            url: titleUrl || undefined,
            description: desc || undefined,
            color: color,
            author: authorName ? { name: authorName, icon_url: authorIcon || undefined } : undefined,
            thumbnail: thumbUrl || undefined,
            image: imgUrl || undefined,
            footer: footerText ? { text: footerText, icon_url: footerIcon || undefined } : undefined,
            timestamp: includeTs,
            fields: fields.length ? fields : undefined
        }
    };

    showLoading();
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/send-embed`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        hideLoading();
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
            throw new Error(data.detail || "Error al enviar el embed a Discord");
        }
        toast(data.message || "¡Embed enviado a Discord correctamente!", "success");
    } catch (e) {
        hideLoading();
        console.error("submitSendEmbed error:", e);
        toast(e.message || "Error al enviar el embed", "error");
    }
}
