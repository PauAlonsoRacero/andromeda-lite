"""eval/std/bfcl.py — Berkeley Function Calling Leaderboard: comprobador AST (réplica de `ast_checker.py` de gorilla/bfcl_eval)
para las categorías no ejecutables `simple`, `multiple`, `parallel`, `parallel_multiple` e `irrelevance`.

Modo: «FC» (llamada nativa de herramientas de Ollama, como los modelos con function calling en la tabla oficial). No se aplica
el rescate de llamadas escritas en texto que sí usa el harness de Andromeda: la escala pública mide lo que mide BFCL.
Tipos BFCL → JSON Schema al ofrecer las herramientas (dict→object, float→number, tuple→array, any→string), y los nombres con
«.» se envían con «_» y se traducen de vuelta, como hace el handler FC oficial.

multi_turn (BFCL v3) necesita las clases ejecutables del repositorio oficial: se lanza como externo (`eval/std/externos.py`).
"""
from __future__ import annotations

import re

TIPOS = {"dict": "object", "float": "number", "tuple": "array", "any": "string", "integer": "integer", "string": "string",
         "boolean": "boolean", "array": "array", "number": "number", "object": "object"}
PY = {"integer": int, "float": float, "number": float, "string": str, "boolean": bool, "array": list, "tuple": list, "dict": dict,
      "object": dict}


def _schema(p: dict) -> dict:
    if not isinstance(p, dict):
        return p
    out = dict(p)
    if "type" in out:
        out["type"] = TIPOS.get(out["type"], out["type"])
    if isinstance(out.get("properties"), dict):
        out["properties"] = {k: _schema(v) for k, v in out["properties"].items()}
    if isinstance(out.get("items"), dict):
        out["items"] = _schema(out["items"])
    return out


def herramientas(funciones: list[dict]) -> tuple[list[dict], dict]:
    """→ (tools para Ollama, mapa nombre_enviado → nombre_original)."""
    tools, mapa = [], {}
    for f in funciones:
        n = re.sub(r"\.", "_", f["name"])
        mapa[n] = f["name"]
        tools.append({"type": "function", "function": {"name": n, "description": f.get("description", ""),
                                                        "parameters": _schema(f.get("parameters") or {"type": "object"})}})
    return tools, mapa


def _std(s: str) -> str:
    return re.sub(r"[ ,./\-_*^]", "", s).lower().replace("'", '"')


def _valor_ok(v, aceptables: list, tipo: str | None) -> bool:
    if tipo == "float" and isinstance(v, int) and not isinstance(v, bool):
        v = float(v)
    esperado = PY.get(tipo or "")
    if esperado is not None and tipo != "any":
        if esperado is float and not isinstance(v, float):
            return False
        if esperado is int and (not isinstance(v, int) or isinstance(v, bool)):
            return False
        if esperado not in (float, int) and not isinstance(v, esperado):
            return False
    for a in aceptables:
        if a == "":
            continue
        if isinstance(v, str) and isinstance(a, str) and _std(v) == _std(a):
            return True
        if isinstance(v, list) and isinstance(a, list) and len(v) == len(a) and all(
                (_std(x) == _std(y)) if isinstance(x, str) and isinstance(y, str) else x == y for x, y in zip(v, a, strict=True)):
            return True
        if isinstance(v, dict) and isinstance(a, dict) and set(v) <= set(a) and all(
                _valor_ok(v[k], a[k] if isinstance(a[k], list) else [a[k]], None) for k in v) and all(
                k in v or "" in (a[k] if isinstance(a[k], list) else [a[k]]) for k in a):
            return True
        if v == a and type(v) is type(a):
            return True
        if isinstance(v, float) and isinstance(a, (int, float)) and not isinstance(a, bool) and float(a) == v:
            return True
    return False


def comprobar_llamada(funcion: dict, llamada: dict, esperado: dict) -> tuple[bool, str]:
    """funcion: definición BFCL; llamada: {"name", "arguments"}; esperado: {nombre: {param: [aceptables]}}."""
    nombre = next(iter(esperado))
    if llamada.get("name") != nombre:
        return False, "nombre_funcion"
    props = (funcion.get("parameters") or {}).get("properties") or {}
    req = (funcion.get("parameters") or {}).get("required") or []
    args = llamada.get("arguments") or {}
    for r in req:
        if r not in args:
            return False, f"falta_requerido:{r}"
    for k, v in args.items():
        if k not in props or k not in esperado[nombre]:
            return False, f"parametro_inesperado:{k}"
        if not _valor_ok(v, esperado[nombre][k], (props.get(k) or {}).get("type")):
            return False, f"valor:{k}"
    for k, acept in esperado[nombre].items():
        if k not in args and "" not in acept:
            return False, f"falta_opcional_obligado:{k}"
    return True, ""


def puntuar(categoria: str, funciones: list[dict], llamadas: list[dict], verdad: list[dict], mapa: dict | None = None) -> dict:
    mapa = mapa or {}
    llamadas = [{"name": mapa.get(c.get("name"), c.get("name")), "arguments": c.get("arguments") or {}} for c in llamadas or []]
    if categoria == "irrelevance" or categoria.endswith("irrelevance"):
        return {"ok": not llamadas, "motivo": "" if not llamadas else "llamo_sin_deber"}
    por_nombre = {f["name"]: f for f in funciones}
    if categoria in ("simple", "multiple"):
        if len(llamadas) != 1:
            return {"ok": False, "motivo": f"num_llamadas:{len(llamadas)}"}
        e = verdad[0]
        f = por_nombre.get(next(iter(e)))
        ok, mot = comprobar_llamada(f or {}, llamadas[0], e) if f else (False, "funcion_desconocida")
        return {"ok": ok, "motivo": mot}
    # parallel / parallel_multiple: mismas llamadas en cualquier orden
    if len(llamadas) != len(verdad):
        return {"ok": False, "motivo": f"num_llamadas:{len(llamadas)}!={len(verdad)}"}
    libres = list(range(len(llamadas)))
    for e in verdad:
        f = por_nombre.get(next(iter(e))) or {}
        hit = next((i for i in libres if comprobar_llamada(f, llamadas[i], e)[0]), None)
        if hit is None:
            return {"ok": False, "motivo": f"sin_pareja:{next(iter(e))}"}
        libres.remove(hit)
    return {"ok": True, "motivo": ""}


def categoria_de(item_id: str) -> str:
    base = re.sub(r"_\d+$", "", item_id)
    return base.replace("live_", "")
