#!/usr/bin/env bash
set -euo pipefail

PROFILE="${MINIKUBE_PROFILE:-oauth-platform}"
NAMESPACE="${NAMESPACE:-oauth-platform}"
DELETE_CLUSTER="${DELETE_CLUSTER:-false}"

if command -v helm >/dev/null 2>&1 && kubectl config get-contexts "${PROFILE}" >/dev/null 2>&1; then
  kubectl config use-context "${PROFILE}" >/dev/null 2>&1 || true
  if helm status openbao -n "${NAMESPACE}" >/dev/null 2>&1; then
    echo "Uninstalling OpenBao Helm release..."
    helm uninstall openbao -n "${NAMESPACE}"
  fi
  if helm status oauth-broker -n "${NAMESPACE}" >/dev/null 2>&1; then
    echo "Uninstalling oauth-broker Helm release..."
    helm uninstall oauth-broker -n "${NAMESPACE}"
  fi
fi

if command -v kubectl >/dev/null 2>&1 && kubectl config get-contexts "${PROFILE}" >/dev/null 2>&1; then
  echo "Deleting namespace '${NAMESPACE}' (if present)..."
  kubectl delete namespace "${NAMESPACE}" --ignore-not-found --wait=true
fi

if [ "${DELETE_CLUSTER}" = "true" ] && command -v minikube >/dev/null 2>&1; then
  if minikube status -p "${PROFILE}" >/dev/null 2>&1; then
    echo "Deleting minikube profile '${PROFILE}'..."
    minikube delete -p "${PROFILE}"
  fi
fi

echo "Teardown complete."
