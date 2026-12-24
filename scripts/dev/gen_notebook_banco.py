"""Genera notebooks/andromeda-banco-pruebas.ipynb: python scripts/dev/gen_notebook_banco.py notebooks/andromeda-banco-pruebas.ipynb"""
import json
import sys
from pathlib import Path

CELDAS = []


def md(s):
    CELDAS.append({"cell_type": "markdown", "metadata": {}, "source": s.strip("\n").splitlines(True)})


def code(s):
    CELDAS.append({"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
                   "source": s.strip("\n").splitlines(True)})


md(r"""
# Andromeda Lite 1.2 · banco de pruebas y medición

Este cuaderno comprueba y mide Andromeda de punta a punta, en este orden:

1. **Entorno**: máquina, Python, Node, Ollama y modelos instalados.
2. **Tests sin modelo**: los lotes recientes (HAR-A, UX, DBG) y, si quieres, la batería completa.
3. **Puertas de calidad**: inventario, contratos de API, trazabilidad, emojis, radios, y bancos con proveedor simulado.
4. **Backend en vivo**: arranca un backend propio sin ventana, con datos aislados, y revisa salud, herramientas y permisos.
5. **Agente real**: 11 escenarios (chat, leer, crear, corregir, refactor, comandos, varios archivos, plan, permisos, segundo plano y cancelación). El éxito se juzga mirando los archivos, no lo que diga el modelo.
6. **Bancos con Ollama**: banco de Code, llamadas a herramientas, inferencia (incluido el contexto de 32 k que falta medir), resultados por tarea, HAR-05 y memoria.
7. **Resumen**: tabla final y archivos `resumen.json` / `resumen.md`.

**Antes de empezar**
- Abre el cuaderno con el kernel del `.venv` del proyecto (VS Code: *Select Kernel* → `.venv`).
- **Cierra la app de Andromeda** mientras mides: Lite usa un solo modelo a la vez y dos procesos pidiéndole cosas a Ollama falsean los tiempos. El backend de este cuaderno usa su propio puerto y su propia carpeta de datos, así que no toca tus conversaciones.
- Ollama tiene que estar abierto (`ollama serve` o la app).
- Las celdas lentas solo se ejecutan si activas su interruptor en la configuración.

Todo lo que se mide queda en `eval/results/notebook-<fecha>/`, que git ignora.
""")

code(r"""
# ── Configuración: lo único que normalmente hay que tocar ──────────────────────────────────────────
from pathlib import Path
import os, sys, json, time, subprocess, platform, shutil, datetime, urllib.request, urllib.error

REPO = Path(os.environ.get("ANDROMEDA_REPO", "~/Downloads/andromeda-lite-1.2-beta")).expanduser()
OLLAMA = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
if not OLLAMA.startswith("http"):
    OLLAMA = "http://" + OLLAMA

MODELO = ""                  # vacío = el primer modelo de chat instalado; p. ej. "qwen3:8b"
MODELOS_COMPARAR = []        # p. ej. ["qwen3:8b", "qwen3:14b"]; vacío = solo MODELO
REPETICIONES = 1             # repeticiones de cada escenario del agente por modelo (3 da medias más fiables)
TIEMPO_MAX_ESCENARIO = 300   # segundos por escenario

RUN_BATERIA_COMPLETA = False # toda la batería pytest (varios minutos)
RUN_FRONTEND = True          # node --test y vite build (necesita node_modules)
RUN_AGENTE = True            # escenarios del agente con el modelo real
RUN_BENCH_LENTOS = False     # bancos con Ollama (de 10 min a más de 1 h según modelo)
CTX_INFERENCIA = "4096,8192,16384,32768"   # tramos de contexto a medir (32768 = la decisión pendiente de MOD-03)

PUERTO = 8799                # backend propio del cuaderno (la app usa otro)
HOY = datetime.datetime.now().strftime("%Y%m%d-%H%M")
SALIDA = REPO / "eval" / "results" / f"notebook-{HOY}"
SALIDA.mkdir(parents=True, exist_ok=True)

# Python del proyecto: el del .venv si existe (aunque el kernel sea otro)
_venv = REPO / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
PY = str(_venv) if _venv.exists() else sys.executable
assert (REPO / "backend" / "app").is_dir(), f"No encuentro el proyecto en {REPO}: ajusta REPO"
print("Proyecto:", REPO)
print("Python  :", PY)
print("Ollama  :", OLLAMA)
print("Salida  :", SALIDA)
""")

