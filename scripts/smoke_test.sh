#!/usr/bin/env bash
set -euo pipefail

BASE_URL="${BASE_URL:-http://127.0.0.1:8080}"
PROVIDER="${PROVIDER:-local-oidc}"
USER_ID="${USER_ID:-alice}"
OIDC_ISSUER="${OIDC_ISSUER:-http://127.0.0.1:9000}"
OIDC_CLIENT_ID="${OIDC_CLIENT_ID:-demo-client}"
OIDC_CLIENT_SECRET="${OIDC_CLIENT_SECRET:-demo-secret}"
CALLBACK_URL="${CALLBACK_URL:-${BASE_URL}/callback}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
TMP_HEADERS="$(mktemp)"
TMP_BODY="$(mktemp)"
trap 'rm -f "${TMP_HEADERS}" "${TMP_BODY}"' EXIT

echo "1) Health check..."
curl -fsS "${BASE_URL}/healthz" | grep -q '"status":"ok"'
curl -fsS "${BASE_URL}/readyz" | grep -q '"status":"ready"'

echo "2) Flow 1: Register provider '${PROVIDER}'..."
REG_CODE="$(curl -sS -o "${TMP_BODY}" -w '%{http_code}' -X POST "${BASE_URL}/providers" \
  -H "Content-Type: application/json" \
  -d "{\"provider\":\"${PROVIDER}\",\"plugin_provider\":\"oidc\",\"client_id\":\"${OIDC_CLIENT_ID}\",\"client_secret\":\"${OIDC_CLIENT_SECRET}\",\"provider_options\":{\"issuer_url\":\"${OIDC_ISSUER}\"}}")"
if [ "${REG_CODE}" != "201" ]; then
  echo "ERROR: POST /providers returned HTTP ${REG_CODE}: $(cat "${TMP_BODY}")" >&2
  exit 1
fi

echo "3) Flow 2: Connect user '${USER_ID}' and follow OIDC redirect to callback..."
CONN_CODE="$(curl -sS -o "${TMP_BODY}" -w '%{http_code}' -X POST "${BASE_URL}/providers/${PROVIDER}/users/${USER_ID}/connect" \
  -H "Content-Type: application/json" \
  -d "{\"redirect_url\":\"${CALLBACK_URL}\",\"scopes\":[\"openid\"]}")"
if [ "${CONN_CODE}" != "200" ]; then
  echo "ERROR: POST /connect returned HTTP ${CONN_CODE}: $(cat "${TMP_BODY}")" >&2
  exit 1
fi
CONNECT_JSON="$(cat "${TMP_BODY}")"
AUTH_URL="$("${PYTHON_BIN}" -c 'import json,sys; print(json.loads(sys.argv[1])["authorization_url"])' "${CONNECT_JSON}")"
CALLBACK_LOCATION="$(curl -sS -o /dev/null -w '%{redirect_url}' "${AUTH_URL}")"
if [ -z "${CALLBACK_LOCATION}" ]; then
  echo "ERROR: OIDC authorize endpoint did not return a redirect Location" >&2
  exit 1
fi
CB_CODE="$(curl -sS -o "${TMP_BODY}" -w '%{http_code}' "${CALLBACK_LOCATION}")"
if [ "${CB_CODE}" != "200" ]; then
  echo "ERROR: GET /callback returned HTTP ${CB_CODE}: $(cat "${TMP_BODY}")" >&2
  exit 1
fi
grep -q '"status":"connected"' "${TMP_BODY}"

echo "4) Flow 3: Request token asynchronously (202 + Location) and poll..."
CODE="$(curl -sS -D "${TMP_HEADERS}" -o "${TMP_BODY}" -w '%{http_code}' "${BASE_URL}/${PROVIDER}/${USER_ID}")"
if [ "${CODE}" != "202" ]; then
  echo "ERROR: expected HTTP 202 from GET /${PROVIDER}/${USER_ID}, got ${CODE}" >&2
  exit 1
fi
LOCATION="$(awk 'tolower($1)=="location:" {print $2}' "${TMP_HEADERS}" | tr -d '\r\n')"
if [ -z "${LOCATION}" ]; then
  echo "ERROR: missing Location header on 202 response" >&2
  exit 1
fi

for _ in $(seq 1 40); do
  POLL_CODE="$(curl -sS -o "${TMP_BODY}" -w '%{http_code}' "${BASE_URL}${LOCATION}")"
  if [ "${POLL_CODE}" = "200" ]; then
    "${PYTHON_BIN}" -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["status"]=="fulfilled" and d.get("access_token"); print("Smoke test passed: token received (value redacted).")' "${TMP_BODY}"
    exit 0
  fi
  sleep 0.2
done

echo "ERROR: timed out waiting for async token fulfillment" >&2
exit 1
