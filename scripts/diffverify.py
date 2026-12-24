"""scripts/diffverify.py — NEW-97: verificación diferencial (base = git HEAD, solo lectura) y detector de tests debilitados.

Uso:
  python scripts/diffverify.py tests [--paths tests/a.py ...]          # exit 1 si hay hallazgos sin excepción aprobada (ADR)
  python scripts/diffverify.py replay --recording grabacion.json [--config NOMBRE] [--cancel-after N] [--out carpeta]
La grabación es {"chunks": ["...texto..."]} o {"chunks_b64": [...]}: una salida del modelo YA grabada (no se llama al modelo).
El informe solo lleva fingerprints sin texto (etapa/pieza/offset/longitud), el SHA y la configuración. Nunca commit/push/deploy.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "backend"))

from app.core import diffverify as dv  # noqa: E402

MODULO = "backend/app/providers/ollama_http.py"
EXCEPCIONES = RAIZ / "docs" / "dev" / "test-weakening-exceptions.json"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("tests")
    t.add_argument("--paths", nargs="*")
    r = sub.add_parser("replay")
    r.add_argument("--recording", required=True)
    r.add_argument("--config", default="default")
    r.add_argument("--cancel-after", type=int)
    r.add_argument("--out")
    r.add_argument("--keep", type=int, default=20)
    a = ap.parse_args(argv)
    if a.cmd == "tests":
        res = dv.check_against_head(RAIZ, a.paths, dv.load_exceptions(EXCEPCIONES))
        print(json.dumps({"findings": res}, ensure_ascii=False, indent=1))
        return 1 if any(not x["approved"] for x in res) else 0
    src = dv.head_source(RAIZ, MODULO)
    if src is None:
        print("sin versión base en HEAD", file=sys.stderr)
        return 2
    import importlib
    base = dv.load_module_from_source(src, "_diffverify_base_ollama_http")
    cand = importlib.import_module("app.inference.ollama_http")
    rec = dv.Recording.from_json(json.loads(Path(a.recording).read_text(encoding="utf-8")))
    rep = dv.run_differential_sync(base, cand, rec, cancel_after=a.cancel_after, config=a.config, sha=dv.head_sha(RAIZ))
    txt = json.dumps(rep, ensure_ascii=False, indent=1)
    if a.out:
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / f"diffverify-{int(time.time())}.json").write_text(txt, encoding="utf-8")
        dv.prune_reports(out, a.keep)
    print(txt)
    return 1 if rep["diffs"] else 0


if __name__ == "__main__":
    sys.exit(main())
