import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import requests


class FakeOpenBaoServer:
    """In-memory HTTP fake matching openbao-plugin-secrets-oauthapp v3.4.3 endpoints."""

    def __init__(self, expected_token: str = "scoped-service-token", mount: str = "oauth2") -> None:
        self._lock = threading.Lock()
        self.expected_token = expected_token
        self.mount = mount.strip("/")
        self.servers: dict[str, dict[str, Any]] = {}
        self.creds: dict[str, dict[str, Any]] = {}
        self.cred_read_count: dict[str, int] = {}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._make_handler())
        self.host, self.port = self.server.server_address
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def addr(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _discover_endpoints(self, server_cfg: dict[str, Any]) -> tuple[str, str]:
        opts = server_cfg.get("provider_options", {})
        if server_cfg["provider"] == "custom":
            return opts["auth_code_url"], opts["token_url"]
        issuer = opts["issuer_url"].rstrip("/")
        resp = requests.get(f"{issuer}/.well-known/openid-configuration", timeout=3.0)
        resp.raise_for_status()
        doc = resp.json()
        return doc["authorization_endpoint"], doc["token_endpoint"]

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        bao = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_json(self, status: int, body: dict[str, Any]) -> None:
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _authorized(self) -> bool:
                if self.headers.get("X-Vault-Token") != bao.expected_token:
                    self._send_json(403, {"errors": ["permission denied"]})
                    return False
                return True

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length", "0"))
                return json.loads(self.rfile.read(length).decode("utf-8"))

            def do_PUT(self) -> None:  # noqa: N802
                if not self._authorized():
                    return
                prefix = f"/v1/{bao.mount}/"
                path = urlsplit(self.path).path
                if not path.startswith(prefix):
                    self._send_json(404, {"errors": ["unknown mount"]})
                    return
                rel = path[len(prefix) :]
                body = self._read_json()

                if rel.startswith("servers/"):
                    name = rel[len("servers/") :]
                    with bao._lock:
                        bao.servers[name] = body
                    self.send_response(204)
                    self.end_headers()
                    return

                if rel == "auth-code-url":
                    server_name = body.get("server", "")
                    with bao._lock:
                        srv = bao.servers.get(server_name)
                    if srv is None:
                        self._send_json(400, {"errors": ["server not found"]})
                        return
                    auth_endpoint, _ = bao._discover_endpoints(srv)
                    params = {
                        "client_id": srv["client_id"],
                        "response_type": "code",
                        "state": body["state"],
                        "redirect_uri": body["redirect_url"],
                    }
                    if body.get("scopes"):
                        params["scope"] = " ".join(body["scopes"])
                    url = f"{auth_endpoint}?{urlencode(params)}"
                    self._send_json(200, {"data": {"url": url, "state": body["state"]}})
                    return

                if rel.startswith("creds/"):
                    cred_name = rel[len("creds/") :]
                    server_name = body.get("server", "")
                    with bao._lock:
                        srv = bao.servers.get(server_name)
                    if srv is None:
                        self._send_json(400, {"errors": ["server not found"]})
                        return
                    _, token_endpoint = bao._discover_endpoints(srv)
                    token_resp = requests.post(
                        token_endpoint,
                        data={
                            "grant_type": body.get("grant_type", "authorization_code"),
                            "code": body["code"],
                            "redirect_uri": body["redirect_url"],
                            "client_id": srv["client_id"],
                            "client_secret": srv["client_secret"],
                        },
                        timeout=3.0,
                    )
                    if token_resp.status_code != 200:
                        self._send_json(400, {"errors": ["code exchange failed"]})
                        return
                    tok = token_resp.json()
                    expire_time = (
                        datetime.now(timezone.utc)
                        + timedelta(seconds=int(tok.get("expires_in", 3600)))
                    ).isoformat()
                    with bao._lock:
                        bao.creds[cred_name] = {
                            "access_token": tok["access_token"],
                            "type": tok.get("token_type", "Bearer"),
                            "server": server_name,
                            "expire_time": expire_time,
                        }
                    self.send_response(204)
                    self.end_headers()
                    return

                self._send_json(404, {"errors": ["unknown path"]})

            def do_GET(self) -> None:  # noqa: N802
                if not self._authorized():
                    return
                parsed = urlsplit(self.path)
                prefix = f"/v1/{bao.mount}/creds/"
                if not parsed.path.startswith(prefix):
                    self._send_json(404, {"errors": ["unknown path"]})
                    return
                cred_name = parsed.path[len(prefix) :]
                _ = parse_qs(parsed.query).get("minimum_seconds", ["10"])[0]
                with bao._lock:
                    bao.cred_read_count[cred_name] = bao.cred_read_count.get(cred_name, 0) + 1
                    cred = bao.creds.get(cred_name)
                if cred is None:
                    self._send_json(404, {"errors": ["credential not found"]})
                    return
                self._send_json(200, {"data": cred})

        return Handler
