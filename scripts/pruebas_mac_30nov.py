#!/usr/bin/env python3
"""Pruebas en el Mac (misma lógica que notebooks/andromeda-pruebas-mac-30nov.ipynb, sin Jupyter). Se lanza con pruebas-mac.command."""
display = print

# 1 · Preparación (ejecútala siempre primero)
import os, sys, json, time, datetime, subprocess, shutil, platform
from pathlib import Path

def _raiz():
    p = Path.cwd().resolve()
    for c in [p, *p.parents]:
        if (c / "backend" / "app").is_dir() and (c / "eval").is_dir():
            return c
    alt = Path.home() / "Downloads" / "andromeda-lite-1.2-beta"
    if alt.is_dir():
        return alt
    raise SystemExit("No encuentro el repo: abre la carpeta andromeda-lite-1.2-beta en VS Code")

RAIZ = _raiz()
os.chdir(RAIZ)
for p in (str(RAIZ / "backend"), str(RAIZ)):
    if p not in sys.path:
        sys.path.insert(0, p)
PY = sys.executable
if ".venv" not in PY and False:
    print(f"⚠️  El kernel no es el .venv del proyecto ({PY}). Cámbialo en «Select Kernel».")
OLLAMA = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
if not OLLAMA.startswith("http"):
    OLLAMA = "http://" + OLLAMA
ESTAMPA = datetime.datetime.now().strftime("%Y%m%d-%H%M")
LOGS = RAIZ / "logs" / f"notebook-{ESTAMPA}"
LOGS.mkdir(parents=True, exist_ok=True)
RESUMEN_F = LOGS / "resumen.json"
RESUMEN = {"inicio": ESTAMPA, "equipo": {"mac": platform.mac_ver()[0], "cpu": platform.machine(), "python": platform.python_version()}, "pasos": {}}

def guardar():
    RESUMEN_F.write_text(json.dumps(RESUMEN, ensure_ascii=False, indent=2), encoding="utf-8")

def run(cmd, nombre, *, caffeinate=False, timeout=None):
    """Ejecuta un comando mostrando la salida en vivo y guardándola en logs/. Devuelve (rc, salida)."""
    env = {**os.environ, "PYTHONPATH": f"{RAIZ/'backend'}:{RAIZ}", "PYTHONUNBUFFERED": "1"}
    if caffeinate and shutil.which("caffeinate"):
        cmd = ["caffeinate", "-dimsu", *cmd]
    log = LOGS / f"{nombre}.txt"
    print("$", " ".join(cmd)); t0 = time.time(); lineas = []
    with open(log, "w", encoding="utf-8") as f, subprocess.Popen(cmd, cwd=RAIZ, env=env, stdout=subprocess.PIPE,
                                                                 stderr=subprocess.STDOUT, text=True, bufsize=1) as p:
        try:
            for linea in p.stdout:
                print(linea, end=""); f.write(linea); lineas.append(linea)
            rc = p.wait(timeout=timeout)
        except KeyboardInterrupt:
            p.terminate(); rc = -2; print("\n⏹  interrumpido")
    dur = round(time.time() - t0)
    RESUMEN["pasos"][nombre] = {"rc": rc, "segundos": dur, "log": str(log.relative_to(RAIZ)), "cola": "".join(lineas[-25:])}
    guardar()
    print(f"\n→ rc={rc} · {dur} s · log: {log.relative_to(RAIZ)}")
    return rc, "".join(lineas)

def nota(nombre, **datos):
    RESUMEN["pasos"].setdefault(nombre, {}).update(datos); guardar()

print("Repo:", RAIZ); print("Python:", PY); print("Ollama:", OLLAMA); print("Logs:", LOGS.relative_to(RAIZ))

# 2 · Ollama y modelos instalados
import httpx
try:
    TAGS = [m["name"] for m in httpx.get(f"{OLLAMA}/api/tags", timeout=10).json().get("models", [])]
except Exception as e:
    TAGS = []; print("❌ Ollama no responde:", e, "\n   Ábrelo y vuelve a ejecutar esta celda.")

def instalado(modelo):
    b = modelo.split(":")[0]
    return any(t == modelo or (":" not in modelo and t.split(":")[0] == b) for t in TAGS)

