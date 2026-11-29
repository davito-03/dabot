// Despachador de eventos sin JavaScript inline.
//
// En vez de un handler inline (atributo on + click) el HTML lleva data-onclick="fn('x', this)".
// Este fichero escucha los eventos en document, lee ese atributo y lo interpreta
// con un mini-parser: llamadas, propiedades, literales, this/event, comparaciones,
// ternario, if y asignaciones a propiedades. NUNCA usa eval ni new Function, así
// que la política CSP puede prohibir el JavaScript inline ('unsafe-inline') y un
// texto colado en un argumento solo puede ser otro literal, nunca código.
//
// Las funciones se buscan en window: deben declararse con `function nombre()` o
// asignarse a window.nombre (las `const`/`let` de nivel superior no están en window).
(function () {
    "use strict";

    var EVENTS = ["click", "change", "input", "keydown", "submit"];
    var cache = new Map();

    // ------------------------------------------------------------------ tokenizer
    function tokenize(src) {
        var toks = [];
        var i = 0;
        while (i < src.length) {
            var c = src[i];
            if (/\s/.test(c)) { i++; continue; }
            if (c === "'" || c === '"') {
                var q = c, out = "";
                i++;
                while (i < src.length && src[i] !== q) {
                    if (src[i] === "\\" && i + 1 < src.length) {
                        var n = src[i + 1];
                        if (n === "u" && /^[0-9a-fA-F]{4}$/.test(src.substr(i + 2, 4))) {
                            out += String.fromCharCode(parseInt(src.substr(i + 2, 4), 16)); i += 6; continue;
                        }
                        out += ({ n: "\n", t: "\t", r: "\r", b: "\b", f: "\f", "0": "\0" })[n] || n;
                        i += 2; continue;
                    }
                    out += src[i++];
                }
                if (src[i] !== q) throw new Error("cadena sin cerrar");
                i++;
                toks.push({ t: "str", v: out });
                continue;
            }
            var num = /^\d+(\.\d+)?/.exec(src.slice(i));
            if (num) { toks.push({ t: "num", v: parseFloat(num[0]) }); i += num[0].length; continue; }
            var id = /^[A-Za-z_$][\w$]*/.exec(src.slice(i));
            if (id) { toks.push({ t: "id", v: id[0] }); i += id[0].length; continue; }
            var op = /^(===|!==|==|!=|&&|\|\||[().,;:?{}=!-])/.exec(src.slice(i));
            if (op) { toks.push({ t: "op", v: op[0] }); i += op[0].length; continue; }
            throw new Error("carácter no soportado: " + c);
        }
        return toks;
    }

    // ------------------------------------------------------------------ parser -> AST
    function parse(src) {
        var toks = tokenize(src), p = 0;
        function peek(v) { var t = toks[p]; return t && (v === undefined || t.v === v) ? t : null; }
        function eat(v) {
            var t = toks[p];
            if (!t || (v !== undefined && t.v !== v)) throw new Error("se esperaba " + (v || "algo") + (t ? " y llegó " + t.v : ""));
            p++; return t;
        }
        function program() {
            var body = [];
            while (p < toks.length) {
                if (peek(";")) { p++; continue; }
                body.push(statement());
            }
            return body;
        }
        function statement() {
            if (peek("if") && toks[p].t === "id") {
                eat("if"); eat("("); var test = expr(); eat(")");
                return { k: "if", test: test, then: statement() };
            }
            if (peek("return") && toks[p].t === "id") { eat("return"); return { k: "return", v: p < toks.length && !peek(";") ? expr() : null }; }
            var e = expr();
            if (peek("=")) {
                eat("=");
                if (e.k !== "member") throw new Error("solo se puede asignar a propiedades");
                return { k: "assign", target: e, v: expr() };
            }
            return { k: "expr", v: e };
        }
        function expr() { return ternary(); }
        function ternary() {
            var test = or();
            if (peek("?")) { eat("?"); var a = expr(); eat(":"); var b = expr(); return { k: "cond", test: test, a: a, b: b }; }
            return test;
        }
        function or() { var l = and(); while (peek("||")) { eat(); l = { k: "or", l: l, r: and() }; } return l; }
        function and() { var l = eq(); while (peek("&&")) { eat(); l = { k: "and", l: l, r: eq() }; } return l; }
        function eq() {
            var l = unary();
            while (peek("===") || peek("!==") || peek("==") || peek("!=")) { var o = eat().v; l = { k: "cmp", o: o, l: l, r: unary() }; }
            return l;
        }
        function unary() {
            if (peek("!")) { eat(); return { k: "not", v: unary() }; }
            if (peek("-")) { eat(); var n = eat(); if (n.t !== "num") throw new Error("número esperado"); return { k: "lit", v: -n.v }; }
            return postfix();
        }
        function postfix() {
            var e = primary();
            for (;;) {
                if (peek(".")) { eat(); var name = eat(); if (name.t !== "id") throw new Error("propiedad esperada"); e = { k: "member", obj: e, name: name.v }; }
                else if (peek("(")) { eat(); var args = []; if (!peek(")")) { do { args.push(expr()); } while (peek(",") && eat(",")); } eat(")"); e = { k: "call", fn: e, args: args }; }
                else return e;
            }
        }
        function primary() {
            var t = eat();
            if (t.t === "str" || t.t === "num") return { k: "lit", v: t.v };
            if (t.t === "op" && t.v === "(") { var e = expr(); eat(")"); return e; }
            if (t.t === "op" && t.v === "{") {
                var props = [];
                if (!peek("}")) {
                    do {
                        var key = eat(); if (key.t !== "id" && key.t !== "str") throw new Error("clave esperada");
                        eat(":"); props.push([key.v, expr()]);
                    } while (peek(",") && eat(","));
                }
                eat("}"); return { k: "obj", props: props };
            }
            if (t.t === "id") {
                if (t.v === "true") return { k: "lit", v: true };
                if (t.v === "false") return { k: "lit", v: false };
                if (t.v === "null") return { k: "lit", v: null };
                if (t.v === "undefined") return { k: "lit", v: undefined };
                return { k: "name", v: t.v };
            }
            throw new Error("expresión no soportada: " + t.v);
        }
        return program();
    }

    // ------------------------------------------------------------------ evaluator
    var FORBIDDEN = { __proto__: 1, prototype: 1, constructor: 1 };
    function evaluate(node, ctx) {
        switch (node.k) {
            case "lit": return node.v;
            case "name":
                if (node.v === "this") return ctx.self;
                if (node.v === "event") return ctx.event;
                if (!(node.v in window)) throw new Error(node.v + " no está definido en window");
                return window[node.v];
            case "member": {
                if (FORBIDDEN[node.name]) throw new Error("propiedad prohibida");
                var o = evaluate(node.obj, ctx);
                return o == null ? undefined : o[node.name];
            }
            case "call": {
                var recv = undefined, fn;
                if (node.fn.k === "member") {
                    if (FORBIDDEN[node.fn.name]) throw new Error("propiedad prohibida");
                    recv = evaluate(node.fn.obj, ctx);
                    fn = recv == null ? undefined : recv[node.fn.name];
                } else {
                    fn = evaluate(node.fn, ctx);
                }
                if (typeof fn !== "function") throw new Error("no es una función");
                if (fn === window.eval || fn === Function || fn === window.setTimeout || fn === window.setInterval) throw new Error("función prohibida");
                var args = node.args.map(function (a) { return evaluate(a, ctx); });
                return fn.apply(recv, args);
            }
            case "obj": {
                var out = {};
                node.props.forEach(function (kv) { if (!FORBIDDEN[kv[0]]) out[kv[0]] = evaluate(kv[1], ctx); });
                return out;
            }
            case "cmp": {
                var l = evaluate(node.l, ctx), r = evaluate(node.r, ctx);
                return node.o === "===" ? l === r : node.o === "!==" ? l !== r : node.o === "==" ? l == r : l != r; // eslint-disable-line eqeqeq
            }
            case "and": return evaluate(node.l, ctx) && evaluate(node.r, ctx);
            case "or": return evaluate(node.l, ctx) || evaluate(node.r, ctx);
            case "not": return !evaluate(node.v, ctx);
            case "cond": return evaluate(node.test, ctx) ? evaluate(node.a, ctx) : evaluate(node.b, ctx);
        }
        throw new Error("nodo desconocido " + node.k);
    }

    function run(body, ctx) {
        for (var i = 0; i < body.length; i++) {
            var st = body[i];
            if (st.k === "expr") evaluate(st.v, ctx);
            else if (st.k === "assign") {
                if (FORBIDDEN[st.target.name] || /^on/i.test(st.target.name) && st.target.name !== "onerror") throw new Error("asignación prohibida");
                var obj = evaluate(st.target.obj, ctx);
                if (obj != null) obj[st.target.name] = evaluate(st.v, ctx);
            } else if (st.k === "if") {
                if (evaluate(st.test, ctx)) { var r = run([st.then], ctx); if (r && r.ret) return r; }
            } else if (st.k === "return") {
                return { ret: true, v: st.v ? evaluate(st.v, ctx) : undefined };
            }
        }
        return null;
    }

    function execute(el, attr, event, srcOverride) {
        var src = srcOverride || el.getAttribute(attr);
        if (!src) return;
        var body = cache.get(src);
        try {
            if (!body) { body = parse(src); cache.set(src, body); }
            var r = run(body, { self: el, event: event });
            if (r && r.ret && r.v === false && event) event.preventDefault();
            if (r && r.v && typeof r.v.then === "function") r.v.catch(report(attr, src));
        } catch (err) {
            report(attr, src)(err);
        }
    }

    function report(attr, src) {
        return function (err) {
            // Vuelve a lanzarlo fuera de este handler para que lo recoja error-reporter.js
            var e = new Error("[" + attr + "] " + (err && err.message ? err.message : err) + " — " + src.slice(0, 160));
            if (err && err.stack) e.stack = err.stack;
            setTimeout(function () { throw e; });
        };
    }

    // Recorre desde el objetivo hacia arriba, como harían los handlers inline,
    // respetando stopPropagation().
    function dispatch(event) {
        var attr = "data-on" + event.type;
        var node = event.target && event.target.nodeType === 1 ? event.target : event.target && event.target.parentElement;
        while (node && node !== document) {
            if (node.hasAttribute && node.hasAttribute(attr)) {
                execute(node, attr, event);
                if (event.cancelBubble) break;
            }
            node = node.parentElement;
        }
    }

    EVENTS.forEach(function (type) { document.addEventListener(type, dispatch); });

    // error no burbujea: se captura en fase de captura (imágenes con fallback).
    document.addEventListener("error", function (event) {
        var el = event.target;
        if (!el || el.nodeType !== 1 || !el.hasAttribute("data-onerror")) return;
        var src = el.getAttribute("data-onerror");
        el.removeAttribute("data-onerror"); // como onerror=null: evita bucles si el fallback también falla
        execute(el, "data-onerror", event, src);
    }, true);

    // Expuesto para pruebas.
    window.DabotActions = { parse: parse, run: function (src, self, event) { return run(parse(src), { self: self, event: event }); } };
})();
