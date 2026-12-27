from dataclasses import dataclass
import secrets
import threading
import time
from typing import Callable, Literal

RequestStatus = Literal["pending", "processing", "fulfilled", "failed"]


@dataclass
class TokenResult:
    access_token: str
    token_type: str
    expire_time: str | None


@dataclass
class TokenRequest:
    request_id: str
    provider: str
    user_id: str
    minimum_seconds: int
    status: RequestStatus
    expires_at: float
    result: TokenResult | None = None
    error_message: str | None = None
    error_status: int | None = None


class RequestStore:
    def __init__(
        self,
        ttl_seconds: int = 120,
        max_entries: int = 10000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._clock = clock
        self._lock = threading.Lock()
        self._requests: dict[str, TokenRequest] = {}

    def create(self, provider: str, user_id: str, minimum_seconds: int) -> TokenRequest:
        now = self._clock()
        request_id = secrets.token_urlsafe(32)
        record = TokenRequest(
            request_id=request_id,
            provider=provider,
            user_id=user_id,
            minimum_seconds=minimum_seconds,
            status="pending",
            expires_at=now + self._ttl_seconds,
        )
        with self._lock:
            self._purge_expired(now)
            if len(self._requests) >= self._max_entries:
                raise RuntimeError("request store capacity reached")
            self._requests[request_id] = record
        return record

    def claim(self, request_id: str) -> TokenRequest | None:
        now = self._clock()
        with self._lock:
            self._purge_expired(now)
            record = self._requests.get(request_id)
            # Only pending -> processing is allowed so each request executes at most once.
            if record is None or record.status != "pending":
                return None
            record.status = "processing"
            return TokenRequest(
                request_id=record.request_id,
                provider=record.provider,
                user_id=record.user_id,
                minimum_seconds=record.minimum_seconds,
                status=record.status,
                expires_at=record.expires_at,
            )

    def fulfill(self, request_id: str, result: TokenResult) -> bool:
        now = self._clock()
        with self._lock:
            record = self._requests.get(request_id)
            if record is None or record.status != "processing":
                return False
            record.status = "fulfilled"
            record.result = result
            record.expires_at = now + self._ttl_seconds
            return True

    def fail(self, request_id: str, error_message: str, error_status: int) -> bool:
        now = self._clock()
        with self._lock:
            record = self._requests.get(request_id)
            if record is None or record.status != "processing":
                return False
            record.status = "failed"
            record.error_message = error_message
            record.error_status = error_status
            record.expires_at = now + self._ttl_seconds
            return True

    def delete(self, request_id: str) -> None:
        with self._lock:
            self._requests.pop(request_id, None)

    def get(self, request_id: str) -> TokenRequest | None:
        now = self._clock()
        with self._lock:
            self._purge_expired(now)
            record = self._requests.get(request_id)
            if record is None:
                return None
            return TokenRequest(
                request_id=record.request_id,
                provider=record.provider,
                user_id=record.user_id,
                minimum_seconds=record.minimum_seconds,
                status=record.status,
                expires_at=record.expires_at,
                result=record.result,
                error_message=record.error_message,
                error_status=record.error_status,
            )

    def _purge_expired(self, now: float) -> None:
        expired = [key for key, value in self._requests.items() if value.expires_at <= now]
        for key in expired:
            del self._requests[key]
