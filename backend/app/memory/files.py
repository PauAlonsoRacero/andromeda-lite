"""core/memory_files.py — memoria del proyecto como archivos .md (P39; equivalente a view/create/str_replace del memory tool).

Viven en `<datos>/projects/<id>/memory/` (fuera de `files/`, así el usuario no los mezcla con sus documentos).
  · view(path?, view_range?)  → lista el directorio o el archivo con números de línea (≤ 2.000 caracteres por llamada)
  · create(path, file_text)   → crea o sobrescribe (≤ 8 KB); sobrescribir un archivo de origen «user» requiere confirmación
  · replace(path, old, new)   → reemplazo ÚNICO (falla si `old` no aparece exactamente una vez)
Reglas: rutas relativas con la misma validación que `Workspace._resolve_inside` (sin '..', sin absolutas, sin symlinks),
solo `.md`, nombres saneados, ≤ 100 archivos, cada cambio en un registro de auditoría encadenado con diff, y en incógnito
las herramientas no existen. Lo escrito tras leer contenido externo queda con origen «externo» y confianza baja, y NO
entra en INDEX.md hasta que el usuario lo confirma (ASI06).
"""
from __future__ import annotations

import difflib
import json
import re
import threading
from pathlib import Path

from app.core.workspace import WorkspaceError, _resolve_inside

MAX_VIEW = 2000
MAX_BYTES = 8 * 1024
MAX_FILES = 100
INDEX_MAX_TOKENS = 400
_NOMBRE = re.compile(r"^[\w\-. /áéíóúñüç]+$", re.I)
_lock = threading.Lock()


class MemoryFileError(Exception):
    pass


def root_for(project_id: str) -> Path:
    from app.memory.projects import project_root
    r = project_root(project_id, create=True).parent / "memory"
    if r.is_symlink():
        raise MemoryFileError("la carpeta de memoria es un enlace simbólico")
    r.mkdir(parents=True, exist_ok=True)
    return r


def root_for_folder(data_dir: Path, folder_id: str) -> Path:
    """Memoria de una carpeta de Andromeda Code: la comparten la conversación principal y todos sus hilos, aunque trabajen en su propia copia."""
    r = Path(data_dir) / "code_memory" / re.sub(r"[^\w-]", "_", str(folder_id))[:64]
    if r.is_symlink():
        raise MemoryFileError("la carpeta de memoria es un enlace simbólico")
    r.mkdir(parents=True, exist_ok=True)
    return r


def _meta_path(root: Path) -> Path:
    return root / ".origins.json"


