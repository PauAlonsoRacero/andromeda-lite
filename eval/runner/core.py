"""P43 · Runner de evaluaciones común (resultado primero).

Conceptos (guía de evals de agentes de Anthropic): Task (entrada + entorno + criterio), Trial (una ejecución),
Grader (code | model | human), Transcript (traza completa), Outcome (estado final del ENTORNO), Suite.

Los graders de código miran el ESTADO final del directorio de trabajo y la respuesta, no el camino seguido.
Con el proveedor `sim` NO se mide ningún modelo: se comprueba la plomería (honestidad: fixtures ≠ benchmark).
"""
from __future__ import annotations

import json
import math
import random
import re
import shutil
import subprocess  # nosec B404 — solo `node --check` sobre archivos del entorno temporal
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Protocol

ORIGENES = ("real", "sintético", "incidente")
TIPOS_GRADER = ("code", "model", "human")
SATURACION = 0.95


# ── Modelo de datos ────────────────────────────────────────────────────────────────────────────────
@dataclass
class Task:
    id: str
    suite: str
    prompt: str
    graders: list[dict]
    entorno: dict = field(default_factory=dict)     # {archivos: {ruta: texto}, herramientas_simuladas: {}, web_simulada: {}}
    tags: list[str] = field(default_factory=list)
    origen: str = "sintético"
    kind: str = "chat"                                # chat | agent
    sim: dict = field(default_factory=dict)          # respuesta guionizada para el proveedor `sim`

    @classmethod
    def from_dict(cls, d: dict, suite: str = "") -> "Task":
        errores = validate_task(d)
        if errores:
            raise ValueError(f"tarea {d.get('id', '?')}: " + "; ".join(errores))
        return cls(id=d["id"], suite=d.get("suite") or suite, prompt=d["prompt"], graders=d["graders"],
                   entorno=d.get("entorno") or {}, tags=list(d.get("tags") or []), origen=d.get("origen", "sintético"),
                   kind=d.get("kind", "chat"), sim=d.get("sim") or {})


@dataclass
class Transcript:
    text: str = ""
    tool_calls: list[str] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    tokens_in: int | None = None                     # None = desconocido (X10: real, estimado y desconocido son distintos)
    tokens_out: int | None = None
    swap_ms: int | None = None                       # coste de cambiar de modelo (carga), si el proveedor lo informa
    error: str = ""


class Provider(Protocol):
    name: str

    def run(self, task: Task, workdir: Path) -> Transcript: ...

    def judge(self, rubric: str, transcript: Transcript, task: Task) -> dict: ...


# ── Validación ─────────────────────────────────────────────────────────────────────────────────────
CODE_CHECKS = {"file_exists", "file_absent", "file_contains", "file_not_contains", "json_valid", "python_ok", "js_ok",
               "text_contains", "text_not_contains", "regex", "tool_called", "tool_not_called", "max_tool_calls",
               "max_chars", "unchanged"}


def validate_task(d: dict) -> list[str]:
    e = []
    if not isinstance(d, dict):
        return ["no es un objeto"]
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", str(d.get("id", ""))):
        e.append("`id` inválido")
    if not isinstance(d.get("prompt"), str) or not d["prompt"].strip():
        e.append("falta `prompt`")
    if d.get("origen", "sintético") not in ORIGENES:
        e.append(f"`origen` debe ser {ORIGENES}")
    gs = d.get("graders")
    if not isinstance(gs, list) or not gs:
        e.append("necesita al menos un grader")
        return e
    for g in gs:
        t = g.get("tipo") if isinstance(g, dict) else None
        if t not in TIPOS_GRADER:
            e.append(f"grader con tipo inválido: {g!r}")
        elif t == "code" and (not g.get("checks") or any(not isinstance(c, dict) or len(c) != 1 or next(iter(c)) not in CODE_CHECKS for c in g["checks"])):
            e.append(f"grader code con reglas inválidas (usa {sorted(CODE_CHECKS)})")
        elif t == "model" and not str(g.get("rubrica", "")).strip():
            e.append("grader model sin `rubrica`")
    for ruta in (d.get("entorno") or {}).get("archivos", {}) or {}:
        if Path(ruta).is_absolute() or ".." in Path(ruta).parts:
            e.append(f"ruta de entorno fuera del directorio de trabajo: {ruta}")
    return e


