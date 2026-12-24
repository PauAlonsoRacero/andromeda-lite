#!/bin/bash
# Andromeda Lite · EVALUAR MODELOS (doble clic en el Finder) — lote EVALUAR-MODOS. Reemplaza a banco-modelos.command en el uso normal.
# Dos modos: «Rápido» (Enter; uso diario, objetivo 15–20 min por modelo) y «Completo» (nocturno). Cada modo junta en UNA orden y UN
# informe el banco de Andromeda (harness), la escala pública (IFEval, BFCL, GSM8K, MMLU-Pro…), las suites propias (skills, MCP,
# memoria, artefactos, seguridad) y el marcador: python -m eval.evaluar. Reanudable. Deja todo en eval/results/ y logs/.
# Variables opcionales: EVALUAR_MODO=rapido|completo, EVALUAR_MODELOS="1 3", OLLAMA_HOST, ANDROMEDA_REPO. Nada se instala solo.
# EVALUAR_SIN_PREGUNTAS=1: no pregunta NADA (Rápido, todos los modelos, powermetrics no, sin cuenta atrás ni pausa final).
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

# Cuenta atrás que arranca SOLA (nunca se queda esperando un Enter sin avisar): Enter = empezar ya, Ctrl+C = salir.
cuenta_atras() {
  local n="${1:-10}" r=""
  if [ ! -t 0 ]; then echo "(sin teclado: se empieza ya)"; return 0; fi
  while [ "$n" -gt 0 ]; do
    printf "\rEmpieza sola en %2d s · Enter = empezar ya · Ctrl+C = salir " "$n"
    if read -r -t 1 r; then echo; return 0; fi
    n=$((n - 1))
  done
  printf "\rEmpezando…%-50s\n" " "
}

SIN_PREGUNTAS="${EVALUAR_SIN_PREGUNTAS:-}"
if [ -n "$SIN_PREGUNTAS" ]; then
  export ANDROMEDA_SIN_PAUSA=1
  EVALUAR_MODO="${EVALUAR_MODO:-rapido}"
fi

# ── evaluar modelos ────────────────────────────────────────────────────────────────────────────────────────────────────
ulimit -n 8192 2>/dev/null || ulimit -n 4096 2>/dev/null || echo "(aviso: no se pudo subir ulimit -n; sigue con $(ulimit -n))"
andromeda_preparar "$(cd "$(dirname "$0")" && pwd)"
LOG="logs/evaluar-modelos-$TS.txt"
exec > >(tee -a "$LOG") 2>&1
echo "== Andromeda Lite · evaluar modelos · $(date) =="
echo "Proyecto: $REPO · Python: $PY ($("$PY" -c 'import platform; print(platform.python_version())')) · ulimit -n $(ulimit -n)"
echo "Cierra la app de Andromeda mientras dura (Lite usa un solo modelo: dos procesos pidiendo a Ollama falsean los tiempos)."

URL="${OLLAMA_HOST:-http://127.0.0.1:11434}"
case "$URL" in http*) ;; *) URL="http://$URL" ;; esac
if ! curl -s --max-time 3 "$URL/api/version" >/dev/null; then
  echo "Ollama no responde en $URL; intento abrirlo…"
  open -a Ollama 2>/dev/null || (command -v ollama >/dev/null && (ollama serve >/dev/null 2>&1 &))
  for _ in $(seq 1 30); do curl -s --max-time 2 "$URL/api/version" >/dev/null && break; sleep 1; done
fi
curl -s --max-time 3 "$URL/api/version" >/dev/null || { echo "[X] Ollama no responde en $URL. Ábrelo y vuelve a lanzar este script."; pausa_final; exit 3; }

# Modo: solo dos. Rápido (uso diario) o Completo (nocturno). Los perfiles internos y «íntegro» quedan para la línea de órdenes.
MODO="${EVALUAR_MODO:-}"
if [ -z "$MODO" ]; then
  echo
  echo "¿Qué evaluación?"
  echo "  1) Rápido    (Enter = Rápido) uso diario · objetivo 15–20 min por modelo · muestras pequeñas fijas, IC 95 % visibles"
  echo "  2) Completo  nocturno · muestras grandes y método oficial · razonamiento con y sin · por partes y reanudable"
  read -r -p "Elige 1 o 2 (Enter = Rápido): " RM || RM=""
  case "$RM" in 2|c|C|completo|Completo) MODO="completo" ;; *) MODO="rapido" ;; esac
