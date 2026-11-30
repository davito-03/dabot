// Núcleo del panel: CSRF, i18n, helpers de escapado, sesión, lista de servidores, pestañas y configuración del servidor.
// Parte de la dashboard (static/js/dashboard/*.js). Los ficheros se cargan en orden
// (core → moderation → tickets → discord → admin → music → economy) y comparten el ámbito global de la página.

// Send the same-origin CSRF token on every mutating API request.
(() => {
    const originalFetch = window.fetch.bind(window);
    const cookie = (name) => document.cookie.split(";").map(v => v.trim()).find(v => v.startsWith(`${name}=`))?.slice(name.length + 1) || "";
    window.fetch = (input, init = {}) => {
        const method = String(init.method || (input && input.method) || "GET").toUpperCase();
        if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
            const headers = new Headers(init.headers || {});
            const token = cookie("csrf_token");
            if (token) headers.set("X-CSRF-Token", token);
            init = { ...init, headers };
        }
        return originalFetch(input, init);
    };
})();

function t(key, vars) {
    if (window.DabotI18n && window.DabotI18n.t) return window.DabotI18n.t(key, vars);
    return key;
}

function tr(text, vars) {
    if (window.DabotI18n && window.DabotI18n.translateRaw) return window.DabotI18n.translateRaw(text, vars);
    return text;
}

function toast(text, icon = "success") {
    // SweetAlert solo conoce success, error, warning, info y question. Con «ok», «warn» o
    // «danger» (que se usan por todo el panel) sacaba un error en consola y ningún icono.
    icon = ({ ok: "success", warn: "warning", danger: "error" })[icon] || icon;
    // Cacao y langosta (dashboard.css pone los mismos colores a todos los Swal).
    return Swal.fire({ text: tr(text), icon, background: "#1e1713", color: "#f5ead9", confirmButtonColor: "#ff5a36" });
}

let currentUser = null;

let currentGuildId = null;

let permissionsConfig = { is_admin: false, permissions: [], scopes: {} };

let serverChannels = [];

let serverConfigData = {};

let guildsCache = {};

let userCache = {};

const PREMIUM_PAGE = "/premium";

function premiumAction(guild) {
    if (guild.is_premium) return "";
    return `<a class="btn btn-sun btn-block btn-sm" href="${PREMIUM_PAGE}?guild=${encodeURIComponent(guild.id)}"><i class="fas fa-crown"></i> ${t("dash.get_premium")}</a>`;
}

function $(id) { return document.getElementById(id); }

function setText(id, text) { const el = $(id); if (el) el.innerText = text; }

function showLoading() { const el = $("loading-overlay"); if (el) el.classList.remove("hidden"); }

function hideLoading() { const el = $("loading-overlay"); if (el) el.classList.add("hidden"); }

// Menú lateral: en móvil es un cajón. Mientras está abierto la página no se desplaza
// por detrás y Escape lo cierra.
function setSidebar(open) {
    const el = $("sidebar");
    if (!el) return;
    el.classList.toggle("open", open);
    document.body.classList.toggle("nav-open", open);
    const btn = $("menu-toggle");
    if (btn) btn.setAttribute("aria-expanded", open ? "true" : "false");
    if (open && window.matchMedia("(max-width: 960px)").matches) {
        const first = el.querySelector(".nav-btn.active") || el.querySelector(".side-close");
        if (first) first.focus({ preventScroll: true });
    }
}

function openSidebar() { setSidebar(true); }

function closeSidebar() { setSidebar(false); }

document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && document.body.classList.contains("nav-open")) closeSidebar();
});

// Barra inferior del móvil: marca la pestaña activa y esconde las que el usuario
// no puede ver (las mismas que están ocultas en el menú lateral).
function syncTabbar(tabId) {
    document.querySelectorAll("#m-tabbar [data-tab]").forEach(btn => {
        const tab = btn.getAttribute("data-tab");
        const navBtn = document.getElementById(`nav-${tab}`);
        btn.classList.toggle("hidden", !!(navBtn && navBtn.classList.contains("hidden")));
        btn.classList.toggle("active", tab === tabId);
        if (tab === tabId) btn.setAttribute("aria-current", "page");
        else btn.removeAttribute("aria-current");
    });
}

// El título de la barra superior lleva data-i18n en la lista de servidores; dentro de
// un servidor muestra su nombre, y la traducción (que se reaplica sola) no debe pisarlo.
function setTopTitle(text, i18nKey) {
    const tt = $("top-title");
    if (!tt) return;
    if (i18nKey) tt.setAttribute("data-i18n", i18nKey);
    else tt.removeAttribute("data-i18n");
    tt.innerText = text;
}

function iconHtml(guild) {
    if (guild.icon) {
        const fallback = (guild.name || "?").slice(0, 2).toUpperCase();
        return `<img src="https://cdn.discordapp.com/icons/${encodeURIComponent(guild.id)}/${encodeURIComponent(guild.icon)}.png" alt="" data-onerror="serverIconFallback(this, ${jsArg(fallback)})">`;
    }
    const initials = (guild.name || "?").split(" ").map(n => n[0]).join("").slice(0, 2).toUpperCase();
    return `<div class="server-fallback">${htmlEscape(initials)}</div>`;
}

// Sustituye un icono de servidor roto por sus iniciales (sin HTML inline).
function serverIconFallback(img, initials) {
    const box = document.createElement("div");
    box.className = "server-fallback";
    box.textContent = initials || "?";
    if (img.parentElement) img.parentElement.replaceChildren(box);
}

function rolePills(g) {
    let html = "";
    if (g.via_bot) html += `<span class="pill owner">${t("pill.creator")}</span>`;
    else if (g.user_role === "owner") html += `<span class="pill owner">${t("pill.owner")}</span>`;
    else if (g.user_role === "gestor") html += `<span class="pill">${t("pill.staff")}</span>`;
    if (g.is_premium) html += `<span class="pill vip">${t("dash.premium")}</span>`;
    return html;
}

async function loadUser() {
    try {
        const userRes = await fetch("/api/user/me", { cache: "no-store" });
        if (userRes.status === 401) {
            window.location.href = "/login";
            return;
        }
        currentUser = await userRes.json();
        setText("me-name", currentUser.username || "Usuario");
        setText("welcome-name", currentUser.username || "Usuario");
        const av = $("me-avatar");
        const wav = $("welcome-avatar");
        if (currentUser.avatar) {
            const url = `https://cdn.discordapp.com/avatars/${currentUser.user_id}/${currentUser.avatar}.png`;
            if (av) {
                av.src = url;
                av.onerror = () => { av.src = "https://cdn.discordapp.com/embed/avatars/0.png"; };
            }
            if (wav) {
                wav.src = url;
                wav.onerror = () => { wav.src = "https://cdn.discordapp.com/embed/avatars/0.png"; };
            }
        }
        if (currentUser.is_owner) {
            const role = $("me-role");
            if (role) role.removeAttribute("data-i18n");  // si no, la traducción lo devuelve a «Usuario»
            setText("me-role", "Owner");
            const navAdmin = $("nav-admin");
            if (navAdmin) navAdmin.classList.remove("hidden");
        }
    } catch (e) {
        console.error(e);
        ["active-servers-grid", "invitable-servers-grid", "regular-servers-grid"].forEach(id => {
            const g = $(id);
            if (g) g.innerHTML = `<div class="empty">${t("dash.empty.session")}</div>`;
        });
    }
    await loadGuildsList();
    refreshBotStatus();
    setInterval(refreshBotStatus, 12000);
    setInterval(pollActiveTabRealtime, 15000);
    try {
        const qs = new URLSearchParams(location.search);
        const g = qs.get("guild");
        const ticket = qs.get("ticket");
        const hashTab = location.hash.replace("#", "") || qs.get("tab") || "overview";
        if (g) {
            await selectGuild(String(g), null, hashTab, false);
            if (ticket) {
                switchTab("tickets", false);
                await openTicket(ticket);
            }
        }
    } catch (e) { console.error(e); }
}

