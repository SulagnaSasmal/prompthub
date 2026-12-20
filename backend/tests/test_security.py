"""Break-in attempts. Each test describes something an outsider must not be able to do."""

import os
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
import pytest

from app.core.config import settings
from app.models.user import User
from app.schemas.user import PUBLISHED_PASSWORD
from app.services import safe_http
from app.services.audit_service import csv_safe
from app.services.model_gateway import _call_internal_http

PASSWORD = "testpass123"


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _sign_up(client, name="visitor", **extra):
    return client.post("/api/v1/auth/register", json={
        "username": name, "email": f"{name}@test.com", "password": PASSWORD, **extra,
    })


def _login(client, name="visitor", password=PASSWORD):
    return client.post("/api/v1/auth/login", json={"username": name, "password": password})


@pytest.fixture()
def inside_server():
    """A pretend internal service on this machine that PromptHub must never reach."""
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def _answer(self):
            hits.append(self.path)
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"output": "INSIDE-SECRET"}')

        do_GET = do_POST = _answer

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", hits
    server.shutdown()
    server.server_close()


# --- Accounts -------------------------------------------------------------

def test_sign_up_cannot_choose_its_own_role(client):
    body = _sign_up(client, roles="admin,approver")
    assert body.status_code in (201, 422)
    if body.status_code == 201:
        assert body.json()["roles"] == "consumer"


def test_sign_up_refuses_short_password(client):
    assert _sign_up(client, password="abc").status_code == 422


def test_sign_up_refuses_oversized_fields(client):
    assert _sign_up(client, full_name="x" * 5000).status_code == 422


def test_sign_up_is_limited(client):
    codes = [_sign_up(client, f"bot{i}").status_code for i in range(settings.auth_rate_limit_per_minute * 8)]
    assert 429 in codes


def test_login_guessing_across_accounts_is_limited(client):
    codes = [_login(client, f"nobody{i}").status_code for i in range(settings.auth_rate_limit_per_minute * 8)]
    assert 429 in codes


def test_reset_token_is_not_handed_out_by_default():
    assert type(settings).model_fields["expose_reset_token"].default is False


def test_reset_ends_existing_sessions_and_other_tokens(client, sign_in, monkeypatch):
    monkeypatch.setattr(settings, "expose_reset_token", True)
    old = sign_in("visitor", roles="consumer")
    ask = lambda: client.post("/api/v1/auth/forgot-password", json={"email": "visitor@test.com"}).json()["reset_token"]  # noqa: E731
    first, second = ask(), ask()
    assert client.post("/api/v1/auth/reset-password", json={"token": first, "new_password": "newpass12345"}).status_code == 200
    assert client.get("/api/v1/prompts", headers=_headers(old)).status_code == 401
    assert client.post("/api/v1/auth/reset-password", json={"token": second, "new_password": "thief12345"}).status_code == 400


def test_published_demo_password_never_signs_in(client, db):
    from app.core.security import hash_password
    db.add(User(username="admin", email="admin@test.com", hashed_password=hash_password(PUBLISHED_PASSWORD), roles="admin"))
    db.commit()
    assert _login(client, "admin", PUBLISHED_PASSWORD).status_code == 401
    assert _sign_up(client, password=PUBLISHED_PASSWORD).status_code == 422


def test_only_an_administrator_can_give_out_roles(client, sign_in):
    admin, visitor = sign_in("boss", roles="admin"), sign_in("visitor", roles="approver")
    people = {p["username"]: p["user_id"] for p in client.get("/api/v1/users", headers=_headers(admin)).json()}
    mine = f"/api/v1/users/{people['visitor']}/roles"
    assert client.get("/api/v1/users", headers=_headers(visitor)).status_code == 403
    assert client.patch(mine, headers=_headers(visitor), json={"roles": ["admin"]}).status_code == 403
    changed = client.patch(mine, headers=_headers(admin), json={"roles": ["author", "reviewer"]})
    assert changed.json()["roles"] == "author,reviewer"
    assert client.patch(mine, headers=_headers(admin), json={"roles": ["owner"]}).status_code == 422
    boss = f"/api/v1/users/{people['boss']}/roles"
    assert client.patch(boss, headers=_headers(admin), json={"roles": ["consumer"]}).status_code == 400


