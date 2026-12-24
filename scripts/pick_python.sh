#!/bin/sh
# pick_python.sh — elige el mejor Python para Andromeda (se usa con `. scripts/pick_python.sh`).
# Preferencia: $PYTHON, python3.13, python3.12, python3.11, python3. Con Python >= 3.14 algunas dependencias aún no tienen ruedas
# fiables (p. ej. onnxruntime en macOS); se avisa y se sugiere `brew install python@3.13`.
# Deja: PY (comando), PY_VERSION ("3.13.5"), PY_WARN (texto, vacío si todo bien). Devuelve 1 si no hay ninguno >= 3.11.
PY=""; PY_VERSION=""; PY_WARN=""
for _c in "${PYTHON:-}" python3.13 python3.12 python3.11 python3; do
  [ -n "$_c" ] || continue
  command -v "$_c" >/dev/null 2>&1 || continue
  "$_c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null || continue
  PY="$_c"; break
done
if [ -z "$PY" ]; then
  echo "[X] No hay Python 3.11 o superior. Instala uno: brew install python@3.13  (o https://python.org)" >&2
  return 1 2>/dev/null || exit 1
fi
PY_VERSION="$("$PY" -c 'import platform; print(platform.python_version())')"
if "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 14) else 1)' 2>/dev/null; then
  PY_WARN="Python $PY_VERSION es demasiado nuevo: faltan ruedas de algunas dependencias. Recomendado: brew install python@3.13"
fi
