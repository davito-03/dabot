// Moderación: sanciones y apelaciones, multicuentas, verificación, cola de moderación, enlaces bloqueados, radar y auditoría de seguridad.
// Parte de la dashboard (static/js/dashboard/*.js). Los ficheros se cargan en orden
// (core → moderation → tickets → discord → admin → music → economy) y comparten el ámbito global de la página.

async function loadInfractionsAndAppeals() {
    try {
        const infractions = await (await fetch(`/api/guilds/${currentGuildId}/infractions`)).json();
        await resolveUsers(infractions.map(i => i.user_id));
        const tbody = document.getElementById("infractions-table-body");
        tbody.innerHTML = "";
        if (!infractions.length) {
            tbody.innerHTML = `<tr><td colspan="6" class="empty">${t("dash.empty.infractions")}</td></tr>`;
        } else {
            infractions.forEach(i => {
                const canAppeal = String(i.user_id) === String(currentUser.user_id) && i.status === "active";
                const appealBtn = canAppeal
                    ? `<button class="btn btn-ghost btn-sm" data-onclick="openAppealModal(${i.id})">Apelar</button>`
                    : `<span class="pill">${i.status || "active"}</span>`;
                tbody.insertAdjacentHTML("beforeend", `<tr>
                    <td>${userCell(i.user_id)}</td>
                    <td><span class="pill">${i.type}</span></td>
                    <td>${esc(i.reason || "")}</td>
                    <td>${esc(i.staff_note || "—")}</td>
                    <td>${new Date(i.timestamp).toLocaleString()}</td>
                    <td>${appealBtn}</td></tr>`);
            });
        }
    } catch (e) { console.error(e); }

    const isStaff = permissionsConfig.is_admin || permissionsConfig.permissions.includes("resolve_appeals");
    const appealsSection = document.getElementById("appeals-section");
    if (!appealsSection) return;
    if (!isStaff) { appealsSection.classList.add("hidden"); return; }
    appealsSection.classList.remove("hidden");
    try {
        const appeals = await (await fetch(`/api/guilds/${currentGuildId}/appeals`)).json();
        await resolveUsers(appeals.map(a => a.user_id));
        const tbody = document.getElementById("appeals-table-body");
        tbody.innerHTML = "";
        if (!appeals.length) {
            tbody.innerHTML = `<tr><td colspan="5" class="empty">${t("dash.empty.appeals")}</td></tr>`;
        } else {
            appeals.forEach(a => {
                const actBtn = a.status === "pending"
                    ? `<button class="btn btn-primary btn-sm" data-onclick="resolveAppeal(${a.infraction_id}, 'approve')">Aceptar</button>
                       <button class="btn btn-danger btn-sm" data-onclick="resolveAppeal(${a.infraction_id}, 'reject')">Rechazar</button>`
                    : `<span class="pill">${a.status}</span>`;
                tbody.insertAdjacentHTML("beforeend", `<tr>
                    <td class="mono">#${a.infraction_id}</td>
                    <td>${userCell(a.user_id)}</td>
                    <td>${htmlEscape(a.appeal_reason || "")}</td>
                    <td>${a.status}</td><td>${actBtn}</td></tr>`);
            });
        }
    } catch (e) { console.error(e); }
}

async function openApplySanctionModal() {
    const { value: formValues } = await Swal.fire({
        title: t("dash.raw.apply_sanction"),
        background: "#1e1713", color: "#f5ead9", confirmButtonColor: "#fb7185",
        confirmButtonText: t("dash.sanction"),
        html: `<div class="stack" style="text-align:left">
            <label>${t("dash.user_id_label")}</label><input id="swal-user-id" class="swal2-input">
            <select id="swal-type" class="swal2-select">
                <option value="warn">Warn</option>
                <option value="timeout">Timeout 10m</option>
                <option value="kick">Kick</option>
                <option value="ban">Ban</option>
            </select>
            <textarea id="swal-reason" class="swal2-textarea" placeholder="${t("dash.table.reason")}"></textarea>
        </div>`,
        preConfirm: () => ({
            user_id: document.getElementById("swal-user-id").value,
            type: document.getElementById("swal-type").value,
            reason: document.getElementById("swal-reason").value
        })
    });
    if (!formValues) return;
    if (!formValues.user_id || !formValues.reason) return toast(t("dash.required_fields"), "warning");
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/infractions`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ user_id: parseInt(formValues.user_id), type: formValues.type, reason: formValues.reason })
        });
        if (res.ok) { toast(t("toast.applied")); loadInfractionsAndAppeals(); }
        else {
            const data = await res.json();
            throw new Error(data.detail);
        }
    } catch (e) { toast(e.message || "Error", "error"); }
}

async function openAppealModal(infractionId) {
    const { value: text } = await Swal.fire({
        title: `Apelar #${infractionId}`, input: "textarea",
        showCancelButton: true, background: "#1e1713", color: "#f5ead9", confirmButtonColor: "#ff5a36"
    });
    if (!text) return;
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/appeals`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ infraction_id: infractionId, reason: text })
        });
        if (res.ok) { toast(t("toast.appeal_sent")); loadInfractionsAndAppeals(); }
        else { const data = await res.json(); throw new Error(data.detail); }
    } catch (e) { toast(e.message || "Error", "error"); }
}

async function resolveAppeal(infractionId, action) {
    const { value: responseText } = await Swal.fire({
        title: action === "approve" ? "Aprobar" : "Rechazar",
        input: "textarea", showCancelButton: true,
        background: "#111a30", color: "#fff",
        confirmButtonColor: action === "approve" ? "#ff5a36" : "#d03434"
    });
    if (responseText === undefined) return;
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/appeals/${infractionId}/resolve`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action, response: responseText })
        });
        if (res.ok) { toast("Hecho"); loadInfractionsAndAppeals(); }
        else { const data = await res.json(); throw new Error(data.detail); }
    } catch (e) { toast(e.message || "Error", "error"); }
}

