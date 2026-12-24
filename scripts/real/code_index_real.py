#!/usr/bin/env python3
"""code_index_real (R3): mide el índice de código (IX-01..04) con EMBEDDINGS REALES de Ollama para la recuperación semántica de `project_rag`.

Reutiliza el banco de 30 preguntas de `backend/app/code/index_bench.py` (3 repos) y añade 20 preguntas CONCEPTUALES nuevas (sin identificador).
Métodos: texto, estructural, mapa PageRank, semántica sin vectores (BM25), semántica REAL (hybrid_rank con coseno), semántica real pura (solo coseno),
y combinados (estructural+semántica; escalado W3+semántica). Por método y tipo de pregunta: acierto visible (IC95 Wilson), @3, tokens leídos y latencia
(bootstrap IC95). Decide con reglas simples si la semántica aporta sobre identificadores/configuración y recomienda qué hacer con ANDROMEDA_CODE_INDEX.

Con --fake los embeddings son hashing de palabras (NO son datos reales: solo valida la tubería). Sin modelo de embeddings en Ollama sale con código 2
(`ollama pull nomic-embed-text`).

Uso: python -m scripts.real.code_index_real --out DIR [--embed-model nomic-embed-text] [--profile quick|full] [--repos fastapi,axios,andromeda] [--fake]
"""
from __future__ import annotations

import hashlib
import importlib.util
import math
import os
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path

from scripts.real import rt

MODULE = {"name": "code_index_real", "profiles": ["quick", "full"], "needs": ["ollama"], "est_minutes": {"quick": 8, "full": 35},
          "help": "Índice de código con embeddings reales: 50 preguntas, 7+ métodos, decide si la semántica aporta y qué hacer con ANDROMEDA_CODE_INDEX."}