window.addEventListener("popstate", async (e) => {
    const qs = new URLSearchParams(location.search);
    const g = qs.get("guild");
    const hashTab = location.hash.replace("#", "") || "overview";
    if (g) {
        await selectGuild(g, null, hashTab, false);
    } else {
        showServers(false);
    }
});

async function refreshBotStatus() {
    if (document.hidden) return;
    try {
        const s = await (await fetch("/api/status?_=" + Date.now(), { cache: "no-store" })).json();
        const el = document.getElementById("bot-status");
        if (!el) return; // /admin no tiene la barra de estado
        const ping = (s.latency_ms != null && s.latency_ms !== "") ? `${s.latency_ms} ms` : "—";
        const guilds = s.guilds != null ? s.guilds : "—";
        const users = s.users != null ? s.users : "—";
        // El texto va en su propio span: en el móvil solo se ve el punto (y el texto en el title).
        let text;
        if (s.online) {
            text = `${s.username || "Dabot"} · ${ping} · ${guilds} ${t("dash.servers")} · ${users} users`;
        } else if (s.latency_ms != null) {
            text = `${s.username || "Dabot"} · ${ping} · ${guilds} ${t("dash.servers")} · ${t("dash.bot_offline")}`;
        } else {
            text = t("dash.bot_offline");
        }
        el.innerHTML = `<span class="dot${s.online ? " on" : ""}"></span> <span class="status-text">${htmlEscape(text)}</span>`;
        el.title = text;
    } catch {
        const el = document.getElementById("bot-status");
        if (el) {
            el.innerHTML = `<span class="dot"></span> <span class="status-text">${htmlEscape(t("dash.no_heartbeat"))}</span>`;
            el.title = t("dash.no_heartbeat");
        }
    }
}

async function pollActiveTabRealtime() {
    if (document.hidden) return;
    if (!currentGuildId) return;
    try {
        const activeTabEl = document.querySelector(".tab-content:not(.hidden)");
        if (!activeTabEl) return;
        const tabId = activeTabEl.id.replace("tab-", "");

        // Avoid disrupting user typing
        const activeTag = document.activeElement ? document.activeElement.tagName : "";
        if (activeTag === "INPUT" || activeTag === "TEXTAREA" || activeTag === "SELECT") {
            return;
        }

        if (tabId === "tickets") {
            const box = $("ticket-thread");
            if (box && !box.classList.contains("hidden") && box.dataset.ticketId) {
                await openTicket(box.dataset.ticketId, true);
            }
            loadTickets();
        } else if (tabId === "overview") {
            const ov = await (await fetch(`/api/guilds/${currentGuildId}/overview`)).json();
            if ($("ov-members")) $("ov-members").innerText = ov.members ?? "—";
            if ($("ov-levels")) $("ov-levels").innerText = ov.level_records ?? "—";
            if ($("ov-infra")) $("ov-infra").innerText = ov.infractions ?? "—";
            if ($("ov-invites")) $("ov-invites").innerText = ov.invites ?? "—";
            if ($("ov-verifies")) $("ov-verifies").innerText = ov.verifications ?? "—";
        } else if (tabId === "verifications") {
            loadVerifications();
        } else if (tabId === "alts") {
            loadAlts();
        }
    } catch (e) {
        // silent
    }
}

async function loadGuildsList() {
    const paintError = (msg) => {
        ["active-servers-grid", "invitable-servers-grid", "regular-servers-grid"].forEach(id => {
            const g = $(id);
            if (g) g.innerHTML = `<div class="empty" style="grid-column:1/-1">${htmlEscape(msg)}</div>`;
        });
    };
    try {
        const res = await fetch("/api/user/guilds", { cache: "no-store" });
        if (res.status === 401) {
            window.location.href = "/login";
            return;
        }
        const data = await res.json();
        if (!res.ok) {
            paintError(data.detail || t("dash.network"));
            return;
        }
        guildsCache = {};
        const paint = (list, gridId, mode) => {
            const grid = $(gridId);
            if (!grid) return;
            grid.innerHTML = "";
            if (!list.length) {
                grid.innerHTML = `<div class="empty" style="grid-column:1/-1">${t("dash.empty")}</div>`;
                return;
            }
            list.forEach(g => {
                guildsCache[g.id] = g;
                const card = document.createElement("div");
                card.className = "server-card glass";
                card.dataset.name = (g.name || "").toLowerCase();
                let action = "";
                if (mode === "active") {
                    action = `<button class="btn btn-primary btn-block btn-sm" data-onclick="selectGuild('${g.id}')"><i class="fas fa-sliders"></i> ${t("dash.configure")}</button>`;
                } else if (mode === "invite") {
                    const url = g.invite_url || `https://discord.com/oauth2/authorize?client_id=${g.client_id}&permissions=8&scope=bot%20applications.commands&guild_id=${g.id}`;
                    action = `<a class="btn btn-discord btn-block btn-sm" href="${safeUrl(url)}" target="_blank"><i class="fab fa-discord"></i> ${t("dash.invite")}</a>`;
                } else {
                    action = `<button class="btn btn-ghost btn-block btn-sm" data-onclick="selectGuild('${g.id}')"><i class="fas fa-eye"></i> ${t("dash.sanctions")}</button>`;
                }
                const safeName = htmlEscape(g.name || "");
                const membersHtml = g.approximate_member_count ? `<span class="mono" style="font-size:11.5px;color:var(--muted);display:inline-flex;align-items:center;gap:4px;"><i class="fas fa-users" style="color:var(--green);font-size:11px"></i> ${g.approximate_member_count.toLocaleString()} miembros</span>` : "";
                card.innerHTML = `
                    ${iconHtml(g)}
                    <h3 title="${safeName}">${safeName}</h3>
                    ${membersHtml}
                    <div style="display:flex;gap:6px;flex-wrap:wrap;justify-content:center;margin:2px 0 4px">${rolePills(g)}</div>
                    <div style="width:100%;margin-top:auto;display:flex;flex-direction:column;gap:8px">${action}${premiumAction(g)}</div>
                `;
                grid.appendChild(card);
            });
        };
        paint(data.active_admin || [], "active-servers-grid", "active");
        paint(data.invitable || [], "invitable-servers-grid", "invite");
        paint(data.regular_member || [], "regular-servers-grid", "member");
    } catch (e) {
        console.error(e);
        paintError(t("dash.network"));
    }
}

function filterServers(q) {
    q = (q || "").toLowerCase();
    document.querySelectorAll(".server-card").forEach(c => {
        c.style.display = !q || (c.dataset.name || "").includes(q) ? "" : "none";
    });
}

