"""skills/learning_git.py — NEW-27: aprendizaje versionado en git, con curación. Solo local: aquí no existe «push».

Un repositorio git por ámbito (`user` o `project-<id>`) en `<datos>/learning/<ámbito>/repo`, rama `main` = lo APROBADO.
  · Cada ejecución propone en SU rama `run/<id>` y en su propio worktree (`<datos>/learning/<ámbito>/runs/<id>`), que arranca
    SIEMPRE desde `main`: dos ejecuciones simultáneas no se pisan.
  · La curación fusiona una rama a `main` tras revisarla (`--no-ff`: un commit de fusión por aprendizaje, fácil de revertir). Si hay
    conflicto se aborta la fusión y `main` queda como estaba. Rechazar renombra la rama a `rejected/<id>`: `main` no se toca y
    nada se borra.
  · Revertir crea un commit inverso en `main` (no reescribe historia): lo que arranque después parte del estado anterior.
  · Importar un repositorio ajeno = clonarlo desde una carpeta LOCAL sin plantillas ni hooks, sin submódulos y sin remoto (no hay
    adónde empujar). Todas las órdenes van por `app.code.git.run`, que desactiva hooks y fsmonitor: nada del repositorio se ejecuta.
"""
from __future__ import annotations

import re
import tempfile
import threading
from pathlib import Path

from app.workspace import git

MAIN = "main"
RUN_PREFIX = "run/"
REJECTED_PREFIX = "rejected/"
_SCOPE = re.compile(r"^(user|project-[A-Za-z0-9][A-Za-z0-9_-]{0,40})$")
_IDENT = ["-c", "user.name=Andromeda", "-c", "user.email=andromeda@localhost", "-c", "commit.gpgsign=false",
          "-c", "core.autocrlf=false"]
MAX_FILE_BYTES = 512 * 1024
MAX_FILES = 200
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()
_EMPTY_TEMPLATE = Path(tempfile.gettempdir()) / "andromeda-git-empty-template"


class LearningError(Exception):
    def __init__(self, code: str, status: int = 400, detail: str = ""):
        super().__init__(detail or code)
        self.code, self.status, self.detail = code, status, detail


def valid_scope(scope: str) -> bool:
    return bool(_SCOPE.match(scope or ""))


def _rel_ok(rel: str) -> bool:
    p = rel.replace("\\", "/")
    partes = p.split("/")
    return bool(p) and not p.startswith("/") and not re.match(r"^[A-Za-z]:", p) and ".." not in partes \
        and not any(x in (".git", "") for x in partes) and not p.startswith(".git")