def _meta(root: Path) -> dict:
    try:
        return json.loads(_meta_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_meta(root: Path, m: dict) -> None:
    from app.platform_support.fsutil import atomic_write_json  # CORE-04
    atomic_write_json(_meta_path(root), m, ensure_ascii=False, indent=1)


def _resolve(root: Path, path: str) -> Path:
    p = (path or "").strip()
    if not p.endswith(".md"):
        raise MemoryFileError("solo se admiten archivos .md")
    if not _NOMBRE.match(p) or p.startswith("."):
        raise MemoryFileError("nombre de archivo no válido")
    try:
        dest = _resolve_inside(root, p)
    except WorkspaceError as exc:
        raise MemoryFileError(str(exc)) from exc
    # sin symlinks en ningún tramo (también si apuntan dentro)
    cur = root
    for seg in Path(p).parts:
        cur = cur / seg
        if cur.is_symlink():
            raise MemoryFileError("los enlaces simbólicos no están permitidos en la memoria")
    return dest


def _audit(root: Path, op: str, path: str, antes: str, despues: str, by: str) -> None:
    from app.platform_support.audit import AuditLog
    diff = "\n".join(list(difflib.unified_diff(antes.splitlines(), despues.splitlines(), lineterm="", n=1))[:80])
    AuditLog(root.parent, "memory_audit.jsonl").record("memoria", op, {"path": path}, 0.0, True, len(despues), path=path,
                                                      diff=diff, by=by)


def _files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.md") if not p.is_symlink())


def view(root: Path, path: str = "", view_range: list[int] | None = None) -> str:
    if not path:
        meta = _meta(root)
        out = [f"{p.relative_to(root).as_posix()}  ({p.stat().st_size} B, origen {meta.get(p.relative_to(root).as_posix(), {}).get('origin', 'user')})"
               for p in _files(root)]
        return "\n".join(out) or "(memoria del proyecto vacía)"
    dest = _resolve(root, path)
    if not dest.is_file():
        raise MemoryFileError(f"no existe {path}")
    lineas = dest.read_text(encoding="utf-8").splitlines()
    a, b = (view_range or [1, len(lineas)])[:2] if view_range else (1, len(lineas))
    a, b = max(1, int(a)), min(len(lineas), int(b) if int(b) > 0 else len(lineas))
    texto = "\n".join(f"{i:>4}\t{lineas[i - 1]}" for i in range(a, b + 1))
    if len(texto) > MAX_VIEW:
        texto = texto[:MAX_VIEW] + f"\n[… recortado: usa view_range para ver más ({len(lineas)} líneas)]"
    return texto


def create(root: Path, path: str, file_text: str, *, origin: str = "ai", confirm: bool = False, by: str = "model") -> str:
    data = (file_text or "").encode("utf-8")
    if len(data) > MAX_BYTES:
        raise MemoryFileError(f"el archivo supera {MAX_BYTES // 1024} KB")
    with _lock:
        dest = _resolve(root, path)
        rel = dest.relative_to(root.resolve()).as_posix()
        meta = _meta(root)
        if not dest.exists() and len(_files(root)) >= MAX_FILES:
            raise MemoryFileError(f"la memoria del proyecto ya tiene {MAX_FILES} archivos")
        antes = dest.read_text(encoding="utf-8") if dest.exists() else ""
        if dest.exists() and meta.get(rel, {}).get("origin", "user") == "user" and by == "model" and not confirm:
            raise MemoryFileError("ese archivo lo escribió el usuario: sobrescribirlo requiere su confirmación")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(file_text, encoding="utf-8")
        meta[rel] = {"origin": origin, "confidence": 0.3 if origin == "externo" else (1.0 if origin == "user" else 0.6)}
        _save_meta(root, meta)
        _audit(root, "create", rel, antes, file_text, by)
    return f"Guardado memory/{rel} ({len(data)} B)."


def replace(root: Path, path: str, old_str: str, new_str: str, *, origin: str | None = None, by: str = "model") -> str:
    with _lock:
        dest = _resolve(root, path)
        if not dest.is_file():
            raise MemoryFileError(f"no existe {path}")
        texto = dest.read_text(encoding="utf-8")
        n = texto.count(old_str) if old_str else 0
        if n != 1:
            raise MemoryFileError("old_str no aparece" if n == 0 else f"old_str aparece {n} veces: hazlo único")
        nuevo = texto.replace(old_str, new_str, 1)
        if len(nuevo.encode("utf-8")) > MAX_BYTES:
            raise MemoryFileError(f"el archivo superaría {MAX_BYTES // 1024} KB")
        dest.write_text(nuevo, encoding="utf-8")
        rel = dest.relative_to(root.resolve()).as_posix()
        if origin == "externo":
            meta = _meta(root)
            meta[rel] = {"origin": "externo", "confidence": 0.3}
            _save_meta(root, meta)
        _audit(root, "replace", rel, texto, nuevo, by)
    return f"Actualizado memory/{rel}."


def confirm(root: Path, path: str) -> None:
    meta = _meta(root)
    meta[path] = {"origin": "user", "confidence": 1.0}
    _save_meta(root, meta)


def index_md(root: Path, *, incognito: bool = False) -> str:
    """INDEX.md (≤ 400 tokens): una línea por archivo confirmado; progress.md primero."""
    if incognito:
        return ""
    meta = _meta(root)
    out, tok = ["# Memoria del proyecto"], 8
    fs = sorted(_files(root), key=lambda p: (p.name != "progress.md", p.name))
    for p in fs:
        rel = p.relative_to(root).as_posix()
        if rel == "INDEX.md" or meta.get(rel, {}).get("origin") == "externo":
            continue
        primera = next((ln.strip("# ").strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()), "")[:80]
        linea = f"- {rel}: {primera}"
        if tok + len(linea) // 3 + 1 > INDEX_MAX_TOKENS:
            out.append("- …")
            break
        out.append(linea)
        tok += len(linea) // 3 + 1
    texto = "\n".join(out) if len(out) > 1 else ""
    if texto:
        try:
            (root / "INDEX.md").write_text(texto + "\n", encoding="utf-8")
        except OSError:
            pass
    return texto


SESSION_HINT = ("Al empezar una tarea de este proyecto, revisa memory/progress.md antes de empezar (memory_view). "
                "Al terminar, actualízalo con memory_replace: qué se hizo y qué queda.")
