# Estimator — AI pipe takeoff.  `make help` lists the targets.
SHELL := /bin/bash
PYTHON ?= python3.12
VENV   := backend/.venv
PY     := $(VENV)/bin/python
API_PORT ?= 8000
WEB_PORT ?= 5173
IMAGE  ?= estimator:latest
# The dev server's origin, trusted by the API in development only (production trusts none).
DEV_CORS := CORS_ORIGINS="$${CORS_ORIGINS-http://localhost:$(WEB_PORT),http://127.0.0.1:$(WEB_PORT)}"

.DEFAULT_GOAL := help
.PHONY: help install install-backend install-frontend dev backend frontend ci test test-backend test-frontend eval realset build docker docker-run up clean

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

install: install-backend install-frontend ## Create the backend venv and install all dependencies

install-backend:
	test -x $(PY) || $(PYTHON) -m venv $(VENV)
	$(PY) -m pip install --upgrade pip
	$(PY) -m pip install -r backend/requirements-dev.txt
	test -f backend/.env || cp backend/.env.example backend/.env

install-frontend:
	cd frontend && npm ci

dev: ## Run API (:8000, auto-reload) and web app (:5173) together; Ctrl-C stops both
	@echo "API  http://localhost:$(API_PORT)/api/docs"
	@echo "App  http://localhost:$(WEB_PORT)"
	@trap 'kill 0' INT TERM EXIT; \
	  (cd backend && $(DEV_CORS) .venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port $(API_PORT)) & \
	  (cd frontend && VITE_API_PROXY=http://localhost:$(API_PORT) VITE_PORT=$(WEB_PORT) npm run dev) & \
	  wait

backend: ## Run only the API (:8000, auto-reload)
	cd backend && $(DEV_CORS) .venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port $(API_PORT)

frontend: ## Run only the web app dev server (:5173)
	cd frontend && VITE_API_PROXY=http://localhost:$(API_PORT) VITE_PORT=$(WEB_PORT) npm run dev

ci: ## Every CI check on this machine (backend, postgres, accuracy, frontend, licences, audit, docker); run before pushing
	scripts/ci_local.sh

test: test-backend test-frontend ## Run every test suite

test-backend: ## Backend unit + end-to-end tests
	cd backend && .venv/bin/pytest

test-frontend: ## Frontend typecheck, lint and tests
	cd frontend && npm run typecheck && npm run lint && npm test

eval: ## Full-stack accuracy report on the synthetic sets (writes docs/ACCURACY.md)
	$(PY) backend/scripts/evaluate.py --write

realset: ## Client-set table: the engine on samples/vector_set.pdf vs its frozen reference (REALSET_ARGS="--save /tmp/run.json")
	cd backend && LLM_DISABLED=1 $(abspath $(PY)) scripts/realset/full_set.py $(REALSET_ARGS)

build: ## Production build of the web app (served by the API from frontend/dist)
	cd frontend && npm run build

docker: ## Build the Docker image
	docker build -t $(IMAGE) .

docker-run: docker ## Run the image on localhost:8000 with a persistent data volume
	docker run --rm -p 127.0.0.1:8000:8000 -v estimator-data:/data $$(test -f backend/.env && echo --env-file backend/.env) -e DATA_DIR=/data $(IMAGE)

up: ## docker compose up --build
	docker compose up --build

clean: ## Remove build output and caches (keeps data and the venv)
	rm -rf frontend/dist backend/.pytest_cache
	find backend -name __pycache__ -type d -prune -exec rm -rf {} +
