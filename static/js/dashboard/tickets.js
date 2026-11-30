// Tickets: diseñador de paneles, listado, conversación, valoraciones, búsqueda y exportación.
// Parte de la dashboard (static/js/dashboard/*.js). Los ficheros se cargan en orden
// (core → moderation → tickets → discord → admin → music → economy) y comparten el ámbito global de la página.

let ticketDesignerReady = false;

function emptyTicketType() {
    return { label: "", emoji: "📩", description: "", category: "Tickets", image: "", price: "", details: "" };
}

function fillTicketDesigner(tickets) {
    const t = tickets || {};
    const panel = t.panel || {};
    if ($("tp-title")) $("tp-title").value = panel.title || "";
    if ($("tp-desc")) $("tp-desc").value = panel.description || "";
    if ($("tp-image")) $("tp-image").value = panel.image || "";
    if ($("tp-thumb")) $("tp-thumb").value = panel.thumbnail || "";
    // Sin «footer» guardado el bot pone su pie por defecto; se enseña para que se vea
    // (y se pueda borrar). Un pie guardado vacío significa «sin pie».
    if ($("tp-footer")) $("tp-footer").value = (panel.footer === undefined || panel.footer === null) ? "Dabot · dabot.davito.es" : panel.footer;
    if ($("tp-log-link")) $("tp-log-link").checked = !!panel.show_log_link;
    if ($("tp-color")) {
        let col = panel.color;
        if (typeof col === "number") col = "#" + col.toString(16).padStart(6, "0");
        if (!col || typeof col !== "string" || !col.startsWith("#")) col = "#00ff88";
        $("tp-color").value = col;
    }
    const closePerm = t.close_permission || (serverConfigData.tickets && serverConfigData.tickets.close_permission) || "everyone";
    if ($("tp-close-perm")) $("tp-close-perm").value = closePerm;
    if ($("cfg-ticket-close-perm")) $("cfg-ticket-close-perm").value = closePerm;
    if ($("cfg-ticket-close-perm") && !$("cfg-ticket-close-perm")._synced) {
        $("cfg-ticket-close-perm")._synced = true;
        $("cfg-ticket-close-perm").addEventListener("change", (e) => {
            if ($("tp-close-perm")) $("tp-close-perm").value = e.target.value;
        });
    }
    if ($("tp-close-perm") && !$("tp-close-perm")._synced) {
        $("tp-close-perm")._synced = true;
        $("tp-close-perm").addEventListener("change", (e) => {
            if ($("cfg-ticket-close-perm")) $("cfg-ticket-close-perm").value = e.target.value;
        });
    }
    const tdm = !!(t.send_transcript_dm || (serverConfigData.tickets && serverConfigData.tickets.send_transcript_dm));
    if ($("tp-transcript-dm")) $("tp-transcript-dm").checked = tdm;
    if ($("cfg-ticket-transcript-dm")) $("cfg-ticket-transcript-dm").checked = tdm;
    if ($("cfg-ticket-transcript-dm") && !$("cfg-ticket-transcript-dm")._synced) {
        $("cfg-ticket-transcript-dm")._synced = true;
        $("cfg-ticket-transcript-dm").addEventListener("change", (e) => {
            if ($("tp-transcript-dm")) $("tp-transcript-dm").checked = e.target.checked;
        });
    }
    if ($("tp-transcript-dm") && !$("tp-transcript-dm")._synced) {
        $("tp-transcript-dm")._synced = true;
        $("tp-transcript-dm").addEventListener("change", (e) => {
            if ($("cfg-ticket-transcript-dm")) $("cfg-ticket-transcript-dm").checked = e.target.checked;
        });
    }
    const cats = (t.categories && t.categories.length) ? t.categories : [emptyTicketType()];
    renderTicketTypeCards(cats);
    ticketDesignerReady = true;
    const designer = $("ticket-designer");
    if (designer && !designer._previewBound) {
        designer._previewBound = true;
        designer.addEventListener("input", scheduleTicketPreview);
        designer.addEventListener("change", scheduleTicketPreview);
    }
    renderTicketPreview();
}

