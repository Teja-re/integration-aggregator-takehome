#!/usr/bin/env bash
set -euo pipefail

NAMESPACE="${NAMESPACE:-oauth-platform}"
OPENBAO_POD="${OPENBAO_POD:-openbao-0}"
INIT_SECRET="${INIT_SECRET:-openbao-init}"
SERVICE_TOKEN_SECRET="${SERVICE_TOKEN_SECRET:-oauth-broker-openbao}"
POLICY_NAME="${POLICY_NAME:-oauth-broker}"
PLUGIN_NAME="${PLUGIN_NAME:-oauthapp}"
MOUNT_PATH="${MOUNT_PATH:-oauth2}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
POLICY_FILE="${SCRIPT_DIR}/service-policy.hcl"

bao_exec() {
  kubectl exec -n "${NAMESPACE}" "${OPENBAO_POD}" -- env BAO_ADDR="http://127.0.0.1:8200" "$@"
}

echo "Waiting for pod ${OPENBAO_POD} to be created..."
until kubectl get pod -n "${NAMESPACE}" "${OPENBAO_POD}" >/dev/null 2>&1; do
  sleep 2
done

echo "Waiting for OpenBao container to start..."
for i in $(seq 1 90); do
  STARTED="$(kubectl get pod -n "${NAMESPACE}" "${OPENBAO_POD}" -o jsonpath='{.status.containerStatuses[0].started}' 2>/dev/null || true)"
  if [ "${STARTED}" = "true" ]; then
    break
  fi
  INIT_TERM="$(kubectl get pod -n "${NAMESPACE}" "${OPENBAO_POD}" -o jsonpath='{.status.initContainerStatuses[0].state.terminated.exitCode}' 2>/dev/null || true)"
  if [ -n "${INIT_TERM}" ] && [ "${INIT_TERM}" != "0" ]; then
    echo "ERROR: initContainer failed with exit code ${INIT_TERM}" >&2
    kubectl logs -n "${NAMESPACE}" "${OPENBAO_POD}" -c install-oauthapp-plugin >&2 || true
    exit 1
  fi
  sleep 2
done
STARTED="$(kubectl get pod -n "${NAMESPACE}" "${OPENBAO_POD}" -o jsonpath='{.status.containerStatuses[0].started}' 2>/dev/null || true)"
if [ "${STARTED}" != "true" ]; then
  echo "ERROR: ${OPENBAO_POD} did not start within 180s" >&2
  kubectl describe pod -n "${NAMESPACE}" "${OPENBAO_POD}" >&2 || true
  exit 1
fi

STATUS_JSON=""
for _ in $(seq 1 15); do
  STATUS_JSON="$(bao_exec bao status -format=json 2>/dev/null || true)"
  if [ -n "${STATUS_JSON}" ]; then
    break
  fi
  sleep 2
done
if [ -z "${STATUS_JSON}" ]; then
  echo "ERROR: bao status returned empty output" >&2
  kubectl logs -n "${NAMESPACE}" "${OPENBAO_POD}" --tail=40 >&2 || true
  exit 1
fi
INITIALIZED="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("initialized", False))' "${STATUS_JSON}")"

if [ "${INITIALIZED}" != "True" ]; then
  echo "Initializing OpenBao (single unseal share for local minikube)..."
  INIT_JSON="$(bao_exec bao operator init -key-shares=1 -key-threshold=1 -format=json)"
  UNSEAL_KEY="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["unseal_keys_b64"][0])' "${INIT_JSON}")"
  ROOT_TOKEN="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["root_token"])' "${INIT_JSON}")"
  kubectl create secret generic "${INIT_SECRET}" -n "${NAMESPACE}" \
    --from-literal=unseal-key="${UNSEAL_KEY}" \
    --from-literal=root-token="${ROOT_TOKEN}" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
fi

if ! kubectl get secret -n "${NAMESPACE}" "${INIT_SECRET}" >/dev/null 2>&1; then
  echo "ERROR: OpenBao is already initialized, but secret ${INIT_SECRET} is missing." >&2
  exit 1