async function loadAudit() {
    const tbody = $("audit-table-body");
    if (!tbody || !currentGuildId) return;
    const type = ($("audit-filter") && $("audit-filter").value) || "";
    tbody.innerHTML = `<tr><td colspan="5" class="empty">${t("dash.empty.loading")}</td></tr>`;
    try {
        const url = `/api/guilds/${currentGuildId}/audit?limit=80` + (type ? `&type=${encodeURIComponent(type)}` : "");
        const data = await (await fetch(url)).json();
        const events = data.events || [];
        await resolveUsers(events.flatMap(e => [e.actor_id, e.target_id].filter(Boolean)));
        if (!events.length) {
            tbody.innerHTML = `<tr><td colspan="5" class="empty">${t("dash.empty.logs")}</td></tr>`;
            return;
        }
        tbody.innerHTML = events.map(e => `<tr>
            <td>${e.timestamp ? new Date(e.timestamp).toLocaleString() : ""}</td>
            <td><span class="pill">${e.type}</span></td>
            <td>${(e.summary || "").replace(/</g, "")}</td>
            <td>${e.actor_id ? userCell(e.actor_id) : "—"}</td>
            <td>${e.target_id ? userCell(e.target_id) : "—"}</td>
        </tr>`).join("");
    } catch (e) {
        tbody.innerHTML = `<tr><td colspan="5" class="empty">No se pudieron leer los registros.</td></tr>`;
    }
}

async function toggleAltShare(guildId, enabled) {
    const res = await fetch("/api/admin/alt-network", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ guild_id: parseInt(guildId, 10), enabled })
    });
    toast(res.ok ? (enabled ? t("dash.alt_share_on") : t("dash.alt_share_off")) : t("dash.change_fail"), res.ok ? "success" : "error");
}

const ALT_REASON = {
    misma_ip: "Misma IP",
    misma_red: "Misma red /24",
    mismo_dispositivo: "Mismo dispositivo (cookie)",
    mismo_navegador: "Misma huella de navegador",
    mismo_nombre: "Mismo nombre"
};

const ALT_STATUS = {
    pending: "Pendiente",
    approved: "Aprobado",
    denied: "Denegado",
    banned: "Baneado",
    allow_always: "Siempre"
};

function riskPill(c) {
    const label = (c.risk || "low").toLowerCase();
    return `<span class="pill risk-${label}">${c.score || 0} · ${label}</span>`;
}

function statusPill(status) {
    const st = status || "pending";
    return `<span class="pill st-${htmlEscape(st)}">${htmlEscape(ALT_STATUS[st] || st)}</span>`;
}

function caseActionsHtml(c, admin) {
    if (c.status !== "pending") return statusPill(c.status);
    const flag = admin ? "true" : "false";
    return `<div style="display:flex;gap:6px;flex-wrap:wrap">
        <button class="btn btn-primary btn-sm" data-onclick="resolveAltCase(${c.id},'ok',${flag})">Aprobar</button>
        <button class="btn btn-ghost btn-sm" data-onclick="resolveAltCase(${c.id},'no',${flag})">Denegar</button>
        <button class="btn btn-danger btn-sm" data-onclick="resolveAltCase(${c.id},'ban',${flag})">Banear</button>
        <button class="btn btn-ghost btn-sm" data-onclick="resolveAltCase(${c.id},'always',${flag})">Siempre</button>
    </div>`;
}

function matchesSummary(c) {
    const n = (c.matches || []).length;
    if (!n) return "—";
    return `${n} cuenta${n === 1 ? "" : "s"}`;
}

function sightingCell(c) {
    const s = c.last_sighting || {};
    const ev = c.evidence || {};
    const codes = [s.ip_code || ev.ip_code, s.net_code || ev.net_code].filter(Boolean).join(" · ");
    const raw = s.ip && !String(s.ip).startsWith("ip:") && !String(s.ip).startsWith("net:") ? String(s.ip) : "";
    const shown = raw ? `${raw}${codes ? " · " + codes : ""}` : (codes || "—");
    const dev = s.device_id ? ` · ${htmlEscape(s.device_id)}` : "";
    return `<span class="mono">${htmlEscape(shown)}${dev}</span>`;
}

