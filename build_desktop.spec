# -*- mode: python ; coding: utf-8 -*-
"""
build_desktop.spec — PyInstaller spec para Andromeda Desktop.
Funciona en Windows (.exe) y macOS (.app): PyInstaller usa la plataforma actual.
Compilar:  pyinstaller build_desktop.spec --noconfirm
"""
import os
import platform
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_submodules, collect_data_files
import docx

BUILD_EDITION = os.environ.get("ANDROMEDA_BUILD_EDITION", "lite").strip().lower()
SLIM_MAC = (sys.platform == "darwin" and platform.machine() == "arm64" and BUILD_EDITION != "pro"
            and os.environ.get("ANDROMEDA_SLIM_MAC", "1") != "0")
OPTIONAL_MAC_MODULES = [
    "faster_whisper", "ctranslate2", "onnxruntime", "av", "tokenizers", "huggingface_hub", "hf_xet",
    "pdfplumber", "pdfminer", "pypdfium2", "pypdfium2_raw", "numpy",
    "trafilatura", "justext", "htmldate", "courlan", "dateparser",
]
BABEL_LOCALES = {"en", "en_US", "en_GB", "es", "es_ES", "ca", "ca_ES", "eu", "gl", "fr", "de", "it", "pt", "pt_BR", "zh", "zh_Hans", "zh_Hant", "root"}

ROOT = Path(SPECPATH)
sys.path.insert(0, str(ROOT / "backend"))

# python-docx abre parts/../templates. El directorio intermedio debe existir en disco.
datas = collect_data_files("reportlab", includes=["fonts/Vera*.ttf", "fonts/bitstream-vera-license.txt"]) + [
    (str(Path(docx.__file__).parent / "parts" / "__init__.py"), "docx/parts"),
    (str(ROOT / "backend/prompts"), "prompts"),
    (str(ROOT / "backend/app/artifacts/fonts"), "app/artifacts/fonts"),
    (str(ROOT / "backend/app/core/webgen/templates"), "app/core/webgen/templates"),
    (str(ROOT / "frontend" / "dist"), "frontend/dist"),
    (str(ROOT / "backend" / "app" / "cloud" / "license_public.pem"), "app/cloud"),
    # CORE-01: desktop.py y el CLI cargan el resolvedor de rutas por archivo, antes de importar `app`
    (str(ROOT / "backend" / "app" / "platform_support" / "paths.py"), "app/platform_support"),
    (str(ROOT / "backend" / "app" / "core" / "first_run.py"), "app/core"),   # BOOT-02: decisión de la Bienvenida
    (str(ROOT / "desktop_assets" / "welcome_scene.html"), "desktop_assets"),   # BOOT-01: escena de la Bienvenida
]

if SLIM_MAC:
    for resource in sorted((ROOT / "config").rglob("*")):
        relative = resource.relative_to(ROOT / "config")
        if resource.is_file() and relative.parts[:2] != ("plugins", "claude") and resource.name != ".DS_Store":
            datas.append((str(resource), str(Path("config") / relative.parent)))
    extra_manifest = ROOT / "packaging" / "macos-extras.json"
    if extra_manifest.is_file():
        datas.append((str(extra_manifest), "packaging"))
else:
    datas.append((str(ROOT / "config"), "config"))

binaries = []

hiddenimports = [
    "uvicorn.logging", "uvicorn.loops", "uvicorn.loops.auto",
    "uvicorn.protocols", "uvicorn.protocols.http", "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets", "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan", "uvicorn.lifespan.on",
    "app", "yaml",
    "jwt", "cryptography",
    "docx", "openpyxl", "reportlab", "reportlab.platypus", "reportlab.lib",
    # pywebview: el módulo base
    "webview",
]

# CRÍTICO: httpx hace imports perezosos de sus transportes y dependencias
# (httpcore, h11, anyio, sniffio, certifi). El análisis estático de PyInstaller
# los pierde y, en el .exe, TODA llamada httpx falla en silencio → "Ollama no
# detectado" y el chat tampoco responde. collect_all empaqueta el árbol completo.
for _pkg in ("httpx", "httpcore", "h11", "anyio", "sniffio", "certifi"):
    try:
        _d, _b, _h = collect_all(_pkg)
        datas += _d
        binaries += _b
        hiddenimports += _h
    except Exception:
        hiddenimports.append(_pkg)
