---
name: onboarding-de-repositorio
description: "Explica un repositorio desconocido y prepara una guía de incorporación: stack, estructura, puntos de entrada, cómo arrancarlo y probarlo y por dónde empezar a leer. Úsala cuando alguien llegue nuevo a un proyecto, quiera saber cómo está organizado un repositorio o por dónde empezar."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "list_dir find_files read_file find_symbol search_files write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Onboarding de repositorio"
  andromeda-triggers: "onboarding repositorio desconocido repo nuevo estructura del repo cómo está organizado por dónde empiezo por dónde empezar incorporación guía para nuevos punto de entrada codebase project structure where to start new to this repo estructura del projecte on començo"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering/skills/codebase-onboarding"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Reúne hechos del repositorio antes de explicar nada. Con un modelo pequeño, lee poco y bien.

1. **Estructura**: `list_dir` de la raíz y de un nivel en las carpetas de código (`src/`, `app/`, `backend/`, `cmd/`).
2. **Señales** (lee como mucho 8 archivos, las primeras 80 líneas de cada uno con `read_file`): README, CONTRIBUTING, `package.json` (bloque scripts), `pyproject.toml`, `Makefile`, `docker-compose.yml`, `.github/workflows/*`.
3. **Puntos de entrada**: `find_files` con `main.py`, `app.py`, `manage.py`, `index.ts`, `server.*`, `cmd/*/main.go`; confirma con `find_symbol` la función `main` o la app.
4. **Arrancar y probar**: copia los comandos exactos que aparecen en esos archivos (targets del Makefile, scripts de npm, configuración de pytest). Si no aparecen, escribe «no documentado»; no los inventes.
5. **Ajusta al público** (pregunta si no está claro): júnior → instalación, reglas y primera tarea; sénior → arquitectura, datos y operación; externo → límites de lo que puede tocar.
6. **Archivo**: si piden guardarlo, `write_file` en `docs/ONBOARDING.md` (pedirá confirmación).

## Ejemplo
| Apartado | Contenido |
|---|---|
| Stack | Python 3.12 + FastAPI, PostgreSQL, React (Vite) |
| Arranque | `make dev` (Makefile, objetivo dev) |
| Tests | `pytest -q` (pyproject: `[tool.pytest.ini_options]`) |
| Empieza por | `backend/app/main.py` → rutas en `backend/app/routes/` |

## Cuándo no usarla
Si piden decidir una arquitectura nueva (arquitectura) o documentar a fondo un único módulo (technical-writing).

## Formato de salida
Secciones: Qué es, Stack, Estructura (árbol corto), Puntos de entrada, Arrancar, Probar, Por dónde empezar (3 archivos), Dudas abiertas.

## Verificación
Cada comando y cada ruta citados existen en el repositorio; lo que no se encontró aparece como «no documentado».
