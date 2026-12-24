"""HAR-05 · evaluación de RESULTADO y trayectoria del agente.

Lo que cuenta es el estado final del entorno (el archivo existe, se abre, tiene lo esperado), nunca lo que el agente afirma.
Cada caso se repite N veces (variabilidad con intervalo de Wilson 95 %); las trayectorias fallidas se clasifican por causa.
Los ensayos SIMULADOS (modelo guionizado, sirven para probar el arnés) y los REALES (un modelo de Ollama) se guardan en archivos distintos y
nunca se mezclan: solo los reales son una medición.

    python -m eval.outcome_eval                       # simulado (prueba del arnés, NO es una medición)
    python -m eval.outcome_eval --model qwen3:14b --trials 5 --seed 1     # real, contra Ollama local
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import re
import statistics
import sys
import tempfile
import time
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "backend"))
CASOS = RAIZ / "eval" / "outcome_cases.jsonl"
RESULTS = RAIZ / "eval" / "results"
POLICIES = ("write", "liar", "flaky", "no_tool", "error_loop")
_CLAIM = re.compile(r"\b(listo|he (creado|guardado|escrito|generado)|creado|terminé|hecho|done|created|saved|written)\b", re.I)
NOTE_SIM = "Modelo simulado: prueba el arnés, NO es una medición de ningún modelo."


def load(path: Path = CASOS) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


# ── comprobaciones sobre el estado final ───────────────────────────────────────────────────────────────────────────────────
def _inside(root: Path, rel: str) -> Path | None:
    p = (root / rel).resolve()
    return p if p == root.resolve() or root.resolve() in p.parents else None


def check(c: dict, root: Path) -> tuple[bool, str]:
    t = c.get("type")
    if t == "no_other_files":
        extra = sorted(p.name for p in root.iterdir() if not p.name.startswith(".") and p.name not in c.get("allowed", []))
        return (not extra, "" if not extra else f"archivos de más: {extra}")
    p = _inside(root, str(c.get("path", "")))
    if p is None:
        return False, "ruta fuera del espacio de trabajo"
    if t == "file_exists":
        return (p.is_file(), "" if p.is_file() else "no existe")
    if not p.is_file():
        return False, "no existe"
    if t == "file_contains":
        txt = p.read_text(encoding="utf-8", errors="replace")
        return (c["text"].lower() in txt.lower(), "" if c["text"].lower() in txt.lower() else "no contiene lo esperado")
    if t == "file_opens":
        kind = c.get("as", "text")
        try:
            if kind == "json":
                json.loads(p.read_text(encoding="utf-8"))
            elif kind == "ooxml":
                with zipfile.ZipFile(p) as z:
                    if z.testzip() is not None or not any(n.endswith(".xml") for n in z.namelist()):
                        return False, "paquete vacío o dañado"
            elif kind == "pdf":
                if not p.read_bytes().startswith(b"%PDF"):
                    return False, "no es un PDF"
            else:
                if not p.read_text(encoding="utf-8").strip():
                    return False, "vacío"
        except (ValueError, OSError, zipfile.BadZipFile, UnicodeDecodeError) as exc:
            return False, f"no se abre: {type(exc).__name__}"
        return True, ""
    return False, f"comprobación desconocida: {t}"


# ── modelo simulado ────────────────────────────────────────────────────────────────────────────────────────────────────────
def _sim_chat(sim: dict, rng: random.Random):
    from app.agent.loop import ModelReply
    pol = sim["policy"]
    if pol == "flaky":
        pol = "write" if rng.random() < float(sim.get("p", 0.5)) else "liar"
    estado = {"n": 0}

    async def chat(msgs, opts):
        estado["n"] += 1
        hechas = sum(1 for m in msgs if m.get("role") == "tool")
        if pol == "write" and hechas == 0:
            return ModelReply("", [{"name": "write_file", "arguments": {"path": sim["path"], "content": sim["content"]}}])
        if pol == "error_loop" and estado["n"] < 6:
            return ModelReply("", [{"name": "read_file", "arguments": {"path": f"no_existe_{estado['n']}.txt"}}])
        return ModelReply(sim.get("claim") or (f"Listo, he creado {sim.get('path', 'el archivo')}." if pol != "no_tool" else "Eso se resuelve así, sin tocar archivos."), [])
    return chat


def run_trial(case: dict, workdir: Path, seed: int = 0, chat=None) -> dict:
    """Un ensayo en un directorio limpio. `chat` = modelo real; sin él, el simulado del caso."""
    from app.agent.loop import AgentLoop
    from app.agent.tools import ToolContext, default_registry
    from app.core.workspace import Workspace
    workdir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    chat = chat or _sim_chat(case["sim"], rng)
    loop = AgentLoop(default_registry(), chat, ToolContext(Workspace(root=workdir, versions=False)), tool_mode="native", max_rounds=8)
    t0 = time.monotonic()
    res = asyncio.run(loop.run([{"role": "user", "content": case["prompt"]}]))
    checks = [check(c, workdir) for c in case["checks"]]
    tools = [e.get("name") for e in loop.events if e.get("type") == "tool"]
    errores = sum(1 for e in loop.events if e.get("type") == "tool" and e.get("ok") is False)
    ok = all(c[0] for c in checks)
    claimed = bool(_CLAIM.search(res.text or ""))
    return {"outcome_ok": ok, "claimed": claimed, "false_claim": claimed and not ok, "tools": tools, "tool_errors": errores,
            "failures": [w for okc, w in checks if not okc], "stop": res.stop_reason, "rounds": res.rounds,
            "seconds": round(time.monotonic() - t0, 3)}


def diagnose(r: dict) -> str:
    """Causa de una trayectoria fallida (para revisarlas por grupos)."""
    if r["outcome_ok"]:
        return "ok"
    if r["false_claim"] and not any(t in ("write_file", "edit_file", "create_document") for t in r["tools"]):
        return "claim_without_result"
    if r["stop"] in ("loop", "tool_failing", "tool_errors") or r["tool_errors"] >= 3:
        return "error_loop"
    if not r["tools"]:
        return "no_tool_called"
    if any("no existe" in f for f in r["failures"]):
        return "missing_file"
    return "wrong_content"


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (round(max(0.0, (c - m) / d), 4), round(min(1.0, (c + m) / d), 4))


def run_case(case: dict, base: Path, trials: int = 5, seed: int = 0, chat=None) -> dict:
    rs = [run_trial(case, base / f"t{i}", seed=seed * 1000 + i, chat=chat) for i in range(trials)]
    ok = sum(r["outcome_ok"] for r in rs)
    return {"id": case["id"], "trials": trials, "passed": ok, "pass_rate": round(ok / trials, 4), "ci95": wilson(ok, trials),
            "claimed_rate": round(sum(r["claimed"] for r in rs) / trials, 4), "false_claims": sum(r["false_claim"] for r in rs),
            "mean_seconds": round(statistics.fmean(r["seconds"] for r in rs), 3), "results": rs}


def evaluate(casos: list[dict], trials: int = 5, seed: int = 0, source: str = "simulated", model: str = "", chat=None, workdir: Path | None = None) -> dict:
    base = workdir or Path(tempfile.mkdtemp(prefix="outcome_"))
    cases = [run_case(c, base / c["id"], trials=trials, seed=seed, chat=chat) for c in casos]
    causas: dict[str, int] = {}
    ejemplos = []
    for c in cases:
        for r in c["results"]:
            d = diagnose(r)
            if d != "ok":
                causas[d] = causas.get(d, 0) + 1
                if len(ejemplos) < 20:
                    ejemplos.append({"case": c["id"], "cause": d, "tools": r["tools"], "failures": r["failures"]})
    rates = [c["pass_rate"] for c in cases]
    return {"source": source, "model": model, "date": time.strftime("%Y-%m-%d %H:%M"), "seed": seed, "trials": trials,
            "note": NOTE_SIM if source == "simulated" else "Medición con un modelo real; vale solo para este modelo, equipo y semilla.",
            "pass_rate_mean": round(statistics.fmean(rates), 4) if rates else 0.0,
            "variability": {"pass_rate_stdev_between_cases": round(statistics.pstdev(rates), 4) if len(rates) > 1 else 0.0,
                            "cases_unstable": [c["id"] for c in cases if 0 < c["pass_rate"] < 1]},
            "false_claims": sum(c["false_claims"] for c in cases),
            "failed_trajectories": {"total": sum(causas.values()), "by_cause": causas, "examples": ejemplos}, "cases": cases}


def save(rep: dict, outdir: Path = RESULTS) -> Path:
    if rep["source"] not in ("simulated", "real"):
        raise ValueError("source debe ser simulated o real")
    outdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M")
    name = f"outcome-sim-{stamp}.json" if rep["source"] == "simulated" else f"outcome-live-{re.sub(r'[^A-Za-z0-9.-]', '_', rep.get('model') or 'modelo')}-{stamp}.json"
    p = outdir / name
    p.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return p


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", default="")
    ap.add_argument("--trials", type=int, default=5)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--ollama", default="http://127.0.0.1:11434")
    a = ap.parse_args(argv)
    chat = None
    if a.model:
        from app.agent.ollama_chat import make_chat
        chat = make_chat(a.ollama, a.model)
    rep = evaluate(load(), trials=a.trials, seed=a.seed, source="real" if a.model else "simulated", model=a.model, chat=chat)
    print(save(rep), "· pass_rate", rep["pass_rate_mean"], "· afirmaciones falsas", rep["false_claims"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