async function resolveAltCase(caseId, action, admin) {
    const labels = { ok: "Aprobar", no: "Denegar", ban: "Banear", always: "Permitir siempre multicuentas" };
    const { isConfirmed } = await Swal.fire({
        title: labels[action] || action,
        text: `Caso #${caseId}`,
        icon: action === "ban" ? "warning" : "question",
        showCancelButton: true,
        confirmButtonColor: action === "ban" ? "#d03434" : "#ff5a36",
        background: "#111a30",
        color: "#fff"
    });
    if (!isConfirmed) return;
    const url = admin
        ? `/api/admin/alts/cases/${caseId}`
        : `/api/guilds/${currentGuildId}/alts/cases/${caseId}`;
    try {
        const res = await fetch(url, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ action })
        });
        const data = await res.json().catch(() => ({}));
        toast(data.message || data.detail || (res.ok ? "Hecho" : "Error"), res.ok ? "success" : "error");
        if (admin) {
            loadAdminAlts();
            loadAdminDiagnostics();
            loadAdminBotGuilds();
        } else {
            loadAlts();
        }
    } catch (e) {
        toast("Error de red", "error");
    }
}

async function loadAlts() {
    if (!currentGuildId) return;
    try {
        const q = ($("alts-query") && $("alts-query").value.trim()) || "";
        const url = `/api/guilds/${currentGuildId}/alts` + (q ? `?q=${encodeURIComponent(q)}` : "");
        const data = await (await fetch(url)).json();
        const scope = $("alts-scope");
        if (scope) scope.innerText = data.network ? t("dash.alts.scope.net") : t("dash.alts.scope");
        const casesBody = $("alts-cases-body");
        if (casesBody) {
            const cases = data.cases || [];
            casesBody.innerHTML = cases.length ? cases.map(c => `<tr>
                <td class="mono">#${c.id}</td>
                <td class="mono"><a href="#" data-onclick="event.preventDefault();lookupAlt(${jsArg(c.user_id)})">${htmlEscape(c.username || c.user_id)}</a><div class="mono">${htmlEscape(c.user_id)}</div></td>
                <td>${riskPill(c)} <span class="mono">${matchesSummary(c)}</span></td>
                <td>${statusPill(c.status)}<div class="mono">${(c.created_at || "").replace("T"," ").slice(0,16)}</div></td>
                <td>${caseActionsHtml(c, false)}</td>
            </tr>`).join("") : `<tr><td colspan="5" class="empty">${t("dash.empty.alt_cases")}</td></tr>`;
        }
        const body = $("alts-alerts-body");
        if (body) {
            const rows = data.alerts || [];
            body.innerHTML = rows.length ? rows.map(a => `<tr>
                <td class="mono"><a href="#" data-onclick="event.preventDefault();lookupAlt(${jsArg(a.user_a)})">${htmlEscape(a.user_a)}</a> · <a href="#" data-onclick="event.preventDefault();lookupAlt(${jsArg(a.user_b)})">${htmlEscape(a.user_b)}</a></td>
                <td>${htmlEscape(ALT_REASON[a.reason] || a.reason)}</td>
                <td>${a.score}</td>
                <td>${(a.created_at || "").replace("T", " ").slice(0, 16)}</td>
            </tr>`).join("") : `<tr><td colspan="4" class="empty">${t("dash.empty.alt_hits")}</td></tr>`;
        }
        if (data.dossier) renderDossier(data.dossier, "alts-dossier");
    } catch (e) {
        console.error(e);
    }
}

function lookupAlt(id) {
    if ($("alts-query")) $("alts-query").value = id;
    searchAlts();
}

async function searchAlts() {
    return loadAlts();
}

const VERIFY_METHOD = {
    web: "Navegador",
    emoji: "Emoji",
    math: "Mates",
    manual: "Staff",
    alt_approve: "Multicuenta"
};

const VERIFY_STATUS = {
    ok: "Verificado",
    already: "Ya estaba",
    pending: "Pendiente",
    fail: "Fallido",
    manual: "Manual",
    denied: "Denegado",
    vpn: "VPN / proxy"
};

function verifyStatusPill(st) {
    const s = st || "ok";
    return `<span class="pill st-${htmlEscape(s)}">${htmlEscape(VERIFY_STATUS[s] || s)}</span>`;
}

function verifyUserCell(row, admin) {
    const name = htmlEscape(row.username || row.user_id || "");
    const av = row.avatar_url || "";
    const img = av.startsWith("http") ? `<img src="${safeUrl(av, "")}" alt="">` : "";
    const uid = String(row.user_id || "");
    const fn = admin ? "adminLookupVerify" : "lookupVerify";
    return `<div class="user-cell">${img}<span><a href="#" data-onclick="event.preventDefault();${fn}(${jsArg(uid)})">${name || htmlEscape(uid)}</a><div class="mono">${htmlEscape(uid)}</div></span></div>`;
}

function verifyRiskCell(row) {
    if (row.risk_score === null || row.risk_score === undefined || row.risk_score === "") return "—";
    const label = row.risk_label || "";
    return `<span class="pill risk-${htmlEscape(label || "low")}">${htmlEscape(row.risk_score)}/100 ${htmlEscape(label)}</span>`;
}

