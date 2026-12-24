---
name: secretos-y-env
description: "Audita secretos y variables de entorno de un proyecto: credenciales en el código o en el historial de git, archivos .env versionados, variables que faltan entre .env.example y el código, y el orden de rotación si algo se filtró. Úsala cuando quieran saber si hay claves API expuestas, archivos .env, secretos en el repositorio o rotar credenciales."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "find_files search_files read_file run_command"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Secretos y variables de entorno"
  andromeda-triggers: "secretos secreto clave api claves api api key apikey token filtrado expuesto subido versionado .env .env.example variables de entorno rotar credenciales rotación de credenciales gitignore leaked secrets credentials environment variables secret scanning clau api variables d'entorn"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering/skills/env-secrets-manager"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Busca, no muestres: de cada secreto enseña solo los 4 primeros caracteres seguidos de «…».

1. **Archivos sensibles**: `find_files` con `.env*`, `*.pem`, `*.key`, `id_rsa*`, `*.tfstate`, `credentials*`, `*.p12`. Con `run_command`, `git ls-files` dice cuáles están versionados; revisa `.gitignore` con `read_file`.
2. **Patrones en el código** con `search_files` (regex):
   - `AKIA[0-9A-Z]{16}` (AWS) · `-----BEGIN [A-Z ]*PRIVATE KEY-----` · `ghp_[A-Za-z0-9]{36}` (GitHub) · `xox[baprs]-` (Slack)
   - `(password|passwd|secret|token|api_key)\s*[:=]\s*['"][^'"]{8,}`
   Descarta valores de ejemplo evidentes (`changeme`, `xxx`, `<tu-clave>`), pero dilo.
3. **Historial** (solo si lo piden; es lento): `git log -p -S "<4 primeros caracteres>" --oneline`.
4. **Variables que faltan**: claves de `.env.example` frente a usos en el código (`os.environ`, `getenv`, `process.env`, `env::var`) buscados con `search_files`. Lista las que se usan y no están documentadas, y al revés.
5. **Si se filtró**, en este orden: revocar o rotar en el proveedor; cargar el valor desde el entorno o un gestor de secretos; quitarlo del código; limpiar el historial solo con acuerdo de la persona. Borrarlo en un commit nuevo no basta: sigue en el historial.

## Ejemplo
| Archivo:línea | Tipo | Valor | Versionado | Acción |
|---|---|---|---|---|
| config/settings.py:12 | token GitHub | `ghp_…` | sí | rotar, mover a variable `GITHUB_TOKEN` |
| .env | archivo de entorno | — | sí | sacarlo del repo y añadirlo a `.gitignore` |

## Cuándo no usarla
Si piden una revisión de seguridad general del código o configurar un gestor de secretos concreto en la nube.

## Formato de salida
Tabla archivo:línea | tipo | valor recortado | versionado | acción; después variables que faltan y el orden de rotación si aplica.

## Verificación
Ningún secreto aparece completo en la respuesta; cada hallazgo tiene archivo y línea; los descartes dicen por qué.
