import time
from urllib.parse import urlsplit

import requests

from app.config import Settings
from app.main import create_app
from app.naming import credential_name


def _make_app(fake_openbao, max_queue_size: int = 16, start_worker: bool = True):
    cfg = Settings(
        openbao_addr=fake_openbao.addr,
        openbao_token="scoped-service-token",
        openbao_mount="oauth2",
        openbao_connect_timeout=2.0,
        openbao_read_timeout=5.0,
        default_callback_url="http://127.0.0.1:8080/callback",
        state_ttl_seconds=60,
        request_ttl_seconds=60,
        max_queue_size=max_queue_size,
        max_content_bytes=4096,
        log_level="INFO",
    )
    return create_app(settings=cfg, start_worker=start_worker)


def _poll_until_done(client, location: str, timeout: float = 3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(location)
        if resp.status_code != 202:
            return resp
        time.sleep(0.05)
    raise AssertionError("timed out waiting for async token request")


def test_full_three_flows_and_replay_protection(oidc_server, fake_openbao) -> None:
    app = _make_app(fake_openbao)
    client = app.test_client()
    try:
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").status_code == 200

        # Flow 1: register provider
        reg = client.post(
            "/providers",
            json={
                "provider": "local-oidc",
                "plugin_provider": "oidc",
                "client_id": "client-1",
                "client_secret": "super-secret-1",
                "provider_options": {"issuer_url": oidc_server.issuer_url},
            },
        )
        assert reg.status_code == 201
        assert "super-secret-1" not in reg.get_data(as_text=True)

        # Flow 2: connect + OIDC redirect + callback
        conn = client.post(
            "/providers/local-oidc/users/alice/connect",
            json={
                "redirect_url": "http://127.0.0.1:8080/callback",
                "scopes": ["openid"],
            },
        )
        assert conn.status_code == 200
        assert conn.headers["Cache-Control"] == "no-store"
        auth_url = conn.get_json()["authorization_url"]

        oidc_resp = requests.get(auth_url, allow_redirects=False, timeout=3.0)
        assert oidc_resp.status_code == 302
        callback_url = oidc_resp.headers["Location"]
        callback_path = f"{urlsplit(callback_url).path}?{urlsplit(callback_url).query}"

        cb = client.get(callback_path)
        assert cb.status_code == 200
        assert cb.get_json() == {
            "status": "connected",
            "provider": "local-oidc",
            "user_id": "alice",
        }

        # State is single-use: replaying the same callback must fail.
        assert client.get(callback_path).status_code == 400

        # Flow 3: async token retrieval returns 202 + Location header
        req_resp = client.get("/local-oidc/alice?minimum_seconds=30")
        assert req_resp.status_code == 202
        request_id = req_resp.get_json()["request_id"]
        location = req_resp.headers["Location"]
        assert location == f"/requests/{request_id}"

        poll = _poll_until_done(client, location)
        assert poll.status_code == 200
        assert poll.headers["Cache-Control"] == "no-store"
        body = poll.get_json()
        assert body["status"] == "fulfilled"
        assert body["access_token"].startswith("access-")
        assert body["token_type"] == "Bearer"

        # Running process_one again must NOT re-fetch from OpenBao.
        cred_key = credential_name("local-oidc", "alice")
        assert fake_openbao.cred_read_count[cred_key] == 1
        app.extensions["token_worker"].process_one(request_id)
        assert fake_openbao.cred_read_count[cred_key] == 1
    finally:
        app.extensions["token_worker"].stop()


def test_denied_callback_consumes_state_and_missing_cred_fails(oidc_server, fake_openbao) -> None:
    app = _make_app(fake_openbao)
    client = app.test_client()
    try:
        client.post(
            "/providers",
            json={
                "provider": "local-oidc",
                "plugin_provider": "oidc",
                "client_id": "client-1",
                "client_secret": "super-secret-1",
                "provider_options": {"issuer_url": oidc_server.issuer_url},
            },
        )
        conn = client.post("/providers/local-oidc/users/bob/connect")
        assert conn.status_code == 200
        state = conn.get_json()["state"]
        assert client.get(f"/callback?error=access_denied&state={state}").status_code == 400
        assert client.get(f"/callback?code=abc&state={state}").status_code == 400

        req_resp = client.get("/local-oidc/never-connected")
        assert req_resp.status_code == 202
        poll = _poll_until_done(client, req_resp.headers["Location"])
        assert poll.status_code == 404
        assert poll.get_json()["status"] == "failed"

        # Unknown /requests/<id> must route to get_token_request, not create_token_request.
        missing = client.get("/requests/" + "a" * 43)
        assert missing.status_code == 404
    finally:
        app.extensions["token_worker"].stop()


def test_queue_full_and_payload_limits(fake_openbao) -> None:
    app = _make_app(fake_openbao, max_queue_size=1, start_worker=False)
    client = app.test_client()
    assert client.get("/p1/u1").status_code == 202
    assert client.get("/p1/u2").status_code == 503
    assert client.get("/p1/u1?minimum_seconds=abc").status_code == 400

    huge = client.post("/providers", data="x" * 5000, content_type="application/json")
    assert huge.status_code == 413
