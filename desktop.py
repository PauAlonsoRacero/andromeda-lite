r"""
desktop.py — Lanzador de Andromeda como aplicación de escritorio standalone.

Arranca el backend FastAPI en un hilo y abre una ventana NATIVA (pywebview).
Todo el output va a un archivo de log para poder diagnosticar fallos
(crítico: en modo ventana de PyInstaller, sys.stdout/stderr son None y
cualquier print/log a consola crashea el proceso en silencio).

Log:  %APPDATA%\Andromeda\andromeda.log   (Windows)
      ~/Library/Application Support/Andromeda/andromeda.log   (macOS)
"""
from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
import traceback
from pathlib import Path


# ── Rutas ─────────────────────────────────────────────────────────────────────
def app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)
    return Path(__file__).parent


def _paths_module():
    """CORE-01: el resolvedor único (backend/app/platform_support/paths.py), cargado por ruta ANTES de importar el paquete `app`
    (su config.py lee el entorno al importarse). En el binario va como archivo de datos (build_desktop.spec)."""
    import importlib.util
    for cand in (app_root() / "backend" / "app" / "platform_support" / "paths.py", app_root() / "app" / "platform_support" / "paths.py"):
        if cand.is_file():
            spec = importlib.util.spec_from_file_location("andromeda_paths", cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    raise RuntimeError("falta app/platform_support/paths.py en la instalación")


def user_data_dir() -> Path:
    """Misma carpeta que el servidor, el CLI y Docker: ANDROMEDA_DATA_DIR, o la estándar del sistema, o la antigua
    ~/.andromeda si es la única con datos (se usa en su sitio, no se mueve)."""
    return _paths_module().ensure_data_dir()


def _first_run_module():
    """BOOT-02: decisión de la Bienvenida, cargada por ruta como paths.py (antes del backend y sin hidratación)."""
    import importlib.util
    for cand in (app_root() / "backend" / "app" / "core" / "first_run.py", app_root() / "app" / "core" / "first_run.py"):
        if cand.is_file():
            spec = importlib.util.spec_from_file_location("andromeda_first_run", cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    return None


def welcome_decision() -> dict:
    """¿Mostrar la Bienvenida en este arranque? Fuente de verdad: first_run.json (nunca localStorage ni el backend)."""
    m = _first_run_module()
    if m is None:
        return {"show": False, "reason": "missing_module"}
    try:
        return m.decide(DATA_DIR)
    except Exception:                                    # noqa: BLE001 — la Bienvenida nunca bloquea el arranque
        return {"show": False, "reason": "error"}


def _first_run_call(name: str, **kw) -> None:
    """mark_started / mark_seen sin bloquear nunca el arranque."""
    m = _first_run_module()
    if m is None:
        return
    try:
        getattr(m, name)(DATA_DIR, **kw)
    except Exception:                                    # noqa: BLE001
        pass


def _logo_data_uri() -> str:
    """El logo REAL de Andromeda (frontend/public/andromeda-logo.png, el de la barra lateral) como data: URI. '' si falta."""
    import base64
    for cand in (DIST / "andromeda-logo.png", ROOT / "frontend" / "public" / "andromeda-logo.png"):
        try:
            if cand.exists():
                return "data:image/png;base64," + base64.b64encode(cand.read_bytes()).decode("ascii")
        except OSError:
            pass
    return ""


def _brand_font_css() -> str:
    """@font-face embebidas: Playfair Display 600 (el nombre «Andromeda», como en la barra lateral) e Inter 400 (texto).
    Se toman del build (frontend/dist/assets) o de node_modules; si no están, quedan los respaldos Georgia / sistema."""
    import base64
    css = []
    for fam, peso, patron, nm in (("Playfair Display", 600, "playfair-display-latin-600-normal-*.woff2",
                                   "@fontsource/playfair-display/files/playfair-display-latin-600-normal.woff2"),
                                  ("Inter", 400, "inter-latin-400-normal-*.woff2", "@fontsource/inter/files/inter-latin-400-normal.woff2")):
        cands = sorted((DIST / "assets").glob(patron)) if (DIST / "assets").exists() else []
        cands.append(ROOT / "frontend" / "node_modules" / nm)
        for c in cands:
            try:
                if c.exists():
                    b = base64.b64encode(c.read_bytes()).decode("ascii")
                    css.append(f"@font-face{{font-family:'{fam}';font-style:normal;font-weight:{peso};font-display:block;"
                               f"src:url(data:font/woff2;base64,{b}) format('woff2')}}")
                    break
            except OSError:
                pass
    return "\n".join(css)


def _app_version() -> str:
    """Versión que enseña la Bienvenida (archivo VERSION; sin él, vacía)."""
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip()[:20]
    except Exception:                                    # noqa: BLE001
        return ""


WELCOME_MAX_S = 25.0  # escena: ~11 s


def build_welcome_html() -> str | None:
    """BOOT-01: la escena de Bienvenida con logo y música (SND-02) embebidos. None si falta algún recurso (→ splash normal)."""
    import base64
    import json as _json
    try:
        tpl = (ROOT / "desktop_assets" / "welcome_scene.html").read_text(encoding="utf-8")
        man = _json.loads((DIST / "sounds" / "manifest.json").read_text(encoding="utf-8"))
        w = next(x for x in man["sounds"] if x["id"] == "welcome_score")
        logo = _logo_data_uri()
        if not logo:
            return None
        audio = base64.b64encode((DIST / "sounds" / w["file"]).read_bytes()).decode("ascii")
    except Exception:                                    # noqa: BLE001 — la Bienvenida nunca bloquea el arranque
        return None
    lang = _LANG if _LANG in ("es", "en", "de", "zh", "fr", "ca") else "en"
    accents = {'blue': '#0a7cff', 'purple': '#a550a7', 'pink': '#f74f9e', 'red': '#ff5257', 'orange': '#f7821b', 'yellow': '#ffc600', 'green': '#62ba46', 'graphite': '#8c8c8f', 'andromeda': '#7a78e6'}
    accent = accents.get(_ui_pref("andromeda_accent", "andromeda"), "#7a78e6")
    return (tpl.replace("__ACCENT__", accent).replace("__LOGO__", logo).replace("/*__FONTS__*/", _brand_font_css())
            .replace("__AUDIO__", "data:audio/wav;base64," + audio)
            .replace("__SYNC__", _json.dumps(w["sync_points_s"]))
            .replace("__END__", str(round(w["duration_ms"] / 1000, 3)))
            .replace("__PREPARING__", _json.dumps(_tr("preparing")))
            .replace("__SKIP_HINT__", _tr("skip_hint").replace("<", "&lt;"))
            .replace("__LANG__", lang).replace("__VERSION__", _app_version()))


ROOT = app_root()
DATA_DIR = user_data_dir()
LOG_PATH = DATA_DIR / "andromeda.log"

# ── CRÍTICO: redirigir stdout/stderr ANTES de cualquier import que loguee ────
# En un .exe sin consola (console=False), sys.stdout es None. Uvicorn, logging
# y cualquier print() crashearían el backend al instante.
_paths_module().rotate_file(LOG_PATH)     # CORE-05: andromeda.log rota a .1/.2/.3 al pasar de 10 MB
_log_file = open(LOG_PATH, "a", buffering=1, encoding="utf-8", errors="replace")
if sys.stdout is None or getattr(sys, "frozen", False):
    sys.stdout = _log_file
if sys.stderr is None or getattr(sys, "frozen", False):
    sys.stderr = _log_file

print(f"\n{'='*60}\nAndromeda Desktop — arranque {time.strftime('%Y-%m-%d %H:%M:%S')}")
print(f"ROOT={ROOT}\nDATA={DATA_DIR}\nPython={sys.version}\nfrozen={getattr(sys,'frozen',False)}")

BACKEND = ROOT / "backend"
DIST = ROOT / "frontend" / "dist"
sys.path.insert(0, str(BACKEND))

# Config vía env (prefijo ANDROMEDA_ + nombre exacto del campo de Settings)
# La interfaz es SIEMPRE la de este ejecutable. Con setdefault, una variable
# ANDROMEDA_FRONTEND_DIST que quedara en el sistema de una instalación anterior
# ganaba, y la app nueva servía la interfaz antigua.
os.environ["ANDROMEDA_FRONTEND_DIST"] = str(DIST)

# Identificador de ESTE arranque: sirve para comprobar que el servidor que
# responde en el puerto es el nuestro y no otra Andromeda abierta (una versión
# antigua en segundo plano respondía y la ventana cargaba su interfaz).
import secrets as _secrets
INSTANCE_ID = _secrets.token_hex(8)
os.environ["ANDROMEDA_INSTANCE_ID"] = INSTANCE_ID
os.environ.setdefault("ANDROMEDA_DATA_DIR", str(DATA_DIR))


# ── i18n del splash (la UI aún no ha cargado, así que traducimos aquí) ──────────
def _detect_lang() -> str:
    """Idioma para el splash: lo guardado por la UI, o el locale del SO, o 'en'."""
    try:
        import json as _json
        st = DATA_DIR / "ui_state.json"
        if st.exists():
            v = _json.loads(st.read_text(encoding="utf-8")).get("andromeda_lang")
            if v in ("en", "es", "de", "zh", "fr", "ca"):
                return v
    except Exception:
        pass
    try:
        import locale
        code = (locale.getdefaultlocale()[0] or "en")[:2].lower()
        if code in ("en", "es", "de", "zh", "fr", "ca"):
            return code
    except Exception:
        pass
    return "en"


_SPLASH_I18N = {
    "sub":      {"en": "Local AI orchestration", "es": "Orquestaci\u00f3n de IA local",
                 "de": "Lokale KI-Orchestrierung", "zh": "\u672c\u5730 AI \u7f16\u6392", "fr": "Orchestration d'IA locale", "ca": "Orquestraci\u00f3 d'IA local"},
    "init":     {"en": "Starting core\u2026", "es": "Iniciando n\u00facleo\u2026",
                 "de": "Kern wird gestartet\u2026", "zh": "\u6b63\u5728\u542f\u52a8\u6838\u5fc3\u2026", "fr": "D\u00e9marrage du noyau\u2026", "ca": "Iniciant el nucli\u2026"},
    "backend":  {"en": "Starting backend\u2026", "es": "Arrancando backend\u2026",
                 "de": "Backend wird gestartet\u2026", "zh": "\u6b63\u5728\u542f\u52a8\u540e\u7aef\u2026", "fr": "D\u00e9marrage du backend\u2026", "ca": "Arrencant el backend\u2026"},
    "check_ol": {"en": "Checking Ollama\u2026", "es": "Comprobando Ollama\u2026",
                 "de": "Ollama wird gepr\u00fcft\u2026", "zh": "\u6b63\u5728\u68c0\u67e5 Ollama\u2026", "fr": "V\u00e9rification d'Ollama\u2026", "ca": "Comprovant Ollama\u2026"},
    "ol_ok":    {"en": "Ollama connected \u00b7 loading interface\u2026", "es": "Ollama conectado \u00b7 cargando interfaz\u2026",
                 "de": "Ollama verbunden \u00b7 Oberfl\u00e4che l\u00e4dt\u2026", "zh": "Ollama \u5df2\u8fde\u63a5 \u00b7 \u52a0\u8f7d\u754c\u9762\u2026", "fr": "Ollama connect\u00e9 \u00b7 chargement\u2026", "ca": "Ollama connectat \u00b7 carregant la interf\u00edcie\u2026"},
    "ol_no":    {"en": "Ollama not detected \u00b7 loading interface\u2026", "es": "Ollama no detectado \u00b7 cargando interfaz\u2026",
                 "de": "Ollama nicht erkannt \u00b7 Oberfl\u00e4che l\u00e4dt\u2026", "zh": "\u672a\u68c0\u6d4b\u5230 Ollama \u00b7 \u52a0\u8f7d\u754c\u9762\u2026", "fr": "Ollama non d\u00e9tect\u00e9 \u00b7 chargement\u2026", "ca": "Ollama no detectat \u00b7 carregant la interf\u00edcie\u2026"},
    "ready":    {"en": "Ready", "es": "Listo", "de": "Bereit", "zh": "\u5c31\u7eea", "fr": "Pr\u00eat", "ca": "A punt"},
    # BOOT-03
    "close":    {"en": "Close", "es": "Cerrar", "de": "Schlie\u00dfen", "zh": "\u5173\u95ed", "fr": "Fermer", "ca": "Tanca"},
    "progress": {"en": "Startup progress", "es": "Progreso del arranque", "de": "Startfortschritt", "zh": "\u542f\u52a8\u8fdb\u5ea6", "fr": "Progression du d\u00e9marrage", "ca": "Progr\u00e9s de l'arrencada"},
    "err_title": {"en": "Andromeda could not start", "es": "Andromeda no pudo arrancar", "de": "Andromeda konnte nicht starten", "zh": "Andromeda \u65e0\u6cd5\u542f\u52a8", "fr": "Andromeda n'a pas pu d\u00e9marrer", "ca": "Andromeda no ha pogut arrencar"},
    "err_hint": {"en": "Copy this log for diagnosis. It is also saved at:", "es": "Copia este registro para el diagn\u00f3stico. Tambi\u00e9n est\u00e1 guardado en:", "de": "Kopiere dieses Protokoll zur Diagnose. Es ist auch gespeichert unter:", "zh": "\u590d\u5236\u6b64\u65e5\u5fd7\u7528\u4e8e\u8bca\u65ad\u3002\u5b83\u4e5f\u4fdd\u5b58\u5728\uff1a", "fr": "Copiez ce journal pour le diagnostic. Il est aussi enregistr\u00e9 dans :", "ca": "Copia aquest registre per al diagn\u00f2stic. Tamb\u00e9 est\u00e0 desat a:"},
    # BOOT-01: escena de Bienvenida
    "preparing": {"en": "Getting Andromeda ready\u2026", "es": "Preparando Andromeda\u2026", "de": "Andromeda wird vorbereitet\u2026",
                  "zh": "\u6b63\u5728\u51c6\u5907 Andromeda\u2026", "fr": "Pr\u00e9paration d'Andromeda\u2026", "ca": "Preparant Andromeda\u2026"},
    "skip_hint": {"en": "Esc to skip", "es": "Esc para saltar", "de": "Esc zum \u00dcberspringen", "zh": "\u6309 Esc \u8df3\u8fc7",
                  "fr": "\u00c9chap pour passer", "ca": "Esc per saltar"},
    "err_copy": {"en": "Copy diagnosis", "es": "Copiar diagn\u00f3stico", "de": "Diagnose kopieren", "zh": "\u590d\u5236\u8bca\u65ad", "fr": "Copier le diagnostic", "ca": "Copia el diagn\u00f2stic"},
}
_LANG = _detect_lang()


def _tr(key: str) -> str:
    return _SPLASH_I18N.get(key, {}).get(_LANG) or _SPLASH_I18N.get(key, {}).get("en", key)
# En Lite la cuenta es OPCIONAL y la app es 100% local: NO se exige login.
# (En Pro multiusuario esto se activaría, pero Lite nunca debe bloquear la API.)
os.environ.setdefault("ANDROMEDA_AUTH_REQUIRED", "0")   # Lite: sin gate de login
if sys.platform != "win32":      # WebKit (macOS/Linux): el puente de pywebview usa new Function y la CSP lo bloquearía
    os.environ.setdefault("ANDROMEDA_CSP_EVAL", "1")
os.environ.setdefault("ANDROMEDA_TELEMETRY_DB_PATH", str(DATA_DIR / "telemetry.db"))
os.environ.setdefault("ANDROMEDA_MLOPS_DB_PATH", str(DATA_DIR / "mlops_runs.db"))
os.environ.setdefault("ANDROMEDA_MEMORY_DB_PATH", str(DATA_DIR / "memory.db"))
os.environ.setdefault("ANDROMEDA_SPECIALISTS_WRITABLE_PATH", str(DATA_DIR / "specialists.yaml"))
os.environ.setdefault("ANDROMEDA_SPECIALISTS_CONFIG_PATH", str(ROOT / "config" / "specialists.yaml"))
os.environ.setdefault("ANDROMEDA_HARDWARE_POLICIES_PATH", str(ROOT / "config" / "hardware_policies.yaml"))
os.environ.setdefault("ANDROMEDA_MCP_SERVERS_PATH", str(ROOT / "config" / "mcp_servers.yaml"))
# En desktop, Ollama vive en localhost (no en la red Docker "ollama")
os.environ.setdefault("ANDROMEDA_OLLAMA_BASE_URL", "http://127.0.0.1:11434")


def ollama_autostart_allowed() -> bool:
    """SEC-11: el arranque de `ollama serve` es un ajuste visible (Ajustes → Capacidades), activado de serie porque es
    un proceso local que no sale a la red. Si el usuario lo apaga, Andromeda solo espera a que él arranque Ollama."""
    try:
        from app.config import Settings
        from app.core.flags import get_flag
        return get_flag(Settings(), "andromeda_ollama_autostart")
    except Exception:                      # noqa: BLE001 — sin ajustes legibles se mantiene el comportamiento de siempre
        return True


def wake_ollama():
    """Intenta DESPERTAR Ollama si no está respondiendo (solo si `ollama_autostart_allowed()`).

    Al abrir Andromeda no debemos obligar al usuario a abrir Ollama a mano: si el
    servicio no responde en localhost:11434, lanzamos `ollama serve` en segundo
    plano (o el binario en sus rutas típicas de instalación). Es best-effort: si
    Ollama no está instalado, no pasa nada y el onboarding lo guiará.
    """
    import urllib.request
    import subprocess
    import shutil

    def _reachable() -> bool:
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open("http://127.0.0.1:11434/api/tags", timeout=2):
                return True
        except Exception:
            return False

    if _reachable():
        print("Ollama ya está corriendo.")
        return
    if not ollama_autostart_allowed():
        print("Arranque automático de Ollama desactivado en Ajustes: se espera a que lo arranques tú.")
        return

    # Buscar el ejecutable: PATH primero, luego rutas típicas por SO.
    candidates = []
    on_path = shutil.which("ollama")
    if on_path:
        candidates.append(on_path)
    if sys.platform.startswith("win"):
        local = os.environ.get("LOCALAPPDATA", "")
        candidates += [
            os.path.join(local, "Programs", "Ollama", "ollama.exe"),
            os.path.join(local, "Programs", "Ollama", "ollama app.exe"),
            r"C:\Program Files\Ollama\ollama.exe",
        ]
    elif sys.platform == "darwin":
        candidates += ["/usr/local/bin/ollama", "/opt/homebrew/bin/ollama",
                       "/Applications/Ollama.app/Contents/Resources/ollama"]
    else:
        candidates += ["/usr/local/bin/ollama", "/usr/bin/ollama"]

    exe = next((c for c in candidates if c and os.path.exists(c)), None)
    if not exe:
        print("Ollama no encontrado en el sistema — el onboarding guiará la instalación.")
        return

    try:
        flags = 0
        kwargs = {}
        if sys.platform.startswith("win"):
            # CREATE_NO_WINDOW + STARTUPINFO oculto: el método más fiable para que
            # 'ollama serve' (y sus subprocesos) no parpadeen como ventanas cmd.
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = subprocess.SW_HIDE
            kwargs["creationflags"] = flags
            kwargs["startupinfo"] = si
        else:
            kwargs["start_new_session"] = True
        try:                                      # §4.3-3: sólo cuando la lanzamos nosotros; nunca pisa lo del usuario
            sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend"))
            from app.core.inference_tuning import launch_env
            kwargs["env"] = launch_env(dict(os.environ), has_nvidia=bool(shutil.which("nvidia-smi")))
        except Exception as exc:                  # noqa: BLE001
            print(f"Sin ajustes de Ollama (se lanza con el entorno actual): {exc}")
        # Antes stdout/stderr iban a DEVNULL: si Ollama se caía (memoria, Metal, un modelo roto) no quedaba ni rastro.
        # Ahora van a DATA_DIR/ollama-serve.log (se rota a .1 al pasar de 5 MB) y el diagnóstico puede leerlo.
        log_path = DATA_DIR / "ollama-serve.log"
        try:
            if log_path.exists() and log_path.stat().st_size > 5 * 1024 * 1024:
                log_path.replace(log_path.with_suffix(".log.1"))
            salida = open(log_path, "ab")
            salida.write(f"\n===== ollama serve lanzado por Andromeda {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n".encode())
            salida.flush()
        except OSError:
            salida = subprocess.DEVNULL
        _ollama = subprocess.Popen([exe, "serve"], stdout=salida, stderr=subprocess.STDOUT if salida is not subprocess.DEVNULL
                                   else subprocess.DEVNULL, **kwargs)
        try:                                      # CORE-05: lo lanzó la app → se cierra al salir (solo ESTE proceso)
            from app.core import processes as _procs
            _procs.register(_ollama, "ollama", group=not sys.platform.startswith("win"))
        except Exception as exc:                  # noqa: BLE001
            print(f"No se pudo registrar ollama serve para cerrarlo al salir: {exc}")
        print(f"Ollama lanzado desde: {exe}")
        # Esperar a que levante (hasta ~12 s) con sondeo y espera creciente (50 ms → 1 s), no con pasos fijos de 1 s.
        # Esta función corre en un hilo de fondo (wake_ollama_async): no bloquea la carga de la interfaz.
        espera, limite = 0.05, time.monotonic() + 12
        while time.monotonic() < limite:
            time.sleep(espera)
            if _reachable():
                print("Ollama respondió tras el arranque.")
                return
            espera = min(espera * 2, 1.0)
        print("Ollama lanzado pero aún no responde (puede tardar).")
    except Exception as e:
        print(f"No se pudo lanzar Ollama automáticamente: {e}")


def wake_ollama_async() -> threading.Thread:
    """Lanza `wake_ollama()` en un hilo de fondo: la interfaz carga sin esperar (hasta 12 s) a Ollama.

    La UI ya muestra el estado de Ollama (ModelStatus / `ollama_waiting`) y lo recoge cuando responde."""
    def _run():
        try:
            wake_ollama()
        except Exception as exc:                  # noqa: BLE001 — best-effort, nunca rompe el arranque
            print(f"wake_ollama falló: {exc}")
    t = threading.Thread(target=_run, name="wake-ollama", daemon=True)
    t.start()
    return t


def _port_is_free(port: int) -> bool:
    """Libre solo si NADIE escucha en él y además se puede reservar.

    Comprobar solo bind() no basta en Windows: si otra app escucha en la
    dirección comodín (0.0.0.0 o ::), bind() a 127.0.0.1 puede tener éxito
    igualmente, y el servidor que acaba respondiendo es el otro.
    """
    for familia, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            with socket.socket(familia, socket.SOCK_STREAM) as c:
                c.settimeout(0.3)
                if c.connect_ex((host, port)) == 0:
                    return False                      # alguien responde ya
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):     # Windows: reserva exclusiva
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _reserve_port() -> socket.socket:
    """Conservar el puerto del perfil desde la selección hasta que Uvicorn lo use.

    Un bind temporal seguido de close deja que dos arranques concurrentes
    elijan el mismo origen durante la carga de las dependencias.
    """
    for port in (8771, 8772, 8773, 8774, 8775, 0):
        if port and not _port_is_free(port):
            continue
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("127.0.0.1", port))
            if not port:
                print("[WARN] Puertos fijos ocupados, la persistencia del navegador puede variar.")
            return sock
        except OSError:
            sock.close()
            if not port:
                raise
    raise RuntimeError("No se pudo reservar un puerto local")


