"""git.py — git para el modo Code: estado, diff y worktrees (1.4 §7).

Siempre `subprocess` con lista de argumentos (nada de shell), tiempo límite, sin pedir credenciales (`GIT_TERMINAL_PROMPT=0`) y con los
hooks y el monitor de archivos de git desactivados: un repositorio ajeno no puede ejecutar código nuestro por haberlo mirado.
Los worktrees se crean junto al repositorio (`<repo>-wt-<nombre>`), en una rama `andromeda/<nombre>`, y nunca se borra a la fuerza sin pedirlo.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TIMEOUT_S = 20
MAX_OUT = 200_000
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,40}$")
BRANCH_PREFIX = "andromeda/"


class GitError(Exception):
    pass


def available() -> bool:
    return shutil.which("git") is not None


def _env() -> dict[str, str]:
    from app.platform_support.env import build_child_env
    return build_child_env("git", allow=("DEVELOPER_DIR",), extra={
        "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C.UTF-8" if os.name != "nt" else "C"})


_EMPTY_HOOKS = Path(tempfile.gettempdir()) / "andromeda-no-hooks"

# SA2-01: claves de la configuración DEL REPOSITORIO (.git/config y lo que incluya) que hacen que git ejecute un programa al mirar
# el árbol de trabajo (filtros clean/smudge/process, textconv, diff externo, fsmonitor…). `-c core.fsmonitor=false` y
# `--no-ext-diff` no bastaban: `git diff HEAD` ejecutaba textconv y el filtro clean de un repo ajeno FUERA de cualquier aislamiento.
_EXEC_KEY = re.compile(r"^(?:filter\.(?P<filter>.+)\.(?:clean|smudge|process)|diff\.(?P<diff>.+)\.(?:textconv|command)|diff\.external|"
                       r"core\.fsmonitor|core\.sshcommand|core\.pager|core\.editor|sequence\.editor|merge\..+\.driver|"
                       r"uploadpack\.packobjectshook|gpg\.(?:.+\.)?program|credential\.(?:.+\.)?helper|pager\..+)$", re.I)
_BOOL = {"", "true", "false", "yes", "no", "on", "off", "1", "0"}
# Órdenes que no leen ni escriben el árbol de trabajo (no aplican filtros ni textconv): sin la consulta extra de configuración.
_PLUMBING = {"rev-parse", "check-ref-format", "update-ref", "commit-tree", "write-tree", "read-tree", "hash-object", "update-index",
             "config", "cat-file", "ls-tree", "symbolic-ref", "for-each-ref", "init", "clone", "--version", "version"}
_MAX_DRIVERS = 32


def _subcommand(args: list[str]) -> tuple[int, str]:
    """Posición y nombre de la orden de git, saltando opciones globales `-c clave=valor` delante (learning_git las añade)."""
    i = 0
    while i < len(args) and args[i] == "-c":
        i += 2
    return i, (args[i] if i < len(args) else "")


def repo_exec_config(cwd: Path) -> list[tuple[str, str]]:
    """SA2-01: (clave, valor) de la configuración LOCAL del repositorio (con sus `include`) que ejecutaría un programa.
    La global del usuario no cuenta (es suya, no del repositorio). Leer la configuración no ejecuta nada."""
    if not available():
        return []
    try:
        r = subprocess.run(["git", "config", "--local", "--includes", "-z", "--get-regexp", "."], cwd=str(cwd), env=_env(),  # nosec B603 B607
                           capture_output=True, timeout=TIMEOUT_S, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return []
    out = []
    for item in r.stdout.decode("utf-8", "replace").split("\0"):
        name, _, value = item.partition("\n")
        name = name.strip()
        if not name or not _EXEC_KEY.match(name):
            continue
        if name.lower() == "core.fsmonitor" and value.strip().lower() in _BOOL:
            continue                                   # booleano (el monitor integrado), no un programa
        out.append((name, value))
    return out


def _neutralize(cwd: Path, args: list[str]) -> list[str]:
    """`-c` que anulan los filtros que declara el repositorio y `--no-textconv` en diff/show/log. Más de `_MAX_DRIVERS`
    filtros: no se ejecuta (falla cerrado)."""
    i, sub = _subcommand(args)
    if sub in _PLUMBING:
        return args
    filtros = sorted({m.group("filter") for k, _ in repo_exec_config(cwd) if (m := _EXEC_KEY.match(k)) and m.group("filter")})
    if len(filtros) > _MAX_DRIVERS:
        raise GitError("el repositorio declara demasiados filtros de git: no se ejecuta")
    extra = []
    for f in filtros:
        extra += ["-c", f"filter.{f}.clean=", "-c", f"filter.{f}.smudge=", "-c", f"filter.{f}.process=", "-c", f"filter.{f}.required=false"]
    tail = list(args[i + 1:])
    if sub in ("diff", "show", "log") and "--no-textconv" not in tail:
        tail.insert(0, "--no-textconv")
    return [*extra, *args[:i + 1], *tail] if sub else [*extra, *args]


def run(cwd: Path, args: list[str], timeout: float = TIMEOUT_S, *, env_extra: dict | None = None, input: bytes | None = None) -> str:
    """`env_extra` (NEW-46: índice temporal, autor) y `input` (stdin) son opcionales; sin ellos, igual que siempre."""
    if not available():
        raise GitError("git no está instalado" + (" (en macOS: ejecuta xcode-select --install)" if sys.platform == "darwin" else ""))
    _EMPTY_HOOKS.mkdir(exist_ok=True)
    args = _neutralize(cwd, list(args))                # SA2-01: los filtros/textconv del repositorio no se ejecutan
    cmd = ["git", "-c", f"core.hooksPath={_EMPTY_HOOKS}", "-c", "core.fsmonitor=false", "-c", "protocol.ext.allow=never", *args]
    try:
        env = {**_env(), **(env_extra or {})}
        if input is None:
            r = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
        else:
            r = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, timeout=timeout, input=input)
    except subprocess.TimeoutExpired as exc:
        raise GitError("git tardó demasiado") from exc
    except OSError as exc:
        raise GitError(f"no se pudo ejecutar git: {exc}") from exc
    out = r.stdout.decode("utf-8", "replace")
    if r.returncode != 0:
        msg = (r.stderr.decode("utf-8", "replace") or out).strip().splitlines()
        raise GitError((msg[-1] if msg else f"git terminó con código {r.returncode}")[:300])
    return out[:MAX_OUT]


def is_repo(root: Path) -> bool:
    try:
        return run(root, ["rev-parse", "--is-inside-work-tree"]).strip() == "true"
    except GitError:
        return False


def toplevel(root: Path) -> Path:
    return Path(run(root, ["rev-parse", "--show-toplevel"]).strip()).resolve()


def status(root: Path) -> dict:
    """Rama, archivos cambiados y diff de lo ya seguido (HEAD → disco)."""
    if not is_repo(root):
        return {"repo": False}
    try:
        branch = run(root, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
    except GitError:
        branch = ""                                    # repositorio sin commits
    porc = run(root, ["status", "--porcelain=v1", "-z", "--untracked-files=normal"]).split("\0")
    files = [{"status": e[:2].strip() or "?", "path": e[3:]} for e in porc if len(e) > 3]
    try:
        diff = run(root, ["diff", "HEAD", "--no-color", "--no-ext-diff"])
    except GitError:
        diff = ""
    return {"repo": True, "branch": branch, "files": files[:500], "diff": diff[:60_000], "truncated": len(diff) > 60_000}


def valid_name(name: str) -> bool:
    return bool(_NAME.match(name or "")) and ".." not in name and not name.endswith(".lock")


def list_worktrees(root: Path) -> list[dict]:
    out = run(root, ["worktree", "list", "--porcelain"])
    res, cur = [], {}
    for ln in out.splitlines() + [""]:
        if not ln.strip():
            if cur:
                res.append(cur)
            cur = {}
            continue
        k, _, v = ln.partition(" ")
        cur[k] = v
    return [{"path": w.get("worktree", ""), "branch": w.get("branch", "").replace("refs/heads/", ""), "head": w.get("HEAD", "")[:10],
             "detached": "detached" in w, "locked": "locked" in w} for w in res]


def create_worktree(root: Path, name: str, base: str | None = None) -> Path:
    if not valid_name(name):
        raise GitError("nombre no válido: usa letras, números, punto, guion o guion bajo (máx. 41)")
    top = toplevel(root)
    dest = top.parent / f"{top.name}-wt-{name}"
    if dest.exists():
        raise GitError("ya existe una carpeta con ese nombre junto al repositorio")
    if base is not None and (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,80}", base) or ".." in base):
        raise GitError("rama base no válida")
    run(top, ["check-ref-format", "--branch", BRANCH_PREFIX + name])
    args = ["worktree", "add", "-b", BRANCH_PREFIX + name, str(dest)] + ([base] if base else [])
    run(top, args, timeout=60)
    return dest.resolve()


def remove_worktree(main_root: Path, path: Path, force: bool = False) -> None:
    ws = [Path(w["path"]).resolve() for w in list_worktrees(main_root)]
    if path.resolve() not in ws[1:]:                    # el primero es el árbol principal: nunca se quita
        raise GitError("no es un worktree de este repositorio")
    run(main_root, ["worktree", "remove", *(["--force"] if force else []), str(path)], timeout=60)