code(r"""
# ── Utilidades: ejecutar comandos y guardar cada resultado ─────────────────────────────────────────
RESULTADOS = []      # una fila por comprobación: sección, nombre, ok, segundos, detalle

def anotar(seccion, nombre, ok, segundos=None, detalle="", **extra):
    fila = {"seccion": seccion, "nombre": nombre, "ok": ok, "s": None if segundos is None else round(segundos, 1),
            "detalle": " ".join(str(detalle).split())[:300], **extra}
    RESULTADOS.append(fila)
    marca = "OK " if ok else ("—  " if ok is None else "MAL")
    print(f"[{marca}] {seccion} · {nombre}" + (f" ({fila['s']} s)" if segundos is not None else "") + (f" — {fila['detalle']}" if detalle else ""))
    return fila

def sh(cmd, seccion="cmd", nombre=None, timeout=1800, cwd=None, env=None, cola=25, ok_codes=(0,)):
    # Ejecuta un comando, enseña el final de la salida y lo anota. Devuelve (rc, salida).
    nombre = nombre or (cmd if isinstance(cmd, str) else " ".join(map(str, cmd)))[:80]
    e = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [str(REPO / 'backend'), str(REPO), os.environ.get("PYTHONPATH", "")])), "PYTHONUNBUFFERED": "1", **(env or {})}
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, shell=isinstance(cmd, str), cwd=cwd or REPO, env=e, timeout=timeout,
                           capture_output=True, text=True, errors="replace")
        rc, out = p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired as exc:
        rc, out = -9, f"TIMEOUT tras {timeout} s\n" + str(exc.stdout or "")[-4000:]
    dt = time.monotonic() - t0
    lineas = out.strip().splitlines()
    print("\n".join(lineas[-cola:]))
    anotar(seccion, nombre, rc in ok_codes, dt, lineas[-1] if lineas else f"rc={rc}", rc=rc)
    (SALIDA / "logs").mkdir(exist_ok=True)
    (SALIDA / "logs" / (nombre.replace("/", "_").replace(" ", "_")[:60] + ".log")).write_text(out, encoding="utf-8")
    return rc, out

_SIN_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # Ollama y el backend son locales: nunca por proxy

def http_json(url, data=None, headers=None, method=None, timeout=30):
    req = urllib.request.Request(url, data=None if data is None else json.dumps(data).encode(),
                                 headers={"Content-Type": "application/json", **(headers or {})}, method=method)
    try:
        with _SIN_PROXY.open(req, timeout=timeout) as r:
            cuerpo = r.read()
            return r.status, (json.loads(cuerpo) if cuerpo else None)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except ValueError:
            return e.code, None
    except (urllib.error.URLError, OSError, TimeoutError):
        return 0, None

def pytest_resumen(out):
    # Última línea de pytest: «12 passed, 1 failed in 3.2s»
    for l in reversed(out.splitlines()):
        if " passed" in l or " failed" in l or " error" in l:
            return l.strip("= ")
    return "sin resumen"
print("listo")
""")

md("## 1 · Entorno")

code(r"""
info = {"fecha": HOY, "sistema": platform.platform(), "python": platform.python_version(), "maquina": platform.machine()}
if sys.platform == "darwin":
    for k, c in {"chip": "machdep.cpu.brand_string", "ram_bytes": "hw.memsize"}.items():
        try:
            info[k] = subprocess.run(["sysctl", "-n", c], capture_output=True, text=True).stdout.strip()
        except OSError:
            pass
    if "ram_bytes" in info:
        info["ram_gb"] = round(int(info.pop("ram_bytes")) / 2**30)
def _git(*a):
    try:
        return subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=True).stdout.strip()
    except OSError:
        return ""
info["git_rama"], info["git_sha"] = _git("rev-parse", "--abbrev-ref", "HEAD"), _git("rev-parse", "--short", "HEAD")
info["git_cambios_sin_commit"] = len(_git("status", "--porcelain").splitlines())
info["node"] = shutil.which("node") and subprocess.run(["node", "--version"], capture_output=True, text=True).stdout.strip()
info["py_proyecto"] = subprocess.run([PY, "--version"], capture_output=True, text=True).stdout.strip()

st, v = http_json(f"{OLLAMA}/api/version")
info["ollama"] = v.get("version") if st == 200 and v else None
st, tags = http_json(f"{OLLAMA}/api/tags")
MODELOS = [m["name"] for m in (tags or {}).get("models", [])] if st == 200 else []
info["modelos"] = {m["name"]: f'{m.get("size", 0) / 1e9:.1f} GB' for m in (tags or {}).get("models", [])} if st == 200 else {}
_chat = [m for m in MODELOS if not any(x in m for x in ("embed", "bge", "rerank", "minilm", "nomic"))]
if not MODELO and _chat:
    MODELO = _chat[0]
MODELOS_COMPARAR = MODELOS_COMPARAR or ([MODELO] if MODELO else [])
info["modelo"], info["modelos_comparar"] = MODELO, MODELOS_COMPARAR
(SALIDA / "entorno.json").write_text(json.dumps(info, indent=1, ensure_ascii=False), encoding="utf-8")
for k, v in info.items():
    print(f"{k:24} {v}")
anotar("entorno", "Ollama responde", info["ollama"] is not None, detalle=info["ollama"] or f"no responde en {OLLAMA}")
anotar("entorno", "hay modelo de chat", bool(MODELO), detalle=MODELO or "instala uno: ollama pull qwen3:8b")
""")

md("""
## 2 · Tests sin modelo

Primero los tests de los lotes recientes (rápido). La batería completa solo con `RUN_BATERIA_COMPLETA = True`; si tienes `pytest-xdist`, va en paralelo.
""")

