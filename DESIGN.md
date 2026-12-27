# Design Document: Integration Aggregator

## Architecture

A single Python/Flask service deployed on minikube via Helm, backed solely by OpenBao (`v2.7.4`) running `openbao-plugin-secrets-oauthapp` (`v3.4.3`) mounted at `oauth2/`.

- **OpenBao** holds all client secrets and OAuth tokens (access + refresh) and handles code exchange and transparent refresh before expiry.
- **oauth-broker** orchestrates provider registration, CSRF `state` tracking, callback handoff, and async token retrieval. It persists nothing to disk and caches no tokens.

```mermaid
flowchart LR
  Caller -->|"POST /providers<br/>POST /providers/{p}/users/{u}/connect<br/>GET /callback<br/>GET /{p}/{u} (202 + Location)<br/>GET /requests/{id}"| Service["oauth-broker<br/>1 gunicorn worker, 8 threads"]
  Service --> State["StateStore (memory)<br/>Lock + monotonic TTL"]
  Service --> Req["RequestStore (memory)<br/>Lock + state machine"]
  Service --> Q["queue.Queue (bounded)"]
  Q --> Worker["TokenWorker thread"]
  Worker --> Req
  Service -->|"X-Vault-Token (scoped policy)"| OpenBao["OpenBao 2.7.4 + oauthapp v3.4.3"]
  Worker -->|"GET /v1/oauth2/creds/{cred}"| OpenBao
  OpenBao --> IdP["GitHub / Local OIDC Provider"]
```

## API Mapping

| Endpoint | Behavior |
| --- | --- |
| `POST /providers` | Calls `PUT /v1/oauth2/servers/{provider}`; returns `201` without echoing `client_secret`. |
| `POST /providers/{provider}/users/{user}/connect` | Stores random single-use `state`, calls `PUT /v1/oauth2/auth-code-url`, returns `200` with `authorization_url` and `state`. |
| `GET /callback` | Consumes `state` atomically (including on `?error=`), hashes `(provider, user)` to `cred-<sha256>`, calls `PUT /v1/oauth2/creds/{cred}`. |
| `GET /{provider}/{user}` | Enqueues async job and returns `202 Accepted` with `Location: /requests/{id}` (or `503` if queue full). |
| `GET /requests/{id}` | Returns `202` while pending/processing, `200` with token (`Cache-Control: no-store`) when fulfilled, or `404`/`502`/`504` on failure. |
| `GET /healthz`, `GET /readyz` | Liveness and worker-thread readiness probes. |

## Note on Plugin Version & Second Provider

- `README.md` hints mention `config/auth-code-url` from `oauthapp` v2. This implementation pins `openbao-plugin-secrets-oauthapp` **`v3.4.3`**, whose README removed `config/auth_code_url` in favor of **`PUT /v1/oauth2/auth-code-url`** (write operation so `state` stays in the request body instead of query logs).
- Automated CI uses `scripts/local_oidc_server.py` (an OIDC provider supporting discovery, `/authorize`, and `/token`) registered through `POST /providers`. GitHub is supported via `plugin_provider: "github"`.

## Key Safety & Concurrency Choices

- **Random, single-use, expiring `state`:** `service/app/state_store.py` uses `secrets.token_urlsafe(32)`, `time.monotonic()`, a `threading.Lock`, and immediate `pop()` on consume.
- **Collision-free credential names:** `service/app/naming.py` hashes length-prefixed `f"{len(provider)}:{provider}|{len(user_id)}:{user_id}"` with SHA-256 (`cred-<64 hex>`), preventing delimiter collisions such as `("a-b", "c")` vs `("a", "b-c")`.
- **Exactly-once async execution:** `service/app/request_store.py` uses 256-bit unguessable IDs and transitions strictly `pending -> processing -> fulfilled | failed` under a lock so duplicate worker runs cannot re-fetch.
- **No secret leakage in logs:** `service/gunicorn.conf.py` uses `%(U)s` (path only, omitting query strings so `/callback?code=...&state=...` is never logged). `service/app/logging_setup.py` adds a regex `RedactingFilter` as defense in depth.
- **Least-privilege OpenBao access:** `infra/openbao/service-policy.hcl` grants only `oauth2/servers`, `oauth2/servers/*`, `oauth2/auth-code-url`, and `oauth2/creds/*`. `bootstrap.sh` creates a scoped orphan periodic token (`-orphan -period=24h`) in Secret `oauth-broker-openbao`; the service never receives the root token.
- **Timeouts on every OpenBao call:** `service/app/openbao_client.py` passes `(connect_timeout, read_timeout)` on every request and maps timeout -> `504`, connection/auth/4xx/5xx -> `502`, missing -> `404` without exposing raw payloads.

## What Breaks at >1 Replica (and How to Fix It)

Because `StateStore`, `RequestStore`, and `job_queue` live in process memory, gunicorn runs `workers = 1` (`threads = 8`) and the Helm chart sets `replicaCount: 1`. At >1 replica or >1 worker:
- `/callback` can land on a different pod than `/connect` and reject a valid `state`.
- `GET /requests/{id}` can hit a pod that does not own the request record and return `404`.
- **Fix:** move OAuth `state` (atomic `GETDEL` with TTL) and request state into Redis, and dispatch jobs through a durable queue (Redis Streams, SQS, or RabbitMQ).

## OpenBao Mode & Production Changes

`infra/openbao/values.yaml` runs OpenBao in **standalone mode** with single-node **Raft integrated storage** (OpenBao 2.7.0 removed the legacy `file` backend) and stores the unseal key + root token in a local Kubernetes Secret (`openbao-init`) strictly for single-node minikube automation.

For production:
1. Scale Raft integrated storage to 3+ replicas (HA) and replace `openbao-init` with cloud KMS auto-unseal.
2. Replace the static periodic token secret with OpenBao's **Kubernetes Auth Method** bound to a dedicated ServiceAccount.
3. Enable TLS on OpenBao and terminate HTTPS in front of `oauth-broker`.
4. Externalize `state`, request state, and the worker queue as described above, and add a worker pool + low-cardinality Prometheus metrics.
