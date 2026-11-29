#!/usr/bin/env python3
"""Comprueba la sintaxis de todo el JavaScript del panel (ficheros y <script> inline).

Un error de sintaxis en un .js hace que el navegador no ejecute el fichero entero
(así estuvo rota la dashboard del 7 al 9 de noviembre de 2026). Necesita `node`.

Uso: python3 scripts/check_js.py [raíz del repo]   → sale con 1 si hay errores.
"""
from __future__ import annotations

import pathlib
import re
import shutil
import subprocess
import sys

INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)([^>]*)>([\s\S]*?)</script>", re.I)
# new Function() parsea sin ejecutar; los módulos ES no aplican aquí.
NODE_CHECK = 'try{new Function(require("fs").readFileSync(0,"utf8"))}catch(e){console.error(e.message);process.exit(1)}'


def _check(code: str, node: str) -> str | None:
    res = subprocess.run([node, "-e", NODE_CHECK], input=code, capture_output=True, text=True, timeout=30)
    if res.returncode:
        return (res.stderr or res.stdout).strip().splitlines()[-1] if (res.stderr or res.stdout) else "error"
    return None


def find_errors(root: pathlib.Path) -> list[str]:
    node = shutil.which("node")
    if not node:
        raise RuntimeError("node no está instalado")
    errors: list[str] = []
    files = sorted((root / "static" / "js").rglob("*.js")) + [root / "static" / "sw.js"]
    for f in files:
        if f.exists() and (err := _check(f.read_text(encoding="utf-8"), node)):
            errors.append(f"{f.relative_to(root)}: {err}")
    for f in sorted((root / "templates").glob("*.html")):
        html = f.read_text(encoding="utf-8")
        for m in INLINE_SCRIPT.finditer(html):
            attrs, code = m.group(1), m.group(2)
            if "json" in attrs.lower() or not code.strip():
                continue
            if err := _check(code, node):
                line = html.count("\n", 0, m.start()) + 1
                errors.append(f"{f.relative_to(root)}:{line} (<script> inline): {err}")
    return errors


def main() -> int:
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent.parent)
    errors = find_errors(root)
    for e in errors:
        print("JS ERROR", e)
    print(f"check_js: {'OK' if not errors else str(len(errors)) + ' errores'}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
