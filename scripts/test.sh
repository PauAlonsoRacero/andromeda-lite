#!/bin/sh
# Uso: scripts/test.sh [fast|e2e|full]
#  fast (por defecto): todo menos navegador y estrés, en paralelo. Para cada cambio.
#  e2e: solo los recorridos con navegador, en paralelo. Antes de empaquetar o tocar la interfaz.
#  full: fast + e2e (lo que antes era «pytest» a secas).
cd "$(dirname "$0")/.." || exit 1
N=${TEST_WORKERS:-auto}
case "${1:-fast}" in
  fast) exec python3 -m pytest -q -p no:cacheprovider -n "$N" ;;
  e2e)  exec python3 -m pytest -q -p no:cacheprovider -n "$N" -m e2e ;;
  full) exec python3 -m pytest -q -p no:cacheprovider -n "$N" -m "not slow" ;;
  *) echo "uso: $0 [fast|e2e|full]"; exit 2 ;;
esac
