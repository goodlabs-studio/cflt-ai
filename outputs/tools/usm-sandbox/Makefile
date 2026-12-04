.PHONY: up down validate logs agent-logs
up:        ## render agent config from .env, start stack, create datagen connector
	@test -f .env || cp .env.example .env
	./render-agent-config.sh
	docker compose up -d --build
	./scripts/wait-and-datagen.sh
down:      ## stop and delete volumes
	docker compose down -v
validate:  ## run the checklist
	./scripts/validate.sh
logs:      ## tail all
	docker compose logs -f --tail=50
agent-logs:
	docker logs -f usm-agent
