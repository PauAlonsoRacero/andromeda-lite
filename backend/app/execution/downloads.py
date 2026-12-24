"""Publicación de descargas con reserva exclusiva de nombre."""

from __future__ import annotations

import io
import shutil
from itertools import count
from pathlib import Path
from typing import BinaryIO


def write_unique(folder: Path, name: str, source: BinaryIO, *, numbered: str = "paren") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    file = Path(name)
    if file.name != name or name in ("", ".", ".."):
        raise ValueError("nombre de descarga inválido")
    for number in count():
        if number == 0:
            target = folder / name
        else:
            marker = f" ({number})" if numbered == "paren" else f"-{number}"
            target = folder / f"{file.stem}{marker}{file.suffix}"
        try:
            output = target.open("xb")
        except FileExistsError:
            continue
        try:
            with output:
                shutil.copyfileobj(source, output, length=64 * 1024)
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        return target


def write_bytes(folder: Path, name: str, data: bytes, *, numbered: str = "dash") -> Path:
    with io.BytesIO(data) as source:
        return write_unique(folder, name, source, numbered=numbered)