from app.memory import embeddings as _emb
EMBEDS = [t for t in TAGS if t.split(":")[0] in {m.name for m in _emb.PRIORITY}]
CHAT = [t for t in TAGS if t not in EMBEDS]
print("Modelos de chat:", ", ".join(CHAT) or "—")
print("Modelos de embeddings:", ", ".join(EMBEDS) or "— (instala uno: ollama pull nomic-embed-text)")
for m in ("flint:40b", "gemma3:27b", "gemma4:12b", "lfm2.5:24b"):
    print(f"  {'✅' if instalado(m) else '❌'} {m}")
nota("ollama", chat=CHAT, embeddings=EMBEDS)

TESTS_NUEVOS = """tests/test_v10_mod03_rendimiento.py tests/test_evaluar_cache_codigo.py tests/test_memory_run_preflight.py
tests/test_olvido_sustitucion.py tests/test_codificacion_latin1_cp1252.py tests/test_aud_memoria_contexto.py
tests/test_aud_files_29nov.py tests/test_audit_harness_tool_calling.py tests/test_sec_audit3_29nov.py
tests/test_new109_relevo_modelo.py tests/test_new80_mapa_temas.py""".split()
rc, _ = run([PY, "-m", "pytest", *TESTS_NUEVOS, "-q", "-p", "no:cacheprovider", "-n", "auto"], "03-tests-nuevos")

EJECUTAR_SUITE = False   # pon True para repetirla
if EJECUTAR_SUITE:
    import resource
    try: resource.setrlimit(resource.RLIMIT_NOFILE, (8192, resource.getrlimit(resource.RLIMIT_NOFILE)[1]))
    except Exception: pass
    run([PY, "-m", "pytest", "-q", "-n", "auto", "-p", "no:cacheprovider", "-rfE"], "04-suite-completa")
else:
    print("Saltada (EJECUTAR_SUITE = False)")

base = RAIZ / "eval/results/evaluacion-rapido-20261126.json"
cmd = [PY, "-u", "-m", "eval.evaluar", "--modo", "rapido", "--monitor", "--powermetrics", "no"]
if base.is_file():
    cmd += ["--comparar", str(base.relative_to(RAIZ))]
rc, salida = run(cmd, "05-evaluar-rapido", caffeinate=True)
if "en caché" in salida and "no se vuelve a medir" in salida:
    print("\n⚠️  Algún modelo salió de caché. Si quieres forzar, repite con FORZAR=True:")
FORZAR = False
if FORZAR:
    run(cmd + ["--forzar"], "05b-evaluar-rapido-forzado", caffeinate=True)

DESCARGAR_EMBEDDINGS = False
if DESCARGAR_EMBEDDINGS:
    for m in ("qwen3-embedding:0.6b", "bge-m3"):
        if not instalado(m):
            run(["ollama", "pull", m], f"06-pull-{m}")
    TAGS = [m["name"] for m in httpx.get(f"{OLLAMA}/api/tags", timeout=10).json().get("models", [])]
    EMBEDS = [t for t in TAGS if t.split(":")[0] in {m.name for m in _emb.PRIORITY}]

UMBRALES = [None, 0.68, 0.64, 0.60, 0.56]          # None = el valor actual de la app (0,72)
filas = []
for em in EMBEDS:
    for u in UMBRALES:
        tag = f"nb-{em.split(':')[0]}"
        cmd = [PY, "eval/memory/run.py", "--mode", "ollama", "--tag", tag, "--embed-model", em]
        if u is not None:
            cmd += ["--semantic-min", str(u)]
        rc, _ = run(cmd, f"06-memoria-{em.split(':')[0]}-{u or 'app'}")
        f = RAIZ / "eval/results" / (f"memory-{tag}-sm{u:g}-ollama.json" if u is not None else f"memory-{tag}-ollama.json")
        if rc == 0 and f.is_file():
            d = json.loads(f.read_text())
            filas.append({"embeddings": em, "umbral": u or 0.72, **d["per_skill"], "global": d["overall"], "falsos": d["false_memory_rate"],
                          "fallos": [x["id"] for x in d["failures"]]})
try:
    import pandas as pd; display(pd.DataFrame(filas))
except Exception:
    for r in filas: print(r)
nota("06-memoria-tabla", filas=filas)
print("\nCriterio: el mejor umbral es el más alto que sube «multisesion» manteniendo «falsos» = 0 y «abstencion» = 1.")

