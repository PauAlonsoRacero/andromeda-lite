"""turn_changes.py — lo que ha cambiado un turno, a partir del punto de control de la tarea."""
from __future__ import annotations


def turn_changes(workspace) -> list[tuple[str, str]]:
    """[(archivo, diff)] de lo que ha cambiado el turno, a partir del punto de control de la tarea."""
    store, cp = getattr(workspace, "versions", None), getattr(workspace, "checkpoint", None)
    if store is None or cp is None:
        return []
    first: dict[str, dict] = {}
    last: dict[str, dict] = {}
    for row in store.changes(cp):
        first.setdefault(row["path"], row)
        last[row["path"]] = row
    return [(path, d) for path, row in first.items() if (d := store.diff(row["before"], last[path]["after"]))]


def as_text(changes: list[tuple[str, str]]) -> tuple[str, int]:
    """(diff completo, renglones cambiados)"""
    lines = sum(1 for _, d in changes for x in d.splitlines() if x[:1] in "+-" and x[:3] not in ("+++", "---"))
    return "\n".join(f"### {path}\n{d}" for path, d in changes), lines
