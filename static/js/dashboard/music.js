// Reproductor de música: estado, controles, búsqueda, radio, playlists y sesiones con IA.
// Parte de la dashboard (static/js/dashboard/*.js). Los ficheros se cargan en orden
// (core → moderation → tickets → discord → admin → music → economy) y comparten el ámbito global de la página.

// ═══════════════════════════════════════════════════════════════════════════
//  MUSIC PLAYER CONTROLLER
// ═══════════════════════════════════════════════════════════════════════════
let musicPollTimer = null;      // setTimeout de la siguiente consulta de estado
let musicTickTimer = null;      // avanza la barra de progreso entre consultas
let musicPollGuild = null;
let musicFetchSeq = 0;          // número de la última consulta lanzada
let musicAppliedSeq = 0;        // número de la última respuesta pintada
let musicCommandsInFlight = 0;

let currentMusicState = null;
let musicStateAt = 0;           // performance.now() al recibir el estado
let musicQueueSignature = "";
let musicQueueDragging = false;

let isUserSeeking = false;

// Aviso pequeño que no tapa la pantalla. toast() abre un diálogo que hay que cerrar a mano,
// y en un reproductor eso estorba en cada clic.
function musicNotify(text, kind = "success") {
    const icon = ({ ok: "success", warn: "warning", danger: "error" })[kind] || kind;
    if (typeof Swal === "undefined") return;
    Swal.fire({
        toast: true,
        position: "bottom-end",
        timer: icon === "error" || icon === "warning" ? 4200 : 2200,
        timerProgressBar: false,
        showConfirmButton: false,
        text: tr(text),
        icon,
        background: "#111a30",
        color: "#fff"
    });
}

function stopMusicPoller() {
    if (musicPollTimer) clearTimeout(musicPollTimer);
    if (musicTickTimer) clearInterval(musicTickTimer);
    musicPollTimer = null;
    musicTickTimer = null;
    musicPollGuild = null;
}

function scheduleMusicPoll(delay) {
    if (musicPollTimer) clearTimeout(musicPollTimer);
    if (!musicPollGuild) return;
    // Con música sonando se consulta cada 3 s; parado, cada 8 s. La barra de progreso la
    // mueve el propio navegador, así que no hace falta preguntar más a menudo.
    const playing = currentMusicState && currentMusicState.is_playing && !currentMusicState.is_paused;
    const wait = delay != null ? delay : (playing ? 3000 : 8000);
    musicPollTimer = setTimeout(async () => {
        const guildId = musicPollGuild;
        if (!guildId || currentGuildId !== guildId) return;
        if (!document.hidden && !isUserSeeking && musicCommandsInFlight === 0) {
            await fetchMusicState(guildId);
        }
        scheduleMusicPoll();
    }, wait);
}

async function loadMusicPlayer(guildId) {
    stopMusicPoller();
    musicPollGuild = guildId;
    musicQueueSignature = "";
    await fetchMusicState(guildId);
    loadCloudPlaylists();
    musicTickTimer = setInterval(tickMusicProgress, 500);
    scheduleMusicPoll();
}

async function refreshMusicPlayer() {
    if (currentGuildId) await fetchMusicState(currentGuildId);
}

document.addEventListener("visibilitychange", () => {
    // Al volver a la pestaña, estado fresco al momento en vez de esperar al siguiente turno.
    if (!document.hidden && musicPollGuild) scheduleMusicPoll(0);
});

function formatMusicTime(seconds) {
    if (!seconds || isNaN(seconds) || seconds <= 0) return "0:00";
    const s = Math.floor(seconds % 60);
    const m = Math.floor((seconds / 60) % 60);
    const h = Math.floor(seconds / 3600);
    if (h > 0) {
        return `${h}:${m < 10 ? '0' : ''}${m}:${s < 10 ? '0' : ''}${s}`;
    }
    return `${m}:${s < 10 ? '0' : ''}${s}`;
}

function applyMusicState(data, seq) {
    // Una respuesta que salió antes que otra ya pintada llega vieja: no se pinta encima.
    if (seq != null) {
        if (seq < musicAppliedSeq) return;
        musicAppliedSeq = seq;
    }
    currentMusicState = data;
    musicStateAt = performance.now();
    renderMusicPlayer(data);
}

async function fetchMusicState(guildId) {
    if (!guildId) return;
    const seq = ++musicFetchSeq;
    try {
        const res = await fetch(`/api/guilds/${guildId}/music/player`, { cache: "no-store" });
        if (!res.ok) return;
        const data = await res.json();
        if (currentGuildId !== guildId) return;
        applyMusicState(data, seq);
    } catch (e) {
        console.debug("Music state fetch error:", e);
    }
}

function musicLivePosition() {
    const st = currentMusicState;
    if (!st) return 0;
    let pos = st.position || 0;
    if (st.is_playing && !st.is_paused && st.current_track) {
        pos += (performance.now() - musicStateAt) / 1000;
    }
    const dur = st.duration || 0;
    return dur > 0 ? Math.min(pos, dur) : pos;
}