function showServers(updateUrl = true) {
    if (typeof stopLivePoll === "function") stopLivePoll();
    stopMusicPoller();
    closeSidebar();
    document.getElementById("view-servers").classList.remove("hidden");
    const va = document.getElementById("view-admin");
    if (va) va.classList.add("hidden");
    document.getElementById("view-guild").classList.add("hidden");
    const vs = document.getElementById("view-suggest");
    if (vs) vs.classList.add("hidden");
    document.getElementById("guild-nav").classList.add("hidden");
    document.body.classList.remove("in-guild");
    setTopTitle(t("dash.your_servers"), "dash.top.servers");
    document.getElementById("top-sub").innerText = "dabot.davito.es";
    currentGuildId = null;
    if (updateUrl) {
        history.pushState({ view: "servers" }, "", "/dashboard");
    }
    loadGuildsList();
}

function showSuggest() {
    closeSidebar();
    document.getElementById("view-servers").classList.add("hidden");
    const va = document.getElementById("view-admin");
    if (va) va.classList.add("hidden");
    document.getElementById("view-guild").classList.add("hidden");
    document.getElementById("guild-nav").classList.add("hidden");
    const vs = document.getElementById("view-suggest");
    if (vs) vs.classList.remove("hidden");
    document.body.classList.remove("in-guild");
    setTopTitle("Sugerir a Dabot");
    document.getElementById("top-sub").innerText = "Owners y administradores";
    const sel = $("suggest-guild");
    if (!sel) return;
    const admins = Object.values(guildsCache).filter(g =>
        g && (g.user_role === "owner" || g.user_role === "gestor" || g.is_owner || currentUser && currentUser.is_owner)
    );
    sel.innerHTML = admins.length
        ? admins.map(g => `<option value="${g.id}">${esc(g.name)}</option>`).join("")
        : `<option value="">No hay servidores donde seas admin</option>`;
    if (currentGuildId && [...sel.options].some(o => o.value === String(currentGuildId))) {
        sel.value = String(currentGuildId);
    }
}

async function submitBotSuggestion() {
    const text = ($("suggest-text") && $("suggest-text").value || "").trim();
    const guildId = $("suggest-guild") && $("suggest-guild").value;
    if (text.length < 8) return toast("Escribe un poco más (mínimo 8 caracteres).", "warning");
    try {
        const res = await fetch("/api/dabot/suggestions", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text, guild_id: guildId || null })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Error");
        if ($("suggest-text")) $("suggest-text").value = "";
        toast(data.posted ? `Enviada (#${data.id}). Te avisaremos por MD.` : `Guardada (#${data.id}), pero no se publicó en Discord.`);
    } catch (e) {
        toast(e.message || "No se pudo enviar", "error");
    }
}

async function selectGuild(guildId, fallback, initialTab = null, updateUrl = true) {
    if (typeof stopLivePoll === "function") stopLivePoll();
    toggleLiveLogsAuto(false);
    let g = guildsCache[guildId] || fallback;
    if (!g) {
        try {
            const ovRes = await fetch(`/api/guilds/${guildId}/overview`);
            if (ovRes.ok) {
                const ovData = await ovRes.json();
                g = { id: guildId, name: ovData.name || guildId, icon: null, user_role: "owner", via_bot: true };
            }
        } catch (e) {
            console.error("Failed to fetch guild fallback overview", e);
        }
    }
    if (!g) {
        g = { id: guildId, name: `Servidor ${guildId}`, user_role: "owner", via_bot: true };
    }
    guildsCache[guildId] = g;
    currentGuildId = guildId;
    ticketDesignerReady = false;
    closeSidebar();
    const vs = document.getElementById("view-servers");
    if (vs) vs.classList.add("hidden");
    const va = document.getElementById("view-admin");
    if (va) va.classList.add("hidden");
    const vsG = document.getElementById("view-suggest");
    if (vsG) vsG.classList.add("hidden");
    const vg = document.getElementById("view-guild");
    if (vg) vg.classList.remove("hidden");
    const gn = document.getElementById("guild-nav");
    if (gn) gn.classList.remove("hidden");
    document.body.classList.add("in-guild");
    setTopTitle(g.name || "Servidor");
    const ts = document.getElementById("top-sub");
    if (ts) ts.innerText = g.is_premium ? t("dash.premium") : t("dash.top.server");

    const sName = document.getElementById("sidebar-guild-name");
    const sIcon = document.getElementById("sidebar-guild-icon");
    if (sName) sName.innerText = g.name || "Servidor";
    if (sIcon) {
        if (g.icon) {
            sIcon.src = `https://cdn.discordapp.com/icons/${g.id}/${g.icon}.png?size=64`;
            sIcon.onerror = () => { sIcon.src = "https://cdn.discordapp.com/embed/avatars/0.png"; };
        } else {
            sIcon.src = "https://cdn.discordapp.com/embed/avatars/0.png";
        }
    }

    const accRes = await fetch(`/api/guilds/${guildId}/permissions`);
    permissionsConfig = await accRes.json();
    const configBtn = document.getElementById("nav-config");
    const staffBtn = document.getElementById("nav-staff");
    if (permissionsConfig.is_admin || permissionsConfig.permissions.includes("manage_config")) {
        configBtn.classList.remove("hidden");
    } else {
        configBtn.classList.add("hidden");
    }
    staffBtn.classList.toggle("hidden", !permissionsConfig.is_admin);

    if (permissionsConfig.is_admin || permissionsConfig.permissions.includes("manage_config")) {
        try {
            const [chansRes, rolesRes] = await Promise.all([
                fetch(`/api/guilds/${guildId}/channels`),
                fetch(`/api/guilds/${guildId}/roles`)
            ]);
            serverChannels = await chansRes.json();
            window._roles = await rolesRes.json();
            populateChannelDropdowns();
            populateRoleDropdowns(window._roles);
        } catch (e) {
            console.error(e);
        }
    }

    const defaultTab = (permissionsConfig.is_admin || permissionsConfig.permissions.includes("manage_config")) ? "overview" : "ranking";
    const targetTab = initialTab || defaultTab;
    if (updateUrl) {
        history.pushState({ guildId, tabId: targetTab }, "", `/dashboard?guild=${guildId}#${targetTab}`);
    }
    switchTab(targetTab, false);
}

function switchTab(tabId, updateUrl = true) {
    closeSidebar();
    document.querySelectorAll(".tab-content").forEach(tab => tab.classList.add("hidden"));
    const activeTab = document.getElementById(`tab-${tabId}`);
    if (activeTab) activeTab.classList.remove("hidden");
    document.querySelectorAll("#guild-nav .nav-btn").forEach(btn => btn.classList.remove("active"));
    const matchedBtn = document.getElementById(`nav-${tabId}`);
    if (matchedBtn) matchedBtn.classList.add("active");
    syncTabbar(tabId);
    if (updateUrl) window.scrollTo({ top: 0 });
    if (updateUrl && currentGuildId) {
        history.replaceState({ guildId: currentGuildId, tabId }, "", `/dashboard?guild=${currentGuildId}#${tabId}`);
    }
    loadGuildData(currentGuildId, tabId);
}

function switchSubConfig(subId) {
    document.querySelectorAll(".sub-config-content").forEach(el => el.classList.add("hidden"));
    document.querySelectorAll(".mod-nav button").forEach(el => el.classList.remove("active"));
    const targetContent = document.getElementById(`sub-config-${subId}`);
    if (targetContent) targetContent.classList.remove("hidden");
    const targetBtn = document.getElementById(`sub-nav-${subId}`);
    if (targetBtn) targetBtn.classList.add("active");
}