if getattr(sys, "frozen", False):
    from app.execution import runtime_pack as _runtime_pack

    if __name__ == "__main__" and "--install-extras" in sys.argv:
        index = sys.argv.index("--install-extras") + 1
        if index >= len(sys.argv):
            raise SystemExit("falta la ruta al ZIP del complemento")
        try:
            print("Complemento instalado:", _runtime_pack.install(ROOT, DATA_DIR, Path(sys.argv[index])))
        except (OSError, ValueError) as exc:
            print(f"No se pudo instalar el complemento: {exc}")
            raise SystemExit(1) from exc
        raise SystemExit(0)

    _runtime_pack.activate(ROOT, DATA_DIR)

_backend_socket = _reserve_port()
PORT = _backend_socket.getsockname()[1]
os.environ["ANDROMEDA_PORT"] = str(PORT)
_backend_error: list[str] = []   # si el backend crashea, el traceback acaba aquí


# ── Cachés del navegador interno ──────────────────────────────────────────────
# El perfil del webview (%APPDATA%\Andromeda\webview) es el MISMO para todas las
# versiones. WebView2 guarda ahí la caché HTTP, el código compilado y los Service
# Workers del origen 127.0.0.1:8771, y los reutilizaba: el .exe nuevo, con su
# servidor nuevo, mostraba la interfaz de junio (v2.12.0-beta). Cuando cambia la
# interfaz se borran esas cachés; el localStorage (ajustes, sesión) se conserva.
_CACHES_WEBVIEW = {"Cache", "Code Cache", "Service Worker", "GPUCache", "CacheStorage",
                   "ScriptCache", "Application Cache"}


