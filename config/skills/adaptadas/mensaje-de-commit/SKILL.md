---
name: mensaje-de-commit
description: "Agrupa cambios en commits pequeños y redacta mensajes claros (asunto de 72 caracteres como máximo, cuerpo con el porqué, Conventional Commits si el repositorio ya los usa) y retiene secretos y archivos .env antes de confirmar. Úsala cuando pidan un mensaje de commit, partir cambios en varios commits o preparar lo que hay en stage."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "run_command read_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Mensaje de commit"
  andromeda-triggers: "mensaje de commit commit message conventional commits asunto del commit staged stage staging partir en commits dividir cambios git add squash amend missatge de commit split commits"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering/skills/commit-craft"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Prepara commits revisables en este orden. No ejecutes nada que escriba en git salvo que la persona lo pida.

1. **Mira el estado** con `run_command`: `git status --short`, `git diff --stat` y, si ya hay algo en stage, `git diff --cached --stat`.
2. **Agrupa** los archivos en commits lógicos, en este orden: dependencias (manifiesto y lockfile juntos), renombres o movimientos, solo formato, cada cambio funcional con sus tests, documentación y CI. Un commit = una idea que funciona sola.
3. **Retén lo sensible**: `.env`, `*.pem`, `*.key`, `id_rsa`, `*.tfstate`, credenciales y marcadores de conflicto (`<<<<<<<`) no entran en ningún grupo. En las líneas añadidas (`git diff --cached`) busca `password=`, `secret`, `token`, `AKIA`, `-----BEGIN`. Si aparece algo, para y avísalo sin copiar el valor.
4. **Redacta el mensaje** de cada grupo:
   - Asunto en imperativo, 72 caracteres como máximo, sin punto final y concreto (nunca «fix», «update» o «cambios»).
   - Si `git log --oneline -10` muestra Conventional Commits, usa `tipo(ámbito): asunto` con feat, fix, docs, refactor, test, chore, build, ci o perf. Si el repo no los usa, no los impongas.
   - Línea en blanco y cuerpo con el **porqué** cuando el cambio toque 4 archivos o más, o 40 líneas o más.
   - Cambio incompatible: `BREAKING CHANGE: …` en el cuerpo.
5. **Entrega los comandos** por grupo (`git add -- <archivos>` y `git commit -m "…"`). Nunca `git add -A`, `git add .`, `--no-verify` ni reescribir historia ya subida.

## Ejemplo
Cambios: `api/users.py` y `tests/test_users.py` (filtro nuevo), `README.md` (errata), `.env` (modificado).
| Grupo | Archivos | Mensaje |
|---|---|---|
| 1 | api/users.py, tests/test_users.py | feat(users): filtrar usuarios por fecha de alta |
| 2 | README.md | docs: corregir el comando de instalación |
Retenidos: `.env` (contiene secretos; añádelo a `.gitignore`).

## Cuándo no usarla
Si piden notas de versión o un CHANGELOG (notas-de-version) o revisar la calidad del código (code-review).

## Formato de salida
Tabla grupo | archivos | mensaje, después los comandos por grupo y la lista de retenidos con su motivo.

## Verificación
Cada archivo cambiado está en un grupo o en «retenidos»; ningún asunto pasa de 72 caracteres; ningún secreto entra en stage.