function verifyNetCell(row) {
    const codes = [row.ip_code, row.net_code].filter(Boolean).join(" · ");
    const raw = row.ip && !String(row.ip).startsWith("ip:") && !String(row.ip).startsWith("net:") ? String(row.ip) : "";
    const vpn = row.vpn ? `<div><span class="pill st-vpn">${htmlEscape((row.vpn_kinds || []).join(" · ") || "VPN")}</span></div>` : "";
    if (raw) {
        const country = (row.country || "").replace(/</g, "");
        const isp = (row.isp || "").replace(/</g, "");
        return `<span class="mono">${raw.replace(/</g, "")}${country ? " · " + country : ""}${isp ? "<div>" + isp + "</div>" : ""}<div>${(codes || "").replace(/</g, "")}</div>${vpn}</span>`;
    }
    return `<span class="mono">${(codes || "—").replace(/</g, "")}${vpn}</span>`;
}

function lookupVerify(id) {
    if ($("verify-query")) $("verify-query").value = id;
    loadVerifications();
}

async function loadVerificationSettings() {
    if (!currentGuildId) return;
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/verification/settings`);
        if (!res.ok) return;
        const cfg = await res.json();
        if ($("vcfg-security-level")) $("vcfg-security-level").value = cfg.security_level || "normal";
        if ($("vcfg-min-age")) $("vcfg-min-age").value = String(cfg.min_account_age_days || 0);
        if ($("vcfg-block-avatar")) $("vcfg-block-avatar").checked = !!cfg.block_default_avatar;
        if ($("vcfg-quarantine-alts")) $("vcfg-quarantine-alts").checked = cfg.quarantine_alts !== false;
        if ($("vcfg-cross-check")) $("vcfg-cross-check").checked = cfg.cross_server_check !== false;
    } catch (e) {
        console.error("Failed to load verification settings:", e);
    }
}

async function saveVerificationSettings() {
    if (!currentGuildId) return;
    const btn = $("btn-save-verify-settings");
    const msg = $("vcfg-status-msg");
    if (btn) btn.disabled = true;
    if (msg) { msg.style.display = "none"; msg.innerText = ""; }
    try {
        const payload = {
            security_level: $("vcfg-security-level") ? $("vcfg-security-level").value : "normal",
            min_account_age_days: $("vcfg-min-age") ? parseInt($("vcfg-min-age").value, 10) : 0,
            block_default_avatar: $("vcfg-block-avatar") ? $("vcfg-block-avatar").checked : false,
            quarantine_alts: $("vcfg-quarantine-alts") ? $("vcfg-quarantine-alts").checked : true,
            cross_server_check: $("vcfg-cross-check") ? $("vcfg-cross-check").checked : true
        };
        const res = await fetch(`/api/guilds/${currentGuildId}/verification/settings`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await res.json().catch(() => ({}));
        if (res.ok) {
            if (msg) {
                msg.style.display = "block";
                msg.style.color = "var(--green)";
                msg.innerText = "✓ Configuración de verificación guardada correctamente.";
            }
            setTimeout(() => { if (msg) msg.style.display = "none"; }, 4000);
        } else {
            if (msg) {
                msg.style.display = "block";
                msg.style.color = "var(--danger)";
                msg.innerText = "Error: " + (data.detail || "No se pudo guardar la configuración.");
            }
        }
    } catch (e) {
        if (msg) {
            msg.style.display = "block";
            msg.style.color = "var(--danger)";
            msg.innerText = "Error de red al guardar la configuración.";
        }
    } finally {
        if (btn) btn.disabled = false;
    }
}

async function loadVerifications() {
    if (!currentGuildId) return;
    loadVerificationSettings();
    const peopleBody = $("verify-people-body");
    const eventsBody = $("verify-events-body");
    if (peopleBody) peopleBody.innerHTML = `<tr><td colspan="5" class="empty">${t("dash.empty.loading")}</td></tr>`;
    if (eventsBody) eventsBody.innerHTML = `<tr><td colspan="6" class="empty">${t("dash.empty.loading")}</td></tr>`;
    try {
        const q = ($("verify-query") && $("verify-query").value.trim()) || "";
        const method = ($("verify-method") && $("verify-method").value) || "";
        const status = ($("verify-status") && $("verify-status").value) || "";
        const params = new URLSearchParams();
        if (q) params.set("q", q);
        if (method) params.set("method", method);
        if (status) params.set("status", status);
        params.set("limit", "150");
        const data = await (await fetch(`/api/guilds/${currentGuildId}/verifications?` + params.toString())).json();
        const stats = data.stats || {};
        const pill = $("verify-stats-pill");
        if (pill) pill.innerText = `${stats.people || 0} personas · ${stats.events || 0} eventos · ${stats.today || 0} hoy`;
        const people = data.people || [];
        if (peopleBody) {
            peopleBody.innerHTML = people.length ? people.map(p => `<tr>
                <td>${verifyUserCell(p)}</td>
                <td>${VERIFY_METHOD[p.method] || p.method || "—"}</td>
                <td>${verifyRiskCell(p)}</td>
                <td>${verifyNetCell(p)}</td>
                <td class="mono">${(p.created_at || "").replace("T", " ").slice(0, 16)}</td>
            </tr>`).join("") : `<tr><td colspan="5" class="empty">${t("dash.empty.nobody_verified")}</td></tr>`;
        }
        const events = data.events || [];
        if (eventsBody) {
            eventsBody.innerHTML = events.length ? events.map(e => `<tr>
                <td class="mono">#${e.id}</td>
                <td>${verifyUserCell(e)}</td>
                <td>${VERIFY_METHOD[e.method] || e.method || "—"}</td>
                <td>${verifyStatusPill(e.status)}</td>
                <td>${verifyNetCell(e)}</td>
                <td class="mono">${(e.created_at || "").replace("T", " ").slice(0, 16)}</td>
            </tr>`).join("") : `<tr><td colspan="6" class="empty">${t("dash.empty.no_events")}</td></tr>`;
        }
    } catch (e) {
        console.error(e);
        if (peopleBody) peopleBody.innerHTML = `<tr><td colspan="5" class="empty">${t("dash.empty.list_fail")}</td></tr>`;
        if (eventsBody) eventsBody.innerHTML = `<tr><td colspan="6" class="empty">${t("dash.empty.history_fail")}</td></tr>`;
    }
}

function renderDossier(d, targetId, admin) {
    const box = $(targetId || "alts-dossier");
    if (!box) return;
    const fn = admin ? "adminLookupAlt" : "lookupAlt";
    const alts = (d.alts || []).map(a => `<li><a href="#" data-onclick="event.preventDefault();${fn}('${a.user_id}')">${a.user_id}</a> — <b>${a.score}%</b> · ${(a.reasons || []).map(r => ALT_REASON[r] || r).join(", ")}</li>`).join("") || "<li>Ninguna cuenta enlazada.</li>";
    const sights = (d.sightings || []).slice(0, 8).map(s => {
        const codes = [s.ip_code, s.net_code].filter(Boolean).join(" · ");
        const raw = admin && s.ip && !String(s.ip).startsWith("ip:") ? String(s.ip) : "";
        const net = (raw ? raw + (codes ? " · " + codes : "") : (codes || "—")).replace(/</g, "");
        return `<tr>
        <td>${(s.created_at || "").replace("T"," ").slice(0,16)}</td>
        <td>${htmlEscape(s.source || "")}</td>
        <td class="mono">${net}${s.country ? " · " + String(s.country).replace(/</g, "") : ""}</td>
        <td>${htmlEscape(s.ua_summary || "—")}</td>
        <td class="mono">${htmlEscape(s.timezone || "")} ${htmlEscape(s.lang || "")}</td>
    </tr>`;
    }).join("") || `<tr><td colspan="5" class="empty">${t("dash.empty.fingerprints")}</td></tr>`;
    box.innerHTML = `
        <p><b>Usuario</b> <span class="mono">${d.user_id}</span> · riesgo ${d.score || 0}%</p>
        <ul>${alts}</ul>
        <div style="overflow:auto">
            <table>
                <thead><tr><th>${t("dash.raw.when")}</th><th>${t("dash.verify.col.origin")}</th><th>${t("dash.verify.col.ip")}</th><th>${t("dash.verify.col.client")}</th><th>${t("dash.verify.col.locale")}</th></tr></thead>
                <tbody>${sights}</tbody>
            </table>
        </div>`;
}

async function loadModQueue() {
    const box = $("mod-queue");
    if (!box || !currentGuildId) return;
    try {
        const q = await (await fetch(`/api/guilds/${currentGuildId}/mod-queue`)).json();
        const ids = [
            ...(q.appeals || []).map(a => a.user_id),
            ...(q.tickets || []).map(a => a.user_id),
            ...(q.alts || []).map(a => a.user_id),
            ...(q.hijacks || []).map(a => a.user_id),
        ];
        await resolveUsers(ids);
        const block = (title, rows) => `<div><b>${title}</b><div class="sub">${rows || "Nada pendiente."}</div></div>`;
        const appeals = (q.appeals || []).map(a =>
            `#${a.infraction_id} ${userCell(a.user_id)} · ${esc(a.appeal_reason || "").slice(0, 80)}`
        ).join("<br>");
        const tickets = (q.tickets || []).map(t =>
            `#${t.id} ${userCell(t.user_id)}`
        ).join("<br>");
        const alts = (q.alts || []).map(a =>
            `#${a.id} ${userCell(a.user_id)} · ${esc(a.risk || "")}`
        ).join("<br>");
        const hij = (q.hijacks || []).map(a =>
            `${userCell(a.user_id)} · ${esc(a.kind || "")}`
        ).join("<br>");
        box.innerHTML = block("Apelaciones", appeals) + block("Tickets abiertos", tickets)
            + block("Multicuentas", alts) + block("Radar", hij);
    } catch (e) {
        box.innerHTML = `<span class="sub">No se pudo cargar la cola.</span>`;
    }
}

