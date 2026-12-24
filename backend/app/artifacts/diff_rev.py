"""diff_rev.py — ART2-008: qué cambió una revisión y cómo deshacerlo («Deshacer este cambio»).

`revision_diff` compara el contenido de la revisión N con el de la N-1 (el historial guarda el contenido completo de cada una):
 - documentos con ids de bloque → por BLOQUE (modificado / añadido / borrado / movido);
 - el resto (hoja, diapositivas, diseño…) → por RUTA hasta la hoja del JSON (una celda `/rows/2/1`, un campo `/slides/3/title`);
   una lista que cambia de longitud se trata como una sola unidad.
`undo_revision` genera la operación INVERSA y la aplica como una revisión nueva (el historial no se reescribe). Si la persona (u otro
actor) tocó después algo de lo que la revisión cambió, esa parte NO se revierte: se devuelve como conflicto y, salvo `partial=True`,
no se aplica nada. Todo el contenido es no fiable: se valida con el `Kind` del tipo antes de guardarse (lo hace el almacén)."""
from __future__ import annotations

import copy

from app.artifacts import kinds as _kinds
from app.artifacts import patch as _patch
from app.artifacts.store import ArtifactError, Conflict, NotFound

MAX_CHANGES = 500
_MISSING = object()


class UndoConflict(ArtifactError):
    def __init__(self, conflicts: list[dict], applied: int = 0):
        super().__init__("la persona (u otra edición) cambió después parte de lo que se quiere deshacer")
        self.conflicts, self.applied = conflicts, applied


# ── diff genérico por ruta ────────────────────────────────────────────────────────────────────────────────────────
def _pstr(parts: list) -> str:
    return "/" + "/".join(str(p).replace("~", "~0").replace("/", "~1") for p in parts)


def _walk_diff(a, b, parts: list, out: list[dict]) -> None:
    if len(out) > MAX_CHANGES:
        return
    if isinstance(a, dict) and isinstance(b, dict):
        for k in a.keys() | b.keys():
            if k not in b:
                out.append({"unit": "path", "path": _pstr(parts + [k]), "op": "remove", "before": a[k], "after": None})
            elif k not in a:
                out.append({"unit": "path", "path": _pstr(parts + [k]), "op": "add", "before": None, "after": b[k]})
            else:
                _walk_diff(a[k], b[k], parts + [k], out)
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            _walk_diff(x, y, parts + [i], out)
    elif a != b:
        out.append({"unit": "path", "path": _pstr(parts), "op": "set", "before": a, "after": b})


def _cell_ref(path: str) -> str | None:
    p = path.strip("/").split("/")
    if len(p) == 3 and p[0] == "rows" and p[1].isdigit() and p[2].isdigit() and int(p[2]) < 26:
        return f"{chr(65 + int(p[2]))}{int(p[1]) + 1}"
    return None


# ── diff por bloques (documentos con ids) ───────────────────────────────────────────────────────────────────────────
def _lis_keep(seq: list[int]) -> set[int]:
    """Índices de `seq` que forman la subsecuencia creciente más larga (los demás son «movidos»)."""
    import bisect
    tails: list[int] = []
    tails_i: list[int] = []
    prev = [-1] * len(seq)
    for k, v in enumerate(seq):
        j = bisect.bisect_left(tails, v)
        if j == len(tails):
            tails.append(v)
            tails_i.append(k)
        else:
            tails[j] = v
            tails_i[j] = k
        prev[k] = tails_i[j - 1] if j else -1
    keep: set[int] = set()
    k = tails_i[-1] if tails_i else -1
    while k != -1:
        keep.add(k)
        k = prev[k]
    return keep


def block_changes(old: list[dict], new: list[dict]) -> list[dict]:
    from app.artifacts.kinds.docs import block_sig
    oi = {b["id"]: n for n, b in enumerate(old) if b.get("id")}
    ni = {b["id"]: n for n, b in enumerate(new) if b.get("id")}
    out: list[dict] = []
    for b in old:
        if b.get("id") and b["id"] not in ni:
            n = oi[b["id"]]
            out.append({"unit": "block", "id": b["id"], "op": "remove", "before": b, "after": None, "anchor": old[n - 1]["id"] if n and old[n - 1].get("id") else None})
    common_new = [b["id"] for b in new if b.get("id") in oi]
    order_old = [oi[i] for i in common_new]
    keep = _lis_keep(order_old)
    for k, i in enumerate(common_new):
        if k not in keep:
            n = ni[i]
            out.append({"unit": "block", "id": i, "op": "move", "before": None, "after": None,
                        "anchor": new[n - 1]["id"] if n and new[n - 1].get("id") else None,
                        "old_anchor": old[oi[i] - 1]["id"] if oi[i] and old[oi[i] - 1].get("id") else None})
    for n, b in enumerate(new):
        i = b.get("id")
        if i and i not in oi:
            out.append({"unit": "block", "id": i, "op": "add", "before": None, "after": b, "anchor": new[n - 1]["id"] if n and new[n - 1].get("id") else None})
        elif i and block_sig(old[oi[i]]) != block_sig(b):
            out.append({"unit": "block", "id": i, "op": "set", "before": old[oi[i]], "after": b})
    return out


def diff_content(type_: str, old, new) -> list[dict]:
    """Cambios entre dos contenidos del mismo tipo. `old` None = creación (todo es nuevo)."""
    if old is None:
        return [{"unit": "path", "path": "/", "op": "add", "before": None, "after": new}]
    if type_ == "docs" and all(b.get("id") for b in old.get("blocks", []) + new.get("blocks", [])):
        out = block_changes(old["blocks"], new["blocks"])
        rest_old = {k: v for k, v in old.items() if k != "blocks"}
        rest_new = {k: v for k, v in new.items() if k != "blocks"}
        _walk_diff(rest_old, rest_new, [], out)
        return out
    out: list[dict] = []
    _walk_diff(old, new, [], out)
    for c in out:
        if c.get("unit") == "path" and type_ == "sheet" and (r := _cell_ref(c["path"])):
            c["cell"] = r
    return out


