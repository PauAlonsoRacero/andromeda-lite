"""codefiles.py — PANE-04: archivos de la carpeta de Code (árbol perezoso, lectura, escritura con conflicto, búsqueda).

Todo pasa por `_resolve_inside` (no se sale de la carpeta registrada). Los archivos sensibles (claves, .env, configuración
de MCP…) se pueden LEER pero no escribir desde el panel. La escritura es atómica y exige el hash que el cliente leyó:
si el archivo cambió por debajo (otro editor, el agente), responde 409 con el contenido actual y no pisa nada."""
from __future__ import annotations

import hashlib
import asyncio
import os
import re
import tempfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.platform_support import paths as _paths
from app.platform_support import text_encoding as _te
from app.security.sensitive_paths import is_sensitive
from app.core.workspace import WorkspaceError, _resolve_inside
from app.routes.code import _root

router = APIRouter(prefix="/api/code/folders/{fid}/fs", tags=["Code"])
MAX_ENTRIES = 2000
MAX_READ = 1_000_000          # 1 MB: por encima no se abre en el editor del panel
MAX_SEARCH_HITS = 200
MAX_SEARCH_FILES = 5000
SKIP_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next", ".cache", ".andromeda-worktrees"})
_CONFIG_NAMES = re.compile(r"(^|/)(\.mcp\.json|\.env(\..*)?|\.npmrc|\.netrc|\.pypirc|credentials(\.json)?|id_(rsa|ed25519|ecdsa)(\.pub)?|.*\.(pem|key|p12|pfx))$", re.I)
VERSIONS_KEPT = 5


def _inside(fid: str, rel: str) -> tuple[Path, Path]:
    root = _root(fid)
    if not rel or rel in (".", "./"):
        return root, root.resolve()
    try:
        return root, _resolve_inside(root, rel)
    except WorkspaceError as exc:
        raise HTTPException(400, str(exc)) from exc


def _sens(root: Path, p: Path) -> bool:
    rel = p.relative_to(root.resolve()).as_posix() if p != root.resolve() else ""
    return bool(_CONFIG_NAMES.search(rel)) or is_sensitive(p)


def served_path(fid: str, rel: str) -> Path:
    """Archivo de la carpeta que se puede enseñar o descargar desde una tarjeta: confinado, y nunca claves ni configuración sensible."""
    root, p = _inside(fid, rel)
    if _sens(root, p):
        raise HTTPException(403, {"error_key": "pane.files_readonly"})
    return p


def _hash(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:20]


def _is_text(b: bytes) -> bool:
    return b"\x00" not in b[:8192]


def scope_warning(root: Path) -> str | None:
    """Clave de aviso si la carpeta es demasiado amplia para trabajar en ella (inicio, raíz de disco, Descargas…)."""
    r = root.resolve()
    home = Path.home().resolve()
    if r == home or r.parent == r:
        return "broad_home"
    if r.parent == home and r.name.lower() in {"desktop", "escritorio", "documents", "documentos", "downloads", "descargas"}:
        return "broad_common"
    return None


@router.get("/tree")
async def tree(fid: str, path: str = "") -> JSONResponse:
    root, d = _inside(fid, path)
    if not d.is_dir():
        raise HTTPException(404, "no es una carpeta")
    out = []
    try:
        entries = sorted(d.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower()))
    except OSError as exc:
        raise HTTPException(403, str(exc)) from exc
    truncated = len(entries) > MAX_ENTRIES
    for e in entries[:MAX_ENTRIES]:
        try:
            st = e.lstat()
            link = e.is_symlink()
            out.append({"name": e.name, "type": "dir" if e.is_dir() and not link else "file", "size": st.st_size, "mtime": int(st.st_mtime),
                        "symlink": link, "sensitive": _sens(root, e) if not link else False, "skipped": e.name in SKIP_DIRS})
        except OSError:
            continue
    return JSONResponse({"path": path, "entries": out, "truncated": truncated, "warn": scope_warning(root) if not path else None})


@router.get("/read")
async def read(fid: str, path: str) -> JSONResponse:
    root, p = _inside(fid, path)
    if not p.is_file():
        raise HTTPException(404, "archivo inexistente")
    size = p.stat().st_size
    if size > MAX_READ:
        return JSONResponse({"path": path, "binary": False, "too_large": True, "size": size})
    b = p.read_bytes()
    if not _is_text(b):
        return JSONResponse({"path": path, "binary": True, "size": size})
    sens = _sens(root, p)
    txt, enc = _te.decode(b) or (b.decode("utf-8", "replace"), "utf-8")      # 30-nov: Windows-1252/Latin-1 se leen bien
    return JSONResponse({"path": path, "content": txt, "encoding": enc, "hash": _hash(b), "size": size, "readonly": sens or p.is_symlink(), "sensitive": sens})


