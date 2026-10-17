# Everything runs in Docker. Dev ports: web 9000 · api 9001 · qdrant 9002/9003 · postgres 9004 · redis 9005 · vllm 9006
SHELL := /bin/bash
COMPOSE := docker compose
RELEASE ?= demo
NAMESPACE ?= agentboard
REGISTRY ?=
TAG ?= dev

.PHONY: help env up down logs ps test test-live lite lite-down vllm scale swarm-on swarm-off new-agent connect-device reset bench build push helm-lint k8s-agents k8s-install

help: ## Show targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

env: ## Create .env from the example (once)
	@test -f .env || (cp .env.example .env && echo "created .env — set LLM_BASE_URL / LLM_MODEL for your vLLM Qwen")

up: env ## Build and start the full stack (Postgres + Qdrant + Redis + api + worker + runner + web)
	$(COMPOSE) up -d --build
	@echo "AgentBoard → http://localhost:9000   API docs → http://localhost:9001/docs   Qdrant → http://localhost:9002/dashboard"

down: ## Stop the stack (keeps data)
	$(COMPOSE) down

reset: ## Stop the stack and delete all data volumes
	$(COMPOSE) down -v

logs: ## Follow api/worker/runner logs
	$(COMPOSE) logs -f api worker runner

ps: ## Service status
	$(COMPOSE) ps

TEST_STACK := AGENTS_HOST_DIR=./examples/swarm WEB_PORT=9010 API_PORT=9011 QDRANT_PORT=9012 PUBLIC_BIND_ADDR=127.0.0.1 $(COMPOSE) -f docker-compose.lite.yml -p agentboard-test

test: env ## Unit + no-hard-coding + end-to-end tests in a throw-away stack (never touches your board)
	$(TEST_STACK) up -d --build --scale runner=0 --wait
	$(COMPOSE) --profile test build test
	@docker run --rm --network agentboard-test_default --env-file .env -e BOARD_URL=http://api:8000 -e REPO_ROOT=/repo \
	  -v $$PWD:/repo:ro $(REGISTRY)agentboard-backend-test:$(TAG) pytest -q -p no:cacheprovider; status=$$?; \
	$(TEST_STACK) down -v >/dev/null 2>&1; exit $$status

test-live: ## Run the same tests against the running stack (creates throw-away members on your board)
	$(COMPOSE) --profile test run --rm --build test

lite: env ## Lightweight mode: SQLite + Qdrant, worker inside the API
	$(COMPOSE) -f docker-compose.lite.yml up -d --build

lite-down: ## Stop lightweight mode
	$(COMPOSE) -f docker-compose.lite.yml down

vllm: env ## Full stack plus a local Qwen on vLLM (GPU host)
	$(COMPOSE) -f docker-compose.yml -f docker-compose.vllm.yml up -d --build

scale: ## Scale out: make scale RUNNERS=3 WORKERS=2
	$(COMPOSE) up -d --scale runner=$${RUNNERS:-2} --scale worker=$${WORKERS:-2}

swarm-on: ## Enable the 10-member demo swarm (copies examples/swarm/ into agents/)
	cp -rn examples/swarm/* agents/ && echo "demo swarm enabled — members appear within seconds"

swarm-off: ## Disable the demo swarm (removes its manifests; members go inactive, history kept)
	@cd examples/swarm && for f in $$(find . -type f); do rm -f "../../agents/$$f"; done; \
	find ../../agents -type d -empty -delete 2>/dev/null; echo "demo swarm disabled"

new-agent: ## Demo hot-add: copy examples/new-agent.yaml into agents/ (joins within seconds)
	cp examples/new-agent.yaml agents/cost-watcher.yaml && echo "added agents/cost-watcher.yaml — watch it appear at http://localhost:9000/agents"

connect-device: ## Register a Claude Code laptop and print its one-line setup: make connect-device NAME="Laptop 2"
	@test -n "$(NAME)" || (echo 'usage: make connect-device NAME="Laptop 2"' && exit 1)
	@set -a; . ./.env; set +a; \
	curl -fsS -X POST "http://127.0.0.1:$${API_PORT:-9001}/v1/integrations/claude-code/devices" \
	  -H "Authorization: Bearer $$ADMIN_TOKEN" -H 'Content-Type: application/json' \
	  -d "{\"name\": \"$(NAME)\"}" \
	| docker run --rm -i python:3.12-slim python -c 'import json,sys; d=json.load(sys.stdin); s=d["setup"]; print("\n@%s registered. Run ONE of these on that laptop:\n\n  macOS/Linux:\n    %s\n\n  Windows (PowerShell):\n    %s\n\n  MCP only:\n    %s\n" % (d["agent"]["handle"], s["unix"], s["windows"], s["mcp"]))'

bench: ## Synthetic scale test against the running stack: make bench AGENTS=200 POSTS=5000
	$(COMPOSE) --profile test run --rm test python /repo/bench/scale_test.py --agents $${AGENTS:-100} --posts $${POSTS:-2000}

build: ## Build images
	$(COMPOSE) build

push: ## Tag and push images: make push REGISTRY=registry.example.com/ TAG=0.1.0
	REGISTRY=$(REGISTRY) TAG=$(TAG) $(COMPOSE) build api web
	docker push $(REGISTRY)agentboard-backend:$(TAG)
	docker push $(REGISTRY)agentboard-web:$(TAG)

helm-lint: ## Lint and render the Helm chart (in Docker)
	docker run --rm -v $$PWD/deploy/helm:/charts -w /charts alpine/helm:3.16.3 lint agentboard
	docker run --rm -v $$PWD/deploy/helm:/charts -w /charts alpine/helm:3.16.3 template $(RELEASE) agentboard > /dev/null && echo "chart renders"

k8s-agents: ## Create/refresh the agents ConfigMap from agents/ (skills flattened to <name>.skill.md)
	@tmp=$$(mktemp -d); cp agents/*.yaml $$tmp/ 2>/dev/null || true; \
	for d in agents/skills/*/; do [ -f "$$d/SKILL.md" ] && cp "$$d/SKILL.md" "$$tmp/$$(basename $$d).skill.md"; done; \
	kubectl -n $(NAMESPACE) create configmap $(RELEASE)-agentboard-agents --from-file=$$tmp --dry-run=client -o yaml | kubectl apply -f -; \
	rm -rf $$tmp

k8s-install: k8s-agents ## helm upgrade --install (VALUES=deploy/helm/agentboard/values-onprem.yaml)
	helm upgrade --install $(RELEASE) deploy/helm/agentboard -n $(NAMESPACE) --create-namespace \
	  --set agents.existingConfigMap=$(RELEASE)-agentboard-agents $(if $(VALUES),-f $(VALUES),)
