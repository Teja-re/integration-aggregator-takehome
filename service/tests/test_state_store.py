import threading

import pytest

from app.state_store import StateStore


def test_state_is_random_and_single_use() -> None:
    store = StateStore(ttl_seconds=60)
    s1 = store.create("oidc", "alice", "http://localhost/cb")
    s2 = store.create("oidc", "alice", "http://localhost/cb")
    assert s1 != s2
    assert len(s1) >= 40

    entry = store.consume(s1)
    assert entry is not None
    assert entry.provider == "oidc"
    assert entry.user_id == "alice"
    assert store.consume(s1) is None


def test_state_expires() -> None:
    now = 100.0
    store = StateStore(ttl_seconds=10, clock=lambda: now)
    state = store.create("oidc", "alice", "http://localhost/cb")
    now = 111.0
    assert store.consume(state) is None


def test_state_consume_is_thread_safe_single_winner() -> None:
    store = StateStore(ttl_seconds=60)
    state = store.create("oidc", "alice", "http://localhost/cb")
    barrier = threading.Barrier(12)
    winners = []
    lock = threading.Lock()

    def worker() -> None:
        barrier.wait()
        result = store.consume(state)
        if result is not None:
            with lock:
                winners.append(result)

    threads = [threading.Thread(target=worker) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(winners) == 1


def test_state_store_capacity_limit() -> None:
    store = StateStore(ttl_seconds=60, max_entries=1)
    store.create("oidc", "alice", "http://localhost/cb")
    with pytest.raises(RuntimeError):
        store.create("oidc", "bob", "http://localhost/cb")