def _save_version(fid: str, path: str, old: bytes) -> None:
    d = _paths.data_dir() / "code_versions" / fid / hashlib.sha256(path.encode()).hexdigest()[:16]
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{_hash(old)}.txt").write_bytes(old)
    files = sorted(d.glob("*.txt"), key=lambda f: f.stat().st_mtime)
    for f in files[:-VERSIONS_KEPT]:
        f.unlink(missing_ok=True)


@router.put("/write")
async def write(fid: str, request: Request) -> JSONResponse:
    """Body: {path, content, base_hash, force?}. base_hash = el que devolvió /read (vacío solo al crear)."""
    body = await request.json()
    path = str(body.get("path") or "")
    content = str(body.get("content") or "")
    root, p = _inside(fid, path)
    if p.exists() and p.is_dir():
        raise HTTPException(400, "es una carpeta")
    if _sens(root, p) or p.is_symlink():
        return JSONResponse(status_code=403, content={"error_key": "pane.files_readonly"})
    if len(content.encode("utf-8")) > MAX_READ:
        return JSONResponse(status_code=413, content={"error_key": "pane.files_too_large"})
    old = p.read_bytes() if p.exists() else None
    if old is not None and not body.get("force") and _hash(old) != str(body.get("base_hash") or ""):
        return JSONResponse(status_code=409, content={"conflict": True, "current": _te.decode_lossy(old), "hash": _hash(old)})
    # 30-nov: se guarda en la codificación que ya tenía el archivo; si no cabe, error con los caracteres (nunca «?»)
    enc = "utf-8" if old is None or body.get("to_utf8") else (_te.detect(old) or "utf-8")
    try:
        new = _te.encode(content, enc)
    except _te.EncodingMismatch as exc:
        return JSONResponse(status_code=400, content={"error": str(exc), "encoding": exc.encoding, "chars": exc.chars[:50],
                                                      "convert_option": "to_utf8"})
    p.parent.mkdir(parents=True, exist_ok=True)
    if old is not None:
        _save_version(fid, path, old)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".andromeda-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(new)
        if old is not None:
            os.chmod(tmp, p.stat().st_mode & 0o777)
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return JSONResponse({"ok": True, "hash": _hash(new), "size": len(new)})


@router.get("/versions")
async def versions(fid: str, path: str) -> JSONResponse:
    _inside(fid, path)
    d = _paths.data_dir() / "code_versions" / fid / hashlib.sha256(path.encode()).hexdigest()[:16]
    items = []
    if d.is_dir():
        for f in sorted(d.glob("*.txt"), key=lambda f: f.stat().st_mtime, reverse=True):
            items.append({"hash": f.stem, "mtime": int(f.stat().st_mtime), "content": f.read_text(encoding="utf-8", errors="replace")})
    return JSONResponse({"versions": items})


def _search_sync(root: Path, low: str, content: bool) -> tuple[list, bool]:
    hits, files_seen, truncated = [], 0, False
    for dirpath, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for name in sorted(files):
            files_seen += 1
            if files_seen > MAX_SEARCH_FILES or len(hits) >= MAX_SEARCH_HITS:
                truncated = True
                break
            fp = Path(dirpath) / name
            rel = fp.relative_to(root).as_posix()
            if low in name.lower():
                hits.append({"path": rel, "kind": "name"})
            if content and not fp.is_symlink() and not _sens(root, fp):
                try:
                    if fp.stat().st_size > MAX_READ:
                        continue
                    b = fp.read_bytes()
                except OSError:
                    continue
                if not _is_text(b):
                    continue
                for n, line in enumerate(_te.decode_lossy(b).splitlines(), 1):
                    if low in line.lower():
                        hits.append({"path": rel, "kind": "content", "line": n, "text": line.strip()[:200]})
                        if len(hits) >= MAX_SEARCH_HITS:
                            break
        if truncated:
            break
    return hits, truncated


@router.get("/search")
async def search(fid: str, q: str, content: bool = False) -> JSONResponse:
    """Filtra por nombre (siempre) y, con content=true, busca dentro de archivos de texto."""
    q = q.strip()
    if not q:
        return JSONResponse({"hits": [], "truncated": False})
    root, _ = _inside(fid, "")
    root = root.resolve()
    low = q.lower()
    hits, truncated = await asyncio.to_thread(_search_sync, root, low, content)   # os.walk + lecturas: fuera del bucle de eventos
    return JSONResponse({"hits": hits, "truncated": truncated})


# ── UI-B: crear carpeta, renombrar, borrar (a la papelera de Andromeda) y vista previa de imágenes ──────────────────────────
MAX_RAW = 10_000_000
_RAW_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
              ".svg": "image/svg+xml", ".ico": "image/x-icon", ".bmp": "image/bmp", ".avif": "image/avif"}


def _err(status: int, key: str, **extra) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": True, "error_key": key, **extra})