MODELO_TRAMPA = "flint:40b" if instalado("flint:40b") else (CHAT[0] if CHAT else None)
if MODELO_TRAMPA:
    run([PY, "eval/memory_eval.py", "--ollama", MODELO_TRAMPA], "07-memoria-trampa", caffeinate=True)
    md_res = RAIZ / "eval/results/memory-eval.md"
    if md_res.is_file():
        print(md_res.read_text()[:3000])

mods = ",".join(m for m in ("flint:40b", "gemma3:27b") if instalado(m))
if mods:
    run([PY, "-u", "-m", "eval.evaluar", "--modo", "rapido", "--partes", "andromeda", "--modelos", mods], "08-memoria-app", caffeinate=True)

m = "gemma4:12b" if instalado("gemma4:12b") else (CHAT[0] if CHAT else None)
if m:
    run([PY, "-m", "eval.skills_gate", "--skill", "tool-calling-con-modelo-pequeno", "--reader", "ollama", "--model", m], "09-skills-gate")

if instalado("gemma4:12b"):
    run([PY, "-m", "eval.inference_bench", "--model", "gemma4:12b", "--ctx", "8192", "--reps", "3"], "10-bench-gemma4", caffeinate=True)

run([PY, "-m", "eval.handoff", "--simulado"], "11-relevo-simulado")
for capaz, efic in (("gemma3:27b", "lfm2.5:24b"), ("gemma3:27b", "gemma4:12b")):
    if instalado(capaz) and instalado(efic):
        run([PY, "-m", "eval.handoff", "--capaz", capaz, "--eficiente", efic], f"11-relevo-{efic.split(':')[0]}", caffeinate=True)

run([PY, "-m", "eval.topic_map_eval"], "12-mapa-temas")

from app.core.doc_builder import build_document
from app.docspec.render import render
from app.docspec.schema import validate
from app.docspec.verify import verify

DOCS = Path.home() / "Andromeda_Files" / "pruebas-notebook"
DOCS.mkdir(parents=True, exist_ok=True)
build_document(DOCS / "ruido.docx", "# Ruido ñ 😀\x07\n\nTexto con acentos áéíóú y control \x1b.\n\n| A | B |\n|---|---|\n| 1 | uno |\n| 2 | dos |\n| 3 | tres |\n")
build_document(DOCS / "tabla.xlsx", "# Ventas 2026\n\n| Mes | Total |\n|---|---|\n| Enero | 1200 |\n| Febrero | 15.5 |\n")
build_document(DOCS / "control.pptx", "# Título\x07 con control\n\n- punto ñ\n- otro € “x”\n")
build_document(DOCS / "emoji.pdf", "# PDF\n\nacentos áéíóú ñ · 中文 · ✅ 😀\n")
SHEETS = [{"name": "Gastos", "columns": [{"name": "Concepto", "type": "text"}, {"name": "Importe", "type": "number"}],
           "rows": [["Café", "1,5"], ["Té", "2"], ["Total", "=SUMA(B2:B3)"]]},
          {"name": "Resumen", "columns": [{"name": "v", "type": "number"}], "rows": [["=Gastos!B4"], ["='Gastos'!B2*2"]]}]
s = validate({"version": 1, "format": "xlsx", "sheets": SHEETS})
data = render(s, lambda p: b""); rep = verify(data, s)
(DOCS / "gastos.xlsx").write_bytes(data)
print("verify xlsx:", "OK" if rep.ok else rep.fallos)
for f in sorted(DOCS.iterdir()):
    print("abriendo", f.name); subprocess.run(["open", str(f)])
nota("13-documentos", carpeta=str(DOCS), verify_xlsx=rep.ok)
print("\nApunta lo que veas en la celda de abajo (OK / problema) y ejecútala.")

import tempfile, stat
from app.core.workspace import Workspace, WorkspaceEncodingError

