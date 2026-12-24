"""index_bench.py — banco propio de IX-01: 30 preguntas de localización en 3 repositorios, 4+ métodos medidos (G-03, G-10, G-11).

Repositorios (todos locales, sin red): `andromeda` (backend/app del propio repo), `fastapi` (site-packages, Python) y `axios` (lib/ de
frontend/node_modules, JS). La respuesta esperada de cada pregunta se fija A MANO mirando el código con `grep` (NO sale del índice, para que
el banco no sea circular) y `verify_bank()` la recomprueba contra los archivos reales antes de medir (cada archivo esperado debe contener
el identificador).
Particiones: `dev` (9 preguntas, 3 por repositorio) y `test` (21). Los parámetros del mapa NO se ajustaron con ninguna de las dos
(fijados a priori en index_rank.py); se informan por separado para que una futura afinación use solo `dev`.
Métricas por método: acierto visible (un archivo esperado aparece en lo que el modelo LEE), acierto@3 y @10 (por orden de archivo en la
salida), tokens leídos (`index_rank.tokens` = ceil(len/3), cota conservadora) y latencia (mediana de REPS ejecuciones, índice ya construido;
la construcción se informa aparte). Intervalos: Wilson 95 % para proporciones; bootstrap percentil 95 % (2 000 remuestreos, semilla fija)
para tokens y latencia. Con n=30 los intervalos son AMPLIOS: solo se afirma lo que no se solapa.
La recuperación semántica CON embeddings no es medible aquí (sin modelo de embeddings/Ollama): se mide el camino sin vectores de
`project_rag` (troceado + BM25, el fallback real) y se marca el brazo con embeddings como BLOQUEADO.
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import statistics
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from app.code import index_rank
from app.code import index_store as ix

REPS = 3
SITE = "/tmp/venv/lib/python3.12/site-packages"  # nosec B108 (banco manual de desarrollador, solo se ejecuta a mano en Linux/macOS de dev)
TEXT_LINES = 30
BANK_VERSION = "2026-12-07"

# kind: def | callers | config | concept. `ident` (o `terms`) = lo que un modelo extraería de la pregunta; lo reciben TODOS los métodos.
BANK: list[dict] = [
    # ── andromeda (raíz backend/app) ───────────────────────────────────────────────────────────────
    dict(id="A01", repo="andromeda", kind="def", q="¿Dónde se define la clase Retriever?", ident="Retriever", terms=[], expected=["core/rag_retrieval.py"], partition="dev"),
    dict(id="A02", repo="andromeda", kind="def", q="¿Dónde se define _resolve_inside?", ident="_resolve_inside", terms=[], expected=["core/workspace.py"], partition="test"),
    dict(id="A03", repo="andromeda", kind="def", q="¿Dónde se define weighted_rrf?", ident="weighted_rrf", terms=[], expected=["core/rag_retrieval.py"], partition="test"),
    dict(id="A04", repo="andromeda", kind="def", q="¿Dónde se define load_routing?", ident="load_routing", terms=[], expected=["mcp/tool_select.py"], partition="test"),
    dict(id="A05", repo="andromeda", kind="callers", q="¿Qué llama a load_routing?", ident="load_routing", terms=[], expected=["agent/fewshot.py", "agent/tool_prune.py", "mcp/deferred.py", "mcp/mode.py"], partition="dev"),
    dict(id="A06", repo="andromeda", kind="callers", q="¿Qué llama a project_chunks?", ident="project_chunks", terms=[], expected=["agent/rag_tools.py", "core/projects.py", "core/topic_map.py"], partition="test"),
    dict(id="A07", repo="andromeda", kind="callers", q="¿Qué llama a split_chunks?", ident="split_chunks", terms=[], expected=["core/projects.py", "core/project_rag.py"], partition="test"),
    dict(id="A08", repo="andromeda", kind="config", q="¿Dónde se lee la variable de entorno ANDROMEDA_TOOL_DEFER?", ident="ANDROMEDA_TOOL_DEFER", terms=[], expected=["agent/tool_prune.py"], partition="test"),
    dict(id="A09", repo="andromeda", kind="config", q="¿Dónde se declara el flag andromeda_topic_map?", ident="andromeda_topic_map", terms=[], expected=["core/flags.py"], partition="test"),
    dict(id="A10", repo="andromeda", kind="concept", q="¿Dónde se decide que un archivo es secreto y no debe indexarse?", ident="", terms=["secret", "name"], expected=["core/sensitive_paths.py"], partition="test"),
    # ── fastapi (raíz site-packages/fastapi) ───────────────────────────────────────────────────────
    dict(id="F01", repo="fastapi", kind="def", q="¿Dónde se define APIRouter?", ident="APIRouter", terms=[], expected=["routing.py"], partition="dev"),
    dict(id="F02", repo="fastapi", kind="def", q="¿Dónde se define get_openapi?", ident="get_openapi", terms=[], expected=["openapi/utils.py"], partition="test"),
    dict(id="F03", repo="fastapi", kind="def", q="¿Dónde se define solve_dependencies?", ident="solve_dependencies", terms=[], expected=["dependencies/utils.py"], partition="test"),
    dict(id="F04", repo="fastapi", kind="def", q="¿Dónde se define jsonable_encoder?", ident="jsonable_encoder", terms=[], expected=["encoders.py"], partition="test"),
    dict(id="F05", repo="fastapi", kind="def", q="¿Dónde se define HTTPException?", ident="HTTPException", terms=[], expected=["exceptions.py"], partition="test"),
    dict(id="F06", repo="fastapi", kind="callers", q="¿Qué llama a solve_dependencies?", ident="solve_dependencies", terms=[], expected=["routing.py"], partition="dev"),
    dict(id="F07", repo="fastapi", kind="callers", q="¿Qué llama a jsonable_encoder?", ident="jsonable_encoder", terms=[], expected=["routing.py", "openapi/utils.py"], partition="test"),
    dict(id="F08", repo="fastapi", kind="config", q="¿Dónde se configura docs_url por defecto?", ident="docs_url", terms=[], expected=["applications.py"], partition="test"),
    dict(id="F09", repo="fastapi", kind="concept", q="¿Dónde se convierten los errores de validación de la petición en respuesta 422?", ident="", terms=["validation", "exception", "handler"], expected=["exception_handlers.py"], partition="test"),
    dict(id="F10", repo="fastapi", kind="concept", q="¿Dónde está el esquema de seguridad OAuth2 con contraseña y token bearer?", ident="", terms=["oauth2", "password", "bearer"], expected=["security/oauth2.py"], partition="test"),
    # ── axios (raíz frontend/node_modules/axios/lib) ───────────────────────────────────────────────
    dict(id="X01", repo="axios", kind="def", q="¿Dónde se define AxiosError?", ident="AxiosError", terms=[], expected=["core/AxiosError.js"], partition="dev"),
    dict(id="X02", repo="axios", kind="def", q="¿Dónde se define mergeConfig?", ident="mergeConfig", terms=[], expected=["core/mergeConfig.js"], partition="test"),
    dict(id="X03", repo="axios", kind="def", q="¿Dónde se define buildFullPath?", ident="buildFullPath", terms=[], expected=["core/buildFullPath.js"], partition="test"),
    dict(id="X04", repo="axios", kind="def", q="¿Dónde se define composeSignals?", ident="composeSignals", terms=[], expected=["helpers/composeSignals.js"], partition="test"),
    dict(id="X05", repo="axios", kind="callers", q="¿Qué llama a dispatchRequest?", ident="dispatchRequest", terms=[], expected=["core/Axios.js"], partition="dev"),
    dict(id="X06", repo="axios", kind="callers", q="¿Qué llama a settle?", ident="settle", terms=[], expected=["adapters/http.js", "adapters/xhr.js", "adapters/fetch.js"], partition="test"),
    dict(id="X07", repo="axios", kind="callers", q="¿Qué llama a buildFullPath?", ident="buildFullPath", terms=[], expected=["core/Axios.js", "adapters/http.js", "helpers/resolveConfig.js"], partition="test"),
    dict(id="X08", repo="axios", kind="config", q="¿Dónde se define el valor por defecto de maxContentLength?", ident="maxContentLength", terms=[], expected=["defaults/index.js"], partition="test"),
    dict(id="X09", repo="axios", kind="concept", q="¿Dónde se produce el error de tiempo de espera agotado?", ident="", terms=["timeout", "ETIMEDOUT"], expected=["core/AxiosError.js", "adapters/xhr.js", "adapters/http.js", "helpers/composeSignals.js"], partition="test"),
    dict(id="X10", repo="axios", kind="def", q="¿Dónde se define isAbsoluteURL?", ident="isAbsoluteURL", terms=[], expected=["helpers/isAbsoluteURL.js"], partition="test"),
]


def repo_roots(base: Path) -> dict[str, Path]:
    return {"andromeda": base / "backend" / "app", "fastapi": Path(SITE) / "fastapi", "axios": base / "frontend" / "node_modules" / "axios" / "lib"}


# ── utilidades estadísticas ─────────────────────────────────────────────────────────────────────
def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 0.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def boot(xs: list[float], stat=statistics.mean, n: int = 2000) -> tuple[float, float, float]:
    if not xs:
        return 0.0, 0.0, 0.0
    rng = random.Random(7)
    v = sorted(stat([rng.choice(xs) for _ in xs]) for _ in range(n))
    return stat(xs), v[int(0.025 * n)], v[int(0.975 * n) - 1]


# ── verificación independiente del banco ────────────────────────────────────────────────────────
def verify_bank(roots: dict[str, Path]) -> list[str]:
    """Cada archivo esperado existe y contiene el identificador o alguno de los términos (comprobación por texto, sin el índice)."""
    errs = []
    for q in BANK:
        for e in q["expected"]:
            f = roots[q["repo"]] / e
            if not f.is_file():
                errs.append(f"{q['id']}: no existe {e}")
                continue
            txt = f.read_text(encoding="utf-8", errors="replace").lower()
            claves = [q["ident"] + "(", q["ident"] + ".call("] if q["kind"] == "callers" else ([q["ident"]] if q["ident"] else q["terms"])
            if not any(c.lower() in txt for c in claves):
                errs.append(f"{q['id']}: {e} no contiene {claves}")
    return errs


# ── métodos ─────────────────────────────────────────────────────────────────────────────────────
def _walk_code(root: Path):
    ign = ix.Ignore(root)
    stack = [("", root)]
    while stack:
        rel, d = stack.pop()
        for e in sorted(os.scandir(d), key=lambda e: e.name):
            r = f"{rel}/{e.name}" if rel else e.name
            if e.is_dir(follow_symlinks=False):
                if (e.name not in ix.DEFAULT_EXCLUDE_DIRS or ign.forces(r)) and not ign.ignored(r, True):
                    stack.append((r, Path(e.path)))
            elif os.path.splitext(e.name)[1].lower() in ix.LANG_BY_EXT and e.stat().st_size <= ix.MAX_FILE_BYTES:
                yield r, Path(e.path)


def _kw(q: dict) -> list[str]:
    return [q["ident"]] if q["ident"] else list(q["terms"])


def m_texto(root: Path, q: dict, ordenar: bool = True) -> dict:
    """grep: coincidencias con ruta:línea. ident → palabra exacta; términos → subcadena. Ordenado por cobertura (o por ruta, como rg)."""
    kws = _kw(q)
    pats = [re.compile(r"(?<![\w$])" + re.escape(k) + r"(?![\w$])" if q["ident"] else re.escape(k), re.I) for k in kws]
    hallado: dict[str, list] = {}
    cobertura: dict[str, set] = {}
    for rel, p in sorted(_walk_code(root)):
        try:
            ls = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for i, ln in enumerate(ls, 1):
            for pi, rx in enumerate(pats):
                if rx.search(ln):
                    hallado.setdefault(rel, []).append((i, ln))
                    cobertura.setdefault(rel, set()).add(pi)
                    break
    orden = sorted(hallado, key=(lambda f: (-len(cobertura[f]), -len(hallado[f]), f)) if ordenar else (lambda f: f))
    lineas, files = [], []
    for f in orden:
        files.append(f)
        for i, ln in hallado[f][:3 if ordenar else 10**6]:
            if len(lineas) < TEXT_LINES:
                lineas.append(f"{f}:{i}:{' '.join(ln.split())[:160]}")
    texto = "\n".join(lineas) or "(sin coincidencias)"
    vis = [f for f in files if any(l.startswith(f + ":") for l in lineas)]
    return {"files": vis, "text": texto, "found": bool(hallado), "n_files": len(hallado)}


def m_estructural(idx: ix.CodeIndex, q: dict) -> dict:
    from app.execution import code_tools as ct
    if q["kind"] == "callers":
        res = idx.callers(q["ident"], k=400)
        files = list(dict.fromkeys(r["path"] for r in res))
        texto = ct.fmt_refs(idx, res)
    else:
        if q["ident"]:
            res = idx.find_symbols(q["ident"], k=400)
        else:
            por: dict[tuple, int] = {}
            res = []
            for t in q["terms"]:
                for r in idx.find_symbols(t, k=400):
                    k = (r["path"], r["line"])
                    if k not in por:
                        por[k] = 0
                        res.append(r)
                    por[k] += 1
            res.sort(key=lambda r: (-por[(r["path"], r["line"])], not r["exact"], r["path"], r["line"]))
        # una definición exacta primero; el resto por orden del índice
        files = list(dict.fromkeys(r["path"] for r in res))
        texto = ct.fmt_symbols(res)
    vis = [f for f in files if f + ":" in texto]
    return {"files": vis, "text": texto or "(sin resultados)", "found": bool(files), "n_files": len(files)}


def m_mapa(idx: ix.CodeIndex, q: dict, budget: int) -> dict:
    query = " ".join(_kw(q))
    m = index_rank.build_map(idx, query, None, budget)
    return {"files": m["files"], "text": m["text"], "found": bool(m["files"]), "n_files": len(m["files"]), "budget": budget}


def _parse_project_map(lineas: list[str]) -> list[str]:
    """Reconstruye rutas completas del árbol de project_map (sangría de 2 espacios, carpetas con «/»)."""
    pila: list[str] = []
    out = []
    for ln in lineas:
        s = ln.lstrip(" ")
        prof = (len(ln) - len(s)) // 2
        if s.startswith("…"):
            continue
        nombre = s.split(" (vacía)")[0]
        pila = pila[:prof]
        if nombre.endswith("/"):
            pila.append(nombre.rstrip("/"))
        else:
            out.append("/".join([*pila, nombre]))
    return out


def m_project_map(root: Path, budget: int | None, ampliado: bool = False) -> dict:
    from app.code import project_map as pm
    if ampliado:
        m = pm.build(root, max_entradas=100000, max_prof=12)
    else:
        m = pm.build(root)
    lineas = m["lineas"]
    if budget is not None:
        acc, txt = [], 0
        for ln in lineas:
            if txt + len(ln) + 1 > budget * 3:
                break
            acc.append(ln)
            txt += len(ln) + 1
        lineas = acc
    texto = "\n".join(lineas)
    return {"files": _parse_project_map(lineas), "text": texto, "found": bool(lineas), "n_files": len(lineas)}


def m_semantica_bm25(root: Path, q: dict) -> dict:
    """project_rag SIN vectores (el fallback real cuando no hay Ollama): troceado estructural + BM25 (hybrid_rank sin qvec)."""
    from app.memory import project_rag as pr
    chunks = []
    for rel, p in sorted(_walk_code(root)):
        try:
            if p.stat().st_size <= 400_000:
                chunks += pr.split_chunks(rel, p.read_text(encoding="utf-8", errors="replace")[:200_000])
        except OSError:
            continue
    idx = pr.hybrid_rank(chunks, " ".join(_kw(q)), k=pr.MAX_FRAGMENTS)
    texto = "\n\n".join(f"{chunks[i].label()}\n{chunks[i].text}" for i in idx)
    return {"files": list(dict.fromkeys(chunks[i].path for i in idx)), "text": texto or "(sin resultados)", "found": bool(idx), "n_files": len(idx)}


def m_search_files(root: Path, q: dict) -> dict:
    """La herramienta REAL `search_files` del modo Code (BM25 en memoria sobre el workspace)."""
    from app.execution import tools as T
    ctx = SimpleNamespace(workspace=SimpleNamespace(root=root))
    txt = T._search_files(ctx, {"query": " ".join(_kw(q)), "k": 5})
    files = re.findall(r"(?:^|\n\n)([\w./@-]+\.[A-Za-z]+): ", txt)
    return {"files": list(dict.fromkeys(files)), "text": txt, "found": txt.strip() != "(sin coincidencias)", "n_files": len(files)}


def m_find_symbol_actual(root: Path, q: dict) -> dict:
    """`find_symbol` REAL (ast/regex recorriendo archivos) — solo definiciones por nombre."""
    from app.execution import code_tools as ct
    ctx = SimpleNamespace(workspace=SimpleNamespace(root=root))
    nombre = q["ident"] or (q["terms"][0] if q["terms"] else "")
    txt = ct._find_symbol(ctx, {"name": nombre})
    filas = [ln for ln in txt.split("\n") if re.match(r"^\S+:\d+\s", ln)]
    return {"files": list(dict.fromkeys(ln.split(":", 1)[0] for ln in filas)), "text": txt, "found": bool(filas), "n_files": len(filas)}


def m_actual(root: Path, q: dict) -> dict:
    """Modo Code HOY: find_symbol (si hay identificador) y, si no halla nada o no hay, search_files. Tokens = lo leído en ambos pasos."""
    r1 = m_find_symbol_actual(root, q) if q["ident"] and q["kind"] in ("def", "config") else None
    if r1 and r1["found"]:
        return r1
    r2 = m_search_files(root, q)
    if r1:
        r2 = {**r2, "text": r1["text"] + "\n" + r2["text"], "files": list(dict.fromkeys(r1["files"] + r2["files"]))}
    return r2


def m_orden(root: Path, idx: ix.CodeIndex, q: dict, orden: str, semantica: bool = False) -> dict:
    """Política IX-04. orden='ficha': léxico → estructural → semántico; orden='datos': estructural exacto → léxico → semántico.
    El paso semántico (opcional, apagado de serie) es el BM25 de project_rag (sin embeddings). Tokens = suma de lo leído en cada paso."""
    pasos = (["lex", "est"] if orden == "ficha" else ["est", "lex"]) + (["sem"] if semantica else [])
    leido, files, ult = [], [], None
    for p in pasos:
        if p == "lex":
            r = m_texto(root, q)
            ok = r["found"] and r["n_files"] <= 12                  # demasiado ruido (>12 archivos) → se escala al siguiente paso
        elif p == "est":
            r = m_estructural(idx, q)
            ok = r["found"]
        else:
            r = m_semantica_bm25(root, q)
            ok = r["found"]
        leido.append(r["text"])
        for f in r["files"]:
            if f not in files:
                files.append(f)
        ult = r
        if ok:
            break
    return {"files": files, "text": "\n".join(leido), "found": bool(files), "n_files": len(files)}


def m_escalado(idx: ix.CodeIndex, q: dict) -> dict:
    """W3 (8-dic): política REAL de la herramienta `buscar_simbolo`: estructural; si ningún símbolo ES el identificador (X08) se añade
    el texto exacto (`CodeIndex.grep_word`). Para llamadores/términos sin identificador = estructural puro."""
    r = m_estructural(idx, q)
    if not q["ident"]:
        return r
    if q["kind"] == "callers":
        if r["found"]:
            return r                                          # llamadores: escala solo si el índice no encuentra ninguno
    elif r["found"] and not idx.needs_text_escalation(idx.find_symbols(q["ident"], k=400), q["ident"]):
        return r
    hits = idx.grep_word(q["ident"])
    txt = r["text"] + "\n[escalado a texto]\n" + "\n".join(f"{h['path']}:{h['line']}: {h['text']}" for h in hits)
    files = list(r["files"])
    for h in hits:
        if h["path"] not in files:
            files.append(h["path"])
    return {"files": files, "text": txt, "found": bool(files), "n_files": len(files)}


# ── ejecución ───────────────────────────────────────────────────────────────────────────────────
def _medir(fn, reps: int = REPS) -> tuple[dict, float]:
    ts, out = [], None
    for _ in range(reps):
        t = time.perf_counter()
        out = fn()
        ts.append(time.perf_counter() - t)
    return out, statistics.median(ts) * 1000


def _eval(q: dict, out: dict, ms: float) -> dict:
    exp = set(q["expected"])
    fs = out["files"]
    return {"id": q["id"], "repo": q["repo"], "kind": q["kind"], "partition": q["partition"],
            "hit_vis": bool(exp & set(fs)), "hit3": bool(exp & set(fs[:3])), "hit10": bool(exp & set(fs[:10])),
            "tokens": index_rank.tokens(out["text"]), "ms": round(ms, 2), "n_files": out.get("n_files", len(fs)), "first": fs[:3]}


def _metodos(roots, idxs, budget):
    return {
        "texto (rg-like, por cobertura)": lambda q: m_texto(roots[q["repo"]], q),
        "texto (orden de ruta, como rg)": lambda q: m_texto(roots[q["repo"]], q, ordenar=False),
        "estructural (índice)": lambda q: m_estructural(idxs[q["repo"]], q),
        f"mapa PageRank ({budget} tok)": lambda q: m_mapa(idxs[q["repo"]], q, budget),
        f"project_map actual, recortado a {budget} tok": lambda q: m_project_map(roots[q["repo"]], budget),
        "project_map actual (nativo, 60 entradas)": lambda q: m_project_map(roots[q["repo"]], None),
        "semántica actual sin embeddings (project_rag BM25)": lambda q: m_semantica_bm25(roots[q["repo"]], q),
        "search_files real (BM25 del modo Code)": lambda q: m_search_files(roots[q["repo"]], q),
        "MODO CODE HOY (find_symbol→search_files)": lambda q: m_actual(roots[q["repo"]], q),
        "orden ficha: léxico→estructural": lambda q: m_orden(roots[q["repo"]], idxs[q["repo"]], q, "ficha"),
        "orden datos: estructural→léxico": lambda q: m_orden(roots[q["repo"]], idxs[q["repo"]], q, "datos"),
        "orden datos + semántica opcional": lambda q: m_orden(roots[q["repo"]], idxs[q["repo"]], q, "datos", True),
        "estructural con escalado a texto (W3, herramienta real)": lambda q: m_escalado(idxs[q["repo"]], q),
    }


def build_indexes(base: Path, db_dir: Path) -> tuple[dict, dict, dict]:
    roots = repo_roots(base)
    errs = verify_bank(roots)
    if errs:
        raise SystemExit("banco no verificado:\n" + "\n".join(errs))
    db_dir.mkdir(parents=True, exist_ok=True)
    idxs, build = {}, {}
    for n, r in roots.items():
        db = db_dir / f"{n}.db"
        if db.exists():
            db.unlink()
        i = ix.CodeIndex(r, db)
        t = time.perf_counter()
        i.update()
        build[n] = {"seconds": round(time.perf_counter() - t, 3), **i.stats()}
        idxs[n] = i
    return roots, idxs, build


def run_chunk(base: Path, budget: int, m_idx: int, q_from: int, q_to: int, rows_dir: Path, db_dir: Path = Path("/tmp/x1_bench")) -> None:  # nosec B108 (banco manual de desarrollador)
    """Un trozo (método × rango de preguntas) por llamada: el entorno mata los procesos en segundo plano entre llamadas."""
    roots = repo_roots(base)
    idxs = {n: ix.CodeIndex(r, db_dir / f"{n}.db") for n, r in roots.items()}
    nombre, fn = list(_metodos(roots, idxs, budget).items())[m_idx]
    filas = []
    for q in BANK[q_from:q_to]:
        out, ms = _medir(lambda: fn(q))
        filas.append(_eval(q, out, ms))
    rows_dir.mkdir(parents=True, exist_ok=True)
    from app.platform_support.fsutil import atomic_write_json
    atomic_write_json(rows_dir / f"{m_idx:02d}_{q_from:02d}.json", {"method": nombre, "rows": filas}, ensure_ascii=False)


def report(rows_dir: Path, budget: int, build: dict, out_json: Path | None) -> dict:
    res: dict = {"bank_version": BANK_VERSION, "n_questions": len(BANK), "reps": REPS, "budget": budget, "build": build, "methods": {}}
    por: dict[str, list] = {}
    for f in sorted(rows_dir.glob("[0-9]*_*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        por.setdefault(d["method"], []).extend(d["rows"])
    for nombre, filas in por.items():
        filas.sort(key=lambda r: r["id"])
        res["methods"][nombre] = {"rows": filas, "summary": resumen(filas)}
    res["embeddings"] = "BLOQUEADO: sin modelo de embeddings (Ollama) en el entorno; no se mide la recuperación semántica con vectores"
    if out_json:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_json
        atomic_write_json(out_json, res, ensure_ascii=False, indent=1)
    return res


def resumen(filas: list[dict]) -> dict:
    n = len(filas)

    def prop(key, sub=None):
        xs = [f for f in filas if sub is None or sub(f)]
        k = sum(1 for f in xs if f[key])
        lo, hi = wilson(k, len(xs))
        return {"k": k, "n": len(xs), "p": round(k / len(xs), 3) if xs else 0, "ci": [round(lo, 3), round(hi, 3)]}
    tk = boot([f["tokens"] for f in filas])
    lt = boot([f["ms"] for f in filas], statistics.median)
    return {"n": n, "hit_vis": prop("hit_vis"), "hit3": prop("hit3"), "hit10": prop("hit10"),
            "tokens_mean": [round(x, 1) for x in tk], "latency_ms_median": [round(x, 2) for x in lt],
            "by_kind": {k: prop("hit_vis", lambda f, k=k: f["kind"] == k) for k in ("def", "callers", "config", "concept")},
            "by_partition": {p: prop("hit_vis", lambda f, p=p: f["partition"] == p) for p in ("dev", "test")}}


def tabla(res: dict) -> str:
    L = ["| método | acierto visible (IC95) | @3 | @10 | tokens medios (IC95) | latencia mediana ms (IC95) |", "|---|---|---|---|---|---|"]
    for nom, m in res["methods"].items():
        s = m["summary"]
        h = s["hit_vis"]
        L.append(f"| {nom} | {h['k']}/{h['n']} = {h['p']:.2f} [{h['ci'][0]:.2f}, {h['ci'][1]:.2f}] | {s['hit3']['k']} | {s['hit10']['k']} | "
                 f"{s['tokens_mean'][0]:.0f} [{s['tokens_mean'][1]:.0f}, {s['tokens_mean'][2]:.0f}] | "
                 f"{s['latency_ms_median'][0]:.1f} [{s['latency_ms_median'][1]:.1f}, {s['latency_ms_median'][2]:.1f}] |")
    return "\n".join(L)


if __name__ == "__main__":
    # uso: build BASE | chunk BASE M Q0 Q1 | report BASE [salida.json]
    cmd, base = sys.argv[1], Path(sys.argv[2])
    rows = Path("/tmp/x1_rows")  # nosec B108 (banco manual de desarrollador)
    if cmd == "build":
        _r, _i, b = build_indexes(base, Path("/tmp/x1_bench"))  # nosec B108 (banco manual de desarrollador)
        rows.mkdir(parents=True, exist_ok=True)
        for f in rows.glob("*.json"):
            f.unlink()
        from app.platform_support.fsutil import atomic_write_json
        atomic_write_json(rows / "build.json", b)
        print(json.dumps(b))
    elif cmd == "chunk":
        run_chunk(base, 1024, int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]), rows)
    else:
        r = report(rows, 1024, json.loads((rows / "build.json").read_text(encoding="utf-8")), Path(sys.argv[3]) if len(sys.argv) > 3 else None)
        print(tabla(r))