function paintMusicProgress() {
    const st = currentMusicState;
    if (!st || isUserSeeking) return;
    const seekBar = $("music-seek-bar");
    const timeCur = $("music-time-current");
    const timeTot = $("music-time-total");
    const pos = musicLivePosition();
    const dur = st.duration || 0;
    if (timeCur) timeCur.innerText = formatMusicTime(pos);
    if (timeTot) timeTot.innerText = dur > 0 ? formatMusicTime(dur) : (st.current_track ? "En vivo" : "0:00");
    if (seekBar) {
        seekBar.max = dur > 0 ? dur : 100;
        seekBar.value = dur > 0 ? pos : 0;
        seekBar.disabled = !(dur > 0);
    }
}

function tickMusicProgress() {
    const st = currentMusicState;
    if (!st || document.hidden) return;
    paintMusicProgress();
    // La canción debería haber terminado: se pide el estado ya para pintar la siguiente.
    const dur = st.duration || 0;
    if (st.is_playing && !st.is_paused && dur > 0 && musicLivePosition() >= dur && musicCommandsInFlight === 0) {
        if (performance.now() - musicStateAt > 1500) scheduleMusicPoll(0);
    }
}

function musicQueueHtml(queue) {
    return queue.map((t, idx) => `
        <div class="panel glass music-queue-item" data-queue-idx="${idx}" draggable="true" style="display:flex;align-items:center;gap:12px;padding:8px 14px;border-radius:10px;cursor:grab;transition:all 0.15s ease;">
            <div style="display:flex;align-items:center;gap:6px;">
                <i class="fas fa-grip-vertical" style="color:var(--muted);opacity:0.5;font-size:11px;" title="Arrastra para mover"></i>
                <div style="font-family:var(--font-mono);font-size:12px;color:var(--muted);width:22px;">#${idx + 1}</div>
            </div>
            <img src="${escapeHtml(t.thumbnail || 'https://davito.es/media/dabot.png')}" alt="" loading="lazy" width="44" height="44" style="width:44px;height:44px;border-radius:6px;object-fit:cover;flex-shrink:0;">
            <div style="min-width:0;flex:1;">
                <div style="font-weight:600;font-size:0.92rem;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
                    ${escapeHtml(t.title || 'Sin título')}
                </div>
                <div style="font-size:0.8rem;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
                    ${escapeHtml(t.uploader || 'Desconocido')} • <code>${escapeHtml(t.duration_formatted || formatMusicTime(t.duration))}</code> • <span style="opacity:0.75;">${escapeHtml(t.requester_name || 'Web')}</span>
                </div>
            </div>
            <div style="display:flex;align-items:center;gap:3px;flex-shrink:0;">
                ${idx > 0 ? `
                    <button class="btn btn-ghost btn-sm" data-onclick="moveMusicTrack(${idx}, ${idx - 1})" title="Subir un puesto" style="padding:4px 6px;color:var(--muted);font-size:0.8rem;">
                        <i class="fas fa-chevron-up"></i>
                    </button>
                ` : ''}
                ${idx < queue.length - 1 ? `
                    <button class="btn btn-ghost btn-sm" data-onclick="moveMusicTrack(${idx}, ${idx + 1})" title="Bajar un puesto" style="padding:4px 6px;color:var(--muted);font-size:0.8rem;">
                        <i class="fas fa-chevron-down"></i>
                    </button>
                ` : ''}
                <button class="btn btn-ghost btn-sm" data-onclick="playNextMusicTrack(${idx})" title="Poner la primera en cola (sonar a continuación)" style="padding:4px 6px;color:#38bdf8;font-size:0.85rem;">
                    <i class="fas fa-angles-up"></i>
                </button>
                <button class="btn btn-ghost btn-sm" data-onclick="jumpMusicTrack(${idx})" title="Reproducir ahora mismo" style="padding:4px 6px;color:#1DB954;font-size:0.85rem;">
                    <i class="fas fa-play"></i>
                </button>
                <button class="btn btn-ghost btn-sm" data-onclick="removeMusicTrack(${idx})" title="Quitar de la cola" style="color:var(--danger);padding:4px 6px;font-size:0.85rem;">
                    <i class="fas fa-trash"></i>
                </button>
            </div>
        </div>
    `).join('');
}