res = {}
with tempfile.TemporaryDirectory() as td:
    ws = Workspace(root=Path(td), versions=False)
    # cp1252 con CRLF: editar conserva codificación y finales de línea
    p = Path(td) / "cp1252.txt"; p.write_bytes("Año ñ € “x” á\r\nsegunda\r\n".encode("cp1252"))
    txt = ws.read("cp1252.txt")
    ws.write("cp1252.txt", txt.replace("segunda", "editada ü"))
    b = p.read_bytes()
    res["cp1252_bytes"] = b.hex(" ")
    res["cp1252_ok"] = b == "Año ñ € “x” á\r\neditada ü\r\n".encode("cp1252")
    # emoji no representable: error claro, archivo intacto
    try:
        ws.write("cp1252.txt", txt + "😀"); res["emoji_error"] = "NO dio error ❌"
    except WorkspaceEncodingError as e:
        res["emoji_error"] = f"OK: {e}"
    res["intacto_tras_error"] = p.read_bytes() == b
    # permisos: editar un .sh conserva +x; un archivo nuevo respeta la umask
    sh = Path(td) / "run.sh"; sh.write_text("#!/bin/sh\necho hola\n"); sh.chmod(0o755)
    ws.write("run.sh", "#!/bin/sh\necho adios\n")
    res["run_sh_modo"] = oct(stat.S_IMODE(sh.stat().st_mode))
    ws.write("nuevo.txt", "hola\n")
    res["nuevo_modo"] = oct(stat.S_IMODE((Path(td) / "nuevo.txt").stat().st_mode))
for k, v in res.items():
    print(f"{k:20} {v}")
print("\nEsperado: cp1252_ok True · emoji_error OK · intacto True · run_sh 0o755 · nuevo 0o644")
nota("14-codificacion-permisos", **res)

from app.code import environments as envs
envs.clear_cache()
lista = [e.public() for e in envs.detect_all(force=True)]
for e in lista:
    print({k: e.get(k) for k in ("id", "kind", "label", "available", "state", "reason") if k in e})
print("\nDocker instalado:", bool(shutil.which("docker")), "· xcrun:", bool(shutil.which("xcrun")))
print("Si tienes Docker Desktop abierto y no aparece como contenedor disponible → avisa a Claude (puede faltar DOCKER_HOST/contexto).")
nota("15-entornos", entornos=lista, docker=bool(shutil.which("docker")), xcrun=bool(shutil.which("xcrun")))

f = Path.home() / "Andromeda_Files" / "pruebas-notebook" / "cp1252.txt"
f.write_bytes("Año ñ € “x” á\r\n".encode("cp1252")); print("creado", f)
print("Edítalo y guárdalo desde la app; luego ejecuta la celda siguiente.")

emb = next((e for e in EMBEDS if e.startswith("qwen3-embedding")), EMBEDS[0] if EMBEDS else None)
filas18 = []
if emb:
    for etiqueta, extra in (("todo", []), ("sin-multiconsulta", ["--sin-multiconsulta"]), ("sin-lexico", ["--sin-lexico"]),
                            ("vocabulario", ["--cases", "eval/memory/cases_vocab.jsonl"])):
        tag = f"nb18-{etiqueta}"
        rc, _ = run([PY, "eval/memory/run.py", "--mode", "ollama", "--tag", tag, "--embed-model", emb, *extra], f"18-memoria-{etiqueta}")
        f = RAIZ / "eval/results" / f"memory-{tag}-ollama.json"
        if rc == 0 and f.is_file():
            d = json.loads(f.read_text())
            filas18.append({"variante": etiqueta, **d["per_skill"], "global": d["overall"], "falsos": d["false_memory_rate"]})
    try:
        import pandas as pd; display(pd.DataFrame(filas18))
    except Exception:
        for r in filas18: print(r)
    nota("18-memoria-tabla", embeddings=emb, filas=filas18)
else:
    print("Sin modelo de embeddings instalado: salta (celda 6 con DESCARGAR_EMBEDDINGS = True)")

mods19 = ",".join(m for m in ("phi4-mini:3.8b", "phi3.5:3.8b", "gemma4:12b") if instalado(m))
if mods19:
    run([PY, "-m", "eval.harness_multi", "--models", mods19, "--reps", "3", "--suites", "code,tools",
         "--salida", "eval/results/harness-multi-noprog-on.json", "--nuevo"], "19-noprog-on", caffeinate=True)
    os.environ["ANDROMEDA_NOPROG_STOP"] = "0"
    try:
        run([PY, "-m", "eval.harness_multi", "--models", mods19, "--reps", "3", "--suites", "code,tools",
             "--salida", "eval/results/harness-multi-noprog-off.json", "--nuevo"], "19-noprog-off", caffeinate=True)
    finally:
        os.environ.pop("ANDROMEDA_NOPROG_STOP", None)

