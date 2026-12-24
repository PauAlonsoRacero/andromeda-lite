#!/usr/bin/env python3
"""Pruebas rápidas sin saltarse ninguna que importe.

  andromeda test fast          solo las pruebas afectadas por lo que ha cambiado desde que pasaron
  andromeda test parallel      toda la batería, repartida entre procesos (--part 2/4 para repartir entre máquinas)
  andromeda test pr            fast + ruff + interfaz + líneas nuevas sin probar (--base <carpeta o rama>)
  andromeda test full          parallel + interfaz + pruebas con navegador
  andromeda test explain       qué falló la última vez, en un bloque por prueba
  andromeda test doctor        tiempo de recogida, pruebas más lentas y cuarentenas

Qué está afectado se sabe midiendo: cada ejecución anota qué código, archivos y carpetas usa cada archivo de pruebas (tests/_turbotest.py).
No hace falta git. La primera vez no hay anotaciones y se ejecuta todo. El estado queda en .turbotest/; borrarlo es seguro.
Límite: un valor calculado una vez por proceso y guardado en caché solo se anota en la primera prueba que lo pidió. Por eso
`fast` es para cada cambio y `full` para antes de entregar."""
from __future__ import annotations

import argparse
import ast
import contextlib
import functools
import gzip
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ESTADO = ROOT / ".turbotest"
FORMATO = 2                                                       # si cambia lo que se guarda, se vuelve a medir desde cero
FUERA = {".git", ".turbotest", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
FUERA_RAIZ = {"build", "dist", "data", "venv", ".venv", ".venv-build", "_to_delete"}              # solo en la raíz: hay código en carpetas llamadas «data»
GLOBALES = ("tests/conftest.py", "tests/_turbotest.py", "pytest.ini", "backend/locks/")          # cambian las reglas de todas las pruebas
PROCESO = ("backend/", "cli/", "scripts/", "config/", "eval/", "desktop.py", "VERSION")          # lo que puede usar un proceso hijo, que no se mide
FRONT = ("frontend/src/", "frontend/test/", "frontend/package", "frontend/vite", "frontend/eslint", "frontend/index.html", "tests/fixtures/", "config/skills/")


# ── huellas ──
def _esqueleto(arbol: ast.Module) -> str:
    """Huella del módulo sin el cuerpo de las funciones: lo que ve quien lo importa y no llama a nada."""
    class Vaciar(ast.NodeTransformer):
        def visit_FunctionDef(self, n):
            n.body = []
            return self.generic_visit(n)
        visit_AsyncFunctionDef = visit_FunctionDef
    return hashlib.sha256(ast.dump(Vaciar().visit(arbol)).encode()).hexdigest()[:16]


def _funciones(arbol: ast.Module) -> dict[str, str]:
    """{«f» o «Clase.metodo»: huella de su cuerpo}. Hay que llamarla antes que a _esqueleto, que vacía el árbol."""
    out: dict[str, str] = {}
    def ver(n, pre):
        for h in ast.iter_child_nodes(n):
            if isinstance(h, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out[pre + h.name] = hashlib.sha256((out.get(pre + h.name, "") + ast.dump(h)).encode()).hexdigest()[:12]
            else:
                ver(h, f"{pre}{h.name}." if isinstance(h, ast.ClassDef) else pre)
    ver(arbol, "")
    return out


def _fuera_de_funciones(n):
    for h in ast.iter_child_nodes(n):
        if not isinstance(h, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            yield h
            yield from _fuera_de_funciones(h)


def _imports(nodos, paquete: str) -> list[str]:
    out = set()
    for n in nodos:
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            partes = paquete.split(".")
            base = ".".join([*(partes[:len(partes) - n.level + 1] if n.level else []), *([n.module] if n.module else [])])
            out |= {base, *(f"{base}.{a.name}" for a in n.names)}
    for m in list(out):                                           # importar a.b.c también ejecuta a y a.b
        while "." in m:
            m = m.rpartition(".")[0]
            out.add(m)
    return sorted(out)


def _modulo(rel: str) -> tuple[str, str]:
    """backend/app/viz/edit.py → («app.viz.edit», «app.viz»)."""
    p = Path(rel.removeprefix("backend/").removeprefix("tests/")).with_suffix("").parts
    if p[-1] == "__init__":
        return ".".join(p[:-1]), ".".join(p[:-1])
    return ".".join(p), ".".join(p[:-1])


def fichas(previas: dict) -> dict:
    """{ruta: [mtime, tamaño, huella, esqueleto, imports, funciones, imports de fuera de las funciones]} de todo el proyecto. Reutiliza las de archivos sin tocar."""
    out = {}
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in FUERA and not (Path(base) == ROOT and (d in FUERA_RAIZ or d.startswith("_ui")))]
        for f in files:
            p = Path(base) / f
            rel = p.relative_to(ROOT).as_posix()
            try:
                st = p.stat()
                v = previas.get(rel)
                if v and v[0] == st.st_mtime_ns and v[1] == st.st_size:
                    out[rel] = v
                    continue
                raw = p.read_bytes()
            except OSError:
                continue
            v = [st.st_mtime_ns, st.st_size, hashlib.sha256(raw).hexdigest()[:16], "", [], {}, []]
            if f.endswith(".py"):
                try:
                    arbol = ast.parse(raw)
                    v[4], v[6] = (_imports(n, _modulo(rel)[1]) for n in (ast.walk(arbol), _fuera_de_funciones(arbol)))
                    v[5] = _funciones(arbol)
                    v[3] = _esqueleto(arbol)
                except (SyntaxError, ValueError):
                    v[3] = v[2]
            out[rel] = v
    return out


@functools.lru_cache(maxsize=None)
def listado(d: str) -> str:
    try:
        return hashlib.sha256("\n".join(sorted(x for x in os.listdir(ROOT / d) if x not in FUERA)).encode()).hexdigest()[:16]
    except OSError:
        return "-"


def leer() -> dict:
    try:
        e = json.loads(gzip.decompress((ESTADO / "estado.json.gz").read_bytes()))
        if e.get("v") == FORMATO:
            return e
    except (OSError, EOFError, ValueError):
        pass
    return {"v": FORMATO, "fichas": {}, "pruebas": {}, "lectores": {}, "fijas": {}, "al_importar": {}, "segundos": {}}


def guardar(e: dict) -> None:
    ESTADO.mkdir(exist_ok=True)
    (ESTADO / ".gitignore").write_text("*\n", encoding="utf-8")
    tmp = ESTADO / "estado.tmp"
    tmp.write_bytes(gzip.compress(json.dumps(e, separators=(",", ":")).encode(), 3))
    tmp.replace(ESTADO / "estado.json.gz")


# ── impacto ──
def huellas(prueba: str, uso: dict, e: dict, fs: dict, por_modulo: dict[str, str], proceso: str) -> dict[str, str]:
    """Todo lo que, si cambia, obliga a repetir este archivo de pruebas → {dependencia: huella}."""
    codigo = {prueba, *uso["py"]}
    for f in uso["fix"]:
        codigo.update(e["fijas"].get(f, ()))
    h = {c: fs[c][2] if c in fs else "-" for c in codigo}
    # Importado sin ejecutar nada suyo: cuenta lo que hay fuera de las funciones y las funciones que él mismo llama al importarse.
    # Se sigue la cadena entera: una constante o un fallo al importar llega a través de cualquier número de módulos.
    vistos, cola = set(codigo), [m for c in codigo if c in fs for m in fs[c][4]]
    while cola:
        c = por_modulo.get(cola.pop())
        if c and c not in vistos:
            vistos.add(c)
            llama = e["al_importar"].get(c, ())
            h["~" + c] = "".join([fs[c][3], *(fs[c][5].get(x, "") for x in llama)])
            cola += [m for m in (fs[c][4] if llama else fs[c][6]) if por_modulo.get(m) not in vistos]
    for c in uso["lee"]:
        h[c] = fs[c][2] if c in fs else "-"
    for datos, lectores in e["lectores"].items():                 # leído una vez y guardado en caché por un módulo que esta prueba ejecuta
        if datos in fs and not codigo.isdisjoint(lectores):
            h[datos] = fs[datos][2]
    for d in uso["dirs"]:
        h[d + "/"] = listado(d)
    if uso.get("lanza"):
        h["(proceso hijo)"] = proceso
    return h


def huella_de(prefijos, fs: dict) -> str:
    return hashlib.sha256("".join(f"{k}{v[2]}" for k, v in sorted(fs.items()) if k.startswith(prefijos)).encode()).hexdigest()[:16]


def pruebas(fs: dict) -> list[str]:
    return sorted(f for f in fs if f.startswith("tests/") and "/" not in f[6:] and f[6:].startswith("test_") and f.endswith(".py"))


def modulos(fs: dict) -> dict[str, str]:
    """{nombre con el que se importa: archivo}. Las pruebas añaden scripts/ y cli/ a sys.path, así que también valen por su nombre suelto."""
    out = {Path(f).stem: f for f in fs if f.startswith(("scripts/", "cli/")) and f.count("/") == 1 and f.endswith(".py")}
    return {**out, **{_modulo(f)[0]: f for f in fs if f.endswith(".py")}}


def afectadas(e: dict, fs: dict) -> dict[str, str]:
    """{archivo de pruebas: motivo}."""
    todas, mod = pruebas(fs), modulos(fs)
    reglas, proceso = huella_de(GLOBALES, fs), huella_de(PROCESO, fs)
    out = {}
    for t in todas:
        p = e["pruebas"].get(t)
        if not p:
            out[t] = "sin datos todavía"
        elif not p.get("ok"):
            out[t] = "falló la última vez"
        elif p.get("reglas") != reglas:
            out[t] = "cambió la configuración de las pruebas"
        else:
            ahora = huellas(t, p["uso"], e, fs, mod, proceso)
            dif = next((k for k in ahora if p["ok"].get(k) != ahora[k]), None) or next((k for k in p["ok"] if k not in ahora), None)
            if dif:
                out[t] = f"cambió {dif.lstrip('~')}"
    return out


# ── ejecución ──
def repartir(archivos: list[str], segundos: dict[str, float], n: int) -> list[list[str]]:
    """De más larga a más corta, cada una a la parte con menos carga. Las que no se han medido cuentan como la media."""
    media = sum(segundos.values()) / len(segundos) if segundos else 1.0
    partes, carga = [[] for _ in range(n)], [0.0] * n
    for f in sorted(archivos, key=lambda f: (-segundos.get(f, media), f)):
        i = carga.index(min(carga))
        partes[i].append(f)
        carga[i] += segundos.get(f, media)
    return partes


def leer_junit(xml: Path) -> dict[str, dict]:
    """{archivo: {seg, n, fallos: [{id, mensaje, donde, detalle}]}}"""
    out: dict[str, dict] = defaultdict(lambda: {"seg": 0.0, "n": 0, "fallos": []})
    for c in ET.parse(xml).getroot().iter("testcase"):            # noqa: S314 — lo acaba de escribir pytest
        partes = (c.get("classname") or "").split(".")
        k = next((i for i, x in enumerate(partes) if x.startswith("test_")), len(partes) - 1)
        if not any(partes):                                       # el archivo no llegó a importarse: pytest solo da su nombre, «tests.test_x»
            partes, k = (c.get("name") or "").split("."), len((c.get("name") or "").split(".")) - 1
        archivo = "/".join(partes[:k + 1]) + ".py"
        r = out[archivo]
        r["seg"] += float(c.get("time") or 0)
        r["n"] += 1
        malo = next((x for x in c if x.tag in ("failure", "error")), None)
        if malo is not None:
            nodo = "::".join([archivo, *partes[k + 1:], c.get("name") or ""]) if c.get("classname") else archivo
            r["fallos"].append({"id": nodo, "mensaje": (malo.get("message") or "").strip()[:600], "detalle": (malo.text or "")[-4000:]})
    return dict(out)


def ejecutar(ids: list[str], a, *, serie: bool = False, medir: bool = True, extra: tuple = ()) -> tuple[int, dict, dict]:
    """Lanza pytest. → (código, resultado por archivo, mapa medido)."""
    with tempfile.TemporaryDirectory(prefix="andromeda-turbo-") as tmp:
        t, xml = Path(tmp), Path(tmp) / "r.xml"
        (t / "ids").write_text("\n".join(ids), encoding="utf-8")                                 # por archivo: Windows limita la línea de órdenes
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--continue-on-collection-errors", f"--junitxml={xml}", "-o", "junit_family=xunit1", *extra]
        if not serie and a.n != "0":
            cmd += ["-n", a.n, "--dist", "worksteal"]
        env = {**os.environ, "PYTHONUTF8": "1", **({"ANDROMEDA_TURBOTEST_OUT": str(t / "mapa")} if medir else {}), **({"ANDROMEDA_TEST_SEED": str(a.seed)} if a.seed else {})}
        r = subprocess.run([*cmd, f"@{t / 'ids'}"], cwd=ROOT, env=env, check=False)
        mapa: dict = {"uso": {}, "lectores": {}, "fijas": {}, "lanza": [], "al_importar": {}}
        for f in (t / "mapa").glob("*.json") if (t / "mapa").is_dir() else ():
            m = json.loads(f.read_text(encoding="utf-8"))
            for k, v in m["uso"].items():
                d = mapa["uso"].setdefault(k, {"py": [], "lee": [], "dirs": [], "fix": []})
                for c in d:
                    d[c] = sorted({*d[c], *v[c]})
            for c in ("lectores", "fijas", "al_importar"):
                for k, v in m[c].items():
                    mapa[c][k] = sorted({*mapa[c].get(k, ()), *v})
            mapa["lanza"] = sorted({*mapa["lanza"], *m["lanza"]})
        return r.returncode, leer_junit(xml) if xml.is_file() else {}, mapa


def quitar_pyc_dudosos(fs) -> None:
    """Python da por bueno un .pyc si coinciden el SEGUNDO y el tamaño: dos ediciones iguales de largas en el mismo segundo (`return 3` →
    `return 2`) ejecutan el código viejo. Se quita solo la caché escrita en el mismo segundo que su archivo."""
    for f in fs:
        if f.endswith(".py"):
            fuente = ROOT / f
            for pyc in (fuente.parent / "__pycache__").glob(f"{fuente.stem}.*.pyc"):
                with contextlib.suppress(OSError):
                    if int(pyc.stat().st_mtime) <= int(fuente.stat().st_mtime):
                        pyc.unlink()


def correr(archivos: list[str], a, e: dict, fs: dict) -> int:
    if not archivos:
        print("Nada que ejecutar: ninguna prueba depende de lo que ha cambiado.")
        return 0
    t0 = time.monotonic()
    quitar_pyc_dudosos(fs)
    rc, res, mapa = ejecutar(archivos, a, medir=hasattr(sys, "monitoring"))
    if not res:
        print("✗ pytest no llegó a ejecutar las pruebas (mira el error de arriba).")
        return 2
    fallos = list({f["id"]: f for r in res.values() for f in r["fallos"]}.values())       # con varios procesos, un archivo que no se importa sale repetido
    if rc and not fallos:
        print(f"✗ pytest terminó con el código {rc} sin decir qué prueba falla (mira el error de arriba).")
        return 2
    inestables: list[str] = []
    if fallos and a.n != "0" and len(fallos) <= 60:               # a la vez y con carga fallan pruebas de tiempo: se repiten una a una, y se dice
        print(f"\n{len(fallos)} fallo(s). Se repiten solos, sin otras pruebas a la vez…")
        _, solo, _ = ejecutar([f["id"] for f in fallos], a, serie=True, medir=False)
        siguen = {f["id"] for r in solo.values() for f in r["fallos"]}
        repetidas = sum(r["n"] for r in solo.values())
        if repetidas >= len(fallos):                              # si no se han podido repetir todos, no se perdona ninguno
            inestables = [f["id"] for f in fallos if f["id"] not in siguen]
            fallos = [f for f in fallos if f["id"] in siguen]
    # Estado: cada archivo que pasa entero guarda las huellas de lo que usó. Las huellas son las de ANTES de ejecutar.
    for c in ("lectores", "fijas", "al_importar"):
        for k, v in mapa[c].items():
            e[c][k] = sorted({*e[c].get(k, ()), *v})
    mod, malos = modulos(fs), {f["id"].split("::")[0] for f in fallos}
    reglas, proceso = huella_de(GLOBALES, fs), huella_de(PROCESO, fs)
    for t in archivos:
        uso = {**(mapa["uso"].get(t) or {"py": [], "lee": [], "dirs": [], "fix": []}), "lanza": t in mapa["lanza"]}
        medido = bool(mapa["uso"]) and (t in res or rc in (0, 1))
        e["pruebas"][t] = {"uso": uso, "reglas": reglas, "ok": huellas(t, uso, e, fs, mod, proceso) if medido and t not in malos else None}
        if t in res:
            e["segundos"][t] = round(res[t]["seg"], 2)
    e["fichas"] = fs
    guardar(e)
    (ESTADO / "ultima.json").write_text(json.dumps({"fallos": fallos, "inestables": inestables, "cuando": time.strftime("%Y-%m-%d %H:%M")}, ensure_ascii=False), encoding="utf-8")
    n = sum(r["n"] for r in res.values())
    print(f"\n{n} pruebas de {len(archivos)} archivos en {time.monotonic() - t0:.0f} s · {len(fallos)} fallan" + (f" · {len(inestables)} solo fallan con carga:" if inestables else ""))
    for i in inestables:
        print(f"  inestable  {i}")
    if fallos:
        print("Detalle: andromeda test explain")
    return int(bool(fallos))


def interfaz(e: dict, fs: dict, *, siempre: bool) -> int:
    h = huella_de(FRONT, fs)
    if not siempre and e.get("interfaz") == h:
        print("Interfaz: sin cambios desde que pasó.")
        return 0
    npm = shutil.which("npm")
    if not npm or not (ROOT / "frontend/node_modules").is_dir():
        print("✗ Interfaz sin comprobar: falta npm o `npm ci` en frontend/.")
        return 1
    for orden in ("lint", "test"):
        if subprocess.run([npm, "run", "--silent", orden], cwd=ROOT / "frontend", check=False).returncode:
            print(f"✗ Interfaz: falla `npm run {orden}`.")
            return 1
    e["interfaz"] = h
    guardar(e)
    return 0


# ── líneas nuevas sin probar ──
def lineas_nuevas(base: str) -> dict[str, set[int]]:
    """Líneas de backend/app añadidas o cambiadas respecto a otra carpeta del proyecto o a una rama de git."""
    import difflib
    otra, out = Path(base).expanduser(), {}
    es_carpeta = otra.is_dir()
    if not es_carpeta and subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"], cwd=ROOT, capture_output=True, check=False).returncode:
        raise SystemExit(f"✗ --base «{base}» no es una carpeta ni una rama")
    for p in (ROOT / "backend/app").rglob("*.py"):
        rel, nuevo = p.relative_to(ROOT).as_posix(), p.read_text(encoding="utf-8").splitlines()
        if es_carpeta:
            viejo = (otra / rel).read_text(encoding="utf-8").splitlines() if (otra / rel).is_file() else []
        else:
            r = subprocess.run(["git", "show", f"{base}:{rel}"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=False)
            viejo = r.stdout.splitlines() if not r.returncode else []
        if viejo != nuevo:
            n = {j + 1 for op, _, _, j1, j2 in difflib.SequenceMatcher(None, viejo, nuevo, autojunk=False).get_opcodes() if op != "equal" for j in range(j1, j2)}
            if n:
                out[rel] = n
    return out


def cobertura(a, e: dict, archivos: list[str]) -> int:
    nuevas = lineas_nuevas(a.base)
    if not nuevas:
        print("Sin líneas nuevas en backend/app.")
        return 0
    usan = [t for t in archivos if set(e["pruebas"].get(t, {}).get("uso", {}).get("py", ())) & set(nuevas)]
    if not usan:
        print("✗ Ninguna prueba ejecuta las líneas nuevas.")
        return 1
    with tempfile.TemporaryDirectory(prefix="andromeda-cov-") as tmp:
        j = Path(tmp) / "c.json"
        ejecutar(usan, a, medir=False, extra=("--cov=app", f"--cov-report=json:{j}", "--cov-report="))
        (ROOT / ".coverage").unlink(missing_ok=True)
        if not j.is_file():
            print("✗ No hay datos de cobertura (¿falta pytest-cov?).")
            return 1
        datos = {Path(k).as_posix().removeprefix(ROOT.as_posix() + "/"): v for k, v in json.loads(j.read_text(encoding="utf-8"))["files"].items()}
    total = hechas = 0
    for rel, n in sorted(nuevas.items()):
        d = datos.get(rel) or datos.get(rel.removeprefix("backend/")) or {"executed_lines": [], "missing_lines": []}
        si, no = n & set(d["executed_lines"]), n & set(d["missing_lines"])
        total, hechas = total + len(si) + len(no), hechas + len(si)
        if no:
            print(f"  {rel}: {len(no)} sin probar ({', '.join(map(str, sorted(no)[:12]))}{'…' if len(no) > 12 else ''})")
    pct = 100 * hechas / total if total else 100
    print(f"Líneas nuevas probadas: {hechas}/{total} ({pct:.0f} %, mínimo {a.min_cov} %)")
    return int(pct < a.min_cov)


# ── informes ──
def explain() -> int:
    try:
        u = json.loads((ESTADO / "ultima.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("Aún no hay ninguna ejecución de `andromeda test`.")
        return 1
    if not u["fallos"]:
        print(f"La última ejecución ({u['cuando']}) pasó entera.")
        return 0
    for f in u["fallos"]:
        lugares = re.findall(r"^((?:backend|cli|scripts|tests|desktop)[\w/.-]*\.py):(\d+)", f["detalle"], re.M)
        propio = next((x for x in reversed(lugares) if not x[0].startswith("tests/")), lugares[-1] if lugares else None)
        print(f"── {f['id']}\n   Error: {f['mensaje'].splitlines()[0] if f['mensaje'] else '(sin mensaje)'}")
        if propio:
            print(f"   Dónde: {propio[0]}:{propio[1]}")
            try:
                print("          " + (ROOT / propio[0]).read_text(encoding="utf-8").splitlines()[int(propio[1]) - 1].strip()[:160])
            except (OSError, IndexError):
                pass
        print(f'   Repetir: python -m pytest "{f["id"]}"\n')
    print(f"{len(u['fallos'])} fallo(s), {u['cuando']}")
    return 0


def doctor() -> int:
    e = leer()
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=False)
    print(f"Recogida: {(r.stdout.strip().splitlines() or ['?'])[-1]} ({time.monotonic() - t0:.1f} s)")
    if r.returncode not in (0, 5):
        print((r.stdout + r.stderr)[-1500:])
    seg = e["segundos"]
    if seg:
        print(f"Trabajo total medido: {sum(seg.values()) / 60:.1f} min en {len(seg)} archivos. Los más lentos:")
        for f, s in sorted(seg.items(), key=lambda x: -x[1])[:10]:
            print(f"  {s:6.1f} s  {f}")
    sin_medir = [t for t, p in e["pruebas"].items() if p["uso"].get("lanza")]
    if sin_medir:
        print(f"{len(sin_medir)} archivos lanzan otro proceso de Python y se repiten con cualquier cambio en el código.")
    marcas = [(p.relative_to(ROOT).as_posix(), m[1]) for p in (ROOT / "tests").glob("test_*.py") for m in re.finditer(r"^@pytest\.mark\.quarantine\(.*?until=[\"']([\d-]+)", p.read_text(encoding="utf-8"), re.M)]
    print(f"En cuarentena: {len(marcas)}")
    for f, hasta in sorted(marcas, key=lambda x: x[1]):
        print(f"  hasta {hasta}  {f}" + ("  (caducada: vuelve a bloquear)" if hasta < time.strftime("%Y-%m-%d") else ""))
    return int(r.returncode not in (0, 5))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="andromeda test", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("modo", choices=["fast", "parallel", "pr", "full", "explain", "doctor"])
    ap.add_argument("-n", default="auto", help="procesos (auto; 0 = en serie)")
    ap.add_argument("--list", action="store_true", help="fast: enseña qué ejecutaría y por qué, sin ejecutarlo")
    ap.add_argument("--part", metavar="I/N", help="parallel: solo esta parte, equilibrada por duración")
    ap.add_argument("--seed", type=int, help="orden al azar reproducible con este número")
    ap.add_argument("--base", help="pr: carpeta o rama con la que comparar las líneas nuevas")
    ap.add_argument("--min-cov", type=int, default=80, help="pr: porcentaje mínimo de líneas nuevas probadas (80)")
    a = ap.parse_args(argv)
    if a.modo in ("explain", "doctor"):
        return {"explain": explain, "doctor": doctor}[a.modo]()
    e = leer()
    fs = fichas(e["fichas"])
    if a.modo in ("fast", "pr"):
        por = afectadas(e, fs)
        print(f"{len(por)} de {len(pruebas(fs))} archivos de pruebas afectados.")
        motivos = defaultdict(list)
        for t, m in por.items():
            motivos[m].append(t)
        for m, ts in sorted(motivos.items(), key=lambda x: -len(x[1]))[:None if a.list else 8]:
            print(f"  {len(ts):4d}  {m}" + ("".join(f"\n          {t}" for t in ts) if a.list else ""))
        if a.list:
            return 0
        rc = correr(sorted(por), a, e, fs)
        if a.modo == "pr":
            rc |= subprocess.run([sys.executable, "-m", "ruff", "check", "backend", "tests", "scripts", "cli", "desktop.py"], cwd=ROOT, check=False).returncode
            rc |= interfaz(e, fs, siempre=False)
            if a.base:
                rc |= cobertura(a, e, pruebas(fs))
        return int(bool(rc))
    todas = pruebas(fs)
    if a.part:
        m = re.fullmatch(r"(\d+)/(\d+)", a.part)
        if not m or not 1 <= int(m[1]) <= int(m[2]) <= 64:
            ap.error("--part va como 2/4")
        todas = sorted(repartir(todas, e["segundos"], int(m[2]))[int(m[1]) - 1])
    rc = correr(todas, a, e, fs)
    if a.modo == "full":
        rc |= interfaz(e, fs, siempre=True)
        if importlib.util.find_spec("playwright") is None:
            print("Navegador: SIN PROBAR (falta Playwright para Python).")
        else:
            rc |= ejecutar(["tests"], a, medir=False, extra=("-m", "e2e"))[0]
    return int(bool(rc))


if __name__ == "__main__":
    sys.exit(main())