async function previewSanction() {
    const box = $("preview-box");
    if (!box || !currentGuildId) return;
    const action = ($("preview-action") && $("preview-action").value) || "warn";
    const reason = ($("preview-reason") && $("preview-reason").value) || "Motivo";
    try {
        const p = await (await fetch(`/api/guilds/${currentGuildId}/preview/sanction?action=${encodeURIComponent(action)}&reason=${encodeURIComponent(reason)}`)).json();
        box.innerHTML = `<b>${esc(p.title)}</b><p>${esc(p.body)}</p>
            <p class="sub">Servidor · miembros · antigüedad · ID <code>${esc(p.fields && p.fields.id)}</code>
            ${p.verified ? "<br>✓ Servidor verificado por Dabot" : ""}
            ${p.links_warning ? "<br>El motivo incluye enlaces." : ""}</p>`;
    } catch {
        box.innerHTML = "No se pudo generar la vista previa.";
    }
}

function _lines(id) {
    const el = $(id);
    if (!el) return [];
    return String(el.value || "").split(/\n+/).map(s => s.trim()).filter(Boolean);
}

function addLinkBlockRow(domain, action) {
    const wrap = $("links-block-rows");
    if (!wrap) return;
    const row = document.createElement("div");
    row.className = "row link-block-row";
    row.style.gap = "8px";
    row.innerHTML = `<input class="link-block-domain" placeholder="grabify.link" value="${esc(domain || "")}">
        <select class="link-block-action">
            <option value="delete">Borrar</option>
            <option value="warn">Warn</option>
            <option value="timeout">Timeout</option>
            <option value="ban">Ban</option>
        </select>
        <button type="button" class="btn btn-ghost btn-sm" data-onclick="this.parentElement.remove()">Quitar</button>`;
    wrap.appendChild(row);
    const sel = row.querySelector(".link-block-action");
    if (sel) sel.value = action || "delete";
}

