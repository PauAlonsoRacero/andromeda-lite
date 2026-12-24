"""core/prompts.py — prompts como código (P52): backend/prompts/<id>.md con frontmatter {id, version, fecha, autor,
motivo}. El código los carga por id y registra la versión usada en las trazas. Un cambio de texto sin subir `version` y
sin entrada en prompts/CHANGELOG.md hace fallar `tests/test_p52_mantenimiento.py` (prueba de instantánea)."""
from __future__ import annotations

import hashlib
import re
import sys
from functools import lru_cache
from pathlib import Path

DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2])) / "prompts"
_FM = re.compile(r"\A---\s*\n(.*?)\n---\s*\n(.*)\Z", re.S)


@lru_cache(maxsize=64)
def get(pid: str) -> tuple[str, int]:
    """(texto, versión). Lanza KeyError si no existe."""
    p = DIR / f"{pid}.md"
    if not re.fullmatch(r"[a-z0-9_.-]+", pid) or not p.is_file():
        raise KeyError(pid)
    m = _FM.match(p.read_text(encoding="utf-8"))
    if not m:
        raise KeyError(pid)
    meta = dict(ln.split(": ", 1) for ln in m.group(1).splitlines() if ": " in ln)
    if meta.get("id") != pid:
        raise KeyError(pid)
    version = int(meta.get("version", 1))
    _trace(pid, version)
    return m.group(2).strip(), version


def text(pid: str, fallback: str = "") -> str:
    try:
        return get(pid)[0]
    except KeyError:
        return fallback


def sha(texto: str) -> str:
    return hashlib.sha256(texto.strip().encode("utf-8")).hexdigest()


def all_ids() -> list[str]:
    return sorted(p.stem for p in DIR.glob("*.md") if p.name != "CHANGELOG.md")


def _trace(pid: str, version: int) -> None:
    try:
        from app.observability import diagnostics as diag
        diag.log("prompts", f"{pid} v{version}", data={"id": pid, "version": version}, level="debug")
    except Exception:                                      # noqa: BLE001
        pass