let ticketPreviewTimer = null;

function scheduleTicketPreview() {
    clearTimeout(ticketPreviewTimer);
    ticketPreviewTimer = setTimeout(renderTicketPreview, 120);
}

// Formato mínimo de Discord para la vista previa: **negrita**, *cursiva*, `código` y enlaces.
function discordInline(text) {
    return htmlEscape(text || "")
        .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
        .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>")
        .replace(/`([^`\n]+)`/g, "<code>$1</code>")
        .replace(/(https:\/\/[^\s<]+)/g, '<span class="dc-link">$1</span>');
}

// Mismo texto que arma cogs/tickets.py:ticket_panel_payloads para el embed principal.
function renderTicketPreview() {
    const box = $("ticket-preview");
    if (!box) return;
    const { panel, categories } = collectTicketDesigner();
    const lines = categories.slice(0, 20).map(c => `${c.emoji || "📩"} **${c.label}** — ${c.description || c.price || c.label}`);
    if (categories.length > 20) lines.push(`… y ${categories.length - 20} más en el menú`);
    const parts = [panel.description || "Elige una opción en el **desplegable**. También puedes abrir ticket sin verificar."];
    if (lines.length) parts.push(lines.join("\n"));
    if (panel.show_log_link) parts.push("Registro: https://dabot.davito.es/ → Tickets");
    const img = (panel.image || "").startsWith("https://") ? panel.image : "";
    const thumb = (panel.thumbnail || "").startsWith("https://") ? panel.thumbnail : "";
    const cards = categories.filter(c => c.image || c.price || c.details).length;
    box.innerHTML = `
        <div class="dc-embed" style="--embed:${/^#[0-9a-f]{6}$/i.test(panel.color) ? panel.color : "#00ff88"}">
            <div class="dc-main">
                <div class="dc-title">${htmlEscape(panel.title)}</div>
                <div class="dc-desc">${discordInline(parts.join("\n\n"))}</div>
            </div>
            ${thumb ? `<img class="dc-thumb" src="${safeUrl(thumb, "")}" alt="">` : ""}
            ${img ? `<img class="dc-image" src="${safeUrl(img, "")}" alt="">` : ""}
            ${panel.footer ? `<div class="dc-footer">${htmlEscape(panel.footer)}</div>` : ""}
        </div>
        ${cards ? `<p class="sub" style="margin:6px 0 0">+ ${cards} ficha${cards === 1 ? "" : "s"} de producto debajo</p>` : ""}
        <div class="dc-select" style="margin-top:8px"><span>Elige una opción…</span><i class="fas fa-chevron-down"></i></div>`;
}

function renderTicketTypeCards(cats) {
    const box = $("ticket-type-cards");
    if (!box) return;
    box.innerHTML = "";
    (cats || []).forEach((c, i) => {
        const card = document.createElement("div");
        card.className = "ticket-type-card stack";
        card.dataset.idx = String(i);
        const img = (c.image || "").replace(/"/g, "");
        card.innerHTML = `
            <div class="toolbar" style="margin:0">
                <b>${t("dash.option_n", {n: i + 1})}</b>
                <button type="button" class="btn btn-ghost btn-sm" data-onclick="removeTicketType(${i})">${t("dash.remove")}</button>
            </div>
            <div class="row">
                <div class="field"><label>${t("dash.ticket.name")}</label><input class="tt-label" value="${esc(c.label || "")}" placeholder="Netflix 4K"></div>
                <div class="field"><label>${t("dash.ticket.emoji")}</label><input class="tt-emoji" value="${esc(c.emoji || "📩")}"></div>
            </div>
            <div class="row">
                <div class="field"><label>${t("dash.ticket.desc_label")}</label><input class="tt-desc" value="${esc(c.description || "")}" placeholder="1 mes · 7,99€"></div>
                <div class="field"><label>${t("dash.ticket.price")}</label><input class="tt-price" value="${esc(c.price || "")}" placeholder="7,99€"></div>
            </div>
            <div class="field"><label>${t("dash.ticket.folder")}</label><input class="tt-folder" value="${esc(c.category || "")}" placeholder="Tickets · Pedidos"></div>
            <div class="field"><label>${t("dash.ticket.detail_label")}</label><textarea class="tt-details" rows="2" placeholder="Qué incluye, cómo se entrega…">${esc(c.details || "")}</textarea></div>
            <div class="row">
                <div class="field"><label>${t("dash.ticket.image")}</label><input class="tt-image" value="${esc(c.image || "")}" placeholder="https://…" data-oninput="previewTicketImage(this)"></div>
                <div>${img ? `<img class="preview" src="${safeUrl(img, "")}" alt="">` : ""}</div>
            </div>`;
        box.appendChild(card);
    });
}

function previewTicketImage(input) {
    const wrap = input.parentElement.nextElementSibling;
    if (!wrap) return;
    const url = (input.value || "").trim();
    wrap.innerHTML = url.startsWith("https://") ? `<img class="preview" src="${url.replace(/"/g, "")}" alt="">` : "";
}

