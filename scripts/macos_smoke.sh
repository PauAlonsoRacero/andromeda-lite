#!/bin/sh
# Prueba rápida de Andromeda Lite 1.4 en macOS (también vale en Linux). Uso, desde la raíz del repo:  sh scripts/macos_smoke.sh
# No toca tus datos: usa carpetas temporales. Imprime OK / FALLA / OMITIDO por comprobación y termina con código 1 si algo falla.
cd "$(dirname "$0")/.." || exit 1
. scripts/pick_python.sh || exit 1
FAIL=0
ok()   { printf '  OK       %s\n' "$1"; }
fail() { printf '  FALLA    %s\n' "$1"; FAIL=1; }
skip() { printf '  OMITIDO  %s\n' "$1"; }
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT

echo "Sistema: $(uname -srm) · $($PY --version 2>&1)"
[ -n "$PY_WARN" ] && printf '  AVISO    %s\n' "$PY_WARN"
[ "$(uname)" = "Darwin" ] || skip "no es macOS: las comprobaciones de Seatbelt/osascript no aplican"

echo "1. Herramientas"
command -v git >/dev/null && ok "git $(git --version | cut -d' ' -f3)" || fail "git no está (xcode-select --install)"
$PY -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)' && ok "python >= 3.11" || fail "python demasiado antiguo"
if ! $PY -c 'import fastapi, uvicorn, pytest' 2>/dev/null; then
  # Sin dependencias (típico con el Python del sistema): se crea backend/.venv y se instalan solas.
  echo "  ...      creando backend/.venv e instalando backend/requirements-dev.txt (puede tardar unos minutos)"
  if "$PY" -m venv backend/.venv && backend/.venv/bin/python -m pip install -q --upgrade pip \
     && backend/.venv/bin/python -m pip install -q -r backend/requirements-dev.txt >"$T/pip.log" 2>&1; then
    PY="$PWD/backend/.venv/bin/python"; ok "backend/.venv creado"
  else tail -8 "$T/pip.log" 2>/dev/null; fail "no se pudo instalar backend/requirements-dev.txt"; fi
fi
$PY -c 'import fastapi, uvicorn' 2>/dev/null && ok "dependencias del backend" || fail "faltan dependencias (pip install -r backend/requirements-dev.txt)"
$PY scripts/check_imports.py | sed 's/^/           /'; $PY scripts/check_imports.py >/dev/null || fail "faltan dependencias críticas (ver arriba)"

# Ollama duplicado (app + Homebrew) y cliente/servidor con versiones distintas: causa de comportamientos raros (Fase 0.6).
if [ "$(uname)" = "Darwin" ]; then
  if [ -d /Applications/Ollama.app ] && command -v brew >/dev/null 2>&1 && brew list ollama >/dev/null 2>&1; then
    printf '  AVISO    Ollama está instalado dos veces (Ollama.app y Homebrew): detén uno (brew services stop ollama) para evitar conflictos\n'
  fi
fi
if command -v ollama >/dev/null 2>&1; then
  _v="$(ollama --version 2>&1)"
  _c="$(printf '%s' "$_v" | sed -n 's/.*client version is \([0-9.]*\).*/\1/p')"
  _s="$(printf '%s' "$_v" | sed -n 's/.*ollama version is \([0-9.]*\).*/\1/p')"
  if [ -n "$_c" ] && [ -n "$_s" ] && [ "$_c" != "$_s" ]; then
    printf '  AVISO    versiones de Ollama distintas: cliente %s, servidor %s (probablemente dos instalaciones)\n' "$_c" "$_s"
  fi
fi

echo "2. Git y worktrees"
mkdir "$T/repo" && cd "$T/repo" || exit 1
git init -q -b main . && git config user.email t@t && git config user.name t
echo hola > a.txt && git add . && git commit -qm init
if git worktree add -q -b andromeda/prueba "$T/repo-wt-prueba" 2>/dev/null; then
  ok "git worktree add"; git worktree remove --force "$T/repo-wt-prueba" && ok "git worktree remove"
else fail "git worktree add"; fi
cd - >/dev/null

echo "3. Aislamiento (Seatbelt)"
if [ "$(uname)" = "Darwin" ]; then
  if /usr/bin/sandbox-exec -p '(version 1)(allow default)' /usr/bin/true 2>/dev/null; then
    ok "sandbox-exec funciona"
    PERFIL='(version 1)(allow default)(deny file-write*)(allow file-write* (subpath "/private/tmp"))(deny network*)'
    /usr/bin/sandbox-exec -p "$PERFIL" /bin/sh -c 'echo x > /private/tmp/andromeda_ok' 2>/dev/null && ok "escribe en /private/tmp" || fail "no puede escribir en /private/tmp"
    /usr/bin/sandbox-exec -p "$PERFIL" /bin/sh -c "echo x > $HOME/andromeda_no" 2>/dev/null && { fail "escribió en HOME (debería bloquearse)"; rm -f "$HOME/andromeda_no"; } || ok "bloquea escribir en HOME"
    rm -f /private/tmp/andromeda_ok
  else fail "sandbox-exec no funciona (el modo Code funcionará SIN aislamiento)"; fi
else skip "Seatbelt"; fi

echo "4. Selector de carpeta nativo"
if [ "$(uname)" = "Darwin" ]; then
  command -v osascript >/dev/null && ok "osascript presente (el cuadro se probará a mano en la app)" || fail "osascript no está"
else skip "osascript"; fi

echo "5. Backend y tests del modo Code"
if $PY -m pytest -q -p no:cacheprovider tests/test_macos_14.py tests/test_code_git_14.py tests/test_code_terminal_14.py \
  tests/test_code_mcp_14.py tests/test_folder_picker_14.py tests/test_code_mode_14.py tests/test_sensible_14.py >"$T/pytest.log" 2>&1
then ok "tests del modo Code ($(tail -1 "$T/pytest.log"))"; else tail -15 "$T/pytest.log"; fail "tests del modo Code"; fi

echo
[ "$FAIL" = 0 ] && echo "Todo bien." || echo "Hay fallos: pégame esta salida."
exit "$FAIL"