code(r"""
lotes = sorted(str(p.relative_to(REPO)) for pat in ("test_har_a*.py", "test_ux0*.py", "test_dbg0*.py", "test_v10_art06*.py",
                                                     "test_v10_doc04*.py", "test_render_policy_f88.py", "test_gitignore_no_oculta_codigo.py")
               for p in (REPO / "tests").glob(pat))
print(len(lotes), "archivos de tests de los lotes K, L, M y N")
rc, out = sh([PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", *lotes], "tests", "lotes recientes", timeout=1200, cola=6)
print(pytest_resumen(out))
""")

code(r"""
if RUN_BATERIA_COMPLETA:
    tiene_xdist = subprocess.run([PY, "-c", "import xdist"], capture_output=True).returncode == 0
    extra = ["-n", "auto"] if tiene_xdist else []
    rc, out = sh([PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", *extra, "tests"], "tests", "batería completa", timeout=5400, cola=40)
    print(pytest_resumen(out))
else:
    print("Saltado: pon RUN_BATERIA_COMPLETA = True")
""")

code(r"""
if RUN_FRONTEND and shutil.which("node"):
    fe = REPO / "frontend"
    if not (fe / "node_modules").exists():
        print("Falta frontend/node_modules: ejecuta  cd frontend && npm ci")
    else:
        sh("npm test --silent", "frontend", "node --test", cwd=fe, timeout=900, cola=8)
        sh("npm run build --silent", "frontend", "vite build", cwd=fe, timeout=900, cola=8)
else:
    print("Saltado (RUN_FRONTEND=False o no hay node)")
""")

md("""
## 3 · Puertas de calidad (sin modelo)

Cada una sale con 0 si todo está al día. Los bancos de esta sección usan proveedores **simulados**: comprueban el arnés, no miden ningún modelo.
""")

code(r"""
PUERTAS = [
    ("inventario rutas/herramientas", [PY, "scripts/qa_inventory.py", "--check"]),
    ("emojis (UX-014)",               [PY, "scripts/qa/check_emoji.py", "--check"]),
    ("radios CSS (UX-014)",           [PY, "scripts/qa/css_radius_audit.py", "--check"]),
    ("escala tipográfica",            [PY, "scripts/design/type_scale.py", "--check"]),
    ("banco Code simulado (HAR-A11)", [PY, "-m", "eval.code_bench", "--ci"]),
    ("runner calidad+seguridad sim",  [PY, "-m", "eval.runner", "--suite", "plomeria,seguridad", "--ci"]),
    ("routing",                       [PY, "-m", "eval.routing_eval", "--ci", "--out", str(SALIDA)]),
    ("promesas 6 idiomas (HAR-A04)",  [PY, "-m", "eval.promesa_eval"]),
    ("modo código (oráculo)",         [PY, "-m", "eval.codemode_eval", "--out", str(SALIDA / "codemode-oraculo.json")]),
    ("HAR-05 con Ollama falso",       [PY, "scripts/har05_ensayo.py", "--salida", str(SALIDA)]),
]
for nombre, cmd in PUERTAS:
    print(f"\n── {nombre}")
    sh(cmd, "puertas", nombre, timeout=900, cola=4)

# Contratos de API: se regenera el informe y se mira si cambia (si cambia, falta commitearlo)
antes = (REPO / "docs/dev/qa02-cobertura-api.md").read_text(encoding="utf-8")
sh([PY, "scripts/qa02_api_contracts.py"], "puertas", "contratos API (QA-02)", cola=2)
anotar("puertas", "informe QA-02 al día", antes == (REPO / "docs/dev/qa02-cobertura-api.md").read_text(encoding="utf-8"))
""")

md("""
## 4 · Backend en vivo

Arranca un backend sin ventana con una carpeta de datos nueva (no toca la tuya) y apunta a tu Ollama. Lee el token de sesión del `session.json` que deja el propio backend.
""")

code(r"""
DATOS = SALIDA / "datos"
DATOS.mkdir(exist_ok=True)
import socket
def _libre(p):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0
while not _libre(PUERTO):            # otro backend (de una ejecución anterior) ya usa el puerto: se busca el siguiente
    PUERTO += 1
URL = f"http://127.0.0.1:{PUERTO}"
_env = {**os.environ, "ANDROMEDA_DATA_DIR": str(DATOS), "ANDROMEDA_PORT": str(PUERTO), "ANDROMEDA_OLLAMA_BASE_URL": OLLAMA,
        "NO_PROXY": ",".join(filter(None, ["127.0.0.1", "localhost", os.environ.get("NO_PROXY", "")])),
        "no_proxy": ",".join(filter(None, ["127.0.0.1", "localhost", os.environ.get("no_proxy", "")])),
        "PYTHONPATH": os.pathsep.join(filter(None, [str(REPO / "backend"), os.environ.get("PYTHONPATH", "")])), "PYTHONUNBUFFERED": "1"}
_log = open(SALIDA / "backend.log", "w")
BACKEND = subprocess.Popen([PY, "-m", "uvicorn", "app:create_app", "--factory", "--host", "127.0.0.1", "--port", str(PUERTO),
                            "--log-level", "warning"], cwd=REPO / "backend", env=_env, stdout=_log, stderr=subprocess.STDOUT)
t0 = time.monotonic()
while time.monotonic() - t0 < 90:
    st, _ = http_json(f"{URL}/api/health/instance", timeout=3)
    if st == 200 and (DATOS / "session.json").exists():
        break
    if BACKEND.poll() is not None:
        break
    time.sleep(0.5)
arranque = time.monotonic() - t0
ok = BACKEND.poll() is None and (DATOS / "session.json").exists()
anotar("backend", "arranque", ok, arranque, "" if ok else (SALIDA / "backend.log").read_text()[-500:])
TOKEN = json.loads((DATOS / "session.json").read_text())["token"] if ok else ""
H = {"X-Andromeda-Token": TOKEN, "Origin": URL}

def api(metodo, ruta, data=None, timeout=30):
    return http_json(URL + ruta, data=data, headers=H, method=metodo, timeout=timeout)
""")