function fillLinksConfig(links) {
    links = links || {};
    if ($("cfg-links-enabled")) $("cfg-links-enabled").checked = !!links.enabled;
    if ($("cfg-links-block-all")) $("cfg-links-block-all").checked = !!links.block_all;
    if ($("cfg-links-ignore-staff")) $("cfg-links-ignore-staff").checked = links.ignore_staff !== false;
    if ($("cfg-links-default")) $("cfg-links-default").value = links.default_action || "delete";
    if ($("cfg-links-timeout")) $("cfg-links-timeout").value = links.timeout_minutes || 10;
    if ($("cfg-links-allow")) $("cfg-links-allow").value = (links.whitelist || []).join("\n");
    const wrap = $("links-block-rows");
    if (wrap) {
        wrap.innerHTML = "";
        (links.blocked || []).forEach(b => {
            if (typeof b === "string") addLinkBlockRow(b, "delete");
            else addLinkBlockRow(b.domain, b.action || "delete");
        });
        if (!(links.blocked || []).length) addLinkBlockRow("", "delete");
    }
    const tr = links.tracking || {};
    if ($("cfg-links-track")) $("cfg-links-track").checked = !!tr.enabled;
    if ($("cfg-links-referral")) $("cfg-links-referral").checked = tr.allow_referral !== false;
    if ($("cfg-links-track-action")) $("cfg-links-track-action").value = tr.action || "delete";
    if ($("cfg-links-ref-domains")) $("cfg-links-ref-domains").value = (tr.referral_domains || []).join("\n");
    if ($("cfg-links-track-params")) $("cfg-links-track-params").value = (tr.params || []).join("\n");
    const prem = !!(guildsCache[currentGuildId] && guildsCache[currentGuildId].is_premium);
    if ($("links-premium-gate")) $("links-premium-gate").classList.toggle("hidden", prem);
    if ($("links-premium-box")) $("links-premium-box").classList.toggle("hidden", !prem);
}

function collectLinksConfig() {
    const blocked = [];
    document.querySelectorAll(".link-block-row").forEach(row => {
        const domain = (row.querySelector(".link-block-domain") || {}).value || "";
        const action = (row.querySelector(".link-block-action") || {}).value || "delete";
        if (domain.trim()) blocked.push({ domain: domain.trim(), action });
    });
    return {
        enabled: $("cfg-links-enabled") ? $("cfg-links-enabled").checked : false,
        block_all: $("cfg-links-block-all") ? $("cfg-links-block-all").checked : false,
        ignore_staff: $("cfg-links-ignore-staff") ? $("cfg-links-ignore-staff").checked : true,
        default_action: ($("cfg-links-default") && $("cfg-links-default").value) || "delete",
        timeout_minutes: parseInt($("cfg-links-timeout") && $("cfg-links-timeout").value) || 10,
        whitelist: _lines("cfg-links-allow"),
        blocked,
        tracking: {
            enabled: $("cfg-links-track") ? $("cfg-links-track").checked : false,
            allow_referral: $("cfg-links-referral") ? $("cfg-links-referral").checked : true,
            action: ($("cfg-links-track-action") && $("cfg-links-track-action").value) || "delete",
            referral_domains: _lines("cfg-links-ref-domains"),
            params: _lines("cfg-links-track-params")
        }
    };
}

