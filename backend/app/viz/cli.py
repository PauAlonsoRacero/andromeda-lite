"""viz/cli.py — `andromeda viz`: validar gráficos y calcularlos desde un archivo, sin abrir la app y sin modelo."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import httpx

from app.providers.base import ProviderError
from app.viz.schema import AGGS, TYPES, VizError, lint, normalize, parse

_AVISOS = {"no_title": "falta el título", "no_unit": "falta la unidad", "no_axes": "faltan los nombres de los ejes", "many_series": "demasiadas series",
           "many_slices": "demasiados sectores", "dense": "demasiadas barras"}


def _validate(a) -> int:
    text = sys.stdin.read() if a.archivo == "-" else Path(a.archivo).read_text(encoding="utf-8")
    blocks = re.findall(r"```chart\s*\n(.*?)```", text, re.S) or [text]
    rows = []
    for b in blocks:
        try:
            spec, fixes = parse(b)
            rows.append({"ok": True, "type": spec["type"], "fixes": fixes, "warnings": lint(spec)})
        except VizError as exc:
            rows.append({"ok": False, "error": str(exc)})
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
    else:
        for i, r in enumerate(rows, 1):
            notes = [*("reparado: " + f for f in r.get("fixes", [])), *(_AVISOS[w] for w in r.get("warnings", []))]
            print(f"gráfico {i}: " + (f"válido ({r['type']})" + (" · " + ", ".join(notes) if notes else "") if r["ok"] else f"no válido: {r['error']}"))
    return int(not all(r["ok"] for r in rows))


def _data(a) -> int:
    from app.viz.databridge import resolve
    from app.viz.export import FORMATS, export
    file, out = Path(a.archivo).resolve(), Path(a.out) if a.out else None
    fmt = out.suffix.lstrip(".").lower() if out else ""
    if out and fmt not in FORMATS:
        raise VizError(f"formato desconocido (usa {', '.join(FORMATS)})")
    if out and out.exists():
        raise VizError(f"{out} ya existe; elige otro nombre")
    r = resolve(normalize({"type": a.type, "title": a.title or "", "unit": a.unit or "",
                           "source": {"file": file.name, "x": a.x, "y": a.y, "agg": a.agg, "sheet": a.sheet}}), file.parent)
    if out:
        out.write_bytes(export(r["spec"], fmt, r["provenance"]))
        print(f"{out} · {r['provenance']['groups']} valores, comprobados con una segunda consulta")
    else:
        print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0


_BASE = {"type": "bar", "title": "Ventas 2026", "unit": "€", "labels": ["ene", "feb", "mar", "abr"], "series": [{"name": "Tienda", "values": [120, 150, 90, 180]}, {"name": "Web", "values": [80, 95, 140, 160]}]}
# (frase, comprobación del resultado). Todas tienen una sola respuesta correcta.
CASOS = [
    ("cámbialo a líneas", lambda s: s["type"] == "line"), ("pon de título «Récord en abril»", lambda s: "Récord en abril" in s["title"]),
    ("marca el objetivo de 150", lambda s: any(a.get("value") == 150 for a in s["annotations"])), ("quita la serie Web", lambda s: [x["name"] for x in s["series"]] == ["Tienda"]),
    ("la serie Tienda se llama ahora Local", lambda s: s["series"][0]["name"] == "Local"), ("la unidad son miles de euros: k€", lambda s: s["unit"] == "k€"),
    ("señala en marzo «Rotura de stock»", lambda s: any(a.get("at") == "mar" and "stock" in a["text"].lower() for a in s["annotations"])),
    ("llama Mes al eje horizontal", lambda s: s["xLabel"].lower() == "mes"), ("change it to a line chart", lambda s: s["type"] == "line"),
    ("corrige febrero de Web: son 105", lambda s: s["series"][1]["values"][1] == 105)]


def _measure(a) -> int:
    """Mide con un modelo de verdad cuántas ediciones salen válidas y cuántas hacen lo pedido."""
    import asyncio
    import time

    from app.artifacts import env_llm
    from app.ollama_resolver import resolve_ollama_url
    from app.viz.edit import FORMAT, edit
    spec = normalize(_BASE)

    async def all_cases() -> list[dict]:
        base = await resolve_ollama_url()
        if not base:
            raise VizError("Ollama no responde")

        async def ask(msgs):
            return (await env_llm.run(base, a.model, msgs, 800, fmt=FORMAT))["text"]
        rows = []
        for frase, ok in CASOS * a.runs:
            t0, r = time.monotonic(), {"frase": frase, "valida": False, "correcta": False}
            try:
                out = await edit(spec, frase, ask)
                r.update(valida=True, correcta=bool(ok(out["spec"])), intentos=out["tries"])
            except VizError as exc:
                r["error"] = str(exc)
            r["segundos"] = round(time.monotonic() - t0, 1)
            rows.append(r)
            print(f"  {'bien' if r['correcta'] else 'válida, pero no es lo pedido' if r['valida'] else 'no válida'}  {r['segundos']} s  {frase}", file=sys.stderr)
        return rows
    rows = asyncio.run(all_cases())
    n = len(rows)
    res = {"model": a.model, "n": n, "validas": sum(r["valida"] for r in rows) / n, "correctas": sum(r["correcta"] for r in rows) / n,
           "segundos_mediana": sorted(r["segundos"] for r in rows)[n // 2], "casos": rows}
    print(json.dumps(res, ensure_ascii=False, indent=1) if a.json else f"{a.model}: {res['validas']:.0%} válidas, {res['correctas']:.0%} correctas, {res['segundos_mediana']} s de mediana ({n} ediciones)")
    return int(res["validas"] < 0.95)


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="andromeda viz", description=__doc__)
    sub = p.add_subparsers(dest="accion", required=True)
    v = sub.add_parser("validate", help="comprueba un JSON de gráfico o todos los bloques ```chart de un .md")
    v.add_argument("archivo", help="ruta, o - para leer de la entrada")
    v.add_argument("--json", action="store_true")
    d = sub.add_parser("data", help="calcula un gráfico desde CSV, Excel, JSON o Parquet")
    d.add_argument("archivo")
    d.add_argument("--x", required=True, help="columna que agrupa")
    d.add_argument("--y", default="", help="columna numérica (no hace falta con --agg count)")
    d.add_argument("--agg", choices=AGGS, default="sum")
    d.add_argument("--type", choices=[t for t in TYPES if t != "scatter"], default="bar")
    d.add_argument("--sheet", help="hoja de Excel")
    d.add_argument("--title")
    d.add_argument("--unit")
    d.add_argument("--out", help="archivo .xlsx, .pptx, .docx, .csv o .py (cuaderno marimo); sin esto escribe el JSON")
    m = sub.add_parser("measure", help="mide con un modelo local las ediciones con una frase; sale con 1 si valen menos del 95 %%")
    m.add_argument("--model", required=True)
    m.add_argument("--runs", type=int, default=3, choices=range(1, 21), metavar="1-20")
    m.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    try:
        return {"validate": _validate, "data": _data, "measure": _measure}[a.accion](a)
    except (VizError, OSError, ProviderError, httpx.HTTPError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1
