"""importers/board.py — `.excalidraw`, o un PNG o SVG exportado con la escena dentro → «Pizarra». Solo se leen formas, textos y conectores."""
from __future__ import annotations

from app.artifacts.importers.common import MAX_FILE_BYTES, ImportRejected, Report, clean_text
from app.environments import excalidraw

_QUE = {"image": "imágenes", "freedraw": "trazos a mano", "embeddable": "páginas incrustadas", "iframe": "páginas incrustadas", "suelto": "líneas que no unen dos formas", "otro": "elementos de otro tipo"}


def import_board(data: bytes, name: str, rep: Report) -> dict:
    if len(data) > MAX_FILE_BYTES:
        raise ImportRejected("too_large", f"el archivo pasa de {MAX_FILE_BYTES // 1024 // 1024} MiB")
    try:
        c, fuera = excalidraw.to_board(excalidraw.read(data))
    except excalidraw.SceneError as exc:
        raise ImportRejected("corrupt", str(exc)) from exc
    for k, n in sorted(fuera.items()):
        rep.drop(f"board_{k}", name, f"{n} {_QUE[k]} sin equivalente en la pizarra")
    for x in c["nodes"]:
        x["text"] = clean_text(x["text"])
    if not c["nodes"]:
        raise ImportRejected("corrupt", "la pizarra no tiene ninguna nota")
    rep.stats = {"nodes": len(c["nodes"]), "edges": len(c["edges"]), "groups": len(c["groups"])}
    return c
