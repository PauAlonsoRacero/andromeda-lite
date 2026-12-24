"""page_gate.py — comprobación de una página de la carpeta en un navegador sin ventana (execution/page_check.py), para el agente y para el orquestador.

`check_page` es de solo lectura: la página se abre aislada, sin red y sin poder escribir en la carpeta. Tras un cambio web el orquestador la
pasa sola y lo que falle vuelve al programador. Un proyecto que necesita compilarse (JSX, TypeScript…) solo se abre si su servidor está en marcha.
"""
from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from app.core.workspace import WorkspaceError, _resolve_inside
from app.execution import page_check as pc
from app.execution.tools import Tool, ToolError, ToolRegistry, _obj, _str

log = logging.getLogger("andromeda.page_check")
NAME = "check_page"
WEB = (".html", ".htm", ".css", ".js", ".mjs", ".jsx", ".tsx", ".ts", ".svelte", ".vue", ".svg")
MAX_FILE = 20 << 20
MAX_PAGES = 2
MAX_SHOTS = 120
SHOT_ID = re.compile(r"^[0-9a-f]{32}$")
_COMPILED = re.compile(r"""<script[^>]+src=["'][^"']+\.(?:jsx|tsx?|vue|svelte)["']""", re.I)


def shots_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "page_checks"


def _keep(data_dir: Path, shots: dict[str, bytes]) -> dict[str, str]:
    folder = shots_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    out = {}
    for view, data in shots.items():
        out[view] = uuid.uuid4().hex
        (folder / f"{out[view]}.jpg").write_bytes(data)
    for old in sorted(folder.glob("*.jpg"), key=lambda p: p.stat().st_mtime, reverse=True)[MAX_SHOTS:]:
        old.unlink(missing_ok=True)
    return out


def reader(root: Path) -> Callable[[str], bytes | None]:
    """Archivos de la carpeta para la página. Los de configuración y secretos no se sirven aunque la página los pida."""
    from app.security.sensitive_paths import is_secret_name

    def read(rel: str) -> bytes | None:
        try:
            p = _resolve_inside(root, rel)
        except WorkspaceError:
            return None
        parts = p.relative_to(Path(root).resolve()).parts
        if any(x.startswith(".") for x in parts) or is_secret_name(p):
            return None
        try:
            if p.is_dir():
                p = p / "index.html"
            return p.read_bytes() if p.is_file() and not p.is_symlink() and p.stat().st_size <= MAX_FILE else None
        except OSError:
            return None
    return read


@dataclass
class PageChecker:
    root: Path
    data_dir: Path | None = None                      # None (incógnito): las capturas no se guardan
    servers: Callable[[], list[int]] | None = None    # puertos de los servidores que el agente dejó en marcha en esta carpeta
    run: Callable = pc.check

    def targets(self, files: list[str]) -> list[str]:
        """Qué páginas afecta un cambio: las que se tocaron o la portada más cercana."""
        web = [f for f in files if f.lower().endswith(WEB)]
        if not web:
            return []
        ports = self.servers() if self.servers else []
        if ports:
            return [f"http://127.0.0.1:{ports[0]}/"]
        pages = [f for f in web if f.lower().endswith((".html", ".htm"))]
        for f in web:
            for folder in PurePosixPath(f.replace("\\", "/")).parents:
                page = (folder / "index.html").as_posix()
                if f not in pages and (self.root / page).is_file():
                    pages.append(page)
                    break
        return [p for p in dict.fromkeys(pages) if self._static(p)][:MAX_PAGES]

    def _static(self, page: str) -> bool:
        try:
            return not _COMPILED.search((self.root / page).read_text(encoding="utf-8", errors="replace")[:200_000])
        except OSError:
            return False

    def check(self, target: str) -> dict:
        """{target, state, detail, shots}. `state`: passed | failed | unknown (no se pudo comprobar)."""
        web = target.startswith(("http://", "https://"))
        try:
            report = self.run(target) if web else self.run(target, read=reader(self.root))
        except pc.PageCheckError as exc:
            return {"target": target, "state": "unknown", "detail": f"No se ha comprobado {target}: {exc}.", "shots": {}}
        shots = {}
        if self.data_dir is not None:
            try:
                shots = _keep(self.data_dir, report.shots)
            except OSError:
                log.warning("no se pudieron guardar las capturas")
        return {"target": target, "state": "passed" if report.ok else "failed", "detail": report.text(), "shots": shots, "ts": time.time()}


def register(reg: ToolRegistry, checker: PageChecker) -> None:
    """Solo si hay navegador: una herramienta que siempre falla solo hace perder rondas."""
    if pc.find_browser() is None:
        return

    read = reader(checker.root)

    def handler(ctx, a) -> str:
        target = str(a.get("page") or "index.html").strip()
        if target.startswith(("http://", "https://")):
            ports = checker.servers() if checker.servers else []
            if not any(target.startswith((f"http://127.0.0.1:{p}", f"http://localhost:{p}")) for p in ports):       # ni otros servicios de este equipo ni la red
                raise ToolError("solo se abren servidores que hayas arrancado tú en segundo plano en esta carpeta")
        elif read(target) is None:
            raise ToolError(f"no existe la página «{target}» en la carpeta")
        result = checker.check(target)
        ctx.extra.setdefault("page_checks", []).append(result)
        return result["detail"]

    reg.register(Tool(NAME, "Abre una página en un navegador sin ventana, a tamaño de escritorio y de móvil, y dice los errores de consola, lo que no carga y "
                      "lo que se desborda. Úsala después de cambiar una interfaz web. Ej.: check_page page=\"index.html\".",
                      _obj({"page": _str("Ruta .html de la carpeta, o la dirección de un servidor local en marcha (http://127.0.0.1:5173/)")}, ["page"]),
                      handler, read_only=True, category="files", timeout=pc.TOTAL_S + 15))