function populateChannelDropdowns() {
    const ids = [
        "cfg-lvl-channel", "cfg-lead-channel", "cfg-log-messages", "cfg-log-moderation",
        "cfg-log-voice", "cfg-log-members", "cfg-log-joins", "cfg-log-alts", "cfg-log-hijack", "cfg-log-tickets", "cfg-log-verification", "cfg-ticket-transcript", "tp-publish-channel",
        "staff-channels-select", "cfg-welcome-channel", "cfg-goodbye-channel",
        "cfg-star-channel", "cfg-raid-channel", "action-ticket-channel", "action-verify-channel",
        "cfg-nuke-channel", "cfg-suggestions-channel", "cfg-mod-appeals-channel"
    ];
    ids.forEach(id => {
        const select = document.getElementById(id);
        if (!select) return;
        const isMulti = select.hasAttribute("multiple");
        select.innerHTML = isMulti ? "" : `<option value="">${t("dash.empty.disabled")}</option>`;
        (serverChannels || []).forEach(c => {
            if (c.type === 0 || c.type === 5 || (isMulti && c.type === 4)) {
                const opt = document.createElement("option");
                opt.value = c.id;
                opt.innerText = c.type === 4 ? `📂 ${c.name}` : `#${c.name}`;
                select.appendChild(opt);
            }
        });
    });
}

function populateRoleDropdowns(roles) {
    const roleSelects = ["cfg-mod-mute-role"];
    roleSelects.forEach(id => {
        const select = document.getElementById(id);
        if (!select) return;
        select.innerHTML = `<option value="">${t("dash.empty.disabled")}</option>`;
        (roles || []).forEach(r => {
            const opt = document.createElement("option");
            opt.value = r.id;
            opt.innerText = `@${r.name}`;
            select.appendChild(opt);
        });
    });
}

async function resolveUsers(ids) {
    const missing = [...new Set(ids.map(String))].filter(id => id && !userCache[id]);
    if (!missing.length) return userCache;
    try {
        const res = await fetch("/api/users/resolve", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ids: missing })
        });
        const data = await res.json();
        Object.assign(userCache, data.users || {});
    } catch (e) {
        console.error(e);
    }
    return userCache;
}

function userCell(id) {
    const u = userCache[String(id)];
    if (!u) return `<span class="mono">${esc(id)}</span>`;
    const name = u.global_name || u.username || id;
    const av = u.avatar_url || "https://cdn.discordapp.com/embed/avatars/0.png";
    return `<div class="user-cell"><img src="${esc(av)}" alt="" data-onerror="this.onerror=null;this.src='https://cdn.discordapp.com/embed/avatars/0.png'"><span>${esc(name)}</span></div>`;
}

