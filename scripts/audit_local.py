"""Mediciones locales reproducibles. Datos sintéticos, sin iniciar Ollama."""
import argparse
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/"backend"), str(ROOT/"cli")]


def measure(fn, repeats):
    times = []
    for _ in range(repeats):
        start = time.perf_counter()
        fn()
        times.append(round((time.perf_counter()-start)*1000,3))
    return dict(n=repeats,first_ms=times[0],median_ms=statistics.median(times[1:]),max_ms=max(times))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", action="store_true", help="Regenerar catálogo de desarrollo")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(ANDROMEDA_DATA_DIR=tmp, ANDROMEDA_SECRETS_BACKEND="file",
                          ANDROMEDA_ENVIRONMENT="test", ANDROMEDA_WORKSPACE=tmp)
        os.environ.pop("ANDROMEDA_SEARCH_CONSENT_ASSUME", None)
        import andromeda_cli as cli
        from app.agent.permission_matrix import calcular
        from app.memory.recall import render_lines
        from app.agent.phase_router import Signals, signal_features
        from app.agent.permissions import PermissionEngine
        from app.agent.permission_matrix import registro_completo
        from app.core.workspace import Workspace
        rows = calcular()
        invalid = [r["tool"] for r in rows if any(r[k] not in ("ask","allow","deny") for k in ("ask","plan","accept_edits"))]
        registry = registro_completo()
        for row in rows:
            params = registry.get(row["tool"]).parameters
            row["required"] = list(params.get("required", []))
            row["parameters"] = sorted(params.get("properties", {}))
        if args.catalog and not invalid:
            out = ROOT/"docs/dev/studio-tools.json"
            out.write_text(json.dumps(rows, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
        engine = PermissionEngine(registry, Workspace(root=Path(tmp)), mode="ask")
        items = [{"content":f"Curso de programación en Python, tema {n%200}.", "created":"2026-03-01"} for n in range(1000)]
        sig = Signals(plan=[dict(text="Comprueba y corrige",status="pending")],last_tools=[],forced=None,prompt_complex=True,rnd=4)
        stats = {"permission_100":measure(lambda:[engine.decide("read_file",dict(path="nota.txt")) for _ in range(100)],21),
                 "phase_features_100":measure(lambda:[signal_features(sig) for _ in range(100)],21),
                 "memory_1000":measure(lambda:render_lines(items),31),
                 "routes":measure(lambda:cli.studio_index(ROOT,"routes","/api/code"),5),
                 "symbols":measure(lambda:cli.studio_index(ROOT,"symbols","AgentLoop"),5)}
        print(json.dumps(dict(metrics=stats,tools=len(rows),errors=invalid,permissions=rows),indent=2))
        return int(bool(invalid))


if __name__=="__main__":
    sys.exit(main())
