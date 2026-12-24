"""control_plane/thread_worktree.py — un hilo de Andromeda Code en su propio worktree de git.

  · Carpeta: `<repo>/.andromeda-worktrees/<hilo>`, en la rama `andromeda/hilo-<hilo>`. Se anota en `.git/info/exclude` (no se toca tu
    `.gitignore`), así el checkout principal no la ve.
  · `.worktreeinclude` decide qué archivos sin versionar se copian (mismas reglas y topes que `core/worktree_include.py`).
  · Al terminar, un worktree sin cambios se quita solo. Con cambios nunca: la persona los lleva a su carpeta o los descarta.
  · «Llevar a mi carpeta» copia archivo a archivo por el Workspace (con punto de control: se puede deshacer), mezclando con lo que hayas
    editado tú. Si algo choca no se escribe nada. Nunca hace commit ni push.
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from app.core import worktree_include as wi
from app.workspace import git as cg

DIR = ".andromeda-worktrees"        # no dentro de `.andromeda/`: esa carpeta está protegida y el agente no podría escribir
MAX_FILES = 500
MAX_BYTES = 5 * 1024 * 1024


class WorktreeError(ValueError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code


def _git_dir(root: Path) -> Path:
    raw = Path(cg.run(root, ["rev-parse", "--git-common-dir"]).strip())
    return (raw if raw.is_absolute() else root / raw).resolve()


def _exclude(root: Path) -> None:
    f = _git_dir(root) / "info" / "exclude"
    line = f"/{DIR}/"
    text = f.read_text(encoding="utf-8", errors="replace") if f.is_file() else ""
    if line not in text.splitlines():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text + ("" if not text or text.endswith("\n") else "\n") + line + "\n", encoding="utf-8")


def branch_of(tid: str) -> str:
    return f"{cg.BRANCH_PREFIX}hilo-{tid}"


def available(root: Path) -> bool:
    """Hace falta un repositorio con al menos un commit."""
    try:
        return cg.is_repo(root) and bool(cg.run(root, ["rev-parse", "--verify", "HEAD"]).strip())
    except cg.GitError:
        return False


def create(root: Path, tid: str, manifest_dir: Path) -> dict:
    """Crea el worktree del hilo y copia lo que pida `.worktreeinclude`. `path` es la carpeta equivalente a `root` dentro de él."""
    if not available(root):
        raise WorktreeError("no_repo", "la carpeta no es un repositorio de git con algún commit")
    root = root.resolve()
    top = cg.toplevel(root)
    dest = top / DIR / tid
    if not cg.valid_name(tid) or dest.exists():
        raise WorktreeError("exists", "ya hay una carpeta para este hilo")
    if (top / DIR).is_symlink():
        raise WorktreeError("symlink", f"{DIR} es un enlace simbólico")
    _exclude(top)
    dest.parent.mkdir(parents=True, exist_ok=True)
    cg.run(top, ["worktree", "add", "-b", branch_of(tid), str(dest)], timeout=60)
    copied: list[str] = []
    try:
        if (top / wi.FILENAME).is_file():
            copied = wi.apply(top, dest, wi.plan(top, dest)["fingerprint"], manifest_dir)["copied"]
        work = dest / root.relative_to(top)
        if not work.is_dir():
            raise WorktreeError("no_commit", "esta subcarpeta todavía no está en ningún commit")
    except Exception:
        _drop(top, dest, tid)
        raise
    return {"path": str(work.resolve()), "top": str(dest.resolve()), "base": cg.run(dest, ["rev-parse", "HEAD"]).strip(), "copied": copied}


def _drop(main: Path, dest: Path, tid: str) -> None:
    if dest.exists():
        cg.remove_worktree(main, dest, force=True)
    else:
        cg.run(main, ["worktree", "prune"])
    try:
        cg.run(main, ["branch", "-D", branch_of(tid)])
    except cg.GitError:
        pass                                                           # la persona pudo renombrarla o borrarla


def _changes(wt: dict) -> list[tuple[str, str]]:
    """[(ruta desde la raíz del repo, 'write'|'delete')] frente al commit de partida, con lo confirmado y lo que no. Los archivos que
    trajo `.worktreeinclude` no cuentan."""
    top = Path(wt["top"])
    copied = set(wt.get("copied") or [])
    out: dict[str, str] = {}
    parts = cg.run(top, ["diff", "--name-status", "--no-renames", "-z", wt["base"]]).split("\0")
    for state, path in zip(parts[0::2], parts[1::2], strict=False):
        out[path] = "delete" if state.startswith("D") else "write"
    for path in cg.run(top, ["ls-files", "--others", "--exclude-standard", "-z"]).split("\0"):
        if path and path not in copied:
            out[path] = "write"
    return sorted(out.items())


def state(wt: dict) -> dict:
    """Qué hay en el worktree del hilo. `missing`: alguien lo quitó por fuera."""
    if not Path(wt["top"]).is_dir():
        return {"missing": True, "files": [], "clean": True}
    files = _changes(wt)
    return {"missing": False, "files": [p for p, _ in files][:MAX_FILES], "clean": not files, "branch": cg.run(Path(wt["top"]), ["rev-parse", "--abbrev-ref", "HEAD"]).strip()}


def _merge3(ours: bytes, base: bytes, theirs: bytes) -> bytes | None:
    """Mezcla de tres vías de texto. None si choca o no es texto."""
    if any(b"\0" in x[:8000] for x in (ours, base, theirs)):
        return None
    with tempfile.TemporaryDirectory(prefix="andromeda-mezcla-") as d:
        for name, data in (("ours", ours), ("base", base), ("theirs", theirs)):
            (Path(d) / name).write_bytes(data)
        try:
            cg.run(Path(d), ["merge-file", "ours", "base", "theirs"])
        except cg.GitError:
            return None
        return (Path(d) / "ours").read_bytes()


def _same_eol(ours: bytes | None, data: bytes | None) -> bytes | None:
    """`data` con los finales de línea de la carpeta. Git para Windows guarda LF y deja CRLF en los archivos: no es un cambio de la persona."""
    if ours is None or data is None or b"\0" in data[:8000] or b"\r\n" not in ours or b"\r\n" in data:
        return data
    return data.replace(b"\n", b"\r\n")


def _base_bytes(top: Path, base: str, path: str) -> bytes | None:
    import subprocess
    try:                                                               # binario: `cg.run` decodifica texto
        r = subprocess.run(["git", "cat-file", "blob", f"{base}:{path}"], cwd=str(top), env=cg._env(), capture_output=True,   # nosec B603 B607
                           timeout=cg.TIMEOUT_S, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WorktreeError("git", str(exc)) from exc
    return r.stdout if r.returncode == 0 else None


def apply(wt: dict, folder: Path, conv: str, label: str) -> dict:
    """Lleva los cambios a la carpeta de la persona. Todo o nada: si algo choca devuelve `conflicts` y no escribe."""
    from app.core.workspace import Workspace
    top, folder = Path(wt["top"]), folder.resolve()
    main = cg.toplevel(folder)
    prefix = folder.relative_to(main)
    todo: list[tuple[str, bytes | None]] = []
    conflicts, outside = [], []
    for path, op in _changes(wt)[:MAX_FILES + 1]:
        src, dst = top / path, main / path
        try:
            rel = Path(path).relative_to(prefix).as_posix()
        except ValueError:
            outside.append(path)
            continue
        if src.is_symlink() or dst.is_symlink() or (op == "write" and src.stat().st_size > MAX_BYTES):
            conflicts.append(path)
            continue
        base = _base_bytes(top, wt["base"], path)
        theirs = src.read_bytes() if op == "write" else None
        ours = dst.read_bytes() if dst.is_file() else None
        base, theirs = _same_eol(ours, base), _same_eol(ours, theirs)
        if ours == theirs:
            continue
        if ours == base:
            todo.append((rel, theirs))
        elif None not in (ours, base, theirs) and (mixed := _merge3(ours, base, theirs)) is not None:
            todo.append((rel, mixed))
        else:
            conflicts.append(path)
    if len(todo) > MAX_FILES:
        raise WorktreeError("too_many", f"más de {MAX_FILES} archivos")
    if conflicts or outside:
        return {"applied": [], "conflicts": conflicts, "outside": outside}
    if not todo:
        return {"applied": [], "conflicts": [], "outside": []}
    ws = Workspace(root=folder)
    ws.checkpoint = ws.versions.begin(conv, "hilo", label) if ws.versions is not None else None
    try:
        for rel, data in todo:
            if data is None and ws.versions is not None:
                ws.versions.delete(ws.checkpoint, rel, "apply_thread")          # recuperable desde el punto de control
            elif data is None:
                ws.delete(rel)
            else:
                ws.write_bytes(rel, data, "apply_thread")
    except Exception:
        if ws.checkpoint is not None:
            ws.versions.restore(ws.checkpoint, force=True)
        raise
    return {"applied": [r for r, _ in todo], "conflicts": [], "outside": [], "cp": ws.checkpoint}


def remove(wt: dict, folder: Path, tid: str) -> None:
    _drop(cg.toplevel(folder), Path(wt["top"]), tid)
    parent = Path(wt["top"]).parent
    if parent.name == DIR and parent.is_dir() and not any(parent.iterdir()):
        shutil.rmtree(parent, ignore_errors=True)


# ── el hilo y su carpeta aislada ─────────────────────────────────────────────

def _registry(store):
    from app.code.folders import FolderRegistry
    return FolderRegistry(store.path.parent)


def _trust(store):
    from app.security.workspace_trust import TrustStore
    return TrustStore(store.path.parent / "trust.json")


def attach(store, t: dict) -> dict:
    """Crea la carpeta aislada del hilo y la registra. Hereda la confianza de la carpeta: es el mismo repositorio."""
    reg = _registry(store)
    root = reg.resolve(t["folder_id"])
    wt = create(root, t["id"], store.path.parent / "worktree_manifests")
    try:
        entry = reg.add(wt["path"], parent=t["folder_id"], thread=t["id"])
    except ValueError:
        remove(wt, root, t["id"])
        raise
    trust = _trust(store)
    if trust.is_trusted(root):
        trust.trust(wt["path"])
    return store.update(t["id"], work_folder=entry["id"], worktree=wt)


def release(store, t: dict) -> dict:
    """Quita la carpeta aislada y su rama. Quien llama ya comprobó que no se pierde nada o que la persona lo ha pedido."""
    reg = _registry(store)
    remove(t["worktree"], reg.resolve(t["folder_id"]), t["id"])
    reg.remove(t["work_folder"])
    _trust(store).revoke(t["worktree"]["path"])
    return store.update(t["id"], work_folder="", worktree={})


def release_if_clean(store, t: dict) -> bool:
    if not state(t["worktree"])["clean"]:
        return False
    release(store, t)
    return True