function collectTicketDesigner() {
    const panel = {
        title: ($("tp-title") && $("tp-title").value.trim()) || "🎫 Tickets",
        description: ($("tp-desc") && $("tp-desc").value.trim()) || "",
        color: ($("tp-color") && $("tp-color").value) || "#00ff88",
        image: ($("tp-image") && $("tp-image").value.trim()) || "",
        thumbnail: ($("tp-thumb") && $("tp-thumb").value.trim()) || "",
        // Vacío = sin pie (el bot ya no lo rellena con el suyo si se guarda vacío).
        footer: ($("tp-footer") && $("tp-footer").value.trim()) || "",
        show_log_link: !!($("tp-log-link") && $("tp-log-link").checked)
    };
    const categories = [];
    document.querySelectorAll("#ticket-type-cards .ticket-type-card").forEach(card => {
        const label = (card.querySelector(".tt-label") && card.querySelector(".tt-label").value.trim()) || "";
        if (!label) return;
        const item = {
            label,
            emoji: (card.querySelector(".tt-emoji") && card.querySelector(".tt-emoji").value.trim()) || "📩",
            description: (card.querySelector(".tt-desc") && card.querySelector(".tt-desc").value.trim()) || label,
            category: (card.querySelector(".tt-folder") && card.querySelector(".tt-folder").value.trim()) || (`Tickets · ${label}`),
            price: (card.querySelector(".tt-price") && card.querySelector(".tt-price").value.trim()) || "",
            details: (card.querySelector(".tt-details") && card.querySelector(".tt-details").value.trim()) || "",
            image: (card.querySelector(".tt-image") && card.querySelector(".tt-image").value.trim()) || ""
        };
        categories.push(item);
    });
    return { panel, categories };
}

function addTicketType() {
    const { panel, categories } = collectTicketDesigner();
    categories.push(emptyTicketType());
    fillTicketDesigner({ panel, categories });
}

function removeTicketType(i) {
    const { panel, categories } = collectTicketDesigner();
    categories.splice(i, 1);
    fillTicketDesigner({ panel, categories: categories.length ? categories : [emptyTicketType()] });
}

async function ensureTicketDesigner() {
    if (ticketDesignerReady && $("ticket-type-cards") && $("ticket-type-cards").children.length) return;
    if (!currentGuildId) return;
    try {
        const cfg = await (await fetch(`/api/guilds/${currentGuildId}/config`)).json();
        fillTicketDesigner((cfg && cfg.tickets) || {});
    } catch (e) {
        fillTicketDesigner({});
    }
}

