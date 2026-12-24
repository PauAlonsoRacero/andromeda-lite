"""autocommit.py — NEW-46: commits automáticos OPCIONALES por cambio aprobado.

Opt-in por proyecto (carpeta de Code). Al activarlo se crea una rama AISLADA `andromeda/auto-<nombre>` desde el HEAD de ese momento;
cada archivo que se acepta en la revisión (CODE-06) deja un commit en esa rama con un mensaje descriptivo. Rechazar después lo que ya
tenía commit deja un commit de deshacer (nunca se reescribe historia): la rama sigue a version_store, que es la fuente de verdad.

Por qué es seguro:
  · Solo plumbing (`hash-object`, `read-tree`/`update-index` en un ÍNDICE TEMPORAL, `write-tree`, `commit-tree`, `update-ref` con el valor
    anterior esperado). Nunca toca el HEAD, el índice, el árbol de trabajo ni las ramas de la persona; nunca hace push ni fetch.
  · El contenido de cada commit sale del blob que version_store registró para ese cambio, NO del disco: lo que la persona tenga sin commit
    (en ese u otros archivos) no se mezcla. Si el archivo se editó a mano después, el commit lleva la versión del agente y se avisa.
  · Si la rama ya existe y no la creó Andromeda, no se activa (no se adueña de ramas ajenas).
  · Fallar al hacer commit nunca impide aceptar/rechazar: se devuelve el error y el cambio en disco sigue igual.
Estado en `<datos>/autocommit.json` (escritura atómica). Desactivar no borra la rama ni sus commits.
"""
from __future__ import annotations

import json
import re
import tempfile
import threading
from pathlib import Path

from app.workspace import git

STATE_FILE = "autocommit.json"
BRANCH_PREFIX = "andromeda/auto-"
AUTHOR = {"GIT_AUTHOR_NAME": "Andromeda", "GIT_AUTHOR_EMAIL": "andromeda@localhost",
          "GIT_COMMITTER_NAME": "Andromeda", "GIT_COMMITTER_EMAIL": "andromeda@localhost"}
MAX_LOG = 200
_LOCK = threading.Lock()


class AutoCommitError(Exception):
    def __init__(self, key: str, msg: str = ""):
        super().__init__(msg or key)
        self.key = key


def _path() -> Path:
    from app.platform_support import paths
    return paths.data_dir() / STATE_FILE


def _load() -> dict:
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    from app.platform_support.fsutil import atomic_write_json
    atomic_write_json(_path(), d)


