#!/usr/bin/env bash
# Evals de regresión con un modelo REAL (Fase 17.3). Lo lanzas tú en tu Mac/PC; guarda un JSON con fecha y compara con el anterior.
#   scripts/eval_real.sh qwen3:8b            # 3 repeticiones por tarea (pass^3)
#   REPEAT=5 scripts/eval_real.sh llama3.1:8b
# Salida: eval/results/real-<modelo>-<fecha>.json · sale con código 1 si alguna tarea empeora respecto al anterior del mismo modelo.
set -euo pipefail
MODEL="${1:?uso: scripts/eval_real.sh <modelo> (p. ej. qwen3:8b)}"
REPEAT="${REPEAT:-3}"
cd "$(dirname "$0")/.."
mkdir -p eval/results
SAFE="${MODEL//[^A-Za-z0-9._-]/_}"
OUT="eval/results/real-${SAFE}-$(date +%Y%m%d-%H%M).json"
PREV=""
for f in $(ls -1t eval/results/real-"${SAFE}"-*.json 2>/dev/null); do PREV="$f"; break; done
ARGS=(eval --model "$MODEL" --repeat "$REPEAT" --out "$OUT")
[ -n "$PREV" ] && ARGS+=(--baseline "$PREV") && echo "Comparando con: $PREV"
echo "Ollama: $(curl -s localhost:11434/api/version)"
PY="${PYTHON:-python3}"
set +e
"$PY" cli/andromeda_cli.py "${ARGS[@]}"
RC=$?
set -e
echo "Guardado: $OUT (código $RC; 1 = alguna tarea empeoró)"
echo "Mándame ese JSON y la salida de 'ollama ps' para el informe."
exit $RC
