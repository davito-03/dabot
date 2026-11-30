// Economía del servidor: secciones, ajustes de saldo, mercado, bandas, propiedades, préstamos, casino, tienda y lotería.
// Parte de la dashboard (static/js/dashboard/*.js). Los ficheros se cargan en orden
// (core → moderation → tickets → discord → admin → music → economy) y comparten el ámbito global de la página.

// ==========================================
// LANGOSTA 🦞 ECONOMY SYSTEM DASHBOARD SUITE
// ==========================================

let currentEcoSection = "top";

function switchEcoSection(sectionName) {
    currentEcoSection = sectionName;
    document.querySelectorAll("#eco-sub-nav button").forEach(btn => btn.classList.remove("active"));
    const activeBtn = $(`eco-btn-${sectionName}`);
    if (activeBtn) activeBtn.classList.add("active");

    document.querySelectorAll(".eco-sub-section").forEach(sec => sec.classList.add("hidden"));
    const activeSec = $(`eco-section-${sectionName}`);
    if (activeSec) activeSec.classList.remove("hidden");

    refreshCurrentEcoSection();
}

function refreshCurrentEcoSection() {
    if (!currentGuildId) return;
    switch (currentEcoSection) {
        case "top":
            loadEconomyTab(currentGuildId);
            break;
        case "ledger":
            loadEconomyLedger();
            break;
        case "market":
            loadEconomyMarket();
            break;
        case "gangs":
            loadEconomyGangs();
            break;
        case "props":
            loadEconomyProperties();
            break;
        case "loans":
            loadEconomyLoans();
            break;
        case "trading":
            loadEconomyTrading();
            break;
        case "casino":
            loadEconomyCasino();
            break;
        case "pets":
            loadEconomyPetsAndMissions();
            break;
        case "lottery":
            loadLotteryInfo();
            break;
        default:
            loadEconomyTab(currentGuildId);
    }
}

async function loadEconomyTab(guildId) {
    if (!guildId) return;
    try {
        const res = await fetch(`/api/guilds/${guildId}/economy`);
        if (!res.ok) throw new Error("Error fetching economy");
        const data = await res.json();
        
        // Update currency badge
        const sym = data.currency_symbol || "🦞";
        const badge = $("economy-currency-badge");
        if (badge) badge.innerText = `${sym} ${data.currency_name || ""}`.trim();

        // Calculate circulation and render ranking
        const ranking = data.ranking || [];
        const totalCirculation = ranking.reduce((acc, u) => acc + (Number(u.total) || 0), 0);
        const circEl = $("eco-total-circulation");
        if (circEl) circEl.innerText = `En circulación top: ${totalCirculation.toLocaleString()} ${sym}`;

        await resolveUsers(ranking.map(u => u.user_id));
        const body = $("economy-table-body");
        if (body) {
            body.innerHTML = "";
            if (!ranking.length) {
                body.innerHTML = `<tr><td colspan="5" class="empty">${t("dash.empty.economy")}</td></tr>`;
            } else {
                ranking.forEach((u, i) => {
                    const cash = u.wallet !== undefined ? u.wallet : (u.balance !== undefined ? u.balance : 0);
                    body.insertAdjacentHTML("beforeend", `<tr>
                        <td>#${i + 1}</td>
                        <td>${userCell(u.user_id)}</td>
                        <td>${Number(cash).toLocaleString()} ${sym}</td>
                        <td>${Number(u.bank || 0).toLocaleString()} ${sym}</td>
                        <td><b>${Number(u.total || 0).toLocaleString()} ${sym}</b></td>
                    </tr>`);
                });
            }
        }

        // Shop items
        await loadGuildShop();

        // Staff adjust panel visibility
        const isStaff = permissionsConfig.is_admin || permissionsConfig.permissions.includes("manage_config") || permissionsConfig.permissions.includes("manage_economy");
        const adjustPanel = $("economy-staff-adjust-panel");
        if (adjustPanel) {
            adjustPanel.classList.toggle("hidden", !isStaff);
        }
    } catch (e) {
        console.error("loadEconomyTab error:", e);
    }
}

