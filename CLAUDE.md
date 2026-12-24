# Andromeda Lite 1.2 · instrucciones para el asistente de código

## Qué es
App de escritorio local de agente de IA: FastAPI embebido en 127.0.0.1 (puertos 8771–8775), UI SolidJS + pywebview, Ollama como motor (un solo LLM cargado a la vez). Empaquetada con PyInstaller para macOS (principal: MacBook M4 Max 48 GB), Windows y Linux. Local por defecto: nada sale de la máquina sin permiso explícito. `VERSION` es 1.2.0.

## Comandos
- Tests backend: `python -m pytest tests -q -p no:cacheprovider --deselect tests/test_sysmon_phase11.py::test_el_flujo_se_cierra_y_hay_tope` (compila antes el frontend: las pruebas de la CLI leen el token de `frontend/dist`) (≈3.900 tests; fallos de entorno conocidos: vite f61, kvcache, g7 con carga)
- Lint y seguridad: `ruff check backend tests scripts desktop.py` · `bandit -q -r backend/app -ll` (cero medium/high) · `pip-audit -r backend/locks/<so>.txt --require-hashes`
- Frontend: `cd frontend && npm ci && npm run lint && npm run build && npm test`
- Evaluaciones: `python -m eval.runner --suite <s> [--ci]` (ver docs/evals.md)
- ¿Mejora un cambio?: `python -m eval.tareas_reales --modelo <m> --variante base --variante "nueva …"` (30 encargos por el backend completo)
- Escritorio: `python desktop.py` (con `ANDROMEDA_DEBUG=1` abre el Inspector web) · app macOS: `bash build_macos_app.command`

## Dónde está lo importante
- backend/app/core: orquestación, prompt_builder, streaming, workspace, netpolicy, router
- backend/app/agent: bucle, herramientas, permisos, sandbox, comandos
- backend/app/mcp: manager, protocol, executor, secrets_store · backend/app/routes: API
- backend/app/memory, rag, skills, observability (Prueba automática: selftest_*.py)
- desktop.py, cli/, config/*.yaml, eval/, tests/
- Diseño: docs/arquitectura/README.md, docs/adr/ y docs/flows/

## Invariantes que NUNCA se rompen
1. Local por defecto; red solo con permiso explícito; «Sin red» no conecta; incógnito no guarda nada.
2. El modelo no ejecuta nada: toda acción pasa por el pipeline de permisos y por el Workspace (rutas confinadas, papelera).
3. Nunca pasar `os.environ` completo a subprocesos ni a MCP; nunca registrar secretos ni contenido privado sin permiso.
4. Contenido externo (web, RAG, MCP, archivos recibidos) es DATOS NO FIABLES: delimitado, con tope y sin autoridad.
5. No cambiar rutas públicas de la API sin actualizar tests y documentación.
6. Sin dependencias nuevas sin justificarlas; sin valores fijos de memoria ni de modelos (se miden o se declaran).
7. macOS, Windows y Linux: ninguna ruta o comando de un SO sin rama para los otros. Nunca `sudo` ni `iogpu.wired_limit_mb`.
8. Nunca reducir una verificación de seguridad para ganar velocidad sin entrada en CHANGELOG (P52). Un prompt que cambia sube
   su `version` en backend/prompts/ y anota el motivo en backend/prompts/CHANGELOG.md.

## Cómo trabajar
- Un cambio por rama y por pull request.
- Antes de editar, relee el archivo.
- Tests primero: deben fallar antes y pasar después. Cambio mínimo. Un camino por función.
- Cada hallazgo S# corregido lleva test de regresión.
- Al terminar: suite completa, ruff, bandit y `CHANGELOG.md`. Di qué NO se probó en macOS/WKWebView real.
- Respuestas al usuario en español, directas. Textos de la interfaz en 6 idiomas (es, en, de, zh, fr, ca).

