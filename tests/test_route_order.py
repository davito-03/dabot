"""Ninguna ruta de la API puede quedar tapada por otra registrada antes.

Las rutas de webapp/routers/* se incluyen al final de dashboard_server; si una
ruta anterior más genérica casara con la misma URL y método, la del router nunca
se ejecutaría. (FastAPI ≥ 0.140 registra cada router incluido como un único
_IncludedRouter: aquí se despliegan sus rutas.)
"""
import os
import re

os.environ.setdefault("DATABASE_PATH", "/tmp/test_route_order.db")
os.environ.setdefault("DISCORD_TOKEN", "mock_token")
os.environ.setdefault("SUPER_OWNER_ID", "1")
os.environ.setdefault("DISCORD_CLIENT_ID", "mock_client")
os.environ.setdefault("DISCORD_CLIENT_SECRET", "mock_secret")

from starlette.routing import Match, Route

import dashboard_server as ds


def _all_routes(routes):
    for r in routes:
        inner = getattr(r, "original_router", None)
        if inner is not None:
            yield from _all_routes(inner.routes)
        elif isinstance(r, Route):
            yield r


def _sample_path(path: str) -> str:
    return re.sub(r"\{[^}:]+(?::[^}]+)?\}", "123456789012345678", path)


def _handler_for(url: str, method: str):
    """Primera ruta (en orden efectivo de despacho) que atiende url+método."""
    scope = {"type": "http", "path": url, "method": method, "root_path": "", "headers": [], "query_string": b""}
    for candidate in _all_routes(ds.app.router.routes):
        match, _ = candidate.matches(scope)
        if match == Match.FULL:
            return candidate.endpoint
    return None


def test_router_routes_are_registered():
    routes = list(_all_routes(ds.app.router.routes))
    # 212 rutas antes de partir dashboard_server en routers (más las de health/status).
    assert len(routes) >= 212, len(routes)


def test_every_route_is_reachable():
    shadowed = []
    for route in _all_routes(ds.app.router.routes):
        url = _sample_path(route.path)
        for method in sorted(route.methods or {"GET"}):
            if method == "HEAD":
                continue
            handler = _handler_for(url, method)
            if handler is not route.endpoint:
                shadowed.append(f"{method} {route.path} -> {getattr(handler, '__qualname__', handler)}")
    assert shadowed == []


def test_no_duplicate_routes():
    seen, dups = set(), []
    for r in _all_routes(ds.app.router.routes):
        for m in r.methods or ():
            if (m, r.path) in seen:
                dups.append(f"{m} {r.path}")
            seen.add((m, r.path))
    assert dups == []