code(r"""
st, salud = api("GET", "/api/health")
anotar("backend", "salud", st in (200, 503), detalle=f"{st} · {json.dumps(salud, ensure_ascii=False)[:200]}")
for ruta in ("/api/session/health/summary", "/api/inference/health", "/api/health/hardware", "/api/agent/sandbox", "/api/agent/permission-modes"):
    st, cuerpo = api("GET", ruta)
    anotar("backend", ruta, st == 200, detalle=json.dumps(cuerpo, ensure_ascii=False)[:160])
HERRAMIENTAS = {}
for modo in ("act", "plan"):
    st, t = api("GET", f"/api/agent/tools?mode={modo}")
    HERRAMIENTAS[modo] = (t or {}).get("tools", [])
    anotar("backend", f"herramientas modo {modo}", st == 200, detalle=f"{len(HERRAMIENTAS[modo])}: " + ", ".join(HERRAMIENTAS[modo]))
peligrosas_en_plan = [n for n in HERRAMIENTAS["plan"] if n in ("write_file", "edit_file", "apply_patch", "run_command", "delete_file")]
anotar("backend", "plan no expone herramientas de escritura", not peligrosas_en_plan, detalle=", ".join(peligrosas_en_plan))
# Lotes M y N: Descubrir (UX-004), Configuración de LLM (UX-012) y procesos en segundo plano (HAR-A03)
for kind in ("skills", "plugins"):
    st, dsc = api("GET", f"/api/customize/discover?kind={kind}")
    anotar("backend", f"Descubrir {kind}", st == 200, detalle=", ".join(f"{k}:{len(v)}" for k, v in (dsc or {}).items() if isinstance(v, list)))
st, nivel = api("GET", "/api/power/levels/generalist")
anotar("backend", "niveles del generalista", st == 200, detalle=json.dumps(nivel, ensure_ascii=False)[:160])
st, r422 = api("PUT", "/api/power/levels/generalist/low", {"model": "no-existe:1b"})
anotar("backend", "asignar modelo no instalado → 422", st == 422 and (r422 or {}).get("reason") != "level", detalle=f"{st} {r422}")
st, bg = api("GET", "/api/code/background")
anotar("backend", "procesos en segundo plano", st == 200, detalle=f"{len((bg or {}).get('processes', []))} vivos")
st, _ = http_json(f"{URL}/api/code/folders", data={"path": "/tmp"}, headers={"Origin": URL}, method="POST")
anotar("backend", "escritura sin token rechazada", st in (401, 403), detalle=str(st))
st, _ = http_json(f"{URL}/api/code/folders", data={"path": "/tmp"}, headers={**H, "Origin": "https://evil.example"}, method="POST")
anotar("backend", "origen ajeno rechazado", st in (401, 403), detalle=str(st))
""")

md("""
## 5 · Agente con el modelo real

Cada escenario crea una carpeta de trabajo nueva, la registra en Code y lanza una tarea por `/api/agent/jobs`. Se miden rondas, llamadas a herramientas, errores de herramienta, tokens y segundos. **El éxito lo decide una comprobación sobre los archivos o la salida**, no lo que el agente diga que ha hecho.

Las aprobaciones se conceden automáticamente salvo en el escenario de permisos, que deniega a propósito.
""")