async function loadGuildData(guildId, tabId) {
    if (!guildId) return;

    if (tabId === "music") {
        loadMusicPlayer(guildId);
    } else {
        stopMusicPoller();
    }

    if (tabId === "discord") {
        loadDiscord();
    }
    if (tabId === "logs") {
        loadAudit();
    }
    if (tabId === "templates") {
        loadTemplates();
    }
    if (tabId === "overview") {
        try {
            const ov = await (await fetch(`/api/guilds/${guildId}/overview`)).json();
            document.getElementById("ov-members").innerText = ov.members ?? "—";
            document.getElementById("ov-levels").innerText = ov.level_records ?? "—";
            document.getElementById("ov-infra").innerText = ov.infractions ?? "—";
            document.getElementById("ov-invites").innerText = ov.invites ?? "—";
            if ($("ov-verifies")) document.getElementById("ov-verifies").innerText = ov.verifications ?? "—";
            if ($("ov-tickets-count")) document.getElementById("ov-tickets-count").innerText = `${ov.closed_tickets || 0}/${ov.total_tickets || 0}`;
            if ($("ov-tickets-csat")) document.getElementById("ov-tickets-csat").innerText = (ov.avg_csat && ov.avg_csat > 0) ? `⭐ ${ov.avg_csat}` : "—";
            renderHealth(ov.health, ov.premium, ov.is_premium);
        } catch (e) {
            console.error(e);
        }
    }
    if (tabId === "tickets") {
        loadTickets();
        ensureTicketDesigner();
    }

    if (tabId === "config" && (permissionsConfig.is_admin || permissionsConfig.permissions.includes("manage_config"))) {
        try {
            const configRes = await fetch(`/api/guilds/${guildId}/config`);
            serverConfigData = await configRes.json();
            document.getElementById("cfg-prefix").value = serverConfigData.prefix || "!";
            let langVal = serverConfigData.lang || serverConfigData.language || "es-ES";
            if (langVal === "es") langVal = "es-ES";
            if (langVal === "en") langVal = "en-US";
            document.getElementById("cfg-lang").value = langVal;

            const lvl = serverConfigData.leveling || {};
            document.getElementById("cfg-leveling-enabled").checked = lvl.enabled === true;
            const minXp = (o, d) => (o && typeof o === "object" ? o.min : (typeof o === "number" ? o : d));
            const maxXp = (o, d) => (o && typeof o === "object" ? o.max : (typeof o === "number" ? o : d));
            document.getElementById("cfg-tx-min").value = minXp(lvl.text_xp, 15);
            document.getElementById("cfg-tx-max").value = maxXp(lvl.text_xp, 25);
            document.getElementById("cfg-vx-min").value = minXp(lvl.voice_xp, 10);
            document.getElementById("cfg-vx-max").value = maxXp(lvl.voice_xp, 20);
            document.getElementById("cfg-lvl-channel").value = lvl.level_up_channel || "";
            document.getElementById("cfg-lead-channel").value = lvl.leaderboard_channel || "";
            document.getElementById("cfg-level-card-custom").value = lvl.card_custom_text || "";
            const levelLayout = lvl.card_layout || {};
            const levelLayoutDefaults = {
                avatar_x: 158, avatar_y: 200, avatar_size: 220,
                name_x: 310, name_y: 48, rank_x: 310, rank_y: 118,
                level_x: 1152, level_y: 40, bar_x: 310, bar_y: 250,
                bar_width: 830, bar_height: 44, custom_x: 720, custom_y: 345, custom_size: 28
            };
            Object.keys(levelLayoutDefaults).forEach(key => {
                const el = document.getElementById(`cfg-level-${key.replaceAll("_", "-")}`);
                if (el) el.value = levelLayout[key] ?? levelLayoutDefaults[key];
            });
            const persona = serverConfigData.premium_persona || {};
            if ($("cfg-premium-bot-name")) $("cfg-premium-bot-name").value = persona.name || "";
            if ($("cfg-premium-bot-avatar")) $("cfg-premium-bot-avatar").value = persona.avatar || "";

            const chatbot = serverConfigData.chatbot || {};
            if ($("cfg-ai-enabled")) $("cfg-ai-enabled").checked = chatbot.enabled === true;
            if ($("cfg-ai-emotional")) $("cfg-ai-emotional").checked = chatbot.emotional_support === true;
            if ($("cfg-ai-transcription")) $("cfg-ai-transcription").checked = chatbot.voice_transcription === true;
            document.getElementById("cfg-ai-prompt").value = chatbot.personality_prompt || "";
            document.getElementById("cfg-ai-toxicity").value = chatbot.toxicity_threshold || 0.8;
            document.getElementById("toxicity-value").innerText = chatbot.toxicity_threshold || 0.8;
            if ($("cfg-ai-channels")) $("cfg-ai-channels").value = (chatbot.channel_ids || []).join(", ");
            if ($("cfg-achievements-enabled")) $("cfg-achievements-enabled").checked = (serverConfigData.achievements || {}).enabled === true;

            const logs = serverConfigData.logs || {};
            const tickets = serverConfigData.tickets || {};
            document.getElementById("cfg-log-messages").value = logs.messages || "";
            document.getElementById("cfg-log-moderation").value = logs.moderation || "";
            document.getElementById("cfg-log-voice").value = logs.voice || "";
            document.getElementById("cfg-log-members").value = logs.members || "";
            document.getElementById("cfg-log-joins").value = logs.joins || "";
            if ($("cfg-log-alts")) document.getElementById("cfg-log-alts").value = logs.alts || "";
            if ($("cfg-log-hijack")) $("cfg-log-hijack").value = logs.hijack || "";
            if ($("cfg-log-tickets")) $("cfg-log-tickets").value = logs.tickets || tickets.transcript_channel_id || "";
            if ($("cfg-log-verification")) $("cfg-log-verification").value = logs.verification || "";

            document.getElementById("cfg-ticket-category").value = tickets.category_name || "Tickets";
            document.getElementById("cfg-ticket-transcript").value = tickets.transcript_channel_id || logs.tickets || "";
            const ticketClosePerm = tickets.close_permission || "everyone";
            if ($("cfg-ticket-close-perm")) $("cfg-ticket-close-perm").value = ticketClosePerm;
            if ($("tp-close-perm")) $("tp-close-perm").value = ticketClosePerm;
            const transcriptDm = !!tickets.send_transcript_dm;
            if ($("cfg-ticket-transcript-dm")) $("cfg-ticket-transcript-dm").checked = transcriptDm;
            if ($("tp-transcript-dm")) $("tp-transcript-dm").checked = transcriptDm;
            fillTicketDesigner(tickets);

            const mod = serverConfigData.moderation || {};
            const esc = mod.escalate || {};
            if ($("cfg-esc-enabled")) $("cfg-esc-enabled").checked = !!esc.enabled;
            if ($("cfg-esc-to")) $("cfg-esc-to").value = esc.warns_timeout || 3;
            if ($("cfg-esc-mins")) $("cfg-esc-mins").value = esc.timeout_minutes || 30;
            if ($("cfg-esc-kick")) $("cfg-esc-kick").value = esc.warns_kick || 5;
            if ($("cfg-esc-window")) $("cfg-esc-window").value = esc.window_hours || 24;
            if ($("cfg-mod-appeals-channel")) $("cfg-mod-appeals-channel").value = mod.appeals_channel || "";
            if ($("cfg-mod-mute-role")) $("cfg-mod-mute-role").value = mod.mute_role_id || "";
            loadConfigRevisions();

            const am = serverConfigData.automod || {};
            document.getElementById("cfg-automod-enabled").checked = !!am.enabled;
            document.getElementById("cfg-automod-block-invites").checked = am.block_invites !== false;
            document.getElementById("cfg-automod-auto-warn").checked = am.auto_warn === true;
            if ($("cfg-automod-hijack")) $("cfg-automod-hijack").checked = am.hijack !== false;
            if ($("cfg-automod-hijack-timeout")) $("cfg-automod-hijack-timeout").checked = am.hijack_timeout !== false;
            document.getElementById("cfg-automod-mentions").value = am.mention_limit || 5;
            document.getElementById("cfg-automod-spam-threshold").value = am.spam_threshold || 3;
            fillLinksConfig(am.links || {});
            loadServerRadarDomains(guildId);

            const w = serverConfigData.welcome || {};
            document.getElementById("cfg-welcome-enabled").checked = !!w.enabled;
            document.getElementById("cfg-welcome-channel").value = w.channel_id || "";
            document.getElementById("cfg-welcome-msg").value = w.message || "";
            document.getElementById("cfg-welcome-heading").value = w.card_heading || ((serverConfigData.lang || "").startsWith("en") ? "WELCOME" : "BIENVENIDO");
            document.getElementById("cfg-welcome-member-label").value = w.member_label || ((serverConfigData.lang || "").startsWith("en") ? "Member" : "Miembro");
            document.getElementById("cfg-welcome-custom-text").value = w.custom_text || "";
            const wl = w.layout || {};
            const layoutDefaults = {avatar_x:512, avatar_y:205, avatar_size:220, heading_x:512, heading_y:330, name_x:512, name_y:391, member_x:512, member_y:435, custom_x:512, custom_y:60, custom_size:26};
            Object.keys(layoutDefaults).forEach(key => {
                const el = document.getElementById(`cfg-welcome-${key.replaceAll("_", "-")}`);
                if (el) el.value = wl[key] ?? layoutDefaults[key];
            });
            const gb = serverConfigData.goodbye || {};
            document.getElementById("cfg-goodbye-enabled").checked = !!gb.enabled;
            document.getElementById("cfg-goodbye-channel").value = gb.channel_id || "";
            document.getElementById("cfg-goodbye-msg").value = gb.message || "";

            const star = serverConfigData.starboard || {};
            document.getElementById("cfg-star-enabled").checked = !!star.enabled;
            document.getElementById("cfg-star-channel").value = star.channel_id || "";
            document.getElementById("cfg-star-limit").value = star.limit || 3;

            try {
                const ecoRes = await fetch(`/api/guilds/${guildId}/economy/settings`);
                if (ecoRes.ok) {
                    const ecoCfg = await ecoRes.json();
                    if ($("cfg-eco-enabled")) $("cfg-eco-enabled").checked = ecoCfg.enabled !== false;
                    if ($("cfg-eco-name")) $("cfg-eco-name").value = ecoCfg.currency_name || "Langostas";
                    if ($("cfg-eco-symbol")) $("cfg-eco-symbol").value = ecoCfg.currency_symbol || "🦞";
                    if ($("cfg-eco-daily")) $("cfg-eco-daily").value = ecoCfg.daily_reward ?? 200;
                    if ($("cfg-eco-work-min")) $("cfg-eco-work-min").value = ecoCfg.work_min ?? 50;
                    if ($("cfg-eco-work-max")) $("cfg-eco-work-max").value = ecoCfg.work_max ?? 150;
                    if ($("cfg-eco-tax")) $("cfg-eco-tax").value = ecoCfg.transfer_tax ?? 0.05;
                    if ($("cfg-eco-bank-max")) $("cfg-eco-bank-max").value = ecoCfg.bank_max ?? 50000;
                }
            } catch (e) {
                const eco = serverConfigData.economy || {};
                if ($("cfg-eco-enabled")) $("cfg-eco-enabled").checked = eco.enabled !== false;
                if ($("cfg-eco-symbol")) $("cfg-eco-symbol").value = eco.currency_symbol || "🦞";
            }

            try {
                const raid = await (await fetch(`/api/guilds/${guildId}/antiraid`)).json();
                document.getElementById("cfg-raid-enabled").checked = !!raid.enabled;
                document.getElementById("cfg-raid-threshold").value = raid.join_threshold || 10;
                document.getElementById("cfg-raid-window").value = raid.window_seconds || 10;
                document.getElementById("cfg-raid-lock").value = raid.lockdown_minutes || 5;
                document.getElementById("cfg-raid-channel").value = raid.alert_channel_id || "";
            } catch (e) { console.error(e); }

            const sugg = serverConfigData.suggestions || {};
            if ($("cfg-suggestions-channel")) $("cfg-suggestions-channel").value = sugg.channel || "";
            if ($("cfg-suggestions-threshold")) $("cfg-suggestions-threshold").value = sugg.auto_approve_threshold || 10;

            try {
                const nukeData = await (await fetch(`/api/guilds/${guildId}/antinuke`)).json();
                const nuke = nukeData.config || {};
                if ($("cfg-nuke-enabled")) $("cfg-nuke-enabled").checked = !!nuke.enabled;
                if ($("cfg-nuke-action")) $("cfg-nuke-action").value = nuke.action || "strip_roles";
                if ($("cfg-nuke-channel")) $("cfg-nuke-channel").value = nuke.log_channel_id || "";
                if ($("cfg-nuke-channels")) $("cfg-nuke-channels").value = nuke.max_channel_deletes || 3;
                if ($("cfg-nuke-roles")) $("cfg-nuke-roles").value = nuke.max_role_deletes || 3;
                if ($("cfg-nuke-kicks")) $("cfg-nuke-kicks").value = nuke.max_kicks || 5;
                if ($("cfg-nuke-bans")) $("cfg-nuke-bans").value = nuke.max_bans || 5;
                if ($("cfg-nuke-window")) $("cfg-nuke-window").value = nuke.window_seconds || 10;
                renderAntiNukeLogs(nukeData.logs || []);
            } catch (e) { console.error(e); }

            loadAutoResponses();
            loadCustomCommands();

            loadGuildBackupInfo();
            switchSubConfig("general");
        } catch (e) {
            console.error(e);
        }
    }

    if (tabId === "moderation") {
        loadInfractionsAndAppeals();
        loadModQueue();
        runSecurityAudit();
        const exp = document.getElementById("btn-export-infra");
        if (exp) exp.href = `/api/guilds/${guildId}/export/sanctions?format=csv`;
        const expJson = document.getElementById("btn-export-infra-json");
        if (expJson) expJson.href = `/api/guilds/${guildId}/export/sanctions?format=json`;
        const expAudit = document.getElementById("btn-export-audit");
        if (expAudit) expAudit.href = `/api/guilds/${guildId}/export/audit?format=csv`;
    }
    if (tabId === "alts") loadAlts();
    if (tabId === "verifications") loadVerifications();

    if (tabId === "staff" && permissionsConfig.is_admin) {
        try {
            const roles = await (await fetch(`/api/guilds/${guildId}/roles`)).json();
            const rSelect = document.getElementById("staff-role-select");
            rSelect.innerHTML = `<option value="">${t("dash.empty.select_role")}</option>`;
            roles.forEach(r => {
                const opt = document.createElement("option");
                opt.value = r.id;
                opt.innerText = r.name;
                rSelect.appendChild(opt);
            });
            document.getElementById("staff-scope-type").onchange = (e) => {
                document.getElementById("staff-channels-container").classList.toggle("hidden", e.target.value === "global");
            };
        } catch (e) { console.error(e); }
    }

    if (tabId === "ranking") {
        try {
            const rankData = await (await fetch(`/api/guilds/${guildId}/leaderboard`)).json();
            // Con un error (403, 500…) la API devuelve {detail}: tabla vacía en vez de «Cargando…» eterno.
            const leaderboard = Array.isArray(rankData.leaderboard) ? rankData.leaderboard : [];
            await resolveUsers(leaderboard.map(u => u.user_id));
            const tbody = document.getElementById("ranking-table-body");
            tbody.innerHTML = "";
            if (!leaderboard.length) {
                tbody.innerHTML = `<tr><td colspan="5" class="empty">${htmlEscape(rankData.detail || t("dash.empty.xp"))}</td></tr>`;
            } else {
                leaderboard.forEach((u, i) => {
                    tbody.insertAdjacentHTML("beforeend", `<tr>
                        <td>#${i + 1}</td><td>${userCell(u.user_id)}</td>
                        <td>${u.level}</td><td>${u.xp}</td><td>${u.weekly_xp}</td></tr>`);
                });
            }
        } catch (e) { console.error(e); }
    }

    if (tabId === "invites") {
        const btnInvite = document.getElementById("btn-admin-create-invite");
        if (btnInvite) {
            btnInvite.classList.toggle("hidden", !(currentUser && currentUser.is_owner));
        }
        try {
            const invData = await (await fetch(`/api/guilds/${guildId}/invites`)).json();
            const inviters = Array.isArray(invData.leaderboard) ? invData.leaderboard : [];
            await resolveUsers(inviters.map(u => u.inviter_id));
            const tbody = document.getElementById("invites-table-body");
            tbody.innerHTML = "";
            if (!inviters.length) {
                tbody.innerHTML = `<tr><td colspan="2" class="empty">${htmlEscape(invData.detail || t("dash.empty.invites"))}</td></tr>`;
            } else {
                inviters.forEach(u => {
                    tbody.insertAdjacentHTML("beforeend", `<tr>
                        <td>${userCell(u.inviter_id)}</td><td>${u.invite_count}</td></tr>`);
                });
            }
        } catch (e) { console.error(e); }
    }

    if (tabId === "economy") {
        await loadEconomyTab(guildId);
    }
}

