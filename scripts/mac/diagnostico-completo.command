#!/bin/bash
# Andromeda Lite · DIAGNÓSTICO COMPLETO (doble clic en el Finder).
# 1 equipo y Ollama · 2 guardianes · 3 pytest completo (-n auto si hay pytest-xdist; salida ENTERA) · 4 tests del frontend (node)
# 5 diagnóstico de la app (rutas GET p50/p95, arranque, memoria, bundle, Prueba/selftest, recursos) · 6 banco de modelos (opcional).
# Todo queda en logs/ (y eval/results/ el banco). Nada se instala solo.
set -u

# ── funciones comunes (iguales en los scripts de scripts/mac/) ──
# Nada se instala solo: si falta algo, se dice qué y cómo instalarlo.

andromeda_repo() {
  local aqui="$1" c
  if [ -n "${ANDROMEDA_REPO:-}" ] && [ -f "$ANDROMEDA_REPO/eval/harness_multi.py" ]; then REPO="$ANDROMEDA_REPO"; return 0; fi
  for c in "$aqui" "$aqui/.." "$aqui/../.." "$aqui"/*/ "$aqui"/../*/; do
    if [ -f "$c/eval/harness_multi.py" ]; then REPO="$(cd "$c" && pwd)"; return 0; fi
  done
  echo "[X] No encuentro el proyecto (eval/harness_multi.py) cerca de $aqui."
  echo "    Copia este fichero a la carpeta del proyecto o lanza: ANDROMEDA_REPO=/ruta/al/proyecto $0"
  return 1
}

andromeda_python() {
  local c
  PY=""
  for c in "$REPO/.venv/bin/python" "$REPO/backend/.venv/bin/python" "$REPO/venv/bin/python" "$REPO/backend/venv/bin/python"; do
    if [ -x "$c" ]; then PY="$c"; break; fi
  done
  if [ -z "$PY" ]; then
    # shellcheck disable=SC1091
    . "$REPO/scripts/pick_python.sh" || return 1
  fi
  "$PY" -c 'import httpx' 2>/dev/null || { echo "[X] $PY no tiene las dependencias del proyecto (falta httpx). Activa el entorno del proyecto."; return 1; }
  return 0
}

pausa_final() {
  [ -n "${ANDROMEDA_SIN_PAUSA:-}" ] && return 0
  echo
  read -r -p "Pulsa Enter para cerrar esta ventana… " _ || R_EOF=""
}

andromeda_preparar() {
  export PATH="/opt/homebrew/bin:/usr/local/bin:/Applications/Ollama.app/Contents/Resources:$PATH"
  andromeda_repo "$1" || { pausa_final; exit 1; }
  cd "$REPO" || exit 1
  andromeda_python || { pausa_final; exit 1; }
  mkdir -p logs eval/results
  TS="$(date +%Y%m%d-%H%M%S)"
  export PYTHONPATH="$REPO/backend:$REPO${PYTHONPATH:+:$PYTHONPATH}"
}

# Pregunta (s/N) si se activa powermetrics con sudo. Deja PM=auto|no. NUNCA guarda la contraseña: sudo la pide en esta ventana
# y se mantiene viva con `sudo -n true` mientras dure el script (el banco Python solo usa `sudo -n`, que no pregunta).
preguntar_powermetrics() {
  PM="no"
  [ "$(uname -s)" = "Darwin" ] || return 0
  echo
  echo "powermetrics (opcional) mide la potencia REAL de CPU, GPU y Neural Engine (mW) y el uso de GPU durante el banco."
  echo "Sin él se mide igualmente: CPU/RAM por proceso, batería (W = V·I si estás en batería), estado térmico y uso de GPU (ioreg)."
  echo "Necesita permiso de administrador (sudo): la contraseña se escribe aquí, en la Terminal, y no se guarda en ningún sitio."
  local r=""
  read -r -p "¿Activar powermetrics con sudo? (s/N) " r || r=""
  case "$r" in
    s|S|si|sí|SI|Sí)
      if sudo -v; then
        PM="auto"
        ( while kill -0 "$$" 2>/dev/null; do sudo -n true 2>/dev/null; sleep 50; done ) &
        echo "powermetrics: activado."
      else
        echo "powermetrics: no se pudo activar sudo; se sigue sin él."
      fi ;;
    *) echo "powermetrics: no (se medirá todo lo demás)." ;;
  esac
}

no_dormir() {
  # Evita que el Mac se duerma mientras dura el script (se libera solo al terminar).
  command -v caffeinate >/dev/null 2>&1 && caffeinate -dimsu -w "$$" >/dev/null 2>&1 &
}