GAMA = "alto"          # bajo / medio / alto / extremo
run([PY, "-m", "eval.evaluar", "--listar-candidatos", "--gama", GAMA], "20-listar-candidatos")
MEDIR_CANDIDATOS = True
if MEDIR_CANDIDATOS:
    run([PY, "-u", "-m", "eval.evaluar", "--modo", "rapido", "--candidatos", "--gama", GAMA, "--monitor", "--powermetrics", "no"],
        "20-medir-candidatos", caffeinate=True)

GATE_MODELO = next((m for m in ("gemma4:12b", "gemma4:26b", "qwen3.5:9b") if instalado(m)), CHAT[0] if CHAT else None)
GATE_RECORD = True
GRUPOS = {
    None: ["mensaje-de-commit", "notas-de-version", "auditoria-de-dependencias", "onboarding-de-repositorio", "tdd-rojo-verde",
           "diseno-esquema-bd", "secretos-y-env", "caza-de-amenazas-en-logs", "diseno-rag", "slo-y-alertas", "pipeline-ci",
           "despliegue-modelo-ml", "perfilado-de-rendimiento", "plan-en-archivos", "verificar-antes-de-terminar",
           "de-idea-a-diseno", "plan-de-implementacion", "responder-a-revision", "ramas-y-worktrees",
           "auditoria-de-documentacion", "plan-de-proyecto"],
    "sysadmin-ciberseguridad": ["docker-y-compose", "kubernetes-basico", "pentesting-etico", "respuesta-incidente-seguridad",
                                "hardening-linux", "redes-y-firewall", "entorno-de-preproduccion"],
    "gobierno-it-y-cumplimiento": ["sgsi-iso27001", "nis2-preparacion", "analisis-de-riesgos", "auditoria-interna",
                                   "gestion-de-proveedores", "rgpd-lopdgdd", "ens-cumplimiento"],
    "operaciones-it": ["gestion-de-incidencias", "gestion-de-cambios-cab", "postmortem-sin-culpables", "acuerdos-de-servicio-sla",
                       "continuidad-y-dr"],
    "oficina-de-proyectos": ["acta-de-constitucion-proyecto", "informe-de-estado-a-direccion", "registro-de-riesgos-proyecto"],
    "documentacion-corporativa": ["procedimiento-normalizado-sop", "politica-corporativa", "acta-formal-de-reunion", "informe-ejecutivo",
                                  "informe-tecnico-de-implantacion", "propuesta-comercial", "respuesta-a-licitacion", "escritura-es-ca"],
    "datos-y-negocio": ["definicion-de-kpis", "informe-de-negocio", "analisis-financiero-basico", "forecast-y-presupuesto"],
    "formacion-y-capacitacion": ["evaluacion-de-competencias", "onboarding-de-empleados"],
    "mlops-datos": ["analisis-estadistico", "pipeline-de-datos", "seguimiento-de-experimentos", "evaluacion-de-modelos", "evals-de-prompts"],
}
gates = {}
if GATE_MODELO:
    for plugin, skills in GRUPOS.items():
        for s in skills:
            cmd = [PY, "-m", "eval.skills_gate", "--skill", s, "--reader", "ollama", "--model", GATE_MODELO]
            if plugin:
                cmd += ["--plugin", plugin]
            if GATE_RECORD:
                cmd += ["--record"]
            rc, _ = run(cmd, f"21-gate-{s}")
            gates[s] = "aprobada" if rc == 0 else f"rechazada (rc={rc})"
    for s, r in gates.items():
        print(f"{s:34} {r}")
    nota("21-gates", modelo=GATE_MODELO, resultado=gates)

run([PY, "scripts/perf_turno_agente.py", "30"], "22-perf-turno")
run([PY, "scripts/perf_turno_agente.py", "30", "--tools"], "22-perf-turno-tools")
run([PY, "scripts/perf_arranque.py", "5"], "22-perf-arranque")
run([PY, "scripts/qa08_rendimiento.py", "check"], "22-qa08-check")

