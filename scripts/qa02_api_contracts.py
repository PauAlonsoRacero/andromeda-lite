#!/usr/bin/env python3
"""QA-02 — contratos de API y autorización, operación por operación.

Para cada operación de /api comprueba, sin efectos reales (todo lo rechaza el middleware o la validación de FastAPI
ANTES de llegar al handler; la app se crea sin lifespan):

  · sin token            → 403 y motivo exacto «Token de sesión ausente o inválido.» (escrituras; y lecturas con P32)
  · token falso          → 403, mismo motivo
  · origen ajeno         → 403 «Origen no permitido.» (escrituras)
  · Content-Type no JSON → 415 «Content-Type debe ser application/json.» (escrituras)
  · cuerpo inválido      → 422 con `detail[].loc` (solo operaciones con esquema de cuerpo declarado)
  · caso positivo        → la prueba que declara tests/manifests/inventario.json (estado «cubierta»)

No acepta «cualquier 4xx»: compara código Y motivo.

Uso:  scripts/qa02_api_contracts.py            → escribe docs/dev/qa02-cobertura-api.md
      scripts/qa02_api_contracts.py --check    → falla si algún contrato no se cumple o el informe está desfasado
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "docs/dev/qa02-cobertura-api.md"
MSG_TOKEN = "Token de sesión ausente o inválido."
MSG_ORIGIN = "Origen no permitido."
MSG_CTYPE = "Content-Type debe ser application/json."
WRITE = ("POST", "PUT", "PATCH", "DELETE")

# Lista de exclusión justificada para el caso «cuerpo inválido» (no para la autorización, que no tiene excepciones).
EXCLUIR_CUERPO: dict[str, str] = {}


def _concrete(path: str) -> str:
    path = re.sub(r"\{[^}:]+:path\}", "qa02/x", path)
    return re.sub(r"\{[^}]+\}", "qa02-x", path)


def _app():
    sys.path.insert(0, str(ROOT / "backend"))
    os.environ.setdefault("ANDROMEDA_ENVIRONMENT", "test")
    os.environ.setdefault("ANDROMEDA_DATA_DIR", tempfile.mkdtemp(prefix="qa02-"))
    from app import create_app
    return create_app()


def operations(app) -> list[tuple[str, str, object]]:
    from fastapi.routing import APIRoute
    ops = []

    def recorrer(rutas, prefijo=""):
        # FastAPI reciente guarda cada include_router como nodo perezoso (_IncludedRouter): se baja al router original.
        for r in rutas:
            if type(r).__name__ == "_IncludedRouter":
                recorrer(r.original_router.routes, prefijo + (getattr(r.include_context, "prefix", "") or ""))
            elif isinstance(r, APIRoute):
                path = prefijo + r.path
                if path.startswith("/api/"):
                    for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
                        ops.append((m, path, r))
    recorrer(app.routes)
    vistos, out = set(), []
    for o in sorted(ops, key=lambda x: (x[1], x[0])):
        if (o[0], o[1]) not in vistos:
            vistos.add((o[0], o[1]))
            out.append(o)
    return out


def _body_schema(route) -> bool:
    bf = getattr(route, "body_field", None)
    if bf is None:
        return False
    ann = getattr(getattr(bf, "field_info", None), "annotation", None)
    return ann not in (None, object) and "Any" not in str(ann)


def _err(resp) -> str:
    try:
        return (resp.json() or {}).get("error", "")
    except Exception:                                       # noqa: BLE001
        return ""


def check_all() -> list[dict]:
    from fastapi.testclient import TestClient
    app = _app()
    from app.middleware_security import _PUBLIC_READS, TOKEN_HEADER
    token = app.state.session_token
    inv = json.loads((ROOT / "tests/manifests/inventario.json").read_text(encoding="utf-8"))["rutas_http"]
    c = TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False)          # sin `with`: no arranca el lifespan
    filas = []
    for metodo, ruta, route in operations(app):
        url = _concrete(ruta)
        fila = {"op": f"{metodo} {ruta}", "fallos": []}
        if metodo in WRITE:
            r = c.request(metodo, url, json={}, headers={TOKEN_HEADER: ""})
            fila["sin_token"] = r.status_code == 403 and _err(r) == MSG_TOKEN
            r = c.request(metodo, url, json={}, headers={TOKEN_HEADER: "qa02-falso"})
            fila["token_falso"] = r.status_code == 403 and _err(r) == MSG_TOKEN
            r = c.request(metodo, url, json={}, headers={TOKEN_HEADER: token, "Origin": "https://evil.example"})
            fila["origen"] = r.status_code == 403 and _err(r) == MSG_ORIGIN
            r = c.request(metodo, url, content=b"a=1", headers={TOKEN_HEADER: token, "Content-Type": "text/plain"})
            fila["content_type"] = r.status_code == 415 and _err(r) == MSG_CTYPE
            if _body_schema(route) and fila["op"] not in EXCLUIR_CUERPO:
                r = c.request(metodo, url, content=b'"qa02-invalido"',
                              headers={TOKEN_HEADER: token, "Content-Type": "application/json"})
                det = (r.json() or {}).get("detail") if r.headers.get("content-type", "").startswith("application/json") else None
                fila["cuerpo"] = r.status_code == 422 and isinstance(det, list) and all(
                    isinstance(d, dict) and d.get("loc") and d["loc"][0] in ("body", "path", "query") for d in det)
            else:
                fila["cuerpo"] = None
        elif ruta.rstrip("/") in _PUBLIC_READS:
            fila["sin_token"] = None                        # pública a propósito: no se llama (llegaría al handler)
        else:
            app.state.token_on_reads = True
            try:
                r = c.request(metodo, url, headers={TOKEN_HEADER: ""})
            finally:
                app.state.token_on_reads = False
            fila["sin_token"] = r.status_code == 403 and _err(r) == MSG_TOKEN
        e = inv.get(fila["op"]) or {}
        fila["positivo"] = e.get("prueba") if e.get("estado") == "cubierta" else None
        fila["fallos"] = [k for k in ("sin_token", "token_falso", "origen", "content_type", "cuerpo") if fila.get(k) is False]
        filas.append(fila)
    return filas


def render(filas: list[dict]) -> str:
    def m(v):
        return "—" if v is None else ("✓" if v else "✗")
    n = len(filas)
    esc = [f for f in filas if f["op"].split()[0] in WRITE]
    con_pos = sum(1 for f in filas if f["positivo"])
    con_cuerpo = sum(1 for f in esc if f.get("cuerpo") is not None)
    out = ["# QA-02 · Cobertura de contratos de API por operación", "",
           "Generado por `scripts/qa02_api_contracts.py` (no editar a mano; `--check` lo vigila en CI).", "",
           f"- Operaciones /api: **{n}** (escrituras: {len(esc)}, lecturas: {n - len(esc)})",
           f"- Rechazo sin token con motivo exacto: **{sum(1 for f in filas if f.get('sin_token'))}/"
           f"{sum(1 for f in filas if f.get('sin_token') is not None)}**",
           f"- Escrituras con esquema de cuerpo y rechazo 422 comprobado: **{con_cuerpo}/{len(esc)}** "
           "(el resto valida en el handler)",
           f"- Operaciones con caso positivo identificado en el inventario (QA-01): **{con_pos}/{n}**",
           f"- Contratos incumplidos: **{sum(1 for f in filas if f['fallos'])}**", "",
           "Leyenda: ✓ cumple (código y motivo) · ✗ incumple · — no aplica.", "",
           "| Operación | Sin token | Token falso | Origen ajeno | Content-Type | Cuerpo inválido | Caso positivo |",
           "|---|---|---|---|---|---|---|"]
    for f in filas:
        out.append(f"| `{f['op']}` | {m(f.get('sin_token'))} | {m(f.get('token_falso'))} | {m(f.get('origen'))} | "
                   f"{m(f.get('content_type'))} | {m(f.get('cuerpo'))} | {('`' + f['positivo'] + '`') if f['positivo'] else 'pendiente'} |")
    return "\n".join(out) + "\n"


def main(argv: list[str]) -> int:
    filas = check_all()
    texto = render(filas)
    malos = [f for f in filas if f["fallos"]]
    for f in malos:
        print(f"incumple: {f['op']} → {', '.join(f['fallos'])}")
    if "--check" in argv:
        if not REPORT.exists() or REPORT.read_text(encoding="utf-8") != texto:
            print("docs/dev/qa02-cobertura-api.md desfasado: ejecuta scripts/qa02_api_contracts.py")
            return 1
        return 1 if malos else 0
    REPORT.write_text(texto, encoding="utf-8")
    print(f"{len(filas)} operaciones · {len(malos)} incumplen · informe en {REPORT.relative_to(ROOT)}")
    return 1 if malos else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
