import threading

import pytest

from app.request_store import RequestStore, TokenResult


def test_request_id_is_unguessable_and_transitions_once() -> None:
    store = RequestStore(ttl_seconds=60)
    r1 = store.create("oidc", "alice", 10)
    r2 = store.create("oidc", "alice", 10)
    assert r1.request_id != r2.request_id
    assert len(r1.request_id) >= 40

    claimed = store.claim(r1.request_id)
    assert claimed is not None
    assert claimed.status == "processing"
    assert store.claim(r1.request_id) is None

    res = TokenResult(access_token="tok-1", token_type="Bearer", expire_time=None)
    assert store.fulfill(r1.request_id, res) is True
    assert store.fulfill(r1.request_id, res) is False
    assert store.fail(r1.request_id, "late fail", 502) is False


def test_request_claim_has_single_winner_under_concurrency() -> None:
    store = RequestStore(ttl_seconds=60)
    req = store.create("oidc", "alice", 10)
    barrier = threading.Barrier(12)
    winners = []
    lock = threading.Lock()

    def worker() -> None:
        barrier.wait()
        claimed = store.claim(req.request_id)
        if claimed is not None:
            with lock:
                winners.append(claimed)

    threads = [threading.Thread(target=worker) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(winners) == 1


def test_request_expires_and_enforces_capacity() -> None:
    now = 50.0
    store = RequestStore(ttl_seconds=5, max_entries=1, clock=lambda: now)
    req = store.create("oidc", "alice", 10)
    with pytest.raises(RuntimeError):
        store.create("oidc", "bob", 10)
    now = 56.0
    assert store.get(req.request_id) is None
