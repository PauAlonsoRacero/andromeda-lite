---
name: notas-de-version
description: "Convierte el historial de git en notas de versión y en una entrada de CHANGELOG.md con el formato Keep a Changelog, y propone la siguiente versión semver a partir de los commits. Úsala cuando pidan un changelog, release notes, qué ha cambiado desde la última versión o qué número de versión toca."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "run_command read_file edit_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Notas de versión"
  andromeda-triggers: "changelog release notes notas de versión notas de la versión semver siguiente versión qué versión toca bump etiqueta tag keep a changelog novedades qué ha cambiado registre de canvis notes de versió what changed since"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering/skills/changelog-generator"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Genera las notas a partir de los commits reales, nunca de memoria.

1. **Rango**: con `run_command`, `git describe --tags --abbrev=0` da la última etiqueta; después `git log <etiqueta>..HEAD --pretty=format:"%h %s"`. Sin etiquetas, pregunta el rango o usa los 50 últimos commits.
2. **Clasifica** cada commit (Keep a Changelog):
   - `feat` → Añadido · `fix` → Corregido · `perf`, `refactor` visible → Cambiado · `security` o CVE → Seguridad
   - quitado de la API → Retirado · marcado obsoleto → Obsoleto
   - `docs`, `chore`, `test`, `ci`, `style` → fuera de las notas para usuarios (sí en las técnicas).
   - Sin prefijo: decide por el verbo del asunto y márcalo «(clasificado a mano)».
3. **Versión siguiente**: `BREAKING CHANGE` o `tipo!:` → major; algún `feat` → minor; solo `fix`/`perf` → patch. En 0.x un cambio incompatible sube la minor. Di qué regla aplicaste.
4. **Redacta para quien usa el producto**: una frase por cambio, en pasado, sin hashes ni jerga interna. Junta los commits que son el mismo cambio.
5. **CHANGELOG.md**: si piden escribirlo, léelo con `read_file` e inserta la sección nueva encima de la última versión con `edit_file`. No reescribas secciones anteriores.

## Ejemplo
Commits: `a1 feat(export): exportar a CSV`, `b2 fix: fecha vacía rompía el filtro`, `c3 chore: actualizar ruff`. Última versión 1.3.0.
```
## [1.4.0] - AAAA-MM-DD
### Añadido
- Exportación de resultados a CSV.
### Corregido
- El filtro ya no falla con fechas vacías.
```
Versión: 1.4.0 (hay un `feat` y ningún cambio incompatible).

## Cuándo no usarla
Si piden documentación general o un README (technical-writing) o redactar un mensaje de commit (mensaje-de-commit).

## Formato de salida
Versión propuesta con su regla, la sección en Markdown y la lista de commits omitidos con el motivo.

## Verificación
Cada línea de las notas corresponde a uno o más commits del rango; ningún commit con `feat`, `fix` o `BREAKING` queda fuera.
