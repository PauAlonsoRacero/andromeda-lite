---
name: auditoria-de-dependencias
description: "Audita las dependencias de un proyecto: inventario desde manifiestos y lockfiles, vulnerabilidades conocidas con la herramienta propia de cada ecosistema, licencias problemáticas (GPL o AGPL en software cerrado) y un plan de actualización por riesgo. Úsala cuando quieran saber si sus paquetes son seguros, por una CVE, por las licencias de sus dependencias o antes de subir de versión mayor."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "find_files read_file run_command"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Auditoría de dependencias"
  andromeda-triggers: "dependencias paquetes vulnerables cve cves npm audit pip-audit cargo audit govulncheck lockfile requirements.txt package-lock.json licencias de dependencias paquetes desactualizados dependències vulnerabilitats dependency audit vulnerable packages outdated dependencies"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering/skills/dependency-auditor"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Audita con datos del proyecto; una CVE solo se afirma si una herramienta o una fuente la muestra.

1. **Inventario**: `find_files` con `package.json`, `package-lock.json`, `pnpm-lock.yaml`, `requirements*.txt`, `pyproject.toml`, `poetry.lock`, `go.mod`, `Cargo.lock`, `Gemfile.lock`, `composer.lock`, `pom.xml`. Lee cada uno con `read_file` y anota paquete, versión y si es directa o transitiva.
2. **Vulnerabilidades** con la herramienta del ecosistema (vía `run_command`, si está instalada):
   - npm: `npm audit --json` · Python: `pip-audit -r requirements.txt` · Rust: `cargo audit` · Go: `govulncheck ./...` · PHP: `composer audit`
   - Necesitan red. Si `run_command` no tiene red o la herramienta falta, entrega el comando a la persona y marca la columna «fuente» como «pendiente». No inventes CVE.
3. **Licencias**: permisiva (MIT, Apache-2.0, BSD, ISC), copyleft débil (LGPL, MPL-2.0), copyleft fuerte (GPL, AGPL) o desconocida. Señala las fuertes si el proyecto se distribuye cerrado y las desconocidas para revisión manual.
4. **Plan por riesgo**: parche o fix de seguridad → aplicar ya; minor → lote programado; major → tarea propia con tests; cambio incompatible conocido → migración con vuelta atrás. Orden: seguridad, bugs, funciones, reescrituras.
5. **Cierre**: tras actualizar, vuelve a ejecutar la auditoría y confirma 0 hallazgos altos.

## Ejemplo
| Paquete | Versión | Problema | Gravedad | Fuente | Acción |
|---|---|---|---|---|---|
| requests | 2.25.0 | vulnerabilidad informada por pip-audit | alta | pip-audit | subir a la versión corregida que indique |
| leftpad-gpl | 1.0.0 | licencia GPL-3.0 en app cerrada | media | pyproject | sustituir o consultar |

## Cuándo no usarla
Si piden revisar vulnerabilidades del código propio (revisión de seguridad) o instalar un paquete concreto.

## Formato de salida
Tabla paquete | versión | problema | gravedad | fuente | acción, y después el plan por riesgo en tres listas.

## Verificación
Cada hallazgo cita su fuente (herramienta o archivo); nada marcado como CVE sin fuente; los comandos que no se pudieron ejecutar aparecen como pendientes.