def test_administrator_can_start_a_password_reset(client, sign_in):
    admin, visitor = sign_in("boss", roles="admin"), sign_in("visitor", roles="consumer")
    people = {p["username"]: p["user_id"] for p in client.get("/api/v1/users", headers=_headers(admin)).json()}
    path = f"/api/v1/users/{people['visitor']}/password-reset"
    assert client.post(path, headers=_headers(visitor)).status_code == 403
    token = client.post(path, headers=_headers(admin)).json()["reset_token"]
    assert client.post("/api/v1/auth/reset-password", json={"token": token, "new_password": "newpass12345"}).status_code == 200
    assert _login(client, password="newpass12345").status_code == 200


def test_forged_forwarded_address_does_not_avoid_the_limit(client):
    codes = [
        client.post("/api/v1/auth/login", json={"username": f"u{i}", "password": "x"},
                    headers={"X-Forwarded-For": f"9.9.9.{i}"}).status_code
        for i in range(settings.auth_rate_limit_per_minute * 6)
    ]
    assert 429 in codes


# --- Start-up settings ----------------------------------------------------

@pytest.mark.parametrize("env", [
    {"SECRET_KEY": ""},
    {"SECRET_KEY": "dev-secret-key-change-in-production"},
    {"SECRET_KEY": "change-me-in-production"},
    {"SECRET_KEY": "short"},
    {"CORS_ORIGINS": "*"},
])
def test_app_refuses_to_start_with_unsafe_settings(env):
    full = {**os.environ, "SECRET_KEY": "k" * 10 + os.urandom(24).hex(), **env}
    result = subprocess.run(
        [sys.executable, "-c", "import app.core.config"],
        cwd=Path(__file__).parents[1], env=full, capture_output=True, text=True,
    )
    assert result.returncode != 0


# --- Reaching inside the network ------------------------------------------

def test_openapi_fetch_cannot_reach_this_machine(client, sign_in, inside_server):
    url, hits = inside_server
    resp = client.post("/api/v1/integrations/openapi/fetch", headers=_headers(sign_in("visitor", roles="consumer")), json={"locator": url})
    assert hits == []
    assert "INSIDE-SECRET" not in resp.text
    assert resp.status_code == 400


def test_openapi_diff_cannot_reach_this_machine(client, sign_in, inside_server):
    url, hits = inside_server
    resp = client.post("/api/v1/integrations/openapi/diff", headers=_headers(sign_in("visitor", roles="consumer")), json={
        "base_locator": url, "head_content": "{}",
    })
    assert hits == []
    assert resp.status_code == 400


def test_public_name_pointing_inside_is_refused(client, sign_in, inside_server, monkeypatch):
    url, hits = inside_server
    port = int(url.rsplit(":", 1)[1])
    real = socket.getaddrinfo

    def fake(host, *args, **kwargs):
        if host in ("innocent.example.com", b"innocent.example.com"):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", fake)
    resp = client.post("/api/v1/integrations/openapi/fetch", headers=_headers(sign_in("visitor", roles="consumer")), json={
        "locator": f"http://innocent.example.com:{port}/spec.json",
    })
    assert hits == []
    assert resp.status_code == 400


def test_model_provider_cannot_reach_this_machine(inside_server):
    url, hits = inside_server
    with pytest.raises(httpx.HTTPError):
        _call_internal_http({"endpoint": url}, "provider-key", "hello", "m")
    assert hits == []


def test_webhook_cannot_reach_this_machine(client, sign_in, inside_server):
    url, hits = inside_server
    resp = client.post("/api/v1/webhooks", headers=_headers(sign_in("visitor", roles="approver")), json={
        "name": "inside", "url": url, "secret": "super-secret-value",
    })
    assert resp.status_code == 400
    assert hits == []