# 23 · TC-DIC1 · mejoras de tool calling y bucle (A/B con y sin variable de entorno)
mods23 = ",".join(m for m in ("phi4-mini:3.8b", "gemma4:12b", "qwen3.5:9b", "granite4.1:3b", "ministral-3:3b", "phi3.5:3.8b") if instalado(m))
run([PY, "-m", "eval.tool_loop_bench"], "23-tc-banco-simulado")          # mecanismo: simulado, no mide ningún modelo
VARS23 = ("ANDROMEDA_FEWSHOT", "ANDROMEDA_FAMILY_PROFILE", "ANDROMEDA_REFLECT", "ANDROMEDA_RESULT_CHECK")
if mods23:
    cmd23 = [PY, "-m", "eval.harness_multi", "--models", mods23, "--reps", "3", "--suites", "code,tools", "--tool-modes", "structured,native", "--nuevo"]
    run(cmd23 + ["--salida", "eval/results/harness-multi-tcdic1-on.json"], "23-tc-on", caffeinate=True)
    for v in VARS23:
        os.environ[v] = "0"
    try:
        run(cmd23 + ["--salida", "eval/results/harness-multi-tcdic1-off.json"], "23-tc-off", caffeinate=True)
    finally:
        for v in VARS23:
            os.environ.pop(v, None)
    def _g(f):
        d = json.loads((RAIZ / f).read_text(encoding="utf-8")).get("resumen", {})
        return {(m, k): v.get("global", {}) for m, ks in d.items() for k, v in ks.items() if isinstance(v, dict) and "global" in v}
    on, off = _g("eval/results/harness-multi-tcdic1-on.json"), _g("eval/results/harness-multi-tcdic1-off.json")
    print(f"{'modelo · modo':40} {'éxito off→on':16} {'tokens entrada off→on':26} {'rondas med. off→on':20} errores on")
    for k in sorted(set(on) & set(off)):
        a, b = off[k], on[k]
        print(f"{k[0] + ' · ' + k[1]:40} {a.get('exito')}→{b.get('exito'):<8} {a.get('tokens_entrada')}→{b.get('tokens_entrada'):<14} "
              f"{a.get('rondas_mediana')}→{b.get('rondas_mediana'):<10} {b.get('errores')}")
    nota("23-tc-ab", modelos=mods23, on={f"{k[0]}|{k[1]}": v.get("exito") for k, v in on.items()}, off={f"{k[0]}|{k[1]}": v.get("exito") for k, v in off.items()})
else:
    print("No hay modelos de la lista instalados (phi4-mini, gemma4, qwen3.5, granite4.1, ministral-3, phi3.5).")

# 24 · ENV-MLOPS · entornos de ejecución y MLOps (1-dic) — lo que solo se puede probar en el Mac
import asyncio, resource, shutil, tempfile
from app.code import environments as envs24, env_provider as ep24, project_env as pe24
from app.agent import sandbox as sb24
from app.agent.commands import run_argv

PROBAR_DOCKER = True        # arranca/apaga el contenedor `andromeda-linux` (la 1.ª vez descarga debian:stable-slim)
PROBAR_IOS = True           # arranca un simulador iOS y lo apaga si lo arrancamos nosotros
r24 = {}

# 24.1 · detección rápida y en paralelo (la lista no debe tardar más que la herramienta más lenta)
envs24.clear_cache(); t0 = time.time(); lista24 = envs24.detect_all(force=True); seg = round(time.time() - t0, 2)
print(f"detección: {seg} s · por detector (ms): {envs24.LAST_TIMINGS}")
for e in lista24:
    print(f"  {e.id:34} {e.state:9} {'ok' if e.available else 'no: ' + e.reason}")
r24["deteccion_s"] = seg

# 24.2 · Docker Desktop: contenedor SIN red, sin montajes, sin privilegios y con topes
if PROBAR_DOCKER:
    cont = next((e for e in lista24 if e.backend == "docker"), None)
    if cont is None:
        print("Docker no está instalado: salta 24.2")
    elif not cont.available:
        print(f"Docker instalado pero parado ({cont.reason}). Pulsa «Arrancar» en la app o abre Docker Desktop y repite.")
    else:
        try:
            envs24.start(cont); time.sleep(3); envs24.clear_cache()
            c = envs24.find("docker:linux")
            ins = subprocess.run(["docker", "inspect", "-f", "net={{.HostConfig.NetworkMode}} ro={{.HostConfig.ReadonlyRootfs}} mem={{.HostConfig.Memory}} pids={{.HostConfig.PidsLimit}} mounts={{len .Mounts}} priv={{.HostConfig.Privileged}}",
                                  "andromeda-linux"], capture_output=True, text=True).stdout.strip()
            print(ins, "\n  esperado: net=none ro=true mem=2147483648 pids=256 mounts=0 priv=false")
            sin_red = envs24.run_exec(c, ["sh", "-c", "wget -q -T 3 -O- http://example.com >/dev/null 2>&1 && echo CON_RED || echo SIN_RED"])
            print("  red desde el contenedor:", sin_red["output"].strip(), "(esperado SIN_RED)")
            r24["docker"] = {"inspect": ins, "red": sin_red["output"].strip()}
            b = ep24.EnvironmentBroker(); res = b.call(["echo", "hola"], provider="container", timeout=30)
            print("  broker→contenedor:", res["exit_code"], res["output"].strip(), "· registro:", b.history()[0]["argv"])
        except envs24.EnvError as e:
            print("  ❌", e.code, "(container_has_network = contenedor viejo con red: `docker rm -f andromeda-linux` y repite)")
        finally:
            try: envs24.stop(envs24.find("docker:linux"))
            except Exception as e: print("  stop:", e)

