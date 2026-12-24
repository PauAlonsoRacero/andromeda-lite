"""artifact_snapshots.py — las versiones de un archivo de Office del proyecto (v1, v2…), qué cambió entre ellas y volver atrás.

No guarda nada propio: las copias son las del historial de la carpeta de trabajo (`version_store`), que ya hace una antes de cada escritura. Los
trabajos de los entornos tienen sus revisiones (`diff_rev`, `step`): esto es lo equivalente para un .docx, .pptx o .xlsx suelto."""
from __future__ import annotations

from app.environments import surgical_editor as SE

UNDO, REDO = "office_undo", "office_redo"


def _pila(vs, rel: str) -> tuple[list[dict], list[dict]]:
    """(estado hasta ahora, lo deshecho) a partir del historial: deshacer dos veces retrocede dos versiones, no alterna entre las dos últimas."""
    hechos: list[dict] = []
    rehacer: list[dict] = []
    for r in reversed(vs.history(rel)):
        if r["op"] == "move" or not r["after"]:
            continue
        if not hechos and r["before"]:
            hechos.append({"sha": r["before"], "ts": r["ts"], "tool": ""})
        if r["tool"] == UNDO and len(hechos) > 1:
            rehacer.append(hechos.pop())
        elif r["tool"] == REDO and rehacer:
            hechos.append(rehacer.pop())
        else:
            hechos.append({"sha": r["after"], "ts": r["ts"], "tool": r["tool"]})
            rehacer = []
    return hechos, rehacer


def versions(vs, rel: str) -> list[dict]:
    """[{v, ts, tool, current}] de la más antigua a la actual."""
    hs, _ = _pila(vs, rel)
    return [{"v": i, "ts": h["ts"], "tool": h["tool"], "current": i == len(hs)} for i, h in enumerate(hs, 1)]


def changes(vs, rel: str, a: int | None = None, b: int | None = None) -> list[dict]:
    """Qué piezas cambian de la versión `a` a la `b` (por defecto, la última con la anterior)."""
    hs, _ = _pila(vs, rel)
    b = b or len(hs)
    a = a or b - 1
    if not 1 <= a <= len(hs) or not 1 <= b <= len(hs):
        raise SE.EditError(f"hay {len(hs)} versiones de «{rel}»")
    return SE.diff(vs.get(hs[a - 1]["sha"]), vs.get(hs[b - 1]["sha"]), SE.kind_of(rel))


def undo_artifact(ws, rel: str, *, redo: bool = False) -> list[dict]:
    """Vuelve a la versión anterior (o rehace la que se deshizo). Devuelve qué ha cambiado. Es otra escritura: también se puede deshacer."""
    vs = ws.versions or None
    hs, rh = _pila(vs, rel) if vs else ([], [])
    if (redo and not rh) or (not redo and len(hs) < 2):
        raise SE.EditError(f"no hay nada que {'rehacer' if redo else 'deshacer'} en «{rel}»")
    from app.core.workspace import _resolve_inside
    import hashlib
    p = _resolve_inside(ws.root, rel)
    ahora = p.read_bytes() if p.is_file() else b""
    if ahora and hashlib.sha256(ahora).hexdigest() != hs[-1]["sha"]:
        raise SE.EditError(f"«{rel}» se ha cambiado fuera de Andromeda: deshacer pisaría ese cambio. Usa el historial del archivo para elegir la versión")
    data = vs.get((rh[-1] if redo else hs[-2])["sha"])
    ws.write_bytes(rel, data, label=REDO if redo else UNDO)
    return SE.diff(ahora, data, SE.kind_of(rel)) if ahora else []