function renderMusicPlayer(data) {
    if (!data) return;

    // Autoplay Quota Banner
    const planTitle = $("music-plan-title");
    const planSubtitle = $("music-plan-subtitle");
    const planBadge = $("music-plan-badge");

    if (data.is_premium) {
        if (planTitle) planTitle.innerText = "Autoplay Ilimitado Activo ⭐";
        if (planSubtitle) planSubtitle.innerText = "Servidor Premium: La música nunca se detiene, con sugerencias continuas y cola infinita.";
        if (planBadge) {
            planBadge.innerText = "PREMIUM ⭐";
            planBadge.style.background = "var(--gold)";
            planBadge.style.color = "#000";
        }
    } else {
        const todayUsed = data.autoplay_today || 0;
        const limit = data.autoplay_limit || 20;
        if (planTitle) planTitle.innerText = "Autoplay Inteligente (Modo Gratuito)";
        if (planSubtitle) planSubtitle.innerText = `Has utilizado ${todayUsed} de ${limit} canciones de autoplay hoy. Pásate a Premium para autoplay 24/7 sin límites.`;
        if (planBadge) {
            planBadge.innerText = `${todayUsed}/${limit} HOY`;
            planBadge.style.background = todayUsed >= limit ? "var(--danger)" : "#1DB954";
            planBadge.style.color = "#000";
        }
    }

    // Now Playing Track Info
    const track = data.current_track;
    const titleEl = $("music-np-title");
    const titleSpan = $("music-np-title-text");
    const artistEl = $("music-np-artist");
    const artEl = $("music-np-art");
    const statusText = $("music-status-text");
    const platformEl = $("music-np-platform");
    const requesterEl = $("music-np-requester");
    const playPauseIcon = $("icon-music-playpause");
    const eq = $("music-equalizer");
    const artWrap = $("music-np-art-wrap");
    const setTitle = (text) => {
        if (titleSpan) titleSpan.innerText = text;
        else if (titleEl) titleEl.innerText = text;
    };
    const playingNow = !!(track && data.is_playing && !data.is_paused);

    if (track) {
        setTitle(track.title || "Canción en reproducción");
        if (artistEl) artistEl.innerText = track.uploader || "Desconocido";
        // Solo se toca la imagen si cambia: reasignar el mismo src hace parpadear la carátula.
        const art = track.thumbnail || "https://davito.es/media/dabot.png";
        if (artEl && artEl.getAttribute("src") !== art) artEl.src = art;
        if (platformEl) platformEl.innerText = (track.platform || "YOUTUBE").toUpperCase();
        // Con varios bots de música en el servidor, que se vea cuál se está controlando.
        const who = [];
        if (track.requester_name) who.push(`Pedida por: ${track.requester_name}`);
        if (data.bot && data.bot.name) who.push(data.in_channel === false ? `${data.bot.name} (no estás en su canal)` : data.bot.name);
        // notice: la canción espera porque nadie puede oírla (silenciado, sin nadie en el canal…).
        if (track.notice) who.unshift(`La canción espera: ${track.notice}`);
        if (requesterEl) requesterEl.innerText = who.join(" · ");
        if (statusText) statusText.innerText = track.notice ? "EN ESPERA" : data.is_paused ? "PAUSADO" : "SONANDO";
    } else {
        setTitle("Ninguna canción en reproducción");
        // hint: hay varios bots sonando y el usuario no está en el canal de ninguno.
        if (artistEl) artistEl.innerText = data.hint || "Usa el buscador para añadir música";
        if (artEl && artEl.getAttribute("src") !== "https://davito.es/media/dabot.png") artEl.src = "https://davito.es/media/dabot.png";
        if (platformEl) platformEl.innerText = "LISTO PARA REPRODUCIR";
        if (requesterEl) requesterEl.innerText = data.bot && data.bot.name ? data.bot.name : "";
        if (statusText) statusText.innerText = "EN ESPERA";
    }
    if (eq) eq.classList.toggle("hidden", !playingNow);
    if (artWrap) artWrap.classList.toggle("playing-glow", playingNow);

    if (playPauseIcon) {
        playPauseIcon.className = playingNow ? "fas fa-pause" : "fas fa-play";
    }

    paintMusicProgress();

    // Volume Slider & Label
    const volSlider = $("music-vol-slider");
    const volLabel = $("music-vol-label");
    if (volSlider && document.activeElement !== volSlider) {
        volSlider.value = data.volume || 100;
        if (volLabel) volLabel.innerText = `${data.volume || 100}%`;
    }

    // Loop & Autoplay Labels («track» es como llaman los Dabot's DJ a repetir la canción)
    const loopLabel = $("label-music-loop");
    if (loopLabel) {
        const loopTexts = { off: "OFF", song: "CANCIÓN", track: "CANCIÓN", queue: "COLA" };
        loopLabel.innerText = loopTexts[data.loop_mode] || "OFF";
    }

    const autoplayBtn = $("btn-music-autoplay");
    const autoplayLabel = $("label-music-autoplay");
    if (autoplayLabel) {
        autoplayLabel.innerText = data.autoplay ? "ON" : "OFF";
    }
    if (autoplayBtn) {
        autoplayBtn.style.color = data.autoplay ? "#1DB954" : "var(--muted)";
    }

    // 24/7 Mode Toggle & Badges
    const t247 = $("music-247-toggle");
    const badge247 = $("music-247-badge");
    const sub247 = $("music-247-subtitle");
    if (t247 && document.activeElement !== t247) {
        t247.checked = !!data.is_247;
    }
    if (badge247) badge247.classList.toggle("hidden", !data.is_247);
    if (sub247) {
        if (!data.is_premium) {
            sub247.innerText = "Exclusivo para servidores Dabot Premium ⭐";
        } else if (data.is_247) {
            sub247.innerText = "Activo: el bot permanecerá siempre en el canal de voz";
        } else {
            sub247.innerText = "El bot nunca abandona el canal de voz";
        }
    }

    // Radio Mode Badge & Select
    const badgeRadio = $("music-radio-badge");
    const radioSelect = $("music-radio-station");
    if (badgeRadio) {
        badgeRadio.classList.toggle("hidden", !data.radio_mode);
        if (data.radio_mode) badgeRadio.innerText = `RADIO: ${(data.radio_mode || "").toUpperCase()}`;
    }
    if (radioSelect && data.radio_mode && document.activeElement !== radioSelect) {
        radioSelect.value = data.radio_mode;
    }

    // Cola: solo se reconstruye si cambió. Rehacerla en cada consulta recargaba las
    // carátulas, cortaba el arrastre a medias y hacía parpadear la lista.
    const queueList = $("music-queue-list");
    const queueCount = $("music-queue-count");
    const queue = data.queue || [];
    if (queueCount) queueCount.innerText = queue.length;

    if (queueList && !musicQueueDragging) {
        const signature = queue.map(t => `${t.id || t.url || ""}|${t.title || ""}|${t.requester_name || ""}`).join("\n");
        if (signature !== musicQueueSignature || !queueList.firstElementChild) {
            musicQueueSignature = signature;
            if (!queue.length) {
                queueList.innerHTML = `<div class="empty">No hay canciones en la cola. ¡Escribe o pega un enlace arriba!</div>`;
            } else {
                queueList.innerHTML = musicQueueHtml(queue);
                bindQueueDragAndDrop(queueList);
            }
        }
    }
}