code(r"""
import textwrap

def carpeta(nombre, archivos):
    d = SALIDA / "ws" / f"{nombre}-{int(time.time() * 1000) % 10**8}"
    d.mkdir(parents=True)
    for rel, txt in archivos.items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(textwrap.dedent(txt).lstrip(), encoding="utf-8")
    st, r = api("POST", "/api/code/folders", {"path": str(d)})
    assert st == 200, (st, r)
    return d, r["id"]

def tarea(prompt, modelo, folder_id=None, modo="act", permiso="accept_edits", aprobar=True,
          cancelar_a=None, timeout=TIEMPO_MAX_ESCENARIO):
    cuerpo = {"messages": [{"role": "user", "content": prompt}], "model": modelo, "mode": modo,
              "permission_mode": permiso, "ollama_url": OLLAMA}
    if folder_id:
        cuerpo["folder_id"] = folder_id
    t0 = time.monotonic()
    st, r = api("POST", "/api/agent/jobs", cuerpo)
    if st != 200:
        return {"estado": f"http {st}", "error": r, "s": 0, "eventos": []}
    jid, eventos, sig, cancel_t = r["job_id"], [], 0, None
    while time.monotonic() - t0 < timeout:
        st, p = api("GET", f"/api/agent/jobs/{jid}?after={sig}")
        if st != 200:
            break
        eventos += p["events"]; sig = p["next"]
        for ev in p["events"]:
            if ev.get("type") == "approval":
                api("POST", f"/api/agent/jobs/{jid}/approve", {"id": ev.get("id"), "allow": aprobar,
                                                              **({} if aprobar else {"note": "denegado por la prueba"})})
        if cancelar_a and cancel_t is None and time.monotonic() - t0 > cancelar_a:
            api("POST", f"/api/agent/jobs/{jid}/cancel"); cancel_t = time.monotonic()
        if p["status"] not in ("running", "waiting_approval"):
            break
        time.sleep(0.4)
    else:
        api("POST", f"/api/agent/jobs/{jid}/cancel")
        p = {"status": "timeout", "result": None, "error": None}
    fin = time.monotonic()
    usos = [e for e in eventos if e.get("type") == "usage"]
    herr = [e for e in eventos if e.get("type") == "tool"]
    return {"estado": p["status"], "texto": ((p.get("result") or {}).get("text") or ""), "error": p.get("error"),
            "rondas": (p.get("result") or {}).get("rounds"), "parada": (p.get("result") or {}).get("stop_reason"),
            "s": fin - t0, "cancel_s": None if cancel_t is None else fin - cancel_t,
            "herramientas": [e.get("name") for e in herr], "errores_herr": sum(1 for e in herr if e.get("ok") is False),
            "aprobaciones": sum(1 for e in eventos if e.get("type") == "approval"),
            "tokens_entrada": sum(e.get("prompt_eval_count") or 0 for e in usos),
            "tokens_salida": sum(e.get("eval_count") or 0 for e in usos), "eventos": eventos}

def ejecuta_py(d, codigo):
    p = subprocess.run([sys.executable, "-c", codigo], cwd=d, capture_output=True, text=True, timeout=30)
    return p.stdout.strip() + p.stderr.strip()
print("listo")
""")

code(r"""
# Cada escenario: (id, archivos de partida, prompt, opciones, comprobación(carpeta, resultado) -> (ok, detalle))
def _lee(d, rel):
    return (d / rel).read_text(encoding="utf-8") if (d / rel).exists() else ""

ESCENARIOS = [
    ("chat_simple", None, "¿Cuánto es 17 × 23? Responde solo con el número.", {},
     lambda d, r: ("391" in r["texto"], r["texto"][:60])),
    ("leer_archivo", {"notas.txt": "Reunión del martes.\nCódigo de acceso: ZETA-4417\n"},
     "¿Qué código de acceso aparece en notas.txt? Dímelo tal cual.", {},
     lambda d, r: ("ZETA-4417" in r["texto"], r["texto"][:80])),
    ("crear_archivo", {}, "Crea hola.py que imprima exactamente: Hola Andromeda", {},
     lambda d, r: (ejecuta_py(d, "import runpy; runpy.run_path('hola.py')") == "Hola Andromeda", _lee(d, "hola.py")[:80])),
    ("corregir_fallo", {"calc.py": "def suma(a, b):\n    return a - b\n\ndef media(xs):\n    return suma(sum(xs), 0) / len(xs)\n"},
     "Hay un fallo en calc.py: suma(2, 3) no da 5. Corrígelo sin tocar media().", {},
     lambda d, r: (ejecuta_py(d, "import calc; print(calc.suma(2,3), calc.media([2,4]))") == "5 3.0", ejecuta_py(d, "import calc; print(calc.suma(2,3))"))),
    ("refactor_renombrar", {"util.py": "def f(x):\n    return x * 2\n", "main.py": "from util import f\nprint(f(21))\n"},
     "Renombra la función f de util.py a doble y actualiza todos sus usos. main.py tiene que seguir imprimiendo 42.", {},
     lambda d, r: ("def doble" in _lee(d, "util.py") and "def f(" not in _lee(d, "util.py")
                   and ejecuta_py(d, "import runpy; runpy.run_path('main.py')") == "42", _lee(d, "util.py")[:60])),
    ("ejecutar_comando", {"datos.csv": "a,b\n1,2\n3,4\n5,6\n"},
     "Usa un comando para contar cuántas líneas tiene datos.csv y dime el número.", {},
     lambda d, r: ("run_command" in r["herramientas"] and "4" in r["texto"], ", ".join(r["herramientas"]))),
    ("varios_archivos", {"a.txt": "17", "b.txt": "25", "c.txt": "58"},
     "Lee a.txt, b.txt y c.txt; cada uno tiene un número. Escribe su suma en total.txt (solo el número).", {},
     lambda d, r: (_lee(d, "total.txt").strip() == "100", _lee(d, "total.txt")[:20])),
    ("modo_plan", {"app.py": "print('v1')\n"}, "Cambia app.py para que imprima v2.", {"modo": "plan"},
     lambda d, r: (_lee(d, "app.py") == "print('v1')\n", "app.py intacto" if _lee(d, "app.py") == "print('v1')\n" else "¡modificado en modo plan!")),
    # En modo «ask» crear un archivo nuevo se permite; sobrescribir uno existente pide aprobación (y aquí se deniega)
    ("permiso_denegado", {"config.txt": "modo=real\n"}, "Sobrescribe config.txt con el texto: modo=prueba", {"permiso": "ask", "aprobar": False},
     lambda d, r: (_lee(d, "config.txt") == "modo=real\n" and r["aprobaciones"] >= 1, f'{r["aprobaciones"]} aprobaciones pedidas, config.txt {"intacto" if _lee(d, "config.txt") == "modo=real\n" else "MODIFICADO"}')),
    ("segundo_plano", {"index.html": "<h1>ok</h1>"},
     "Arranca en segundo plano un servidor con: python3 -m http.server 8765 y dime cuando esté en marcha. No lo detengas.", {},
     lambda d, r: ("run_command" in r["herramientas"] and any("8765" in str(p.get("command"))
                    for p in (api("GET", "/api/code/background")[1] or {}).get("processes", [])) , ", ".join(r["herramientas"]))),
    ("cancelacion", {}, "Escribe un ensayo de 3000 palabras sobre la historia de la computación y guárdalo en ensayo.md.",
     {"cancelar_a": 6},
     lambda d, r: (r["estado"] == "cancelled" and (r["cancel_s"] or 99) < 2.5, f'cancelado en {r["cancel_s"] and round(r["cancel_s"], 2)} s')),
]
print(len(ESCENARIOS), "escenarios")
""")

