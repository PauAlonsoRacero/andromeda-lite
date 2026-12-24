# ============================================================
# ANDROMEDA — Comandos de desarrollo
# ============================================================

.PHONY: help start stop rebuild logs test clean models schema-lint

help:
	@echo "Andromeda — comandos disponibles:"
	@echo "  make start     Levanta todos los contenedores"
	@echo "  make stop      Para todos los contenedores"
	@echo "  make rebuild   Reconstruye desde cero (tras cambios de codigo)"
	@echo "  make logs      Muestra los logs del backend"
	@echo "  make test      Ejecuta los tests"
	@echo "  make schema-lint Linter de esquemas de herramientas (AND-89)"
	@echo "  make models    Lista tus modelos (o descarga los de MODELS="a b")"
	@echo "  make clean     Limpia contenedores e imagenes"

start:
	docker compose up -d
	@echo "Andromeda en http://localhost"

stop:
	docker compose down

rebuild:
	docker compose down
	-docker rmi andromeda-frontend andromeda-backend
	docker compose up -d --build
	@echo "Reconstruido. Andromeda en http://localhost"

logs:
	docker logs -f andromeda-backend

test:
	cd backend && python -m pytest ../tests/ -v

# AND-89: linter de esquemas/descripciones de herramientas nativas (falla con un error nuevo fuera del baseline)
schema-lint:
	cd backend && python ../scripts/schema_lint.py --check

models:
	@# Ollama corre en el host (no en Docker). Sin lista fija: dime qué quieres con MODELS="qwen3.5:9b qwen3-embedding:0.6b".
	@if [ -z "$(MODELS)" ]; then \
	  echo "Modelos instalados en tu Ollama:"; \
	  curl -fsS http://127.0.0.1:11434/api/tags | python3 -c "import sys,json; [print(' -',m['name']) for m in json.load(sys.stdin)['models']]"; \
	  echo 'Para descargar: make models MODELS="modelo1 modelo2"'; \
	else for m in $(MODELS); do ollama pull $$m; done; fi

clean:
	docker compose down -v
	-docker rmi andromeda-frontend andromeda-backend
