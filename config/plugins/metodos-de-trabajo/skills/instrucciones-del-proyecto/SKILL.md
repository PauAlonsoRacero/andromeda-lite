---
name: instrucciones-del-proyecto
description: "Crea, revisa o mejora el archivo de instrucciones del proyecto que lee Andromeda (ANDROMEDA.md, AGENTS.md o CLAUDE.md): comandos reales, estructura, convenciones e invariantes, corto y comprobado contra el código. Úsala cuando pidan crear, revisar, actualizar o mejorar las instrucciones del proyecto para el agente."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "list_dir find_files read_file search_files edit_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Instrucciones del proyecto"
  andromeda-triggers: "ANDROMEDA.md AGENTS.md CLAUDE.md instrucciones del proyecto instrucciones para el agente memoria del proyecto reglas del proyecto actualizar instrucciones mejorar instrucciones project instructions agent instructions"
  andromeda-modes: "code"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: texto escrito para Andromeda (licencia del proyecto)"
  andromeda-inspiration: "anthropics/claude-plugins-official, plugins/claude-md-management (Apache-2.0, Anthropic): auditoría y mejora del archivo de instrucciones del proyecto; texto propio"
---
Andromeda lee primero ANDROMEDA.md; si no existe, AGENTS.md; CLAUDE.md y GEMINI.md son opcionales. Cada línea se carga en cada turno: lo que no ayuda, estorba.

1. **Busca lo que hay**: archivos de instrucciones en la raíz y en subcarpetas con `find_files`. Léelos con `read_file`.
2. **Comprueba contra el código**: cada comando (tests, lint, build, arrancar) debe existir en el proyecto (scripts del gestor de paquetes, Makefile, configuración); búscalo con `search_files`. Cada ruta citada debe existir (`list_dir`).
3. **Evalúa** con esta lista: ¿dice qué es el proyecto en dos líneas?, ¿comandos exactos?, ¿dónde está lo importante?, ¿convenciones que no se deducen del código?, ¿reglas que nunca se rompen?, ¿algo desactualizado, duplicado u obvio?
4. **Propón cambios concretos** como diff: quitar lo obvio o caducado, corregir comandos, añadir lo que se repite en las conversaciones. Pide visto bueno.
5. **Aplica** con `edit_file` (o `write_file` si no existe), solo tras el visto bueno.

Nada de secretos, contraseñas ni datos personales en el archivo. Si conviene, separa reglas locales de cada persona en un archivo propio no versionado.

## Ejemplo
AGENTS.md dice «tests: npm test», pero package.json solo tiene «test:unit» → corregido; se quita una sección de estilo que ya impone el linter; se añade «no tocar migrations/ a mano». Resultado: 64 → 38 líneas.

## Versión compacta
Lee el archivo de instrucciones. Comprueba que los comandos y rutas existen de verdad. Quita lo obvio o caducado y añade lo que falte. Enseña los cambios y aplica solo con visto bueno. Sin secretos.

## Ampliación
- En monorepos, un archivo corto en la raíz y otros por paquete con lo específico de cada uno.
- Pon primero lo que más errores evita (invariantes) y después la referencia.
- Pide a la persona las correcciones que repite a menudo: son las mejores reglas.

## Cuándo no usarla
Para documentación para personas (technical-writing) o para el README del proyecto.

## Formato de salida
Informe breve (qué sobra, qué falta, qué está mal) y el diff propuesto del archivo.

## Verificación
Cada comando y cada ruta del archivo existen en el proyecto, no hay secretos y el archivo es más corto o más útil que antes.
