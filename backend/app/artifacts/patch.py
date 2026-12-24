"""patch.py — operaciones sobre el JSON de un artefacto (estilo JSON Patch reducido: set / add / remove con rutas «/a/0/b»).

`touched()` da el prefijo que cada operación modifica; sirve para decidir si dos cambios concurrentes se pisan. add/remove sobre una
lista cuentan como tocar la LISTA entera (desplazan los índices), así que son conservadores: ante la duda hay conflicto, nunca pérdida."""
from __future__ import annotations

import copy

OPS = ("set", "add", "remove")
MAX_OPS = 2000


class PatchError(ValueError):
    pass


def split_path(path: str) -> list[str]:
    if not isinstance(path, str) or not path.startswith("/"):
        raise PatchError(f"ruta no válida «{path}» (usa /campo/0/subcampo)")
    return [p.replace("~1", "/").replace("~0", "~") for p in path[1:].split("/")] if path != "/" else []


def _walk(doc, parts: list[str]):
    cur = doc
    for p in parts:
        if isinstance(cur, list):
            if not p.isdigit() or int(p) >= len(cur):
                raise PatchError(f"índice «{p}» fuera de rango")
            cur = cur[int(p)]
        elif isinstance(cur, dict):
            if p not in cur:
                raise PatchError(f"no existe «{p}»")
            cur = cur[p]
        else:
            raise PatchError(f"«{p}» cuelga de un valor que no es objeto ni lista")
    return cur


def apply_ops(content, ops: list[dict]):
    """Devuelve una COPIA con las operaciones aplicadas; si una falla no se aplica ninguna."""
    if not isinstance(ops, list) or not ops:
        raise PatchError("«ops» debe ser una lista no vacía")
    if len(ops) > MAX_OPS:
        raise PatchError(f"máximo {MAX_OPS} operaciones por parche")
    return apply_into(copy.deepcopy(content), ops)


def apply_into(doc, ops: list[dict]):
    """Como `apply_ops`, pero EN EL SITIO: solo para copias de trabajo (si una operación falla, `doc` queda a medias)."""
    for n, o in enumerate(ops, 1):
        if not isinstance(o, dict) or o.get("op") not in OPS:
            raise PatchError(f"operación {n}: «op» debe ser {', '.join(OPS)}")
        parts = split_path(o.get("path"))
        if not parts:
            raise PatchError(f"operación {n}: no se puede sustituir el documento entero; edita campos concretos")
        parent = _walk(doc, parts[:-1])
        key = parts[-1]
        if o["op"] != "remove" and "value" not in o:
            raise PatchError(f"operación {n}: falta «value»")
        if isinstance(parent, list):
            if o["op"] == "add" and key == "-":
                parent.append(copy.deepcopy(o["value"]))
            elif key.isdigit():
                i = int(key)
                if o["op"] == "add":
                    if i > len(parent):
                        raise PatchError(f"operación {n}: índice {i} fuera de rango")
                    parent.insert(i, copy.deepcopy(o["value"]))
                elif i >= len(parent):
                    raise PatchError(f"operación {n}: índice {i} fuera de rango")
                elif o["op"] == "set":
                    parent[i] = copy.deepcopy(o["value"])
                else:
                    del parent[i]
            else:
                raise PatchError(f"operación {n}: índice «{key}» no válido")
        elif isinstance(parent, dict):
            if o["op"] == "remove":
                if key not in parent:
                    raise PatchError(f"operación {n}: no existe «{key}»")
                del parent[key]
            elif o["op"] == "set" and key not in parent:
                raise PatchError(f"operación {n}: «set» sobre un campo que no existe («{key}»); usa «add»")
            else:
                parent[key] = copy.deepcopy(o["value"])
        else:
            raise PatchError(f"operación {n}: el destino no es objeto ni lista")
    return doc


def touched(ops: list[dict]) -> list[list[str]]:
    out = []
    for o in ops:
        parts = split_path(o.get("path"))
        if o.get("op") in ("add", "remove") and parts:
            parts = parts[:-1] or parts                   # estructural: toca el contenedor
        out.append(parts)
    return out


def overlap(a: list[list[str]], b: list[list[str]]) -> bool:
    for x in a:
        for y in b:
            n = min(len(x), len(y))
            if x[:n] == y[:n]:
                return True
    return False