hiddenimports += collect_submodules("httpx") + collect_submodules("httpcore")

# Dictado y chat por voz: DE SERIE en el instalable (decidido por Pau el 20/10). faster-whisper arrastra ctranslate2, onnxruntime, av y
# tokenizers (~100 MB). Para una compilación ligera sin voz:  ANDROMEDA_NO_VOICE=1 pyinstaller build_desktop.spec --noconfirm
# (collect_all recoge también los binarios y el VAD de Silero que viaja dentro de faster_whisper). NO verificado en un build real.
if not SLIM_MAC and os.environ.get("ANDROMEDA_NO_VOICE") != "1":
    for _pkg in ("faster_whisper", "ctranslate2", "onnxruntime", "tokenizers", "av", "huggingface_hub"):
        # Sin try/except el build abortaba si faltaba un paquete (p. ej. onnxruntime en macOS, que build_macos_app.command
        # trata como opcional): ahora se avisa y se compila sin voz local; el dictado mostrará "no disponible".
        try:
            _d, _b, _h = collect_all(_pkg)
        except Exception as _e:
            print(f"[build_desktop.spec] AVISO: {_pkg} no está instalado ({_e}); se empaqueta sin él (dictado local limitado).")
            continue
        datas += _d
        binaries += _b
        hiddenimports += _h

# Presentaciones (python-pptx): DE SERIE. Análisis de datos (DuckDB, ~58 MB): EXTRA OPCIONAL, fuera del instalable salvo
# BUILD_WITH_DUCKDB=1 (decidido por Pau el 30/10). Se importan de forma perezosa dentro de app/agent, así que el análisis estático no los
# ve: collect_all recoge las plantillas XML por defecto de pptx (sin ellas Presentation() falla en el .exe). NO verificado en un build real.
_OPT_PKGS = ("duckdb",) if os.environ.get("BUILD_WITH_DUCKDB") == "1" else ()
# UI7-WEB: trafilatura, justext, htmldate y courlan leen archivos de datos (settings.cfg, listas de palabras) de su carpeta.
_web_packages = () if SLIM_MAC else ("trafilatura", "justext", "htmldate", "courlan")
for _pkg in ("pptx", "lxml", "xlsxwriter") + _web_packages + _OPT_PKGS:
    try:
        _d, _b, _h = collect_all(_pkg)
        datas += _d
        binaries += _b
        hiddenimports += _h
    except Exception:
        hiddenimports.append(_pkg)

# F46: `keyring` descubre sus backends por entry points (metadatos del paquete) y por submódulos de keyring.backends; sin
# copiar los metadatos el binario cae al archivo SIN avisar. NO verificado en macOS/Windows reales (ver pasos de release).
try:
    from PyInstaller.utils.hooks import copy_metadata
    for _pkg in ("keyring", "jaraco.classes", "jaraco.functools", "jaraco.context"):
        try:
            datas += copy_metadata(_pkg)
        except Exception:
            pass
    hiddenimports += collect_submodules("keyring.backends") + ["keyring", "jaraco.classes", "jaraco.functools", "jaraco.context"]
    if sys.platform == "win32":
        hiddenimports += ["win32ctypes.pywin32.pywintypes", "win32ctypes.pywin32.win32cred"]
except Exception:
    pass

# Módulos que solo existen en Andromeda Pro (docs/FRONTERA-LITE-PRO.md). Lite no los empaqueta: se cargan solo con la edición Pro
# (app/__init__.py los importa dentro de la condición de cada feature). Para un build Pro: ANDROMEDA_BUILD_EDITION=pro.
PRO_ONLY = ["app.routes.lab", "app.routes.mlops", "app.routes.orchestra_eval",
            "app.core.executor_multi", "app.execution.specialist_batch"]   # HF121-06: el código está en el segundo; el primero es el alias

# El propio backend: buena parte de los módulos se importan DENTRO de funciones
# (para evitar ciclos y acelerar el arranque), y el análisis estático de
# PyInstaller no ve esos imports. Sin recolectar el árbol completo, en el .app
# fallan justo las piezas cargadas de forma perezosa: skills, RAG, el almacén de
# claves MCP o el instalador de runtimes.
try:
    hiddenimports += collect_submodules("app")