fi
case "$MODO" in rapido|completo) ;; *) echo "[X] Modo «$MODO» no válido aquí (usa rapido o completo)."; pausa_final; exit 2 ;; esac

# Modelos de chat instalados (embeddings excluidos)
MODELOS_TXT="$(OLLAMA_URL="$URL" "$PY" -c '
import json, os, re, urllib.request
url = os.environ["OLLAMA_URL"]
emb = re.compile(r"embed|bge|nomic|mxbai|minilm|e5-|gte-|rerank|arctic-embed|granite-embedding", re.I)
try:
    nombres = [m["name"] for m in json.load(urllib.request.urlopen(url + "/api/tags", timeout=10)).get("models", [])]
except Exception:
    nombres = []
for n in nombres:
    if emb.search(n):
        continue
    try:
        req = urllib.request.Request(url + "/api/show", data=json.dumps({"model": n}).encode(), headers={"Content-Type": "application/json"})
        caps = json.load(urllib.request.urlopen(req, timeout=10)).get("capabilities") or []
        if caps and "completion" not in caps:
            continue
    except Exception:
        pass
    print(n)
')"
if [ -z "$MODELOS_TXT" ]; then echo "[X] No hay modelos de chat instalados (ollama list)."; pausa_final; exit 3; fi
MODELOS=()
while IFS= read -r m; do MODELOS+=("$m"); done <<< "$MODELOS_TXT"
echo
echo "Modelos de chat instalados:"
for i in "${!MODELOS[@]}"; do printf "  %2d) %s\n" "$((i+1))" "${MODELOS[$i]}"; done
SEL="${EVALUAR_MODELOS:-}"
if [ -z "$SEL" ] && [ -z "$SIN_PREGUNTAS" ]; then read -r -p "Números separados por espacios o comas (Enter = todos): " SEL || SEL=""; fi
ELEGIDOS=()
if [ -z "${SEL// /}" ]; then
  ELEGIDOS=("${MODELOS[@]}")
else
  for n in ${SEL//,/ }; do
    if [[ "$n" =~ ^[0-9]+$ ]] && [ "$n" -ge 1 ] && [ "$n" -le "${#MODELOS[@]}" ]; then ELEGIDOS+=("${MODELOS[$((n-1))]}"); else echo "  (se ignora «$n»)"; fi
  done
fi
[ "${#ELEGIDOS[@]}" -gt 0 ] || { echo "[X] Ningún modelo elegido."; pausa_final; exit 2; }
LISTA="$(IFS=,; echo "${ELEGIDOS[*]}")"

echo
echo "Duración estimada por modelo (ETA; lo ya medido y en caché no se repite):"
"$PY" -m eval.evaluar --modo "$MODO" --modelos "$LISTA" --ollama "$URL" --estimar || echo "(no se pudo estimar)"
if [ -n "$SIN_PREGUNTAS" ]; then
  PM="no"
  echo "EVALUAR_SIN_PREGUNTAS: modo $MODO, todos los modelos elegidos, powermetrics no; se empieza ya."
else
  cuenta_atras 10
  preguntar_powermetrics
fi
no_dormir
echo
echo "Modo: $MODO · modelos: $LISTA · monitor: sí · powermetrics: $PM"
echo "Se puede cortar con Ctrl+C y relanzar el mismo día: continúa donde se quedó (por modelo y por parte)."
echo
"$PY" -m eval.evaluar --modo "$MODO" --modelos "$LISTA" --ollama "$URL" --monitor --powermetrics "$PM"
RC=$?
abs() { case "$1" in /*) echo "$1" ;; *) echo "$REPO/$1" ;; esac; }
echo
echo "== Fin de la evaluación (código $RC) =="
echo "Dile a Claude: ya está"
echo "Ficheros para pasarle:"
for f in "$(ls -t eval/results/evaluacion-"$MODO"-*.json 2>/dev/null | grep -v -- '-think.json' | head -1)" \
         "$(ls -t eval/results/evaluacion-"$MODO"-*.md 2>/dev/null | head -1)" \
         "$(ls -t eval/results/telemetria-*.md 2>/dev/null | head -1)" "$LOG"; do
  [ -n "$f" ] && [ -f "$f" ] && echo "  $(abs "$f")"
done
pausa_final
exit $RC