def _slug(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", name or "proyecto").strip("-.")[:30]
    return s or "proyecto"


def status(fid: str, root: Path) -> dict:
    cfg = _load().get(fid) or {}
    repo = git.available() and git.is_repo(root)
    out = {"enabled": bool(cfg.get("enabled")) and repo, "repo": repo, "branch": cfg.get("branch"),
           "commits": list(cfg.get("log") or [])[-20:], "push": False}
    if repo and cfg.get("branch"):
        try:
            out["tip"] = git.run(root, ["rev-parse", "--verify", "-q", f"refs/heads/{cfg['branch']}"]).strip()[:12]
        except git.GitError:
            out["tip"] = None
    return out


def enable(fid: str, root: Path, enabled: bool) -> dict:
    """Activa (crea la rama aislada si hace falta) o desactiva. Desactivar conserva rama y commits."""
    with _LOCK:
        d = _load()
        cfg = dict(d.get(fid) or {})
        if not enabled:
            cfg["enabled"] = False
            d[fid] = cfg
            _save(d)
            return status(fid, root)
        if not git.available():
            raise AutoCommitError("err.autocommit_no_git")
        if not git.is_repo(root):
            raise AutoCommitError("err.autocommit_not_repo")
        top = git.toplevel(root)
        branch = cfg.get("branch") or BRANCH_PREFIX + _slug(top.name)
        ref = f"refs/heads/{branch}"
        try:
            existe = git.run(top, ["rev-parse", "--verify", "-q", ref]).strip()
        except git.GitError:
            existe = ""
        if existe and not cfg.get("created"):
            raise AutoCommitError("err.autocommit_branch_exists", branch)
        if not existe:
            try:
                head = git.run(top, ["rev-parse", "--verify", "HEAD"]).strip()
            except git.GitError as exc:
                raise AutoCommitError("err.autocommit_no_head") from exc
            git.run(top, ["update-ref", ref, head, "0" * 40])        # crea la rama SOLO si no existe (valor anterior = vacío)
            cfg["base"] = head
        cfg.update({"enabled": True, "branch": branch, "created": True, "root": str(top)})
        cfg.setdefault("log", [])
        d[fid] = cfg
        _save(d)
    return status(fid, root)


def _commit_paths(top: Path, branch: str, files: dict[str, bytes | None], message: str) -> str:
    """Un commit en `branch` que pone cada ruta con su contenido (None = quitarla), partiendo del árbol de la punta de la rama."""
    ref = f"refs/heads/{branch}"
    parent = git.run(top, ["rev-parse", "--verify", ref]).strip()
    with tempfile.TemporaryDirectory(prefix="andromeda-ac-") as tmp:
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index"), **AUTHOR}
        git.run(top, ["read-tree", parent], env_extra=env)
        for rel, data in files.items():
            if data is None:
                git.run(top, ["update-index", "--force-remove", "--", rel], env_extra=env)
            else:
                blob = git.run(top, ["hash-object", "-w", "--stdin"], input=data).strip()
                git.run(top, ["update-index", "--add", "--cacheinfo", f"100644,{blob},{rel}"], env_extra=env)
        tree = git.run(top, ["write-tree"], env_extra=env).strip()
        if tree == git.run(top, ["rev-parse", f"{parent}^{{tree}}"]).strip():
            return ""                                                  # nada que registrar (mismo contenido)
        new = git.run(top, ["commit-tree", tree, "-p", parent, "-F", "-"], env_extra=env, input=message.encode("utf-8")).strip()
        git.run(top, ["update-ref", ref, new, parent])                 # falla si alguien movió la rama entretanto
    return new


def _final_files(st, cp: int, path: str) -> tuple[dict[str, bytes | None], str]:
    """Contenido aprobado de `path` en el punto `cp` según version_store (no el disco). También la ruta de origen si se movió."""
    rows = [r for r in st.changes(cp) if st.key(r["path"]) == st.key(path)]
    if not rows:
        raise AutoCommitError("err.autocommit_not_in_cp")
    first, last = rows[0], rows[-1]
    out: dict[str, bytes | None] = {}
    if last["op"] == "move" and last.get("src"):
        out[last["src"]] = None
    data = None
    hv = st.hunk_view(cp, path)
    if hv.get("supported") and any(h.get("state") == "rejected" for h in hv.get("hunks") or []):
        from app.workspace import hunks as hk
        before, after, hs, rej, _dec = st._hunk_state(cp, path)        # noqa: SLF001 — mismo cálculo que la revisión por bloques
        data = hk.render(before, after, hs, rej)
    elif last["after"] is not None:
        data = st.get(last["after"])
    out[last["path"]] = data
    return out, first["op"] if first["op"] == "create" else last["op"]


def _rel_in_repo(st, top: Path, rel: str) -> str:
    p = (Path(st.root) / rel).resolve()
    return p.relative_to(top).as_posix()


def _record(fid: str, entry: dict) -> None:
    d = _load()
    cfg = dict(d.get(fid) or {})
    cfg["log"] = (list(cfg.get("log") or []) + [entry])[-MAX_LOG:]
    d[fid] = cfg
    _save(d)


def on_accept(fid: str, st, cp: int, path: str, tool: str = "") -> dict | None:
    """Tras aceptar un archivo: commit con su versión aprobada. None si el proyecto no tiene auto-commit."""
    cfg = _load().get(fid) or {}
    if not cfg.get("enabled"):
        return None
    with _LOCK:
        try:
            top = Path(cfg.get("root") or git.toplevel(st.root))
            files, op = _final_files(st, cp, path)
            enrepo = {_rel_in_repo(st, top, r): v for r, v in files.items()}
            import hashlib
            disco = Path(st.root) / path
            actual = disco.read_bytes() if disco.is_file() else None
            humano = actual != files.get(path)
            verbo = {"create": "crea", "delete": "borra", "move": "mueve"}.get(op, "modifica")
            msg = (f"andromeda: {verbo} {path}\n\nCambio aprobado en Andromeda (punto de control {cp}"
                   + (f", herramienta {tool}" if tool else "") + ").\nRama automatica: nunca se publica (sin push).\n")
            sha = _commit_paths(top, cfg["branch"], enrepo, msg)
        except AutoCommitError as exc:
            return {"ok": False, "error_key": exc.key}
        except (git.GitError, OSError, ValueError) as exc:
            return {"ok": False, "error_key": "err.autocommit_failed", "detail": str(exc)[:200]}
        entry = {"cp": cp, "path": path, "sha": sha, "kind": "accept",
                 "content": hashlib.sha256(files.get(path) or b"").hexdigest()[:16] if files.get(path) is not None else None}
        if sha:
            _record(fid, entry)
        return {"ok": True, "sha": sha[:12], "branch": cfg["branch"], "human_changes_excluded": humano}


def on_undo(fid: str, st, cp: int, path: str) -> dict | None:
    """Tras rechazar (deshacer en Andromeda) un archivo cuyo cambio ya tenía commit: commit de deshacer con el estado restaurado."""
    cfg = _load().get(fid) or {}
    if not cfg.get("enabled"):
        return None
    if not any(e.get("cp") == cp and e.get("path") == path and e.get("kind") == "accept" and e.get("sha") for e in cfg.get("log") or []):
        return None                                                    # nunca tuvo commit: nada que deshacer en git
    with _LOCK:
        try:
            top = Path(cfg.get("root") or git.toplevel(st.root))
            rows = [r for r in st.changes(cp) if st.key(r["path"]) == st.key(path)]
            first = rows[0]
            files: dict[str, bytes | None] = {path: st.get(first["before"]) if first["before"] is not None else None}
            if rows[-1]["op"] == "move" and rows[-1].get("src"):
                src = rows[-1]["src"]
                files = {path: None, src: st.get(first["before"]) if first["before"] is not None else None}
            enrepo = {_rel_in_repo(st, top, r): v for r, v in files.items()}
            sha = _commit_paths(top, cfg["branch"], enrepo,
                                f"andromeda: deshace {path}\n\nRechazado en Andromeda (punto de control {cp}).\n")
        except (AutoCommitError, git.GitError, OSError, ValueError, IndexError) as exc:
            return {"ok": False, "error_key": getattr(exc, "key", "err.autocommit_failed")}
        if sha:
            _record(fid, {"cp": cp, "path": path, "sha": sha, "kind": "undo"})
        return {"ok": True, "sha": sha[:12], "branch": cfg["branch"]}


def on_rewind(fid: str, st, to_cp: int) -> dict | None:
    """Tras «volver a este punto» (CODE-07): un único commit de deshacer para los archivos con commit en los turnos ≥ `to_cp`, con el
    estado de antes del primero de esos turnos (lo que version_store acaba de restaurar)."""
    cfg = _load().get(fid) or {}
    if not cfg.get("enabled"):
        return None
    log = list(cfg.get("log") or [])
    vivos: dict[tuple, dict] = {}
    for e in log:
        k = (e.get("cp"), e.get("path"))
        if e.get("kind") == "accept" and e.get("sha"):
            vivos[k] = e
        elif e.get("kind") in ("undo", "rewind"):
            vivos.pop(k, None)
    afectados = sorted({(c, p) for (c, p) in vivos if isinstance(c, int) and c >= to_cp})
    if not afectados:
        return None
    with _LOCK:
        try:
            top = Path(cfg.get("root") or git.toplevel(st.root))
            files: dict[str, bytes | None] = {}
            for c, p in afectados:                                     # ordenado por punto: el primero que toca la ruta manda
                if p in files:
                    continue
                rows = [r for r in st.changes(c) if st.key(r["path"]) == st.key(p)]
                if not rows:
                    continue
                files[p] = st.get(rows[0]["before"]) if rows[0]["before"] is not None else None
                if rows[-1]["op"] == "move" and rows[-1].get("src"):
                    files[p], files[rows[-1]["src"]] = None, files[p]
            enrepo = {_rel_in_repo(st, top, r): v for r, v in files.items()}
            sha = _commit_paths(top, cfg["branch"], enrepo,
                                f"andromeda: vuelve al punto {to_cp}\n\nDeshecho en Andromeda ({len(files)} archivos).\n")
        except (AutoCommitError, git.GitError, OSError, ValueError) as exc:
            return {"ok": False, "error_key": getattr(exc, "key", "err.autocommit_failed")}
        for c, p in afectados:
            _record(fid, {"cp": c, "path": p, "sha": sha, "kind": "rewind"})
        return {"ok": True, "sha": sha[:12], "branch": cfg["branch"]}
