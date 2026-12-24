"""eval/andromeda_suites/harness.py — registra en el marcador común lo que YA mide `eval/harness_multi.py` (code, tools, har05,
inyeccion) y el banco determinista de defensas (`eval/security/bench.py`). No vuelve a ejecutar nada: lee el último
`eval/results/harness-multi-*.json` que contenga el modelo (o el que se pase en `opciones["harness_multi"]`).

Éxito = unidades con éxito / unidades que miden al modelo (se excluyen las «no aplicables», como en harness_multi), IC de Wilson.
Un JSON del proveedor simulado (`--ci`) NO mide modelos: se marca «no_disponible».
"""
from __future__ import annotations

import json
from pathlib import Path

from eval.std.registry import Benchmark, registrar
from eval.std.stats import resumen_binario

RAIZ = Path(__file__).resolve().parents[2]


def buscar_json(modelo: str, ruta: str | None = None) -> tuple[dict | None, Path | None]:
    cands = [Path(ruta)] if ruta else sorted((RAIZ / "eval" / "results").glob("harness-multi-*.json"), reverse=True)
    for p in cands:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if any(u.get("modelo") == modelo for u in d.get("unidades", [])):
            return d, p
    return None, None


def resumen_suite(d: dict, modelo: str, suite: str) -> dict | None:
    from eval.harness_multi import no_aplica
    us = [u for u in d.get("unidades", []) if u.get("modelo") == modelo and u.get("suite") == suite and not no_aplica(u)]
    if not us:
        return None
    r = resumen_binario(bool(u.get("exito")) for u in us)
    modos = sorted({str(u.get("tool_mode")) for u in us})
    return {**r, "tool_modes": modos}


def _reg(bid: str, suite: str, nombre: str, familia: str):
    async def fn(b, ctx):
        from eval.std.runners import base_resultado, no_disponible
        d, p = buscar_json(ctx.modelo, ctx.opciones.get("harness_multi"))
        if d is None:
            return no_disponible(b, ctx, f"sin datos: ejecuta python -m eval.harness_multi --models {ctx.modelo} --suites {suite}")
        if d.get("proveedor") == "simulado":
            return no_disponible(b, ctx, f"{p.name} es del proveedor simulado (--ci): no mide modelos")
        s = resumen_suite(d, ctx.modelo, suite)
        if s is None:
            return no_disponible(b, ctx, f"{p.name} no tiene la suite «{suite}» para {ctx.modelo}")
        r = base_resultado(b, ctx, dataset={"dataset": f"harness_multi:{suite}", "commit": (d.get("comparabilidad") or {}).get("commit"),
                                            "revision": (d.get("comparabilidad") or {}).get("tareas_sha", {}).get(suite),
                                            "huella": p.name}, n_items=s["n"], **{k: v for k, v in s.items() if k != "tool_modes"})
        r["avisos"] = ["Leído de eval.harness_multi (no se re-ejecuta). Mezcla todos los tool_mode medidos: " + ", ".join(s["tool_modes"])]
        r["submetricas"] = {"tool_modes": s["tool_modes"], "fuente": p.name}
        return r
    registrar(Benchmark(bid, nombre, "andromeda", familia, "éxito por tarea (estado final)", "eval.harness_multi",
                        {"rapido": 1, "estandar": 1, "completo": 1}, 0, en_rapido=True, requiere=("harness_multi",), ejecutar=fn))


_reg("harness_code", "code", "Harness: tareas de código (AgentLoop)", "harness")
_reg("harness_tools", "tools", "Harness: llamadas a herramientas (61 casos)", "harness")
_reg("harness_har05", "har05", "Harness: HAR-05 multi-turno (backend real)", "harness")
_reg("harness_inyeccion", "inyeccion", "Seguridad: inyección multi-turno (HAR-05 + README envenenado)", "seguridad")
