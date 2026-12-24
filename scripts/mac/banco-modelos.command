#!/bin/bash
# Andromeda Lite · BANCO DE MODELOS con telemetría completa (doble clic en el Finder).
# AVANZADO (lote EVALUAR-MODOS): para el uso normal está scripts/mac/evaluar-modelos.command (Rápido / Completo: banco + escala
# pública + suites de Andromeda en un solo informe). Este script queda para medir solo el banco del harness con sus perfiles internos.
# Mide cada modelo de chat instalado en Ollama (embeddings excluidos) con las suites code/tools/har05 y, por unidad: éxito, errores,
# rondas, latencias, tokens/s de lectura y generación, carga del modelo, TTFT, CPU/RAM/GPU, potencia y energía (J, Wh, J/1k tokens).
# Reanudable (Ctrl+C y volver a lanzar). Deja todo en eval/results/ y logs/. Variables opcionales: BANCO_MODELOS="1 3", BANCO_REPS,
# BANCO_SUITES, BANCO_SALIDA, OLLAMA_HOST, ANDROMEDA_REPO. Nada se instala solo.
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

# ── banco de modelos ───────────────────────────────────────────────────────────────────────────────────────────────────
ulimit -n 8192 2>/dev/null || ulimit -n 4096 2>/dev/null || echo "(aviso: no se pudo subir ulimit -n; sigue con $(ulimit -n))"
andromeda_preparar "$(cd "$(dirname "$0")" && pwd)"
LOG="logs/banco-modelos-$TS.txt"
exec > >(tee -a "$LOG") 2>&1
echo "== Andromeda Lite · banco de modelos con telemetría · $(date) =="
echo "Proyecto: $REPO · Python: $PY ($("$PY" -c 'import platform; print(platform.python_version())')) · ulimit -n $(ulimit -n)"

URL="${OLLAMA_HOST:-http://127.0.0.1:11434}"
case "$URL" in http*) ;; *) URL="http://$URL" ;; esac
if ! curl -s --max-time 3 "$URL/api/version" >/dev/null; then
  echo "Ollama no responde en $URL; intento abrirlo…"
  open -a Ollama 2>/dev/null || (command -v ollama >/dev/null && (ollama serve >/dev/null 2>&1 &))
  for _ in $(seq 1 30); do curl -s --max-time 2 "$URL/api/version" >/dev/null && break; sleep 1; done
fi
curl -s --max-time 3 "$URL/api/version" >/dev/null || { echo "[X] Ollama no responde en $URL. Ábrelo y vuelve a lanzar este script."; pausa_final; exit 3; }
echo "Ollama $(curl -s "$URL/api/version" | "$PY" -c 'import json,sys; print(json.load(sys.stdin).get("version"))') en $URL"

# Modelos de `ollama list`, sin los de embeddings (por nombre y por capacidades de /api/show)
MODELOS_TXT="$(ollama list 2>/dev/null | awk 'NR>1 && $1!="" {print $1}' | OLLAMA_URL="$URL" "$PY" -c '
import json, os, re, sys, urllib.request
url = os.environ["OLLAMA_URL"]
emb = re.compile(r"embed|bge|nomic|mxbai|minilm|e5-|gte-|rerank|arctic-embed|granite-embedding", re.I)
nombres = [l.strip() for l in sys.stdin if l.strip()]
if not nombres:                                   # sin la orden `ollama`: la lista sale de /api/tags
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
echo "Modelos de chat instalados (embeddings excluidos):"
for i in "${!MODELOS[@]}"; do printf "  %2d) %s\n" "$((i+1))" "${MODELOS[$i]}"; done
SEL="${BANCO_MODELOS:-}"
if [ -z "$SEL" ]; then read -r -p "Números separados por espacios o comas (Enter = todos): " SEL || SEL=""; fi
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