def _huella_interfaz() -> str:
    import hashlib
    try:
        return hashlib.sha256((DIST / "index.html").read_bytes()).hexdigest()[:16]
    except OSError:
        return ""


def _script_principal() -> str:
    """Nombre del script principal de ESTA interfaz (p. ej. /assets/index-Ab12.js)."""
    import re as _re
    try:
        m = _re.search(r'src="(/assets/index-[^"]+\.js)"', (DIST / "index.html").read_text(encoding="utf-8"))
        return m.group(1) if m else ""
    except OSError:
        return ""


def inspector_web_activo() -> bool:
    """W4: ANDROMEDA_DEBUG=1 abre el Inspector web (clic derecho → Inspeccionar) para ejecutar contraste-audit.js y transmute-probe.js.

    Apagado por defecto: el Inspector deja ver y modificar la interfaz, solo es para depurar en tu propio equipo.
    """
    return os.environ.get("ANDROMEDA_DEBUG", "").strip().lower() in ("1", "true", "on", "yes")


def limpiar_cache_webview(storage: str | None) -> int:
    """Borra las cachés del webview si la interfaz ha cambiado. Devuelve cuántas."""
    import shutil
    if not storage or not os.path.isdir(storage):
        return 0
    marca = os.path.join(storage, ".andromeda-interfaz")
    huella = _huella_interfaz()
    try:
        if huella and open(marca, encoding="utf-8").read().strip() == huella:
            return 0                                  # misma interfaz: nada que hacer
    except OSError:
        pass
    borradas = 0
    for raiz, dirs, _ in os.walk(storage):
        if raiz[len(storage):].count(os.sep) > 5:
            dirs[:] = []
            continue
        for d in list(dirs):
            if d in _CACHES_WEBVIEW:
                shutil.rmtree(os.path.join(raiz, d), ignore_errors=True)
                dirs.remove(d)
                borradas += 1
    try:
        with open(marca, "w", encoding="utf-8") as f:
            f.write(huella)
    except OSError:
        pass
    print(f"Cachés del webview borradas (interfaz nueva): {borradas}")
    return borradas


def script_comprobar_interfaz() -> str:
    """JS que se ejecuta tras cargar: si la página no es la de esta compilación,
    elimina Service Workers y cachés y recarga desde el servidor."""
    esperado = _script_principal()
    if not esperado:
        return ""
    return ("(async () => {"
            f"  const ok = [...document.scripts].some(s => (s.getAttribute('src') || '') === {esperado!r});"
            "  if (ok) return;"
            "  try { for (const r of await navigator.serviceWorker?.getRegistrations?.() || []) await r.unregister() } catch (e) {}"
            "  try { for (const k of await caches.keys()) await caches.delete(k) } catch (e) {}"
            "  if (!sessionStorage.getItem('andromeda_recargado')) {"
            "    sessionStorage.setItem('andromeda_recargado', '1');"
            "    location.replace('/?v=' + (new URLSearchParams(location.search).get('v') || Date.now()));"       # conserva el secreto de arranque (S-01)
            "  }"
            "})()")


def run_backend():
    try:
        import gc
        import uvicorn
        gc.disable()                      # cargar módulos no deja basura
        try:
            from app import create_app
            backend = create_app()
        finally:
            gc.enable()
        gc.freeze()                       # el arranque dura siempre: no se repasa
        # log_config=None: evita que uvicorn reconfigure logging hacia streams
        # de consola que no existen en modo ventana
        config = uvicorn.Config(backend, host="127.0.0.1", port=PORT,
                                log_level="warning", log_config=None)
        uvicorn.Server(config).run(sockets=[_backend_socket])
    except (Exception, SystemExit):
        tb = traceback.format_exc()
        _backend_error.append(tb)
        print("BACKEND CRASH:\n" + tb)
    finally:
        _backend_socket.close()


