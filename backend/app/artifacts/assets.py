"""assets.py — ART2-021: tipos, saneado y cuotas de los assets de un artefacto (el almacenamiento con hash y deduplicación vive en
`ArtifactStore.add_asset`). Todo asset es no confiable (G-05):
  · imágenes png/jpg/gif/webp y csv, como hasta ahora (≤ 5 MB);
  · SVG: se ANALIZA con la lista blanca de `kinds/design.py` (`check_markup`, la misma de los artboards) y se RECHAZA si trae scripts,
    manejadores, enlaces o imágenes externas, etiquetas o atributos fuera de la lista, DOCTYPE/entidades… (rechazar, no «arreglar»);
  · PDF y xlsx: adjuntos NO renderizados (se descargan, nunca se muestran en línea) con comprobación de firma de formato;
  · cuotas (más estrictas que las de Claude: no se relaja ningún límite): por archivo, por tipo, por artefacto y por proyecto."""
from __future__ import annotations

import re
from pathlib import Path

MAX_ASSET = 5 * 1024 * 1024
MAX_SVG = 1024 * 1024
MAX_ASSETS = 50
MAX_ARTIFACT_BYTES = 50 * 1024 * 1024
MAX_PROJECT_BYTES = 500 * 1024 * 1024
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp", ".csv": "text/csv",
        ".svg": "image/svg+xml", ".pdf": "application/pdf", ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
ATTACHMENT = {".pdf", ".xlsx"}                       # no se pintan: la ruta los sirve con Content-Disposition: attachment
_FORBIDDEN_SVG = re.compile(rb"<!\s*(doctype|entity)|<\?xml-stylesheet|<\s*(script|foreignobject|use|style|iframe)\b|<[^>]*\son[a-z]+\s*=", re.I)


class AssetError(ValueError):
    pass


def ext(name: str) -> str:
    return Path(name).suffix.lower()


def check_svg(data: bytes) -> None:
    if len(data) > MAX_SVG:
        raise AssetError(f"un SVG pesa como mucho {MAX_SVG // 1024} KB")
    if _FORBIDDEN_SVG.search(data):
        raise AssetError("SVG rechazado: contiene scripts, manejadores, estilos, entidades o referencias externas")
    try:
        src = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AssetError("SVG rechazado: no es UTF-8") from exc
    src = re.sub(r"^\s*<\?xml[^>]*\?>", "", src)
    from app.artifacts.kinds import design as _design          # la MISMA lista blanca que los artboards
    problems = _design.check_markup(src, "svg")
    if problems:
        raise AssetError("SVG rechazado: " + "; ".join(problems[:3]))


def check(name: str, data: bytes) -> str:
    """Valida nombre, tipo, tamaño y contenido. Devuelve el MIME. Lanza AssetError."""
    if not NAME_RE.match(name or "") or ext(name) not in MIME:
        raise AssetError("nombre o tipo de asset no permitido (png, jpg, gif, webp, csv, svg, pdf, xlsx)")
    if len(data) > MAX_ASSET:
        raise AssetError(f"el asset pesa más de {MAX_ASSET // 1024 // 1024} MB")
    e = ext(name)
    if e == ".svg":
        check_svg(data)
    elif e == ".pdf" and not data.startswith(b"%PDF-"):
        raise AssetError("el archivo no es un PDF (falta la firma %PDF-)")
    elif e == ".xlsx" and not data.startswith(b"PK\x03\x04"):
        raise AssetError("el archivo no es un xlsx (falta la firma ZIP)")
    return MIME[e]


def check_quota(count_after: int, artifact_bytes_after: int, project_bytes_after: int | None) -> None:
    if count_after > MAX_ASSETS:
        raise AssetError("demasiados assets")
    if artifact_bytes_after > MAX_ARTIFACT_BYTES:
        raise AssetError(f"los assets del artefacto superan {MAX_ARTIFACT_BYTES // 1024 // 1024} MB")
    if project_bytes_after is not None and project_bytes_after > MAX_PROJECT_BYTES:
        raise AssetError(f"los assets del proyecto superan {MAX_PROJECT_BYTES // 1024 // 1024} MB")
