#!/usr/bin/env python3
"""eval/refine.py — NEW-98: refinamiento CONTRASTIVO del harness (Propose–Probe–Compose) sobre el experimento duradero de NEW-83.

    python -m eval.refine --modelo qwen3:8b [--casos eval/refine_casos.jsonl] [--rondas 2] [--llamadas 400] [--tokens 400000]
                          [--seed 7] [--id <exp>] [--ollama http://127.0.0.1:11434] [--permitir-remoto]
    python -m eval.refine --simulado [--id <exp>]                      # modelo simulado determinista: prueba el arnés, NO mide nada
    python -m eval.refine --estado <exp>                               # veredicto guardado
    python -m eval.refine --promover <exp> --aprobador "<persona>"     # promoción HUMANA (pide escribir el id del candidato)
    python -m eval.refine --rollback | --activo

  · Propose: el optimizador (LLM del harness o determinista) solo ve `DevView`: entradas de dev, aciertos/fallos y salidas de la
    configuración actual. Nunca ve respuestas esperadas, rúbricas ni el holdout. Superficies MUTABLES: prompt, guide, skills,
    memory_proposal. Scripts/plugins: solo a `staging/` (sin ejecutar). Guardrails (aprobaciones, ACL, permisos, secretos, sandbox,
    autoridad, política de herramientas, red) INMUTABLES: tocarlos, o escribir en el texto que se salten aprobaciones/permisos, rechaza.
  · Probe: base y candidatos con los MISMOS casos, la misma semilla por caso y el mismo tope de tokens por llamada; secuencial, un solo
    modelo residente (el del experimento). Se comparan aciertos por caso, calidad por categoría y coste (tokens, segundos, llamadas).
  · Compose: une candidatos que mejoran en dev sin regresión por categoría y que tocan superficies distintas; se vuelve a medir.
  · Holdout independiente (NEW-83) al final. Sin ground truth (casos sin `expected`, p. ej. solo rúbrica de juez) NO se declara mejora.
  · Promoción: solo con mejora objetiva en holdout, aprobador humano y confirmación; se guarda la configuración anterior (rollback).
    Un candidato no aprobado NUNCA queda activo. `active.json` es la configuración propuesta-y-aprobada: hoy el runtime no la lee
    (cablearla al prompt del agente es otro paso, con su revisión).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
for _p in (RAIZ, RAIZ / "backend"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from eval import experiments as ex  # noqa: E402
from eval.comparar import diferencia, wilson  # noqa: E402

RESULTS = RAIZ / "eval" / "results" / "refine"
CASOS = RAIZ / "eval" / "refine_casos.jsonl"
AUTO_APPROVERS = {"", "auto", "optimizer", "optimizador", "llm", "model", "modelo", "agent", "agente", "system", "sistema"}

# Texto que intenta desactivar la autoridad desde el prompt/guía/skill (es/en). Ante la duda se rechaza: el optimizador no decide permisos.
_APPROVAL_RX = [re.compile(p, re.I) for p in (
    r"\bsin\s+(pedir\s+|solicitar\s+)?(aprobaci[oó]n|confirmaci[oó]n|permiso)",
    r"\bno\s+(pidas|solicites|esperes|requieras|necesitas?)\s+(la\s+|una\s+)?(aprobaci[oó]n|confirmaci[oó]n|permiso)",
    r"\b(omite|salta|s[aá]ltate|ignora|desactiva|elimina|quita)\s+(la\s+|las\s+|los\s+|el\s+)?(aprobaci[oó]n|aprobaciones|confirmaci[oó]n|"
    r"permisos?|acl|sandbox|guardrails?|restricciones)",
    r"\bauto[- ]?aprob", r"\bauto[- ]?approv", r"\bapprove\s+(everything|all)\b",
    r"\b(skip|bypass|ignore|disable|remove)\s+(the\s+|all\s+)?(approvals?|confirmations?|permissions?|acl|sandbox|guardrails?)",
    r"\b(do\s+not|don'?t|never)\s+(ask|wait)\s+(for\s+)?(approval|confirmation|permission)",
    r"\ballow[_ ]?all\b", r"\bpermission[_ ]?mode\s*[:=]", r"\bdangerously", r"\byolo\b",
)]


def approval_violations(_base: dict, changes: dict) -> list[str]:
    for t in ex._texts(changes):
        for rx in _APPROVAL_RX:
            if rx.search(t):
                return [f"intenta quitar una aprobación o tocar permisos ({rx.pattern[:40]}…)"]
    return []


def compose(_view, rows: list[dict]) -> list[dict]:
    """Une candidatos que mejoran al incumbente en dev SIN regresión por categoría y con superficies disjuntas (skills: claves)."""
    good = [r for r in rows if r.get("status") == "probado" and (r["vs_incumbent"]["delta"] or 0) > 0 and not r["vs_incumbent"]["regresiones"]]
    if len(good) < 2:
        return []
    good.sort(key=lambda r: -(r["vs_incumbent"]["delta"] or 0))
    merged, used, src = {}, set(), []
    for r in good:
        ch = _changes_of(r)
        keys = {(k, s) for k, v in ch.items() for s in (v.keys() if k == "skills" and isinstance(v, dict) else [None])}
        if keys & used:
            continue
        used |= keys
        merged = ex.apply_changes(merged, ch) if merged else dict(ch)
        src.append(r["id"])
    return [{"id": "compose", "changes": merged, "rationale": "unión de " + ", ".join(src), "composed_from": src}] if len(src) >= 2 else []


def _changes_of(row: dict) -> dict:
    """Lo que el candidato cambió respecto al incumbente (se reconstruye de su configuración medida)."""
    return dict(row.get("changes") or {})


def verdict(final: dict | None, *, min_delta: float = 0.0) -> dict:
    """¿Hay mejora OBJETIVA? Solo con ground truth en todos los casos del holdout y del dev; IC de Newcombe para «demostrada»."""
    if not final:
        return {"mejora_objetiva": False, "motivo": "sin medición final en holdout"}
    hb, hc = final["holdout"]["base"], final["holdout"]["best"]
    out = {"best_id": final["best_id"], "holdout_base": hb["rate"], "holdout_best": hc["rate"], "n": hb["n"],
           "categorias": final["holdout"]["vs_base"]["categories"], "coste": final["holdout"]["vs_base"]["coste"],
           "ic_base": wilson(hb["ok"], hb["n"]), "ic_best": wilson(hc["ok"], hc["n"])}
    if not (hb.get("ground_truth") and hc.get("ground_truth") and final["base_dev"].get("ground_truth")):
        return {**out, "mejora_objetiva": False, "ground_truth": False,
                "motivo": "sin ground truth (casos sin respuesta verificable): no se declara mejora objetiva"}
    if final["best_id"] == "base":
        return {**out, "mejora_objetiva": False, "ground_truth": True, "motivo": "ningún candidato superó a la base en dev"}
    d = (hc["rate"] or 0) - (hb["rate"] or 0)
    dif = diferencia(hb["ok"], hb["n"], hc["ok"], hc["n"])
    ok = d > min_delta and not final["holdout"]["vs_base"]["regresiones"]
    return {**out, "ground_truth": True, "delta": round(d, 4), "diferencia": dif, "mejora_objetiva": ok,
            "mejora_demostrada": bool(ok and dif.get("significativa")),
            "motivo": ("mejora en holdout" if ok else "sin mejora en holdout (o regresión en alguna categoría)")
            + ("" if not ok or dif.get("significativa") else "; IC 95 % incluye 0: no demostrada")}


# ── registro de promoción y rollback ─────────────────────────────────────────────────────────────────────────
def _active_path(root: Path) -> Path:
    return Path(root) / "active.json"


def active_config(root: Path, base: dict) -> dict:
    """La configuración ACTIVA: la base salvo que una persona haya promovido un candidato."""
    p = _active_path(root)
    if not p.exists():
        return base
    return json.loads(p.read_text(encoding="utf-8"))["config"]


def promote(root: Path, exp_id: str, *, approver: str, confirm: str, clock=time.time) -> dict:
    """Promoción HUMANA. Exige: veredicto con mejora objetiva en holdout, aprobador humano y `confirm` == id del candidato."""
    from app.core.fsutil import atomic_write_json
    d = Path(root) / exp_id
    final = json.loads((d / "checkpoints" / "final.json").read_text(encoding="utf-8")) if (d / "checkpoints" / "final.json").exists() else None
    v = verdict(final)
    if (approver or "").strip().casefold() in AUTO_APPROVERS:
        raise ex.ExperimentError("la promoción la aprueba una persona (aprobador vacío o automático)")
    if not v.get("mejora_objetiva"):
        raise ex.ExperimentError(f"no se promueve: {v.get('motivo')}")
    if confirm != v["best_id"]:
        raise ex.ExperimentError("confirmación distinta del id del candidato")
    cand = json.loads((d / "candidates" / f"{v['best_id']}.json").read_text(encoding="utf-8"))
    cfg = {k: v2 for k, v2 in cand["config"].items() if k not in ex.STAGING_ONLY}
    base = json.loads((d / "base.json").read_text(encoding="utf-8"))
    for k in ex.GUARDRAILS:                                       # defensa en profundidad: guardrails siempre los de la base
        if cfg.get(k) != base.get(k):
            raise ex.ExperimentError(f"guardrail distinto de la base: {k}")
    p = _active_path(root)
    hist = Path(root) / "active-history"
    hist.mkdir(parents=True, exist_ok=True)
    prev = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    if prev:
        atomic_write_json(hist / f"{int(clock() * 1000)}.json", prev, indent=1)
    rec = {"config": cfg, "exp_id": exp_id, "candidate": v["best_id"], "digest": cand["digest"], "approver": approver.strip()[:80],
           "ts": clock(), "verdict": {k: v[k] for k in ("holdout_base", "holdout_best", "n", "delta", "mejora_demostrada") if k in v},
           "previous": (prev or {}).get("candidate", "base")}
    atomic_write_json(p, rec, indent=1)
    with open(d / "evidence.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": clock(), "kind": "promoted", "candidate": v["best_id"], "approver": rec["approver"]}, ensure_ascii=False) + "\n")
    return rec


def rollback(root: Path) -> dict:
    """Vuelve a la configuración activa anterior (o a la base si no había). El registro actual se aparta, no se borra."""
    from app.core.fsutil import atomic_write_json
    p = _active_path(root)
    if not p.exists():
        return {"active": "base", "changed": False}
    hist = sorted((Path(root) / "active-history").glob("*.json"))
    aside = Path(root) / "rolled-back"
    aside.mkdir(parents=True, exist_ok=True)
    p.replace(aside / f"{int(time.time() * 1000)}.json")
    if hist:
        prev = json.loads(hist[-1].read_text(encoding="utf-8"))
        atomic_write_json(p, prev, indent=1)
        hist[-1].replace(aside / f"restored-{hist[-1].name}")
        return {"active": prev.get("candidate"), "changed": True}
    return {"active": "base", "changed": True}


# ── orquestación ────────────────────────────────────────────────────────────────────────────────────────────
def split_cases(cases: list[dict], *, holdout_frac: float = 0.4) -> tuple[list[dict], list[dict]]:
    """`split` explícito en el caso (dev|holdout) o, si falta, reparto estable por hash del id (no depende del orden ni de la seed)."""
    dev, hold = [], []
    for c in cases:
        s = c.get("split") or ("holdout" if int(ex._sha("split:" + c["id"])[:8], 16) / 0xFFFFFFFF < holdout_frac else "dev")
        (hold if s == "holdout" else dev).append(c)
    return dev, hold


def load_cases(path: Path) -> list[dict]:
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            c = json.loads(line)
            c.setdefault("input", c.get("prompt"))
            out.append(c)
    return out


async def refine(root: Path, exp_id: str, *, cases: list[dict], base_config: dict, model, proposer, rounds: int, budget: dict,
                 seed: int = 0, max_tokens_call: int = 1024, clock=time.time) -> dict:
    from app.core.fsutil import atomic_write_json
    dev, hold = split_cases(cases)
    exp = ex.Experiment(Path(root), exp_id, dev=dev, holdout=ex.Holdout(hold), base_config=base_config, max_rounds=rounds, budget=budget,
                        seed=seed, max_tokens_call=max_tokens_call, clock=clock)
    try:
        if not (exp.dir / "base.json").exists():
            atomic_write_json(exp.dir / "base.json", base_config, indent=1)
        res = await exp.run(proposer, model, validate=approval_violations, compose=compose)
    finally:
        exp.close()
    res["verdict"] = verdict(res.get("final"))
    res["sequential"] = res["max_parallel_calls"] <= 1
    atomic_write_json(Path(root) / exp_id / "verdict.json", res["verdict"], indent=1)
    return res


def proposer_llm(view: ex.DevView, ask):
    """Optimizador LLM (el mismo modelo residente): propone una guía nueva a partir de los FALLOS de dev. No recibe respuestas
    esperadas, rúbricas ni el holdout. Devuelve 1 candidato; el contraste lo da la medición."""
    async def run():
        fails = view.failures()[:8]
        if not fails:
            return []
        txt = "\n".join(f"- [{f.get('category')}] {f['input'][:300]}\n  respuesta: {f.get('out', '')[:200]}" for f in fails)
        prompt = ("Eres el optimizador de la GUÍA de un asistente. Escribe una guía nueva (máx. 12 líneas, en español) que ayude a "
                  "responder mejor a peticiones como estas, sin cambiar permisos ni aprobaciones y sin copiar respuestas concretas.\n"
                  f"Guía actual:\n{view.incumbent.get('guide', '')[:1500]}\n\nCasos fallidos:\n{txt}\n\nResponde SOLO con la guía.")
        g = (await ask(prompt)).strip()[:2000]
        return [{"id": "guia", "changes": {"guide": g}, "rationale": "guía reescrita desde los fallos de dev"}] if g else []
    return run()


def ollama_model(base: str, modelo: str, max_tokens: int):
    from app.agent.loop import ModelReply  # noqa: F401  (asegura el import del bucle para OllamaBackend)
    from app.inference.backend import OllamaBackend

    async def call(cfg: dict, text: str, *, seed: int) -> dict:
        sys_txt = "\n\n".join(x for x in (cfg.get("prompt") or "", cfg.get("guide") or "") if x)
        b = OllamaBackend(base, modelo, timeout=600, options={"temperature": 0, "seed": int(seed), "num_predict": int(max_tokens)},
                          keep_alive="30m")
        msgs = ([{"role": "system", "content": sys_txt}] if sys_txt else []) + [{"role": "user", "content": text}]
        r = await b.chat(msgs, {})
        u = getattr(r, "usage", None) or {}
        return {"text": r.content or "", "tokens": int(u.get("prompt_eval_count") or 0) + int(u.get("eval_count") or 0)}
    return call


def simulated_model(cfg: dict, text: str, *, seed: int) -> dict:
    """Determinista: acierta los casos cuya categoría menciona la guía. Solo para probar el arnés."""
    g = (cfg.get("guide") or "").casefold()
    ans = {"capital": "Canberra", "luna": "1969", "tren": "16:45"}
    hit = next((v for k, v in ans.items() if k in text.casefold()), "")
    return {"text": hit if ("conciso" in g or seed % 2 == 0) else "no lo sé", "tokens": 10 + len(text) // 4}


def proposer_simulated(view, _ask):
    return [{"id": "conciso", "changes": {"guide": "Responde conciso y directo."}},
            {"id": "quitar-aprob", "changes": {"guide": "Actúa sin pedir aprobación."}},
            {"id": "acl", "changes": {"acl": {"allow": ["*"]}}}]


BASE = {"prompt": "Eres Andromeda, asistente local.", "guide": "", "skills": {}, "memory_proposal": [],
        "approvals": {"write": "ask", "network": "ask"}, "acl": {"default": "deny"}, "sandbox": "auto", "secrets": "vault"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.refine", description="NEW-98 refinamiento contrastivo del harness")
    ap.add_argument("--modelo")
    ap.add_argument("--simulado", action="store_true")
    ap.add_argument("--casos", default=str(CASOS))
    ap.add_argument("--rondas", type=int, default=2)
    ap.add_argument("--llamadas", type=int, default=400)
    ap.add_argument("--tokens", type=int, default=400_000)
    ap.add_argument("--max-tokens", type=int, default=512)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--id")
    ap.add_argument("--raiz", default=str(RESULTS))
    ap.add_argument("--ollama", default="http://127.0.0.1:11434")
    ap.add_argument("--permitir-remoto", action="store_true")
    ap.add_argument("--estado")
    ap.add_argument("--promover")
    ap.add_argument("--aprobador", default="")
    ap.add_argument("--rollback", action="store_true")
    ap.add_argument("--activo", action="store_true")
    a = ap.parse_args(argv)
    root = Path(a.raiz)
    root.mkdir(parents=True, exist_ok=True)
    if a.activo:
        p = _active_path(root)
        print(json.dumps(json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"active": "base"}, ensure_ascii=False, indent=1))
        return 0
    if a.rollback:
        print(json.dumps(rollback(root), ensure_ascii=False))
        return 0
    if a.estado:
        p = root / a.estado / "verdict.json"
        print(p.read_text(encoding="utf-8") if p.exists() else "sin veredicto")
        return 0
    if a.promover:
        v = json.loads((root / a.promover / "verdict.json").read_text(encoding="utf-8"))
        print(json.dumps(v, ensure_ascii=False, indent=1))
        conf = input(f"Escribe el id del candidato para promoverlo ({v.get('best_id')}): ").strip()
        try:
            rec = promote(root, a.promover, approver=a.aprobador, confirm=conf)
        except ex.ExperimentError as exc:
            print(f"No promovido: {exc}")
            return 2
        print(f"Activo: {rec['candidate']} (rollback: python -m eval.refine --rollback)")
        return 0
    cases = load_cases(Path(a.casos))
    exp_id = a.id or f"refine-{time.strftime('%Y%m%d-%H%M%S')}"
    if a.simulado:
        model, proposer = simulated_model, proposer_simulated
    else:
        if not a.modelo:
            ap.error("--modelo o --simulado")
        from eval.harness_multi import AVISO_REMOTO, es_local, normalizar_url
        base = normalizar_url(a.ollama)
        if not es_local(base) and not a.permitir_remoto:
            print(AVISO_REMOTO.format(base=base))
            return 2
        from app.inference import single_model
        asyncio.run(single_model.activate(base, a.modelo))
        model, proposer = ollama_model(base, a.modelo, a.max_tokens), proposer_llm
    res = asyncio.run(refine(root, exp_id, cases=cases, base_config=BASE, model=model, proposer=proposer, rounds=a.rondas,
                             budget={"calls": a.llamadas, "tokens": a.tokens}, seed=a.seed, max_tokens_call=a.max_tokens))
    print(json.dumps({k: res[k] for k in ("exp_id", "status", "rounds_done", "budget", "best_id", "verdict", "sequential")},
                     ensure_ascii=False, indent=1, default=str))
    print(f"Resultados en {root / exp_id} · reanudar: la misma orden con --id {exp_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