def wait_for_backend(timeout: float = 40.0) -> bool:
    import urllib.error
    import urllib.request
    deadline = time.time() + timeout
    url = f"http://127.0.0.1:{PORT}/api/health/instance"
    espera = 0.05                             # sondeo con espera creciente (50 ms → 0,3 s): detecta el backend en cuanto está
    while time.time() < deadline:
        if _backend_error:
            return False                      # crasheó: no esperar más
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                import json as _json
                ident = _json.loads(r.read().decode("utf-8") or "{}").get("instance")
                if ident == INSTANCE_ID:
                    return True
                # Responde OTRA Andromeda (p. ej. una versión antigua abierta en
                # segundo plano): no cargar su interfaz.
                _backend_error.append(
                    f"Otra copia de Andromeda está usando el puerto {PORT} "
                    f"(identificador {ident!r}). Ciérrala (Administrador de tareas → "
                    f"Andromeda) y vuelve a abrir la app.")
                print("[ERROR] " + _backend_error[-1])
                return False
        except urllib.error.HTTPError as e:
            # Antes: cualquier respuesta HTTP (incluso un error) contaba como
            # "backend listo". Una versión antigua, sin esta ruta, responde 404
            # y la ventana acababa cargando SU interfaz.
            _backend_error.append(
                f"Otra copia de Andromeda (probablemente una versión anterior) está "
                f"usando el puerto {PORT} (respondió HTTP {e.code}). Ciérrala desde el "
                f"Administrador de tareas (procesos \"Andromeda\") y vuelve a abrir la app.")
            print("[ERROR] " + _backend_error[-1])
            return False
        except Exception:
            time.sleep(espera)
            espera = min(espera * 2, 0.3)
    return False


def error_html() -> str:
    detail = (_backend_error[0] if _backend_error else "Timeout esperando al backend.")
    if _design_pref() == "1.2":
        return error_html_12(detail[-3000:])                      # BOOT-03
    detail = detail.replace("<", "&lt;").replace(">", "&gt;")[-3000:]
    return f"""
    <body style="font-family:-apple-system,Segoe UI,sans-serif;background:#0a0a0f;color:#eee;padding:28px">
      <h2 style="color:#f87171">Andromeda no pudo arrancar</h2>
      <p>Copia este log y mándalo para diagnóstico. También está guardado en:</p>
      <code style="color:#fbbf24">{LOG_PATH}</code>
      <pre style="background:#16161d;padding:14px;border-radius:10px;font-size:11px;
                  white-space:pre-wrap;margin-top:14px;color:#fca5a5">{detail}</pre>
    </body>"""


