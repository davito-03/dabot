#!/usr/bin/env node
// Comprueba los atributos data-on* del panel:
//  1. que static/js/actions.js sabe parsearlos (no hay JS inline que no entienda);
//  2. que cada función a la que llaman está en window (function nombre() o window.nombre =).
// Uso: node scripts/check_handlers.js [raíz]   → sale con 1 si hay problemas.
"use strict";
const fs = require("fs");
const path = require("path");

const root = process.argv[2] || path.resolve(__dirname, "..");
global.window = global;
global.document = { addEventListener() {} };
require(path.join(root, "static/js/actions.js"));
const { parse } = window.DabotActions;

const BUILTINS = new Set(["this", "event", "document", "window", "navigator", "location", "console", "confirm", "alert", "history"]);
const sources = [
  ...fs.readdirSync(path.join(root, "static/js"), { recursive: true }).filter(f => f.endsWith(".js")).map(f => path.join(root, "static/js", f)),
  ...fs.readdirSync(path.join(root, "templates")).filter(f => f.endsWith(".html")).map(f => path.join(root, "templates", f)),
];

// Nombres accesibles desde window: declaraciones de función y asignaciones explícitas.
const globals = new Set();
for (const f of sources) {
  const s = fs.readFileSync(f, "utf8");
  for (const m of s.matchAll(/^\s*(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(/gm)) globals.add(m[1]);
  for (const m of s.matchAll(/window\.([A-Za-z_$][\w$]*)\s*=(?!=)/g)) globals.add(m[1]);
  for (const m of s.matchAll(/^var\s+([A-Za-z_$][\w$]*)/gm)) globals.add(m[1]);
}

const ATTR = /data-on(click|change|input|keydown|submit|error)=(["'])([\s\S]*?)\2/g;
const problems = [];
function roots(node, out) {
  if (!node || typeof node !== "object") return;
  if (node.k === "name") out.add(node.v);
  for (const v of Object.values(node)) {
    if (Array.isArray(v)) v.forEach(x => (Array.isArray(x) ? x.forEach(y => roots(y, out)) : roots(x, out)));
    else if (v && typeof v === "object") roots(v, out);
  }
}
for (const f of sources) {
  if (f.endsWith("actions.js")) continue;
  const s = fs.readFileSync(f, "utf8");
  for (const m of s.matchAll(ATTR)) {
    // ${...} se rellena en tiempo de ejecución: lo sustituimos por un número.
    let code = m[3].replace(/\$\{(?:[^{}]|\{[^{}]*\})*\}/g, "0");
    code = code.replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, "&");
    const line = s.slice(0, m.index).split("\n").length;
    const where = `${path.relative(root, f)}:${line}`;
    let ast;
    try { ast = parse(code); } catch (e) { problems.push(`${where} no se puede parsear (${e.message}): ${m[3].slice(0, 120)}`); continue; }
    const names = new Set();
    ast.forEach(st => roots(st, names));
    for (const n of names) if (!BUILTINS.has(n) && !globals.has(n)) problems.push(`${where} usa ${n}, que no está en window`);
  }
}
for (const p of problems) console.log("HANDLER", p);
console.log(`check_handlers: ${problems.length ? problems.length + " problemas" : "OK"}`);
process.exit(problems.length ? 1 : 0);