except Exception:
    # Respaldo explícito con los paquetes que sí sabemos que existen.
    hiddenimports += [
        "app.rag", "app.rag.bm25", "app.skills", "app.skills.loader",
        "app.mcp", "app.mcp.secrets_store", "app.mcp.runtime_installer",
        "app.core.slash_commands", "app.core.compaction",
        "app.routes.save_file", "app.routes.components_health",
        "app.routes.rag", "app.routes.skills", "app.routes.commands",
    ]

# Backend de ventana específico de cada plataforma. Sin estos, PyInstaller
# puede no empaquetar el motor correcto y la ventana saldría en blanco.
if sys.platform == "win32":
    # Windows 11 usa EdgeChromium (WebView2) vía pythonnet (clr).
    hiddenimports += [
        "webview.platforms.edgechromium",
        "webview.platforms.winforms",
        "clr",
    ]
elif sys.platform == "darwin":
    hiddenimports += ["webview.platforms.cocoa"]
    # pyobjc: pywebview los importa en tiempo de ejecución (no en el análisis
    # estático de PyInstaller), así que hay que empaquetarlos explícitamente.
    # Sin esto el .app se genera "bien" pero no abre ninguna ventana.
    for _pkg in ("objc", "Cocoa", "WebKit", "Quartz", "Foundation"):
        try:
            _d, _b, _h = collect_all(_pkg)
            datas += _d
            binaries += _b
            hiddenimports += _h
        except Exception:
            hiddenimports.append(_pkg)
else:
    hiddenimports += ["webview.platforms.gtk", "webview.platforms.qt"]

if BUILD_EDITION != "pro":
    hiddenimports = [h for h in hiddenimports if h not in PRO_ONLY]
_excludes = ["tkinter", "matplotlib", "pytest"] + ([] if BUILD_EDITION == "pro" else PRO_ONLY)
if SLIM_MAC:
    _excludes += OPTIONAL_MAC_MODULES

a = Analysis(
    ["desktop.py"],
    pathex=[str(ROOT / "backend")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=_excludes,
    noarchive=False,
    optimize=2 if SLIM_MAC else 0,
)
if SLIM_MAC:
    # Babel busca el idioma padre por nombre (p. ej. zh_Hans_CN -> zh_Hans -> zh).
    a.datas = [item for item in a.datas if not item[0].startswith("babel/locale-data/")
               or not item[0].endswith(".dat") or Path(item[0]).stem in BABEL_LOCALES]

pyz = PYZ(a.pure)

exe = EXE(
    pyz, a.scripts, [],
    # Siempre carpeta, nunca un solo archivo: dentro de un .app, el modo de un solo archivo arranca dos procesos y macOS los
    # cuenta como dos aplicaciones (dos iconos, el primero sin ventana; al cerrar una se cierra la otra).
    exclude_binaries=True,
    strip=SLIM_MAC,
    target_arch="arm64" if SLIM_MAC else None,
    name="Andromeda",
    console=False,                 # SIN consola: app de escritorio pura
    icon=str(ROOT / "andromeda.ico") if sys.platform == "win32" else str(ROOT / "andromeda.icns"),
    # macOS: hardened runtime con packaging/macos.entitlements (micrófono, memoria ejecutable). PyInstaller solo firma si hay
    # identidad (CODESIGN_IDENTITY); sin ella estos dos valores se ignoran y no pasa nada. NO PROBADO en una notarización real.
    codesign_identity=(os.environ.get("CODESIGN_IDENTITY") or None) if sys.platform == "darwin" else None,
    entitlements_file=str(ROOT / "packaging" / "macos.entitlements") if sys.platform == "darwin" else None,
)

coll = COLLECT(exe, a.binaries, a.datas, strip=SLIM_MAC, name="Andromeda")

# macOS: envolver en .app bundle nativo
if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Andromeda.app",
        icon=str(ROOT / "andromeda.icns"),
        bundle_identifier="com.pau.andromeda",
        version=(ROOT / "VERSION").read_text(encoding="utf-8").strip(),      # sin esto, «Obtener información» dice 0.0.0
        info_plist={
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
            "CFBundleDisplayName": "Andromeda",
            "CFBundleName": "Andromeda",
            # WKWebView: permitir http://127.0.0.1 (backend local)
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
            "NSMicrophoneUsageDescription": "Andromeda usa el micrófono solo para el dictado por voz, en tu equipo.",
        },
    )
