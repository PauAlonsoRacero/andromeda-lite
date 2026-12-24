"""Conserva una medición sin incluir prompts, contenido, rutas ni argumentos del modelo."""

import argparse
import json
from pathlib import Path


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("{")]


def catalog(path):
    meta, *calls = rows(path)
    cases = [
        {
            k: row[k]
            for k in ("tool", "called", "cycle", "valid", "exact", "s", "elapsed", "tokens", "input")
            if k in row
        }
        for row in calls
    ]
    return dict(
        model=meta["model"],
        digest=meta["digest"],
        pool=meta["pool"],
        ollama=meta["ollama"],
        selected=sum(r.get("called") == r["tool"] for r in cases),
        valid=sum(r["valid"] for r in cases),
        exact=sum(r["exact"] for r in cases),
        cases=cases,
    )


def snapshot(native, check, soak, multi, docs):
    report = catalog(native)
    checks = rows(check)
    handlers = {r["tool"]: {k: r[k] for k in ("normalized", "ms", "mode", "ok")} for r in checks}
    cases = report["cases"]
    if len(handlers) != len(checks) or len(handlers) != len(cases) or set(handlers) != {r["tool"] for r in cases}:
        raise ValueError("Se necesita una ronda completa y un resultado por herramienta")
    return dict(catalog=report, handlers=handlers, load=rows(soak), sequence=rows(multi), docs=rows(docs)[-1])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("native", "check", "soak", "multi", "docs", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    result = snapshot(args.native, args.check, args.soak, args.multi, args.docs)
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
        file.write("\n")
