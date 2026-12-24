#!/bin/bash
# Andromeda Lite · DESCARGAR DATASETS DE BENCHMARKS PÚBLICOS (doble clic en el Finder). Lote BENCH-ESCALA.
# Muestra la lista (tamaño, licencia, acceso y fuente OFICIAL), pide «acepto» y descarga a una carpeta FUERA del repositorio
# ($ANDROMEDA_BENCH_DATA o ~/AndromedaBenchData), fijando el commit/versión y el sha256 de cada fichero en lock.json.
# Después todo funciona sin red: python -m eval.std --models <modelo>.
# Datasets con términos (GPQA): acéptalos en su página con tu cuenta de Hugging Face y exporta HF_TOKEN; este script NO los salta.
# Variables opcionales: BENCH_IDS="ifeval,gsm8k" (por defecto los del perfil rápido), ANDROMEDA_BENCH_DATA, HF_TOKEN, ANDROMEDA_REPO.
# Nada se instala solo. Para convertir los .parquet hace falta pyarrow (o duckdb) en el .venv: si falta, se dice.
set -u

andromeda_repo() {
  local aqui="$1" c
  if [ -n "${ANDROMEDA_REPO:-}" ] && [ -f "$ANDROMEDA_REPO/eval/std/datasets.py" ]; then REPO="$ANDROMEDA_REPO"; return 0; fi
  for c in "$aqui" "$aqui/.." "$aqui/../.." "$aqui"/*/ "$aqui"/../*/; do
    if [ -f "$c/eval/std/datasets.py" ]; then REPO="$(cd "$c" && pwd)"; return 0; fi
  done
  echo "[X] No encuentro el proyecto (eval/std/datasets.py) cerca de $aqui."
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
  return 0
}

pausa_final() {
  [ -n "${ANDROMEDA_SIN_PAUSA:-}" ] && return 0
  echo
  read -r -p "Pulsa Enter para cerrar esta ventana… " _ || R_EOF=""
}

AQUI="$(cd "$(dirname "$0")" && pwd)"
andromeda_repo "$AQUI" || { pausa_final; exit 1; }
cd "$REPO" || exit 1
andromeda_python || { pausa_final; exit 1; }
export PYTHONPATH="$REPO/backend:$REPO${PYTHONPATH:+:$PYTHONPATH}"

echo "== Datasets disponibles (fuentes oficiales) =="
"$PY" -m eval.std.datasets --listar
echo
if ! "$PY" -c 'import pyarrow' 2>/dev/null && ! "$PY" -c 'import duckdb' 2>/dev/null; then
  echo "[!] Ni pyarrow ni duckdb en $PY: los datasets en .parquet (MMLU-Pro, ARC, AIME, MMMU) no se podrán convertir."
  echo "    Si quieres esos, instálalo tú en el .venv:  \"$PY\" -m pip install pyarrow   (y vuelve a lanzar este script)."
  echo
fi
IDS="${BENCH_IDS:-}"
if [ -z "$IDS" ]; then
  echo "¿Qué datasets? Escribe ids separados por comas, «rapido» (ifeval,bfcl,gsm8k,mmlu_pro) o «todos»."
  read -r -p "> " IDS || IDS=""
fi
[ -z "$IDS" ] && { echo "Nada que descargar."; pausa_final; exit 0; }
if [ "$IDS" = "todos" ]; then
  IDS="$("$PY" -c 'from eval.std.datasets import CATALOGO; print(",".join(CATALOGO))')"
fi
"$PY" -m eval.std.datasets --descargar "$IDS"
RC=$?
echo
"$PY" -m eval.std.datasets --verificar
echo
[ $RC -eq 0 ] && echo "Listo. Siguiente paso: python -m eval.std --plan  y  python -m eval.std --models <modelo>" \
              || echo "Alguno no se descargó (mira el motivo arriba). El resto queda listo y verificado."
pausa_final
exit $RC