async function publishTicketDesigner() {
    if (!currentGuildId) return;
    const channel_id = $("tp-publish-channel") && $("tp-publish-channel").value;
    if (!channel_id) return toast("Elige un canal para el panel", "warning");
    const designed = collectTicketDesigner();
    if (!designed.categories.length) return toast("Añade al menos una opción", "warning");
    try {
        const closePerm = ($("tp-close-perm") && $("tp-close-perm").value)
            || ($("cfg-ticket-close-perm") && $("cfg-ticket-close-perm").value)
            || (serverConfigData.tickets && serverConfigData.tickets.close_permission)
            || "everyone";
        const tdmVal = ($("tp-transcript-dm") && $("tp-transcript-dm").checked)
            || ($("cfg-ticket-transcript-dm") && $("cfg-ticket-transcript-dm").checked)
            || false;
        serverConfigData.tickets = {
            ...(serverConfigData.tickets || {}),
            close_permission: closePerm,
            send_transcript_dm: tdmVal,
            panel: designed.panel,
            categories: designed.categories
        };
        const resSave = await fetch(`/api/guilds/${currentGuildId}/config`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(serverConfigData)
        });
        if (!resSave.ok) throw new Error("save");
        const res = await fetch(`/api/guilds/${currentGuildId}/actions/ticket-panel`, {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ channel_id })
        });
        toast(res.ok ? "Panel publicado en Discord" : "Guardado, pero no se pudo publicar (permisos / canal)", res.ok ? "success" : "error");
    } catch (e) {
        toast("No se pudo guardar o publicar", "error");
    }
}

async function sendTicketPanel() {
    const channel_id = document.getElementById("action-ticket-channel").value;
    if (!channel_id) return toast("Elige un canal", "warning");
    const res = await fetch(`/api/guilds/${currentGuildId}/actions/ticket-panel`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ channel_id })
    });
    toast(res.ok ? t("dash.toast.ticket_published") : t("dash.toast.publish_failed"), res.ok ? "success" : "error");
}

async function sendVerifyPanel() {
    const channel_id = document.getElementById("action-verify-channel").value;
    if (!channel_id) return toast("Elige un canal", "warning");
    const res = await fetch(`/api/guilds/${currentGuildId}/actions/verification-panel`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ channel_id })
    });
    toast(res.ok ? t("toast.verify.ok") : t("toast.verify.err"), res.ok ? "success" : "error");
}

async function loadTickets() {
    if (!currentGuildId) return;
    const body = $("tickets-table-body");
    const status = ($("tickets-filter") && $("tickets-filter").value) || "";
    if (body) body.innerHTML = `<tr><td colspan="5" class="empty">${t("dash.empty.loading")}</td></tr>`;
    try {
        const q = status ? `?status=${encodeURIComponent(status)}` : "";
        const data = await (await fetch(`/api/guilds/${currentGuildId}/tickets${q}`)).json();
        const rows = data.tickets || [];
        if (!body) return;
        body.innerHTML = rows.length ? rows.map(t => `<tr>
            <td class="mono">#${t.id}</td>
            <td>${(t.opener_name || t.opener_id || "").replace(/</g,"")}</td>
            <td><span class="pill ${t.status === 'closed' ? 'st-fail' : 'st-ok'}">${t.status}</span></td>
            <td class="mono">${(t.created_at || "").replace("T"," ").slice(0,16)}</td>
            <td style="display:flex;gap:6px">
                <button class="btn btn-ghost btn-sm" data-onclick="openTicket(${t.id})">Ver</button>
                ${t.status === 'closed' ? `<a href="/tickets/${t.id}/transcript" target="_blank" class="btn btn-ghost btn-sm" title="Ver transcripción HTML autónoma"><i class="fas fa-file-lines"></i> HTML</a>` : ''}
            </td>
        </tr>`).join("") : `<tr><td colspan="5" class="empty">Sin tickets. Publica el panel en Resumen.</td></tr>`;
    } catch (e) {
        if (body) body.innerHTML = `<tr><td colspan="5" class="empty">${t("dash.empty.tickets_fail")}</td></tr>`;
    }
    loadTicketRatings();
}

