---
name: pipeline-ci
description: "Crea o revisa un flujo de integración continua (GitHub Actions o GitLab CI) a partir del stack que detecta en el repositorio: lint, tests y build con caché y matriz de versiones, sin secretos en el YAML y con el despliegue solo en ramas protegidas. Úsala cuando el repositorio no tenga CI, pidan ejecutar los tests automáticamente o un archivo de workflow."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "find_files read_file write_file run_command"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Pipeline de CI"
  andromeda-triggers: "ci cd ci/cd integración continua github actions workflow gitlab-ci .gitlab-ci.yml .github/workflows pipeline de ci matriz de versiones tests automáticos en cada cambio integració contínua continuous integration actions yaml"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering/skills/ci-cd-pipeline-builder"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Genera el pipeline con los comandos que el proyecto ya tiene; no inventes scripts.

1. **Detecta el stack** con `find_files`: `package.json` + lockfile (`npm ci`, `pnpm install --frozen-lockfile`), `pyproject.toml` o `requirements.txt` (pip, uv o poetry), `go.mod`, `Cargo.toml`, `pom.xml` o `build.gradle`. Lee los scripts de test, lint y build con `read_file`.
2. **Plataforma**: carpeta `.github/` → GitHub Actions; `.gitlab-ci.yml` → GitLab. Si no hay ninguna, pregunta.
3. **Solo CI primero**: trabajos lint → test → build; caché con clave del lockfile; matriz solo con versiones que el proyecto soporta; `timeout-minutes`; `permissions: contents: read`; acciones fijadas a versión.
4. **Secretos**: nunca en el YAML; `${{ secrets.NOMBRE }}` y lista de los que hay que crear.
5. **Despliegue** solo si lo piden: trabajo aparte, ligado a rama protegida y a `environment:` con aprobación.
6. **Valida**: ejecuta en local con `run_command` los mismos comandos del pipeline y comprueba que el YAML se puede leer. Escribe el archivo con `write_file` (pide confirmación).

## Ejemplo (Python, GitHub Actions)
```yaml
name: ci
on: [push, pull_request]
permissions: {contents: read}
jobs:
  test:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    strategy: {matrix: {python: ["3.11", "3.12"]}}
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: {python-version: "${{ matrix.python }}", cache: pip}
      - run: pip install -r requirements.txt
      - run: ruff check .
      - run: pytest -q
```

## Cuándo no usarla
Si piden la lista de comprobación de una puesta en producción (checklist de despliegue) o arreglar un test concreto.

## Formato de salida
Stack detectado con su fuente, el YAML completo, secretos necesarios y los comandos validados en local.

## Verificación
Cada comando del YAML existe en el proyecto y se ejecutó en local; no hay secretos ni tokens en el archivo.
