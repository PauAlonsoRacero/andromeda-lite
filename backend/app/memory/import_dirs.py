"""core/import_dirs.py — carpetas desde las que el importador puede LEER (cierre 9-dic).

Antes `/api/imports/*` e `/api/import-preview` aceptaban cualquier ruta absoluta del equipo. Ahora solo las de esta lista:
  · la carpeta personal del usuario, el workspace y los proyectos de Andromeda (data_dir/projects);
  · las de `ANDROMEDA_IMPORT_ALLOWED_DIRS` (separadas por `os.pathsep`: «:» en macOS/Linux, «;» en Windows);
  · las que el usuario concedió en esta sesión con `POST /api/imports/grant` (ruta de aprobación: solo humano, ver middleware_security).
Se compara con la ruta RESUELTA (symlinks y `..` no sirven para escapar). Una raíz del sistema (`/`, `C:\\`) nunca se acepta como concesión."""
from __future__ import annotations

import os
from pathlib import Path

ENV = "ANDROMEDA_IMPORT_ALLOWED_DIRS"


def _res(p) -> Path | None:
    try:
        return Path(p).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def es_raiz_sistema(p: Path) -> bool:
    return p == Path(p.anchor) or p.parent == p


def roots(request=None) -> list[Path]:
    out: list[Path] = []
    cands: list = [Path.home()]
    try:
        from app.core import workspace as _ws
        cands.append(_ws.get_workspace_root())
    except Exception:                                    # noqa: BLE001 — sin workspace no se bloquea el resto de raíces
        pass
    try:
        from app.memory import projects as _pj
        cands.append(_pj._data_dir() / "projects")
    except Exception:                                    # noqa: BLE001
        pass
    cands += [x for x in os.environ.get(ENV, "").split(os.pathsep) if x.strip()]
    app = getattr(request, "app", None)
    cands += sorted(getattr(getattr(app, "state", None), "import_session_dirs", None) or [])
    for c in cands:
        r = _res(c)
        if r is not None and not es_raiz_sistema(r) and r not in out:
            out.append(r)
    return out


def permitida(path: Path, request=None) -> bool:
    r = _res(path)
    if r is None:
        return False
    return any(r == b or b in r.parents for b in roots(request))


def conceder(request, path: str) -> Path:
    """Añade una carpeta a las permitidas de esta sesión. ValueError si no es absoluta, no existe o es una raíz del sistema."""
    p = Path(str(path or "").strip()).expanduser()
    if not p.is_absolute() or not p.is_dir():
        raise ValueError("la carpeta no existe o la ruta no es absoluta")
    r = p.resolve()
    if es_raiz_sistema(r):
        raise ValueError("no se puede conceder la raíz del sistema: elige una carpeta concreta")
    s = getattr(request.app.state, "import_session_dirs", None)
    if s is None:
        s = request.app.state.import_session_dirs = set()
    s.add(str(r))
    return r
