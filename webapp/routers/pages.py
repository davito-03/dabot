"""Páginas HTML del sitio (con nonce de CSP) y ficheros de la PWA.

Movido desde dashboard_server.py. Lo que sigue en el núcleo se usa como core.NOMBRE
(se resuelve en cada llamada, así que los monkeypatch de los tests siguen valiendo).
"""
import os
import re
import secrets
import sqlite3
from fastapi import Cookie, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from utils.helpers import invite_url
from fastapi import APIRouter

import dashboard_server as core

router = APIRouter()

def _require_super(user):
    if not user or user.get("user_id") != core.SUPER_OWNER_ID:
        raise HTTPException(status_code=403, detail="Acceso denegado: solo el superusuario.")


# La CSP no permite JavaScript inline sin nonce. Cada respuesta HTML genera uno y
# lo pone en sus <script>; los handlers on*= ya no existen (static/js/actions.js).
_SCRIPT_OPEN = re.compile(r"<script(?=[\s>])", re.I)


_template_cache: dict[str, tuple[float, str]] = {}


def _csp_nonce(request: Request) -> str:
    nonce = getattr(request.state, "csp_nonce", None)
    if not nonce:
        nonce = secrets.token_urlsafe(18)
        request.state.csp_nonce = nonce
    return nonce


def _with_nonce(html_text: str, request: Request) -> str:
    nonce = _csp_nonce(request)
    return _SCRIPT_OPEN.sub(f'<script nonce="{nonce}"', html_text)


def render_page(request: Request, name: str, status_code: int = 200) -> HTMLResponse:
    path = os.path.join("templates", name)
    mtime = os.path.getmtime(path)
    cached = _template_cache.get(path)
    if not cached or cached[0] != mtime:
        with open(path, encoding="utf-8") as f:
            cached = (mtime, f.read())
        _template_cache[path] = cached
    return HTMLResponse(_with_nonce(cached[1], request), status_code=status_code)


@router.get("/", response_class=HTMLResponse)
def home_page(request: Request):
    return render_page(request, "index.html")


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard_page(request: Request, session_id: str = Cookie(None)):
    if not session_id:
        return RedirectResponse("/login")
    return render_page(request, "dashboard.html")


@router.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request, session_id: str = Cookie(None), db: sqlite3.Connection = Depends(core.get_db)):
    if not session_id:
        return RedirectResponse("/login")
    try:
        user = await core.get_current_user(session_id, db)
        _require_super(user)
    except Exception:
        return RedirectResponse("/dashboard")
    return render_page(request, "admin.html")


@router.get("/dashboard/admin")
def dashboard_admin_redirect():
    return RedirectResponse("/admin")


@router.get("/help", response_class=HTMLResponse)
def help_page(request: Request):
    return render_page(request, "help.html")


@router.get("/commands", response_class=HTMLResponse)
def commands_page(request: Request):
    return render_page(request, "help.html")


@router.get("/comandos", response_class=HTMLResponse)
def comandos_page(request: Request):
    return render_page(request, "help.html")


@router.get("/comunidad")
def comunidad_page():
    return RedirectResponse("/servers", status_code=307)


@router.get("/servers", response_class=HTMLResponse)
def servers_page(request: Request):
    return render_page(request, "servers.html")


@router.get("/niveles")
def niveles_page():
    return RedirectResponse("/cuenta", status_code=307)


@router.get("/normas")
def normas_page():
    return RedirectResponse("/terms", status_code=307)


@router.get("/manifest.json")
def pwa_manifest():
    return FileResponse("static/manifest.json", media_type="application/manifest+json")


@router.get("/sw.js")
def pwa_service_worker():
    resp = FileResponse("static/sw.js", media_type="application/javascript")
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp


@router.get("/cuenta", response_class=HTMLResponse)
def cuenta_page(request: Request, session_id: str = Cookie(None)):
    if not session_id:
        return RedirectResponse("/login")
    return render_page(request, "cuenta.html")


@router.get("/premium", response_class=HTMLResponse)
def premium_page(request: Request):
    return render_page(request, "premium.html")


@router.get("/privacy", response_class=HTMLResponse)
def privacy_page(request: Request):
    return render_page(request, "privacy.html")


@router.get("/cookies", response_class=HTMLResponse)
def cookies_page(request: Request):
    return render_page(request, "cookies.html")


@router.get("/terms", response_class=HTMLResponse)
def terms_page(request: Request):
    return render_page(request, "terms.html")


@router.get("/invite")
def invite_redirect():
    if not core.DISCORD_CLIENT_ID:
        raise HTTPException(status_code=500, detail="Client ID no configurado")
    return RedirectResponse(invite_url(core.DISCORD_CLIENT_ID))


@router.get("/favicon.ico")
def favicon():
    return RedirectResponse("https://davito.es/media/dabot.png")