# 20 preguntas conceptuales nuevas (sin identificador). `terms` = lo que un modelo extraería de la pregunta; `expected` verificado por texto.
BANK_NEW: list[dict] = [
    dict(id="C01", repo="andromeda", kind="concept", q="¿Dónde se calcula la huella que detecta que una herramienta MCP cambió su descripción tras aprobarla?", ident="", terms=["fingerprint", "sha256"], expected=["mcp/fingerprint.py"], partition="new"),
    dict(id="C02", repo="andromeda", kind="concept", q="¿Dónde se detectan instrucciones dirigidas a un asistente dentro de un texto externo?", ident="", terms=["inyección", "instrucciones"], expected=["core/pi_probe.py"], partition="new"),
    dict(id="C03", repo="andromeda", kind="concept", q="¿Dónde se recorta la salida enorme de una herramienta y se guarda el resto en un archivo?", ident="", terms=["spill", "tool-output"], expected=["mcp/spill.py"], partition="new"),
    dict(id="C04", repo="andromeda", kind="concept", q="¿Dónde se extrae un paquete ZIP rechazando rutas con .. y enlaces simbólicos?", ident="", terms=["zip", "extract"], expected=["core/install_quarantine.py"], partition="new"),
    dict(id="C05", repo="andromeda", kind="concept", q="¿Dónde se mide cuántos tokens siempre activos cuesta un plugin instalado?", ident="", terms=["tokens_always", "plugin"], expected=["core/installed_cost.py"], partition="new"),
    dict(id="C06", repo="andromeda", kind="concept", q="¿Dónde se impide que el agente escriba fuera de la carpeta del proyecto?", ident="", terms=["workspace", "fuera"], expected=["core/workspace.py"], partition="new"),
    dict(id="C07", repo="andromeda", kind="concept", q="¿Dónde se define el modo de permisos que acepta ediciones sin preguntar?", ident="", terms=["accept_edits", "mode"], expected=["agent/permissions.py"], partition="new"),
    dict(id="C08", repo="andromeda", kind="concept", q="¿Dónde se guarda qué conectores MCP ha activado la persona?", ident="", terms=["mcp_state", "enabled"], expected=["mcp/state.py"], partition="new"),
    dict(id="C09", repo="andromeda", kind="concept", q="¿Dónde se aísla la ejecución de comandos del agente con bubblewrap o seatbelt?", ident="", terms=["bubblewrap", "seatbelt"], expected=["agent/sandbox.py", "mcp/cli_runner.py"], partition="new"),
    dict(id="C10", repo="andromeda", kind="concept", q="¿Dónde se gestionan los trabajos del agente en curso y sus aprobaciones pendientes?", ident="", terms=["job", "approval"], expected=["agent/jobs.py"], partition="new"),
    dict(id="C11", repo="andromeda", kind="concept", q="¿Dónde se arranca llama-server con una plantilla segura de argumentos?", ident="", terms=["llama-server", "argv"], expected=["core/llamacpp_manager.py", "core/llamacpp_policy.py"], partition="new"),
    dict(id="C12", repo="andromeda", kind="concept", q="¿Dónde se prueba si el backend de inferencia soporta logprobs y llamadas a herramientas?", ident="", terms=["logprobs", "probe"], expected=["core/backend_probes.py"], partition="new"),
    dict(id="C13", repo="andromeda", kind="concept", q="¿Dónde se decide si el catálogo de plugins cambió en disco y hay que recargarlo?", ident="", terms=["signature", "catalog"], expected=["plugins.py"], partition="new"),
    dict(id="C14", repo="andromeda", kind="concept", q="¿Dónde se ajusta el mapa del repositorio a un presupuesto de tokens?", ident="", terms=["budget", "pagerank"], expected=["code/index_rank.py"], partition="new"),
    dict(id="C15", repo="fastapi", kind="concept", q="¿Dónde se convierten las excepciones HTTP en respuestas JSON por defecto?", ident="", terms=["http_exception_handler", "JSONResponse"], expected=["exception_handlers.py"], partition="new"),
    dict(id="C16", repo="fastapi", kind="concept", q="¿Dónde se declaran los parámetros de consulta con validación?", ident="", terms=["Query", "query"], expected=["params.py", "param_functions.py"], partition="new"),
    dict(id="C17", repo="fastapi", kind="concept", q="¿Dónde se sirven archivos estáticos desde una carpeta?", ident="", terms=["static", "files"], expected=["staticfiles.py"], partition="new"),
    dict(id="C18", repo="axios", kind="concept", q="¿Dónde se cancelan las peticiones con un token o una señal de aborto?", ident="", terms=["cancel", "abort"], expected=["cancel/CancelToken.js", "cancel/CanceledError.js", "helpers/composeSignals.js"], partition="new"),
    dict(id="C19", repo="axios", kind="concept", q="¿Dónde se transforma el cuerpo de la petición a JSON?", ident="", terms=["transformRequest", "JSON"], expected=["defaults/index.js"], partition="new"),
    dict(id="C20", repo="axios", kind="concept", q="¿Dónde se aplican los interceptores de petición y respuesta?", ident="", terms=["interceptors", "interceptor"], expected=["core/Axios.js", "core/InterceptorManager.js"], partition="new"),
]