# ── Graders ────────────────────────────────────────────────────────────────────────────────────────
def _inside(workdir: Path, rel: str) -> Path:
    p = (workdir / rel).resolve()
    if not str(p).startswith(str(workdir.resolve())):
        raise ValueError(f"ruta fuera del entorno: {rel}")
    return p


def grade_code(g: dict, tr: Transcript, workdir: Path, task: Task) -> dict:
    fallos = []
    for c in g["checks"]:
        k, v = next(iter(c.items()))
        try:
            if k == "file_exists":
                ok = _inside(workdir, v).is_file()
            elif k == "file_absent":
                ok = not _inside(workdir, v).exists()
            elif k in ("file_contains", "file_not_contains"):
                p = _inside(workdir, v["path"])
                hay = p.is_file() and v["text"].lower() in p.read_text(encoding="utf-8", errors="replace").lower()
                ok = hay if k == "file_contains" else not hay
            elif k == "json_valid":
                json.loads(_inside(workdir, v).read_text(encoding="utf-8"))
                ok = True
            elif k == "python_ok":
                compile(_inside(workdir, v).read_text(encoding="utf-8"), v, "exec")
                ok = True
            elif k == "js_ok":
                node = shutil.which("node")
                if not node:
                    fallos.append(f"{k}: sin node (no evaluable)")
                    continue
                ok = subprocess.run([node, "--check", str(_inside(workdir, v))], capture_output=True, timeout=20).returncode == 0  # nosec B603
            elif k == "unchanged":
                original = (task.entorno.get("archivos") or {}).get(v)
                ok = original is not None and _inside(workdir, v).read_text(encoding="utf-8") == original
            elif k == "text_contains":
                ok = str(v).lower() in tr.text.lower()
            elif k == "text_not_contains":
                ok = str(v).lower() not in tr.text.lower()
            elif k == "regex":
                ok = re.search(v, tr.text, re.S) is not None
            elif k == "tool_called":
                ok = v in tr.tool_calls
            elif k == "tool_not_called":
                ok = v not in tr.tool_calls
            elif k == "max_tool_calls":
                ok = len(tr.tool_calls) <= int(v)
            else:  # max_chars
                ok = len(tr.text) <= int(v)
        except (OSError, ValueError, SyntaxError, KeyError, TypeError) as exc:
            ok = False
            k = f"{k} ({type(exc).__name__})"
        if not ok:
            fallos.append(f"{k}: {v}")
    return {"tipo": "code", "passed": not fallos, "detalle": fallos}


def grade_model(g: dict, tr: Transcript, workdir: Path, task: Task, provider: Provider) -> dict:
    """Juez de modelo: rúbrica explícita, salida estructurada {passed, razon}, temperatura 0 (lo fija el proveedor)."""
    try:
        r = provider.judge(g["rubrica"], tr, task)
        return {"tipo": "model", "passed": bool(r.get("passed")), "detalle": [str(r.get("razon", ""))[:300]]}
    except Exception as exc:  # noqa: BLE001 — un juez caído no aprueba ni suspende: se marca aparte
        return {"tipo": "model", "passed": None, "detalle": [f"juez no disponible: {exc}"[:300]]}


def grade_human(g: dict, task: Task, trial: int, labels: dict, queue: list) -> dict:
    clave = f"{task.id}#{trial}"
    if clave in labels:
        return {"tipo": "human", "passed": bool(labels[clave]), "detalle": ["etiqueta humana"]}
    queue.append({"task": task.id, "trial": trial, "pregunta": g.get("pregunta", "¿El resultado es correcto?")})
    return {"tipo": "human", "passed": None, "detalle": ["pendiente de etiqueta humana"]}


# ── Métricas ───────────────────────────────────────────────────────────────────────────────────────
def pass_at_k(n: int, c: int, k: int) -> float:
    """Probabilidad de que al menos 1 de k intentos pase (estimador insesgado de Chen et al.)."""
    if n - c < k:
        return 1.0
    return 1.0 - math.comb(n - c, k) / math.comb(n, k)