async function submitStaffBalanceAdjust() {
    if (!currentGuildId) return;
    const userId = $("eco-adjust-user-id")?.value?.trim();
    if (!userId) {
        return toast("Introduce la ID de Discord del usuario", "warning");
    }
    const cashDelta = parseInt($("eco-adjust-cash")?.value, 10) || 0;
    const bankDelta = parseInt($("eco-adjust-bank")?.value, 10) || 0;
    const reason = $("eco-adjust-reason")?.value?.trim() || "Ajuste administrativo web";

    if (cashDelta === 0 && bankDelta === 0) {
        return toast("Indica una variación de cartera o banco distinta de cero", "warning");
    }

    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/economy/users/${encodeURIComponent(userId)}/balance`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ cash_delta: cashDelta, bank_delta: bankDelta, reason })
        });
        const data = await res.json();
        if (!res.ok) {
            throw new Error(data.detail || "Error al aplicar ajuste");
        }
        toast("Ajuste registrado en el Libro Mayor con éxito", "success");
        if ($("eco-adjust-cash")) $("eco-adjust-cash").value = "0";
        if ($("eco-adjust-bank")) $("eco-adjust-bank").value = "0";
        if ($("eco-adjust-reason")) $("eco-adjust-reason").value = "";
        await loadEconomyTab(currentGuildId);
    } catch (e) {
        console.error("submitStaffBalanceAdjust error:", e);
        toast(e.message || "Error al aplicar ajuste", "error");
    }
}

async function loadEconomyLedger() {
    if (!currentGuildId) return;
    const body = $("economy-ledger-body");
    if (!body) return;
    try {
        body.innerHTML = `<tr><td colspan="7" class="loading">Cargando libro mayor...</td></tr>`;
        const res = await fetch(`/api/guilds/${currentGuildId}/economy/ledger`);
        if (!res.ok) throw new Error("Error fetching ledger");
        const data = await res.json();
        const txs = data.ledger || [];
        if (!txs.length) {
            body.innerHTML = `<tr><td colspan="7" class="empty">No hay transacciones registradas en el libro mayor</td></tr>`;
            return;
        }
        await resolveUsers(txs.map(t => t.user_id));
        body.innerHTML = txs.map(t => {
            const dateStr = t.created_at ? new Date(t.created_at).toLocaleString() : "—";
            const cashSign = (t.cash_delta || 0) > 0 ? `+${t.cash_delta}` : (t.cash_delta || 0);
            const bankSign = (t.bank_delta || 0) > 0 ? `+${t.bank_delta}` : (t.bank_delta || 0);
            const cashColor = (t.cash_delta || 0) > 0 ? "#10b981" : ((t.cash_delta || 0) < 0 ? "#ef4444" : "var(--muted)");
            const bankColor = (t.bank_delta || 0) > 0 ? "#10b981" : ((t.bank_delta || 0) < 0 ? "#ef4444" : "var(--muted)");
            return `<tr>
                <td style="white-space:nowrap;font-size:0.85rem;">${esc(dateStr)}</td>
                <td>${userCell(t.user_id)}</td>
                <td><span class="badge" style="background:rgba(255,255,255,0.06);">${esc(t.type || "operación")}</span></td>
                <td style="color:${cashColor};font-weight:600;">${cashSign}</td>
                <td style="color:${bankColor};font-weight:600;">${bankSign}</td>
                <td><b>${t.balance_after !== null && t.balance_after !== undefined ? Number(t.balance_after).toLocaleString() : "—"}</b></td>
                <td style="font-size:0.85rem;">${esc(t.description || "—")}</td>
            </tr>`;
        }).join("");
    } catch (e) {
        console.error("loadEconomyLedger error:", e);
        body.innerHTML = `<tr><td colspan="7" class="empty">Error al cargar libro mayor</td></tr>`;
    }
}

async function loadEconomyMarket() {
    if (!currentGuildId) return;
    const body = $("economy-market-body");
    if (!body) return;
    try {
        body.innerHTML = `<tr><td colspan="7" class="loading">Cargando mercado P2P...</td></tr>`;
        const res = await fetch(`/api/guilds/${currentGuildId}/economy/market`);
        if (!res.ok) throw new Error("Error fetching market");
        const data = await res.json();
        const listings = data.market || [];
        if (!listings.length) {
            body.innerHTML = `<tr><td colspan="7" class="empty">No hay ofertas activas en el mercado P2P</td></tr>`;
            return;
        }
        await resolveUsers(listings.map(m => m.seller_id));
        body.innerHTML = listings.map(m => {
            const dateStr = m.created_at ? new Date(m.created_at).toLocaleString() : "—";
            return `<tr>
                <td>#${m.id}</td>
                <td>${userCell(m.seller_id)}</td>
                <td><b>${esc(m.item_name || "—")}</b></td>
                <td>${m.quantity || 1}</td>
                <td>${Number(m.price_per_unit || 0).toLocaleString()}</td>
                <td><b>${Number(m.total_price || 0).toLocaleString()}</b></td>
                <td style="font-size:0.85rem;">${esc(dateStr)}</td>
            </tr>`;
        }).join("");
    } catch (e) {
        console.error("loadEconomyMarket error:", e);
        body.innerHTML = `<tr><td colspan="7" class="empty">Error al cargar mercado</td></tr>`;
    }
}

async function loadEconomyGangs() {
    if (!currentGuildId) return;
    const body = $("economy-gangs-body");
    if (!body) return;
    try {
        body.innerHTML = `<tr><td colspan="6" class="loading">Cargando bandas...</td></tr>`;
        const res = await fetch(`/api/guilds/${currentGuildId}/economy/gangs`);
        if (!res.ok) throw new Error("Error fetching gangs");
        const data = await res.json();
        const gangs = data.gangs || [];
        if (!gangs.length) {
            body.innerHTML = `<tr><td colspan="6" class="empty">No hay bandas registradas en este servidor</td></tr>`;
            return;
        }
        await resolveUsers(gangs.map(g => g.leader_id));
        body.innerHTML = gangs.map(g => `<tr>
            <td><b>${esc(g.name || "—")}</b></td>
            <td><span class="badge" style="background:rgba(239,68,68,0.15);color:#ef4444;">[${esc(g.tag || "")}]</span></td>
            <td>${userCell(g.leader_id)}</td>
            <td>Nivel ${g.level || 1}</td>
            <td><b>${Number(g.vault_balance || 0).toLocaleString()}</b></td>
            <td>${g.member_count || 1} miembros</td>
        </tr>`).join("");
    } catch (e) {
        console.error("loadEconomyGangs error:", e);
        body.innerHTML = `<tr><td colspan="6" class="empty">Error al cargar bandas</td></tr>`;
    }
}

async function loadEconomyProperties() {
    if (!currentGuildId) return;
    const body = $("economy-props-body");
    if (!body) return;
    try {
        body.innerHTML = `<tr><td colspan="5" class="loading">Cargando propiedades...</td></tr>`;
        const res = await fetch(`/api/guilds/${currentGuildId}/economy/properties`);
        if (!res.ok) throw new Error("Error fetching properties");
        const data = await res.json();
        const props = data.properties || [];
        if (!props.length) {
            body.innerHTML = `<tr><td colspan="5" class="empty">No hay propiedades disponibles ni adquiridas</td></tr>`;
            return;
        }
        const owners = props.filter(p => p.owner_id).map(p => p.owner_id);
        if (owners.length) await resolveUsers(owners);
        body.innerHTML = props.map(p => {
            const ownerCell = p.owner_id ? userCell(p.owner_id) : `<span class="badge" style="background:rgba(16,185,129,0.15);color:#10b981;">Disponible</span>`;
            return `<tr>
                <td><b>${esc(p.name || p.property_id || "—")}</b></td>
                <td><span class="badge" style="background:rgba(255,255,255,0.06);">${esc(p.property_type || "Inmueble")}</span></td>
                <td>${Number(p.price || 0).toLocaleString()}</td>
                <td style="color:#10b981;">+${Number(p.passive_income || 0).toLocaleString()} / ciclo</td>
                <td>${ownerCell}</td>
            </tr>`;
        }).join("");
    } catch (e) {
        console.error("loadEconomyProperties error:", e);
        body.innerHTML = `<tr><td colspan="5" class="empty">Error al cargar propiedades</td></tr>`;
    }
}

async function loadEconomyLoans() {
    if (!currentGuildId) return;
    const loansBody = $("economy-loans-body");
    const depositsBody = $("economy-deposits-body");
    try {
        if (loansBody) loansBody.innerHTML = `<tr><td colspan="5" class="loading">Cargando préstamos...</td></tr>`;
        if (depositsBody) depositsBody.innerHTML = `<tr><td colspan="5" class="loading">Cargando depósitos...</td></tr>`;
        const res = await fetch(`/api/guilds/${currentGuildId}/economy/loans`);
        if (!res.ok) throw new Error("Error fetching loans");
        const data = await res.json();
        const loans = data.loans || [];
        const deposits = data.fixed_deposits || [];

        const userIds = [...loans.map(l => l.user_id), ...deposits.map(d => d.user_id)];
        if (userIds.length) await resolveUsers(userIds);

        if (loansBody) {
            if (!loans.length) {
                loansBody.innerHTML = `<tr><td colspan="5" class="empty">No hay préstamos activos</td></tr>`;
            } else {
                loansBody.innerHTML = loans.map(l => {
                    const dueStr = l.due_date ? new Date(l.due_date).toLocaleString() : "—";
                    return `<tr>
                        <td>${userCell(l.user_id)}</td>
                        <td>${Number(l.principal || 0).toLocaleString()}</td>
                        <td style="color:#ef4444;font-weight:600;">${Number(l.remaining || 0).toLocaleString()}</td>
                        <td>${(Number(l.interest_rate || 0) * 100).toFixed(1)}%</td>
                        <td style="font-size:0.85rem;">${esc(dueStr)}</td>
                    </tr>`;
                }).join("");
            }
        }

        if (depositsBody) {
            if (!deposits.length) {
                depositsBody.innerHTML = `<tr><td colspan="5" class="empty">No hay depósitos a plazo fijo</td></tr>`;
            } else {
                depositsBody.innerHTML = deposits.map(d => {
                    const matStr = d.maturity_date ? new Date(d.maturity_date).toLocaleString() : "—";
                    return `<tr>
                        <td>${userCell(d.user_id)}</td>
                        <td><b>${Number(d.amount || 0).toLocaleString()}</b></td>
                        <td style="color:#10b981;">+${(Number(d.interest_rate || 0) * 100).toFixed(1)}%</td>
                        <td>${d.term_days || 7} días</td>
                        <td style="font-size:0.85rem;">${esc(matStr)}</td>
                    </tr>`;
                }).join("");
            }
        }
    } catch (e) {
        console.error("loadEconomyLoans error:", e);
        if (loansBody) loansBody.innerHTML = `<tr><td colspan="5" class="empty">Error al cargar préstamos</td></tr>`;
        if (depositsBody) depositsBody.innerHTML = `<tr><td colspan="5" class="empty">Error al cargar depósitos</td></tr>`;
    }
}

async function loadEconomyTrading() {
    if (!currentGuildId) return;
    const tradingBody = $("economy-trading-body");
    const minersBody = $("economy-miners-body");
    try {
        if (tradingBody) tradingBody.innerHTML = `<tr><td colspan="4" class="loading">Cargando cotizaciones...</td></tr>`;
        if (minersBody) minersBody.innerHTML = `<tr><td colspan="5" class="loading">Cargando mineros...</td></tr>`;
        const res = await fetch(`/api/guilds/${currentGuildId}/economy/trading`);
        if (!res.ok) throw new Error("Error fetching trading");
        const data = await res.json();
        const assets = data.assets || [];
        const miners = data.miners || [];

        if (tradingBody) {
            if (!assets.length) {
                tradingBody.innerHTML = `<tr><td colspan="4" class="empty">No hay activos cotizando</td></tr>`;
            } else {
                tradingBody.innerHTML = assets.map(a => `<tr>
                    <td><b>${esc(a.symbol || "—")}</b></td>
                    <td>${esc(a.name || "—")}</td>
                    <td><b>${Number(a.current_price || 0).toLocaleString()}</b></td>
                    <td><span class="badge" style="background:rgba(34,211,238,0.15);color:#22d3ee;">${(Number(a.volatility || 0.05) * 100).toFixed(0)}% vol</span></td>
                </tr>`).join("");
            }
        }

        if (minersBody) {
            if (!miners.length) {
                minersBody.innerHTML = `<tr><td colspan="5" class="empty">No hay mineros activos</td></tr>`;
            } else {
                await resolveUsers(miners.map(m => m.user_id));
                minersBody.innerHTML = miners.map(m => {
                    const lastMined = m.last_mined_at ? new Date(m.last_mined_at).toLocaleString() : "—";
                    return `<tr>
                        <td>${userCell(m.user_id)}</td>
                        <td><b>${esc(m.miner_model || "Rig Básico")}</b></td>
                        <td>${m.hashrate || 100} MH/s</td>
                        <td>${(Number(m.efficiency || 1) * 100).toFixed(0)}%</td>
                        <td style="font-size:0.85rem;">${esc(lastMined)}</td>
                    </tr>`;
                }).join("");
            }
        }
    } catch (e) {
        console.error("loadEconomyTrading error:", e);
        if (tradingBody) tradingBody.innerHTML = `<tr><td colspan="4" class="empty">Error al cargar trading</td></tr>`;
        if (minersBody) minersBody.innerHTML = `<tr><td colspan="5" class="empty">Error al cargar mineros</td></tr>`;
    }
}

async function loadEconomyCasino() {
    if (!currentGuildId) return;
    const jackpotEl = $("casino-jackpot-amount");
    const tablesBody = $("economy-casino-tables-body");
    try {
        if (tablesBody) tablesBody.innerHTML = `<tr><td colspan="5" class="loading">Cargando mesas...</td></tr>`;
        const res = await fetch(`/api/guilds/${currentGuildId}/economy/casino`);
        if (!res.ok) throw new Error("Error fetching casino");
        const data = await res.json();
        if (jackpotEl) {
            const pot = Number(data.jackpot || 0).toLocaleString();
            jackpotEl.innerText = `${pot} 🦞`;
        }
        const tables = data.active_tables || [];
        if (tablesBody) {
            if (!tables.length) {
                tablesBody.innerHTML = `<tr><td colspan="5" class="empty">No hay mesas de casino activas en este momento</td></tr>`;
            } else {
                tablesBody.innerHTML = tables.map(tb => `<tr>
                    <td>#${tb.id}</td>
                    <td><b>${esc(tb.game_type || "Juego")}</b></td>
                    <td>${Number(tb.bet_amount || 0).toLocaleString()}</td>
                    <td>${tb.players_count || 1} / ${tb.max_players || 4}</td>
                    <td><span class="badge" style="background:rgba(234,179,8,0.15);color:#eab308;">${esc(tb.status || "en espera")}</span></td>
                </tr>`).join("");
            }
        }
    } catch (e) {
        console.error("loadEconomyCasino error:", e);
        if (tablesBody) tablesBody.innerHTML = `<tr><td colspan="5" class="empty">Error al cargar casino</td></tr>`;
    }
}

async function loadEconomyPetsAndMissions() {
    if (!currentGuildId) return;
    const petsBody = $("economy-pets-body");
    const missionsBody = $("economy-missions-body");
    try {
        if (petsBody) petsBody.innerHTML = `<tr><td colspan="5" class="loading">Cargando mascotas...</td></tr>`;
        if (missionsBody) missionsBody.innerHTML = `<tr><td colspan="4" class="loading">Cargando misiones...</td></tr>`;
        const [petsRes, misRes] = await Promise.all([
            fetch(`/api/guilds/${currentGuildId}/economy/pets`),
            fetch(`/api/guilds/${currentGuildId}/economy/missions`)
        ]);
        const petsData = petsRes.ok ? await petsRes.json() : { pets: [] };
        const misData = misRes.ok ? await misRes.json() : { achievements: [] };

        const pets = petsData.pets || [];
        if (petsBody) {
            if (!pets.length) {
                petsBody.innerHTML = `<tr><td colspan="5" class="empty">No hay mascotas registradas</td></tr>`;
            } else {
                await resolveUsers(pets.map(p => p.user_id));
                petsBody.innerHTML = pets.map(p => `<tr>
                    <td>${userCell(p.user_id)}</td>
                    <td><b>${esc(p.name || "Sin nombre")}</b></td>
                    <td><span class="badge" style="background:rgba(167,139,250,0.15);color:#a78bfa;">${esc(p.species || "Mascota")}</span></td>
                    <td>Nvl. ${p.level || 1}</td>
                    <td>Hambre: ${p.hunger ?? 100}% | Energía: ${p.energy ?? 100}%</td>
                </tr>`).join("");
            }
        }

        if (missionsBody) {
            const achievements = misData.achievements || [];
            if (!achievements.length) {
                missionsBody.innerHTML = `<tr><td colspan="4" class="empty">No hay misiones ni logros disponibles</td></tr>`;
            } else {
                missionsBody.innerHTML = achievements.map(a => `<tr>
                    <td><b>${esc(a.title || a.id || "—")}</b></td>
                    <td><span class="badge" style="background:rgba(56,189,248,0.15);color:#38bdf8;">${esc(a.type || "Logro")}</span></td>
                    <td>${esc(a.description || "—")}</td>
                    <td style="color:#fbbf24;font-weight:600;">+${Number(a.reward || 0).toLocaleString()} 🦞</td>
                </tr>`).join("");
            }
        }
    } catch (e) {
        console.error("loadEconomyPetsAndMissions error:", e);
        if (petsBody) petsBody.innerHTML = `<tr><td colspan="5" class="empty">Error al cargar mascotas</td></tr>`;
        if (missionsBody) missionsBody.innerHTML = `<tr><td colspan="4" class="empty">Error al cargar misiones</td></tr>`;
    }
}

async function saveEconomySettings() {
    if (!currentGuildId) return;
    try {
        const payload = {
            enabled: $("cfg-eco-enabled") ? $("cfg-eco-enabled").checked : true,
            currency_name: $("cfg-eco-name") ? $("cfg-eco-name").value.trim() : "Langostas",
            currency_symbol: $("cfg-eco-symbol") ? $("cfg-eco-symbol").value.trim() : "🦞",
            daily_reward: parseInt($("cfg-eco-daily")?.value, 10) || 200,
            work_min: parseInt($("cfg-eco-work-min")?.value, 10) || 50,
            work_max: parseInt($("cfg-eco-work-max")?.value, 10) || 150,
            transfer_tax: parseFloat($("cfg-eco-tax")?.value) || 0.05,
            bank_max: parseInt($("cfg-eco-bank-max")?.value, 10) || 50000
        };
        const res = await fetch(`/api/guilds/${currentGuildId}/economy/settings`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Error al guardar configuración");
        toast("Ajustes de economía guardados correctamente", "success");
        const badge = $("economy-currency-badge");
        if (badge) badge.innerText = `${payload.currency_symbol} ${payload.currency_name}`.trim();
    } catch (e) {
        console.error("saveEconomySettings error:", e);
        toast(e.message || "Error al guardar ajustes", "error");
    }
}

async function loadGuildShop() {
    if (!currentGuildId) return;
    const shop = $("economy-shop-body");
    if (!shop) return;
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/shop`);
        if (!res.ok) return;
        const items = await res.json();
        const sym = $("cfg-eco-symbol")?.value || "🦞";
        const canManage = permissionsConfig.is_admin || permissionsConfig.permissions?.includes("manage_economy") || permissionsConfig.permissions?.includes("manage_config");
        if (!items || !items.length) {
            shop.innerHTML = `<tr><td colspan="4" class="empty">No hay artículos disponibles en la tienda oficial del servidor</td></tr>`;
        } else {
            shop.innerHTML = items.map(i => {
                const itemName = i.name || i.item_name || "—";
                const price = Number(i.price || 0).toLocaleString();
                const desc = i.description || "—";
                const roleBadge = i.role_id ? `<span class="badge" style="background:rgba(99,102,241,0.15);color:#818cf8;margin-left:6px;"><i class="fas fa-id-badge"></i> Rol</span>` : "";
                return `<tr>
                    <td><b>${esc(itemName)}</b>${roleBadge}</td>
                    <td style="color:#fbbf24;font-weight:600;">${price} ${sym}</td>
                    <td>${esc(desc)}</td>
                    <td style="text-align:right;">
                        ${canManage ? `<button type="button" class="btn btn-danger btn-sm" data-onclick="deleteShopItem(${jsArg(itemName)})" title="Eliminar artículo"><i class="fas fa-trash"></i></button>` : `<span class="sub">—</span>`}
                    </td>
                </tr>`;
            }).join("");
        }
    } catch (e) {
        console.error("loadGuildShop error:", e);
    }
}

