import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit


class LocalOIDCServer:
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 0,
        issuer_url: str | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self.codes: dict[str, dict[str, str]] = {}
        self.clients: dict[str, str] = {}
        self.token_exchanges = 0
        self.server = ThreadingHTTPServer((host, port), self._make_handler())
        self.host, self.port = self.server.server_address
        self._issuer_override = issuer_url.rstrip("/") if issuer_url else None
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def issuer_url(self) -> str:
        if self._issuer_override:
            return self._issuer_override
        return f"http://{self.host}:{self.port}"

    def register_client(self, client_id: str, client_secret: str) -> None:
        with self._lock:
            self.clients[client_id] = client_secret

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        oidc = self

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

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlsplit(self.path)
                # Log path only (never query strings) so code/state never reach logs.
                print(f"OIDC GET {parsed.path}", flush=True)
                if parsed.path == "/.well-known/openid-configuration":
                    self._send_json(
                        200,
                        {
                            "issuer": oidc.issuer_url,
                            "authorization_endpoint": f"{oidc.issuer_url}/authorize",
                            "token_endpoint": f"{oidc.issuer_url}/token",
                            "jwks_uri": f"{oidc.issuer_url}/jwks",
                            "response_types_supported": ["code"],
                            "subject_types_supported": ["public"],
                            "id_token_signing_alg_values_supported": ["RS256"],
                        },
                    )
                    return

                if parsed.path == "/jwks":
                    self._send_json(200, {"keys": []})
                    return

                if parsed.path == "/authorize":
                    qs = parse_qs(parsed.query)
                    client_id = qs.get("client_id", [""])[0]
                    redirect_uri = qs.get("redirect_uri", [""])[0]
                    state = qs.get("state", [""])[0]
                    if not client_id or not redirect_uri or not state:
                        self._send_json(400, {"error": "invalid_request"})
                        return
                    code = secrets.token_urlsafe(16)
                    with oidc._lock:
                        oidc.codes[code] = {
                            "client_id": client_id,
                            "redirect_uri": redirect_uri,
                        }
                    sep = "&" if "?" in redirect_uri else "?"
                    location = f"{redirect_uri}{sep}{urlencode({'code': code, 'state': state})}"
                    self.send_response(302)
                    self.send_header("Location", location)
                    self.end_headers()
                    return

                self._send_json(404, {"error": "not_found"})

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlsplit(self.path)
                print(f"OIDC POST {parsed.path}", flush=True)
                if parsed.path != "/token":
                    self._send_json(404, {"error": "not_found"})
                    return
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8")
                form = parse_qs(raw)
                grant_type = form.get("grant_type", [""])[0]
                if grant_type != "authorization_code":
                    self._send_json(400, {"error": "unsupported_grant_type"})
                    return
                code = form.get("code", [""])[0]
                client_id = form.get("client_id", [""])[0]
                client_secret = form.get("client_secret", [""])[0]
                redirect_uri = form.get("redirect_uri", [""])[0]

                with oidc._lock:
                    entry = oidc.codes.pop(code, None)
                    expected_secret = oidc.clients.get(client_id)
                if (
                    entry is None
                    or expected_secret is None
                    or client_secret != expected_secret
                    or entry["client_id"] != client_id
                    or entry["redirect_uri"] != redirect_uri
                ):
                    self._send_json(400, {"error": "invalid_grant"})
                    return

                with oidc._lock:
                    oidc.token_exchanges += 1
                self._send_json(
                    200,
                    {
                        "access_token": f"access-{secrets.token_urlsafe(12)}",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )

        return Handler


if __name__ == "__main__":
    import os
    import sys

    bind_host = os.environ.get("OIDC_BIND_HOST", "127.0.0.1")
    port = int(os.environ.get("OIDC_PORT", "9000"))
    issuer_override = os.environ.get("OIDC_ISSUER_URL") or None
    client_id = os.environ.get("OIDC_CLIENT_ID", "demo-client")
    client_secret = os.environ.get("OIDC_CLIENT_SECRET", "demo-secret")
    server = LocalOIDCServer(host=bind_host, port=port, issuer_url=issuer_override)
    server.register_client(client_id, client_secret)
    print(f"Local OIDC provider listening on {bind_host}:{server.port} (issuer={server.issuer_url})", file=sys.stderr, flush=True)
    server.server.serve_forever()