async function syncRetroactiveTickets(e) {
    if (!currentGuildId) return;
    if (!confirm("¿Deseas aplicar el efecto retroactivo a los tickets antiguos? Se generarán los archivos HTML con fotos y vídeos en Base64 y se subirán al canal de registros de Discord.")) return;
    const btn = e && e.currentTarget;
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = `<i class="fas fa-spinner fa-spin"></i> Procesando...`;
    }
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/tickets/retroactive`, {
            method: "POST",
            headers: { "Content-Type": "application/json" }
        });
        const data = await res.json();
        if (res.ok && data.ok) {
            alert(`✅ ${data.message || `Se procesaron ${data.processed || 0} tickets retroactivamente.`}`);
            loadTickets();
        } else {
            alert(`❌ ${data.detail || data.message || "Error al procesar tickets retroactivos."}`);
        }
    } catch(err) {
        alert("❌ Error de conexión al aplicar el efecto retroactivo.");
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = `<i class="fas fa-bolt" style="color:var(--green)"></i> Efecto retroactivo`;
        }
    }
}

async function loadTicketRatings() {
    if (!currentGuildId) return;
    const avgEl = $("csat-avg-score");
    const countEl = $("csat-total-reviews");
    const staffBody = $("csat-staff-body");
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/ticket_ratings`);
        if (!res.ok) return;
        const data = await res.json();
        if (avgEl) avgEl.textContent = (data.average_csat || 0) > 0 ? `⭐ ${data.average_csat} / 5.0` : `— / 5.0`;
        if (countEl) countEl.textContent = `${data.total_reviews || 0} valoraciones`;
        if (staffBody && data.leaderboard) {
            staffBody.innerHTML = data.leaderboard.length ? data.leaderboard.map((s, idx) => `
                <tr>
                    <td><strong>#${idx + 1}</strong> ${(s.staff_name || "Equipo").replace(/</g,"")}</td>
                    <td><span class="pill" style="color:var(--gold,#f59e0b);">⭐ ${s.avg_rating}</span></td>
                    <td>${s.total_reviews} tickets</td>
                </tr>
            `).join("") : `<tr><td colspan="3" class="empty">Aún no hay valoraciones de staff registradas.</td></tr>`;
        }
    } catch(e) {}
}

