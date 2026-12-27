import re
from typing import Any
from urllib.parse import urlsplit

_PROVIDER_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_USER_ID_RE = re.compile(r"^[\x21-\x7e]{1,128}$")
_OPAQUE_TOKEN_RE = re.compile(r"^[\x21-\x7e]{1,2048}$")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
_SCOPE_RE = re.compile(r"^[\x21-\x7e]{1,128}$")
_ALLOWED_PLUGIN_PROVIDERS = {
    "bitbucket",
    "custom",
    "github",
    "gitlab",
    "google",
    "microsoft_azure_ad",
    "oidc",
    "slack",
}


class ValidationError(ValueError):
    pass


def require_object(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValidationError("request body must be a JSON object")
    return data


def reject_unknown_fields(data: dict[str, Any], allowed: set[str]) -> None:
    extra = sorted(set(data.keys()) - allowed)
    if extra:
        raise ValidationError(f"unexpected fields: {', '.join(extra)}")


def validate_provider(value: Any) -> str:
    if not isinstance(value, str) or not _PROVIDER_RE.match(value):
        raise ValidationError(
            "provider must be 1-63 lowercase alphanumeric characters or hyphens"
        )
    return value


def validate_plugin_provider(value: Any) -> str:
    if value is None:
        return "oidc"
    if not isinstance(value, str) or value not in _ALLOWED_PLUGIN_PROVIDERS:
        allowed = ", ".join(sorted(_ALLOWED_PLUGIN_PROVIDERS))
        raise ValidationError(f"plugin_provider must be one of: {allowed}")
    return value


def validate_user_id(value: Any) -> str:
    if not isinstance(value, str) or not _USER_ID_RE.match(value):
        raise ValidationError(
            "user_id must be 1-128 printable ASCII characters without spaces"
        )
    return value


def validate_non_empty_secret(value: Any, field: str, max_len: int = 2048) -> str:
    if not isinstance(value, str) or not value or len(value) > max_len:
        raise ValidationError(f"{field} must be a non-empty string up to {max_len} chars")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise ValidationError(f"{field} must not contain control characters")
    return value


def validate_url(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 2048:
        raise ValidationError(f"{field} must be a non-empty URL string")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise ValidationError(f"{field} must not contain control characters")
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise ValidationError(f"{field} must be an absolute http or https URL")
    if parts.fragment:
        raise ValidationError(f"{field} must not contain a fragment")
    return value


def validate_string_map(value: Any, field: str, max_items: int = 20) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > max_items:
        raise ValidationError(f"{field} must be an object with at most {max_items} entries")
    result: dict[str, str] = {}
    for key, val in value.items():
        if not isinstance(key, str) or not key or len(key) > 64:
            raise ValidationError(f"{field} keys must be non-empty strings up to 64 chars")
        if not isinstance(val, str) or len(val) > 1024:
            raise ValidationError(f"{field} values must be strings up to 1024 chars")
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in key + val):
            raise ValidationError(f"{field} must not contain control characters")
        result[key] = val
    return result


def validate_scopes(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 32:
        raise ValidationError("scopes must be a list of up to 32 strings")
    scopes: list[str] = []
    for item in value:
        if not isinstance(item, str) or not _SCOPE_RE.match(item):
            raise ValidationError("each scope must be 1-128 printable ASCII characters")
        scopes.append(item)
    return scopes


def validate_provider_options(plugin_provider: str, options: dict[str, str]) -> dict[str, str]:
    if plugin_provider == "oidc":
        issuer_url = options.get("issuer_url")
        if not issuer_url:
            raise ValidationError("provider_options.issuer_url is required for oidc")
        validate_url(issuer_url, "provider_options.issuer_url")
    elif plugin_provider == "custom":
        token_url = options.get("token_url")
        if not token_url:
            raise ValidationError("provider_options.token_url is required for custom")
        validate_url(token_url, "provider_options.token_url")
        if "auth_code_url" in options:
            validate_url(options["auth_code_url"], "provider_options.auth_code_url")
        if "auth_style" in options and options["auth_style"] not in {"in_header", "in_params"}:
            raise ValidationError("provider_options.auth_style must be in_header or in_params")
    return options


def validate_opaque_param(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _OPAQUE_TOKEN_RE.match(value):
        raise ValidationError(f"invalid {field}")
    return value


def validate_request_id(value: Any) -> str:
    if not isinstance(value, str) or not _REQUEST_ID_RE.match(value):
        raise ValidationError("invalid request_id")
    return value


def validate_minimum_seconds(value: Any) -> int:
    if value is None:
        return 10
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError("minimum_seconds must be an integer")
    if value < 1 or value > 3600:
        raise ValidationError("minimum_seconds must be between 1 and 3600")
    return value


def validate_minimum_seconds_param(raw: str | None) -> int:
    if raw is None or raw == "":
        return 10
    if not raw.isdigit():
        raise ValidationError("minimum_seconds must be a positive integer")
    return validate_minimum_seconds(int(raw))