fi

UNSEAL_KEY="$(kubectl get secret -n "${NAMESPACE}" "${INIT_SECRET}" -o jsonpath='{.data.unseal-key}' | base64 -d)"
ROOT_TOKEN="$(kubectl get secret -n "${NAMESPACE}" "${INIT_SECRET}" -o jsonpath='{.data.root-token}' | base64 -d)"

STATUS_JSON="$(bao_exec bao status -format=json 2>/dev/null || true)"
SEALED="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("sealed", True))' "${STATUS_JSON}")"
if [ "${SEALED}" = "True" ]; then
  echo "Unsealing OpenBao..."
  bao_exec bao operator unseal "${UNSEAL_KEY}" >/dev/null
fi

echo "Registering plugin ${PLUGIN_NAME} (if needed)..."
PLUGIN_SHA="$(bao_exec cat /opt/openbao/plugins/oauthapp.sha256 | tr -d '[:space:]')"
if [ -z "${PLUGIN_SHA}" ]; then
  echo "ERROR: missing /opt/openbao/plugins/oauthapp.sha256 in ${OPENBAO_POD}" >&2
  exit 1
fi

bao_exec env BAO_TOKEN="${ROOT_TOKEN}" bao plugin register \
  -sha256="${PLUGIN_SHA}" \
  -command="${PLUGIN_NAME}" \
  secret "${PLUGIN_NAME}" >/dev/null

echo "Enabling secrets engine at ${MOUNT_PATH}/ (if not already enabled)..."
MOUNTS_JSON="$(bao_exec env BAO_TOKEN="${ROOT_TOKEN}" bao secrets list -format=json)"
ALREADY_MOUNTED="$(python3 -c 'import json,sys; print((sys.argv[2].rstrip("/")+"/") in json.loads(sys.argv[1]))' "${MOUNTS_JSON}" "${MOUNT_PATH}")"
if [ "${ALREADY_MOUNTED}" != "True" ]; then
  bao_exec env BAO_TOKEN="${ROOT_TOKEN}" bao secrets enable -path="${MOUNT_PATH}" "${PLUGIN_NAME}" >/dev/null
fi

echo "Applying least-privilege policy ${POLICY_NAME}..."
kubectl exec -i -n "${NAMESPACE}" "${OPENBAO_POD}" -- \
  env BAO_ADDR="http://127.0.0.1:8200" BAO_TOKEN="${ROOT_TOKEN}" \
  bao policy write "${POLICY_NAME}" - < "${POLICY_FILE}" >/dev/null

# Reuse existing scoped token if it is still valid; never give the root token to the service.
NEED_NEW_TOKEN="true"
if kubectl get secret -n "${NAMESPACE}" "${SERVICE_TOKEN_SECRET}" >/dev/null 2>&1; then
  EXISTING_TOKEN="$(kubectl get secret -n "${NAMESPACE}" "${SERVICE_TOKEN_SECRET}" -o jsonpath='{.data.token}' | base64 -d || true)"
  if [ -n "${EXISTING_TOKEN}" ] && bao_exec env BAO_TOKEN="${EXISTING_TOKEN}" bao token lookup >/dev/null 2>&1; then
    NEED_NEW_TOKEN="false"
  fi
fi

if [ "${NEED_NEW_TOKEN}" = "true" ]; then
  echo "Creating scoped service token stored in secret ${SERVICE_TOKEN_SECRET}..."
  TOKEN_JSON="$(bao_exec env BAO_TOKEN="${ROOT_TOKEN}" bao token create -policy="${POLICY_NAME}" -orphan -period=24h -format=json)"
  SERVICE_TOKEN="$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["auth"]["client_token"])' "${TOKEN_JSON}")"
  kubectl create secret generic "${SERVICE_TOKEN_SECRET}" -n "${NAMESPACE}" \
    --from-literal=token="${SERVICE_TOKEN}" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
fi

echo "OpenBao bootstrap complete (namespace=${NAMESPACE}, mount=${MOUNT_PATH}/, policy=${POLICY_NAME})."
