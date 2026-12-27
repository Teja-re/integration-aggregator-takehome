SHELL := /usr/bin/env bash
PROFILE ?= oauth-platform
NAMESPACE ?= oauth-platform
DELETE_CLUSTER ?= false

.PHONY: up down bootstrap status test smoke perf

up:
	MINIKUBE_PROFILE=$(PROFILE) NAMESPACE=$(NAMESPACE) bash infra/minikube/setup.sh

bootstrap:
	NAMESPACE=$(NAMESPACE) bash infra/openbao/bootstrap.sh

down:
	MINIKUBE_PROFILE=$(PROFILE) NAMESPACE=$(NAMESPACE) DELETE_CLUSTER=$(DELETE_CLUSTER) bash infra/minikube/teardown.sh

status:
	kubectl get pods,svc,secrets -n $(NAMESPACE)

test:
	pytest -v service/tests

smoke:
	bash scripts/smoke_test.sh

perf:
	python3 scripts/perf_test.py --base-url $${BASE_URL:-http://127.0.0.1:8080} --requests $${REQUESTS:-60} --concurrencies $${CONCURRENCIES:-1,5,15}