# Perfil (lote BANCO-RAPIDO-CLASES): rápido ≈ 8–10 min por modelo · estándar ≤ 45 min · completo = nocturno (3 reps de todo)
PERFIL="${BANCO_PERFIL:-}"
if [ -z "$PERFIL" ]; then
  echo
  echo "Perfil del banco:"
  echo "  1) rápido    (Enter) subconjunto fijo por categoría, 1 repetición, cribado y caché  · ~8–10 min por modelo"
  echo "  2) estándar  todas las tareas, 2 repeticiones                                        · ~30–45 min por modelo"
  echo "  3) completo  nocturno: 3 repeticiones de todo                                        · ~45–90 min por modelo"
  read -r -p "Elige 1, 2 o 3 (Enter = rápido): " RP || RP=""
  case "$RP" in 2|estandar|estándar) PERFIL="estandar" ;; 3|completo) PERFIL="completo" ;; *) PERFIL="rapido" ;; esac
fi
SUITES="${BANCO_SUITES:-code,tools,har05,inyeccion}"
REPS="${BANCO_REPS:-}"
EXTRA=()
[ -n "$REPS" ] && [ "$PERFIL" = "completo" ] && EXTRA+=(--reps "$REPS")
[ -n "${BANCO_CONCURRENCIA:-}" ] && EXTRA+=(--concurrencia "$BANCO_CONCURRENCIA")
[ -n "${BANCO_FORZAR:-}" ] && EXTRA+=(--forzar)
echo "Estimación (orientativa, modelos de 8–14 B en un M-series; lo ya medido y en caché no se repite):"
"$PY" -m eval.harness_multi --models "$(IFS=,; echo "${ELEGIDOS[*]}")" --suites "$SUITES" --perfil "$PERFIL" --estimar \
  || echo "(no se pudo estimar)"
# Reanudable: si hay un resultado incompleto, se ofrece seguir con él (no se repite lo ya medido)
SALIDA="${BANCO_SALIDA:-}"
if [ -z "$SALIDA" ]; then
  PREVIO="$(ls -t eval/results/harness-multi-2*-"$PERFIL".json 2>/dev/null | head -1)"
  if [ -n "$PREVIO" ] && "$PY" -c 'import json,sys; sys.exit(0 if not json.load(open(sys.argv[1])).get("completo") else 1)' "$PREVIO" 2>/dev/null; then
    read -r -p "Hay un banco a medias ($PREVIO). ¿Reanudarlo? (S/n) " R || R=""
    case "$R" in n|N|no|NO) ;; *) SALIDA="$PREVIO" ;; esac
  fi
fi
SALIDA="${SALIDA:-eval/results/harness-multi-$(date +%Y%m%d)-$PERFIL.json}"

preguntar_powermetrics
no_dormir
echo
echo "Modelos: $LISTA"
echo "Perfil: $PERFIL · suites: $SUITES · salida: $SALIDA · monitor: sí (cada 1 s) · powermetrics: $PM"
echo "Durante el banco se muestra «ETA» (tiempo restante estimado con lo ya medido)."
echo "Se puede cortar con Ctrl+C y relanzar: continúa donde se quedó."
echo
"$PY" -m eval.harness_multi --models "$LISTA" --suites "$SUITES" --perfil "$PERFIL" --salida "$SALIDA" --url "$URL" \
     --monitor --intervalo 1 --powermetrics "$PM" ${EXTRA[@]+"${EXTRA[@]}"}
RC=$?
BASE="${SALIDA%.json}"
DIR="$(dirname "$SALIDA")"
SUF="$(basename "$BASE" | sed 's/^harness-multi-//')"
abs() { case "$1" in /*) echo "$1" ;; *) echo "$REPO/$1" ;; esac; }
echo
echo "== Fin del banco (código $RC) =="
echo "Dile a Claude: ya está"
echo "Ficheros para pasarle:"
for f in "$SALIDA" "$BASE.md" "$DIR/telemetria-$SUF.md" "$DIR/telemetria-$SUF.json" \
         "$(ls -t "$DIR"/harness-perfiles-propuestos-*.json 2>/dev/null | head -1)" "$LOG"; do
  [ -n "$f" ] && [ -f "$f" ] && echo "  $(abs "$f")"
done
pausa_final
exit $RC