# ── diagnóstico completo ───────────────────────────────────────────────────────────────────────────────────────────────
ulimit -n 8192 2>/dev/null || ulimit -n 4096 2>/dev/null || echo "(aviso: no se pudo subir ulimit -n; sigue con $(ulimit -n))"
AQUI="$(cd "$(dirname "$0")" && pwd)"
andromeda_preparar "$AQUI"
RES="logs/diagnostico-completo-$TS.txt"
echo "== Andromeda Lite · diagnóstico completo · $(date) ==" | tee "$RES"
paso() { printf "%-34s %s\n" "$1" "$2" | tee -a "$RES"; }
no_dormir

echo; echo "── 1/6 Equipo y Ollama"
{
  echo "macOS $(sw_vers -productVersion 2>/dev/null) · $(sysctl -n machdep.cpu.brand_string 2>/dev/null) · $(uname -m)"
  echo "RAM $(( $(sysctl -n hw.memsize 2>/dev/null || echo 0) / 1073741824 )) GB · Python $("$PY" -c 'import platform; print(platform.python_version())') ($PY)"
  echo "Ollama: $(ollama --version 2>/dev/null || echo 'no encontrado')"
  echo "--- ollama ps"; ollama ps 2>&1
  echo "--- pmset -g therm"; pmset -g therm 2>&1
  echo "--- pmset -g batt"; pmset -g batt 2>&1
  echo "--- monitor (5 s)"; "$PY" -m eval.monitor --segundos 5 --powermetrics auto 2>&1
} > "logs/equipo-$TS.txt" 2>&1
paso "equipo" "logs/equipo-$TS.txt"

echo; echo "── 2/6 Guardianes"
G="logs/guardianes-$TS.txt"; : > "$G"; GRC=0
guardian() {
  echo "### $*" >> "$G"
  "$@" >> "$G" 2>&1; local rc=$?
  echo "rc=$rc" >> "$G"; echo >> "$G"
  paso "  $(basename "$2") $3" "rc=$rc"
  [ $rc -eq 0 ] || GRC=1
}
guardian "$PY" scripts/qa_inventory.py --check
guardian "$PY" scripts/qa02_api_contracts.py
guardian "$PY" scripts/qa/check_emoji.py --check
guardian "$PY" scripts/qa/css_radius_audit.py --check
guardian "$PY" scripts/design/type_scale.py --check
guardian "$PY" scripts/design_freeze.py --check
guardian "$PY" scripts/skills_catalog.py --check
paso "guardianes" "$( [ $GRC -eq 0 ] && echo 'todos rc=0' || echo 'ALGUNO FALLA' ) · $G"

echo; echo "── 3/6 pytest completo (salida ENTERA en logs/)"
P="logs/pytest-$TS.txt"
if "$PY" -c 'import xdist' 2>/dev/null; then PAR=(-n auto); else PAR=(); echo "(pytest-xdist no está instalado: se ejecuta en serie; para paralelo: pip install pytest-xdist)"; fi
"$PY" -m pytest ${PAR[@]+"${PAR[@]}"} -rfE --durations=30 2>&1 | tee "$P"
PRC=${PIPESTATUS[0]}
paso "pytest" "rc=$PRC · $(tail -1 "$P") · $P"

echo; echo "── 4/6 Tests del frontend (node)"
N="logs/node-tests-$TS.txt"
if command -v node >/dev/null 2>&1; then
  ( cd frontend && node --test test/*.mjs test/*.js ) > "$N" 2>&1
  NRC=$?
  paso "node --test" "rc=$NRC · $(grep -E '^# (pass|fail)' "$N" | tr '\n' ' ') · $N"
else
  paso "node --test" "omitido (no hay node: brew install node)"
fi

echo; echo "── 5/6 Diagnóstico de la app (rutas, arranque, memoria, bundle, Prueba)"
D="logs/diagnostico-app-$TS.txt"
"$PY" -m eval.diagnostico_app --salida logs --powermetrics auto 2>&1 | tee "$D"
paso "diagnóstico app" "rc=${PIPESTATUS[0]} · $D"

echo; echo "── 6/6 Banco de modelos (opcional, puede tardar horas)"
read -r -p "¿Lanzar ahora el banco de modelos con telemetría? (s/N) " R || R=""
case "$R" in
  s|S|si|sí|SI|Sí)
    if [ -f "$AQUI/banco-modelos.command" ]; then ANDROMEDA_SIN_PAUSA=1 bash "$AQUI/banco-modelos.command"; paso "banco de modelos" "rc=$? (ver logs/banco-modelos-*.txt)"
    else paso "banco de modelos" "no encuentro banco-modelos.command junto a este script"; fi ;;
  *) paso "banco de modelos" "omitido" ;;
esac

echo
echo "== Resumen =="; cat "$RES"
echo
echo "Dile a Claude: ya está"
echo "Ficheros para pasarle:"
for f in "$RES" "logs/equipo-$TS.txt" "$G" "$P" "$N" "$D" $(ls -t logs/diagnostico-2*.md logs/diagnostico-2*.json 2>/dev/null | head -4); do
  [ -f "$f" ] && echo "  $REPO/$f"
done
pausa_final