async function openTicket(id, silent = false) {
    const box = $("ticket-thread");
    if (!box) return;
    box.dataset.ticketId = id;
    if (!silent) {
        box.classList.remove("hidden");
        box.innerHTML = `<p class="sub">${t("dash.empty.loading")}</p>`;
    }
    try {
        const data = await (await fetch(`/api/guilds/${currentGuildId}/tickets/${id}`)).json();
        const t = data.ticket || {};
        const msgs = data.messages || [];
        const escape = (s) => String(s || "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
        const lines = msgs.map(m => {
            const atts = (m.attachments || []).map(a => {
                const url = a.url || "";
                const name = escape(a.filename || "archivo");
                const isImg = /\.(png|jpe?g|gif|webp)(\?|$)/i.test(url) || (a.content_type || "").startsWith("image/");
                if (isImg) return `<a href="${safeUrl(url)}" target="_blank" rel="noopener"><img src="${safeUrl(url, "")}" alt="${name}" style="max-width:220px;border-radius:10px;display:block;margin-top:6px"></a>`;
                return `<a href="${safeUrl(url)}" target="_blank" rel="noopener">${name}</a>`;
            }).join(" ");
            const body = m.deleted ? `<s>${escape(m.content)}</s>` : escape(m.content);
            const edit = m.edited && m.previous_content
                ? `<p class="sub">Antes: <s>${escape(m.previous_content)}</s></p>` : (m.edited ? `<p class="sub">editado</p>` : "");
            return `<div class="switch-row" style="align-items:flex-start">
                <div><b>${escape(m.username || m.user_id)}</b> <span class="mono">${escape(m.user_id || "")}</span>
                <p style="white-space:pre-wrap;margin-top:4px">${body}</p>${edit}${atts}</div>
                <span class="mono">${(m.created_at || "").replace("T"," ").slice(0,16)}</span>
            </div>`;
        }).join("") || `<p class="empty">${t("dash.empty.messages")}</p>`;
        const webLink = `${location.origin}/dashboard?guild=${currentGuildId}&ticket=${t.id}`;
        const transcriptUrl = `/tickets/${t.id}/transcript`;

        // Action footer
        let actionFooter = "";
        if (t.status !== "closed") {
            const currentVal = $("ticket-reply-text") ? $("ticket-reply-text").value : "";
            actionFooter = `
                <div class="panel glass stack" style="margin-top:16px;background:var(--bg);border-color:var(--line-2)">
                    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px">
                        <h4 style="margin:0;color:var(--text-bright)"><i class="fas fa-reply" style="color:var(--green)"></i> Responder en directo a Discord</h4>
                        <span class="live-sync-badge" style="font-size:10px"><span class="pulse-ring"></span> Sincronizado</span>
                    </div>
                    <textarea id="ticket-reply-text" rows="3" placeholder="Escribe tu respuesta para enviarla directamente al canal de Discord..." style="width:100%;resize:vertical">${escape(currentVal)}</textarea>
                    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px">
                        <span class="sub" style="margin:0;font-size:12px"><i class="fab fa-discord" style="color:var(--discord)"></i> El mensaje aparecerá al instante en Discord con tu autoría.</span>
                        <div style="display:flex;gap:8px">
                            <button class="btn btn-danger btn-sm" data-onclick="closeCurrentTicket(${t.id})"><i class="fas fa-lock"></i> Cerrar Ticket</button>
                            <button class="btn btn-primary btn-sm" data-onclick="sendTicketReply(${t.id})"><i class="fas fa-paper-plane"></i> Enviar a Discord</button>
                        </div>
                    </div>
                </div>
            `;
        } else {
            actionFooter = `
                <div class="panel glass" style="margin-top:16px;background:rgba(236,72,153,0.08);border:1px solid rgba(236,72,153,0.3);text-align:center;padding:14px">
                    <span style="color:#ec4899;font-weight:700"><i class="fas fa-lock"></i> Este ticket está cerrado · Finalizado por ${escape(t.closed_name || 'Staff')}</span>
                </div>
            `;
        }

        if (silent && document.activeElement && document.activeElement.id === "ticket-reply-text") {
            return;
        }

        box.innerHTML = `
            <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;margin-bottom:12px">
                <div>
                    <h3 style="margin:0">Ticket #${t.id} · ${escape(t.category || "")} · <span class="pill ${t.status === 'closed' ? 'st-fail' : 'st-ok'}">${t.status}</span></h3>
                    <p class="sub" style="margin:4px 0 0">${escape(t.opener_name || "")} · abierto ${(t.created_at || "").replace("T"," ").slice(0,16)} · <a href="${webLink}">enlace directo</a></p>
                </div>
                <a href="${transcriptUrl}" target="_blank" class="btn btn-ghost btn-sm"><i class="fas fa-file-lines"></i> Transcript Completo</a>
            </div>
            ${lines}
            ${actionFooter}
        `;
    } catch (e) {
        if (!silent && box) box.innerHTML = `<p class="empty">${t("dash.empty.open_fail")}</p>`;
    }
}

async function sendTicketReply(ticketId) {
    const area = document.getElementById("ticket-reply-text");
    if (!area) return;
    const msg = area.value.trim();
    if (!msg) return toast("Escribe un mensaje antes de enviar", "warning");
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/tickets/${ticketId}/reply`, {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({ content: msg })
        });
        const d = await res.json();
        if (!res.ok) throw new Error(d.detail || "Error al enviar");
        toast("Respuesta sincronizada con Discord", "success");
        area.value = "";
        await openTicket(ticketId, false);
    } catch (e) {
        toast(e.message || "Error al enviar", "error");
    }
}

async function closeCurrentTicket(ticketId) {
    if (!confirm(`¿Confirmas que deseas CERRAR este ticket (#${ticketId})?\nSe enviará el aviso a Discord y se registrará el cierre en la base de datos.`)) return;
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/tickets/${ticketId}/close`, {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({})
        });
        const d = await res.json();
        if (!res.ok) throw new Error(d.detail || "Error al cerrar");
        toast("Ticket cerrado con éxito", "success");
        await openTicket(ticketId, false);
        loadTickets();
    } catch (e) {
        toast(e.message || "Error al cerrar ticket", "error");
    }
}

// ══════════════════════════════════════════════════════════════════════
//  Búsqueda avanzada de mensajes de tickets y exportación GDPR
// ══════════════════════════════════════════════════════════════════════

async function searchTicketMessages() {
    const queryInput = $("ticket-search-query");
    const container = $("ticket-search-results");
    const clearBtn = $("ticket-search-clear");
    if (!queryInput || !container || !currentGuildId) return;
    const q = queryInput.value.trim();
    if (!q) {
        toast("Escribe una palabra clave para buscar en tickets", "warn");
        return;
    }
    container.classList.remove("hidden");
    if (clearBtn) clearBtn.style.display = "inline-flex";
    container.innerHTML = `<div class="empty"><i class="fas fa-spinner fa-spin"></i> Buscando mensajes con "${escapeHtml(q)}"...</div>`;

    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/tickets/search?q=${encodeURIComponent(q)}`);
        if (!res.ok) throw new Error("Error en la búsqueda");
        const data = await res.json();
        const results = data.results || [];

        if (!results.length) {
            container.innerHTML = `<div class="empty">No se encontraron mensajes en tickets que contengan "<b>${escapeHtml(q)}</b>".</div>`;
            return;
        }

        container.innerHTML = `
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
                <h4 style="margin:0"><i class="fas fa-search" style="color:var(--primary)"></i> Resultados (${results.length}): "<b>${escapeHtml(q)}</b>"</h4>
                <button class="btn btn-ghost btn-sm" data-onclick="clearTicketSearch()"><i class="fas fa-times"></i> Cerrar</button>
            </div>
            <div style="max-height:360px;overflow-y:auto;display:flex;flex-direction:column;gap:8px;">
                ${results.map(r => `
                    <div class="panel glass" style="padding:10px 14px;border-left:3px solid var(--primary);display:flex;flex-direction:column;gap:4px;">
                        <div style="display:flex;justify-content:space-between;align-items:center;font-size:0.85rem;">
                            <span><b>Ticket #${r.ticket_id}</b> · ${r.opener_name ? 'Apertura: ' + escapeHtml(r.opener_name) : ''} · <span class="pill">${escapeHtml(r.ticket_status)}</span></span>
                            <span class="sub">${r.message_created_at ? new Date(r.message_created_at).toLocaleString() : ''}</span>
                        </div>
                        <div style="margin:4px 0;font-size:0.95rem;">
                            <b>${escapeHtml(r.username || 'Usuario')}:</b> ${escapeHtml(r.content || '')}
                        </div>
                        <div style="display:flex;gap:8px;align-items:center;margin-top:2px;">
                            <a href="${r.transcript_url}" target="_blank" class="btn btn-ghost btn-sm" style="font-size:0.8rem;padding:2px 8px;">
                                <i class="fas fa-external-link-alt"></i> Ver transcripción completa
                            </a>
                        </div>
                    </div>
                `).join('')}
            </div>
        `;
    } catch (e) {
        container.innerHTML = `<div class="empty">Error al realizar la búsqueda: ${escapeHtml(e.message)}</div>`;
    }
}

function clearTicketSearch() {
    const queryInput = $("ticket-search-query");
    const container = $("ticket-search-results");
    const clearBtn = $("ticket-search-clear");
    if (queryInput) queryInput.value = "";
    if (container) {
        container.innerHTML = "";
        container.classList.add("hidden");
    }
    if (clearBtn) clearBtn.style.display = "none";
}

function exportData(type, format) {
    if (!currentGuildId) {
        toast("Selecciona un servidor primero", "warn");
        return;
    }
    const endpoint = type === 'tickets' 
        ? `/api/guilds/${currentGuildId}/export/tickets?format=${format}`
        : `/api/guilds/${currentGuildId}/export/sanctions?format=${format}`;
    window.open(endpoint, '_blank');
}
