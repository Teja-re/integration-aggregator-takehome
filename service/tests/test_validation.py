import pytest

from app.validation import (
    ValidationError,
    reject_unknown_fields,
    validate_minimum_seconds,
    validate_plugin_provider,
    validate_provider,
    validate_provider_options,
    validate_request_id,
    validate_scopes,
    validate_url,
    validate_user_id,
)


def test_provider_validation() -> None:
    assert validate_provider("local-oidc") == "local-oidc"
    for bad in ("", "UPPER", "-lead", "trail-", "a/b", "a b", "a" * 64):
        with pytest.raises(ValidationError):
            validate_provider(bad)


def test_plugin_provider_validation() -> None:
    assert validate_plugin_provider(None) == "oidc"
    assert validate_plugin_provider("custom") == "custom"
    with pytest.raises(ValidationError):
        validate_plugin_provider("unknown")


def test_provider_options_validation() -> None:
    validate_provider_options("oidc", {"issuer_url": "https://issuer.example.com"})
    with pytest.raises(ValidationError):
        validate_provider_options("oidc", {})
    with pytest.raises(ValidationError):
        validate_provider_options("custom", {"auth_code_url": "https://a.example/auth"})
    validate_provider_options(
        "custom",
        {"token_url": "https://a.example/token", "auth_style": "in_header"},
    )
    with pytest.raises(ValidationError):
        validate_provider_options(
            "custom",
            {"token_url": "https://a.example/token", "auth_style": "invalid"},
        )


def test_url_and_misc_validation() -> None:
    assert validate_url("http://127.0.0.1:8080/cb", "redirect_url").startswith("http://")
    for bad in ("ftp://host/x", "http://host/cb#frag", "http://host/a\nb", "/relative"):
        with pytest.raises(ValidationError):
            validate_url(bad, "redirect_url")

    assert validate_user_id("alice@example.com") == "alice@example.com"
    with pytest.raises(ValidationError):
        validate_user_id("alice bob")

    assert validate_scopes(["openid", "profile"]) == ["openid", "profile"]
    with pytest.raises(ValidationError):
        validate_scopes(["bad scope"])

    assert validate_minimum_seconds(None) == 10
    with pytest.raises(ValidationError):
        validate_minimum_seconds(True)
    with pytest.raises(ValidationError):
        validate_minimum_seconds(0)

    with pytest.raises(ValidationError):
        reject_unknown_fields({"a": 1, "extra": 2}, {"a"})

    with pytest.raises(ValidationError):
        validate_request_id("too-short")