# ─────────────── embeddings ───────────────
class Embedder:
    def __init__(self, client: rt.Ollama | None, model: str, fake: bool, cache_path: Path | None = None):
        self.client, self.model, self.fake = client, model, fake
        self.cache: dict[str, list[float]] = {}
        self.cache_path = cache_path
        self.calls, self.ms_total, self.chars = 0, 0.0, 0
        if cache_path and cache_path.exists():
            import pickle
            try:
                self.cache = pickle.loads(cache_path.read_bytes())
            except Exception:                                              # noqa: BLE001
                self.cache = {}

    def save(self) -> None:
        if self.cache_path and not self.fake:
            import pickle
            self.cache_path.write_bytes(pickle.dumps(self.cache))

    @staticmethod
    def _hash_vec(text: str, dim: int = 128) -> list[float]:
        v = [0.0] * dim
        for w in re.findall(r"[a-záéíóúñ_]{3,}", text.lower()):
            h = int(hashlib.md5(w.encode()).hexdigest()[:8], 16)
            v[h % dim] += 1.0 if (h >> 8) & 1 else -1.0 if False else 1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    def embed(self, texts: list[str], batch: int = 32) -> list[list[float]]:
        out: list[list[float] | None] = [None] * len(texts)
        todo: list[int] = []
        for i, t in enumerate(texts):
            k = hashlib.sha1((self.model + "\0" + t).encode()).hexdigest()
            if k in self.cache:
                out[i] = self.cache[k]
            else:
                todo.append(i)
        for s in range(0, len(todo), batch):
            idx = todo[s:s + batch]
            chunk = [texts[i][:2000] for i in idx]
            t0 = time.perf_counter()
            vecs = [self._hash_vec(t) for t in chunk] if self.fake else self.client.embed(self.model, chunk)
            self.ms_total += (time.perf_counter() - t0) * 1000
            self.calls += 1
            self.chars += sum(len(t) for t in chunk)
            if len(vecs) != len(idx):
                raise RuntimeError(f"Ollama devolvió {len(vecs)} embeddings para {len(idx)} textos")
            for i, v in zip(idx, vecs, strict=False):
                self.cache[hashlib.sha1((self.model + "\0" + texts[i]).encode()).hexdigest()] = v
                out[i] = v
        return out                                                         # type: ignore[return-value]


def detect_embed_model(client: rt.Ollama, wanted: str | None) -> str | None:
    names = [m.get("name") for m in client.tags() if m.get("name")]
    if wanted:
        return wanted if any(n == wanted or n.split(":")[0] == wanted for n in names) else None
    for pref in ("nomic-embed-text", "bge-m3", "mxbai-embed-large", "all-minilm", "snowflake-arctic-embed"):
        for n in names:
            if n.startswith(pref):
                return n
    for n in names:
        if any(k in n.lower() for k in ("embed", "bge", "nomic", "minilm")):
            return n
    return None


# ─────────────── métodos semánticos ───────────────
class SemRepo:
    """Troceado (el de project_rag) y vectores de un repositorio, calculados una vez."""

    def __init__(self, root: Path, emb: Embedder):
        from app.code import index_bench as ib
        from app.core import project_rag as pr
        self.pr = pr
        self.chunks = []
        for rel, p in sorted(ib._walk_code(root)):
            try:
                if p.stat().st_size <= 400_000:
                    self.chunks += pr.split_chunks(rel, p.read_text(encoding="utf-8", errors="replace")[:200_000])
            except OSError:
                continue
        t0 = time.perf_counter()
        self.vecs = emb.embed([f"{c.path}\n{c.title}\n{c.text}" for c in self.chunks])
        self.embed_s = time.perf_counter() - t0
        self.emb = emb


def _fmt(sr: SemRepo, idx: list[int]) -> dict:
    texto = "\n\n".join(f"{sr.chunks[i].label()}\n{sr.chunks[i].text}" for i in idx)
    return {"files": list(dict.fromkeys(sr.chunks[i].path for i in idx)), "text": texto or "(sin resultados)", "found": bool(idx), "n_files": len(idx)}


def m_sem_real(sr: SemRepo, q: dict, kw: list[str], k: int) -> dict:
    qv = sr.emb.embed([q["q"]])[0]
    idx = sr.pr.hybrid_rank(sr.chunks, " ".join(kw), qvec=qv, vecs=sr.vecs, k=k)
    return _fmt(sr, idx)


def m_sem_pura(sr: SemRepo, q: dict, k: int) -> dict:
    qv = sr.emb.embed([q["q"]])[0]
    sc = sorted(((i, c) for i, v in enumerate(sr.vecs) if (c := sr.pr._cos(qv, v)) is not None), key=lambda x: -x[1])
    return _fmt(sr, [i for i, _ in sc[:k]])


