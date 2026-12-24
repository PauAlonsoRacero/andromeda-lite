"""export_bundle.py — todo lo que hace falta para entregar un trabajo, en un .zip: el archivo editable, el PDF y las imágenes de cada página.

Reutiliza los exportadores de cada tipo (con su comprobación de que no falta texto). Si una pieza no se puede sacar en este equipo, el resto sale
igual y `LEEME.txt` dice cuál falta y por qué."""
from __future__ import annotations

import io
import re
import zipfile

from app.artifacts import kinds, visual

PIEZAS = {"slides": ("pptx", "pdf"), "docs": ("docx", "pdf", "md"), "sheet": ("xlsx", "csv")}
IMAGENES = {"slides": "diapositivas", "docs": "paginas"}
_T = {"es": ("Contenido", "No se ha podido incluir"), "en": ("Contents", "Could not be included"), "ca": ("Contingut", "No s'ha pogut incloure"), "de": ("Inhalt", "Konnte nicht aufgenommen werden"),
      "fr": ("Contenu", "N'a pas pu être inclus"), "zh": ("内容", "未能包含")}


def build(store, art: dict, *, lang: str = "es") -> tuple[bytes, list[str]]:
    """(zip, avisos). ValueError si el tipo no tiene paquete o no se pudo sacar ninguna pieza."""
    if art["type"] not in PIEZAS:
        raise ValueError("este tipo de trabajo no tiene paquete de entrega")
    nombre = re.sub(r"[^\w\- ]+", "", art["title"]).strip()[:60] or "trabajo"
    hay, faltan, fecha = [], [], (1980, 1, 1, 0, 0, 0)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        def mete(ruta: str, data: bytes) -> None:
            z.writestr(zipfile.ZipInfo(ruta, fecha), data, compress_type=zipfile.ZIP_DEFLATED)
            hay.append(ruta)
        for fmt in PIEZAS[art["type"]]:
            try:
                data, _, _ = kinds.get(art["type"]).export(art, fmt, store.folder(art["id"]))
                mete(f"{nombre}.{fmt}", data)
            except Exception as exc:                                            # noqa: BLE001 — una pieza que falla no tira el paquete, pero se dice
                faltan.append(f"{fmt.upper()}: {str(exc)[:200]}")
        if carpeta := IMAGENES.get(art["type"]):
            try:
                vistas = visual.views(store, art)
                for i, v in enumerate(vistas, 1):
                    im = visual.image(v, 1920)
                    if im is not None:
                        b = io.BytesIO()
                        im.save(b, "PNG")
                        mete(f"{carpeta}/{i:02d}.png", b.getvalue())
            except Exception as exc:                                            # noqa: BLE001
                faltan.append(f"PNG: {str(exc)[:200]}")
        if not hay:
            raise ValueError("no se pudo sacar ninguna pieza: " + " · ".join(faltan))
        c, n = _T.get(lang, _T["en"])
        z.writestr(zipfile.ZipInfo("LEEME.txt", fecha), f"{art['title']}\n\n{c}:\n" + "\n".join("- " + h for h in hay) + (f"\n\n{n}:\n" + "\n".join("- " + f for f in faltan) if faltan else "") + "\n")
    return buf.getvalue(), faltan