// Los cambios locales (quitar, mover, vaciar) se pintan al instante con esto, sin esperar al bot.
function updateMusicUI(state) {
    musicStateAt = musicStateAt || performance.now();
    renderMusicPlayer(state);
}

async function sendMusicCmd(command, payload = {}) {
    if (!currentGuildId) {
        musicNotify("Selecciona un servidor primero", "warn");
        return null;
    }
    const guildId = currentGuildId;
    musicCommandsInFlight++;
    const seq = ++musicFetchSeq;
    try {
        const res = await fetch(`/api/guilds/${guildId}/music/command`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ command, payload })
        });
        if (res.ok) {
            const data = await res.json();
            if (currentGuildId === guildId) applyMusicState(data, seq);
            const result = data.command_result || {};
            if (result.error) {
                musicNotify(result.error, "warn");
            } else if (data.command_status === "pending") {
                musicNotify("Ningún bot de música respondió. Entra en un canal de voz y vuelve a probar.", "warn");
            }
            return data;
        }
        const err = await res.json().catch(() => ({}));
        musicNotify(err.detail || err.error || "Error al procesar la acción de música", "warn");
    } catch (e) {
        console.error("Music command error:", e);
        musicNotify("Error de conexión al enviar el comando", "danger");
    } finally {
        musicCommandsInFlight = Math.max(0, musicCommandsInFlight - 1);
        scheduleMusicPoll(1200);
    }
    return null;
}

function musicCommandOk(data) {
    return !!data && data.command_status !== "pending" && !(data.command_result || {}).error;
}

async function toggleMusic247(enabled) {
    if (!currentMusicState) return;
    if (!currentMusicState.is_premium) {
        musicNotify("El Modo 24/7 es exclusivo para servidores Dabot Premium ⭐", "warn");
        const t = $("music-247-toggle");
        if (t) t.checked = false;
        return;
    }
    await sendMusicCmd("247", { enabled });
}

async function playMusicLofi() {
    musicNotify("Sintonizando Modo Lofi 24/7...", "info");
    await sendMusicCmd("lofi");
}

async function playMusicRadio() {
    const select = $("music-radio-station");
    const station = select ? select.value : "lofi";
    musicNotify("Sintonizando emisora de radio...", "info");
    await sendMusicCmd("radio", { station });
}

function toggleMusicPlayPause() {
    const st = currentMusicState;
    if (!st || !st.current_track) return;
    const resume = !!st.is_paused;
    // Se pinta ya el cambio: el botón responde al clic y el bot confirma después.
    st.position = musicLivePosition();
    musicStateAt = performance.now();
    st.is_paused = !resume;
    st.is_playing = resume;
    renderMusicPlayer(st);
    sendMusicCmd(resume ? "resume" : "pause");
}

function cycleMusicLoop() {
    if (!currentMusicState) return;
    const modes = ["off", "song", "queue"];
    const current = currentMusicState.loop_mode === "track" ? "song" : currentMusicState.loop_mode;
    const nextMode = modes[(modes.indexOf(current) + 1) % modes.length];
    currentMusicState.loop_mode = nextMode;
    renderMusicPlayer(currentMusicState);
    sendMusicCmd("loop", { mode: nextMode });
}

function toggleMusicAutoplay() {
    if (!currentMusicState) return;
    const enabled = !currentMusicState.autoplay;
    currentMusicState.autoplay = enabled;
    renderMusicPlayer(currentMusicState);
    sendMusicCmd("autoplay", { enabled });
}

async function queueSimilarTracks() {
    if (!currentMusicState || !currentMusicState.current_track) {
        musicNotify("No hay ninguna canción en reproducción", "warn");
        return;
    }
    musicNotify("Buscando canciones similares...", "info");
    const data = await sendMusicCmd("similar");
    if (musicCommandOk(data)) {
        const added = (data.command_result || {}).added;
        musicNotify(added ? `Añadidas ${added} canciones similares a la cola` : "No se encontraron canciones similares ahora mismo", added ? "success" : "warn");
    }
}

