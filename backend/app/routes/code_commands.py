"""code_commands.py — comandos propios de una carpeta de Code: `.andromeda/commands/*.md` (22-dic).

Son texto del repositorio, así que se tratan como DATOS: la interfaz los pone en el compositor como borrador y nunca los envía sola.
Aquí solo se leen archivos normales, dentro de la carpeta y con tope; un enlace simbólico no se sigue."""
from __future__ import annotations

import re

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.routes.code import _root

router = APIRouter()
COMMANDS_DIR = (".andromeda", "commands")
MAX_COMMANDS, MAX_BYTES, MAX_DESC = 40, 16_000, 160
_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}", re.I)
_FRONT = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.S)


def read_commands(root) -> list[dict]:
    """[{name, description, text}] ordenados por nombre. Lo que no cumple el formato se omite sin fallar."""
    base = root
    for part in COMMANDS_DIR:
        base = base / part
        if base.is_symlink():
            return []
    if not base.is_dir():
        return []
    out = []
    for p in sorted(base.glob("*.md")):
        if len(out) >= MAX_COMMANDS:
            break
        try:
            if not _NAME.fullmatch(p.stem) or p.is_symlink() or not p.is_file() or p.stat().st_size > MAX_BYTES:
                continue
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        front = _FRONT.match(text)
        body = text[front.end():].strip() if front else text.strip()
        if not body:
            continue
        found = re.search(r"^description:\s*(.+)$", front.group(1), re.M) if front else None
        desc = found.group(1).strip().strip("\"'") if found else body.splitlines()[0].lstrip("# ")
        out.append({"name": p.stem.lower(), "description": desc[:MAX_DESC], "text": body})
    return out


@router.get("/folders/{fid}/commands")
async def folder_commands(fid: str) -> JSONResponse:
    """Comandos del proyecto. 410 si la carpeta ya no existe, 404 si no está registrada."""
    return JSONResponse({"commands": read_commands(_root(fid))})
