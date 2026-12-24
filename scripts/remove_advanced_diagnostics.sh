#!/bin/bash
# Quita «Diagnóstico avanzado» de Lite (ver scripts/remove_advanced_diagnostics.py).
set -e
cd "$(dirname "$0")/.."
python3 scripts/remove_advanced_diagnostics.py "$@"