function onMusicSeekInput(val) {
    isUserSeeking = true;
    const timeCur = $("music-time-current");
    if (timeCur) timeCur.innerText = formatMusicTime(parseFloat(val));
}

function onMusicSeekCommit(val) {
    isUserSeeking = false;
    const position = parseFloat(val);
    if (currentMusicState) {
        currentMusicState.position = position;
        musicStateAt = performance.now();
    }
    sendMusicCmd("seek", { position });
}

function onMusicVolumeInput(val) {
    const volLabel = $("music-vol-label");
    if (volLabel) volLabel.innerText = `${val}%`;
}

function onMusicVolumeChange(val) {
    onMusicVolumeInput(val);
    if (currentMusicState) currentMusicState.volume = parseInt(val, 10);
    sendMusicCmd("volume", { volume: parseInt(val, 10) });
}

let musicAutocompleteDebounce = null;
let musicSearchAbort = null;
let musicSearchItems = [];

let musicSelectedAutoIndex = -1;

async function fetchMusicSearchItems(query, signal) {
    // Primero canciones (carátula, artista y duración; al elegirla suena esa pista exacta).
    try {
        const res = await fetch(`/api/music/search?q=${encodeURIComponent(query)}`, { signal });
        if (res.ok) {
            const data = await res.json();
            const rows = (data.results || []).map(r => ({
                label: r.title || "",
                sub: [r.artist, r.album].filter(Boolean).join(" · "),
                duration: r.duration,
                thumbnail: r.thumbnail,
                value: r.url,
                shown: r.artist ? `${r.title} - ${r.artist}` : r.title
            }));
            if (rows.length) return rows;
        }
    } catch (e) {
        if (e && e.name === "AbortError") throw e;
    }
    // Si no hay, sugerencias de texto como antes.
    const res = await fetch(`/api/music/autocomplete?q=${encodeURIComponent(query)}`, { signal });
    if (!res.ok) return [];
    const data = await res.json();
    if (Array.isArray(data.items)) {
        return data.items.map(it => ({ label: it.label, value: it.value || it.label, shown: it.label }));
    }
    return (data.suggestions || []).map(text => ({ label: text, value: text, shown: text }));
}

