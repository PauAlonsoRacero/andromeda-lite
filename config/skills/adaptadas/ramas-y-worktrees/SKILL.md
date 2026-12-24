---
name: ramas-y-worktrees
description: "Aísla un trabajo en una rama y un git worktree propio (carpeta ignorada, dependencias instaladas y tests de partida) y lo cierra con cuatro opciones claras: fusionar, abrir PR, conservar o descartar con confirmación. Úsala cuando haya que empezar una funcionalidad aislada, trabajar en varias ramas a la vez o terminar una rama de desarrollo."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "cli run_command read_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Ramas y git worktrees"
  andromeda-triggers: "worktree worktrees git worktree rama nueva crear rama rama aislada varias ramas a la vez terminar la rama fusionar la rama feature branch finish branch branca nova tancar la branca"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "obra/superpowers"
  upstream-path: "skills/using-git-worktrees"
  upstream-commit: "22f0b463e7a5e579904dd6211a520321035526f7"
  upstream-license: "MIT"
  upstream-author: "Jesse Vincent"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Una rama por trabajo y, si hay varias en paralelo, un worktree por rama: cada una con su carpeta y sus tests.

**Empezar**
1. ¿Ya estás aislado? Rama actual y lista de worktrees con `cli` (git branch --show-current, git worktree list). Si ya estás en un worktree, no crees otro.
2. Carpeta: la que indique el proyecto; si no, .worktrees/ en la raíz, comprobando ANTES que está ignorada (git check-ignore). Si no lo está, añádela a .gitignore y avisa.
3. Crea rama y worktree en un paso (git worktree add con -b). Nombre corto tipo/tema: feat/exportar-csv.
4. Prepara el proyecto según lo que haya (requirements o pyproject, package.json…) e instala dependencias.
5. **Línea base**: ejecuta los tests con `run_command`. Si ya fallan, dilo y pregunta antes de seguir: no mezcles fallos previos con los tuyos.

**Terminar**
6. Tests en verde en la rama; si no, no se ofrece fusionar.
7. Ofrece exactamente: (1) fusionar en local con la rama base, (2) subir y abrir PR, (3) conservar la rama tal cual, (4) descartar.
8. Fusionar: cambia a la base, actualízala, fusiona y vuelve a pasar los tests sobre el resultado ANTES de borrar nada.
9. Descartar exige escribir «descartar» tras ver los commits que se perderán. Nunca push --force ni reset --hard sin esa confirmación.
10. Quita el worktree (git worktree remove) solo tras fusionar o descartar; si hay cambios sin commit, pregunta qué hacer con ellos.

Las órdenes de git que escriben piden confirmación en Andromeda: enséñalas antes de lanzarlas.

## Ejemplo
.worktrees/ no estaba ignorada → se añade a .gitignore; worktree en .worktrees/feat-exportar-csv; línea base: 212 passed. Al terminar: opción 2, PR abierto y worktree conservado hasta la fusión.

## Cuándo no usarla
Para redactar el mensaje de commit o resolver un conflicto concreto de código.

## Formato de salida
Ruta del worktree, rama, resultado de la línea base y, al terminar, las cuatro opciones numeradas.

## Verificación
La carpeta de worktrees está ignorada, la línea base y el resultado final tienen salida de tests y nada se borró sin confirmación.