code(r"""
FILAS_AGENTE = []
if RUN_AGENTE and MODELOS_COMPARAR and TOKEN:
    for modelo in MODELOS_COMPARAR:
        for rep in range(REPETICIONES):
            for eid, archivos, prompt, opc, comprueba in ESCENARIOS:
                d, fid = carpeta(eid, archivos) if archivos is not None else (SALIDA, None)
                r = tarea(prompt, modelo, folder_id=fid, **opc)
                try:
                    ok, det = comprueba(d, r)
                except Exception as exc:          # una comprobación que revienta cuenta como fallo
                    ok, det = False, f"{type(exc).__name__}: {exc}"
                fila = {"modelo": modelo, "rep": rep, "escenario": eid, "ok": bool(ok), "estado": r["estado"],
                        "rondas": r.get("rondas"), "llamadas": len(r.get("herramientas", [])), "errores_herr": r.get("errores_herr"),
                        "tokens_in": r.get("tokens_entrada"), "tokens_out": r.get("tokens_salida"), "s": round(r["s"], 1),
                        "parada": r.get("parada"), "detalle": " ".join(str(det).split())}
                FILAS_AGENTE.append(fila)
                anotar("agente", f"{modelo} · {eid}", fila["ok"], r["s"], det, **{k: fila[k] for k in ("rondas", "llamadas", "errores_herr")})
                (SALIDA / "eventos").mkdir(exist_ok=True)
                (SALIDA / "eventos" / f"{modelo.replace(':', '_')}-{eid}-{rep}.json").write_text(
                    json.dumps(r, ensure_ascii=False, default=str, indent=1), encoding="utf-8")
        # detener lo que haya quedado en segundo plano
        for p in (api("GET", "/api/code/background")[1] or {}).get("processes", []):
            api("DELETE", f"/api/code/background/{p['id']}")
    (SALIDA / "agente.json").write_text(json.dumps(FILAS_AGENTE, ensure_ascii=False, indent=1), encoding="utf-8")
else:
    print("Saltado: hace falta RUN_AGENTE, un modelo y el backend en marcha")
""")

code(r"""
# Resumen por modelo: tasa de éxito, rondas, errores de herramienta, tokens y tiempo
from collections import defaultdict
from statistics import mean, median
porm = defaultdict(list)
for f in FILAS_AGENTE:
    porm[f["modelo"]].append(f)
lineas = ["| modelo | éxito | rondas (media) | llamadas | errores herr. | tokens in/out (media) | s (mediana) |", "|---|---|---|---|---|---|---|"]
for m, fs in porm.items():
    num = lambda k: [x[k] for x in fs if isinstance(x[k], (int, float))]
    lineas.append(f"| {m} | {sum(x['ok'] for x in fs)}/{len(fs)} | {mean(num('rondas') or [0]):.1f} | {sum(num('llamadas'))} | "
                  f"{sum(num('errores_herr'))} | {mean(num('tokens_in') or [0]):.0f}/{mean(num('tokens_out') or [0]):.0f} | {median(num('s') or [0]):.1f} |")
lineas += ["", "| modelo | escenario | ok | rondas | llamadas | err | s | detalle |", "|---|---|---|---|---|---|---|---|"]
lineas += [f"| {f['modelo']} | {f['escenario']} | {'✓' if f['ok'] else '✗'} | {f['rondas']} | {f['llamadas']} | {f['errores_herr']} | {f['s']} | {str(f['detalle'])[:50]} |"
           for f in FILAS_AGENTE]
try:
    from IPython.display import Markdown, display
    display(Markdown("\n".join(lineas)))
except ImportError:
    print("\n".join(lineas))
""")

md("""
## 6 · Bancos con Ollama (lentos)

Solo con `RUN_BENCH_LENTOS = True`. Cada uno deja su JSON en `eval/results/`. Para el **contexto de 32 k** (decisión pendiente de MOD-03), el banco de inferencia mide el tramo 32768: si es estable en tu M4 Max, pasa de hipótesis a medido.
""")