function onMusicSearchInput(val) {
    const dropdown = $("music-autocomplete-dropdown");
    const clearBtn = $("music-search-clear");
    val = (val || "").trim();

    if (clearBtn) {
        clearBtn.classList.toggle("hidden", !val);
    }
    musicSelectedAutoIndex = -1;

    if (!dropdown) return;
    clearTimeout(musicAutocompleteDebounce);
    if (musicSearchAbort) musicSearchAbort.abort();
    if (val.length < 2 || val.startsWith("http://") || val.startsWith("https://")) {
        dropdown.classList.add("hidden");
        return;
    }

    musicAutocompleteDebounce = setTimeout(async () => {
        const controller = new AbortController();
        musicSearchAbort = controller;
        try {
            const items = await fetchMusicSearchItems(val, controller.signal);
            if (controller.signal.aborted) return;
            musicSearchItems = items.slice(0, 8);
            if (!musicSearchItems.length) {
                dropdown.classList.add("hidden");
                return;
            }
            const headerHtml = `
                <div class="music-auto-header">
                    <span><i class="fas fa-music" style="color:#1DB954;"></i> Canciones</span>
                    <span>Usa ↑↓ y Enter</span>
                </div>
            `;
            const itemsHtml = musicSearchItems.map((it, idx) => `
                <div class="music-auto-item" data-idx="${idx}" data-onclick="selectMusicSearchItem(${idx})">
                    ${it.thumbnail
                        ? `<img src="${escapeHtml(it.thumbnail)}" alt="" loading="lazy" width="38" height="38" style="width:38px;height:38px;border-radius:6px;object-fit:cover;flex-shrink:0;">`
                        : `<div class="auto-icon"><i class="fas fa-music"></i></div>`}
                    <div class="auto-title" style="min-width:0;">
                        <div style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(it.label)}</div>
                        ${it.sub ? `<div style="font-size:0.78rem;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(it.sub)}</div>` : ""}
                    </div>
                    ${it.duration ? `<code style="font-size:0.75rem;color:var(--muted);flex-shrink:0;">${formatMusicTime(it.duration)}</code>` : ""}
                    <div class="auto-action"><i class="fas fa-plus"></i> Encolar</div>
                </div>
            `).join('');
            dropdown.innerHTML = headerHtml + itemsHtml;
            dropdown.classList.remove("hidden");
        } catch (e) {
            if (!e || e.name !== "AbortError") console.debug("Autocomplete fetch error:", e);
        }
    }, 220);
}

function selectMusicSearchItem(idx) {
    const item = musicSearchItems[idx];
    if (!item) return;
    const input = $("music-search-input");
    if (input) input.value = "";
    closeMusicSearchDropdown();
    queueMusicQuery(item.value, item.shown || item.label);
}

function closeMusicSearchDropdown() {
    const dropdown = $("music-autocomplete-dropdown");
    const clearBtn = $("music-search-clear");
    if (dropdown) dropdown.classList.add("hidden");
    if (clearBtn) clearBtn.classList.add("hidden");
    musicSelectedAutoIndex = -1;
}

async function queueMusicQuery(query, shownName) {
    musicNotify(shownName ? `Añadiendo: ${shownName}` : "Añadiendo pista...", "info");
    const data = await sendMusicCmd("play", { query });
    if (musicCommandOk(data)) {
        const title = (data.command_result || {}).title || shownName;
        musicNotify(title ? `Añadida: ${title}` : "Pista añadida", "success");
    }
}

function onMusicSearchKeydown(e) {
    const dropdown = $("music-autocomplete-dropdown");
    if (!dropdown || dropdown.classList.contains("hidden")) {
        if (e.key === "Enter") {
            e.preventDefault();
            addMusicTrack();
        }
        return;
    }
    const items = dropdown.querySelectorAll(".music-auto-item");
    if (!items.length) {
        if (e.key === "Enter") {
            e.preventDefault();
            addMusicTrack();
        }
        return;
    }

    if (e.key === "ArrowDown") {
        e.preventDefault();
        musicSelectedAutoIndex = (musicSelectedAutoIndex + 1) % items.length;
        updateMusicAutoActive(items);
    } else if (e.key === "ArrowUp") {
        e.preventDefault();
        musicSelectedAutoIndex = (musicSelectedAutoIndex - 1 + items.length) % items.length;
        updateMusicAutoActive(items);
    } else if (e.key === "Enter") {
        e.preventDefault();
        if (musicSelectedAutoIndex >= 0 && musicSelectedAutoIndex < items.length) {
            items[musicSelectedAutoIndex].click();
        } else {
            addMusicTrack();
        }
    } else if (e.key === "Escape") {
        e.preventDefault();
        dropdown.classList.add("hidden");
        musicSelectedAutoIndex = -1;
    }
}

function updateMusicAutoActive(items) {
    items.forEach((it, idx) => {
        if (idx === musicSelectedAutoIndex) {
            it.classList.add("active");
            it.scrollIntoView({ block: "nearest", behavior: "smooth" });
        } else {
            it.classList.remove("active");
        }
    });
}

function clearMusicSearch() {
    const input = $("music-search-input");
    const clearBtn = $("music-search-clear");
    const dropdown = $("music-autocomplete-dropdown");
    if (input) {
        input.value = "";
        input.focus();
    }
    if (clearBtn) clearBtn.classList.add("hidden");
    if (dropdown) dropdown.classList.add("hidden");
    musicSelectedAutoIndex = -1;
}

function selectMusicAutocomplete(text) {
    const input = $("music-search-input");
    if (input) input.value = text;
    addMusicTrack();
}

async function addMusicTrack() {
    const input = $("music-search-input");
    clearTimeout(musicAutocompleteDebounce);
    if (musicSearchAbort) musicSearchAbort.abort();
    closeMusicSearchDropdown();
    if (!input || !input.value.trim()) return;

    const query = input.value.trim();
    input.value = "";
    await queueMusicQuery(query, null);
}

function removeMusicTrack(index) {
    if (currentMusicState && currentMusicState.queue && currentMusicState.queue[index]) {
        const removed = currentMusicState.queue.splice(index, 1);
        updateMusicUI(currentMusicState);
        if (removed && removed[0]) {
            musicNotify(`Eliminada de la cola: ${removed[0].title || 'Canción'}`, "info");
        }
    }
    sendMusicCmd("remove", { index });
}

function clearMusicQueue() {
    if (currentMusicState && currentMusicState.queue && currentMusicState.queue.length > 0) {
        currentMusicState.queue = [];
        updateMusicUI(currentMusicState);
        musicNotify("Cola vaciada correctamente", "info");
    }
    sendMusicCmd("clear");
}

function playNextMusicTrack(index) {
    if (currentMusicState && currentMusicState.queue && currentMusicState.queue[index]) {
        const [item] = currentMusicState.queue.splice(index, 1);
        currentMusicState.queue.unshift(item);
        updateMusicUI(currentMusicState);
        musicNotify(`Puesta a sonar a continuación: ${item.title || 'Canción'}`, "success");
    }
    sendMusicCmd("playnext", { index });
}

function jumpMusicTrack(index) {
    if (currentMusicState && currentMusicState.queue && currentMusicState.queue[index]) {
        const [item] = currentMusicState.queue.splice(index, 1);
        currentMusicState.current_track = item;
        currentMusicState.is_playing = true;
        currentMusicState.is_paused = false;
        currentMusicState.position = 0;
        currentMusicState.duration = item.duration || 0;
        musicStateAt = performance.now();
        updateMusicUI(currentMusicState);
        musicNotify(`Reproduciendo ahora: ${item.title || 'Canción'}`, "success");
    }
    sendMusicCmd("playnext", { index, jump: true });
}

function moveMusicTrack(fromIndex, toIndex) {
    if (currentMusicState && currentMusicState.queue) {
        const q = currentMusicState.queue;
        if (fromIndex >= 0 && fromIndex < q.length && toIndex >= 0 && toIndex < q.length) {
            const [item] = q.splice(fromIndex, 1);
            q.splice(toIndex, 0, item);
            updateMusicUI(currentMusicState);
        }
    }
    sendMusicCmd("move", { from_index: fromIndex, to_index: toIndex });
}

let queueDraggedIdx = null;
function bindQueueDragAndDrop(container) {
    if (!container || container._dragBound) return;
    container._dragBound = true;

    container.addEventListener("dragstart", (e) => {
        const item = e.target.closest(".music-queue-item");
        if (item) {
            queueDraggedIdx = parseInt(item.getAttribute("data-queue-idx"), 10);
            musicQueueDragging = true;
            e.dataTransfer.effectAllowed = "move";
            e.dataTransfer.setData("text/plain", queueDraggedIdx.toString());
            item.style.opacity = "0.4";
        }
    });

    container.addEventListener("dragover", (e) => {
        e.preventDefault();
        e.dataTransfer.dropEffect = "move";
        const item = e.target.closest(".music-queue-item");
        if (item) {
            item.style.border = "1px solid var(--accent, #38bdf8)";
        }
    });

    container.addEventListener("dragleave", (e) => {
        const item = e.target.closest(".music-queue-item");
        if (item) {
            item.style.border = "";
        }
    });

    container.addEventListener("drop", (e) => {
        e.preventDefault();
        musicQueueDragging = false;
        const item = e.target.closest(".music-queue-item");
        if (item) {
            item.style.border = "";
            const targetIdx = parseInt(item.getAttribute("data-queue-idx"), 10);
            if (queueDraggedIdx !== null && !isNaN(targetIdx) && queueDraggedIdx !== targetIdx) {
                moveMusicTrack(queueDraggedIdx, targetIdx);
            }
        }
        queueDraggedIdx = null;
    });

    container.addEventListener("dragend", (e) => {
        musicQueueDragging = false;
        const item = e.target.closest(".music-queue-item");
        if (item) item.style.opacity = "1";
        container.querySelectorAll(".music-queue-item").forEach(el => el.style.border = "");
        queueDraggedIdx = null;
    });
}

document.addEventListener("click", (e) => {
    const dropdown = $("music-autocomplete-dropdown");
    const input = $("music-search-input");
    if (!dropdown || dropdown.classList.contains("hidden")) return;
    if (dropdown.contains(e.target) || (input && input.contains(e.target))) return;
    dropdown.classList.add("hidden");
    musicSelectedAutoIndex = -1;
});

// ==========================================
// EXPANDED SUITE: FAST RADIO, PLAYLISTS, LOTTERY & SECURITY AUDIT
// ==========================================

async function tuneRadioQuick(genre) {
    const select = $("music-radio-station");
    if (select) select.value = genre;
    musicNotify(`Sintonizando ${genre.toUpperCase()} 24/7...`, "info");
    await sendMusicCmd("radio", { station: genre });
}

async function loadCloudPlaylists() {
    if (!currentGuildId) return;
    const box = $("cloud-playlists-list");
    const badge = $("playlist-quota-badge");
    if (!box) return;
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/music/playlists`);
        if (!res.ok) return;
        const data = await res.json();
        if (badge) {
            badge.textContent = `${data.count} / ${data.max_playlists} Playlists ${data.is_premium ? '(⭐ Premium)' : '(Gratuito)'}`;
            badge.style.color = data.is_premium ? "#f59e0b" : "#38bdf8";
        }
        if (!data.playlists || !data.playlists.length) {
            box.innerHTML = `<div class="empty" style="grid-column:1/-1;padding:16px;">No tienes playlists guardadas en este servidor. ¡Guarda tu primera cola arriba!</div>`;
            return;
        }
        box.innerHTML = data.playlists.map(p => `
            <div class="panel glass" style="padding:14px;background:rgba(255,255,255,0.03);border-radius:10px;border:1px solid rgba(255,255,255,0.08);display:flex;flex-direction:column;justify-content:space-between;">
                <div>
                    <div style="font-weight:700;font-size:0.95rem;color:#f8fafc;margin-bottom:4px;display:flex;align-items:center;gap:6px;">
                        <i class="fas fa-music" style="color:#38bdf8;font-size:0.85rem;"></i>
                        <span class="truncate">${escapeHtml(p.name || "")}</span>
                    </div>
                    <div style="font-size:0.75rem;color:var(--muted);">${parseInt(p.track_count, 10) || 0} pistas · ${escapeHtml((p.created_at || "").slice(0, 10))}</div>
                </div>
                <div style="display:flex;gap:8px;margin-top:12px;">
                    <button class="btn btn-primary btn-sm" data-onclick="loadPlaylistTracks(${parseInt(p.id, 10)})" style="flex:1;background:#38bdf8;color:#000;font-weight:600;font-size:0.8rem;"><i class="fas fa-play"></i> Cargar</button>
                    <button class="btn btn-ghost btn-sm" data-onclick="deletePlaylist(${parseInt(p.id, 10)})" style="color:var(--danger);font-size:0.8rem;" title="Eliminar"><i class="fas fa-trash"></i></button>
                </div>
            </div>
        `).join("");
    } catch (e) {
        if (box) box.innerHTML = `<div class="empty" style="grid-column:1/-1;padding:16px;">Error al cargar playlists.</div>`;
    }
}

async function promptSaveCurrentPlaylist() {
    if (!currentGuildId) return;
    const { value: name } = await Swal.fire({
        title: "Guardar Cola como Playlist",
        input: "text",
        inputLabel: "Nombre de la playlist",
        inputPlaceholder: "Ej: Sesión Lo-Fi, Éxitos Verano...",
        showCancelButton: true,
        confirmButtonText: "Guardar",
        cancelButtonText: "Cancelar",
        background: "var(--panel-bg, #141821)",
        color: "#fff",
        confirmButtonColor: "#38bdf8"
    });
    if (!name || !name.trim()) return;
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/music/playlists`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name: name.trim() })
        });
        const d = await res.json();
        if (res.ok) {
            musicNotify(d.message || "Playlist guardada con éxito", "success");
            loadCloudPlaylists();
        } else {
            musicNotify(d.detail || "Error al guardar playlist", "error");
        }
    } catch (e) {
        musicNotify("Error de red al guardar playlist", "error");
    }
}

async function loadPlaylistTracks(playlistId) {
    if (!currentGuildId) return;
    try {
        musicNotify("Cargando pistas de la playlist...", "info");
        const res = await fetch(`/api/guilds/${currentGuildId}/music/playlists/${playlistId}/load`, {
            method: "POST"
        });
        const d = await res.json();
        if (res.ok) {
            musicNotify(d.message || "Canciones encoladas", d.pending ? "info" : "success");
            fetchMusicState(currentGuildId);
        } else {
            musicNotify(d.detail || "Error al cargar playlist", "error");
        }
    } catch (e) {
        musicNotify("Error al cargar playlist", "error");
    }
}

async function deletePlaylist(playlistId) {
    if (!currentGuildId) return;
    const confirm = await Swal.fire({
        title: "¿Eliminar playlist?",
        text: "Esta acción no se puede deshacer.",
        icon: "warning",
        showCancelButton: true,
        confirmButtonText: "Sí, eliminar",
        cancelButtonText: "Cancelar",
        background: "var(--panel-bg, #141821)",
        color: "#fff",
        confirmButtonColor: "#ef4444"
    });
    if (!confirm.isConfirmed) return;
    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/music/playlists/${playlistId}`, {
            method: "DELETE"
        });
        if (res.ok) {
            musicNotify("Playlist eliminada", "success");
            loadCloudPlaylists();
        } else {
            musicNotify("Error al eliminar", "error");
        }
    } catch (e) {
        musicNotify("Error de red", "error");
    }
}

