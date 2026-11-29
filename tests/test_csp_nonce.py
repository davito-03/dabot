import os
import re

os.environ.setdefault("DATABASE_PATH", "/tmp/test_csp.db")
os.environ.setdefault("DISCORD_TOKEN", "mock_token")
os.environ.setdefault("SUPER_OWNER_ID", "1")
os.environ.setdefault("DISCORD_CLIENT_ID", "mock_client")
os.environ.setdefault("DISCORD_CLIENT_SECRET", "mock_secret")

import pytest
from fastapi.testclient import TestClient

import dashboard_server as ds

client = TestClient(ds.app)


@pytest.mark.parametrize("path", ["/", "/servers", "/help", "/premium", "/privacy", "/cookies", "/terms"])
def test_pages_use_nonce_and_strict_csp(path):
    res = client.get(path)
    assert res.status_code == 200
    csp = res.headers["content-security-policy"]
    script_src = re.search(r"script-src ([^;]+);", csp).group(1)
    assert "'unsafe-inline'" not in script_src
    nonce = re.search(r"'nonce-([^']+)'", script_src).group(1)
    tags = re.findall(r"<script\b[^>]*>", res.text)
    assert tags and all(f'nonce="{nonce}"' in t for t in tags)
    assert "script-src-attr 'none'" in csp


def test_nonce_changes_per_request():
    a = re.search(r"'nonce-([^']+)'", client.get("/").headers["content-security-policy"]).group(1)
    b = re.search(r"'nonce-([^']+)'", client.get("/").headers["content-security-policy"]).group(1)
    assert a != b


def test_transcript_sanitizer_strips_scripts_and_handlers():
    from starlette.requests import Request

    req = Request({"type": "http", "headers": [], "state": {}})
    html = '<html><body><span class="spoiler" onclick="this.classList.toggle(\'revealed\')">x</span><script>alert(1)</script><img src=x onerror="alert(2)"></body></html>'
    out = ds.render_transcript(req, html).body.decode()
    assert "alert(" not in out and "onclick" not in out and "onerror" not in out
    assert f'nonce="{req.state.csp_nonce}"' in out and ".spoiler" in out


def test_json_responses_have_no_nonce():
    csp = client.get("/healthz").headers.get("content-security-policy", "")
    assert "'nonce-" not in csp
