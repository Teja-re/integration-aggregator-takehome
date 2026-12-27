import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import math
import statistics
import time
from typing import Any

import requests


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, math.ceil(pct / 100.0 * len(ordered)) - 1))
    return ordered[rank]


def setup_user(
    session: requests.Session,
    base_url: str,
    provider: str,
    user_id: str,
    oidc_issuer: str,
    client_id: str,
    client_secret: str,
) -> None:
    callback_url = f"{base_url}/callback"
    reg = session.post(
        f"{base_url}/providers",
        json={
            "provider": provider,
            "plugin_provider": "oidc",
            "client_id": client_id,
            "client_secret": client_secret,
            "provider_options": {"issuer_url": oidc_issuer},
        },
        timeout=5.0,
    )
    reg.raise_for_status()

    conn = session.post(
        f"{base_url}/providers/{provider}/users/{user_id}/connect",
        json={"redirect_url": callback_url, "scopes": ["openid"]},
        timeout=5.0,
    )
    conn.raise_for_status()
    auth_url = conn.json()["authorization_url"]

    oidc_resp = session.get(auth_url, allow_redirects=False, timeout=5.0)
    if oidc_resp.status_code != 302:
        raise RuntimeError(f"expected 302 from OIDC authorize, got {oidc_resp.status_code}")

    cb = session.get(oidc_resp.headers["Location"], timeout=5.0)
    cb.raise_for_status()


def run_one_request(
    base_url: str,
    provider: str,
    user_id: str,
    poll_timeout: float,
) -> tuple[bool, float, float, int]:
    start = time.perf_counter()
    try:
        resp = requests.get(f"{base_url}/{provider}/{user_id}", timeout=5.0)
    except requests.RequestException:
        elapsed = (time.perf_counter() - start) * 1000.0
        return False, elapsed, elapsed, 0

    enqueue_ms = (time.perf_counter() - start) * 1000.0
    if resp.status_code != 202:
        return False, enqueue_ms, enqueue_ms, resp.status_code

    location = resp.headers.get("Location") or f"/requests/{resp.json()['request_id']}"
    deadline = time.monotonic() + poll_timeout
    while time.monotonic() < deadline:
        try:
            poll = requests.get(f"{base_url}{location}", timeout=5.0)
        except requests.RequestException:
            total_ms = (time.perf_counter() - start) * 1000.0
            return False, enqueue_ms, total_ms, 0
        if poll.status_code == 200:
            total_ms = (time.perf_counter() - start) * 1000.0
            return True, enqueue_ms, total_ms, 200
        if poll.status_code != 202:
            total_ms = (time.perf_counter() - start) * 1000.0
            return False, enqueue_ms, total_ms, poll.status_code
        time.sleep(0.005)

    total_ms = (time.perf_counter() - start) * 1000.0
    return False, enqueue_ms, total_ms, 408


def run_level(
    base_url: str,
    provider: str,
    user_id: str,
    total_requests: int,
    concurrency: int,
    poll_timeout: float,
) -> dict[str, Any]:
    enqueue_latencies: list[float] = []
    e2e_latencies: list[float] = []
    failures: dict[int, int] = {}
    ok_count = 0

    wall_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [
            pool.submit(run_one_request, base_url, provider, user_id, poll_timeout)
            for _ in range(total_requests)
        ]
        for fut in as_completed(futures):
            ok, enqueue_ms, total_ms, status = fut.result()
            if ok:
                ok_count += 1
                enqueue_latencies.append(enqueue_ms)
                e2e_latencies.append(total_ms)
            else:
                failures[status] = failures.get(status, 0) + 1
    wall_seconds = time.perf_counter() - wall_start

    return {
        "concurrency": concurrency,
        "total_requests": total_requests,
        "succeeded": ok_count,
        "failed": total_requests - ok_count,
        "failure_status_counts": failures,
        "wall_seconds": round(wall_seconds, 3),
        "throughput_rps": round(ok_count / wall_seconds, 2) if wall_seconds > 0 else 0.0,
        "enqueue_ms": {
            "p50": round(percentile(enqueue_latencies, 50), 2),
            "p95": round(percentile(enqueue_latencies, 95), 2),
            "p99": round(percentile(enqueue_latencies, 99), 2),
            "mean": round(statistics.mean(enqueue_latencies), 2) if enqueue_latencies else 0.0,
        },
        "e2e_ms": {
            "p50": round(percentile(e2e_latencies, 50), 2),
            "p95": round(percentile(e2e_latencies, 95), 2),
            "p99": round(percentile(e2e_latencies, 99), 2),
            "mean": round(statistics.mean(e2e_latencies), 2) if e2e_latencies else 0.0,
        },
    }


def render_markdown(results: list[dict[str, Any]], base_url: str) -> str:
    lines = [
        "# Performance Report",
        "",
        f"Target: `{base_url}`",
        "",
        "| Concurrency | Requests | Succeeded | Failed | Throughput (req/s) | Enqueue p50/p95 (ms) | E2E p50/p95 (ms) |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        lines.append(
            f"| {r['concurrency']} | {r['total_requests']} | {r['succeeded']} | {r['failed']} "
            f"| {r['throughput_rps']} | {r['enqueue_ms']['p50']} / {r['enqueue_ms']['p95']} "
            f"| {r['e2e_ms']['p50']} / {r['e2e_ms']['p95']} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark async token retrieval flow.")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--provider", default="local-oidc")
    parser.add_argument("--user-id", default="bench-user")
    parser.add_argument("--requests", type=int, default=60)
    parser.add_argument("--concurrencies", default="1,5,15")
    parser.add_argument("--poll-timeout", type=float, default=15.0)
    parser.add_argument("--setup", action="store_true")
    parser.add_argument("--oidc-issuer", default="http://127.0.0.1:9000")
    parser.add_argument("--client-id", default="demo-client")
    parser.add_argument("--client-secret", default="demo-secret")
    parser.add_argument("--markdown-out", default="")
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")
    if args.setup:
        setup_user(
            requests.Session(),
            base_url,
            args.provider,
            args.user_id,
            args.oidc_issuer,
            args.client_id,
            args.client_secret,
        )

    levels = [int(x.strip()) for x in args.concurrencies.split(",") if x.strip()]
    results = [
        run_level(base_url, args.provider, args.user_id, args.requests, c, args.poll_timeout)
        for c in levels
    ]
    print(json.dumps({"base_url": base_url, "results": results}, indent=2))
    if args.markdown_out:
        with open(args.markdown_out, "w", encoding="utf-8") as fh:
            fh.write(render_markdown(results, base_url))


if __name__ == "__main__":
    main()
