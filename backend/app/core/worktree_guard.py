"""core/worktree_guard.py — CC-32: aislamiento de worktree reforzado.

En una sesión que trabaja en un worktree enlazado de git (`<repo>-wt-<nombre>`), nada puede ESCRIBIR ni redirigir git hacia el checkout
PRINCIPAL: ni una edición a una ruta del árbol principal, ni `git -C <principal>`, ni `--git-dir/--work-tree`, ni `GIT_DIR/GIT_WORK_TREE`,
ni `cd`/`pushd` hacia él seguido de otra orden. Las órdenes que no se pueden verificar (`$VAR`, `$(…)`, comillas rotas) se RECHAZAN, y se
mira dentro de `sh -c "…"`. El rechazo dice cómo reescribir la orden.

Límites honestos (como Claude Code, [W36]): NO se vigilan `cp`/`mv`/`tee` ni redirecciones (`>`) hacia el principal, ni un programa que cambie
de directorio por su cuenta; para eso está el aislamiento del sistema (sandbox) y la confirmación por comando. Solo restringe: nunca concede.
Se detecta el worktree leyendo `.git` (archivo `gitdir: …/worktrees/<n>`), sin ejecutar git.
"""
from __future__ import annotations

import os
import shlex
from dataclasses import dataclass
from pathlib import Path

_GIT_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY")
_OPS = {"&&", "||", ";", "|", "&", ";;", "(", ")"}
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}
_MAX_DEPTH = 2
_PATH_KEYS = ("path", "src", "dst")


def _real(p: Path | str) -> Path:
    try:
        return Path(os.path.realpath(os.path.expanduser(str(p))))
    except (OSError, ValueError):
        return Path(os.path.abspath(os.path.expanduser(str(p))))


def _inside(p: Path, root: Path) -> bool:
    return p == root or root in p.parents


def main_root_of(session_root: Path | str) -> Path | None:
    """Raíz del checkout principal si `session_root` es un worktree ENLAZADO de git; None si no (repo normal, sin git o copia)."""
    root = _real(session_root)
    g = root / ".git"
    try:
        if not g.is_file():
            return None
        txt = g.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    if not txt.startswith("gitdir:"):
        return None
    gd = Path(txt.split(":", 1)[1].strip())
    gd = _real(gd if gd.is_absolute() else root / gd)
    common = gd
    try:
        cd = (gd / "commondir")
        if cd.is_file():
            c = Path(cd.read_text(encoding="utf-8").strip())
            common = _real(c if c.is_absolute() else gd / c)
        elif gd.parent.name == "worktrees":
            common = gd.parent.parent
    except OSError:
        return None
    if common.name != ".git":                       # repositorio «bare» u otra disposición: sin árbol principal que proteger
        return None
    main = common.parent
    return main if main != root else None


