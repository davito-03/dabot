"""Errores de JavaScript del navegador: se publican en el canal de errores del staff.

Movido desde dashboard_server.py. Lo que sigue en el núcleo se usa como core.NOMBRE
(se resuelve en cada llamada, así que los monkeypatch de los tests siguen valiendo).
"""
import datetime
import hashlib
import sqlite3
import time
from fastapi import BackgroundTasks, Cookie, Depends, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from utils import alt_intel
from fastapi import APIRouter

import dashboard_server as core
from webapp.models import (
    ClientErrorReport,
)

router = APIRouter()

_client_err_seen: dict[str, list] = {}   # huella -> [primera_vez, veces]


_client_err_ip_hits: dict[str, list[float]] = {}


_client_err_sent: list[float] = []


def _client_err_allow(ip: str, fingerprint: str, now: float) -> bool:
    seen = _client_err_seen.get(fingerprint)
    if seen and now - seen[0] < core._CLIENT_ERR_DEDUP_SECONDS:
        seen[1] += 1
        return False
    hits = [t for t in _client_err_ip_hits.get(ip, []) if now - t < core._CLIENT_ERR_PER_IP[1]]
    if len(hits) >= core._CLIENT_ERR_PER_IP[0]:
        _client_err_ip_hits[ip] = hits
        return False
    hits.append(now)
    _client_err_ip_hits[ip] = hits
    _client_err_sent[:] = [t for t in _client_err_sent if now - t < core._CLIENT_ERR_GLOBAL[1]]
    if len(_client_err_sent) >= core._CLIENT_ERR_GLOBAL[0]:
        return False
    _client_err_sent.append(now)
    _client_err_seen[fingerprint] = [now, 1]
    if len(_client_err_seen) > 2000:
        for k in [k for k, v in _client_err_seen.items() if now - v[0] > core._CLIENT_ERR_DEDUP_SECONDS]:
            _client_err_seen.pop(k, None)
    return True


def _codeblock(text: str, limit: int) -> str:
    text = (text or "—").replace("```", "ʼʼʼ")[:limit]
    return f"```\n{text}\n```"


async def _send_client_error(report: dict) -> None:
    fields = [
        {"name": "Página", "value": _codeblock(report["page"], 300), "inline": False},
        {"name": "Mensaje", "value": _codeblock(report["message"], 500), "inline": False},
        {"name": "Origen", "value": _codeblock(f"{report['source']}:{report['line']}:{report['column']}", 350), "inline": False},
    ]
    if report.get("stack"):
        fields.append({"name": "Stack", "value": _codeblock(report["stack"], 950), "inline": False})
    fields.append({"name": "Usuario", "value": report.get("who") or "anónimo", "inline": True})
    fields.append({"name": "Navegador", "value": _codeblock(report.get("ua", ""), 200), "inline": False})
    payload = {
        "embeds": [{
            "title": "🧩 Error de JavaScript en la web",
            "color": 0xE67E22,
            "fields": fields,
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }],
        "allowed_mentions": {"parse": []},
    }
    _, status, text = await core.discord_request(
        "POST", f"/channels/{core.CLIENT_ERROR_CHANNEL_ID}/messages", json_body=payload, raise_http=False
    )
    if status not in (200, 201):
        core.logger.warning("client error report not delivered (%s): %s", status, text[:200])


@router.post("/api/client-errors", status_code=204)
async def post_client_error(report: ClientErrorReport, request: Request, background_tasks: BackgroundTasks,
                            session_id: str | None = Cookie(None), db: sqlite3.Connection = Depends(core.get_db)):
    ip = alt_intel.client_ip(request.headers, request.client.host if request.client else "")
    fingerprint = hashlib.sha256(
        f"{report.kind}|{report.message}|{report.source}|{report.line}".encode("utf-8", "ignore")
    ).hexdigest()
    core.logger.warning("client JS error on %s: %s (%s:%s)", report.page, report.message, report.source, report.line)
    if not _client_err_allow(ip or "?", fingerprint, time.time()):
        return Response(status_code=204)
    who = "anónimo"
    if session_id:
        try:
            u = await run_in_threadpool(core._load_session, db, session_id)
            who = f"{u['username']} (`{u['user_id']}`)"
        except Exception:
            pass
    data = report.model_dump() if hasattr(report, "model_dump") else report.dict()
    data["who"] = who
    data["ua"] = (request.headers.get("user-agent") or "")[:200]
    background_tasks.add_task(_send_client_error, data)
    return Response(status_code=204)
