COMPOSE = docker compose -f infra/docker-compose.yml

.PHONY: up down logs test lint seed-demo

up:
	$(COMPOSE) up --build -d

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f

seed-demo:
	$(COMPOSE) exec -T backend python -m app.db.seed

test:
	cd backend && pytest

lint:
	cd backend && ruff check . && black --check . && mypy app
	cd frontend && npm run lint && npm run format:check
