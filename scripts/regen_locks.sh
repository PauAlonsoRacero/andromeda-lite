#!/usr/bin/env bash
# Regenera los locks con hashes de backend/locks/ (F63). Uno por plataforma porque uvloop/pyobjc/pythonnet dependen del SO.
# Requiere `uv` (https://docs.astral.sh/uv/). Versión de Python de empaquetado: 3.13 (F66).
#   pip install --require-hashes -r backend/locks/<server|desktop|dev>-<linux|macos|windows>.txt
set -euo pipefail
cd "$(dirname "$0")/../backend"
PY="${LOCK_PYTHON:-3.13}"
# Subir solo algunos paquetes (el resto queda fijado en lo que ya hay en el lock): UPGRADE="pypdf pillow" scripts/regen_locks.sh
UP=(); for p in ${UPGRADE:-}; do UP+=(--upgrade-package "$p"); done
mkdir -p locks
for plat in linux macos windows; do
  for env in server desktop dev; do
    case "$env" in server) src=requirements.txt;; *) src="requirements-$env.txt";; esac
    extra=()
    [ "$plat" = macos ] && extra=(--override locks/overrides-macos.txt)
    uv pip compile "$src" --generate-hashes --python-version "$PY" --python-platform "$plat" ${extra[@]+"${extra[@]}"} ${UP[@]+"${UP[@]}"} \
      --no-header --quiet -o "locks/$env-$plat.txt"
    echo "locks/$env-$plat.txt"
  done
done
# Pruebas de interfaz (solo Linux, solo CI): Playwright
uv pip compile requirements-e2e.txt --generate-hashes --python-version "$PY" --python-platform linux ${UP[@]+"${UP[@]}"} \
  --no-header --quiet -o locks/e2e-linux.txt
echo "locks/e2e-linux.txt"
# SBOM del job publish de release.yml (solo Linux)
uv pip compile requirements-sbom.txt --generate-hashes --python-version "$PY" --python-platform linux ${UP[@]+"${UP[@]}"} \
  --no-header --quiet -o locks/sbom-linux.txt
echo "locks/sbom-linux.txt"