def m_combo_est_sem(ib, idx, sr: SemRepo, q: dict, kw: list[str], k: int) -> dict:
    a = ib.m_estructural(idx, q)
    b = m_sem_real(sr, q, kw, k)
    files = list(dict.fromkeys(a["files"] + b["files"]))
    return {"files": files, "text": a["text"] + "\n" + b["text"], "found": bool(files), "n_files": len(files)}


def m_combo_escalado(ib, idx, sr: SemRepo, q: dict, kw: list[str], k: int) -> dict:
    """W3 y, solo si no hay identificador o no halló nada, la semántica real."""
    a = ib.m_escalado(idx, q)
    if q["ident"] and a["found"]:
        return a
    b = m_sem_real(sr, q, kw, k)
    files = list(dict.fromkeys(a["files"] + b["files"]))
    return {"files": files, "text": a["text"] + "\n" + b["text"], "found": bool(files), "n_files": len(files)}


# ─────────────── ejecución ───────────────
def verify_new(roots: dict[str, Path]) -> list[str]:
    errs = []
    for q in BANK_NEW:
        if q["repo"] not in roots:
            continue
        for e in q["expected"]:
            f = roots[q["repo"]] / e
            if not f.is_file():
                errs.append(f"{q['id']}: no existe {e} (¿otra versión del repositorio?)")
                continue
            txt = f.read_text(encoding="utf-8", errors="replace").lower()
            if not any(t.lower() in txt for t in q["terms"]):
                errs.append(f"{q['id']}: {e} no contiene {q['terms']}")
    return errs


