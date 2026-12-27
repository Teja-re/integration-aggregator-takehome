from dataclasses import dataclass
import os


def _read_positive_int(name: str, default: int) -> int:
    raw = os.environ.get(name, str(default)).strip()
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if value <= 0:
        raise ValueError(f"{name} must be > 0")
    return value


def _read_positive_float(name: str, default: float) -> float:
    raw = os.environ.get(name, str(default)).strip()
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number") from exc
    if value <= 0:
        raise ValueError(f"{name} must be > 0")
    return value


@dataclass(frozen=True)
class Settings:
    openbao_addr: str
    openbao_token: str
    openbao_mount: str
    openbao_connect_timeout: float
    openbao_read_timeout: float
    default_callback_url: str
    state_ttl_seconds: int
    request_ttl_seconds: int
    max_queue_size: int
    max_content_bytes: int
    log_level: str


def load_settings() -> Settings:
    openbao_addr = os.environ.get("OPENBAO_ADDR", "").strip().rstrip("/")
    if not openbao_addr:
        raise ValueError("OPENBAO_ADDR is required")

    openbao_token = os.environ.get("OPENBAO_TOKEN", "").strip()
    if not openbao_token:
        raise ValueError("OPENBAO_TOKEN is required")

    openbao_mount = os.environ.get("OPENBAO_MOUNT", "oauth2").strip().strip("/")
    if not openbao_mount:
        raise ValueError("OPENBAO_MOUNT cannot be empty")

    default_callback_url = os.environ.get(
        "CALLBACK_URL", "http://127.0.0.1:8080/callback"
    ).strip()

    return Settings(
        openbao_addr=openbao_addr,
        openbao_token=openbao_token,
        openbao_mount=openbao_mount,
        openbao_connect_timeout=_read_positive_float("OPENBAO_CONNECT_TIMEOUT", 3.0),
        openbao_read_timeout=_read_positive_float("OPENBAO_READ_TIMEOUT", 10.0),
        default_callback_url=default_callback_url,
        state_ttl_seconds=_read_positive_int("STATE_TTL_SECONDS", 300),
        request_ttl_seconds=_read_positive_int("REQUEST_TTL_SECONDS", 120),
        max_queue_size=_read_positive_int("MAX_QUEUE_SIZE", 256),
        max_content_bytes=_read_positive_int("MAX_CONTENT_BYTES", 65536),
        log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    )
