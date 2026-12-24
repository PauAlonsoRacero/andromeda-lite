#!/usr/bin/env python3
"""F87 — ¿existen en la biblioteca de Ollama todas las etiquetas del catálogo? (CI semanal)

Consulta el registro público (`registry.ollama.ai`, API de manifiestos tipo OCI) para cada etiqueta de
`model_catalog.CATALOG` y marca como obsoletas las de una lista fija. Sale 1 si alguna no existe.
Uso: python scripts/check_model_catalog.py [--json] [--offline]
`--offline` solo valida la forma de las etiquetas (sin red). Se puede inyectar `fetch` para las pruebas.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

REGISTRY = "https://registry.ollama.ai/v2/library/{model}/manifests/{tag}"
OBSOLETE = {"gemma:2b", "codellama:7b", "mixtral:8x7b"}   # los citados en el análisis; ampliar al revisar la biblioteca
ACCEPT = "application/vnd.docker.distribution.manifest.v2+json"


def split_tag(name: str) -> tuple[str, str]:
    model, _, tag = name.partition(":")
    return model, (tag or "latest")


def exists_in_registry(name: str, timeout: float = 15.0) -> bool | None:
    """True/False si el registro responde 200/404; None si no se pudo comprobar (red, 5xx): no cuenta como fallo."""
    model, tag = split_tag(name)
    req = urllib.request.Request(REGISTRY.format(model=model, tag=tag), method="HEAD", headers={"Accept": ACCEPT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310 — URL https fija
            return r.status == 200
    except urllib.error.HTTPError as e:
        return False if e.code == 404 else None
    except Exception:
        return None


def check(names: list[str], fetch=exists_in_registry, offline: bool = False) -> dict:
    res = {"missing": [], "unknown": [], "obsolete": [], "bad_format": [], "ok": [], "checked": len(names)}
    for n in names:
        model, tag = split_tag(n)
        if not model or " " in n or not tag:
            res["bad_format"].append(n); continue
        if n in OBSOLETE:
            res["obsolete"].append(n)
        if offline:
            res["ok"].append(n); continue
        e = fetch(n)
        (res["ok"] if e else res["unknown"] if e is None else res["missing"]).append(n)
    return res


# Fase 0.5 — guardia de licencias: ningún modelo del catálogo recomendado puede tener licencia no comercial o restrictiva conocida.
# Se comprueba por nombre/familia (lista de prohibidos del maestro 1.2) y por el texto de la licencia declarada en la ficha.
FORBIDDEN_NAMES = ("jina-reranker", "jina-embeddings", "jinaai", "xlam", "embeddinggemma", "functiongemma")
FORBIDDEN_LICENSE = ("cc by-nc", "cc-by-nc", "non-commercial", "noncommercial", "no comercial", "gemma terms", "gemma license",
                     "research only", "agpl", "sspl", "busl")


def check_licenses(catalog: list[dict]) -> list[str]:
    """Devuelve una línea por incumplimiento. Una ficha sin licencia también cuenta (no se recomienda lo que no se ha leído)."""
    bad = []
    for m in catalog:
        name, lic = m.get("name", "?"), str(m.get("license") or "").strip()
        low = f"{name} {m.get('family', '')}".lower()
        if any(f in low for f in FORBIDDEN_NAMES):
            bad.append(f"{name}: modelo en la lista de prohibidos")
        if not lic:
            bad.append(f"{name}: sin licencia declarada")
        elif any(f in lic.lower() for f in FORBIDDEN_LICENSE):
            bad.append(f"{name}: licencia restrictiva ({lic})")
    return bad


def catalog_names() -> list[str]:
    from app.core.model_catalog import CATALOG
    return [m["name"] for m in CATALOG]


def main(argv: list[str]) -> int:
    r = check(catalog_names(), offline="--offline" in argv)
    from app.core.model_catalog import CATALOG
    r["license_violations"] = check_licenses(CATALOG)
    if "--json" in argv:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print(f"{r['checked']} etiquetas · {len(r['ok'])} ok · {len(r['missing'])} no existen · {len(r['unknown'])} sin comprobar · {len(r['obsolete'])} obsoletas")
        for k in ("missing", "bad_format", "obsolete", "unknown"):
            for n in r[k]:
                print(f"  [{k}] {n}")
    for v in r["license_violations"]:
        print(f"  [licencia] {v}")
    return 1 if r["missing"] or r["bad_format"] or r["license_violations"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