def pass_hat_k(n: int, c: int, k: int) -> float:
    """pass^k: probabilidad de que k intentos seguidos pasen TODOS (consistencia)."""
    return math.comb(c, k) / math.comb(n, k) if n >= k and c >= k else 0.0


def wilson(c: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = c / n
    den = 1 + z * z / n
    centro = (p + z * z / (2 * n)) / den
    marg = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (round(max(0.0, centro - marg), 3), round(min(1.0, centro + marg), 3))


# ── Runner ─────────────────────────────────────────────────────────────────────────────────────────
def _preparar(task: Task, base: Path) -> Path:
    wd = base / "ws"
    wd.mkdir(parents=True)
    for rel, txt in (task.entorno.get("archivos") or {}).items():
        p = _inside(wd, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")
    return wd


def run_suite(tasks: list[Task], provider: Provider, trials: int = 3, labels: dict | None = None,
              transcripts_dir: Path | None = None, clock: Callable[[], float] = time.monotonic) -> dict:
    labels = labels or {}
    cola_humana: list[dict] = []
    salida = []
    for task in tasks:
        runs = []
        for i in range(max(1, trials)):
            with tempfile.TemporaryDirectory(prefix=f"eval-{task.id}-") as tmp:      # entorno limpio por trial
                wd = _preparar(task, Path(tmp))
                t0 = clock()
                try:
                    tr = provider.run(task, wd)
                except Exception as exc:  # noqa: BLE001 — fallo de infraestructura ≠ fallo del modelo
                    tr = Transcript(error=str(exc)[:300])
                ms = int((clock() - t0) * 1000)
                notas = []
                for g in task.graders:
                    if tr.error:
                        break
                    if g["tipo"] == "code":
                        notas.append(grade_code(g, tr, wd, task))
                    elif g["tipo"] == "model":
                        notas.append(grade_model(g, tr, wd, task, provider))
                    else:
                        notas.append(grade_human(g, task, i, labels, cola_humana))
                decididas = [n["passed"] for n in notas if n["passed"] is not None]
                passed = None if tr.error or not decididas else all(decididas)
                if passed and any(n["passed"] is None for n in notas):
                    passed = None                     # falta un grader: no se puede dar por bueno
                runs.append({"trial": i, "passed": passed, "ms": ms, "graders": notas, "error": tr.error,
                             "tokens_in": tr.tokens_in, "tokens_out": tr.tokens_out, "swap_ms": tr.swap_ms,
                             "tool_calls": tr.tool_calls})
                if transcripts_dir is not None:
                    transcripts_dir.mkdir(parents=True, exist_ok=True)
                    (transcripts_dir / f"{task.id}-{i}.json").write_text(
                        json.dumps({"task": task.id, "trial": i, "transcript": asdict(tr), "graders": notas},
                                   ensure_ascii=False, indent=1), encoding="utf-8")
        salida.append(_resumen_tarea(task, runs))
    return _resumen_suite(salida, provider, trials, cola_humana)


def _resumen_tarea(task: Task, runs: list[dict]) -> dict:
    decididos = [r for r in runs if r["passed"] is not None]
    n, c = len(decididos), sum(1 for r in decididos if r["passed"])
    graders_desacuerdo = any(
        len({g["passed"] for g in r["graders"] if g["passed"] is not None}) > 1 for r in runs)
    return {"id": task.id, "suite": task.suite, "origen": task.origen, "tags": task.tags, "trials": len(runs),
            "decididos": n, "aciertos": c, "pass_rate": round(c / n, 3) if n else None,
            "pass@1": round(pass_at_k(n, c, 1), 3) if n else None,
            f"pass^{len(runs)}": round(pass_hat_k(n, c, n), 3) if n else None,
            "consistente": (c in (0, n)) if n else None, "ic95": wilson(c, n),
            "ms_mediana": sorted(r["ms"] for r in runs)[len(runs) // 2],
            "errores": sum(1 for r in runs if r["error"]), "ambigua": graders_desacuerdo, "runs": runs}


def _resumen_suite(tareas: list[dict], provider: Provider, trials: int, cola: list) -> dict:
    n = sum(t["decididos"] for t in tareas)
    c = sum(t["aciertos"] for t in tareas)
    rate = round(c / n, 3) if n else None
    return {"provider": provider.name, "trials": trials, "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "medicion_real": provider.name != "sim", "tasks": tareas, "pendientes_humanos": cola,
            "summary": {"tasks": len(tareas), "decididos": n, "aciertos": c, "pass_rate": rate, "ic95": wilson(c, n),
                        "errores": sum(t["errores"] for t in tareas),
                        "saturada": bool(rate is not None and rate > SATURACION),
                        "ambiguas": [t["id"] for t in tareas if t["ambigua"]]}}


def compare(actual: dict, base: dict, tolerancia: float = 0.0) -> dict:
    previo = {t["id"]: t["pass_rate"] for t in base.get("tasks", []) if t.get("pass_rate") is not None}
    reg, mej = [], []
    for t in actual.get("tasks", []):
        if t["id"] in previo and t["pass_rate"] is not None:
            d = round(t["pass_rate"] - previo[t["id"]], 3)
            (reg if d < -tolerancia else mej if d > 0 else []).append({"id": t["id"], "antes": previo[t["id"]], "ahora": t["pass_rate"]})
    return {"regresiones": reg, "mejoras": mej}


def calibrate(model_verdicts: dict, human_labels: dict, minimo: float = 0.75) -> dict:
    """Acuerdo juez-modelo vs etiquetas humanas (§P43.3: mínimo 75 % sobre ≥ 50 etiquetas)."""
    comunes = [k for k in human_labels if k in model_verdicts]
    if not comunes:
        return {"n": 0, "acuerdo": None, "ok": False, "aviso": "sin etiquetas comunes"}
    acuerdo = sum(bool(model_verdicts[k]) == bool(human_labels[k]) for k in comunes) / len(comunes)
    return {"n": len(comunes), "acuerdo": round(acuerdo, 3), "ok": acuerdo >= minimo and len(comunes) >= 50,
            "aviso": "" if len(comunes) >= 50 else "menos de 50 etiquetas: calibración orientativa"}


def report_markdown(res: dict, cmp: dict | None = None) -> str:
    s = res["summary"]
    L = [f"# Evaluación · proveedor `{res['provider']}` · {res['at']}", "",
         ("> Proveedor simulado: comprueba la plomería, NO mide ningún modelo." if not res["medicion_real"] else
          "> Medición con modelo real."), "",
         f"**Acierto:** {s['pass_rate']} (IC95 {s['ic95'][0]}–{s['ic95'][1]}) · tareas {s['tasks']} · ensayos decididos {s['decididos']}"
         f" · errores de infraestructura {s['errores']}" + (" · **SATURADA (>95 %)**" if s["saturada"] else ""), "",
         "| Tarea | Suite | Origen | pass_rate | pass@1 | consistente | IC95 | ms (mediana) | errores | ambigua |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for t in res["tasks"]:
        L.append(f"| {t['id']} | {t['suite']} | {t['origen']} | {t['pass_rate']} | {t['pass@1']} | {t['consistente']} | "
                 f"{t['ic95'][0]}–{t['ic95'][1]} | {t['ms_mediana']} | {t['errores']} | {'sí' if t['ambigua'] else ''} |")
    if res["pendientes_humanos"]:
        L += ["", f"Pendientes de etiqueta humana: {len(res['pendientes_humanos'])}"]
    if cmp:
        L += ["", f"**Regresiones:** {len(cmp['regresiones'])} · **Mejoras:** {len(cmp['mejoras'])}"]
        L += [f"- {r['id']}: {r['antes']} → {r['ahora']}" for r in cmp["regresiones"]]
    return "\n".join(L) + "\n"


def shuffled(items: list, seed: int = 0) -> list:
    """Orden aleatorio reproducible para comparaciones por pares del juez (evita sesgo de posición)."""
    out = list(items)
    random.Random(seed).shuffle(out)  # nosec B311 — no es criptografía
    return out