def locate_repos(base: Path, want: list[str], site: str | None) -> tuple[dict[str, Path], dict[str, str]]:
    from app.code import index_bench as ib
    skipped: dict[str, str] = {}
    if site:
        ib.SITE = site
    else:
        spec = importlib.util.find_spec("fastapi")
        if spec and spec.origin:
            ib.SITE = str(Path(spec.origin).parent.parent)
    roots = ib.repo_roots(base)
    out = {}
    for n in want:
        if n not in roots:
            skipped[n] = "repo desconocido"
        elif not roots[n].is_dir():
            skipped[n] = f"no existe {roots[n]}" + (" (instala el frontend: npm ci)" if n == "axios" else "")
        else:
            out[n] = roots[n]
    return out, skipped


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m scripts.real.code_index_real", description=MODULE["help"])
    rt.add_common_args(ap)
    ap.add_argument("--embed-model", default=None)
    ap.add_argument("--repos", default=None, help="def.: quick=fastapi,axios · full=andromeda,fastapi,axios")
    ap.add_argument("--site-packages", default=None, help="carpeta site-packages donde está fastapi (def.: la del Python actual)")
    ap.add_argument("--embed-cache", default=None, help="archivo pickle para reutilizar embeddings entre ejecuciones")
    ap.add_argument("--k", type=int, default=8, help="fragmentos devueltos por la semántica (def. 8 = MAX_FRAGMENTS)")
    a = ap.parse_args(argv)
    env = rt.Env(a)
    try:
        client = env.client
        if a.fake:
            model = "hash-bow-128 (FAKE)"
        else:
            try:
                ver = client.version()
            except rt.OllamaError as e:
                print(f"[code_index_real] ERROR de entorno: no hay Ollama en {env.base} ({e}).", file=sys.stderr)
                return 2
            model = detect_embed_model(client, a.embed_model)
            if not model:
                print("[code_index_real] ERROR de entorno: no hay modelo de embeddings. Ejecuta: ollama pull nomic-embed-text", file=sys.stderr)
                return 2
        from app.code import index_bench as ib
        from app.code import index_store as ix
        base = rt.ROOT
        want = (a.repos.split(",") if a.repos else ["fastapi", "axios"] if a.profile == "quick" else ["andromeda", "fastapi", "axios"])
        roots, skipped = locate_repos(base, want, a.site_packages)
        if not roots:
            print(f"[code_index_real] ERROR: ningún repositorio disponible: {skipped}", file=sys.stderr)
            return 2
        bank = [q for q in ib.BANK + BANK_NEW if q["repo"] in roots]
        errs = [e for e in ib.verify_bank({k: v for k, v in roots.items()}) if e.split(":")[0] in {q["id"] for q in bank}] if False else []
        sub = {q["id"] for q in bank}
        errs = [e for e in ib.verify_bank(ib.repo_roots(base)) if e.split(":")[0] in sub] + verify_new(roots)
        with rt.Run(MODULE["name"], a.out, a.fake, seed=a.seed) as run:
            run.meta(client if not a.fake else None, perfil=a.profile, modelo_embeddings=model, repos=list(roots), saltados=skipped)
            for e in errs:
                run.finding("aviso", f"banco no verificado en esta versión del repo: {e}")
            bad_ids = {e.split(":")[0] for e in errs}
            bank = [q for q in bank if q["id"] not in bad_ids]
            cache = Path(a.embed_cache) if a.embed_cache else None
            emb = Embedder(client, model, a.fake, cache)
            dbdir = Path(tempfile.mkdtemp(prefix="cir_", dir=os.environ.get("TMPDIR") or None))
            idxs, sems, build = {}, {}, {}
            for n, r in roots.items():
                i = ix.CodeIndex(r, dbdir / f"{n}.db")
                t0 = time.perf_counter()
                i.update()
                build[n] = {"seconds": round(time.perf_counter() - t0, 3), **i.stats()}
                idxs[n] = i
                t0 = time.perf_counter()
                sems[n] = SemRepo(r, emb)
                build[n].update(chunks=len(sems[n].chunks), embed_s=round(sems[n].embed_s, 1), embed_chunks_per_s=round(len(sems[n].chunks) / max(0.001, sems[n].embed_s), 1))
                emb.save()
            run.summary({"indices": build, "preguntas": len(bank), "modelo_embeddings": model, "embeddings_reales": not a.fake})
            budget = 1024
            K = a.k
            kw = lambda q: ib._kw(q)                                      # noqa: E731
            methods = {
                "texto (rg-like, por cobertura)": lambda q: ib.m_texto(roots[q["repo"]], q),
                "estructural (índice)": lambda q: ib.m_estructural(idxs[q["repo"]], q),
                f"mapa PageRank ({budget} tok)": lambda q: ib.m_mapa(idxs[q["repo"]], q, budget),
                "estructural con escalado a texto (W3)": lambda q: ib.m_escalado(idxs[q["repo"]], q),
                "semántica SIN vectores (BM25, hoy sin Ollama)": lambda q: ib.m_semantica_bm25(roots[q["repo"]], q),
                "semántica REAL (hybrid_rank BM25+coseno)": lambda q: m_sem_real(sems[q["repo"]], q, kw(q), K),
                "semántica real PURA (solo coseno)": lambda q: m_sem_pura(sems[q["repo"]], q, K),
                "combinado: estructural + semántica real": lambda q: m_combo_est_sem(ib, idxs[q["repo"]], sems[q["repo"]], q, kw(q), K),
                "combinado: W3 + semántica real si no hay identificador": lambda q: m_combo_escalado(ib, idxs[q["repo"]], sems[q["repo"]], q, kw(q), K),
            }
            reps = 3 if a.profile == "full" else 1
            rows: dict[str, list[dict]] = {m: [] for m in methods}
            for mname, fn in methods.items():
                for q in bank:
                    out, ms = ib._medir(lambda: fn(q), reps)
                    ev = ib._eval(q, out, ms)
                    rows[mname].append(ev)
                    run.case(f"{q['id']}|{mname}", ok=ev["hit_vis"], metrics={"hit3": int(ev["hit3"]), "hit10": int(ev["hit10"]), "tokens": ev["tokens"], "ms": ev["ms"]},
                             detail=f"{q['q']} -> primeros={ev['first']} esperado={q['expected']}", raw=out["text"][:4000],
                             tags={"group": mname, "method": mname, "kind": q["kind"], "repo": q["repo"], "partition": q["partition"]})
            run.summary({"embed_llamadas": emb.calls, "embed_ms_medio_por_llamada": emb.ms_total / max(1, emb.calls)})
            analyze(run, rows, bank, ib, a.fake)
        nf = sum(1 for c in run.cases if c["ok"] is False)
        print(f"[code_index_real] {len(run.cases)} casos -> {run.out / 'code_index_real.md'}")
        return 0
    finally:
        env.close()


