# Andromeda Lite · agent instructions

Single source of instructions for coding agents (Claude Code and others). Reply to the user in Spanish, directly.

## What this repository is
Public repository of Andromeda Lite, the free single-model edition (MIT). It currently holds the 1.1.0 snapshot (see `VERSION`). It is the public face of the project: new work is developed in the lab repository `Pruebas` and promoted here deliberately. Do not develop new features directly here unless the user asks.

## Scope
Per CONTRIBUTING.md, multi-AI orchestration, fine-tuning and the MLOps dashboard belong to the commercial Pro edition and are not part of Lite. Do not add them. Improvements to local inference, the linear orchestrator, file actions, MCP integration, UI and docs are in scope.

## Commands (as used by CI)
- Backend tests (Python 3.12): `ANDROMEDA_ENVIRONMENT=test PYTHONPATH=backend pytest tests/ -v --tb=long --cov=backend/app`. `make test` runs `cd backend && python -m pytest ../tests/ -v`.
- Compile check: `python -m compileall app` from `backend/`.
- Lint (advisory in CI): `ruff check backend/ --ignore E501,F401,E701,E702,E741,E402`.
- Frontend (Node 20): `cd frontend && npm ci && npm run lint && npm run build`.
- Security (advisory in CI): `pip-audit -r backend/requirements.txt` · `npm audit --omit=dev --audit-level=high` (in `frontend/`) · `bandit -ll -r backend/app`.
- Docker: `make start`, `make stop`, `make rebuild`. Desktop: `python desktop.py`; package with `python -m PyInstaller build_desktop.spec --noconfirm --clean`.

## Where things are
- backend/app: core, routes, mcp, memory, rag, skills, observability, hardware, models
- frontend (SolidJS), cli, config, scripts, tests, deploy, packaging
- docs: architecture.md, runbook.md, adr/, releases/

## How to work
- One focused change per pull request (CONTRIBUTING.md). Re-read a file before editing it.
- Tests first for behaviour changes. Never weaken a test or a check to make it pass; fix the implementation.
- If something is unclear or contradictory, stop and ask.
- A tool warning saying it ignores something is a finding: tell the user right away.
- The lint and security steps in `.github/workflows/ci.yml` end with `|| true` or `continue-on-error`: a green CI does not prove they pass. Run them yourself and report the result.
- State what was NOT tested on real macOS or Windows. Mark anything you could not run as BLOCKED.
- Check `scripts/sync_version.py` before changing any version number.

## Git policy
- Work on a branch `claude/<task>` and commit there when the user asked for the task. Never commit to main directly. Never rewrite history.
- Never push from a local session: the user pushes. Cloud sessions may push only `claude/*` branches (never main, tags or deletions).

## Protected: ask the user first
- `.env` files: never read or write them (`.env.example` is fine).
- `LICENSE` and `VERSION`.