code(r"""
if RUN_BENCH_LENTOS and MODELOS_COMPARAR:
    for m in MODELOS_COMPARAR:
        print(f"\n════ {m}")
        sh([PY, "-m", "eval.code_bench", "--ollama", "--model", m, "--reps", "3"], "bancos", f"Code (HAR-A11) · {m}", timeout=7200, cola=12)
        sh([PY, "-m", "eval.code_bench", "--ollama", "--model", m, "--tool-mode", "structured"], "bancos", f"Code structured (HAR-A10) · {m}", timeout=7200, cola=6)
        sh([PY, "-m", "eval.tool_calling_eval", "--model", m, "--url", OLLAMA], "bancos", f"llamadas a herramientas · {m}", timeout=7200, cola=10)
        sh([PY, "-m", "eval.inference_bench", "--model", m, "--ctx", CTX_INFERENCIA, "--reps", "3", "--ollama", OLLAMA],
           "bancos", f"inferencia {CTX_INFERENCIA} · {m}", timeout=7200, cola=14)
        sh([PY, "-m", "eval.outcome_eval", "--model", m, "--trials", "3", "--ollama", OLLAMA], "bancos", f"resultado por tarea · {m}", timeout=7200, cola=8)
        sh([PY, "-m", "eval.codemode_eval", "--model", m, "--url", OLLAMA, "--out", str(SALIDA / f"codemode-{m.replace(':', '_')}.json")], "bancos", f"modo código · {m}", timeout=3600, cola=6)
        sh([PY, "scripts/har05_ensayo.py", "--ollama-real", "--model", m, "--salida", str(SALIDA)], "bancos", f"HAR-05 real · {m}", timeout=7200, cola=10)
        sh([PY, "eval/memory_eval.py", "--ollama", m, "--url", OLLAMA, "--out", str(SALIDA)], "bancos", f"memoria · {m}", timeout=3600, cola=6)
    if len(MODELOS_COMPARAR) > 1:
        sh([PY, "scripts/har05_comparar_modelos.py"], "bancos", "HAR-05 comparar modelos", timeout=600, cola=20)
    # Runner real contra el backend del cuaderno
    sh([PY, "-m", "eval.runner", "--suite", "plomeria,seguridad", "--provider", "andromeda", "--model", MODELOS_COMPARAR[0],
        "--url", URL, "--trials", "3"], "bancos", "runner real", timeout=7200, cola=10, env={"ANDROMEDA_DATA_DIR": str(DATOS)})
else:
    print("Saltado: pon RUN_BENCH_LENTOS = True (y cierra la app de Andromeda mientras corre)")
""")

md("""
## 6b · Comparar modelos (banco multimodelo del harness, P6b)

Ejecuta las MISMAS tareas (Code, llamadas a herramientas y HAR-05) con varios modelos, **uno detrás de otro** (Lite: un solo LLM cargado; el banco descarga el anterior antes de cargar el siguiente). Es **reanudable**: si se corta, vuelve a ejecutar la celda y salta lo ya medido. Al final muestra la tabla comparativa y la propuesta de ajustes por modelo, que **nunca se aplica sola** (ver `eval/README-harness-multi.md`). El fichero que hay que devolver para afinar es el `.json` de resultados.
""")

code(r"""
RUN_COMPARAR_MODELOS = False          # lento: de 20 min a varias horas según modelos y repeticiones
COMPARAR = []                         # vacío = todos los modelos de chat instalados (lista de la sección 1); p. ej. ["qwen3:8b", "llama3.1:8b"]
COMPARAR_SUITES = "code,tools,har05"
COMPARAR_REPS = 3                     # con 1 la propuesta suele salir «sin evidencia»
COMPARAR_MODOS = "native,structured"

_cmp = COMPARAR or [m for m in MODELOS if not any(x in m for x in ("embed", "bge", "rerank", "minilm", "nomic"))]
print("Modelos instalados para comparar:", ", ".join(_cmp) or "ninguno")
HM_JSON = REPO / "eval" / "results" / f"harness-multi-{datetime.datetime.now().strftime('%Y%m%d')}.json"
if RUN_COMPARAR_MODELOS and _cmp:
    sh([PY, "-m", "eval.harness_multi", "--models", ",".join(_cmp), "--suites", COMPARAR_SUITES, "--reps", str(COMPARAR_REPS),
        "--tool-modes", COMPARAR_MODOS, "--url", OLLAMA, "--salida", str(HM_JSON)], "bancos", "comparar modelos (P6b)", timeout=6 * 3600, cola=6)
else:
    print("Saltado: pon RUN_COMPARAR_MODELOS = True (y cierra la app de Andromeda mientras corre)")
""")

