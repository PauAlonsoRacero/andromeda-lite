"""mlops/eval_history.py — histórico COMPARABLE de evaluaciones por modelo (ENV-MLOPS-03).

`eval/evaluar.py` deja un JSON por ejecución en `eval/results/` (uno por modelo dentro). Eso no permite ver «¿este modelo empeoró
desde la última vez?». Aquí se ingieren esos archivos (idempotente: la clave es `archivo + modelo`) en un almacén SQLite
transaccional y se comparan SOLO ejecuciones comparables:

  · misma huella de plan (`plan_sha`: mismos bancos y tamaño) y mismo perfil;
  · el digest del modelo puede cambiar (un `ollama pull` nuevo del mismo tag): se compara igual pero se marca `digest_changed`,
    porque es justo el caso «el modelo nuevo empeora» que interesa avisar;
  · si cambió la huella del código evaluado (`huella_codigo`) se marca `code_changed`: la diferencia puede ser del harness, no del
    modelo. Solo se anota si el JSON la trae (evaluar.py la guarda desde ENV-MLOPS-03).

Regresión de un banco = cae más que `tol` (por defecto 0,10) Y la nueva puntuación queda por debajo del límite inferior del IC95
anterior cuando el JSON lo trae (con n pequeños, una caída de 0,2 puede ser ruido y no se grita).
"""
from __future__ import annotations

import time
from pathlib import Path

from app.platform_support.fsutil import read_json_or
from app.mlops.docstore import DocStore

TOL = 0.10
_MAX_RUNS = 400


def _new() -> dict:
    return {"runs": []}


def _resumen(bench: dict) -> dict:
    out = {}
    for k, b in (bench or {}).items():
        if isinstance(b, dict) and b.get("estado") == "ok" and isinstance(b.get("puntuacion"), (int, float)):
            ic = b.get("ic95") if isinstance(b.get("ic95"), list) and len(b.get("ic95")) == 2 else [None, None]
            out[k] = {"score": float(b["puntuacion"]), "n": int(b.get("n_items") or b.get("n") or 0), "ic_lo": ic[0], "ic_hi": ic[1]}
    return out


class EvalHistory:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._doc = DocStore(self.path, _new)

    def ingest_file(self, path: str | Path) -> int:
        """Añade las ejecuciones de un JSON de `eval.evaluar`. Devuelve cuántas son nuevas."""
        p = Path(path)
        d = read_json_or(p, None) if p.suffix == ".json" else None
        if not isinstance(d, dict) or d.get("herramienta") != "eval.evaluar" or not isinstance(d.get("modelos"), dict):
            return 0
        nuevas = 0
        with self._doc.tx() as data:
            data.setdefault("runs", [])
            vistos = {(r["file"], r["model"]) for r in data["runs"]}
            for modelo, m in d["modelos"].items():
                if not isinstance(m, dict) or (p.name, modelo) in vistos:
                    continue
                res = _resumen(m.get("benchmarks"))
                if not res:
                    continue
                digest = ((m.get("ficha") or {}).get("digest")) or ((m.get("clase") or {}).get("digest")) or ""
                andr = [v["score"] for k, v in res.items() if (m["benchmarks"].get(k) or {}).get("seccion") == "andromeda"]
                todos = [v["score"] for v in res.values()]
                base = andr or todos
                data["runs"].append({
                    "file": p.name, "model": modelo, "digest": digest, "date": str(d.get("fecha") or ""),
                    "plan_sha": str(d.get("plan_sha") or ""), "profile": str(d.get("perfil") or ""),
                    "code_fingerprint": str(d.get("huella_codigo") or ""),
                    "index": round(sum(base) / len(base), 4) if base else None, "benchmarks": res,
                    "from_cache": bool(m.get("de_cache")), "ingested_at": time.time()})
                nuevas += 1
            data["runs"].sort(key=lambda r: (r["date"], r["file"]))
            del data["runs"][:-_MAX_RUNS]
        return nuevas

    def scan(self, directory: str | Path) -> int:
        d = Path(directory)
        if not d.is_dir():
            return 0
        return sum(self.ingest_file(f) for f in sorted(d.glob("evaluacion-*.json")))

    def runs(self, model: str | None = None) -> list[dict]:
        rs = self._doc.read().get("runs", [])
        return [r for r in rs if not model or r["model"] == model]

    def models(self) -> list[str]:
        return sorted({r["model"] for r in self.runs()})

    def compare(self, model: str, tol: float = TOL) -> dict:
        """Última ejecución frente a la anterior COMPARABLE del mismo modelo."""
        rs = self.runs(model)
        out = {"model": model, "runs": len(rs), "comparable": False, "regressions": [], "improvements": [],
               "digest_changed": False, "code_changed": False, "latest": None, "previous": None}
        if not rs:
            return out
        last = rs[-1]
        out["latest"] = {k: last[k] for k in ("file", "date", "digest", "index")}
        prev = next((r for r in reversed(rs[:-1]) if r["plan_sha"] == last["plan_sha"] and r["profile"] == last["profile"]), None)
        if prev is None:
            return out
        out["previous"] = {k: prev[k] for k in ("file", "date", "digest", "index")}
        out["comparable"] = True
        out["digest_changed"] = bool(prev["digest"] and last["digest"] and prev["digest"] != last["digest"])
        out["code_changed"] = bool(prev["code_fingerprint"] and last["code_fingerprint"] and prev["code_fingerprint"] != last["code_fingerprint"])
        for k, new in last["benchmarks"].items():
            old = prev["benchmarks"].get(k)
            if not old:
                continue
            delta = round(new["score"] - old["score"], 4)
            fila = {"benchmark": k, "from": old["score"], "to": new["score"], "delta": delta, "n": new["n"]}
            lo = old.get("ic_lo")
            if delta <= -tol and (lo is None or new["score"] < lo):
                out["regressions"].append(fila)
            elif delta >= tol:
                out["improvements"].append(fila)
        return out

    def regressions(self, tol: float = TOL) -> list[dict]:
        """Modelos cuya última evaluación empeora respecto a la comparable anterior (para /api/alerts)."""
        out = []
        for m in self.models():
            c = self.compare(m, tol)
            if c["regressions"]:
                out.append(c)
        return out
