#!/usr/bin/env bash
set -euo pipefail

PROFILE="${MINIKUBE_PROFILE:-oauth-platform}"
NAMESPACE="${NAMESPACE:-oauth-platform}"
OPENBAO_CHART_VERSION="${OPENBAO_CHART_VERSION:-}"
IMAGE_REPO="${IMAGE_REPO:-oauth-broker}"
IMAGE_TAG="${IMAGE_TAG:-local}"
IMAGE_PULL_POLICY="${IMAGE_PULL_POLICY:-IfNotPresent}"
CALLBACK_URL="${CALLBACK_URL:-http://127.0.0.1:8080/callback}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"

require_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "ERROR: required command '$1' not found in PATH" >&2
    exit 1
  fi
}

require_cmd minikube
require_cmd kubectl
require_cmd helm
require_cmd python3

if ! minikube status -p "${PROFILE}" >/dev/null 2>&1; then
  echo "Starting minikube profile '${PROFILE}'..."
  minikube start -p "${PROFILE}" --driver="${MINIKUBE_DRIVER:-docker}" --cpus="${MINIKUBE_CPUS:-2}" --memory="${MINIKUBE_MEMORY:-4096}"
else
  echo "minikube profile '${PROFILE}' is already running."
fi

kubectl config use-context "${PROFILE}" >/dev/null
kubectl create namespace "${NAMESPACE}" --dry-run=client -o yaml | kubectl apply -f - >/dev/null

helm repo add openbao https://openbao.github.io/openbao-helm --force-update >/dev/null
helm repo update openbao >/dev/null

BAO_HELM_ARGS=(
  upgrade --install openbao openbao/openbao
  --namespace "${NAMESPACE}"
  --values "${ROOT_DIR}/infra/openbao/values.yaml"
)
if [ -n "${OPENBAO_CHART_VERSION}" ]; then
  BAO_HELM_ARGS+=(--version "${OPENBAO_CHART_VERSION}")
fi

echo "Installing/upgrading OpenBao Helm release..."
helm "${BAO_HELM_ARGS[@]}"

NAMESPACE="${NAMESPACE}" bash "${ROOT_DIR}/infra/openbao/bootstrap.sh"

# Build and load the local service image only when not deploying a published ghcr.io image.
if [ "${IMAGE_REPO}" = "oauth-broker" ]; then
  if [ "${FORCE_REBUILD:-false}" = "true" ] || ! minikube image ls -p "${PROFILE}" | grep -q "${IMAGE_REPO}:${IMAGE_TAG}"; then
    require_cmd docker
    echo "Building local image ${IMAGE_REPO}:${IMAGE_TAG}..."
    docker build -t "${IMAGE_REPO}:${IMAGE_TAG}" "${ROOT_DIR}/service"
    echo "Loading image into minikube profile '${PROFILE}'..."
    minikube image load -p "${PROFILE}" "${IMAGE_REPO}:${IMAGE_TAG}"
  else
    echo "Image ${IMAGE_REPO}:${IMAGE_TAG} already loaded in minikube profile '${PROFILE}'."
  fi
  IMAGE_PULL_POLICY="Never"
fi

echo "Installing/upgrading oauth-broker Helm release..."
helm upgrade --install oauth-broker "${ROOT_DIR}/charts/oauth-broker" \
  --namespace "${NAMESPACE}" \
  --set "image.repository=${IMAGE_REPO}" \
  --set "image.tag=${IMAGE_TAG}" \
  --set "image.pullPolicy=${IMAGE_PULL_POLICY}" \
  --set "config.openbaoAddr=http://openbao.${NAMESPACE}.svc.cluster.local:8200" \
  --set "config.callbackUrl=${CALLBACK_URL}" \
  --wait --timeout=120s

echo "Cluster ready (namespace=${NAMESPACE})."