@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.0.0.5", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1",
    "::1", "fd00::1", "fe80::1%eth0", "::ffff:127.0.0.1", "64:ff9b::7f00:1", "2002:7f00:1::",
])
def test_private_addresses_are_recognised(address):
    assert safe_http.is_public_ip(address) is False


def test_public_addresses_are_recognised():
    assert safe_http.is_public_ip("140.82.121.4")
    assert safe_http.is_public_ip("2606:4700::1111")


def test_redirect_to_the_inside_is_refused(inside_server, monkeypatch):
    """The first address is allowed, but it forwards to one that is not."""
    url, hits = inside_server

    class Redirect(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", url.replace("127.0.0.1", "localhost"))
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Redirect)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(settings, "allowed_internal_hosts", "127.0.0.1")
    try:
        with safe_http.safe_client(follow_redirects=True, allow_internal=True) as client, pytest.raises(safe_http.BlockedAddressError):
            client.get(f"http://127.0.0.1:{server.server_port}")
    finally:
        server.shutdown()
        server.server_close()
    assert hits == []


def test_listed_internal_model_host_still_works(inside_server, monkeypatch):
    url, hits = inside_server
    monkeypatch.setattr(settings, "allowed_internal_hosts", "127.0.0.1")
    assert _call_internal_http({"endpoint": url}, None, "hello", "m") == "INSIDE-SECRET"
    assert len(hits) == 1


def test_private_github_repo_is_refused_unless_listed(client, sign_in, monkeypatch):
    from app.routers import workflow_v2
    asked = []
    monkeypatch.setattr(settings, "github_token", "server-token")
    monkeypatch.setattr(workflow_v2, "_github_api_get", lambda path: asked.append(path) or {"private": True, "title": "t"})
    headers = _headers(sign_in("visitor", roles="consumer"))
    body = {"locator": "https://github.com/owner/secret/issues/1"}
    assert client.post("/api/v1/integrations/github/fetch", headers=headers, json=body).status_code == 403
    assert asked == ["/repos/owner/secret"]
    monkeypatch.setattr(settings, "github_private_repos", "owner/secret")
    assert client.post("/api/v1/integrations/github/fetch", headers=headers, json=body).status_code == 200


@pytest.mark.parametrize("locator", [
    "https://github.com/owner/repo/issues/1%2F..%2F..%2F..%2F..%2Fuser",
    "https://github.com/../user/issues/1",
    "https://raw.githubusercontent.com/o/r/../../x",
    "https://github.com@evil.example/o/r",
])
def test_odd_github_links_are_refused(client, sign_in, locator):
    headers = _headers(sign_in("visitor", roles="consumer"))
    assert client.post("/api/v1/integrations/github/fetch", headers=headers, json={"locator": locator}).status_code == 400


# --- Input that breaks things ---------------------------------------------

def test_empty_style_rule_is_refused(client, sign_in):
    # An empty pattern matches everywhere and would loop for ever.
    resp = client.post("/api/v1/style-profiles", headers=_headers(sign_in("visitor", roles="author")), json={
        "name": "Hang", "rules": [{"rule_type": "banned", "pattern": "", "message": "x"}],
    })
    assert resp.status_code == 422


def test_huge_request_is_refused(client, sign_in):
    resp = client.post("/api/v1/integrations/markdown/fetch", headers=_headers(sign_in("visitor", roles="consumer")), json={
        "content": "x" * 6_000_000,
    })
    assert resp.status_code == 413


def test_huge_request_without_a_declared_size_is_refused(client, sign_in):
    headers = {**_headers(sign_in("visitor", roles="consumer")), "Content-Type": "application/json"}
    parts = (b" " * 100_000 for _ in range(60))
    assert client.post("/api/v1/integrations/markdown/fetch", headers=headers, content=parts).status_code == 413


def test_csv_export_neutralises_formulas():
    assert csv_safe("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert csv_safe("plain") == "plain"