async function loadServerRadarDomains(guildId) {
    guildId = guildId || currentGuildId;
    if (!guildId) return;
    try {
        const res = await fetch(`/api/guilds/${guildId}/radar/domains`);
        if (!res.ok) return;
        const data = await res.json();
        const stats = data.stats || {};
        if ($("radar-stat-global")) $("radar-stat-global").innerText = `${stats.global_blocked_count || 110}+ dominios`;
        if ($("radar-stat-safe")) $("radar-stat-safe").innerText = `${stats.safe_platforms_count || 45}+ plataformas`;
        if ($("radar-stat-server")) $("radar-stat-server").innerText = `${(data.domains || []).length} dominios`;

        const listWrap = $("radar-server-domains-list");
        if (listWrap) {
            if (!data.domains || !data.domains.length) {
                listWrap.innerHTML = '<span class="sub" style="font-size:0.8rem">No hay dominios sospechosos adicionales añadidos en este servidor.</span>';
                return;
            }
            listWrap.innerHTML = data.domains.map(d => `
                <div style="display:flex;align-items:center;justify-content:space-between;background:rgba(255,255,255,0.03);padding:6px 10px;border-radius:6px;border:1px solid rgba(255,255,255,0.06)">
                    <div>
                        <b style="color:var(--text);font-family:monospace;font-size:0.85rem">${htmlEscape(d.domain)}</b>
                        <span class="sub" style="font-size:0.75rem;margin-left:6px">${htmlEscape(d.added_by || 'Staff')}</span>
                    </div>
                    <button type="button" class="btn btn-ghost btn-sm" style="color:#ef4444" data-onclick="deleteServerRadarDomain(${jsArg(d.domain)})" title="Desbloquear">
                        <i class="fas fa-trash"></i>
                    </button>
                </div>
            `).join("");
        }
    } catch (e) {
        console.error("Error loading radar domains:", e);
    }
}

async function addServerRadarDomain() {
    const input = $("radar-new-domain-input");
    if (!input || !currentGuildId) return;
    const domain = input.value.trim().toLowerCase();
    if (!domain) return showToast("Escribe un dominio a bloquear.", "error");

    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/radar/domains`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ domain })
        });
        const data = await res.json();
        if (!res.ok) {
            return showToast(data.detail || "Error al añadir el dominio.", "error");
        }
        if (data.status === "info") {
            showToast(data.message, "info");
        } else {
            showToast(`Dominio ${data.domain} añadido a la lista negra de este servidor.`, "success");
        }
        input.value = "";
        loadServerRadarDomains(currentGuildId);
    } catch (e) {
        showToast("Error de conexión al añadir dominio.", "error");
    }
}

async function deleteServerRadarDomain(domain) {
    if (!domain || !currentGuildId) return;
    if (!confirm(`¿Desbloquear el dominio ${domain} para este servidor?`)) return;

    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/radar/domains/${encodeURIComponent(domain)}`, {
            method: "DELETE"
        });
        const data = await res.json();
        if (!res.ok) {
            return showToast(data.detail || "Error al retirar el dominio.", "error");
        }
        showToast(`Dominio ${data.domain} retirado de la lista negra de este servidor.`, "success");
        loadServerRadarDomains(currentGuildId);
    } catch (e) {
        showToast("Error de conexión al eliminar dominio.", "error");
    }
}

async function loadConfigRevisions() {
    const box = $("config-revisions");
    if (!box || !currentGuildId) return;
    try {
        const rows = await (await fetch(`/api/guilds/${currentGuildId}/config/revisions`)).json();
        if (!rows.length) { box.innerText = "Sin cambios registrados todavía."; return; }
        await resolveUsers(rows.map(r => r.user_id));
        box.innerHTML = rows.map(r =>
            `<div>${esc(r.created_at || "").slice(0, 19)} · ${userCell(r.user_id)} · <span class="mono">${esc(r.summary || "")}</span></div>`
        ).join("");
    } catch {
        box.innerText = "Sin historial.";
    }
}

function renderAntiNukeLogs(logs) {
    const box = $("antinuke-logs-container");
    if (!box) return;
    if (!logs || !logs.length) {
        box.innerHTML = '<div class="empty" style="padding:12px;background:rgba(0,0,0,0.2);border-radius:10px;">No hay activaciones registradas de Anti-Nuke en este servidor. ¡Todo en orden!</div>';
        return;
    }
    box.innerHTML = `
        <table class="glass" style="margin-top:8px;">
            <thead><tr><th>Fecha</th><th>Usuario</th><th>Acción detectada</th><th>Veces</th><th>Castigo aplicado</th></tr></thead>
            <tbody>
                ${logs.map(l => `
                    <tr>
                        <td style="font-size:12px;color:var(--muted);">${new Date(l.created_at).toLocaleString()}</td>
                        <td><b>${escapeHtml(l.user_name || String(l.user_id))}</b></td>
                        <td><span class="badge" style="background:rgba(244,63,94,0.18);color:#f43f5e;">${escapeHtml(l.action_type)}</span></td>
                        <td>${l.count}</td>
                        <td><span class="badge" style="background:rgba(34,197,94,0.18);color:#22c55e;">${escapeHtml(l.action_taken)}</span></td>
                    </tr>
                `).join('')}
            </tbody>
        </table>
    `;
}

