# Performance Report

## Environment Note

Measured locally on Windows (Python 3.12.2) against:
- Service: Flask app served by Werkzeug threaded HTTP server (`127.0.0.1:18180`)
- OAuth backend: `service/tests/fake_openbao.py` (in-memory HTTP fake, **not** real OpenBao/minikube)
- OIDC provider: `scripts/local_oidc_server.py` (`127.0.0.1:19100`)

The GitHub Actions `e2e-minikube` job runs the same script against real OpenBao + `oauthapp` + gunicorn in minikube and uploads the fresh `perf-report` artifact.

## Command

```bash
python scripts/perf_test.py \
  --base-url http://127.0.0.1:18180 \
  --oidc-issuer http://127.0.0.1:19100 \
  --setup \
  --requests 60 \
  --concurrencies 1,5,15 \
  --markdown-out PERF_REPORT.md
```

## Results

| Concurrency | Requests | Succeeded | Failed | Throughput (req/s) | Enqueue p50/p95 (ms) | E2E p50/p95 (ms) |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 60 | 60 | 0 | 72.35 | 3.21 / 16.7 | 6.33 / 33.26 |
| 5 | 60 | 60 | 0 | 144.02 | 8.26 / 20.54 | 30.82 / 47.5 |
| 15 | 60 | 60 | 0 | 143.38 | 27.5 / 31.86 | 92.17 / 117.91 |

## Observations

- Throughput doubles from concurrency 1 (`72.35 req/s`) to concurrency 5 (`144.02 req/s`), then plateaus at concurrency 15 (`143.38 req/s`) while E2E p50/p95 climbs from `30.82 / 47.5 ms` to `92.17 / 117.91 ms` because the single `TokenWorker` thread serializes OpenBao calls.
- `run_one_request()` opens a fresh TCP connection per call (no per-thread `requests.Session` reuse), so client-side TCP overhead adds to measured latency on localhost.
