#!/usr/bin/env bash
# build_macos.sh — Construye Andromeda.app para macOS.
# Requisitos: Python 3.11+, Node 18+, y ejecutarlo EN un Mac.
set -e
cd "$(dirname "$0")/.."

echo "▸ 1/4  Frontend"
cd frontend && npm install && npm run build && cd ..

echo "▸ 2/4  Dependencias backend + PyInstaller"
# --no-deps: el lock está completo salvo onnxruntime, que en macOS va aparte (backend/locks/overrides-macos.txt).
for lock in backend/locks/desktop-macos.txt packaging/onnxruntime-macos.txt; do
  python3 -m pip install --no-deps --require-hashes -r "$lock" --break-system-packages 2>/dev/null \
    || python3 -m pip install --no-deps --require-hashes -r "$lock"
done

echo "▸ 3/4  Empaquetado (.app)"
pyinstaller build_desktop.spec --noconfirm

echo "▸ 4/4  Listo"
echo "   → dist/Andromeda.app"
echo "   Para distribuir fuera de tu Mac, fírmala y notarízala con tu Apple Developer ID:"
echo "     codesign --deep --force --options runtime --sign \"Developer ID Application: TU NOMBRE\" dist/Andromeda.app"
echo "     xcrun notarytool submit ... (ver docs de Apple)"
