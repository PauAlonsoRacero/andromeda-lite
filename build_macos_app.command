#!/bin/bash
# build_macos_app.command — Compila Andromeda.app standalone (ejecutar EN macOS)
# Doble clic en Finder o:  bash build_macos_app.command
set -e
cd "$(dirname "$0")"

echo "[0/5] Comprobando requisitos..."
. scripts/pick_python.sh || exit 1          # prefiere python3.13/3.12; deja PY, PY_VERSION y PY_WARN
command -v npm >/dev/null || { echo "[X] npm no encontrado. Instala Node.js LTS (https://nodejs.org o brew install node)"; exit 1; }
echo "  Python $PY_VERSION ($PY) | npm $(npm --version)"
[ -n "$PY_WARN" ] && echo "  [!] $PY_WARN"

# CRÍTICO: limpiar artefactos de builds anteriores. PyInstaller cachea en
# build/ y reutiliza objetos compilados; sin esto puede empaquetar código
# VIEJO aunque hayas actualizado los fuentes. Borrar garantiza un build limpio.
echo "[0.5/5] Limpiando builds anteriores (build/, dist/, frontend/dist)..."
rm -rf build dist frontend/dist
if ! find . -name "__pycache__" -type d -prune -exec rm -rf {} +; then
    echo "  Aviso: no se pudieron borrar todos los __pycache__ (no afecta al build)"
fi

echo "[1/5] Compilando frontend..."
(cd frontend && npm install --no-audit --no-fund && npx vite build)
# Comprobar que el frontend se generó de verdad; si no, abortar (mejor fallar
# aquí que empaquetar una interfaz vieja o vacía).
if [ ! -f frontend/dist/index.html ]; then
  echo "[X] El frontend no se compiló (no existe frontend/dist/index.html). Abortando."
  exit 1
fi
echo "  Frontend OK: $(find frontend/dist -name '*.js' | head -1)"

echo "[2/5] Creando entorno de build (.venv-build)..."
# venv: evita el bloqueo PEP 668 del Python de Homebrew y no ensucia el sistema
"$PY" -m venv .venv-build
source .venv-build/bin/activate
python -m pip install --upgrade pip --quiet

echo "[3/5] Instalando dependencias (solo wheels precompilados)..."
# --only-binary=:all: en los paquetes con código nativo evita compilar con Rust/C.
# Si tu versión de Python es muy nueva y algún wheel no existe aún, el segundo
# intento permite compilar solo ese paquete.
# --no-deps: el lock está completo (menos onnxruntime, que se instala aparte porque sus versiones con
# wheel para Python 3.14 solo existen para macOS 14+ y el resolvedor de locks apunta a macOS 13).
if ! python -m pip install --no-deps --only-binary=pydantic-core,uvloop,httptools,watchfiles,psutil \
        --prefer-binary --require-hashes -r backend/locks/desktop-macos.txt; then
    echo "  Algún wheel no estaba disponible; reintentando sin restricción..."
    python -m pip install --no-deps --prefer-binary --require-hashes -r backend/locks/desktop-macos.txt
fi
echo "  Instalando onnxruntime ${ORT_PIN:-1.23.2} (dictado local, con hashes: packaging/onnxruntime-macos.txt)..."
# Opcional: si falla, el dictado local no funcionará y build_desktop.spec lo empaqueta sin él (try/except en collect_all de voz).
python -m pip install --no-deps --only-binary=:all: --require-hashes -r packaging/onnxruntime-macos.txt \
    || { echo "  [!] onnxruntime no se pudo instalar: el dictado local no funcionará en esta build (se continúa)."; }

# pyobjc (backend "cocoa" de pywebview) ya va en backend/locks/desktop-macos.txt con versión fija y hashes (12.2.2): no se
# instala aparte. Aquí solo se comprueba que importa; si no, la ventana puede no abrir.

echo "[4/5] Empaquetando con PyInstaller (varios minutos)..."
if [[ "$(uname)" == "Darwin" ]]; then
  python -c "import objc, Cocoa, WebKit" 2>/dev/null \
    && echo "  pyobjc OK (objc, Cocoa, WebKit importan correctamente)" \
    || echo "  [!] pyobjc no disponible; se compila igualmente. Si la app no abre después, instala:
      regenera el entorno: pip install --no-deps --require-hashes -r backend/locks/desktop-macos.txt"
fi
if [[ "$(uname -m)" == "arm64" && "${ANDROMEDA_BUILD_EDITION:-lite}" != "pro" && "${ANDROMEDA_SLIM_MAC:-1}" != "0" ]]; then
    mkdir -p dist
    python packaging/build_macos_extras.py dist/Andromeda-Extras-macOS-arm64.zip
fi
python -m PyInstaller build_desktop.spec --noconfirm --clean
deactivate

# Firma opcional: solo si defines CODESIGN_IDENTITY (p. ej. "Developer ID Application: NOMBRE (TEAMID)"). Sin identidad NO se firma
# y NO falla. Con ella se usa el hardened runtime con packaging/macos.entitlements (micrófono, memoria ejecutable de Python).
# La notarización (xcrun notarytool) y el grapado NO se hacen aquí: ver packaging/README.md.
if [ -n "${CODESIGN_IDENTITY:-}" ] && [ -d dist/Andromeda.app ]; then
  echo "  Firmando dist/Andromeda.app con '${CODESIGN_IDENTITY}' y packaging/macos.entitlements..."
  codesign --deep --force --options runtime --timestamp \
      --entitlements packaging/macos.entitlements --sign "$CODESIGN_IDENTITY" dist/Andromeda.app \
      || echo "  [!] codesign falló; la app queda SIN firmar (se continúa)."
else
  echo "  (sin CODESIGN_IDENTITY: app sin firmar)"
fi

echo "[5/5] Listo."
echo ""
echo "  Aplicación: dist/Andromeda.app"
echo "  Muévela a /Applications si quieres."
echo ""
echo "  ► Primera apertura (app sin firmar):"
echo "    - Clic derecho sobre Andromeda.app → Abrir → Abrir"
echo "    - Si macOS la bloquea igualmente, ejecuta:"
echo "        xattr -cr dist/Andromeda.app"
echo "      y vuelve a abrirla."
echo ""
echo "  ► Requisito: Ollama instalado (https://ollama.com/download)"
