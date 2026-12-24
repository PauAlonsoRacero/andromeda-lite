#!/usr/bin/env python3
"""HAR-01 — Matriz única de permisos, GENERADA desde el motor (agent/permissions.PermissionEngine).

Para cada herramienta del agente (registro completo, todas las capacidades activadas) calcula su riesgo declarado
y la decisión del motor en cada modo (ask, accept_edits, plan) con argumentos neutros dentro del workspace.
El riesgo de cada herramienta debe estar REVISADO en tests/manifests/riesgo_herramientas.json; una herramienta nueva
sin entrada hace fallar la prueba (falla cerrado).

  python scripts/permission_matrix.py              # escribe docs/dev/matriz-permisos.md
  python scripts/permission_matrix.py --check      # falla si el documento o el manifiesto no coinciden con el motor
  python scripts/permission_matrix.py --update     # añade al manifiesto lo nuevo como «sin_revisar» y regenera
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "backend"))
DOC = RAIZ / "docs" / "dev" / "matriz-permisos.md"
MANIFIESTO = RAIZ / "tests" / "manifests" / "riesgo_herramientas.json"


from app.agent.permission_matrix import MODOS, calcular, registro_completo, riesgo_declarado  # noqa: E402,F401 — núcleo compartido con UI-03


def _registro():
    return registro_completo()


def matriz() -> list[dict]:
    import os
    previo = os.environ.get("ANDROMEDA_DATA_DIR")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as datos:      # Windows no borra index.db mientras siga abierto
        # Datos vacíos y propios: la matriz describe la configuración DE SERIE, no la de quien la genera.
        os.environ["ANDROMEDA_DATA_DIR"] = datos
        from app.core import search_settings as _ss
        _consent = _ss.consented
        _ss.consented = lambda *a, **k: False        # de serie: la búsqueda web aún no está consentida (después, allow)
        try:
            return calcular(_registro())
        finally:
            _ss.consented = _consent
            if previo is None:
                os.environ.pop("ANDROMEDA_DATA_DIR", None)
            else:
                os.environ["ANDROMEDA_DATA_DIR"] = previo


def documento(filas: list[dict]) -> str:
    cab = ["# Matriz de permisos del agente (HAR-01)", "",
           "**Documento GENERADO** por `scripts/permission_matrix.py` desde `agent/permissions.PermissionEngine`. No lo edites "
           "a mano: `python scripts/permission_matrix.py`. La prueba `tests/test_v10_har01_matriz.py` falla si no coincide.", "",
           "Decisión con argumentos neutros dentro del workspace (`allow` = sin preguntar, `ask` = pide aprobación, `deny` = "
           "bloqueado). Las reglas declarativas del proyecto (`policy.yaml`), el contenido externo (Regla de Dos) y las "
           "rutas fuera del workspace o sensibles cambian la decisión caso a caso: ver `docs/dev/adr-sec07-permisos.md`. "
           "`web_search` pasa a `allow` cuando el usuario consiente la búsqueda web; `fetch_url`, cuando el dominio ya se aprobó. "
           "`cli` decide por comando con su propio motor (H4, `mcp/cli_policy`): una orden sin perfil (como la neutra, `ls`) "
           "se bloquea, las consultas de solo lectura de su lista van sin preguntar y el resto pide aprobación.", "",
           "| Herramienta | Categoría | Riesgo | Externa | ask | accept_edits | plan |", "|---|---|---|---|---|---|---|"]
    for f in filas:
        cab.append(f"| `{f['tool']}` | {f['category']} | {f['risk']} | {'sí' if f['external'] else ''} | "
                   f"{f['ask']} | {f['accept_edits']} | {f['plan']} |")
    total = len(filas)
    cab += ["", f"{total} herramientas. Invariantes comprobadas por la prueba: en `plan` nada con efectos se permite sin "
            "preguntar; lo de solo lectura nunca se bloquea; `execute` (comandos) y `delete` nunca se permiten sin preguntar en "
            "ningún modo; `accept_edits` acepta sin preguntar las ediciones de archivos (write/edit/copy/move) y nada más con "
            "riesgo; `network` siempre pregunta.", ""]
    return "\n".join(cab)


def _manifiesto() -> dict:
    try:
        return json.loads(MANIFIESTO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def main(argv: list[str]) -> int:
    filas = matriz()
    man = _manifiesto()
    if "--update" in argv:
        for f in filas:
            man.setdefault(f["tool"], {"risk": f["risk"], "estado": "sin_revisar"})
        MANIFIESTO.write_text(json.dumps(dict(sorted(man.items())), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    texto = documento(filas)
    if "--check" in argv:
        problemas = []
        for f in filas:
            m = man.get(f["tool"])
            if m is None:
                problemas.append(f"{f['tool']}: herramienta nueva sin riesgo declarado en {MANIFIESTO.name}")
            elif m.get("risk") != f["risk"]:
                problemas.append(f"{f['tool']}: riesgo del motor «{f['risk']}» ≠ declarado «{m.get('risk')}»")
        if not DOC.exists() or DOC.read_text(encoding="utf-8") != texto:
            problemas.append(f"{DOC.relative_to(RAIZ)} no está al día: python scripts/permission_matrix.py")
        for p in problemas:
            print(p)
        return 1 if problemas else 0
    DOC.parent.mkdir(parents=True, exist_ok=True)
    DOC.write_text(texto, encoding="utf-8")
    print(f"{len(filas)} herramientas → {DOC.relative_to(RAIZ)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
