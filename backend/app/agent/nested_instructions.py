"""nested_instructions.py — instrucciones anidadas (CC2-10, W3 8-dic): ANDROMEDA.md / AGENTS.md de SUBCARPETAS.

Cuando una herramienta toca un archivo de un subárbol, se cargan (una vez por tarea) las instrucciones de las carpetas intermedias entre la
raíz y el archivo, de la más externa a la más interna. Reutiliza las reglas de `instructions.py`: mismo orden de nombres (ANDROMEDA.md; si
falta, AGENTS.md; CLAUDE.md/GEMINI.md solo si el usuario lo activó), modo seguro (`safe_mode.blocks("instructions")`), carpeta sin confianza
(no se lee nada) y recorte con `fit_text`. Topes propios: MAX_CHARS_EACH por archivo, MAX_TOTAL por tarea. La raíz NO se repite (ya la
carga `load_instructions`). Sin archivos anidados no hace nada: el comportamiento por defecto no cambia.
"""
from __future__ import annotations

from pathlib import Path

from app.workspace import instructions as ins

MAX_CHARS_EACH = 2000
MAX_TOTAL = 6000
MAX_READ = 64_000                     # bytes leídos como máximo de un archivo (no se carga uno enorme para luego recortarlo)
MAX_DEPTH = 8


def _read_capped(p: Path) -> str | None:
    try:
        with open(p, "rb") as f:
            return f.read(MAX_READ).decode("utf-8", errors="replace")
    except OSError:
        return None


def dirs_for(root: Path, touched: list[str]) -> list[Path]:
    """Carpetas (relativas a root, sin la raíz) de los archivos tocados, de fuera a dentro, sin repetir y dentro del workspace."""
    root = Path(root).resolve()
    out: list[Path] = []
    for t in touched:
        p = Path(t)
        p = p if p.is_absolute() else root / p
        try:
            rel = p.resolve().relative_to(root)
        except (ValueError, OSError):
            continue
        partes = rel.parts[:-1] if (p.suffix or not p.is_dir()) else rel.parts      # un archivo → su carpeta; una carpeta → ella misma
        for k in range(1, min(len(partes), MAX_DEPTH) + 1):
            d = Path(*partes[:k])
            if d not in out:
                out.append(d)
    return out


def load_for(root: Path, touched: list[str], seen: set[str], *, trusted: bool, use_claude_files: bool = False,
             used_chars: int = 0) -> list[tuple[str, str]]:
    """Devuelve [(ruta_relativa_del_archivo, texto)] NUEVOS (no en `seen`, que se actualiza). [] si modo seguro, sin confianza o sin archivos."""
    from app.core import safe_mode as _sm
    if not trusted or _sm.blocks("instructions"):
        return []
    root = Path(root).resolve()
    nombres = [ins.PRIMARY, *ins.FALLBACK, *(ins.OPTIONAL if use_claude_files else ())]
    out: list[tuple[str, str]] = []
    for d in dirs_for(root, touched):
        clave = d.as_posix()
        if clave in seen:
            continue
        seen.add(clave)
        for nombre in nombres:
            f = root / d / nombre
            if f.is_symlink() or not f.is_file():
                continue
            t = _read_capped(f)
            if t is None or not t.strip():
                continue
            _v, t = ins._extract_verify(t)                      # `verify:` solo vale en la raíz; aquí no se ejecuta nada
            t = t.strip()
            if used_chars + len(t) > MAX_TOTAL:
                t = t[:max(0, MAX_TOTAL - used_chars)]
            t = ins.fit_text(t, MAX_CHARS_EACH)[0] if len(t) > MAX_CHARS_EACH else t
            if t:
                used_chars += len(t)
                out.append((f"{clave}/{nombre}", t))
            break                                               # ANDROMEDA.md manda sobre AGENTS.md en la misma carpeta
    return out