async function deleteShopItem(itemName) {
    if (!currentGuildId || !itemName) return;
    const confirm = await Swal.fire({
        title: "¿Eliminar artículo?",
        text: `¿Seguro que deseas eliminar "${itemName}" de la tienda del servidor?`,
        icon: "warning",
        showCancelButton: true,
        confirmButtonColor: "#ef4444",
        confirmButtonText: "Sí, eliminar",
        cancelButtonText: "Cancelar",
        background: "#111a30",
        color: "#fff"
    });
    if (!confirm.isConfirmed) return;

    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/shop/items/${encodeURIComponent(itemName)}`, {
            method: "DELETE"
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Error al eliminar artículo");
        toast(`Artículo "${itemName}" eliminado correctamente`, "success");
        await loadGuildShop();
    } catch (e) {
        console.error("deleteShopItem error:", e);
        toast(e.message || "Error al eliminar artículo", "error");
    }
}

async function openAddShopItemModal() {
    if (!currentGuildId) return;

    let roleOptionsHtml = '<option value="">(Ninguno - Solo artículo)</option>';
    if (window._roles && Array.isArray(window._roles)) {
        window._roles.forEach(r => {
            if (r.id && r.name && r.name !== "@everyone") {
                roleOptionsHtml += `<option value="${r.id}">${esc(r.name)}</option>`;
            }
        });
    }

    const { value: formValues } = await Swal.fire({
        title: "Añadir Artículo a la Tienda",
        html: `
            <div style="text-align:left; font-size:0.9rem;" class="stack">
                <div style="margin-bottom:10px;">
                    <label style="display:block;margin-bottom:4px;color:#cbd5e1;font-weight:600;">Nombre del Artículo *</label>
                    <input id="swal-shop-name" class="swal2-input" style="width:100%;margin:0;box-sizing:border-box;background:#1e293b;color:#fff;border:1px solid rgba(255,255,255,0.1);border-radius:6px;padding:8px 12px;" placeholder="ej: Rol VIP, Pico de Diamante, etc.">
                </div>
                <div style="margin-bottom:10px;">
                    <label style="display:block;margin-bottom:4px;color:#cbd5e1;font-weight:600;">Precio (moneda del servidor) *</label>
                    <input id="swal-shop-price" type="number" min="1" class="swal2-input" style="width:100%;margin:0;box-sizing:border-box;background:#1e293b;color:#fff;border:1px solid rgba(255,255,255,0.1);border-radius:6px;padding:8px 12px;" placeholder="500">
                </div>
                <div style="margin-bottom:10px;">
                    <label style="display:block;margin-bottom:4px;color:#cbd5e1;font-weight:600;">Descripción</label>
                    <input id="swal-shop-desc" class="swal2-input" style="width:100%;margin:0;box-sizing:border-box;background:#1e293b;color:#fff;border:1px solid rgba(255,255,255,0.1);border-radius:6px;padding:8px 12px;" placeholder="Ventajas u obtención del artículo">
                </div>
                <div style="margin-bottom:6px;">
                    <label style="display:block;margin-bottom:4px;color:#cbd5e1;font-weight:600;">Asignar Rol al Comprar (Opcional)</label>
                    <select id="swal-shop-role" style="width:100%;background:#1e293b;color:#fff;border:1px solid rgba(255,255,255,0.1);border-radius:6px;padding:8px 12px;">
                        ${roleOptionsHtml}
                    </select>
                </div>
            </div>
        `,
        focusConfirm: false,
        showCancelButton: true,
        confirmButtonText: "Guardar Artículo",
        cancelButtonText: "Cancelar",
        confirmButtonColor: "#ff5a36",
        cancelButtonColor: "#64748b",
        background: "#0f172a",
        color: "#fff",
        preConfirm: () => {
            const name = document.getElementById("swal-shop-name")?.value?.trim();
            const price = parseInt(document.getElementById("swal-shop-price")?.value, 10);
            const description = document.getElementById("swal-shop-desc")?.value?.trim() || "";
            const role_id = document.getElementById("swal-shop-role")?.value || null;

            if (!name) {
                Swal.showValidationMessage("El nombre del artículo es obligatorio");
                return false;
            }
            if (isNaN(price) || price <= 0) {
                Swal.showValidationMessage("El precio debe ser un número entero mayor que 0");
                return false;
            }
            return { name, price, description, role_id };
        }
    });

    if (!formValues) return;

    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/shop/items`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(formValues)
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Error al añadir artículo");
        toast(`Artículo "${formValues.name}" creado con éxito`, "success");
        await loadGuildShop();
    } catch (e) {
        console.error("openAddShopItemModal save error:", e);
        toast(e.message || "Error al guardar artículo", "error");
    }
}