// manual = pulsado en «Analizar servidor». Al abrir la pestaña se lanza sola y en silencio:
// antes salía un diálogo bloqueante («Ejecutando auditoría…») cada vez que se entraba.
async function runSecurityAudit(manual = false) {
    if (!currentGuildId) return;
    const scoreCircle = $("security-score-circle");
    const subtitle = $("security-audit-subtitle");
    const findingsBox = $("security-audit-findings");
    const autofixBtn = $("btn-security-autofix");
    if (scoreCircle) scoreCircle.textContent = "…";
    if (manual) toast("Ejecutando auditoría de seguridad del servidor...", "info");
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/security/audit`);
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            if (scoreCircle) scoreCircle.textContent = "—";
            if (subtitle) subtitle.textContent = err.detail || "No se pudo auditar el servidor.";
            if (manual) toast(err.detail || "Error al auditar", "error");
            return;
        }
        const d = await res.json();
        if (scoreCircle) {
            scoreCircle.textContent = `${d.score}`;
            const color = d.score >= 85 ? "#22c55e" : (d.score >= 65 ? "#f59e0b" : "#ef4444");
            scoreCircle.style.borderColor = color;
            scoreCircle.style.color = color;
            scoreCircle.style.background = `${color}20`;
        }
        if (subtitle) {
            subtitle.innerHTML = `Estado de Seguridad: <b>${d.level}</b> (${d.score}/100). ${d.findings_count} hallazgos detectados. ${d.is_premium ? '⭐ Modo Premium activo.' : '<span class="pill vip">Free Tier</span>'}`;
        }
        if (autofixBtn) {
            if (d.can_autofix && d.is_premium) {
                autofixBtn.classList.remove("hidden");
            } else {
                autofixBtn.classList.add("hidden");
            }
        }
        if (findingsBox) {
            findingsBox.classList.remove("hidden");
            if (!d.findings || !d.findings.length) {
                findingsBox.innerHTML = `<div class="empty" style="color:#22c55e;padding:12px;">✅ No se encontraron vulnerabilidades críticas en el servidor. ¡Excelente configuración!</div>`;
                return;
            }
            findingsBox.innerHTML = d.findings.map(f => {
                const badgeColor = f.severity === 'critical' ? '#ef4444' : (f.severity === 'high' ? '#f97316' : '#eab308');
                return `
                    <div class="panel glass" style="padding:12px 16px;border-left:3px solid ${badgeColor};background:rgba(255,255,255,0.02);border-radius:8px;">
                        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
                            <b style="color:#f8fafc;font-size:0.92rem;">${(f.title || '').replace(/</g, '&lt;')}</b>
                            <span class="badge" style="background:${badgeColor}25;color:${badgeColor};font-size:10px;text-transform:uppercase;font-weight:700;">${f.severity}</span>
                        </div>
                        <p style="margin:4px 0 6px;font-size:0.83rem;color:var(--muted);">${(f.description || '').replace(/</g, '&lt;')}</p>
                        <div style="font-size:0.8rem;color:#38bdf8;"><i class="fas fa-lightbulb"></i> <b>Recomendación:</b> ${(f.remediation || '').replace(/</g, '&lt;')}</div>
                    </div>
                `;
            }).join("");
            if (!d.is_premium && d.message) {
                findingsBox.innerHTML += `
                    <div class="panel glass" style="padding:12px 16px;border:1px dashed #f59e0b;background:rgba(245,158,11,0.05);border-radius:8px;text-align:center;">
                        <span style="color:#facc15;font-weight:600;font-size:0.85rem;"><i class="fas fa-crown"></i> ${(d.message || '').replace(/</g, '&lt;')}</span>
                    </div>
                `;
            }
        }
    } catch (e) {
        if (scoreCircle) scoreCircle.textContent = "—";
        if (manual) toast("Error al ejecutar auditoría", "error");
    }
}

async function triggerSecurityAutoFix() {
    if (!currentGuildId) return;
    const confirm = await Swal.fire({
        title: "¿Ejecutar Auto-Fix de Seguridad?",
        text: "Se revocarán permisos peligrosos del rol @everyone (administrador, menciones globales y gestión de canales) de forma automática y segura.",
        icon: "warning",
        showCancelButton: true,
        confirmButtonText: "Sí, auto-corregir",
        cancelButtonText: "Cancelar",
        background: "var(--panel-bg, #141821)",
        color: "#fff",
        confirmButtonColor: "#22c55e"
    });
    if (!confirm.isConfirmed) return;
    try {
        toast("Aplicando correcciones automáticas de seguridad...", "info");
        const res = await fetch(`/api/guilds/${currentGuildId}/security/autofix`, { method: "POST" });
        const d = await res.json();
        if (res.ok) {
            toast(d.message || "Correcciones aplicadas con éxito", "ok");
            runSecurityAudit();
        } else {
            toast(d.detail || "Error al auto-corregir", "error");
        }
    } catch (e) {
        toast("Error de conexión", "error");
    }
}
