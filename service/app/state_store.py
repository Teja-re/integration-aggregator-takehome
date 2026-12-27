from dataclasses import dataclass
import secrets
import threading
import time
from typing import Callable


@dataclass(frozen=True)
class PendingAuth:
    provider: str
    user_id: str
    redirect_url: str
    expires_at: float


class StateStore:
    def __init__(
        self,
        ttl_seconds: int = 300,
        max_entries: int = 10000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[str, PendingAuth] = {}

    def create(self, provider: str, user_id: str, redirect_url: str) -> str:
        now = self._clock()
        state = secrets.token_urlsafe(32)
        with self._lock:
            self._purge_expired(now)
            if len(self._entries) >= self._max_entries:
                raise RuntimeError("state store capacity reached")
            self._entries[state] = PendingAuth(
                provider=provider,
                user_id=user_id,
                redirect_url=redirect_url,
                expires_at=now + self._ttl_seconds,
            )
        return state

    def consume(self, state: str) -> PendingAuth | None:
        now = self._clock()
        with self._lock:
            self._purge_expired(now)
            # Pop immediately so a concurrent callback with the same state cannot reuse it.
            entry = self._entries.pop(state, None)
        if entry is None or entry.expires_at <= now:
            return None
        return entry

    def _purge_expired(self, now: float) -> None:
        expired = [key for key, value in self._entries.items() if value.expires_at <= now]
        for key in expired:
            del self._entries[key]