def revision_diff(store, aid: str, rev: int) -> dict:
    """Diff de la revisión `rev` frente a la anterior, con quién la hizo."""
    art = store.get(aid)
    if not isinstance(rev, int) or rev < 1 or rev > art["revision"]:
        raise NotFound("revisión no encontrada")
    row = store._history_row(aid, rev)                                                   # noqa: SLF001
    if not row:
        raise NotFound("revisión no encontrada")
    old = store.revision_content(aid, rev - 1) if rev > 1 else None
    changes = diff_content(art["type"], old, row["content"])
    truncated = len(changes) > MAX_CHANGES
    return {"id": aid, "type": art["type"], "revision": rev, "actor": row.get("actor"), "ts": row.get("ts"), "note": row.get("note", ""),
            "latest": rev == art["revision"], "changes": changes[:MAX_CHANGES], "truncated": truncated,
            "touched": [c.get("id") or c.get("cell") or c.get("path") for c in changes[:MAX_CHANGES]]}


# ── deshacer ────────────────────────────────────────────────────────────────────────────────────────────────────────
def _get(doc, parts: list[str]):
    cur = doc
    for p in parts:
        if isinstance(cur, list) and p.isdigit() and int(p) < len(cur):
            cur = cur[int(p)]
        elif isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return _MISSING
    return cur


def plan_undo(type_: str, current: dict, changes: list[dict]) -> tuple[list[dict], list[dict]]:
    """(operaciones inversas, conflictos). Un cambio solo se revierte si el contenido actual sigue siendo EXACTAMENTE lo que dejó la
    revisión; si no, es un conflicto (alguien lo tocó después)."""
    from app.artifacts.kinds.docs import block_sig
    ops: list[dict] = []
    conflicts: list[dict] = []
    cur_blocks = {b["id"]: b for b in current.get("blocks", []) if isinstance(b, dict) and b.get("id")} if type_ == "docs" else {}
    for c in changes:
        label = c.get("id") or c.get("cell") or c.get("path")
        if c["unit"] == "block":
            now = cur_blocks.get(c["id"])
            if c["op"] == "set":
                if now is None or block_sig(now) != block_sig(c["after"]):
                    conflicts.append({"change": label, "reason": "modified"})
                else:
                    ops.append({"op": "block_set", "id": c["id"], "value": {k: v for k, v in c["before"].items() if k != "id"}})
            elif c["op"] == "add":
                if now is None or block_sig(now) != block_sig(c["after"]):
                    conflicts.append({"change": label, "reason": "modified" if now is not None else "gone"})
                else:
                    ops.append({"op": "block_delete", "id": c["id"]})
            elif c["op"] == "remove":
                if c["id"] in cur_blocks or (c.get("anchor") and c["anchor"] not in cur_blocks):
                    conflicts.append({"change": label, "reason": "anchor_gone" if c["id"] not in cur_blocks else "exists"})
                else:
                    ops.append({"op": "block_insert", "after": c.get("anchor"), "block": c["before"]})
            elif c["op"] == "move":
                if now is None or (c.get("old_anchor") and c["old_anchor"] not in cur_blocks):
                    conflicts.append({"change": label, "reason": "gone"})
                else:
                    ops.append({"op": "block_move", "id": c["id"], "after": c.get("old_anchor")})
            continue
        path = c["path"]
        if path == "/":
            conflicts.append({"change": label, "reason": "creation"})
            continue
        parts = _patch.split_path(path)
        now = _get(current, parts)
        want = _MISSING if c["op"] == "remove" else c["after"]
        if now is not _MISSING and want is not _MISSING and now == want or (now is _MISSING and want is _MISSING):
            if c["op"] == "add":
                ops.append({"op": "remove", "path": path})
            elif c["op"] == "remove":
                ops.append({"op": "add", "path": path, "value": copy.deepcopy(c["before"])})
            else:
                ops.append({"op": "set", "path": path, "value": copy.deepcopy(c["before"])})
        else:
            conflicts.append({"change": label, "reason": "modified"})
    return ops, conflicts


def undo_revision(store, aid: str, rev: int, *, actor: str = "user", partial: bool = False) -> dict:
    """Aplica la inversa de la revisión `rev` como revisión nueva. Devuelve {art, undone, skipped}. UndoConflict si algo se tocó después
    (con partial=True se revierte solo lo que no chocó)."""
    d = revision_diff(store, aid, rev)
    if rev <= 1:
        raise ArtifactError("la revisión 1 es la creación: no se puede deshacer")
    if d["truncated"]:
        raise ArtifactError("la revisión cambia demasiadas cosas para deshacerla de una vez: restáurala desde el historial")
    if not d["changes"]:
        raise ArtifactError("esa revisión no cambió el contenido (nada que deshacer)")
    art = store.get(aid)
    kind = _kinds.get(art["type"])
    ops, conflicts = plan_undo(art["type"], art["content"], d["changes"])
    if conflicts and (not partial or not ops):
        raise UndoConflict(conflicts)
    try:
        new = store.patch(aid, art["revision"], ops, actor=actor)
    except Conflict as exc:                                   # alguien guardó entre la lectura y el parche
        raise UndoConflict([{"change": "*", "reason": "concurrent"}]) from exc
    _ = kind
    return {"art": new, "undone": len(ops), "skipped": conflicts}