async function loadLotteryInfo() {
    if (!currentGuildId) return;
    const potEl = $("lottery-pot-display");
    const tixEl = $("lottery-user-tickets");
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/economy/lottery`);
        if (!res.ok) return;
        const d = await res.json();
        if (potEl) potEl.textContent = `${(d.pot || 0).toLocaleString()} 🪙`;
        if (tixEl) tixEl.textContent = `${d.user_tickets || 0} / ${d.max_tickets || 10}`;
    } catch (e) {
        console.warn("Error fetching lottery:", e);
    }
}

async function promptBuyLotteryTicket() {
    if (!currentGuildId) return;
    const { value: amount } = await Swal.fire({
        title: "Comprar Boletos de Lotería",
        text: "Cada boleto cuesta 200 🪙 de tu saldo. Máximo 10 boletos por persona.",
        input: "number",
        inputValue: 1,
        inputAttributes: { min: 1, max: 10, step: 1 },
        showCancelButton: true,
        confirmButtonText: "Comprar",
        cancelButtonText: "Cancelar",
        background: "var(--panel-bg, #141821)",
        color: "#fff",
        confirmButtonColor: "#f59e0b"
    });
    if (!amount || amount < 1) return;
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/economy/lottery/buy`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ amount: parseInt(amount, 10) })
        });
        const d = await res.json();
        if (res.ok) {
            toast(d.message || "¡Boletos comprados!", "ok");
            loadLotteryInfo();
        } else {
            toast(d.detail || "Error al comprar boletos", "error");
        }
    } catch (e) {
        toast("Error de conexión", "error");
    }
}

