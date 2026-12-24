"""HAR-A07: copia aislada del proyecto para un subagente que ESCRIBE (Andromeda Code).

El hijo trabaja sobre una copia en un directorio temporal; nada de lo que escriba toca el proyecto. Al terminar se calcula qué
cambió (nuevo/modificado/borrado) y un diff unificado acotado: eso vuelve al padre como PROPUESTA, y el padre la integra con
sus herramientas normales (apply_patch / write_file) y con la aprobación de siempre. Si mientras tanto el usuario cambió alguno
de esos archivos en el original, se marca como conflicto en vez de pisarlo.

No se usa un worktree de git: funciona sin git y sin tocar el repositorio. Se excluyen carpetas pesadas o regenerables y hay topes de
archivos y de bytes; si el proyecto no cabe, se rechaza con el motivo (no se copia a medias en silencio).
"""
from __future__ import annotations

import difflib
import hashlib
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

EXCLUDE_DIRS = frozenset({".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", "dist", "build",
                          ".next", ".cache", ".andromeda", ".andromeda-worktrees", "target"})
MAX_FILES = 5000
MAX_BYTES = 200 * 1024 * 1024
MAX_PATCH_CHARS = 12_000
MAX_FILE_DIFF = 512 * 1024          # archivos más grandes se informan como cambiados, sin diff


class IsolationError(Exception):
    pass


def _sha(p: Path) -> str:
    with open(p, "rb", buffering=0) as f:
        h = hashlib.sha256(f.read(65536))
        for b in iter(lambda: f.read(65536), b""):
            h.update(b)
    return h.hexdigest()


def unchanged(source, rel, expected):
    p = source / rel
    try:
        if p.resolve() != p or p.is_symlink():
            return False
        return not p.exists() if expected is None else p.is_file() and _sha(p) == expected
    except (OSError, RuntimeError):
        return False


def _walk(root: Path):
    # DirEntry aprovecha la información del directorio sin hacer dos stat por cada archivo.
    pending = [(root, "")]
    while pending:
        directory, prefix = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in EXCLUDE_DIRS:
                        pending.append((entry.path, prefix + entry.name + "/"))
                elif entry.is_file(follow_symlinks=False):
                    yield prefix + entry.name, Path(entry.path)


def _sig(path) -> tuple[int, int, int] | None:
    """C3: firma barata de un archivo de la copia (tamaño, mtime_ns, ctime_ns). ctime no se puede fijar desde fuera:
    cualquier escritura del hijo la cambia, así que una firma igual a la tomada al copiar implica contenido intacto. En Windows ctime es
    la fecha de creación y no sirve: sin firma, siempre se compara el contenido."""
    if os.name == "nt":
        return None
    try:
        st = os.stat(path, follow_symlinks=False)
    except OSError:
        return None
    return (st.st_size, st.st_mtime_ns, st.st_ctime_ns)


