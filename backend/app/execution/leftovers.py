"""execution/leftovers.py — lo que un comando deja en la carpeta y otro programa ejecutará después, fuera del aislamiento (24-dic).

El aislamiento impide que el comando salga de la carpeta, pero dentro puede escribir `.git/hooks`, `.vscode` o `.venv/bin/python`: el git, el
IDE o el Python de la PERSONA lo ejecutan más tarde con todos sus permisos. Aquí se hace una foto de esos sitios antes y después del comando,
se comparan y se puede deshacer (lo que se quita va a la papelera de la carpeta) o rehacer. Quién decide: harness/command_review.py.

Se mira: ganchos y configuración de git que ejecuta programas (también submódulos, repositorios anidados y carpetas que git tomaría por un
repositorio), carpetas de IDE y de otros asistentes, `.envrc`, `.mcp.json`…, los programas y `.pth` de los entornos de Python y
`node_modules/.bin`. No se mira: el código normal del proyecto, el interior de cada paquete instalado ni nada de fuera de la carpeta.
Solo se leen metadatos y archivos pequeños; nunca se siguen enlaces ni se ejecuta nada del proyecto.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess  # nosec B404 — solo `git config` con argv fijo
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from app.security.exec_config import AUTO_DIRS, AUTO_NAMES, VENV_DIRS, norm_name

MAX_ENTRIES = 60_000                    # elementos mirados por foto; en anchura, así lo de arriba siempre entra
MAX_FILE = 256 * 1024                   # contenido que se guarda para poder comparar y recuperar
MAX_TOTAL = 16 * 1024 * 1024
TRASH = ".andromeda_trash"              # la misma papelera que Workspace.delete
_SKIP = frozenset({"__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", ".nox", ".yarn", ".direnv"})
_OWN_DIRS = frozenset({"agents", "rules"})                      # de `.andromeda`: además de sus archivos sueltos (settings.json, launch.json…)
_IDE_NOISE = frozenset({"workspace.xml"})                       # el IDE la reescribe sin parar mientras está abierto

_PY_TOOLS = frozenset({"pip", "venv", "virtualenv", "ensurepip", "pipenv", "pipx", "uv", "poetry", "pdm", "hatch"})
_INSTALLERS: dict[str, frozenset | None] = {
    "pip": None, "pip3": None, "virtualenv": None, "conda": None, "mamba": None,
    "pipenv": frozenset({"install", "sync", "update", "uninstall", "lock"}), "pdm": frozenset({"install", "sync", "add", "update", "remove", "venv"}),
    "poetry": frozenset({"install", "add", "update", "remove", "sync"}), "uv": frozenset({"pip", "venv", "sync", "add", "remove"}),
    **{x: frozenset({"install", "i", "ci", "add", "update", "up", "upgrade", "uninstall", "remove", "rm", "dedupe", "rebuild", "link", "prune"})
       for x in ("npm", "pnpm", "yarn", "bun")}}
_GIT_TREE = frozenset({"checkout", "switch", "pull", "merge", "rebase", "reset", "restore", "stash", "clone", "worktree", "submodule", "cherry-pick",
                       "revert", "am", "apply"})

# Además de lo que ya conoce workspace/git.py: claves de configuración con las que git ejecuta algo o lee configuración de otro sitio.
_MORE_KEYS = re.compile(r"^(?:core\.(?:hookspath|askpass|gitproxy|alternaterefscommand)|include\.path|includeif\..+\.path|hook\..+|init\.templatedir|"
                        r"remote\..+\.(?:vcs|uploadpack|receivepack)|(?:difftool|mergetool|browser|man|guitool)\..+\.(?:cmd|path)|"
                        r"interactive\.difffilter|trailer\..+\.(?:cmd|command)|tar\..+\.command|protocol\.(?:ext\.)?allow|sendemail\..+cmd)$", re.I)
_BANG_KEYS = re.compile(r"^(?:alias\..+|submodule\..+\.update)$", re.I)


@dataclass(frozen=True)
class Entry:
    cls: str                            # git | gitconfig | gitlink | auto | env
    sig: tuple                          # metadatos: solo decide cuando no se guardó el contenido
    executable: bool = False
    data: bytes | None = None
    link: str | None = None


@dataclass
class Snapshot:
    entries: dict[str, Entry] = field(default_factory=dict)
    hook_dirs: set[str] = field(default_factory=set)
    partial: bool = False
    held: int = 0


@dataclass
class Change:
    path: str
    kind: str                           # created | modified | deleted (solo si su carpeta se cambió por un enlace)
    cls: str
    before: Entry | None
    after: Entry | None
    detail: str = ""


@dataclass
class Undone:
    changes: list[Change]
    trashed: dict[str, Path] = field(default_factory=dict)
    fallos: list[str] = field(default_factory=list)


def _is_link(e) -> bool:
    return e.is_symlink() or bool(getattr(e, "is_junction", lambda: False)())


def _scan(path: str) -> list:
    try:
        with os.scandir(path) as it:
            return list(it)
    except OSError:
        return []


def _entry(snap: Snapshot, path: str, cls: str) -> Entry | None:
    try:
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode) or not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
            return Entry(cls, (st.st_mode,), link=os.readlink(path) if stat.S_ISLNK(st.st_mode) else "")
        if stat.S_ISDIR(st.st_mode):                             # unión de NTFS
            return Entry(cls, (st.st_mode,), link=os.path.realpath(path))
        data = None
        if st.st_size <= MAX_FILE and snap.held + st.st_size <= MAX_TOTAL:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
            with os.fdopen(fd, "rb") as f:
                data = f.read(MAX_FILE + 1)
            snap.held += len(data)
        return Entry(cls, (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino), bool(st.st_mode & 0o111) and os.name != "nt", data)
    except OSError:
        return None


def snapshot(root) -> Snapshot:
    """Foto de los sitios con disparadores bajo `root`."""
    base = str(Path(root).resolve())
    snap = Snapshot()
    count = 0

    def rel(p: str) -> str:
        return os.path.relpath(p, base).replace("\\", "/")

    def add(path: str, cls: str) -> None:
        if (e := _entry(snap, path, cls)) is not None:
            snap.entries[rel(path)] = e

    def git_dir(d: str, worktree: str | None) -> None:
        for e in _scan(d):
            n = norm_name(e.name)
            if n in ("config", "config.worktree"):
                add(e.path, "gitconfig")
                if worktree and (hp := _hooks_path(snap.entries.get(rel(e.path)))):
                    full = os.path.normpath(os.path.join(worktree, hp))
                    if full.startswith(base + os.sep):
                        snap.hook_dirs.add(rel(full))
            elif n == "commondir":
                add(e.path, "git")
            elif n == "hooks":
                if _is_link(e):
                    add(e.path, "git")
                else:
                    for h in _scan(e.path):
                        if not h.name.endswith(".sample") and (_is_link(h) or h.is_file(follow_symlinks=False)):
                            add(h.path, "git")
            elif n in ("modules", "worktrees") and e.is_dir(follow_symlinks=False):
                nested(e.path, n, 0)

    def nested(d: str, which: str, depth: int) -> None:
        for e in _scan(d):
            if not e.is_dir(follow_symlinks=False) or _is_link(e):
                continue
            if which == "worktrees":
                if os.path.lexists(p := os.path.join(e.path, "config.worktree")):
                    add(p, "gitconfig")
            elif os.path.lexists(os.path.join(e.path, "HEAD")):
                git_dir(e.path, None)
            elif depth < 6:                                      # el nombre de un submódulo puede llevar carpetas
                nested(e.path, which, depth + 1)

    def python_env(d: str) -> None:
        for e in _scan(d):
            n = norm_name(e.name)
            if n == "pyvenv.cfg" or (_is_link(e) and n in ("bin", "scripts", "lib", "lib64") and not (n == "lib64" and _readlink(e.path) == "lib")):
                add(e.path, "env")
            elif n in ("bin", "scripts") and e.is_dir(follow_symlinks=False):
                for b in _scan(e.path):
                    if _is_link(b) or b.is_file(follow_symlinks=False):
                        add(b.path, "env")
            elif n == "lib" and e.is_dir(follow_symlinks=False):
                for sp in [os.path.join(e.path, "site-packages"), *(os.path.join(x.path, "site-packages") for x in _scan(e.path))]:
                    for f in _scan(sp) if os.path.isdir(sp) else ():
                        m = norm_name(f.name)
                        if m.endswith(".pth") or m in ("sitecustomize.py", "usercustomize.py"):
                            add(f.path, "env")

    queue: deque[tuple[str, bool]] = deque([(base, False)])
    while queue:
        d, auto = queue.popleft()
        items = _scan(d)
        names = {norm_name(e.name) for e in items}
        if d != base and {"head", "objects", "refs"} <= names:   # git trata como repositorio cualquier carpeta con esta forma
            git_dir(d, None)
            continue
        if d != base and "pyvenv.cfg" in names:
            python_env(d)
            continue
        for e in items:
            count += 1
            if count > MAX_ENTRIES:
                snap.partial = True
                break
            n = norm_name(e.name)
            link = _is_link(e)
            is_dir = not link and e.is_dir(follow_symlinks=False)
            if n == ".git":
                if is_dir:
                    git_dir(e.path, d)
                else:
                    add(e.path, "gitlink")
            elif is_dir:
                if n in _SKIP or n.startswith(".andromeda_"):
                    continue
                if n == "node_modules":
                    b = os.path.join(e.path, ".bin")
                    if os.path.islink(b):
                        add(b, "env")
                    else:
                        for x in _scan(b):
                            add(x.path, "env")
                elif n in VENV_DIRS:
                    python_env(e.path)
                else:
                    if norm_name(os.path.basename(d)) == ".andromeda" and n not in _OWN_DIRS:
                        continue                                 # ahí la app guarda sus propios borradores mientras corre el comando
                    queue.append((e.path, auto or n in AUTO_DIRS or n == ".andromeda"))
            elif n in _IDE_NOISE:
                continue
            elif auto or n in AUTO_NAMES or n.endswith(".code-workspace") or (link and (n in AUTO_DIRS or n in (".andromeda", ".github"))):
                add(e.path, "auto")
            elif n == ".pnp.cjs" or (link and (n in VENV_DIRS or n == "node_modules")):
                add(e.path, "env")
        if snap.partial:
            break
    for h in snap.hook_dirs:                                     # core.hooksPath: esos archivos también son ganchos
        full = os.path.join(base, h)
        if not _through_link(base, h) and os.path.isdir(full):
            for e in _scan(full):
                if (_is_link(e) or e.is_file(follow_symlinks=False)) and rel(e.path) not in snap.entries:
                    add(e.path, "git")
    return snap


def _readlink(p: str) -> str:
    try:
        return os.readlink(p)
    except OSError:
        return ""


def _through_link(base: str, rel: str) -> bool:
    """¿Se llega a `rel` pasando por un enlace? (la propia `rel` cuenta)."""
    cur = base
    for part in rel.split("/"):
        cur = os.path.join(cur, part)
        if os.path.islink(cur) or bool(getattr(os.path, "isjunction", lambda _p: False)(cur)):
            return True
    return False


# ── configuración de git ────────────────────────────────────────────────────
def _config(args: list[str], data: bytes | None = None) -> bytes | None:
    from app.workspace import git
    if not git.available():
        return None
    try:
        r = subprocess.run(["git", "config", *args], input=data, env=git._env(), capture_output=True, timeout=10,  # noqa: SLF001  # nosec B603 B607
                           **({"stdin": subprocess.DEVNULL} if data is None else {}))
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def _pairs(e: Entry | None) -> list[tuple[str, str]] | None:
    """(clave, valor) de un archivo de configuración; None si no se puede saber."""
    if e is None:
        return []
    if e.data is None or e.link is not None:
        return None
    if not e.data.strip():
        return []
    raw = _config(["--file", "-", "--no-includes", "-z", "--list"], e.data)
    return None if raw is None else [(k, v) for k, _, v in (x.partition("\n") for x in raw.decode("utf-8", "replace").split("\0") if x)]


def _hooks_path(e: Entry | None) -> str:
    if e is None or e.data is None or b"hookspath" not in e.data.lower():
        return ""
    return next((v for k, v in reversed(_pairs(e) or []) if k.lower() == "core.hookspath"), "")


def _runs(key: str, value: str) -> bool:
    from app.workspace import git
    if _BANG_KEYS.match(key):
        return value.lstrip().startswith("!")
    if key.lower() == "core.fsmonitor" and value.strip().lower() in git._BOOL:  # noqa: SLF001
        return False
    return bool(git._EXEC_KEY.match(key) or _MORE_KEYS.match(key))              # noqa: SLF001


def _new_keys(before: Entry | None, after: Entry) -> list[tuple[str, str]] | None:
    """Claves que ejecutan algo y antes no estaban así. None: no se puede leer (se trata como un cambio que hay que enseñar)."""
    now = _pairs(after)
    if now is None:
        return None
    old = set(_pairs(before) or [])
    return [(k, v) for k, v in now if _runs(k, v) and (k, v) not in old]


# ── comparar ────────────────────────────────────────────────────────────────
def _bin(x: str) -> str:
    return re.sub(r"\.(?:exe|cmd|bat)$", "", os.path.basename(x.replace("\\", "/")).lower())


def _verb(rest: list[str]) -> str:
    """Primera palabra que no es una opción (`git -C x pull` → se salta el valor de -C y -c)."""
    i = 0
    while i < len(rest) and rest[i].startswith("-"):
        i += 2 if rest[i] in ("-C", "-c", "--prefix", "--cwd", "--directory") else 1
    return rest[i].lower() if i < len(rest) else ""


def expected(argv: list[str]) -> frozenset[str]:
    """Clases de cambio que son justo lo que hace ese comando (instalar llena el entorno; cambiar de rama trae la carpeta del IDE)."""
    if not argv:
        return frozenset()
    exe, rest = _bin(argv[0]), list(argv[1:])
    if re.fullmatch(r"python[\d.]*|py", exe):
        if len(rest) < 2 or rest[0] != "-m" or rest[1] not in _PY_TOOLS:
            return frozenset()
        exe, rest = rest[1], rest[2:]
        if exe in ("venv", "ensurepip"):
            return frozenset({"env"})
    if re.fullmatch(r"pip[\d.]*", exe):
        exe = "pip"
    if exe == "git":
        return frozenset({"auto", "gitlink"}) if _verb(rest) in _GIT_TREE else frozenset()
    if exe in _INSTALLERS:
        verbs = _INSTALLERS[exe]
        v = _verb(rest)
        if verbs is None or v in verbs or (exe == "yarn" and not v):
            return frozenset({"env"})
    return frozenset()


def _same(a: Entry, b: Entry) -> bool:
    if a.link is not None or b.link is not None:
        return a.link == b.link
    if a.data is not None and b.data is not None:
        return a.data == b.data and (a.executable or not b.executable)
    return a.sig == b.sig


def changes(before: Snapshot, after: Snapshot, *argvs: list[str]) -> list[Change]:
    """Disparadores nuevos o cambiados. `argvs`: los comandos que pudieron hacerlo (varios si hay alguno en segundo plano)."""
    ok = frozenset().union(*(expected(a) for a in argvs)) if argvs else frozenset()
    out: list[Change] = []
    for path, now in sorted(after.entries.items(), key=lambda x: (x[0].count("/"), x[0])):
        old = before.entries.get(path)
        if now.cls in ok or (old is not None and _same(old, now)):
            continue
        parent = path.rpartition("/")[0]
        if old is None and parent in after.hook_dirs and parent not in before.hook_dirs:
            continue                                             # estaba ahí; lo nuevo es la clave que la señala, y esa ya sale
        detail = ""
        if now.cls == "gitconfig":
            keys = _new_keys(old, now)
            if keys == []:
                continue
            detail = "\n".join(f"{k} = {v}" for k, v in keys) if keys else "(no se puede leer)"
        out.append(Change(path, "modified" if old else "created", now.cls, old, now, detail))
    links = [c.path + "/" for c in out if c.after is not None and c.after.link is not None]
    out += [Change(p, "deleted", e.cls, e, None) for p, e in sorted(before.entries.items())
            if p not in after.entries and any(p.startswith(x) for x in links)]
    return out


def digest(c: Change) -> str:
    e = c.after
    raw = b"-" if e is None else (e.data if e.data is not None else repr((e.link, e.sig)).encode())
    return hashlib.sha256(raw + (b"x" if e and e.executable else b"")).hexdigest()[:16]


def describe(chs: list[Change], limit: int = 20, lines: int = 30) -> str:
    """Lo que ve la persona: qué archivo y qué dice."""
    verb = {"created": "Nuevo", "modified": "Cambiado", "deleted": "Sustituido"}
    out: list[str] = []
    for c in chs[:limit]:
        out.append(f"{verb[c.kind]}: {c.path}")
        if c.after is None:
            continue
        if c.detail:
            body = c.detail
        elif c.after.link is not None:
            body = f"enlace a {c.after.link}"
        elif c.after.data is None or b"\0" in c.after.data:
            body = "(programa o archivo grande)"
        else:
            body = c.after.data.decode("utf-8", "replace")
        rows = body.splitlines()
        out += [f"    {x[:300]}" for x in rows[:lines]] + ([f"    … {len(rows) - lines} líneas más"] if len(rows) > lines else [])
    return "\n".join(out + ([f"… y {len(chs) - limit} más"] if len(chs) > limit else []))


# ── deshacer y rehacer ──────────────────────────────────────────────────────
def _trash_name(root: Path, rel: str) -> Path:
    trash = root / TRASH
    if trash.is_symlink() or (trash.exists() and not trash.is_dir()):
        trash.unlink()                                           # el comando la cambió por otra cosa: nada nuestro sale de la carpeta
    trash.mkdir(exist_ok=True)
    stamp = int(time.time() * 1000)
    safe = rel.replace("%", "%25").replace("~", "%7E").replace("/", "~")
    while os.path.lexists(target := trash / f"{stamp}.v2__{safe}"):
        stamp += 1
    return target


def _put(full: Path, e: Entry) -> None:
    full.parent.mkdir(parents=True, exist_ok=True)
    if e.link is not None:
        os.symlink(e.link, full)
        return
    fd = os.open(full, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0), 0o755 if e.executable else 0o644)
    with os.fdopen(fd, "wb") as f:
        f.write(e.data or b"")


def undo(root, chs: list[Change]) -> Undone:
    """Deja cada sitio como estaba. Lo que se quita va a la papelera. `fallos`: rutas que no se pudieron dejar como estaban."""
    base = Path(root).resolve()
    done = Undone(list(chs))
    for c in chs:                                                # de arriba abajo: un enlace se quita antes de tocar lo de dentro
        full = base / c.path
        parent = c.path.rpartition("/")[0]
        try:
            if parent and _through_link(str(base), parent):
                raise OSError("la ruta pasa por un enlace")
            if c.after is not None and os.path.lexists(full):
                target = _trash_name(base, c.path)
                os.rename(full, target)
                done.trashed[c.path] = target
                if c.cls == "gitconfig" and c.before is None and c.after.link is None:
                    _disarm(full, c, target)                     # repositorio nuevo: se quitan las claves, no su configuración entera
                    continue
            if c.before is not None:
                if c.before.data is None and c.before.link is None:
                    raise OSError("no se guardó la versión anterior")
                _put(full, c.before)
        except (OSError, ValueError, RuntimeError):
            done.fallos.append(c.path)
    return done


def _disarm(full: Path, c: Change, source: Path) -> None:
    keys = _new_keys(None, c.after)
    if keys is None or c.after.data is None:
        return                                                   # ilegible: se queda en la papelera
    _put(full, c.after)
    for k in {k for k, _ in keys}:
        _config(["--file", str(full), "--unset-all", k])
    left = _entry(Snapshot(), str(full), "gitconfig")
    if left is None or _new_keys(None, left) != []:
        full.unlink(missing_ok=True)


def redo(root, done: Undone) -> list[str]:
    """La persona lo quiere: vuelve a poner lo que se quitó. Devuelve lo que no se pudo."""
    base = Path(root).resolve()
    fallos = []
    for c in reversed(done.changes):
        full = base / c.path
        parent = c.path.rpartition("/")[0]
        try:
            if parent and _through_link(str(base), parent):
                raise OSError("la ruta pasa por un enlace")
            if c.kind == "deleted":
                full.unlink(missing_ok=True)
                d = full.parent
                while d != base and not any(d.iterdir()):
                    d.rmdir()
                    d = d.parent
                continue
            if (src := done.trashed.get(c.path)) is None:
                continue
            if os.path.lexists(full):
                full.unlink()
            full.parent.mkdir(parents=True, exist_ok=True)
            os.rename(src, full)
        except OSError:
            fallos.append(c.path)
    return fallos


def undone_note(chs: list[Change], fallos: list[str]) -> str:
    names = ", ".join(c.path for c in chs[:12]) + (f" y {len(chs) - 12} más" if len(chs) > 12 else "")
    txt = f"[Andromeda ha deshecho lo que el comando dejó en {names}: otro programa lo ejecutaría después sin permiso. No lo repitas por otra vía.]"
    return txt + (f"\n[No se ha podido dejar como estaba: {', '.join(fallos[:12])}. Díselo al usuario.]" if fallos else "")


async def guarded_argv(argv: list[str], cwd, timeout: float = 60, **kw):
    """`run_argv` para lo que se ejecuta sin preguntar (comprobaciones automáticas): lo que deje se deshace siempre."""
    import asyncio

    from app.execution.commands import run_argv
    before = await asyncio.to_thread(snapshot, cwd)

    async def review() -> str:
        chs = changes(before, await asyncio.to_thread(snapshot, cwd), list(argv))
        return undone_note(chs, (await asyncio.to_thread(undo, cwd, chs)).fallos) if chs else ""
    try:
        code, out, timed_out = await run_argv(argv, cwd, timeout, **kw)
    except BaseException:
        await review()
        raise
    note = await review()
    return code, f"{out}\n{note}" if note else out, timed_out