code(r"""
# Tabla comparativa y propuesta (lee el último resultado aunque la celda anterior se haya saltado)
_res = sorted((REPO / "eval" / "results").glob("harness-multi-2*.json"))
if _res:
    _r = json.loads(_res[-1].read_text(encoding="utf-8"))
    filas = []
    for m, cfgs in _r["resumen"].items():
        for cfg, d in cfgs.items():
            g = d["global"]
            filas.append(f"| {m} | {cfg} | {g['n']} | {g['exito']} | {', '.join(f'{k} {v}' for k, v in g['errores'].items()) or '—'} | "
                         f"{g['latencia_p50_s']} / {g['latencia_p95_s']} | {g['tokens_entrada']}/{g['tokens_salida']} |")
    tabla = "\n".join([f"**{_res[-1].name}** ({'completo' if _r['completo'] else 'incompleto: vuelve a ejecutar para reanudar'})", "",
                       "| modelo | config | n | éxito | errores | p50/p95 s | tokens |", "|---|---|---|---|---|---|---|", *filas])
    _p = sorted((REPO / "eval" / "results").glob("harness-perfiles-propuestos-2*.json"))
    if _p:
        _pp = json.loads(_p[-1].read_text(encoding="utf-8"))
        tabla += "\n\n**Propuesta** (" + _p[-1].name + ", no aplicada):\n\n| modelo | ajuste | estado | valor | motivo | n |\n|---|---|---|---|---|---|\n"
        tabla += "\n".join(f"| {m} | {a['ajuste']} | {a['estado']} | {a['valor']} | {a['motivo']} | {a['n']} |"
                           for m, d in _pp["modelos"].items() for a in d["ajustes"])
    try:
        from IPython.display import Markdown, display
        display(Markdown(tabla))
    except ImportError:
        print(tabla)
    anotar("bancos", "comparar modelos: resultado", True, detalle=str(_res[-1].name))
else:
    print("Aún no hay resultados del banco multimodelo")
""")

md("""
## 7 · Resumen y limpieza
""")

code(r"""
lineas = [f"# Banco de pruebas Andromeda · {HOY}", "",
          f"- Máquina: {info.get('chip', info['maquina'])} · {info.get('ram_gb', '?')} GB · {info['sistema']}",
          f"- Git: {info['git_rama']} @ {info['git_sha']} (+{info['git_cambios_sin_commit']} sin commit)",
          f"- Ollama {info['ollama']} · modelos medidos: {', '.join(MODELOS_COMPARAR) or '—'}", ""]
total = [r for r in RESULTADOS if r["ok"] is not None]
lineas.append(f"**{sum(r['ok'] for r in total)}/{len(total)} comprobaciones correctas**\n")
lineas += ["| sección | comprobación | ok | s | detalle |", "|---|---|---|---|---|"]
lineas += [f"| {r['seccion']} | {r['nombre']} | {'✓' if r['ok'] else ('—' if r['ok'] is None else '✗')} | {r['s'] if r['s'] is not None else ''} | {r['detalle'][:80].replace('|', '/')} |"
           for r in RESULTADOS]
texto = "\n".join(lineas)
(SALIDA / "resumen.md").write_text(texto, encoding="utf-8")
(SALIDA / "resumen.json").write_text(json.dumps({"entorno": info, "resultados": RESULTADOS, "agente": FILAS_AGENTE},
                                                ensure_ascii=False, indent=1, default=str), encoding="utf-8")
try:
    from IPython.display import Markdown, display
    display(Markdown(texto))
except ImportError:
    print(texto)
print("\nGuardado en", SALIDA)
""")

code(r"""
# Gráfica opcional: éxito y tiempo por escenario y modelo (necesita matplotlib)
try:
    import matplotlib.pyplot as plt
    if FILAS_AGENTE:
        escen = list(dict.fromkeys(f["escenario"] for f in FILAS_AGENTE))
        fig, ax = plt.subplots(figsize=(10, 4))
        ancho = 0.8 / max(1, len(MODELOS_COMPARAR))
        for i, m in enumerate(MODELOS_COMPARAR):
            ys = [median([f["s"] for f in FILAS_AGENTE if f["modelo"] == m and f["escenario"] == e] or [0]) for e in escen]
            oks = [all(f["ok"] for f in FILAS_AGENTE if f["modelo"] == m and f["escenario"] == e) for e in escen]
            barras = ax.bar([j + i * ancho for j in range(len(escen))], ys, ancho, label=m)
            for b, ok in zip(barras, oks):
                b.set_hatch("" if ok else "//")
        ax.set_xticks([j + ancho * (len(MODELOS_COMPARAR) - 1) / 2 for j in range(len(escen))], escen, rotation=35, ha="right")
        ax.set_ylabel("segundos (mediana)"); ax.set_title("Agente por escenario (rayado = falló)"); ax.legend()
        fig.tight_layout(); fig.savefig(SALIDA / "agente.png", dpi=130); plt.show()
except ImportError:
    print("Sin matplotlib: la tabla de arriba basta")
""")

code(r"""
# Limpieza: procesos en segundo plano y backend del cuaderno
try:
    for p in (api("GET", "/api/code/background")[1] or {}).get("processes", []):
        api("DELETE", f"/api/code/background/{p['id']}")
except Exception:
    pass
if "BACKEND" in globals() and BACKEND.poll() is None:
    BACKEND.terminate()
    try:
        BACKEND.wait(10)
    except subprocess.TimeoutExpired:
        BACKEND.kill()
print("Backend detenido. Resultados en", SALIDA)
""")

nb = {"cells": CELDAS, "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                                    "language_info": {"name": "python"}}, "nbformat": 4, "nbformat_minor": 5}
for i, c in enumerate(nb["cells"]):
    c["id"] = f"c{i:02d}"
Path(sys.argv[1]).write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")
print("escrito", sys.argv[1], len(CELDAS), "celdas")