async def _jbody(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        b = {}
    return b if isinstance(b, dict) else {}


def _guard_write(root: Path, p: Path) -> JSONResponse | None:
    """Permisos: archivos sensibles/enlaces nunca; y las reglas `paths.deny_write` de la política del proyecto (la misma que al agente)."""
    if p == root.resolve():
        return _err(400, "err.invalid_request")
    if _sens(root, p) or p.is_symlink():
        return _err(403, "pane.files_readonly")
    try:
        from app.agent.policy import PolicyStore
        rel = p.relative_to(root.resolve()).as_posix()
        why = PolicyStore(_paths.data_dir() / "policies.json").get(root).denies("write_file", {"path": rel}, root, writes=True)
    except Exception:                                                     # noqa: BLE001 — política ilegible: no bloquea el panel
        why = None
    if why:
        return _err(403, "err.files_policy", reason=why)
    return None


@router.post("/mkdir")
async def mkdir(fid: str, request: Request) -> JSONResponse:
    """Body: {path}. Crea una carpeta (y sus padres) dentro de la carpeta de Code."""
    root, p = _inside(fid, str((await _jbody(request)).get("path") or ""))
    if (g := _guard_write(root, p)):
        return g
    if p.exists():
        return _err(409, "err.doctor_exists")
    p.mkdir(parents=True)
    return JSONResponse({"ok": True, "path": p.relative_to(root.resolve()).as_posix()})


@router.post("/rename")
async def rename(fid: str, request: Request) -> JSONResponse:
    """Body: {path, to}. Renombra o mueve dentro de la misma carpeta de Code; nunca pisa algo que ya existe."""
    b = await _jbody(request)
    root, src = _inside(fid, str(b.get("path") or ""))
    _, dst = _inside(fid, str(b.get("to") or ""))
    if not src.exists() and not src.is_symlink():
        return _err(404, "err.not_found")
    for x in (src, dst):
        if (g := _guard_write(root, x)):
            return g
    if dst.exists():
        return _err(409, "err.doctor_exists")
    if src.is_dir() and (dst == src or src in dst.parents):
        return _err(400, "err.invalid_request")
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.replace(src, dst)
    return JSONResponse({"ok": True, "path": dst.relative_to(root.resolve()).as_posix()})


@router.post("/delete")
async def delete(fid: str, request: Request) -> JSONResponse:
    """Body: {path, confirm: true}. No borra: MUEVE a `<datos>/code_trash/<fid>/<marca>/<ruta>` (recuperable). Sin confirm → 428."""
    import shutil
    import time
    b = await _jbody(request)
    root, p = _inside(fid, str(b.get("path") or ""))
    if b.get("confirm") is not True:
        return _err(428, "err.confirm_required")
    if not p.exists() and not p.is_symlink():
        return _err(404, "err.not_found")
    if (g := _guard_write(root, p)):
        return g
    rel = p.relative_to(root.resolve()).as_posix()
    dest = _paths.data_dir() / "code_trash" / fid / time.strftime("%Y%m%d-%H%M%S") / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(p), str(dest))
    return JSONResponse({"ok": True, "path": rel, "trash": str(dest)})


@router.get("/raw")
async def raw(fid: str, path: str):
    """Bytes de una IMAGEN para la vista previa (tipos cerrados, ≤10 MB, nunca archivos sensibles). SVG sale con CSP sin scripts."""
    from fastapi.responses import Response
    root, p = _inside(fid, path)
    ctype = _RAW_TYPES.get(p.suffix.lower())
    if not ctype or not p.is_file():
        return _err(404, "err.not_found")
    if _sens(root, p) or p.is_symlink():
        return _err(403, "pane.files_readonly")
    if p.stat().st_size > MAX_RAW:
        return _err(413, "pane.files_too_large")
    return Response(p.read_bytes(), media_type=ctype, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                                                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})


@router.get("/view/{path:path}")
async def view(fid: str, path: str, scripts: int = 0):
    """Vista previa por ruta real (como /api/files/view): el CSS y las imágenes relativas de una página creada en Code se resuelven aquí."""
    from fastapi.responses import FileResponse, HTMLResponse
    from app.core.doc_preview import CONVERTIBLES
    from app.core.preview_csp import headers as _hdr
    p = served_path(fid, path)
    if not p.is_file():
        return _err(404, "err.not_found")
    conv = CONVERTIBLES.get(p.suffix.lower())
    if conv:
        try:
            return HTMLResponse(await asyncio.to_thread(conv, p), headers=_hdr(".html", converted=True))
        except Exception:                                  # noqa: BLE001 — documento dañado: se dice, no se cae
            return _err(422, "err.preview_failed")
    from app.core.preview_inline import inline_page
    pagina = await asyncio.to_thread(inline_page, path, p, lambda r: served_path(fid, r), bool(scripts))
    if pagina is not None:
        return HTMLResponse(pagina, headers=_hdr(".html", scripts=bool(scripts)))
    return FileResponse(str(p), headers=_hdr(p.suffix, scripts=bool(scripts)))
