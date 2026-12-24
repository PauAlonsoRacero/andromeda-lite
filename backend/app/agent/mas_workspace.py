"""agent/mas_workspace.py — MAS-05: espacio de trabajo y recursos de una tarea del equipo.

Cada tarea escribe solo en SUS recursos (`owned`) y lee dentro de la raíz; toda ruta pasa por `core.workspace._resolve_inside`
(traversal, absolutas, symlinks que salen, rutas sensibles). Los comandos de shell se validan argumento a argumento con la misma
puerta y se envuelven con `agent.sandbox.wrap_argv`.
Límite honesto: la comprobación de argumentos es heurística (un script puede abrir rutas por su cuenta); el aislamiento real
lo da el sandbox del SO cuando existe. Un worktree NO es un sandbox.
"""
from __future__ import annotations

import re
from pathlib import Path

from app.core.workspace import WorkspaceError, _resolve_inside


class ResourceError(Exception):
    pass


_PATHISH = re.compile(r"(^[~/\\]|^[A-Za-z]:|\.\.|/)")


class TaskWorkspace:
    def __init__(self, root: str | Path, owned: list[str] | tuple = (), readable: list[str] | None = None, *, claims=None,
                 agent: str | None = None, run_id: str | None = None, project_id: str | None = None) -> None:
        self.root = Path(root).resolve()
        # NEW-33: registro compartido de reclamos (opcional). Solo RESTRINGE: escribir exige recurso propio Y reclamo concedido.
        self.claims, self.agent, self.run_id, self.project_id = claims, agent, run_id, project_id
        self.owned = [str(o).replace("\\", "/").strip("/") for o in owned]
        self.readable = None if readable is None else [str(o).replace("\\", "/").strip("/") for o in readable]

    def _inside(self, rel: str, allowed: list[str]) -> bool:
        p = Path(rel)
        try:
            r = p.resolve().relative_to(self.root).as_posix()
        except ValueError:
            return False
        return any(r == a or r.startswith(a + "/") for a in allowed)

    def resolve(self, rel: str, *, write: bool = False) -> Path:
        try:
            p = _resolve_inside(self.root, rel)                 # traversal / absolutas / symlinks fuera / rutas sensibles
        except WorkspaceError as exc:
            raise ResourceError(str(exc)) from exc
        if write and not self._inside(str(p), self.owned):
            raise ResourceError(f"«{rel}» no pertenece a los recursos de esta tarea (escritura denegada)")
        if not write and self.readable is not None and not self._inside(str(p), self.readable + self.owned):
            raise ResourceError(f"«{rel}» fuera de los recursos legibles de esta tarea")
        return p

    def write_text(self, rel: str, text: str) -> Path:
        p = self.resolve(rel, write=True)
        if self.claims is not None:
            from app.agent.mas_claims import ClaimError
            try:
                self.claims.claim(self.agent or "?", [p.relative_to(self.root).as_posix()], run_id=self.run_id or "run",
                                  project_id=self.project_id, purpose="write")
            except ClaimError as exc:
                raise ResourceError(f"«{rel}»: {exc}") from exc
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def read_text(self, rel: str) -> str:
        return self.resolve(rel).read_text(encoding="utf-8")

    def check_argv(self, argv: list[str]) -> list[str]:
        """Rechaza argumentos que apunten fuera de la raíz o que escriban fuera de lo propio (también `--opt=ruta`)."""
        if not argv:
            raise ResourceError("comando vacío")
        for tok in argv[1:]:
            if tok.startswith("-") and "=" not in tok:
                continue
            val = tok.split("=", 1)[1] if "=" in tok and not re.match(r"^[a-z][a-z0-9+.-]*://", tok) else tok     # --out=ruta, of=/dev/x
            if val.startswith("~"):
                raise ResourceError(f"«{val[:60]}» apunta al directorio personal: fuera de los recursos de la tarea")
            if val and _PATHISH.search(val) and not re.match(r"^[a-z][a-z0-9+.-]*://", val):
                self.resolve(val)                              # lanza ResourceError si sale de la raíz
        return argv

    def shell_argv(self, argv: list[str]) -> list[str]:
        from app.execution import sandbox
        return sandbox.wrap_argv(self.check_argv(list(argv)), self.root)
