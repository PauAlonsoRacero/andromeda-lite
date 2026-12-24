"""eval/skills_gate.py — NEW-112: evals de skills (activación + calidad) y gate de activación.

Reutiliza el banco existente: registro real de skills (`SkillRegistry`), herramienta real `use_skill`, `eval.runner.core.wilson` y
`eval/results/`. No es otro banco: es la suite por skill que faltaba encima del selector (`app.skills.evaluate`, P42).

Suites por skill (en la carpeta de la skill `evals/` si las trae — estándar agentskills.io — o en `eval/skills/<skill>/`):
  activacion.json  {"train": [{"query", "should_activate"}], "validation": [...]}: ~20 consultas, 8–10 que deben activarla y 8–10 que
                   no. Cuenta como ACTIVADA solo si la traza muestra que se leyó el SKILL.md COMPLETO (evento `skill_load` cuyo texto
                   contiene el cuerpo entero sin recorte). La descripción se itera con `train`; `validation` solo confirma y queda
                   CONGELADA por hash en `eval/skills/_validacion.lock.json` (cambiarla exige `--relock` y ADR).
  evals.json       {"skill_name", "evals": [{"id", "prompt", "expected_output", "assertions": [{"type", "value"}]}]}. Cada caso
                   se ejecuta CON la skill, SIN ella y, si se da, con la VERSIÓN PREVIA; mide acierto, finalización, tokens y tiempo.
Gate (`gate`): pasa solo si ambas suites pasan, la skill no empeora a «sin skill» ni a la versión previa, y un parche no baja la
activación ni la calidad del último resultado registrado. Semilla, modelo, lector y SHA-256 del SKILL.md quedan en el resultado.

Lectores / modelos: `router` y `sim` son DETERMINISTAS (para CI; no miden modelos). `ollama` usa un modelo real (en el Mac):
  python -m eval.skills_gate --skill elegir-modelo-por-tarea --reader ollama --model gemma4:12b --seed 7
  python -m eval.skills_gate --skill <id> --user-dir "<datos>/user_skills" --reader ollama --model gemma4:12b --record
  python -m eval.skills_gate --skill pentesting-etico --plugin sysadmin-ciberseguridad --reader ollama --model gemma4:12b --record
`--record` (skills importadas) guarda el resultado en el origen de la skill: solo un gate con modelo REAL puede activarla.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ / "backend") not in sys.path:
    sys.path.insert(0, str(RAIZ / "backend"))

EVALS = RAIZ / "eval" / "skills"
LOCK = EVALS / "_validacion.lock.json"
RESULTS = RAIZ / "eval" / "results"
UMBRAL_ACTIVACION = 0.8          # exactitud mínima por split (train y validation)
POS_MIN, POS_MAX = 8, 10


# ── Suites ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def suite_paths(skill_id: str, folder: Path | None = None) -> tuple[Path, Path]:
    if folder is not None and (Path(folder) / "evals" / "activacion.json").is_file():
        return Path(folder) / "evals" / "activacion.json", Path(folder) / "evals" / "evals.json"
    return EVALS / skill_id / "activacion.json", EVALS / skill_id / "evals.json"


def load_suites(skill_id: str, folder: Path | None = None) -> tuple[dict, dict]:
    pa, pc = suite_paths(skill_id, folder)
    act = json.loads(pa.read_text(encoding="utf-8")) if pa.is_file() else {}
    cal = json.loads(pc.read_text(encoding="utf-8")) if pc.is_file() else {}
    return act, cal


def validate_suites(act: dict, cal: dict) -> list[str]:
    err = []
    tr, va = act.get("train") or [], act.get("validation") or []
    todos = tr + va
    pos = sum(1 for c in todos if c.get("should_activate"))
    neg = len(todos) - pos
    if not (POS_MIN <= pos <= POS_MAX and POS_MIN <= neg <= POS_MAX):
        err.append(f"activación: {pos} positivas y {neg} negativas (se piden {POS_MIN}–{POS_MAX} de cada)")
    for nombre, sp in (("train", tr), ("validation", va)):
        if not any(c.get("should_activate") for c in sp) or all(c.get("should_activate") for c in sp):
            err.append(f"activación: «{nombre}» necesita casos que activen y que no")
    qs = [str(c.get("query") or "").strip().lower() for c in todos]
    if len(set(qs)) != len(qs) or not all(qs):
        err.append("activación: consultas vacías o repetidas (train y validation no pueden solaparse)")
    casos = cal.get("evals") or []
    if not casos:
        err.append("calidad: evals.json sin casos")
    for c in casos:
        if not (c.get("prompt") and "expected_output" in c and isinstance(c.get("assertions"), list) and c["assertions"]):
            err.append(f"calidad: el caso {c.get('id')!r} necesita prompt, expected_output y assertions")
    return err


def validation_sha(act: dict) -> str:
    canon = json.dumps(act.get("validation") or [], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def read_lock() -> dict:
    try:
        return json.loads(LOCK.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# ── Lectores (activación) ───────────────────────────────────────────────────────────────────────────────────────────
def _tool_env(registry, model: str | None = None):
    from app.agent.skill_tools import register_skill_tools
    from app.agent.tools import ToolContext, ToolRegistry
    from app.core.workspace import Workspace
    tools = ToolRegistry()
    register_skill_tools(tools)
    tmp = tempfile.mkdtemp(prefix="skills-gate-")
    ctx = ToolContext(workspace=Workspace(Path(tmp)), extra={"skill_registry": registry, "skill_model": model})
    return tools, ctx


class RouterReader:
    """Determinista: el selector REAL decide y la herramienta REAL `use_skill` lee el SKILL.md. No mide un modelo."""
    name = "router"
    real = False

    def __init__(self, registry):
        self.registry = registry

    def run(self, query: str) -> list[dict]:
        tools, ctx = _tool_env(self.registry)
        trace = []
        for sk in self.registry.match(query, k=1):
            from app.agent.tools import ToolError
            try:
                out = tools.call("use_skill", {"name": sk.id}, ctx)
            except ToolError as exc:
                trace.append({"type": "skill_refused", "id": sk.id, "error": str(exc)})
                continue
            trace.append({"type": "skill_load", "id": sk.id, "text": out})
        return trace


class OllamaReader:
    """Modelo REAL: recibe el índice de nivel 1 (metadata_block) y la herramienta use_skill; se registra lo que de verdad lee."""
    real = True

    def __init__(self, registry, model: str, base: str = "http://localhost:11434", seed: int = 0, timeout: float = 120.0):
        self.registry, self.model, self.base, self.seed, self.timeout = registry, model, base.rstrip("/"), seed, timeout
        self.name = f"ollama:{model}"

    def run(self, query: str) -> list[dict]:
        import httpx
        from app.agent.tools import ToolError
        tools, ctx = _tool_env(self.registry, self.model)
        indice, _ = self.registry.metadata_block(query, max_skills=8, tokens_per_skill=100)
        msgs = [{"role": "system", "content": indice + "\nSi una encaja y aún no tienes sus instrucciones, llama a use_skill(name). "
                                                       "Si ninguna encaja, responde sin herramientas."},
                {"role": "user", "content": query}]
        r = httpx.post(f"{self.base}/api/chat", timeout=self.timeout,
                       json={"model": self.model, "messages": msgs, "stream": False, "tools": [tools._tools["use_skill"].schema()],
                             "options": {"seed": self.seed, "temperature": 0}})
        r.raise_for_status()
        trace = []
        for call in (r.json().get("message") or {}).get("tool_calls") or []:
            fn = call.get("function") or {}
            if fn.get("name") != "use_skill":
                continue
            args = fn.get("arguments") or {}
            try:
                out = tools.call("use_skill", args if isinstance(args, dict) else {}, ctx)
            except ToolError as exc:
                trace.append({"type": "skill_refused", "id": str(args), "error": str(exc)})
                continue
            from app.agent.skill_tools import canonical_id
            trace.append({"type": "skill_load", "id": canonical_id(ctx, (args or {}).get("name")), "text": out})
        return trace


def read_complete(registry, skill_id: str, event: dict) -> bool:
    """La traza prueba la lectura COMPLETA: el texto devuelto contiene el cuerpo entero y no hay aviso de recorte."""
    sk = registry.get(skill_id)
    if sk is None or event.get("type") != "skill_load" or event.get("id") != skill_id:
        return False
    txt = str(event.get("text") or "")
    from app.skills import depth                   # 15-dic: con secciones de nivel, «completo» = una variante servida entera
    variantes = {depth.select_body(sk.body, n) for n in depth.NIVELES} if depth.has_levels(sk.body) else {sk.body}
    return bool(sk.body) and any(v in txt for v in variantes) and "se ha recortado" not in txt


def activation_suite(registry, skill_id: str, act: dict, reader) -> dict:
    from eval.runner.core import wilson
    out = {"skill": skill_id, "reader": reader.name, "reader_real": reader.real, "validation_sha": validation_sha(act)}
    for split in ("train", "validation"):
        tp = fp = fn = tn = 0
        casos = []
        for c in act.get(split) or []:
            trace = reader.run(c["query"])
            hit = any(read_complete(registry, skill_id, e) for e in trace)
            parcial = any(e.get("id") == skill_id for e in trace) and not hit
            want = bool(c.get("should_activate"))
            tp, fp, fn, tn = tp + (hit and want), fp + (hit and not want), fn + (not hit and want), tn + (not hit and not want)
            casos.append({"query": c["query"], "should_activate": want, "activated": hit, "partial_read": parcial,
                          "trace": [{k: v for k, v in e.items() if k != "text"} | {"chars": len(str(e.get("text") or ""))} for e in trace]})
        n = len(casos) or 1
        acc = (tp + tn) / n
        lo, hi = wilson(tp + tn, len(casos)) if casos else (0.0, 0.0)
        out[split] = {"n": len(casos), "tp": tp, "fp": fp, "fn": fn, "tn": tn, "accuracy": round(acc, 3),
                      "ic95": [round(lo, 3), round(hi, 3)], "ok": bool(casos) and acc >= UMBRAL_ACTIVACION, "cases": casos}
    return out


# ── Modelos (calidad) ───────────────────────────────────────────────────────────────────────────────────────────────
# 1.2: modelos y aserciones viven en app/skills/ablate.py (los comparte `andromeda skill ablate`): un solo camino.
from app.skills.ablate import OllamaModel, SimModel, check  # noqa: E402


def _agg(rows: list[dict]) -> dict:
    n = len(rows) or 1
    tok = [r["tokens"] for r in rows if r["tokens"] is not None]
    return {"n": len(rows), "acierto": round(sum(r["ok"] for r in rows) / n, 3), "finalizacion": round(sum(r["completed"] for r in rows) / n, 3),
            "tokens_medios": round(sum(tok) / len(tok), 1) if tok else None, "segundos_medios": round(sum(r["seconds"] for r in rows) / n, 3)}


def quality_suite(body: str, cal: dict, model, *, seed: int = 0, previous_body: str | None = None) -> dict:
    configs = {"con_skill": body, "sin_skill": None}
    if previous_body is not None:
        configs["version_previa"] = previous_body
    res = {"model": model.name, "model_real": model.real, "seed": seed, "configs": {}, "cases": []}
    for cfg, b in configs.items():
        rows = []
        for c in cal.get("evals") or []:
            msgs = ([{"role": "system", "content": f"[Skill activa]\n{b}"}] if b else []) + [{"role": "user", "content": c["prompt"]}]
            t0 = time.perf_counter()
            try:
                g = model.generate(msgs, seed)
                err = None
            except Exception as exc:                          # noqa: BLE001 — un fallo del modelo cuenta como no finalizado
                g, err = {"text": "", "tokens_in": None, "tokens_out": None}, str(exc)[:200]
            seg = time.perf_counter() - t0
            txt = g.get("text") or ""
            checks = [check(a, txt) for a in c["assertions"]]
            tokens = None if g.get("tokens_in") is None else int(g.get("tokens_in") or 0) + int(g.get("tokens_out") or 0)
            row = {"config": cfg, "id": c.get("id"), "ok": bool(txt) and all(checks), "completed": bool(txt.strip()) and err is None,
                   "checks": checks, "tokens": tokens, "seconds": round(seg, 3), "error": err}
            rows.append(row)
            res["cases"].append(row)
        res["configs"][cfg] = _agg(rows)
    return res


# ── Gate ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
def gate(act_res: dict, cal_res: dict, *, previous: dict | None = None, locked_sha: str | None = None) -> dict:
    motivos = []
    for split in ("train", "validation"):
        if not (act_res.get(split) or {}).get("ok"):
            motivos.append(f"activación {split}: exactitud {(act_res.get(split) or {}).get('accuracy')} < {UMBRAL_ACTIVACION}")
    if locked_sha and act_res.get("validation_sha") != locked_sha:
        motivos.append("las consultas de validación cambiaron respecto a las congeladas: no se ajustan para aprobar (--relock + ADR)")
    if cal_res.get("skipped"):
        motivos.append(f"calidad: {cal_res['skipped']}")
    cf = cal_res.get("configs") or {}
    con, sin = cf.get("con_skill") or {}, cf.get("sin_skill") or {}
    if not con and not cal_res.get("skipped"):
        motivos.append("calidad: sin resultados")
    else:
        if con.get("acierto", 0) < sin.get("acierto", 0):
            motivos.append(f"calidad: con skill {con.get('acierto')} < sin skill {sin.get('acierto')}")
        if con.get("finalizacion", 0) < sin.get("finalizacion", 0):
            motivos.append(f"finalización: con skill {con.get('finalizacion')} < sin skill {sin.get('finalizacion')}")
        prev = cf.get("version_previa")
        if prev and con.get("acierto", 0) < prev.get("acierto", 0):
            motivos.append(f"calidad: el parche baja de {prev.get('acierto')} (versión previa) a {con.get('acierto')}")
    if previous:
        pa = ((previous.get("activation") or {}).get("validation") or {}).get("accuracy")
        if pa is not None and (act_res.get("validation") or {}).get("accuracy", 0) < pa:
            motivos.append(f"activación: el parche baja la validación de {pa} a {act_res['validation']['accuracy']}")
        pq = (((previous.get("quality") or {}).get("configs") or {}).get("con_skill") or {}).get("acierto")
        if pq is not None and con.get("acierto", 0) < pq:
            motivos.append(f"calidad: el parche baja el acierto de {pq} a {con.get('acierto')}")
    return {"passed": not motivos, "reasons": motivos}


def run(skill_id: str, registry, reader, model, *, seed: int = 0, previous_body: str | None = None,
        previous: dict | None = None) -> dict:
    registry.candidates = {skill_id}                         # se evalúa como candidata (su «pendiente» no cuenta aquí)
    registry.reload()
    sk = registry.get(skill_id)
    if sk is None:
        raise KeyError(skill_id)
    from app.skills.loader import file_sha
    act, cal = load_suites(skill_id, Path(sk.path).parent)
    errores = validate_suites(act, cal)
    a = activation_suite(registry, skill_id, act, reader) if not errores else {}
    body, _ = registry.body_for(sk, model=getattr(model, "model", None))
    if model is None:
        q = {"skipped": "sin modelo: suite de calidad no ejecutada", "configs": {}, "model": None, "seed": seed}
    else:
        q = quality_suite(body, cal, model, seed=seed, previous_body=previous_body) if not errores else {}
    g = gate(a, q, previous=previous, locked_sha=read_lock().get(skill_id)) if not errores else {"passed": False, "reasons": errores}
    return {"skill": skill_id, "sha256": file_sha(Path(sk.path)), "fecha": time.strftime("%Y-%m-%dT%H:%M:%S"), "seed": seed,
            "reader": reader.name, "model": getattr(model, "name", None), "real": bool(reader.real and getattr(model, "real", False)), "activation": a, "quality": q, "gate": g}


def last_result(skill_id: str, results_dir: Path = RESULTS) -> dict | None:
    fs = sorted(results_dir.glob(f"skills-gate-{skill_id}-*.json"))
    for f in reversed(fs):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if d.get("real") and d.get("gate", {}).get("passed"):
            return d
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--skill", required=True)
    ap.add_argument("--skills-dir", default=str(RAIZ / "config" / "skills"))
    ap.add_argument("--user-dir", default=None, help="carpeta user_skills (skills importadas)")
    ap.add_argument("--plugin", action="append", default=[], metavar="ID",
                    help="carga las skills de config/plugins/<ID> como si el plugin estuviera activo (repetible; 01-dic)")
    ap.add_argument("--reader", choices=("router", "ollama"), default="router")
    ap.add_argument("--model", default=None, help="modelo de Ollama (lectura real y calidad)")
    ap.add_argument("--base", default="http://localhost:11434")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--previous-body", default=None, help="SKILL.md de la versión previa (para comparar)")
    ap.add_argument("--record", action="store_true", help="guarda el gate en el origen de la skill importada (solo con modelo real)")
    ap.add_argument("--lock", action="store_true", help="congela el hash de validación si aún no lo está")
    ap.add_argument("--relock", action="store_true", help="vuelve a congelar (cambio deliberado de validación: requiere ADR)")
    a = ap.parse_args(argv)
    from app.skills.loader import SkillRegistry
    reg = SkillRegistry(a.skills_dir, user_skills_dir=a.user_dir)
    if a.plugin:
        pdir = RAIZ / "config" / "plugins"
        reg.set_extra_dirs([(pdir / p / "skills", p) for p in a.plugin if (pdir / p / "skills").is_dir()])
    reg.reload()
    if a.lock or a.relock:
        sk = reg.get(a.skill)
        act, _ = load_suites(a.skill, Path(sk.path).parent if sk else None)
        lk = read_lock()
        if a.skill in lk and not a.relock:
            print(f"validación ya congelada para {a.skill}; usa --relock (y documenta el ADR) para cambiarla")
            return 1
        lk[a.skill] = validation_sha(act)
        LOCK.write_text(json.dumps(lk, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(f"validación congelada: {a.skill} {lk[a.skill][:12]}")
        return 0
    if a.reader == "ollama" and not a.model:
        ap.error("--reader ollama necesita --model")
    reader = OllamaReader(reg, a.model, a.base, a.seed) if a.reader == "ollama" else RouterReader(reg)
    model = OllamaModel(a.model, a.base) if a.model else None          # sin modelo: la calidad queda «no ejecutada» y el gate no pasa
    previo = None
    if a.previous_body:
        from app.skills import spec
        pr = spec.parse_text(Path(a.previous_body).read_text(encoding="utf-8"), a.skill)
        previo = pr.skill["body"] if pr.skill else None
    res = run(a.skill, reg, reader, model, seed=a.seed, previous_body=previo, previous=last_result(a.skill))
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"skills-gate-{a.skill}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{a.skill}: gate {'APROBADO' if res['gate']['passed'] else 'RECHAZADO'} ({res['reader']} · {res['model']} · semilla {a.seed})")
    for m in res["gate"]["reasons"]:
        print("  -", m)
    print(f"resultado: {out}")
    if a.record:
        if not res["real"]:
            print("--record exige lector y modelo reales (ollama): un gate simulado no activa una skill")
            return 2
        from app.skills.loader import CATEGORIES, GATES_FILE, set_review, write_gate
        rec = {"passed": res["gate"]["passed"], "sha256": res["sha256"], "fecha": res["fecha"], "model": res["model"], "seed": a.seed,
               "resultado": out.name}
        carpeta = Path(reg.get(a.skill).path).parent.parent
        if carpeta.parent == Path(a.skills_dir) and carpeta.name in CATEGORIES:
            write_gate(carpeta, a.skill, rec)                    # skill de fábrica de una categoría (config/skills/llm/gate.json)
        elif reg.get(a.skill).plugin and (carpeta / GATES_FILE).is_file():
            write_gate(carpeta, a.skill, rec)                    # 01-dic: plugin de fábrica con gate (config/plugins/<id>/skills/gate.json)
        elif not a.user_dir or set_review(Path(a.user_dir), a.skill, gate=rec) is None:
            print("no se pudo registrar: la skill no es una importada de --user-dir ni de una categoría de fábrica")
            return 2
        print(f"gate registrado ({'activa sola' if rec['passed'] else 'sigue pendiente'})")
    return 0 if res["gate"]["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