# 24.3 · simulador iOS: arranca, ejecuta (simctl spawn) y lo apaga
if PROBAR_IOS:
    sims = [e for e in lista24 if e.backend == "simctl" and e.available]
    if not sims:
        print("Sin simuladores iOS (Xcode > Settings > Components).")
    else:
        s0 = sims[0]; ya = s0.state == "booted"
        try:
            if not ya: envs24.start(s0); time.sleep(8); envs24.clear_cache()
            s1 = envs24.find(s0.id)
            print(s1.label, s1.state, "· exec:", envs24.run_exec(s1, ["uname", "-a"])["output"][:80])
            print("  captura PNG:", len(envs24.screen(s1)), "bytes")
        finally:
            if not ya:
                try: envs24.stop(envs24.find(s0.id))
                except Exception as e: print("  stop:", e)

# 24.4 · seatbelt real: sin red y sin escribir fuera del proyecto
info24 = sb24.detect(); print("aislamiento:", info24.kind, "·", info24.detail)
r24["sandbox"] = info24.kind
tmp24 = Path(tempfile.mkdtemp(prefix="andromeda-env-"))
async def _seat():
    c1, o1, _ = await run_argv(["sh", "-c", "echo dentro > ok.txt && echo escrito"], tmp24, timeout=20)
    c2, o2, _ = await run_argv(["sh", "-c", f"echo fuera > {Path.home()}/andromeda-no-debe-existir.txt && echo ESCRITO || echo DENEGADO"], tmp24, timeout=20)
    c3, o3, _ = await run_argv(["sh", "-c", "curl -s -m 4 -o /dev/null -w '%{http_code}' https://example.com || echo SIN_RED"], tmp24, timeout=20)
    return o1, o2, o3
o1, o2, o3 = asyncio.run(_seat())
print("dentro:", o1.strip(), "| fuera:", o2.strip(), "| red:", o3.strip(), "(seatbelt: escrito / DENEGADO / SIN_RED o 000; en bwrap «ESCRITO» sería sobre un tmpfs privado)")
assert not (Path.home() / "andromeda-no-debe-existir.txt").exists(), "¡se escribió fuera del proyecto!"

# 24.5 · cancelación de árboles de procesos en macOS (grupo de procesos + nietos)
marca = f"andromeda-cancel-{os.getpid()}"
script = f"import subprocess,sys,time\nsubprocess.Popen([sys.executable,'-c','import time;time.sleep(90)  # {marca}'])\ntime.sleep(90)  # {marca}"
def _vivos(): return subprocess.run(["pgrep", "-f", marca], capture_output=True, text=True).stdout.split()
async def _cancelar():
    t = asyncio.ensure_future(run_argv([sys.executable, "-c", script], tmp24, timeout=120))
    for _ in range(60):
        await asyncio.sleep(0.1)
        if len(_vivos()) >= 2: break
    antes = _vivos(); t.cancel()
    try: await t
    except asyncio.CancelledError: pass
    await asyncio.sleep(0.5)
    return antes, _vivos()
antes, despues = asyncio.run(_cancelar())
print(f"cancelación: procesos antes={len(antes)} después={len(despues)} (esperado ≥2 → 0)")
r24["cancelar_macos"] = {"antes": len(antes), "despues": len(despues)}