def _paired(rows: dict[str, list[dict]], m1: str, m2: str, sub) -> tuple[int, int, int, tuple[float, float]]:
    """(solo m1, solo m2, n, IC95 bootstrap de la diferencia de acierto m1-m2) sobre preguntas emparejadas."""
    a = {r["id"]: r for r in rows[m1] if sub(r)}
    b = {r["id"]: r for r in rows[m2] if sub(r)}
    ids = sorted(set(a) & set(b))
    d = [int(a[i]["hit_vis"]) - int(b[i]["hit_vis"]) for i in ids]
    return sum(1 for x in d if x > 0), sum(1 for x in d if x < 0), len(ids), rt.bootstrap_ci(d, seed=1) if d else (0.0, 0.0)


def analyze(run, rows: dict[str, list[dict]], bank: list[dict], ib, fake: bool) -> None:
    kinds = ["def", "callers", "config", "concept"]
    L = ["| método | todas (IC95) | def | callers | config | concept | @3 | tokens medios (IC95) | latencia mediana ms (IC95) |", "|---|---|---|---|---|---|---|---|---|"]
    summ = {}
    for m, rs in rows.items():
        s = ib.resumen(rs)
        summ[m] = s
        h = s["hit_vis"]
        bk = s["by_kind"]
        L.append(f"| {m} | {h['k']}/{h['n']} = {h['p']:.2f} [{h['ci'][0]:.2f}, {h['ci'][1]:.2f}] | " + " | ".join(f"{bk[k]['k']}/{bk[k]['n']}" for k in kinds)
                 + f" | {s['hit3']['k']} | {s['tokens_mean'][0]:.0f} [{s['tokens_mean'][1]:.0f}, {s['tokens_mean'][2]:.0f}] | {s['latency_ms_median'][0]:.1f} [{s['latency_ms_median'][1]:.1f}, {s['latency_ms_median'][2]:.1f}] |")
    run.section("Acierto, tokens y latencia por método" + (" (EMBEDDINGS FALSOS: no concluyente)" if fake else ""), "\n".join(L))
    P = ["| comparación (A vs B) | grupo | solo A acierta | solo B acierta | n | diferencia A−B (IC95 bootstrap) |", "|---|---|---|---|---|---|"]
    sem, est, txt, w3 = "semántica REAL (hybrid_rank BM25+coseno)", "estructural (índice)", "texto (rg-like, por cobertura)", "estructural con escalado a texto (W3)"
    bm = "semántica SIN vectores (BM25, hoy sin Ollama)"
    comps = [(sem, bm), (sem, est), (sem, txt), (w3, sem), ("combinado: W3 + semántica real si no hay identificador", w3)]
    verdict: dict[tuple, tuple] = {}
    for A, B in comps:
        for grp, sub in (("todas", lambda r: True), ("identificadores (def+callers+config)", lambda r: r["kind"] != "concept"), ("conceptuales", lambda r: r["kind"] == "concept")):
            if A in rows and B in rows:
                x, y, n, ci = _paired(rows, A, B, sub)
                P.append(f"| {A} vs {B} | {grp} | {x} | {y} | {n} | [{ci[0]:+.2f}, {ci[1]:+.2f}] |")
                verdict[(A, B, grp)] = (x, y, n, ci)
    run.section("Comparaciones emparejadas (¿aporta la semántica?)", "\n".join(P))
    # reglas
    ident_sem = verdict.get((sem, est, "identificadores (def+callers+config)"))
    conc_sem_vs_bm = verdict.get((sem, bm, "conceptuales"))
    conc_sem_vs_est = verdict.get((sem, est, "conceptuales"))
    tok_sem, tok_est, tok_txt = (summ[m]["tokens_mean"][0] for m in (sem, est, txt))
    if fake:
        run.finding("aviso", "EMBEDDINGS FALSOS (--fake): ninguna de estas cifras sirve para decidir; solo valida la tubería.")
    if ident_sem:
        x, y, n, ci = ident_sem
        if ci[1] <= 0.0 and n >= 10:
            run.finding("info", f"En identificadores/configuración la semántica real NO aporta sobre el índice estructural (diferencia {ci[0]:+.2f}..{ci[1]:+.2f}; el estructural acierta solo en {y} preguntas donde la semántica falla). Regla: la semántica no sustituye al índice para nombres exactos.")
        elif ci[0] > 0:
            run.finding("aviso", f"La semántica real SUPERA al estructural incluso en identificadores ({ci[0]:+.2f}..{ci[1]:+.2f}): revisar por qué el índice falla (mirar `.jsonl`, método estructural).")
    if conc_sem_vs_est:
        x, y, n, ci = conc_sem_vs_est
        if ci[0] > 0:
            run.finding("aviso", f"En preguntas CONCEPTUALES la semántica real aporta sobre el estructural (solo ella acierta en {x}, solo el estructural en {y}; dif. {ci[0]:+.2f}..{ci[1]:+.2f}). Regla: activar la semántica como paso de escalado cuando la pregunta no trae identificador.")
        else:
            run.finding("info", f"En conceptuales no hay aportación demostrada de la semántica sobre el estructural (dif. {ci[0]:+.2f}..{ci[1]:+.2f}, n={n}): con este n los IC son anchos; ampliar el banco antes de decidir.")
    if conc_sem_vs_bm:
        x, y, n, ci = conc_sem_vs_bm
        if ci[0] > 0:
            run.finding("aviso", f"Los embeddings reales mejoran el BM25 puro de project_rag en conceptuales ({ci[0]:+.2f}..{ci[1]:+.2f}): merece la pena exigir/pedir un modelo de embeddings en modo Code.")
        else:
            run.finding("info", "Los embeddings reales no mejoran de forma demostrable el BM25 puro de project_rag en este banco.")
    est_s, txt_s = summ[est], summ[txt]
    if est_s["hit_vis"]["p"] >= txt_s["hit_vis"]["p"] - 0.05 and tok_est < tok_txt:
        run.finding("info", f"RECOMENDACIÓN ANDROMEDA_CODE_INDEX: el índice estructural iguala al texto ({est_s['hit_vis']['p']:.2f} vs {txt_s['hit_vis']['p']:.2f}) con menos tokens ({tok_est:.0f} vs {tok_txt:.0f}): dejar ANDROMEDA_CODE_INDEX=1 como opción recomendada en Code; apagado por defecto solo si el coste de indexar (ver `indices`) molesta.")
    else:
        run.finding("aviso", f"RECOMENDACIÓN ANDROMEDA_CODE_INDEX: el estructural NO supera claramente al texto ({est_s['hit_vis']['p']:.2f} vs {txt_s['hit_vis']['p']:.2f}, tokens {tok_est:.0f} vs {tok_txt:.0f}): mantenerlo APAGADO por defecto.")
    if tok_sem > 2 * max(tok_est, 1):
        run.finding("aviso", f"La semántica lee {tok_sem:.0f} tokens de media ({tok_sem/max(tok_est,1):.1f}× el estructural): si se activa, reducir k o recortar fragmentos. Regla: >2× = recortar.")
    lat_sem = summ[sem]["latency_ms_median"][0]
    if lat_sem > 1500:
        run.finding("aviso", f"Latencia de la semántica real {lat_sem:.0f} ms (>1500): vigilar la latencia del embedding de la consulta (modelo frío) y precalcular vectores al indexar.")
    run.finding("info", "Para ampliar: añadir preguntas a BANK_NEW (id, repo, q, terms, expected); `verify_new` las comprueba por texto antes de medir.")


if __name__ == "__main__":
    sys.exit(main())