@dataclass(frozen=True)
class WorktreeGuard:
    session: Path
    main: Path

    def _outside_session_in_main(self, p: Path) -> bool:
        return _inside(p, self.main) and not _inside(p, self.session)

    def _hint(self) -> str:
        return (f"Estás en una sesión aislada ({self.session.name}). Trabaja con rutas RELATIVAS a esa carpeta y sin redirigir git "
                f"(por ejemplo `git status`, sin `-C`, `--git-dir` ni `cd` al principal).")

    # ── ediciones ──────────────────────────────────────────────────────────
    def check_path(self, raw: str, cwd: Path | None = None) -> str | None:
        base = _real(cwd or self.session)
        p = Path(os.path.expanduser(str(raw)))
        target = _real(p if p.is_absolute() else base / p)
        if self._outside_session_in_main(target):
            return f"la ruta «{raw}» cae en el checkout principal ({self.main}), fuera de esta sesión aislada. " + self._hint()
        return None

    def check_edit(self, args: dict, keys: tuple = _PATH_KEYS) -> str | None:
        for k in keys:
            v = (args or {}).get(k)
            if isinstance(v, str) and v:
                if (m := self.check_path(v)):
                    return m
        return None

    # ── órdenes ────────────────────────────────────────────────────────────
    def check_command(self, command: str, cwd: Path | None = None, _depth: int = 0) -> str | None:
        if not isinstance(command, str) or not command.strip():
            return None
        try:
            lx = shlex.shlex(command, posix=True, punctuation_chars=";&|()")
            lx.whitespace_split = True
            toks = list(lx)
        except ValueError:
            return "no se puede verificar la orden (comillas sin cerrar) dentro de una sesión aislada: reescríbela más simple. " + self._hint()
        cur = _real(cwd or self.session)
        seg: list[str] = []
        for t in [*toks, ";"]:
            if t in _OPS:
                if seg:
                    r, cur = self._segment(seg, cur, _depth)
                    if r:
                        return r
                seg = []
            else:
                seg.append(t)
        return None

    def _unverifiable(self, v: str) -> bool:
        return "$" in v or "`" in v

    def _resolve(self, v: str, cur: Path) -> Path:
        p = Path(os.path.expanduser(v))
        return _real(p if p.is_absolute() else cur / p)

    def _segment(self, seg: list[str], cur: Path, depth: int) -> tuple[str | None, Path]:
        # asignaciones de entorno delante (`GIT_DIR=/x git status`) y `env VAR=…`
        i = 0
        while i < len(seg) and ("=" in seg[i] and not seg[i].startswith("-") and seg[i].split("=", 1)[0].isidentifier()):
            if (m := self._env(seg[i], cur)):
                return m, cur
            i += 1
        seg = seg[i:]
        if not seg:
            return None, cur
        prog = os.path.basename(seg[0])
        if prog == "env":
            for a in seg[1:]:
                if "=" in a and a.split("=", 1)[0].isidentifier():
                    if (m := self._env(a, cur)):
                        return m, cur
                elif not a.startswith("-"):
                    return self._segment(seg[seg.index(a):], cur, depth)
            return None, cur
        if prog == "export":
            for a in seg[1:]:
                if "=" in a and (m := self._env(a, cur)):
                    return m, cur
            return None, cur
        if prog in ("cd", "pushd", "chdir"):
            args = [a for a in seg[1:] if not a.startswith("-")]
            if not args:
                return None, self.session
            if self._unverifiable(args[0]):
                return f"no se puede verificar el destino de `{prog} {args[0]}` en una sesión aislada. " + self._hint(), cur
            dest = self._resolve(args[0], cur)
            if self._outside_session_in_main(dest):
                return f"`{prog} {args[0]}` entra en el checkout principal ({self.main}). " + self._hint(), cur
            return None, dest
        if prog in _SHELLS and "-c" in seg[1:]:
            j = seg.index("-c")
            if j + 1 < len(seg):
                if depth >= _MAX_DEPTH:
                    return "orden anidada demasiado profunda para verificarla en una sesión aislada. " + self._hint(), cur
                return self.check_command(seg[j + 1], cur, depth + 1), cur
            return None, cur
        if prog == "git" or prog.startswith("git."):
            return self._git(seg[1:], cur), cur
        return None, cur

    def _env(self, assign: str, cur: Path) -> str | None:
        k, _, v = assign.partition("=")
        if k in _GIT_ENV and v:
            if self._unverifiable(v):
                return f"no se puede verificar {k} en una sesión aislada. " + self._hint()
            if self._outside_session_in_main(self._resolve(v, cur)):
                return f"{k} apunta al checkout principal ({self.main}). " + self._hint()
        return None

    def _git(self, args: list[str], cur: Path) -> str | None:
        i, here = 0, cur
        while i < len(args):
            a = args[i]
            if a == "-C" and i + 1 < len(args):
                v = args[i + 1]
                if self._unverifiable(v):
                    return f"no se puede verificar `git -C {v}` en una sesión aislada. " + self._hint()
                here = self._resolve(v, here)
                if self._outside_session_in_main(here):
                    return f"`git -C {v}` redirige git al checkout principal ({self.main}). " + self._hint()
                i += 2
                continue
            for flag in ("--git-dir", "--work-tree"):
                v = None
                if a == flag and i + 1 < len(args):
                    v, i = args[i + 1], i + 1
                elif a.startswith(flag + "="):
                    v = a.split("=", 1)[1]
                if v is not None:
                    if self._unverifiable(v):
                        return f"no se puede verificar `{flag} {v}` en una sesión aislada. " + self._hint()
                    if self._outside_session_in_main(self._resolve(v, here)):
                        return f"`{flag}` apunta al checkout principal ({self.main}). " + self._hint()
            if a == "-c" and i + 1 < len(args):
                i += 2
                continue
            if not a.startswith("-"):
                break                                   # subcomando: lo que sigue ya no son opciones globales
            i += 1
        return None


def for_workspace(root: Path | str) -> WorktreeGuard | None:
    """Guardia de la sesión si `root` es un worktree enlazado (con su checkout principal); None en cualquier otro caso.
    Sin caché: es leer un archivo pequeño y así un worktree recién creado/retirado se refleja al instante."""
    main = main_root_of(root)
    return WorktreeGuard(_real(root), main) if main is not None else None


def check_call(root: Path | str, name: str, args: dict, *, effects: bool) -> str | None:
    """Punto único para el motor de permisos: motivo de rechazo o None. Solo mira llamadas con efectos y órdenes."""
    g = for_workspace(root)
    if g is None or not isinstance(args, dict):
        return None
    if name in ("run_command", "cli", "run_analysis", "sandbox_run"):
        cmd = args.get("command")
        return g.check_command(cmd, Path(root)) if isinstance(cmd, str) else None
    if effects:
        return g.check_edit(args, ("dst",) if name == "copy" else _PATH_KEYS)      # copiar DESDE el principal es leer: permitido
    return None