@dataclass
class Isolated:
    source: Path
    root: Path
    baseline: dict = field(default_factory=dict)        # ruta relativa → sha en el momento de copiar

    inherited: set[str] = field(default_factory=set)
    size: int = 0
    stats: dict = field(default_factory=dict)           # C3: ruta relativa → firma de la copia; evita releer lo intacto

    def changes(self) -> list[dict]:
        # Copia superficial para detectar borrados sin guardar una segunda serie de hashes.
        missing = self.baseline.copy()
        out = []
        def record(rel, status, expected):
            conflict = rel in self.inherited or not unchanged(self.source, rel, expected)
            out.append({"path": rel, "status": status, "conflict": conflict})
        for rel, path in _walk(self.root):
            before = missing.pop(rel, None)
            if before is None:
                record(rel, "added", None)
            elif (sig := self.stats.get(rel)) is not None and sig == _sig(path):
                continue                                # firma intacta: no hace falta leer ni calcular el hash
            elif _sha(path) != before:
                record(rel, "modified", before)
        for rel, before in missing.items():
            record(rel, "deleted", before)
        return sorted(out, key=lambda change: change["path"])

    def export_changes(self, changes):
        """Contenido real de la primera etapa. Nunca se interpreta un diff generado por el modelo."""
        files = {}
        remaining = 2 * 1024 * 1024
        for change in changes:
            if change["conflict"] or change["status"] == "deleted":
                raise IsolationError("No se puede transferir un conflicto o borrado entre etapas.")
            rel = change["path"]
            with (self.root / rel).open("rb") as file:
                data = file.read(min(remaining, MAX_FILE_DIFF) + 1)
            if len(data) > min(remaining, MAX_FILE_DIFF):
                raise IsolationError("La entrega supera 512 KiB por archivo o 2 MiB por editor.")
            files[rel] = (self.baseline.get(rel), data)
            remaining -= len(data)
        return files

    def inherit(self, files):
        for rel, (original, data) in files.items():
            target = self.root / rel
            if (not rel or Path(rel).is_absolute() or ".." in Path(rel).parts or target.resolve() != self.root.resolve() / rel
                    or self.baseline.get(rel) != original or (original is None and target.exists())):
                raise IsolationError("Conflicto: el proyecto cambió antes de preparar la segunda etapa.")
            self.size += len(data) - (target.stat().st_size if original is not None else 0)
            if self.size > MAX_BYTES or (original is None and len(self.baseline) >= MAX_FILES):
                raise IsolationError("La segunda etapa supera los límites de la copia.")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            self.baseline[rel] = hashlib.sha256(data).hexdigest()
            self.stats[rel] = _sig(target)
            self.inherited.add(rel)

    def syntax_error(self, changes):
        for c in changes:
            path = self.root / c["path"]
            if path.suffix != ".py" or c["status"] == "deleted" or path.stat().st_size > MAX_FILE_DIFF:
                continue
            try:
                # Compilar comprueba también return/break fuera de lugar. Nunca se ejecuta.
                compile(path.read_bytes(), c["path"], "exec", dont_inherit=True)
            except (SyntaxError, ValueError, RecursionError) as exc:
                return f"Python inválido en {c['path']}, línea {getattr(exc, 'lineno', None) or '?'}."
        return ""

    def patch(self, changes: list[dict] | None = None) -> str:
        partes, total = [], 0
        for c in changes if changes is not None else self.changes():
            if c.get("conflict"):
                continue
            a, b = self.source / c["path"], self.root / c["path"]
            if (a.is_file() and a.stat().st_size > MAX_FILE_DIFF) or (b.is_file() and b.stat().st_size > MAX_FILE_DIFF):
                trozo = f"# {c['path']}: {c['status']} (demasiado grande para mostrar el diff)\n"
            else:
                def _l(p, existe):
                    if not existe or not p.is_file():
                        return []
                    try:
                        return p.read_text(encoding="utf-8").splitlines(keepends=True)
                    except UnicodeDecodeError:
                        return None
                antes = [] if c["status"] == "added" else _l(a, True)
                despues = [] if c["status"] == "deleted" else _l(b, True)
                if antes is None or despues is None:
                    trozo = f"# {c['path']}: {c['status']} (binario)\n"
                else:
                    lines = difflib.unified_diff(antes, despues, f"a/{c['path']}", f"b/{c['path']}")
                    trozo = "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
                                    for line in lines)
            if total + len(trozo) > MAX_PATCH_CHARS:
                partes.append(f"… [diff recortado: {MAX_PATCH_CHARS} caracteres; lee los archivos de la propuesta para el resto]\n")
                break
            partes.append(trozo)
            total += len(trozo)
        return "".join(partes)

    def cleanup(self) -> None:
        shutil.rmtree(self.root.parent, ignore_errors=True)


def make(source: Path, *, inherit=None) -> Isolated:
    source = Path(source).resolve()
    if not source.is_dir():
        raise IsolationError("no hay carpeta de proyecto que copiar")
    base = Path(tempfile.mkdtemp(prefix="andromeda-sub-"))
    dst = base / "ws"
    dst.mkdir()
    iso = Isolated(source, dst)
    parents = {dst}
    n = size = 0
    try:
        for rel, p in _walk(source):
            n += 1
            if n > MAX_FILES or size + p.stat().st_size > MAX_BYTES:
                raise IsolationError(f"el proyecto es demasiado grande para una copia aislada (> {MAX_FILES} archivos o "
                                     f"{MAX_BYTES // (1024 * 1024)} MB sin contar {', '.join(sorted(EXCLUDE_DIRS)[:4])}…)")
            t = dst / rel
            if t.parent not in parents:
                t.parent.mkdir(parents=True, exist_ok=True)
                parents.add(t.parent)
            # Una lectura alimenta tanto la copia como el hash. Contar también si crece al leer.
            digest = hashlib.sha256()
            with p.open("rb") as src, t.open("xb") as dst_file:
                for block in iter(lambda: src.read(65536), b""):
                    size += len(block)
                    if size > MAX_BYTES:
                        raise IsolationError("el proyecto creció por encima del límite de copia")
                    digest.update(block)
                    dst_file.write(block)
            shutil.copystat(p, t)
            iso.baseline[rel] = digest.hexdigest()
            iso.stats[rel] = _sig(t)
        iso.size = size
        if inherit:
            iso.inherit(inherit)
    except BaseException:
        shutil.rmtree(base, ignore_errors=True)
        raise
    return iso