async function saveStaffPermissions() {
    const roleId = document.getElementById("staff-role-select").value;
    if (!roleId) return toast(t("toast.select_role"), "warning");
    const permissions = [...document.querySelectorAll(".staff-perm-checkbox:checked")].map(c => c.value);
    const scopeType = document.getElementById("staff-scope-type").value;
    const scopedChannels = [];
    if (scopeType !== "global") {
        for (const opt of document.getElementById("staff-channels-select").options) {
            if (opt.selected) scopedChannels.push(opt.value);
        }
    }
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/staff-permissions`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ role_id: parseInt(roleId), permissions, scope_type: scopeType, scoped_channels: scopedChannels })
        });
        if (res.ok) toast("Permisos guardados");
        else throw new Error();
    } catch {
        toast("Error al guardar staff", "error");
    }
}

async function saveAllConfig() {
    if (!currentGuildId) return;
    const merge = (key, patch) => {
        serverConfigData[key] = { ...(serverConfigData[key] || {}), ...patch };
    };
    serverConfigData.prefix = document.getElementById("cfg-prefix").value;
    serverConfigData.lang = document.getElementById("cfg-lang").value;
    serverConfigData.language = serverConfigData.lang;
    const levelNumber = (id, fallback) => {
        const raw = document.getElementById(id)?.value;
        if (raw === undefined || raw === "") return fallback;
        const value = Number(raw);
        return Number.isFinite(value) ? value : fallback;
    };
    merge("leveling", {
        enabled: document.getElementById("cfg-leveling-enabled").checked,
        text_xp: { min: parseInt(document.getElementById("cfg-tx-min").value), max: parseInt(document.getElementById("cfg-tx-max").value) },
        voice_xp: { min: parseInt(document.getElementById("cfg-vx-min").value), max: parseInt(document.getElementById("cfg-vx-max").value) },
        level_up_channel: document.getElementById("cfg-lvl-channel").value || "",
        leaderboard_channel: document.getElementById("cfg-lead-channel").value || "",
        card_custom_text: document.getElementById("cfg-level-card-custom")?.value || "",
        card_layout: {
            avatar_x: levelNumber("cfg-level-avatar-x", 158),
            avatar_y: levelNumber("cfg-level-avatar-y", 200),
            avatar_size: levelNumber("cfg-level-avatar-size", 220),
            name_x: levelNumber("cfg-level-name-x", 310),
            name_y: levelNumber("cfg-level-name-y", 48),
            rank_x: levelNumber("cfg-level-rank-x", 310),
            rank_y: levelNumber("cfg-level-rank-y", 118),
            level_x: levelNumber("cfg-level-level-x", 1152),
            level_y: levelNumber("cfg-level-level-y", 40),
            bar_x: levelNumber("cfg-level-bar-x", 310),
            bar_y: levelNumber("cfg-level-bar-y", 250),
            bar_width: levelNumber("cfg-level-bar-width", 830),
            bar_height: levelNumber("cfg-level-bar-height", 44),
            custom_x: levelNumber("cfg-level-custom-x", 720),
            custom_y: levelNumber("cfg-level-custom-y", 345),
            custom_size: levelNumber("cfg-level-custom-size", 28)
        }
    });
    serverConfigData.premium_persona = {
        name: $("cfg-premium-bot-name")?.value.trim() || "",
        avatar: $("cfg-premium-bot-avatar")?.value.trim() || ""
    };
    const isPrem = !!(guildsCache[currentGuildId] && guildsCache[currentGuildId].is_premium);
    serverConfigData.chatbot = {
        enabled: ($("cfg-ai-enabled") && isPrem) ? $("cfg-ai-enabled").checked : false,
        emotional_support: ($("cfg-ai-emotional") && isPrem) ? $("cfg-ai-emotional").checked : false,
        voice_transcription: ($("cfg-ai-transcription") && isPrem) ? $("cfg-ai-transcription").checked : false,
        personality_prompt: document.getElementById("cfg-ai-prompt").value,
        toxicity_threshold: parseFloat(document.getElementById("cfg-ai-toxicity").value),
        channel_ids: ($("cfg-ai-channels") && $("cfg-ai-channels").value || "").split(/[,\s]+/).filter(Boolean)
    };
    merge("achievements", {
        enabled: $("cfg-achievements-enabled") ? $("cfg-achievements-enabled").checked : false
    });
    merge("logs", {
        messages: document.getElementById("cfg-log-messages").value || "",
        moderation: document.getElementById("cfg-log-moderation").value || "",
        voice: document.getElementById("cfg-log-voice").value || "",
        members: document.getElementById("cfg-log-members").value || "",
        joins: document.getElementById("cfg-log-joins").value || "",
        alts: (document.getElementById("cfg-log-alts") && document.getElementById("cfg-log-alts").value) || "",
        hijack: ($("cfg-log-hijack") && $("cfg-log-hijack").value) || "",
        tickets: ($("cfg-log-tickets") && $("cfg-log-tickets").value) || ($("cfg-ticket-transcript") && $("cfg-ticket-transcript").value) || "",
        verification: ($("cfg-log-verification") && $("cfg-log-verification").value) || (serverConfigData.logs && serverConfigData.logs.verification) || "",
        server: (serverConfigData.logs && serverConfigData.logs.server) || ""
    });
    const designed = collectTicketDesigner();
    const closePerm = ($("cfg-ticket-close-perm") && $("cfg-ticket-close-perm").value)
        || ($("tp-close-perm") && $("tp-close-perm").value)
        || (serverConfigData.tickets && serverConfigData.tickets.close_permission)
        || "everyone";
    const transcriptDmVal = ($("cfg-ticket-transcript-dm") && $("cfg-ticket-transcript-dm").checked)
        || ($("tp-transcript-dm") && $("tp-transcript-dm").checked)
        || false;
    const ticketsPatch = {
        category_name: document.getElementById("cfg-ticket-category").value || "Tickets",
        transcript_channel_id: document.getElementById("cfg-ticket-transcript").value
            || ($("cfg-log-tickets") && $("cfg-log-tickets").value)
            || "",
        close_permission: closePerm,
        send_transcript_dm: transcriptDmVal,
        categories: (ticketDesignerReady && designed.categories.length)
            ? designed.categories
            : (serverConfigData.tickets && serverConfigData.tickets.categories) || []
    };
    if (ticketDesignerReady) ticketsPatch.panel = designed.panel;
    merge("tickets", ticketsPatch);
    merge("moderation", {
        ...(serverConfigData.moderation || {}),
        escalate: {
            enabled: $("cfg-esc-enabled") ? $("cfg-esc-enabled").checked : false,
            warns_timeout: parseInt($("cfg-esc-to") && $("cfg-esc-to").value) || 3,
            timeout_minutes: parseInt($("cfg-esc-mins") && $("cfg-esc-mins").value) || 30,
            warns_kick: parseInt($("cfg-esc-kick") && $("cfg-esc-kick").value) || 5,
            window_hours: parseInt($("cfg-esc-window") && $("cfg-esc-window").value) || 24
        }
    });
    merge("automod", {
        enabled: document.getElementById("cfg-automod-enabled").checked,
        block_invites: document.getElementById("cfg-automod-block-invites").checked,
        auto_warn: document.getElementById("cfg-automod-auto-warn").checked,
        mention_limit: parseInt(document.getElementById("cfg-automod-mentions").value) || 5,
        spam_threshold: parseInt(document.getElementById("cfg-automod-spam-threshold").value) || 3,
        hijack: !$("cfg-automod-hijack") || $("cfg-automod-hijack").checked,
        hijack_timeout: !$("cfg-automod-hijack-timeout") || $("cfg-automod-hijack-timeout").checked,
        links: collectLinksConfig()
    });
    const welcomeNumber = (id, fallback) => {
        const raw = document.getElementById(id)?.value;
        if (raw === undefined || raw === "") return fallback;
        const value = Number(raw);
        return Number.isFinite(value) ? value : fallback;
    };
    merge("welcome", {
        enabled: document.getElementById("cfg-welcome-enabled").checked,
        channel_id: document.getElementById("cfg-welcome-channel").value || "",
        message: document.getElementById("cfg-welcome-msg").value,
        card_heading: document.getElementById("cfg-welcome-heading").value || "BIENVENIDO",
        member_label: document.getElementById("cfg-welcome-member-label").value || "Miembro",
        custom_text: document.getElementById("cfg-welcome-custom-text")?.value || "",
        layout: {
            avatar_x: welcomeNumber("cfg-welcome-avatar-x", 512),
            avatar_y: welcomeNumber("cfg-welcome-avatar-y", 205),
            avatar_size: welcomeNumber("cfg-welcome-avatar-size", 220),
            heading_x: welcomeNumber("cfg-welcome-heading-x", 512),
            heading_y: welcomeNumber("cfg-welcome-heading-y", 330),
            name_x: welcomeNumber("cfg-welcome-name-x", 512),
            name_y: welcomeNumber("cfg-welcome-name-y", 391),
            member_x: welcomeNumber("cfg-welcome-member-x", 512),
            member_y: welcomeNumber("cfg-welcome-member-y", 435),
            custom_x: welcomeNumber("cfg-welcome-custom-x", 512),
            custom_y: welcomeNumber("cfg-welcome-custom-y", 60),
            custom_size: welcomeNumber("cfg-welcome-custom-size", 26)
        }
    });
    merge("goodbye", {
        enabled: document.getElementById("cfg-goodbye-enabled").checked,
        channel_id: document.getElementById("cfg-goodbye-channel").value || "",
        message: document.getElementById("cfg-goodbye-msg").value
    });
    merge("starboard", {
        enabled: document.getElementById("cfg-star-enabled").checked,
        channel_id: document.getElementById("cfg-star-channel").value || "",
        limit: parseInt(document.getElementById("cfg-star-limit").value) || 3
    });
    merge("economy", {
        enabled: document.getElementById("cfg-eco-enabled").checked,
        currency_symbol: document.getElementById("cfg-eco-symbol").value || "🦞"
    });
    merge("suggestions", {
        channel: $("cfg-suggestions-channel")?.value || "",
        auto_approve_threshold: parseInt($("cfg-suggestions-threshold")?.value) || 10
    });
    merge("moderation", {
        appeals_channel: $("cfg-mod-appeals-channel")?.value || "",
        mute_role_id: $("cfg-mod-mute-role")?.value || ""
    });
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/config`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(serverConfigData)
        });
        if ($("cfg-eco-name")) {
            await fetch(`/api/guilds/${currentGuildId}/economy/settings`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    enabled: $("cfg-eco-enabled") ? $("cfg-eco-enabled").checked : true,
                    currency_name: $("cfg-eco-name") ? $("cfg-eco-name").value.trim() : "Langostas",
                    currency_symbol: $("cfg-eco-symbol") ? $("cfg-eco-symbol").value.trim() : "🦞",
                    daily_reward: parseInt($("cfg-eco-daily")?.value, 10) || 200,
                    work_min: parseInt($("cfg-eco-work-min")?.value, 10) || 50,
                    work_max: parseInt($("cfg-eco-work-max")?.value, 10) || 150,
                    transfer_tax: parseFloat($("cfg-eco-tax")?.value) || 0.05,
                    bank_max: parseInt($("cfg-eco-bank-max")?.value, 10) || 50000
                })
            }).catch(e => console.error("Error syncing economy config:", e));
        }
        await fetch(`/api/guilds/${currentGuildId}/antiraid`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                enabled: document.getElementById("cfg-raid-enabled").checked,
                join_threshold: parseInt(document.getElementById("cfg-raid-threshold").value) || 10,
                window_seconds: parseInt(document.getElementById("cfg-raid-window").value) || 10,
                lockdown_minutes: parseInt(document.getElementById("cfg-raid-lock").value) || 5,
                alert_channel_id: document.getElementById("cfg-raid-channel").value || ""
            })
        });
        if ($("cfg-nuke-enabled")) {
            await fetch(`/api/guilds/${currentGuildId}/antinuke`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    enabled: $("cfg-nuke-enabled").checked,
                    action: $("cfg-nuke-action")?.value || "strip_roles",
                    log_channel_id: $("cfg-nuke-channel")?.value || "",
                    max_channel_deletes: parseInt($("cfg-nuke-channels")?.value) || 3,
                    max_role_deletes: parseInt($("cfg-nuke-roles")?.value) || 3,
                    max_bans: parseInt($("cfg-nuke-bans")?.value) || 5,
                    max_kicks: parseInt($("cfg-nuke-kicks")?.value) || 5,
                    window_seconds: parseInt($("cfg-nuke-window")?.value) || 10
                })
            });
        }
        if (res.ok) toast("Guardado. El bot lo aplica al momento.");
        else throw new Error();
    } catch {
        toast(t("toast.save_error"), "error");
    }
}