SPLASH_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8"><style>
  * { margin:0; padding:0; box-sizing:border-box; }
  body {
    background:#0a0a0f; color:#f0f0f4; height:100vh; overflow:hidden;
    font-family:-apple-system,'Segoe UI',sans-serif;
    display:flex; align-items:center; justify-content:center;
  }
  .orb { position:fixed; border-radius:50%; filter:blur(90px); opacity:0.45; }
  .o1 { width:420px; height:420px; background:#ff7a6b; top:-12%; left:-8%;
        animation:drift 13s ease-in-out infinite alternate; }
  .o2 { width:380px; height:380px; background:#7b5bd6; bottom:-15%; right:-6%;
        animation:drift 17s ease-in-out infinite alternate-reverse; }
  .o3 { width:300px; height:300px; background:#4a7dd6; top:35%; right:20%;
        animation:drift 21s ease-in-out infinite alternate; }
  @keyframes drift { from { transform:translate(0,0) scale(1); }
                     to   { transform:translate(40px,-30px) scale(1.12); } }
  .box { text-align:center; z-index:2; width:min(440px,86vw); }
  h1 {
    font-family:Georgia,'Times New Roman',serif; font-weight:600;
    font-size:46px; letter-spacing:0.04em; margin-bottom:6px;
    background:linear-gradient(100deg,#ff7a6b 0%,#b06bd6 48%,#4a7dd6 100%);
    -webkit-background-clip:text; background-clip:text; color:transparent;
    animation:fadeUp 0.9s cubic-bezier(0.22,1,0.36,1) backwards;
  }
  .sub { font-size:12px; color:#8a8a96; letter-spacing:0.3em;
         text-transform:uppercase; margin-bottom:46px;
         animation:fadeUp 0.9s 0.15s cubic-bezier(0.22,1,0.36,1) backwards; }
  .track { height:5px; border-radius:999px; background:rgba(255,255,255,0.07);
           overflow:hidden; border:1px solid rgba(255,255,255,0.08);
           animation:fadeUp 0.9s 0.3s cubic-bezier(0.22,1,0.36,1) backwards; }
  .fill { height:100%; width:4%; border-radius:999px;
          background:linear-gradient(90deg,#ff7a6b,#b06bd6,#4a7dd6);
          transition:width 0.7s cubic-bezier(0.22,1,0.36,1);
          position:relative; overflow:hidden; }
  .fill::after { content:''; position:absolute; inset:0;
    background:linear-gradient(105deg,transparent 30%,rgba(255,255,255,0.4) 50%,transparent 70%);
    animation:shim 1.5s ease-in-out infinite; }
  @keyframes shim { from { transform:translateX(-100%);} to { transform:translateX(100%);} }
  .status { margin-top:16px; font-size:12.5px; color:#a8a8b2; min-height:18px;
            animation:fadeUp 0.9s 0.4s cubic-bezier(0.22,1,0.36,1) backwards; }
  @keyframes fadeUp { from { opacity:0; transform:translateY(14px);} to { opacity:1; transform:none;} }
</style></head><body>
  <div class="pywebview-drag-region" style="position:fixed;top:0;left:0;right:48px;height:40px;z-index:9"></div>
  <div onclick="window.pywebview && window.pywebview.api.close()"
       style="position:fixed;top:8px;right:10px;width:30px;height:30px;z-index:10;display:flex;align-items:center;justify-content:center;color:#8a8a96;cursor:pointer;font-size:15px;border-radius:8px"
       onmouseover="this.style.background='rgba(255,255,255,0.08)'" onmouseout="this.style.background='none'">&#10005;</div>
  <div class="orb o1"></div><div class="orb o2"></div><div class="orb o3"></div>
  <div class="box">
    <h1>Andromeda</h1>
    <div class="sub">__SPLASH_SUB__</div>
    <div class="track"><div class="fill" id="bar"></div></div>
    <div class="status" id="st">__SPLASH_INIT__</div>
  </div>
  <script>
    function setStage(pct, txt) {
      document.getElementById('bar').style.width = pct + '%';
      document.getElementById('st').textContent = txt;
    }
  </script>
</body></html>"""


# ── Pantalla de carga del diseño 1.1 (inspirada en macOS) ─────────────────────
# Se elige según el diseño y el modo guardados por la interfaz (Ajustes →
# Apariencia), igual que el idioma: la app todavía no ha cargado.
SPLASH_HTML_11 = """<!DOCTYPE html><html><head><meta charset="utf-8"><style>
  * { margin:0; padding:0; box-sizing:border-box; }
  :root { --bg:#1e1e1e; --card:rgba(44,44,48,0.55); --border:rgba(255,255,255,0.10);
          --text:#f2f2f7; --text2:rgba(235,235,245,0.55); --track:rgba(255,255,255,0.10);
          --accent:#0a84ff; --island:rgba(40,40,46,0.72); }
  body.light { --bg:#f5f5f7; --card:rgba(255,255,255,0.72); --border:rgba(0,0,0,0.08);
               --text:#1d1d1f; --text2:rgba(29,29,31,0.5); --track:rgba(0,0,0,0.08);
               --accent:#007aff; --island:rgba(255,255,255,0.8); }
  body { background:var(--bg); color:var(--text); height:100vh; overflow:hidden;
         font-family:-apple-system,BlinkMacSystemFont,'SF Pro Text','Segoe UI Variable','Segoe UI',sans-serif;
         display:flex; align-items:center; justify-content:center; }
  .orb { position:fixed; border-radius:50%; filter:blur(110px); opacity:0.32; }
  body.light .orb { opacity:0.22; }
  .o1 { width:460px; height:460px; background:#0a84ff; top:-18%; left:-10%; animation:drift 15s ease-in-out infinite alternate; }
  .o2 { width:400px; height:400px; background:#bf5af2; bottom:-18%; right:-8%; animation:drift 19s ease-in-out infinite alternate-reverse; }
  @keyframes drift { from { transform:translate(0,0) scale(1);} to { transform:translate(36px,-26px) scale(1.1);} }
  .card { position:relative; z-index:2; width:min(360px,84vw); padding:34px 34px 30px; text-align:center;
          border-radius:26px; background:var(--card); border:1px solid var(--border);
          backdrop-filter:blur(40px) saturate(180%); -webkit-backdrop-filter:blur(40px) saturate(180%);
          box-shadow:0 30px 80px rgba(0,0,0,0.35), inset 0 1px 0 rgba(255,255,255,0.08);
          animation:pop .7s cubic-bezier(.2,.8,.2,1) backwards; }
  body.light .card { box-shadow:0 24px 60px rgba(0,0,0,0.12), inset 0 1px 0 rgba(255,255,255,0.9); }
  .logo { width:64px; height:64px; margin:0 auto 16px; border-radius:16px; object-fit:contain; }
  h1 { font-size:26px; font-weight:650; letter-spacing:-0.01em; }
  .sub { margin-top:4px; font-size:13px; color:var(--text2); }
  .track { margin-top:26px; height:4px; border-radius:999px; background:var(--track); overflow:hidden; }
  .fill { height:100%; width:4%; border-radius:999px; background:var(--accent);
          transition:width .6s cubic-bezier(.2,.8,.2,1); }
  .status { margin-top:12px; font-size:12px; color:var(--text2); min-height:16px; }
  @keyframes pop { from { opacity:0; transform:scale(.96) translateY(8px);} to { opacity:1; transform:none;} }
  .island { position:fixed; top:9px; left:12px; z-index:10; height:26px; padding:0 10px; display:flex;
            gap:8px; align-items:center; border-radius:999px; background:var(--island);
            border:1px solid var(--border); }
  .tl { width:12px; height:12px; border-radius:50%; border:0; cursor:pointer; }
  .tl-c { background:#ff5f57; } .tl-m { background:#febc2e; } .tl-x { background:#28c840; opacity:.45; cursor:default; }
  .win-close { position:fixed; top:8px; right:10px; z-index:10; width:30px; height:30px; display:flex;
               align-items:center; justify-content:center; color:var(--text2); cursor:pointer;
               font-size:15px; border-radius:8px; }
  .win-close:hover { background:rgba(255,255,255,0.08); }
  body.mac .win-close, body:not(.mac) .island { display:none; }
</style></head><body class="__SPLASH_BODY__">
  <div class="pywebview-drag-region" style="position:fixed;top:0;left:0;right:48px;height:40px;z-index:9"></div>
  <div class="island"><button class="tl tl-c" onclick="window.pywebview && window.pywebview.api.close()"></button><button class="tl tl-m" onclick="window.pywebview && window.pywebview.api.minimize()"></button><button class="tl tl-x"></button></div>
  <div class="win-close" onclick="window.pywebview && window.pywebview.api.close()">&#10005;</div>
  <div class="orb o1"></div><div class="orb o2"></div>
  <div class="card">
    __SPLASH_LOGO__
    <h1>Andromeda</h1>
    <div class="sub">__SPLASH_SUB__</div>
    <div class="track"><div class="fill" id="bar"></div></div>
    <div class="status" id="st">__SPLASH_INIT__</div>
  </div>
  <script>
    function setStage(pct, txt) {
      document.getElementById('bar').style.width = pct + '%';
      document.getElementById('st').textContent = txt;
    }
  </script>
</body></html>"""


# ── BOOT-03: pantalla de carga del diseño 1.2 (identidad astronómica sobria) ──────────────────────────────────────────
# Logo real de Andromeda y su nombre en Playfair Display (como la barra lateral), con halo; estado traducido y progreso de las etapas REALES (setStage); salida con
# fundido corto (sin retraso artificial); variantes clara/oscura y movimiento reducido. Sin recursos externos.
SPLASH_HTML_12 = """<!DOCTYPE html><html lang="__SPLASH_LANG__"><head><meta charset="utf-8"><style>
  /* UI2 16-dic: la entrada de la app con la imagen nueva. Mismo degradado OKLCH que el fondo de la app (pizarra → ciruela →
     cobre, con grano), así el paso a la interfaz es un fundido sin costura. Rejilla de puntos que se revela desde el logo,
     el logo pasa de desenfocado a nítido, el nombre entra letra a letra y el progreso es una línea con un cometa.
     Solo transform/opacity/filter cortos; con «reducir movimiento», fundidos simples. Sin recursos externos. */
  * { margin:0; padding:0; box-sizing:border-box; }
  :root { --bg:#211c2b; --text:#f6f1ea; --text2:rgba(246,241,234,.62); --track:rgba(255,255,255,.10);
          --a1:#e0895b; --a2:#9a6fb8; --a3:#5f86b8; --halo:rgba(224,137,91,.20);
          --grad:linear-gradient(180deg,#1c2a3c 0%,#221f33 30%,#2a2032 52%,#3d2a2c 76%,#5a3423 100%); }
  @supports (background: linear-gradient(in oklch, red, blue)) {
    :root { --grad:linear-gradient(180deg in oklch, oklch(.30 .058 250) 0%, oklch(.262 .052 284) 25%, oklch(.285 .06 318) 50%,
                                   oklch(.33 .082 3) 75%, oklch(.415 .108 48) 100%); }
  }
  body.light { --bg:#f1ece9; --text:#1a1720; --text2:rgba(26,23,32,.58); --track:rgba(0,0,0,.08); --halo:rgba(224,137,91,.16);
               --grad:linear-gradient(180deg,#eef0f6,#ece9f1 50%,#f3e6dc); }
  html, body { height:100%; }
  body { background:var(--bg); color:var(--text); overflow:hidden; display:flex; align-items:center; justify-content:center;
         font-family:-apple-system,BlinkMacSystemFont,'SF Pro Text','Segoe UI Variable','Segoe UI',sans-serif; }
  .field { position:fixed; inset:0; background:var(--grad); animation:dawn 1.1s cubic-bezier(.16,1,.3,1) both; }
  .field::after { content:''; position:absolute; inset:0; opacity:.16; mix-blend-mode:overlay;
    background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='160'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.9' numOctaves='2' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)'/%3E%3C/svg%3E"); }
  /* Rejilla de puntos cuadrados: se revela en un círculo que crece desde el logo */
  .grid { position:fixed; inset:0; pointer-events:none; opacity:.5;
          background:radial-gradient(circle, rgba(255,255,255,.16) 1px, transparent 1.6px) 0 0 / 18px 18px;
          -webkit-mask:radial-gradient(circle at 50% 42%, #000 0, transparent var(--r,0px)); mask:radial-gradient(circle at 50% 42%, #000 0, transparent var(--r,0px));
          animation:reveal 2.4s cubic-bezier(.16,1,.3,1) .15s both; }
  body.light .grid { background-image:radial-gradient(circle, rgba(0,0,0,.10) 1px, transparent 1.6px); }
  @property --r { syntax:'<length>'; inherits:false; initial-value:0px; }
  .halo { position:fixed; left:50%; top:42%; width:560px; height:560px; transform:translate(-50%,-50%); border-radius:50%;
          background:radial-gradient(closest-side,var(--halo),transparent 70%); pointer-events:none; animation:halo 4s ease-in-out infinite alternate; }
  .box { position:relative; z-index:2; text-align:center; width:min(360px,84vw); transition:opacity .32s ease, transform .42s cubic-bezier(.16,1,.3,1), filter .32s ease; }
  body.out .box { opacity:0; transform:translateY(-10px) scale(.98); filter:blur(6px); }
  body.out .grid, body.out .halo { opacity:0; transition:opacity .3s ease; }
  /*__FONTS__*/
  /* El logo real (proporción 249×186) y el nombre en Playfair Display 600, como en la barra lateral */
  .mark { height:74px; width:auto; margin:0 auto 16px; display:block; animation:focus 1s cubic-bezier(.16,1,.3,1) .1s both; }
  h1 { font-family:'Playfair Display',Georgia,serif; font-size:30px; font-weight:600; letter-spacing:.01em; }
  h1 span { display:inline-block; animation:letter .7s cubic-bezier(.16,1,.3,1) both; }
  .sub { margin-top:6px; font-size:12px; color:var(--text2); letter-spacing:.14em; text-transform:uppercase;
         font-family:ui-monospace,'SF Mono',Menlo,Consolas,monospace; animation:fade .8s ease .75s both; }
  .track { position:relative; margin:28px auto 0; width:220px; height:2px; border-radius:999px; background:var(--track); overflow:visible;
           animation:fade .6s ease .9s both; }
  .fill { position:relative; height:100%; width:4%; border-radius:999px; background:linear-gradient(90deg,var(--a3),var(--a2),var(--a1));
          transition:width .6s cubic-bezier(.16,1,.3,1); }
  .fill::after { content:''; position:absolute; right:-3px; top:50%; width:8px; height:8px; margin-top:-4px; border-radius:50%;
                 background:#fff4ea; box-shadow:0 0 10px 3px rgba(224,137,91,.65); }
  .status { margin-top:12px; font-size:12px; color:var(--text2); min-height:16px; animation:fade .6s ease 1s both; }
  .close { position:fixed; top:8px; right:10px; z-index:10; width:30px; height:30px; border:0; background:none; color:var(--text2);
           cursor:pointer; font-size:15px; border-radius:8px; }
  .close:hover, .close:focus-visible { background:rgba(127,127,127,.14); }
  @keyframes dawn { from { opacity:0; transform:scale(1.04); } to { opacity:1; transform:none; } }
  @keyframes reveal { to { --r:900px; } }
  @keyframes halo { from { opacity:.7; transform:translate(-50%,-50%) scale(.96); } to { opacity:1; transform:translate(-50%,-50%) scale(1.04); } }
  @keyframes focus { from { opacity:0; transform:scale(.88); filter:blur(14px); } to { opacity:1; transform:none; filter:none; } }
  @keyframes letter { from { opacity:0; transform:translateY(10px); filter:blur(6px); } to { opacity:1; transform:none; filter:none; } }
  @keyframes fade { from { opacity:0; } to { opacity:1; } }
  @media (prefers-reduced-motion: reduce) {
    .field, .grid, .halo, .mark, h1 span, .sub, .track, .status { animation:none; }
    .grid { -webkit-mask:none; mask:none; opacity:.3; } .fill { transition:none; } .box { transition:opacity .2s; }
    body.out .box { transform:none; filter:none; }
  }
</style></head><body class="__SPLASH_BODY__">
  <div class="pywebview-drag-region" style="position:fixed;top:0;left:0;right:48px;height:40px;z-index:9"></div>
  <button class="close" aria-label="__SPLASH_CLOSE__" onclick="window.pywebview && window.pywebview.api.close()">&#10005;</button>
  <div class="field" aria-hidden="true"></div>
  <div class="grid" aria-hidden="true"></div>
  <div class="halo" aria-hidden="true"></div>
  <main class="box">
    <img class="mark" alt="" src="__SPLASH_LOGO__">
    <h1 aria-label="Andromeda">Andromeda</h1>
    <div class="sub">__SPLASH_SUB__</div>
    <div class="track" role="progressbar" aria-label="__SPLASH_PROGRESS__" aria-valuemin="0" aria-valuemax="100" aria-valuenow="4" id="tr">
      <div class="fill" id="bar"></div></div>
    <div class="status" id="st" role="status" aria-live="polite">__SPLASH_INIT__</div>
  </main>
  <script>
    (function () {   // el nombre entra letra a letra (escalonado de 45 ms)
      var h = document.querySelector('h1'), t = h.textContent; h.textContent = '';
      for (var i = 0; i < t.length; i++) { var s = document.createElement('span'); s.textContent = t[i]; s.setAttribute('aria-hidden', 'true');
        s.style.animationDelay = (0.38 + i * 0.045) + 's'; h.appendChild(s); }
    })();
    function setStage(pct, txt) {
      document.getElementById('bar').style.width = pct + '%';
      document.getElementById('tr').setAttribute('aria-valuenow', String(pct));
      document.getElementById('st').textContent = txt;
    }
    function splashExit() { document.body.classList.add('out'); }
  </script>
</body></html>"""


def error_html_12(detail: str) -> str:
    """BOOT-03: error de arranque con el estilo de 1.2, accesible (role=alert) y con diagnóstico copiable."""
    import html as _h
    tema = "light" if _ui_pref("andromeda_theme", "dark") == "light" else ""
    return (SPLASH_HTML_12.split("<main")[0].replace("__SPLASH_BODY__", tema).replace("__SPLASH_LANG__", _LANG)
            .replace("__SPLASH_CLOSE__", _h.escape(_tr("close")))
            + f"""<main class="box" role="alert" aria-labelledby="et" style="width:min(560px,90vw)">
    <h1 id="et">{_h.escape(_tr("err_title"))}</h1>
    <div class="sub" style="margin-top:8px">{_h.escape(_tr("err_hint"))}</div>
    <code style="display:block;margin-top:14px;font-size:12px;color:var(--text2);word-break:break-all">{_h.escape(str(LOG_PATH))}</code>
    <pre id="dg" tabindex="0" style="text-align:left;margin-top:14px;max-height:46vh;overflow:auto;padding:12px;border-radius:10px;background:var(--track);font-size:11px;white-space:pre-wrap">{_h.escape(detail)}</pre>
    <button class="close" style="position:static;width:auto;padding:6px 14px;margin-top:12px;border:1px solid var(--track)"
      onclick="navigator.clipboard && navigator.clipboard.writeText(document.getElementById('dg').textContent)">{_h.escape(_tr("err_copy"))}</button>
  </main></body></html>""")


_SPLASH_ELEGIDO: list[str] = []


def _design_pref() -> str:
    return "1.2"


def _ui_pref(clave: str, defecto: str) -> str:
    """Un ajuste guardado por la interfaz (ui_state.json), antes de que cargue."""
    try:
        import json as _json
        st = DATA_DIR / "ui_state.json"
        if st.exists():
            v = _json.loads(st.read_text(encoding="utf-8")).get(clave)
            if isinstance(v, str) and v:
                return v
    except Exception:
        pass
    return defecto


def build_splash_html() -> str:
    """Pantalla de carga 1.2 en el modo de color elegido."""
    tema = _ui_pref("andromeda_theme", "dark")
    return (SPLASH_HTML_12.replace("__SPLASH_BODY__", "light" if tema == "light" else "")
            .replace("__SPLASH_LANG__", _LANG).replace("__SPLASH_CLOSE__", _tr("close"))
            .replace("__SPLASH_PROGRESS__", _tr("progress"))
            .replace("__SPLASH_LOGO__", _logo_data_uri()).replace("/*__FONTS__*/", _brand_font_css())
            .replace("__SPLASH_SUB__", _tr("sub")).replace("__SPLASH_INIT__", _tr("init")))


class WindowApi:
    """API expuesta al frontend (window.pywebview.api) para la barra de título.

    El estado de maximización se rastrea explícitamente. En pywebview, maximize()
    y restore() existen en todas las plataformas modernas, pero el usuario puede
    desincronizar el estado con gestos nativos; por eso guardamos geometría previa
    y la restauramos a mano si la API nativa no responde."""
    def __init__(self):
        self._win = None
        self._maximized = False
        self._prev_geom = None     # (x, y, w, h) antes de maximizar

    def minimize(self):
        try:
            if self._win:
                self._win.minimize()
        except Exception:
            pass

    def _nswindow(self):
        """Devuelve el NSWindow real de Cocoa por debajo de pywebview, o None.
        Lo usamos para maximizar contra el MONITOR donde está la ventana ahora
        mismo (pywebview cachea la pantalla inicial y deja huecos al mover la
        ventana a otro monitor de distinta resolución)."""
        try:
            from webview.platforms.cocoa import BrowserView
            inst = BrowserView.instances.get(self._win.uid)
            return inst.window if inst else None
        except Exception:
            return None

    def display_pacing(self):
        """Datos del monitor que contiene la ventana. No cambia la política de energía."""
        if sys.platform != "darwin":
            return {}
        try:
            from AppKit import NSProcessInfo
            from PyObjCTools import AppHelper
            result = {"lowPower": bool(NSProcessInfo.processInfo().isLowPowerModeEnabled())}
            done = threading.Event()

            def read_screen():
                try:
                    win = self._nswindow()
                    if win and win.screen():
                        result["maximumHz"] = int(win.screen().maximumFramesPerSecond())
                finally:
                    done.set()

            AppHelper.callAfter(read_screen)
            done.wait(0.5)
            return result
        except Exception:
            return {}

    def _unthrottle_webkit(self):
        """Fluidez real: WebKit baja requestAnimationFrame a 30 fps cuando cree que la página no se ve (ventana sin marco,
        en otro escritorio o tapada a medias) y, por defecto, se queda cerca de 60 aunque la pantalla vaya a 120 Hz. Se
        desactivan esas dos preferencias (privadas, solo si existen: si una versión de WebKit no las tiene, no pasa nada).
        El modo Ahorro de energía de macOS sigue limitando a 30 fps: eso no se puede (ni se debe) saltar desde la app."""
        if sys.platform != "darwin":
            return []
        try:
            from webview.platforms.cocoa import BrowserView
            inst = BrowserView.instances.get(self._win.uid)
            wv = getattr(inst, "webview", None) if inst else None
            prefs = wv.configuration().preferences() if wv is not None else None
        except Exception:                                          # noqa: BLE001
            return []
        hechos = []

        def _aplicar():                                            # Cocoa: siempre en el hilo principal
            for selector, valor in (("_setPageVisibilityBasedProcessSuppressionEnabled:", False),
                                    ("_setHiddenPageDOMTimerThrottlingEnabled:", False),
                                    ("_setPreferPageRenderingUpdatesNear60FPSEnabled:", False)):
                try:
                    if prefs is not None and prefs.respondsToSelector_(selector):
                        getattr(prefs, selector.replace(":", "_"))(valor)
                        hechos.append(selector)
                except Exception:                                  # noqa: BLE001
                    pass
            print(f"[ventana] fluidez WebKit: {', '.join(hechos) or 'sin preferencias disponibles'}")
        try:
            from PyObjCTools import AppHelper
            AppHelper.callAfter(_aplicar)
        except Exception:                                          # noqa: BLE001
            _aplicar()
        return hechos

    def _enable_native_fullscreen(self):
        """Permite que una ventana frameless entre en fullscreen real de macOS
        (espacio propio). Sin esto, una ventana sin marco no responde a
        toggleFullScreen_ ni al botón verde."""
        nswin = self._nswindow()
        if nswin is None:
            return False
        try:
            import AppKit
            from PyObjCTools import AppHelper
            def _setup():
                # Comportamiento: participa en fullscreen primario + permite el botón verde
                behavior = (AppKit.NSWindowCollectionBehaviorFullScreenPrimary
                            | AppKit.NSWindowCollectionBehaviorManaged)
                nswin.setCollectionBehavior_(behavior)
                # La ventana debe poder redimensionarse para entrar en fullscreen
                style = nswin.styleMask() | AppKit.NSWindowStyleMaskResizable
                nswin.setStyleMask_(style)
            AppHelper.callAfter(_setup)
            return True
        except Exception:
            return False

    def _do_maximize(self):
        # Guarda geometría actual para poder restaurar con precisión
        try:
            self._prev_geom = (self._win.x, self._win.y, self._win.width, self._win.height)
        except Exception:
            self._prev_geom = None

        # ── macOS: FULLSCREEN REAL (espacio propio, como el botón verde). ──
        nswin = self._nswindow()
        if nswin is not None:
            try:
                import AppKit
                from PyObjCTools import AppHelper
                def _fs():
                    # Asegura el collectionBehavior antes de alternar
                    behavior = (AppKit.NSWindowCollectionBehaviorFullScreenPrimary
                                | AppKit.NSWindowCollectionBehaviorManaged)
                    nswin.setCollectionBehavior_(behavior)
                    style = nswin.styleMask() | AppKit.NSWindowStyleMaskResizable
                    nswin.setStyleMask_(style)
                    # Solo entrar si no estamos ya en fullscreen
                    is_fs = (nswin.styleMask() & AppKit.NSWindowStyleMaskFullScreen) != 0
                    if not is_fs:
                        nswin.toggleFullScreen_(None)
                AppHelper.callAfter(_fs)
                self._maximized = True
                return
            except Exception:
                pass

        # ── Otras plataformas (Windows .exe usa WindowState nativo): API estándar ──
        try:
            self._win.maximize()
            self._maximized = True
        except Exception:
            pass

    def _do_restore(self):
        # ── macOS: salir de fullscreen real ──
        nswin = self._nswindow()
        if nswin is not None:
            try:
                import AppKit
                from PyObjCTools import AppHelper
                def _exit_fs():
                    is_fs = (nswin.styleMask() & AppKit.NSWindowStyleMaskFullScreen) != 0
                    if is_fs:
                        nswin.toggleFullScreen_(None)
                AppHelper.callAfter(_exit_fs)
                self._maximized = False
                return
            except Exception:
                pass

        # Otras plataformas
        try:
            self._win.restore()
        except Exception:
            pass
        if self._prev_geom:
            try:
                x, y, w, h = self._prev_geom
                self._win.resize(w, h)
                self._win.move(x, y)
            except Exception:
                pass
        self._maximized = False

    def toggle_maximize(self):
        if not self._win:
            return
        if self._maximized:
            self._do_restore()
        else:
            self._do_maximize()

    def is_maximized(self):
        return self._maximized

    def native_controls(self):
        """UX-003: ¿la ventana muestra los semáforos NATIVOS de macOS? La interfaz lo pregunta y, si es así, no pinta su
        isla de botones (evita controles duplicados); solo reserva el hueco y la zona de arrastre."""
        return bool(getattr(self, "_native_controls", False))

    def _notify_native_controls(self, activos):
        """Avisa a la interfaz en cuanto se sabe si hay semáforos nativos (antes solo preguntaba a los 0,6 y 1,5 s y, si la
        ventana tardaba en mostrarse, se quedaba sin botones o con los dos juegos)."""
        # _setup corre en AppKit. evaluate_js espera al puente de WebKit, cuya
        # inicialización necesita ese mismo hilo. TitleBar también consulta el
        # estado al montarse, por lo que un aviso previo a la carga es innecesario.
        win = self._win
        if not win or not win.events.loaded.is_set():
            return

        def notify():
            try:
                win.evaluate_js(f"window.dispatchEvent(new CustomEvent('andromeda-native-controls', {{detail: {str(bool(activos)).lower()}}}))")
            except Exception:
                pass
        threading.Thread(target=notify, name="native-controls", daemon=True).start()

    def _enable_native_controls(self):
        """UX-003: en macOS convierte la ventana sin marco en una con barra de título TRANSPARENTE: semáforos nativos
        (cerrar, minimizar, zoom/pantalla completa, atenuados al perder el foco) sobre el contenido a pantalla completa.
        ANDROMEDA_NATIVE_TRAFFIC=0 lo desactiva (vuelve la isla propia). Si algo falla, la isla sigue: no se pierde el control."""
        if sys.platform != "darwin" or os.environ.get("ANDROMEDA_NATIVE_TRAFFIC", "1") == "0":
            return False
        nswin = self._nswindow()
        if nswin is None:
            return False
        try:
            import AppKit
            from PyObjCTools import AppHelper

            def _setup():
                try:
                    mask = (nswin.styleMask() | AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable
                            | AppKit.NSWindowStyleMaskMiniaturizable | AppKit.NSWindowStyleMaskResizable
                            | AppKit.NSWindowStyleMaskFullSizeContentView)
                    nswin.setStyleMask_(mask)
                    nswin.setTitlebarAppearsTransparent_(True)
                    nswin.setTitleVisibility_(AppKit.NSWindowTitleHidden)
                    nswin.setMovableByWindowBackground_(False)       # se arrastra por la barra (zona .pywebview-drag-region)
                    # pywebview OCULTA los semáforos en las ventanas frameless (setHidden_(True)): cambiar la máscara no
                    # basta, hay que volver a mostrarlos. Si alguno no existe, se vuelve a la isla propia.
                    botones = [nswin.standardWindowButton_(b) for b in (AppKit.NSWindowCloseButton,
                               AppKit.NSWindowMiniaturizeButton, AppKit.NSWindowZoomButton)]
                    if not all(botones):
                        raise RuntimeError("la ventana no tiene botones estándar")
                    for b in botones:
                        b.setHidden_(False)
                        b.setEnabled_(True)
                    self._native_controls = True
                    self._notify_native_controls(True)
                except Exception as exc:                         # noqa: BLE001
                    print(f"[ventana] semáforos nativos no disponibles: {exc}")
                    self._native_controls = False
                    self._notify_native_controls(False)
            AppHelper.callAfter(_setup)
            return True
        except Exception as exc:                                 # noqa: BLE001
            print(f"[ventana] semáforos nativos no disponibles: {exc}")
            return False

    def pick_folder(self):
        """Selector de carpeta NATIVO (modo Code). Devuelve la ruta elegida o None si se cancela / no hay ventana."""
        try:
            if not self._win:
                return None
            import webview
            tipo = getattr(getattr(webview, "FileDialog", None), "FOLDER", None) or getattr(webview, "FOLDER_DIALOG", None)
            if tipo is None:
                return None
            res = self._win.create_file_dialog(tipo)
            return str(res[0]) if res else None
        except Exception:
            return None

    def open_dock(self, tab="terminal", term=""):
        """PANE-01: abre un panel (terminal, navegador, archivos) en una ventana nativa propia. Mismo origen y mismo
        token que la ventana principal (los lee del index que sirve el backend); nunca abre otra dirección."""
        try:
            url = dock_window_url(PORT, tab, term)
            if not url:
                return False
            import webview
            webview.create_window("Andromeda", url=url, width=980, height=640, min_size=(520, 320), background_color="#0a0a0f")
            return True
        except Exception:
            return False

    def close(self):
        """PMN-020: cierra preguntando si hay trabajo vivo. La consulta (con el token de sesión) y el aviso los hace la propia interfaz
        (`window.__andromedaClose`, registrada por App.jsx); aquí solo se le pide. Sin interfaz cargada (splash, error) se cierra como siempre.
        Sin verificar en macOS/Windows reales."""
        try:
            if self._win:
                atendido = self._win.evaluate_js("typeof window.__andromedaClose === 'function' ? (window.__andromedaClose(), true) : false")
                if atendido is True:
                    return False
        except Exception as exc:                                 # noqa: BLE001 — sin interfaz: comportamiento de siempre
            print(f"[cierre] sin aviso de trabajo vivo: {exc}")
        return self._hard_close()

    def close_now(self):
        """La interfaz ya resolvió la elección (y, si hacía falta, avisó al backend): salir."""
        return self._hard_close()

    def _hard_close(self):
        # destroy() y, si el loop de Cocoa/Win no muere (pasa en macOS),
        # salida dura garantizada medio segundo después.
        try:
            if self._win:
                self._win.destroy()
        except Exception:
            pass
        threading.Timer(0.5, lambda: os._exit(0)).start()
        return True

    def invoke_command(self, command_id, args=None):
        """PMN-019: ÚNICA vía de órdenes por nombre desde la web/menú. Solo `command_id` de una lista cerrada + argumentos
        tipados (app/desktop/bridge.py), desde una ventana de confianza (origen = nuestro servidor). Nada de Python/JS libre.
        Devuelve True si se atendió. Sin verificar en macOS/Windows reales."""
        try:
            from app.desktop import bridge
            url = self._win.get_current_url() if self._win and hasattr(self._win, "get_current_url") else None
            inv = bridge.validate_invocation(command_id, args, window_kind="main", current_url=url, port=PORT)
            if isinstance(inv, bridge.Rejection):
                print(f"[puente] comando rechazado: {inv.reason}")
                return False
            if inv.kind == "native":
                {"window.minimize": self.minimize, "window.close": self.close, "app.quit": self.close}[inv.command_id]()
                return True
            if self._win:                                       # «web»: lo ejecuta el registro de comandos del frontend
                self._win.evaluate_js("window.dispatchEvent(new CustomEvent('andromeda-command', {detail: %s}))" % json.dumps(inv.command_id))
                return True
        except Exception as exc:                                 # noqa: BLE001
            print(f"[puente] invoke_command falló: {exc}")
        return False

    def _menu_dispatch(self, command_id):
        """El menú nativo pasa por la MISMA validación que el puente (ventana principal y URL propia)."""
        self.invoke_command(command_id)


def native_menu(api):
    """PMN-019: menú nativo OPT-IN (ANDROMEDA_NATIVE_MENU=1) mientras no esté probado en macOS/Windows reales.
    Devuelve [] si pywebview 6.2.1 no ofrece Menu/MenuAction/MenuSeparator."""
    if os.environ.get("ANDROMEDA_NATIVE_MENU", "").strip().lower() not in ("1", "true", "on", "yes"):
        return []
    try:
        from webview import menu as _wm
        from app.desktop import bridge
        return bridge.to_pywebview_menu(bridge.menu_spec(sys.platform), api._menu_dispatch,
                                      bridge.label_resolver(_LANG, [ROOT / "frontend" / "src" / "i18n"]), _wm)
    except Exception as exc:                                     # noqa: BLE001
        print(f"[menú] no disponible: {exc}")
        return []


_DOCK_TABS = ("terminal", "browser", "files")


def dock_window_url(port, tab, term=""):
    """URL de la ventana externa de un panel: SIEMPRE el backend local; pestaña y terminal validadas (None si algo no cuadra)."""
    import re
    if tab not in _DOCK_TABS or not isinstance(port, int) or not 0 < port < 65536:
        return None
    q = f"dock={tab}"
    if term:
        if not re.fullmatch(r"[0-9a-f]{12}", str(term)):
            return None
        q += f"&term={term}"
    return f"http://127.0.0.1:{port}/?{q}"


def ventana_inicial(ancho_pantalla: int | None, alto_pantalla: int | None) -> tuple[int, int]:
    """Tamaño inicial de la ventana según la pantalla (en píxeles lógicos): ~78 % × 82 %, entre 1380×860
    y 2400×1500, sin pasarse de la pantalla. Sin datos de pantalla, el tamaño de siempre."""
    base_w, base_h = 1380, 860
    if not ancho_pantalla or not alto_pantalla or ancho_pantalla < 640 or alto_pantalla < 480:
        return base_w, base_h
    w = max(base_w, min(2400, int(ancho_pantalla * 0.78)))
    h = max(base_h, min(1500, int(alto_pantalla * 0.82)))
    return min(w, max(980, ancho_pantalla - 80)), min(h, max(640, alto_pantalla - 100))


def _power_monitor(stop: "threading.Event", period: float = 5.0) -> None:
    """PMN-025: pywebview no da eventos de energía. Se lee la fuente (psutil/sysfs, si existe) y se INFIERE la suspensión por el salto
    entre reloj de pared y monotónico (indicio, no certeza). Solo puede pausar trabajo de fondo; nada concede. Sin verificar en SO reales."""
    try:
        from app.core import power_policy as pp
    except Exception as exc:                                     # noqa: BLE001
        print(f"[energía] sin política: {exc}")
        return
    wall, mono = time.time(), time.monotonic()
    while not stop.wait(period):
        w, m = time.time(), time.monotonic()
        try:
            if pp.wall_gap_suspend(wall, w, mono, m, threshold_s=max(30.0, period * 3)):
                pp.POLICY.handle_event("suspend")
                pp.POLICY.handle_event("resume")                 # ya estamos despiertos: abre la ventana de asentamiento
            pp.refresh(pp.POLICY)
        except Exception as exc:                                 # noqa: BLE001
            print(f"[energía] {exc}")
        wall, mono = w, m


def _bounds_file() -> Path:
    return Path(DATA_DIR) / "window_bounds.json"


def _saved_bounds():
    try:
        return json.loads(_bounds_file().read_text(encoding="utf-8"))
    except Exception:                                            # noqa: BLE001
        return None


def _areas_pantallas(webview):
    out = []
    for sc in getattr(webview, "screens", None) or []:
        try:
            out.append({"x": int(getattr(sc, "x", 0)), "y": int(getattr(sc, "y", 0)), "width": int(sc.width), "height": int(sc.height)})
        except Exception:                                        # noqa: BLE001
            continue
    return out


def _dpi_por_monitor() -> None:
    """Windows: declarar la app consciente del DPI por monitor (si no, el sistema la estira y se ve borrosa en 2K/4K)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)        # PER_MONITOR_DPI_AWARE
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def main():
    boot_start = time.monotonic()

    def timing(stage_name):
        print(f"[inicio] {stage_name}: {(time.monotonic() - boot_start) * 1000:.0f} ms")

    _dpi_por_monitor()
    import webview

    os.environ.setdefault("ANDROMEDA_BOOT_SECRET", INSTANCE_ID)   # S-01: el index solo da el token a la ventana (?v=…) o a quien ya tiene la cookie
    _show_welcome = welcome_decision().get("show")   # antes del servidor (escribe archivos)
    t = threading.Thread(target=run_backend, daemon=True)
    t.start()

    # Ventana única: primero splash, luego navega a la app
    api = WindowApi()
    try:
        pantalla = webview.screens[0]
        ini_w, ini_h = ventana_inicial(getattr(pantalla, "width", None), getattr(pantalla, "height", None))
    except Exception:
        ini_w, ini_h = ventana_inicial(None, None)
    ini_xy = {}
    try:                                                         # PMN-027: restaurar la ventana solo si cabe en alguna pantalla actual
        from app.core.window_bounds import restore_bounds
        _sb = _saved_bounds()
        _rb = restore_bounds(_sb, _areas_pantallas(webview)) if _sb else None   # sin guardado: tamaño inicial de siempre
        if _rb:
            ini_w, ini_h = int(_rb["width"]), int(_rb["height"])
            ini_xy = {"x": int(_rb["x"]), "y": int(_rb["y"])}
    except Exception as exc:                                     # noqa: BLE001
        print(f"[ventana] no se restauró la posición: {exc}")
    _welcome = build_welcome_html() if _show_welcome else None
    _splash = _welcome or build_splash_html()
    if not _welcome:
        _SPLASH_ELEGIDO.append("SPLASH_12")
    else:
        _SPLASH_ELEGIDO.append("WELCOME")
        _first_run_call("mark_started")
    window = webview.create_window(
        "Andromeda",
        html=_splash,
        width=ini_w, height=ini_h, **ini_xy,
        min_size=(980, 640),
        background_color="#0a0a0f",
        transparent=sys.platform == "darwin",
        # Ronda 3 UI (16-dic): con la bienvenida, sin vibrancy: la ventana empieza totalmente vacía y se ve el escritorio
        # nítido detrás; la escena se oscurece después. (El splash normal sigue con vibrancy.)
        vibrancy=sys.platform == "darwin" and not _welcome,
        frameless=True,
        easy_drag=False,
        js_api=api,
    )
    api._win = window

    def stage(pct, txt):
        try:
            window.evaluate_js(f"window.setStage && setStage({pct}, {txt!r})")
        except Exception:
            pass

    def _safe_eval(win, js):
        try:
            win.evaluate_js(js)
        except Exception:
            pass

    _splash_shown = threading.Event()

    def boot_monitor():
        _splash_shown.wait(0.6)               # dejar que el splash pinte: sale en cuanto la ventana se muestra (tope 0,6 s)
        if window.events.loaded.is_set():
            stage(18, _tr("backend"))
        ok = wait_for_backend()
        timing("comprobación del servidor")
        print(f"Backend listo: {ok} (puerto {PORT})")
        if not ok:
            try:
                window.load_html(error_html())
            except Exception:
                pass
            return
        if "WELCOME" in _SPLASH_ELEGIDO:                           # BOOT-01: la escena decide cuándo entrar
            wake_ollama_async()                                    # en segundo plano: no retrasa la escena de bienvenida
            _safe_eval(window, "window.welcomeBackendReady && welcomeBackendReady()")
            m = _first_run_module()
            res = m.wait_scene(window.evaluate_js, WELCOME_MAX_S) if m else ""
            print(f"[inicio] bienvenida: {res or 'sin terminar'}")
            if res != "unseen":
                _first_run_call("mark_seen", skipped=(res != "done"))
            _load_app()
            return
        stage(62, _tr("check_ol"))
        # Despertar Ollama en SEGUNDO PLANO: la UI no espera; su estado lo muestra la interfaz.
        wake_ollama_async()
        stage(100, _tr("ready"))
        if "SPLASH_12" in _SPLASH_ELEGIDO:                         # BOOT-03: fundido de 0,18 s, sin espera artificial
            _safe_eval(window, "window.splashExit && splashExit()")
        _load_app()

    def _load_app():
        # ?v=<arranque>: URL distinta en cada arranque. Un index.html antiguo que
        # WebView2 tuviera ya en caché no se puede reutilizar para esta dirección.
        print(f"Cargando interfaz: {DIST} (script {_script_principal() or '¿?'})")
        window.load_url(f"http://127.0.0.1:{PORT}/?v={INSTANCE_ID}")
        # Marca para que el frontend sepa que corre dentro del binario de
        # escritorio (pywebview) y use el modo de chat sin streaming, que es
        # el que funciona en WKWebView. Reintentamos por si la página tarda.
        for _delay in (0.8, 1.6, 2.5):
            threading.Timer(_delay, lambda: _safe_eval(window,
                "window.__ANDROMEDA_DESKTOP__ = true")).start()
        # Red de seguridad: si aun así la página cargada no es la de esta
        # compilación (Service Worker de una versión antigua), limpiar y recargar.
        _js_check = script_comprobar_interfaz()
        if _js_check:
            for _delay in (1.2, 3.0):
                threading.Timer(_delay, lambda: _safe_eval(window, _js_check)).start()

    threading.Thread(target=boot_monitor, daemon=True).start()

    # En cuanto la ventana se muestra, habilitamos el fullscreen real de macOS
    # (necesario en ventanas frameless; sin esto el botón verde / toggle no entra).
    def _on_shown():
        timing("ventana visible")
        _splash_shown.set()
        try:
            api._enable_native_fullscreen()
            api._enable_native_controls()            # UX-003: semáforos nativos en macOS (con respaldo a la isla propia)
            api._unthrottle_webkit()                 # 30 fps → frecuencia real de la pantalla
        except Exception:
            pass
    try:
        window.events.shown += _on_shown
    except Exception:
        pass

    def _on_loaded(*_a):
        """16-dic: si la ventana acabó mostrando un archivo, botón para volver (la ventana no tiene barra ni Atrás)."""
        timing("documento cargado")
        from app.desktop.back_bar import script_barra_volver
        _safe_eval(window, script_barra_volver())
    try:
        window.events.loaded += _on_loaded
    except Exception:
        pass

    def _guardar_ventana(*_a):
        """PMN-027: recordar tamaño/posición al cerrar (se valida al restaurar)."""
        try:
            _bounds_file().write_text(json.dumps({"x": int(window.x), "y": int(window.y), "width": int(window.width),
                                                  "height": int(window.height)}), encoding="utf-8")
        except Exception:                                        # noqa: BLE001
            pass
    try:
        window.events.closing += _guardar_ventana
    except Exception:
        pass
    _stop_energia = threading.Event()
    threading.Thread(target=_power_monitor, args=(_stop_energia,), daemon=True).start()

    # CRÍTICO: por defecto pywebview arranca en modo privado y BORRA el
    # localStorage/cookies al cerrar — eso hacía que se perdieran la sesión,
    # la configuración de diseño y las conversaciones. Con private_mode=False
    # y un storage_path persistente, el webview guarda todo entre aperturas.
    import os as _os
    _storage = _os.path.join(str(DATA_DIR), "webview")      # CORE-01: la misma carpeta de datos que todo lo demás
    try:
        _os.makedirs(_storage, exist_ok=True)
    except Exception:
        _storage = None

    limpiar_cache_webview(_storage)
    webview.start(private_mode=False, storage_path=_storage, debug=inspector_web_activo(), menu=native_menu(api))


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()   # obligatorio en .exe de Windows
    if "--doc-worker" in sys.argv:     # lector de documentos aislado (core/doc_reader.py): no abre la ventana
        from app.core.doc_reader import worker_main
        raise SystemExit(worker_main(sys.argv[sys.argv.index("--doc-worker") + 1:]))
    try:
        main()
    except Exception:
        print("FATAL:\n" + traceback.format_exc())
        raise