# 24.6 · LocalProvider: salida acotada (50 MB), límites POSIX y venv del proyecto
prov = ep24.LocalProvider(); lz = ep24.Lease(id="mac", provider="local"); prov.acquire(lz, tmp24)
rss0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
res = prov.run(lz, [sys.executable, "-c", "import sys\nfor _ in range(800): sys.stdout.write('x'*65535+'\\n')"], 60)
rss1 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss        # en macOS son BYTES
print(f"50 MB de salida → retenido {len(res['output'])} car., truncated={res['truncated']}, bytes={res['bytes']}, "
      f"ΔRSS≈{round((rss1 - rss0) / 1048576)} MB (esperado ≪ 50)")
lim = prov.run(lz, [sys.executable, "-c", "import resource as r;print(r.getrlimit(r.RLIMIT_CPU)[0], r.getrlimit(r.RLIMIT_CORE)[0], r.getrlimit(r.RLIMIT_FSIZE)[0])"], 10)
print("RLIMIT CPU/CORE/FSIZE:", lim["output"].strip(), "(esperado 15 0 1073741824). RLIMIT_AS NO se aplica en macOS: la memoria no se limita ahí.")
(tmp24 / "requirements.txt").write_text("")
print("proyecto:", pe24.detect(tmp24)["python"]["manager"], "→ venv:", pe24.create_venv(tmp24))
vv = prov.run(lz, ["sh", "-c", 'echo "$VIRTUAL_ENV"; which python'], 10)
print(vv["output"].strip(), "(deben ser del .venv del proyecto)")
shutil.rmtree(tmp24, ignore_errors=True)

# 24.7 · MLOps: histórico comparable con los resultados REALES del Mac y informe de auditoría
from app.mlops.eval_history import EvalHistory
from app.mlops.registry import ModelRegistry
from app.mlops import report as rep24
d24 = Path(tempfile.mkdtemp(prefix="andromeda-mlops-"))
eh24 = EvalHistory(d24 / "eh.json"); print("evaluaciones ingeridas:", eh24.scan(RAIZ / "eval/results"))
for c in eh24.regressions():
    print("  ⚠", c["model"], [(x["benchmark"], x["from"], x["to"]) for x in c["regressions"]], "digest distinto" if c["digest_changed"] else "")
reg24 = ModelRegistry(d24 / "reg.json")
a24 = reg24.register("gemma3:27b", eval_score=0.9, actor="pau"); reg24.promote(a24["id"], "production", actor="pau")
b24 = reg24.register("gemma3:27b", eval_score=0.6, parent_id=a24["id"], actor="pau")
print("regresión frente a producción:", reg24.regression_vs_production(b24["id"])["regression"], "(esperado True)")
from types import SimpleNamespace
md24 = rep24.to_markdown(rep24.build(SimpleNamespace(model_registry=reg24, eval_history=eh24)))
(LOGS / "24-informe-mlops.md").write_text(md24, encoding="utf-8"); print("informe:", LOGS / "24-informe-mlops.md")
nota("24-env-mlops", **r24)

for n, p in RESUMEN["pasos"].items():
    rc = p.get("rc")
    marca = "✅" if rc == 0 else ("—" if rc is None else "❌")
    print(f"{marca} {n:32} rc={rc} {p.get('segundos', '')}")
guardar()
print(f"\nResumen: {RESUMEN_F.relative_to(RAIZ)}")
print("Dile a Claude: «ya están las pruebas del notebook» (leerá logs/ y eval/results/).")

print("""
PASOS A MANO
1. Documentos (se han abierto solos; están en ~/Andromeda_Files/pruebas-notebook/):
   ruido.docx  → abre sin aviso de reparación; «Ruido ñ 😀», tabla de 3 filas
   gastos.xlsx → hoja Resumen A2 = 3,5 sin #REF!
   tabla.xlsx  → la tabla sale en columnas Mes / Total
   control.pptx → abre sin aviso
   emoji.pdf   → acentos y chino bien; el emoji como cuadro es lo esperado
2. App: «Ya no vivo en Lyon, ahora vivo en Bolonia» → «olvida que vivía en Lyon» → «¿dónde vivo?» = Bolonia.
3. App: edita y guarda ~/Andromeda_Files/pruebas-notebook/cp1252.txt; luego en Terminal:
   xxd ~/Andromeda_Files/pruebas-notebook/cp1252.txt | head -2   (deben verse f1, 80 y 0d0a)
Cuéntale a Claude lo que veas.
""")
