from unittest.mock import Mock

import pytest
import requests

from app.logging_setup import redact_sensitive
from app.openbao_client import OpenBaoClient, OpenBaoError


def _mock_response(status: int, json_body: dict | None = None) -> Mock:
    resp = Mock()
    resp.status_code = status
    resp.json.return_value = json_body or {}
    return resp


def test_client_sends_timeout_and_scoped_token() -> None:
    session = Mock()
    session.request.return_value = _mock_response(
        200, {"data": {"url": "http://oidc.local/authorize?state=abc"}}
    )
    client = OpenBaoClient(
        addr="http://bao.local:8200",
        token="scoped-tok",
        connect_timeout=2.5,
        read_timeout=7.5,
        session=session,
    )
    url = client.get_auth_code_url("local-oidc", "state-123", "http://app/cb", ["openid"])
    assert url == "http://oidc.local/authorize?state=abc"

    _, kwargs = session.request.call_args
    assert kwargs["method"] == "PUT"
    assert kwargs["url"] == "http://bao.local:8200/v1/oauth2/auth-code-url"
    assert kwargs["headers"] == {"X-Vault-Token": "scoped-tok"}
    assert kwargs["timeout"] == (2.5, 7.5)


def test_client_timeout_and_error_redaction() -> None:
    session = Mock()
    session.request.side_effect = requests.Timeout("timed out with secret-code-999")
    client = OpenBaoClient("http://bao.local:8200", "tok", session=session)
    with pytest.raises(OpenBaoError) as exc:
        client.exchange_auth_code("cred-1", "local-oidc", "secret-code-999", "http://app/cb")
    assert exc.value.status_code == 504
    assert "secret-code-999" not in str(exc.value)

    session.request.side_effect = None
    session.request.return_value = _mock_response(500, {"errors": ["raw secret leak"]})
    with pytest.raises(OpenBaoError) as exc2:
        client.read_access_token("cred-1")
    assert exc2.value.status_code == 502
    assert "raw secret leak" not in str(exc2.value)

    session.request.return_value = _mock_response(404, {})
    with pytest.raises(OpenBaoError) as exc3:
        client.read_access_token("cred-1")
    assert exc3.value.status_code == 404


def test_log_redaction_strips_secrets() -> None:
    raw = (
        "Authorization: Bearer abc.def.ghi "
        "X-Vault-Token: s.secret "
        "code=oauthcode123 state=xyz789 access_token=tok123 client_secret=shhh"
    )
    clean = redact_sensitive(raw)
    for sensitive in ("abc.def.ghi", "s.secret", "oauthcode123", "xyz789", "tok123", "shhh"):
        assert sensitive not in clean