function setMusicAiPrompt(text) {
    const input = document.getElementById("music-ai-prompt");
    if (input) {
        input.value = text;
        input.focus();
    }
}

async function triggerMusicAiSession() {
    if (!currentGuildId) {
        musicNotify("Selecciona un servidor primero", "warn");
        return;
    }
    const input = document.getElementById("music-ai-prompt");
    const prompt = input ? input.value.trim() : "";
    if (!prompt) {
        musicNotify("Escribe qué te apetece escuchar", "warn");
        return;
    }

    const btn = document.getElementById("btn-music-ai-generate");
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = `<i class="fas fa-spinner fa-spin"></i> Generando sesión IA...`;
    }

    musicNotify("El DJ IA está analizando tu petición y seleccionando los temas...", "info");

    try {
        const res = await fetch(`/api/guilds/${currentGuildId}/music/ai-session`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ prompt })
        });
        const d = await res.json();
        if (res.ok && d.status === "ok") {
            const title = d.session && d.session.session_title ? d.session.session_title : "Sesión IA";
            const count = d.session && d.session.tracks_count ? d.session.tracks_count : "15+";
            musicNotify(`🎧 Sesión "${title}" iniciada (${count} temas en cola)`, "success");
            if (input) input.value = "";
            if (typeof refreshMusicPlayer === "function") {
                await refreshMusicPlayer();
            }
        } else {
            const errDetail = d.detail || (d.session && d.session.error) || d.error || "No se pudo generar la sesión con IA.";
            if (res.status === 403 && typeof Swal !== "undefined") {
                Swal.fire({
                    icon: "info",
                    title: "Función Premium ⭐",
                    html: `<p>${htmlEscape(errDetail)}</p><p>Genera sesiones musicales completas de 15 a 30 temas y adapta el Autoplay automáticamente al estilo pedido.</p>`,
                    confirmButtonText: "Mejorar a Premium",
                    confirmButtonColor: "#f59e0b",
                    showCancelButton: true,
                    cancelButtonText: "Cerrar",
                    background: "var(--panel-bg, #141821)",
                    color: "#fff"
                }).then((r) => {
                    if (r.isConfirmed) window.open("https://dabot.davito.es", "_blank");
                });
            } else {
                musicNotify(errDetail, "error");
            }
        }
    } catch (err) {
        musicNotify(`Error al generar sesión IA: ${err.message || err}`, "error");
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = `<i class="fas fa-sparkles"></i> Iniciar Sesión con IA`;
        }
    }
}