class LearningRepo:
    def __init__(self, data_dir: Path | str, scope: str = "user"):
        if not valid_scope(scope):
            raise LearningError("learn_bad_scope")
        self.base = Path(data_dir) / "learning" / scope
        self.repo = self.base / "repo"
        self.runs_dir = self.base / "runs"
        with _LOCKS_GUARD:
            self._lock = _LOCKS.setdefault(str(self.base.resolve()), threading.Lock())

    # ── utilidades ───────────────────────────────────────────────────────────────
    def _git(self, args: list[str], cwd: Path | None = None, timeout: float = 30) -> str:
        try:
            return git.run(cwd or self.repo, [*_IDENT, *args], timeout=timeout)
        except git.GitError as exc:
            raise LearningError("learn_git", 409, str(exc)) from exc

    def exists(self) -> bool:
        return (self.repo / ".git").exists()

    def _need(self) -> None:
        if not git.available():
            raise LearningError("learn_no_git", 503)
        if not self.exists():
            raise LearningError("learn_no_repo", 404)

    @staticmethod
    def _branch(run_id: str) -> str:
        if not git.valid_name(run_id):
            raise LearningError("learn_bad_run")
        return RUN_PREFIX + run_id

    def _branches(self, prefix: str) -> list[str]:
        out = self._git(["for-each-ref", "--format=%(refname:short)", f"refs/heads/{prefix}"])
        return [b for b in out.splitlines() if b]

    # ── ciclo de vida ────────────────────────────────────────────────────────────
    def init(self) -> dict:
        if not git.available():
            raise LearningError("learn_no_git", 503)
        with self._lock:
            if not self.exists():
                self.repo.mkdir(parents=True, exist_ok=True)
                _EMPTY_TEMPLATE.mkdir(exist_ok=True)
                self._git(["init", "-q", f"--template={_EMPTY_TEMPLATE}", "-b", MAIN])
                (self.repo / "README.md").write_text("# Aprendizaje de Andromeda\n\nRama main = aprobado. Ramas run/* = propuestas.\n",
                                                     encoding="utf-8")
                self._git(["add", "README.md"])
                self._git(["commit", "-q", "-m", "Inicio del repositorio de aprendizaje"])
        return self.status()

    def start_run(self, run_id: str) -> Path:
        """Rama y worktree propios, desde lo APROBADO (main)."""
        self._need()
        br = self._branch(run_id)
        dest = self.runs_dir / run_id
        with self._lock:
            if dest.exists() or br in self._branches(RUN_PREFIX) or (REJECTED_PREFIX + run_id) in self._branches(REJECTED_PREFIX):
                raise LearningError("learn_run_exists", 409)
            self.runs_dir.mkdir(parents=True, exist_ok=True)
            self._git(["worktree", "add", "-q", "-b", br, str(dest), MAIN], timeout=60)
        return dest

    def propose(self, run_id: str, files: dict, message: str) -> str:
        """Escribe (o borra con None) archivos en la rama de la ejecución y hace un commit. Devuelve el sha."""
        self._need()
        self._branch(run_id)
        wt = self.runs_dir / run_id
        if not wt.exists():
            raise LearningError("learn_no_run", 404)
        if not isinstance(files, dict) or not files or len(files) > MAX_FILES:
            raise LearningError("learn_bad_files")
        for rel, content in files.items():
            if not isinstance(rel, str) or not _rel_ok(rel):
                raise LearningError("learn_bad_path", 400, str(rel)[:120])
            if content is not None and (not isinstance(content, str) or len(content.encode("utf-8")) > MAX_FILE_BYTES):
                raise LearningError("learn_bad_files", 400, rel)
        for rel, content in files.items():
            p = wt / rel
            if content is None:
                if p.exists():
                    self._git(["rm", "-q", "--", rel], cwd=wt)
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
            self._git(["add", "--", rel], cwd=wt)
        if not self._git(["status", "--porcelain"], cwd=wt).strip():
            raise LearningError("learn_no_changes", 409)
        self._git(["commit", "-q", "-m", (message or "Propuesta de aprendizaje")[:200]], cwd=wt)
        return self._git(["rev-parse", "HEAD"], cwd=wt).strip()

    def diff(self, run_id: str) -> str:
        self._need()
        return self._git(["diff", "--no-color", "--no-ext-diff", f"{MAIN}...{self._branch(run_id)}"])

    def approve(self, run_id: str) -> str:
        """Curación: fusiona la rama a main (commit de fusión). Conflicto → se aborta y main no cambia."""
        self._need()
        br = self._branch(run_id)
        with self._lock:
            if br not in self._branches(RUN_PREFIX):
                raise LearningError("learn_no_run", 404)
            if not self._git(["rev-list", f"{MAIN}..{br}"]).strip():
                raise LearningError("learn_no_changes", 409)
            try:
                git.run(self.repo, [*_IDENT, "merge", "--no-ff", "--no-edit", "-m", f"Aprobado: {run_id}", br], timeout=60)
            except git.GitError as exc:
                try:
                    git.run(self.repo, ["merge", "--abort"])
                except git.GitError:
                    pass
                raise LearningError("learn_conflict", 409, str(exc)) from exc
            self._drop_worktree(run_id)
            return self._git(["rev-parse", MAIN]).strip()

    def reject(self, run_id: str) -> None:
        self._need()
        br = self._branch(run_id)
        with self._lock:
            if br not in self._branches(RUN_PREFIX):
                raise LearningError("learn_no_run", 404)
            self._drop_worktree(run_id)
            self._git(["branch", "-m", br, REJECTED_PREFIX + run_id])

    def _drop_worktree(self, run_id: str) -> None:
        wt = self.runs_dir / run_id
        if wt.exists():
            self._git(["worktree", "remove", "--force", str(wt)], timeout=60)   # la rama conserva los commits

    def revert(self, commit: str) -> str:
        self._need()
        if not re.fullmatch(r"[0-9a-f]{7,40}", commit or ""):
            raise LearningError("learn_bad_commit")
        with self._lock:
            if self._git(["rev-parse", "--abbrev-ref", "HEAD"]).strip() != MAIN:
                raise LearningError("learn_git", 409, "main")
            try:
                self._git(["merge-base", "--is-ancestor", commit, MAIN])
            except LearningError:
                raise LearningError("learn_bad_commit", 404) from None
            padres = self._git(["rev-list", "--parents", "-n", "1", commit]).split()
            if len(padres) < 2:
                raise LearningError("learn_bad_commit", 409, "no se revierte el commit inicial")
            extra = ["-m", "1"] if len(padres) > 2 else []
            try:
                self._git(["revert", "--no-edit", *extra, commit], timeout=60)
            except LearningError:
                try:
                    git.run(self.repo, ["revert", "--abort"])
                except git.GitError:
                    pass
                raise
            return self._git(["rev-parse", MAIN]).strip()

    def read(self, rel: str, ref: str = MAIN) -> str | None:
        self._need()
        if not _rel_ok(rel) or not re.fullmatch(r"[A-Za-z0-9._/-]{1,80}", ref) or ".." in ref:
            raise LearningError("learn_bad_path")
        try:
            return git.run(self.repo, ["show", f"{ref}:{rel}"])
        except git.GitError:
            return None

    def log(self, n: int = 30) -> list[dict]:
        out = self._git(["log", f"-{max(1, min(n, 200))}", "--format=%H%x1f%P%x1f%s%x1f%ct", MAIN])
        res = []
        for ln in out.splitlines():
            h, p, s, ts = (ln.split("\x1f") + ["", "", "", "0"])[:4]
            res.append({"commit": h, "merge": len(p.split()) > 1, "subject": s, "ts": int(ts or 0)})
        return res

    def proposals(self) -> list[dict]:
        res = []
        for br in self._branches(RUN_PREFIX) + self._branches(REJECTED_PREFIX):
            rid = br.split("/", 1)[1]
            ahead = [x for x in self._git(["rev-list", f"{MAIN}..{br}"]).splitlines() if x]
            if br.startswith(REJECTED_PREFIX):
                estado = "rejected"
            else:
                estado = "open" if ahead else "merged"
            files = [f for f in self._git(["diff", "--name-only", f"{MAIN}...{br}"]).splitlines() if f] if ahead else []
            res.append({"run_id": rid, "branch": br, "status": estado, "commits": len(ahead), "files": files[:100]})
        return res

    def status(self) -> dict:
        if not self.exists():
            return {"exists": False, "git": git.available()}
        return {"exists": True, "git": True, "head": self._git(["rev-parse", MAIN]).strip(), "log": self.log(20),
                "proposals": self.proposals(), "remotes": [r for r in self._git(["remote"]).splitlines() if r]}

    def import_from(self, src: Path | str) -> dict:
        """Clona un repositorio de aprendizaje desde una carpeta local, sin hooks, plantillas, submódulos ni remoto."""
        if not git.available():
            raise LearningError("learn_no_git", 503)
        s = str(src or "")
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", s) or re.match(r"^[\w.-]+@", s) or re.match(r"^[\w.-]{2,}:", s):
            raise LearningError("learn_local_only")                 # nada de red: solo una carpeta de este equipo
        sp = Path(s).expanduser()
        if not sp.is_dir() or not (sp / ".git").exists():
            raise LearningError("learn_not_repo", 404)
        with self._lock:
            if self.exists():
                raise LearningError("learn_repo_exists", 409)
            self.base.mkdir(parents=True, exist_ok=True)
            _EMPTY_TEMPLATE.mkdir(exist_ok=True)
            try:
                git.run(self.base, ["-c", "core.autocrlf=false", "clone", "-q", "--no-hardlinks", f"--template={_EMPTY_TEMPLATE}", "--no-recurse-submodules",
                                    "--branch", MAIN, "--single-branch", "--", str(sp.resolve()), str(self.repo)], timeout=120)
            except git.GitError as exc:
                raise LearningError("learn_git", 409, str(exc)) from exc
            self._git(["remote", "remove", "origin"])
        return self.status()
