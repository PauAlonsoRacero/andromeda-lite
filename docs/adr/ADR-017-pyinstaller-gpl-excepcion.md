# ADR-017 — PyInstaller (GPL-2.0 con excepción del bootloader)

**Estado:** aceptada (v1.2.0)

## Contexto
El instalable de escritorio se empaqueta con `pyinstaller` y `pyinstaller-hooks-contrib` (`backend/requirements-desktop.txt`,
`build_desktop.spec`). Ambos son GPL-2.0, pero PyInstaller añade una excepción explícita: el bootloader y el código que
PyInstaller copia dentro del ejecutable pueden distribuirse bajo cualquier licencia. `pyinstaller-hooks-contrib` es doble
Apache-2.0 / GPL-2.0.

## Decisión
Se usa PyInstaller solo como herramienta de construcción. No se modifica ni se redistribuye PyInstaller en sí; el ejecutable
resultante queda cubierto por la excepción del bootloader. De `pyinstaller-hooks-contrib` se elige Apache-2.0.
`scripts/gen_third_party.py` los lista en `ADR_ALLOWED` para que `--check` no falle, y su regex detecta ya «GPLv2».

## Obligaciones que asumimos
- No modificar PyInstaller ni su bootloader; si se hiciera, publicar esos cambios bajo GPL-2.0.
- Mantener su aviso en `THIRD_PARTY_LICENSES.md`.

## Alternativa descartada
Nuitka o cx_Freeze: cambio de empaquetado grande sin beneficio de licencia real.

> Es una lectura de la licencia, no asesoría legal; conviene que lo revise quien publique el instalador.
