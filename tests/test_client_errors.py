import os

os.environ.setdefault("DATABASE_PATH", "/tmp/test_client_errors.db")
os.environ.setdefault("DISCORD_TOKEN", "mock_token")
os.environ.setdefault("SUPER_OWNER_ID", "1")
os.environ.setdefault("DISCORD_CLIENT_ID", "mock_client")
os.environ.setdefault("DISCORD_CLIENT_SECRET", "mock_secret")

import pytest
from fastapi.testclient import TestClient

import dashboard_server as ds
from webapp.routers import client_errors as ce


@pytest.fixture
def sent(monkeypatch):
    ce._client_err_seen.clear()
    ce._client_err_ip_hits.clear()
    ce._client_err_sent.clear()
    out = []

    async def fake_send(report):
        out.append(report)

    monkeypatch.setattr(ce, "_send_client_error", fake_send)
    # El TestClient no es un proxy de confianza: simulamos la IP real de Cloudflare.
    monkeypatch.setattr(ds.alt_intel, "client_ip", lambda headers, fallback="": headers.get("cf-connecting-ip") or fallback)
    return out


def _post(client, ip, **body):
    payload = {"message": "TypeError: x is undefined", "source": "/static/js/dashboard.js", "line": 10, "page": "/dashboard"}
    payload.update(body)
    return client.post(
        "/api/client-errors", json=payload,
        cookies={"csrf_token": "c"}, headers={"X-CSRF-Token": "c", "CF-Connecting-IP": ip},
    )


def test_report_is_forwarded_once(sent):
    client = TestClient(ds.app)
    assert _post(client, "1.1.1.1").status_code == 204
    assert _post(client, "1.1.1.1").status_code == 204  # duplicado
    assert len(sent) == 1
    assert sent[0]["message"].startswith("TypeError")
    assert sent[0]["who"] == "anónimo"


def test_per_ip_rate_limit(sent):
    client = TestClient(ds.app)
    for i in range(15):
        _post(client, "2.2.2.2", line=i + 1)
    assert len(sent) == 10
    _post(client, "3.3.3.3", line=999)
    assert len(sent) == 11


def test_requires_csrf_and_validates(sent):
    client = TestClient(ds.app)
    assert client.post("/api/client-errors", json={"message": "x"}).status_code == 403
    assert _post(client, "4.4.4.4", message="").status_code == 422
    assert _post(client, "4.4.4.4", message="a" * 600).status_code == 422
    assert sent == []


def test_codeblock_cannot_break_out():
    assert "```" not in ce._codeblock("hola ``` @everyone", 100)[3:-3]
