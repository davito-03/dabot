// Envía a Dabot los errores de JavaScript de esta página (se publican en el canal
// de errores del staff). Se carga el primero para capturar también los errores de
// sintaxis de los scripts que vienen después.
(function () {
    "use strict";
    var MAX_REPORTS = 5;
    var sent = 0;
    var seen = {};

    function csrf() {
        var m = document.cookie.match(/(?:^|;\s*)csrf_token=([^;]+)/);
        return m ? m[1] : "";
    }

    function ignored(msg, src) {
        if (!msg || msg === "Script error." || msg === "Script error") return true; // scripts de otro origen
        if (/^(chrome|moz|safari)-extension:|^webkit-masked-url:/i.test(src || "")) return true;
        if (/ResizeObserver loop/i.test(msg)) return true;
        return false;
    }

    function report(kind, msg, src, line, col, stack) {
        msg = String(msg || "").slice(0, 500);
        src = String(src || "").slice(0, 300);
        if (ignored(msg, src) || sent >= MAX_REPORTS) return;
        var key = kind + "|" + msg + "|" + src + "|" + line;
        if (seen[key]) return;
        seen[key] = 1;
        sent += 1;
        try {
            fetch("/api/client-errors", {
                method: "POST",
                keepalive: true,
                credentials: "same-origin",
                headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf() },
                body: JSON.stringify({
                    kind: kind,
                    message: msg,
                    source: src,
                    line: Number(line) || 0,
                    column: Number(col) || 0,
                    stack: String(stack || "").slice(0, 1500),
                    page: (location.pathname + location.search).slice(0, 300),
                }),
            }).catch(function () {});
        } catch (e) { /* nunca romper la página por reportar */ }
    }

    window.addEventListener("error", function (ev) {
        // Los errores de carga de <img>/<link> no traen mensaje: no son de JS.
        if (!ev || ev.message === undefined) return;
        report("error", ev.message, ev.filename, ev.lineno, ev.colno, ev.error && ev.error.stack);
    });

    window.addEventListener("unhandledrejection", function (ev) {
        var r = ev && ev.reason;
        var msg = r && r.message ? r.message : String(r);
        // Fallos de red (sin conexión, petición cancelada al cambiar de página) no son bugs.
        if (/Failed to fetch|NetworkError|Load failed|AbortError|The operation was aborted/i.test(msg)) return;
        report("unhandledrejection", msg, "", 0, 0, r && r.stack);
    });
})();
