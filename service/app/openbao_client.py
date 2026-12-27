from typing import Any
import requests


class OpenBaoError(Exception):
    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


class OpenBaoClient:
    def __init__(
        self,
        addr: str,
        token: str,
        mount: str = "oauth2",
        connect_timeout: float = 3.0,
        read_timeout: float = 10.0,
        session: requests.Session | None = None,
    ) -> None:
        self._addr = addr.rstrip("/")
        self._token = token
        self._mount = mount.strip("/")
        self._timeout = (connect_timeout, read_timeout)
        self._session = session or requests.Session()

    def register_server(
        self,
        server_name: str,
        plugin_provider: str,
        client_id: str,
        client_secret: str,
        provider_options: dict[str, str],
        auth_url_params: dict[str, str],
    ) -> None:
        payload: dict[str, Any] = {
            "provider": plugin_provider,
            "client_id": client_id,
            "client_secret": client_secret,
        }
        if provider_options:
            payload["provider_options"] = provider_options
        if auth_url_params:
            payload["auth_url_params"] = auth_url_params
        self._request("PUT", f"servers/{server_name}", json_body=payload)

    def get_auth_code_url(
        self,
        server_name: str,
        state: str,
        redirect_url: str,
        scopes: list[str],
    ) -> str:
        payload: dict[str, Any] = {
            "server": server_name,
            "state": state,
            "redirect_url": redirect_url,
        }
        if scopes:
            payload["scopes"] = scopes
        data = self._request("PUT", "auth-code-url", json_body=payload)
        url = data.get("url")
        if not isinstance(url, str) or not url:
            raise OpenBaoError("OpenBao auth-code-url response missing url", 502)
        return url

    def exchange_auth_code(
        self,
        cred_name: str,
        server_name: str,
        code: str,
        redirect_url: str,
    ) -> None:
        payload = {
            "server": server_name,
            "grant_type": "authorization_code",
            "code": code,
            "redirect_url": redirect_url,
        }
        self._request("PUT", f"creds/{cred_name}", json_body=payload)

    def read_access_token(self, cred_name: str, minimum_seconds: int = 10) -> dict[str, Any]:
        data = self._request(
            "GET",
            f"creds/{cred_name}",
            params={"minimum_seconds": minimum_seconds},
        )
        access_token = data.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise OpenBaoError("OpenBao credential response missing access_token", 502)
        return {
            "access_token": access_token,
            "token_type": str(data.get("type") or "Bearer"),
            "expire_time": data.get("expire_time"),
        }

    def _request(
        self,
        method: str,
        rel_path: str,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self._addr}/v1/{self._mount}/{rel_path.lstrip('/')}"
        headers = {"X-Vault-Token": self._token}
        try:
            response = self._session.request(
                method=method,
                url=url,
                headers=headers,
                json=json_body,
                params=params,
                timeout=self._timeout,
            )
        except requests.Timeout as exc:
            raise OpenBaoError("OpenBao request timed out", 504) from exc
        except requests.RequestException as exc:
            raise OpenBaoError("OpenBao connection failed", 502) from exc

        if response.status_code == 204:
            return {}
        if response.status_code == 404:
            raise OpenBaoError("OpenBao resource not found", 404)
        if response.status_code in (401, 403):
            raise OpenBaoError("OpenBao authorization failed", 502)
        if 400 <= response.status_code < 500:
            raise OpenBaoError(
                f"OpenBao rejected request (HTTP {response.status_code})", 502
            )
        if response.status_code >= 500:
            raise OpenBaoError(
                f"OpenBao server error (HTTP {response.status_code})", 502
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise OpenBaoError("OpenBao returned invalid JSON", 502) from exc
        data = body.get("data")
        return data if isinstance(data, dict) else {}
