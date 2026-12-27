import queue
from typing import Any

from flask import Blueprint, Response, current_app, jsonify, request

from .naming import credential_name
from .openbao_client import OpenBaoError
from .validation import (
    ValidationError,
    reject_unknown_fields,
    require_object,
    validate_minimum_seconds_param,
    validate_non_empty_secret,
    validate_opaque_param,
    validate_plugin_provider,
    validate_provider,
    validate_provider_options,
    validate_request_id,
    validate_scopes,
    validate_string_map,
    validate_url,
    validate_user_id,
)

api = Blueprint("api", __name__)


def _json_body() -> dict[str, Any]:
    if not request.is_json:
        raise ValidationError("Content-Type must be application/json")
    data = request.get_json(silent=True)
    return require_object(data)


def _no_store(response: Response) -> Response:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return response


@api.errorhandler(ValidationError)
def _handle_validation(exc: ValidationError) -> tuple[Response, int]:
    return jsonify({"error": str(exc)}), 400


@api.errorhandler(OpenBaoError)
def _handle_openbao(exc: OpenBaoError) -> tuple[Response, int]:
    return jsonify({"error": str(exc)}), exc.status_code


@api.get("/healthz")
def healthz() -> tuple[Response, int]:
    return jsonify({"status": "ok"}), 200


@api.get("/readyz")
def readyz() -> tuple[Response, int]:
    worker = current_app.extensions["token_worker"]
    if not worker.is_alive():
        return jsonify({"status": "not_ready", "reason": "worker stopped"}), 503
    return jsonify({"status": "ready"}), 200


@api.post("/providers")
def register_provider() -> tuple[Response, int]:
    body = _json_body()
    reject_unknown_fields(
        body,
        {
            "provider",
            "plugin_provider",
            "client_id",
            "client_secret",
            "provider_options",
            "auth_url_params",
        },
    )
    provider = validate_provider(body.get("provider"))
    plugin_provider = validate_plugin_provider(body.get("plugin_provider"))
    client_id = validate_non_empty_secret(body.get("client_id"), "client_id", 512)
    client_secret = validate_non_empty_secret(body.get("client_secret"), "client_secret", 2048)
    raw_options = validate_string_map(body.get("provider_options"), "provider_options")
    provider_options = validate_provider_options(plugin_provider, raw_options)
    auth_url_params = validate_string_map(body.get("auth_url_params"), "auth_url_params")

    openbao = current_app.extensions["openbao_client"]
    openbao.register_server(
        server_name=provider,
        plugin_provider=plugin_provider,
        client_id=client_id,
        client_secret=client_secret,
        provider_options=provider_options,
        auth_url_params=auth_url_params,
    )
    return jsonify({"provider": provider, "plugin_provider": plugin_provider}), 201


@api.post("/providers/<provider>/users/<user>/connect")
def connect_provider(provider: str, user: str) -> tuple[Response, int]:
    provider_name = validate_provider(provider)
    user_id = validate_user_id(user)
    body: dict[str, Any] = {}
    if request.data:
        body = _json_body()
    reject_unknown_fields(body, {"redirect_url", "scopes"})
    settings = current_app.extensions["settings"]
    redirect_url = validate_url(
        body.get("redirect_url", settings.default_callback_url), "redirect_url"
    )
    scopes = validate_scopes(body.get("scopes"))

    state_store = current_app.extensions["state_store"]
    try:
        state = state_store.create(
            provider=provider_name,
            user_id=user_id,
            redirect_url=redirect_url,
        )
    except RuntimeError:
        return jsonify({"error": "too many pending authorizations"}), 503

    openbao = current_app.extensions["openbao_client"]
    try:
        auth_url = openbao.get_auth_code_url(
            server_name=provider_name,
            state=state,
            redirect_url=redirect_url,
            scopes=scopes,
        )
    except OpenBaoError:
        state_store.consume(state)
        raise

    resp = jsonify(
        {
            "authorization_url": auth_url,
            "state": state,
            "expires_in": settings.state_ttl_seconds,
        }
    )
    return _no_store(resp), 200


@api.get("/callback")
def oauth_callback() -> tuple[Response, int]:
    raw_error = request.args.get("error")
    if raw_error is not None:
        raw_state = request.args.get("state", "")
        if raw_state:
            current_app.extensions["state_store"].consume(raw_state)
        return jsonify({"error": "authorization denied by provider"}), 400

    state = validate_opaque_param(request.args.get("state"), "state")
    code = validate_opaque_param(request.args.get("code"), "code")

    pending = current_app.extensions["state_store"].consume(state)
    if pending is None:
        return jsonify({"error": "invalid or expired state"}), 400

    cred = credential_name(pending.provider, pending.user_id)
    openbao = current_app.extensions["openbao_client"]
    openbao.exchange_auth_code(
        cred_name=cred,
        server_name=pending.provider,
        code=code,
        redirect_url=pending.redirect_url,
    )
    return (
        jsonify(
            {
                "status": "connected",
                "provider": pending.provider,
                "user_id": pending.user_id,
            }
        ),
        200,
    )


@api.get("/requests/<request_id>")
def get_token_request(request_id: str) -> tuple[Response, int]:
    rid = validate_request_id(request_id)
    record = current_app.extensions["request_store"].get(rid)
    if record is None:
        return _no_store(jsonify({"error": "request not found or expired"})), 404

    if record.status in ("pending", "processing"):
        return _no_store(jsonify({"request_id": rid, "status": record.status})), 202

    if record.status == "failed":
        status = record.error_status or 502
        return (
            _no_store(
                jsonify(
                    {
                        "request_id": rid,
                        "status": "failed",
                        "error": record.error_message or "token retrieval failed",
                    }
                )
            ),
            status,
        )

    assert record.result is not None
    return (
        _no_store(
            jsonify(
                {
                    "request_id": rid,
                    "status": "fulfilled",
                    "access_token": record.result.access_token,
                    "token_type": record.result.token_type,
                    "expire_time": record.result.expire_time,
                }
            )
        ),
        200,
    )


@api.get("/<provider>/<user>")
def create_token_request(provider: str, user: str) -> tuple[Response, int]:
    provider_name = validate_provider(provider)
    user_id = validate_user_id(user)
    minimum_seconds = validate_minimum_seconds_param(request.args.get("minimum_seconds"))

    request_store = current_app.extensions["request_store"]
    job_queue = current_app.extensions["job_queue"]
    try:
        record = request_store.create(provider_name, user_id, minimum_seconds)
    except RuntimeError:
        return jsonify({"error": "request store full"}), 503

    try:
        job_queue.put_nowait(record.request_id)
    except queue.Full:
        request_store.delete(record.request_id)
        return jsonify({"error": "token request queue full"}), 503

    resp = jsonify({"request_id": record.request_id, "status": "pending"})
    resp.headers["Location"] = f"/requests/{record.request_id}"
    return _no_store(resp), 202
