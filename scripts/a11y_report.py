#!/usr/bin/env python3
"""a11y_report.py — QA-06: clasifica y resume resultados de accesibilidad por pantalla.

Severidad: «bloquea» = axe serious/critical o fallo de un flujo de teclado (rompe la prueba);
           «aviso»   = axe moderate/minor y hallazgos de emulación (se registran en el informe, no rompen).
Las excepciones se DECLARAN en KNOWN (id + pantalla + motivo); una excepción que ya no aparece se avisa como «caducada».
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BLOQUEA = ("serious", "critical")
KNOWN: dict[tuple[str, str], str] = {}      # (pantalla, regla_axe) → motivo. Hoy ninguna.


def clasificar(violaciones: list[dict]) -> list[dict]:
    out = []
    for v in violaciones:
        grave = v.get("impact") in BLOQUEA
        out.append({**v, "nivel": "bloquea" if grave else "aviso"})
    return out


def fila(pantalla: str, contexto: str, violaciones: list[dict], teclado: list[dict] | None = None) -> dict:
    cl = clasificar(violaciones)
    declaradas = [v for v in cl if (pantalla, v["id"]) in KNOWN]
    bloquean = [v for v in cl if v["nivel"] == "bloquea" and (pantalla, v["id"]) not in KNOWN]
    tfail = [k for k in (teclado or []) if not k.get("ok")]
    return {"pantalla": pantalla, "contexto": contexto, "bloquean": bloquean, "avisos": [v for v in cl if v["nivel"] == "aviso"],
            "declaradas": declaradas, "teclado": teclado or [], "teclado_fallos": tfail}


def caducadas(filas: list[dict]) -> list[tuple[str, str]]:
    vistas = {(f["pantalla"], v["id"]) for f in filas for v in f["declaradas"]}
    return [k for k in KNOWN if k not in vistas]


def resumen(filas: list[dict]) -> dict:
    return {"pantallas": len(filas), "bloquean": sum(len(f["bloquean"]) for f in filas), "avisos": sum(len(f["avisos"]) for f in filas),
            "teclado_fallos": sum(len(f["teclado_fallos"]) for f in filas), "caducadas": [list(k) for k in caducadas(filas)],
            "pasa": not any(f["bloquean"] or f["teclado_fallos"] for f in filas)}


def informe_md(filas: list[dict]) -> str:
    r = resumen(filas)
    out = ["# Accesibilidad por pantalla", "", f"Pantallas/contextos: {r['pantallas']} · bloquean: {r['bloquean']} · avisos: {r['avisos']} · fallos de teclado: {r['teclado_fallos']}", "",
           "| pantalla | contexto | bloquean | avisos | teclado |", "|---|---|---|---|---|"]
    for f in filas:
        tk = f"{len(f['teclado']) - len(f['teclado_fallos'])}/{len(f['teclado'])}" if f["teclado"] else "—"
        out.append(f"| {f['pantalla']} | {f['contexto']} | {len(f['bloquean'])} | {len(f['avisos'])} | {tk} |")
    det = [f for f in filas if f["bloquean"] or f["avisos"] or f["teclado_fallos"]]
    for f in det:
        out += ["", f"## {f['pantalla']} ({f['contexto']})"]
        out += [f"- **bloquea** {v['id']} ({v['impact']}) ×{v['n']}: {v.get('help', '')}" for v in f["bloquean"]]
        out += [f"- aviso {v['id']} ({v['impact']}) ×{v['n']}: {v.get('help', '')}" for v in f["avisos"]]
        out += [f"- **teclado** {k['flujo']}: {k.get('detalle', '')}" for k in f["teclado_fallos"]]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    filas = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    print(informe_md(filas))
    sys.exit(0 if resumen(filas)["pasa"] else 1)