async function saveChatbotToggle() {
    if (!currentGuildId) return;
    const isPrem = !!(guildsCache[currentGuildId] && guildsCache[currentGuildId].is_premium);
    if (!serverConfigData.chatbot) serverConfigData.chatbot = {};
    if ($("cfg-ai-enabled")) {
        if ($("cfg-ai-enabled").checked && !isPrem) {
            toast("El Chatbot de IA es una función exclusiva para servidores Dabot Premium ⭐", "warn");
            $("cfg-ai-enabled").checked = false;
            return;
        }
        serverConfigData.chatbot.enabled = $("cfg-ai-enabled").checked === true;
    }
    if ($("cfg-ai-emotional")) {
        if ($("cfg-ai-emotional").checked && !isPrem) {
            toast("Los mensajes de apoyo emocional de la IA son exclusivos para servidores Dabot Premium ⭐", "warn");
            $("cfg-ai-emotional").checked = false;
            return;
        }
        serverConfigData.chatbot.emotional_support = $("cfg-ai-emotional").checked === true;
    }
    if ($("cfg-ai-transcription")) {
        if ($("cfg-ai-transcription").checked && !isPrem) {
            toast("La transcripción de audios con IA es exclusiva para servidores Dabot Premium ⭐", "warn");
            $("cfg-ai-transcription").checked = false;
            return;
        }
        serverConfigData.chatbot.voice_transcription = $("cfg-ai-transcription").checked === true;
    }
    serverConfigData.chatbot.personality_prompt = ($("cfg-ai-prompt") && $("cfg-ai-prompt").value) || "";
    serverConfigData.chatbot.toxicity_threshold = parseFloat(($("cfg-ai-toxicity") && $("cfg-ai-toxicity").value) || "0.8");
    serverConfigData.chatbot.channel_ids = ($("cfg-ai-channels") && $("cfg-ai-channels").value || "").split(/[,\s]+/).filter(Boolean);
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/config`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(serverConfigData)
        });
        if (!res.ok) throw new Error();
        toast("Configuración de IA actualizada.", "success");
    } catch {
        toast(t("toast.save_error"), "error");
    }
}

function htmlEscape(value) {
    return String(value ?? "").replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[ch]));
}

// Solo http(s): evita href/src javascript: con datos externos.
function safeUrl(value, fallback = "#") {
    const v = String(value || "").trim();
    return /^https?:\/\//i.test(v) ? htmlEscape(v) : fallback;
}

// Argumento de texto para un handler data-on* construido en HTML.
function jsArg(value) {
    return htmlEscape(JSON.stringify(String(value ?? "")));
}

function renderHealth(health, premium, isPremium) {
    const box = $("health-list");
    const score = $("health-score");
    if (score) score.innerText = health ? `${health.score}%` : (isPremium ? "Premium" : "—");
    if (!box) return;
    const items = (health && health.items) || [];
    if (!items.length) {
        box.innerHTML = "";
        return;
    }
    box.innerHTML = items.map(i => `<div class="switch-row">
        <div><b>${i.ok ? "✅" : "—"} ${htmlEscape(i.label)}</b><p>${htmlEscape(i.hint || "")}</p></div>
        ${i.premium ? `<span class="pill vip">${isPremium ? t("dash.active") : t("dash.free_pill")}</span>` : ""}
    </div>`).join("");
}

function esc(s) {
    return htmlEscape(s);
}

document.addEventListener("dabot:lang", () => {
    if (window.DabotI18n) window.DabotI18n.apply();
    if (currentGuildId) {
        const active = document.querySelector("#guild-nav .nav-btn.active");
        const tab = active && active.id ? active.id.replace("nav-", "") : "overview";
        loadGuildData(currentGuildId, tab);
    } else {
        loadGuildsList();
    }
});

window.onload = loadUser;

function escapeHtml(str) {
    return htmlEscape(str);
}
