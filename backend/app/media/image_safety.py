"""image_safety.py — imágenes que entran al modelo (maestro 1.2 §9.4.3).

Una imagen es un archivo ajeno: puede traer metadatos (EXIF con GPS y autor), una bomba de descompresión (pocos KB que se
expanden a gigas de memoria) o texto que da órdenes al modelo («ignora tus instrucciones…»). Esta capa resuelve lo técnico:

  · lista cerrada de formatos (PNG, JPEG, WEBP, GIF —solo el primer fotograma—) por contenido, no por extensión;
  · tope de bytes, de píxeles (antes de decodificar: Pillow lanza `DecompressionBombError` por encima del doble del tope) y de lado;
  · se RE-CODIFICA (PNG) para eliminar EXIF, perfiles ICC, bloques de texto y datos añadidos al final del archivo;
  · si hace falta se reduce al lado máximo (`MAX_SIDE`) con remuestreo de calidad.
Lo que NO resuelve (y nunca lo hará): el TEXTO que se ve en la imagen. Eso es contenido externo y lo trata la política del agente:
`read_image` es una herramienta `external` (envuelve la descripción como datos y contamina el turno, así que las acciones con
efectos piden aprobación). Sin Pillow instalado no hay re-codificación: solo se aplican los topes por cabecera y se avisa
(`SafeImage.sanitized=False`). Pillow es HPND (equivalente a MIT-CMU); está pendiente de tu visto bueno en docs/LICENCIAS-DEPENDENCIAS.md.
"""
from __future__ import annotations

import base64
import binascii
import io
import re
import struct
from dataclasses import dataclass, field

MAX_BYTES = 12 * 1024 * 1024            # archivo recibido
MAX_PIXELS = 40_000_000                 # 40 MP (una foto de móvil de 12–50 MP; por encima se rechaza, no se reduce)
MAX_SIDE = 2048                         # lado mayor tras reducir: suficiente para leer texto y barato para el modelo
ALLOWED = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp", "GIF": "image/gif"}

_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "PNG"),
    (b"\xff\xd8\xff", "JPEG"),
    (b"GIF87a", "GIF"),
    (b"GIF89a", "GIF"),
)


class ImageRejected(ValueError):
    """La imagen no se puede usar; el mensaje dice por qué en llano."""


@dataclass
class SafeImage:
    data: bytes
    format: str                        # siempre PNG tras re-codificar (o el original si no hay Pillow)
    width: int
    height: int
    sanitized: bool
    notes: list[str] = field(default_factory=list)

    def b64(self) -> str:
        return base64.b64encode(self.data).decode()


def strip_data_url(s: str) -> str:
    return re.sub(r"^data:[^;,]*;base64,", "", s or "", count=1, flags=re.I)


def decode_b64(s: str) -> bytes:
    try:
        return base64.b64decode(strip_data_url(s), validate=False)
    except (binascii.Error, ValueError) as exc:
        raise ImageRejected("la imagen no es base64 válido") from exc


def sniff(data: bytes) -> str | None:
    for magic, name in _MAGIC:
        if data.startswith(magic):
            return name
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    return None


def _header_size(data: bytes, fmt: str) -> tuple[int, int] | None:
    """Dimensiones leídas de la cabecera SIN decodificar (para rechazar bombas aunque no haya Pillow)."""
    try:
        if fmt == "PNG":
            return struct.unpack(">II", data[16:24])
        if fmt == "GIF":
            return struct.unpack("<HH", data[6:10])
        if fmt == "JPEG":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                m = data[i + 1]
                if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return w, h
                i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
    except (struct.error, IndexError):
        return None
    return None


def sanitize(data: bytes, *, max_bytes: int = MAX_BYTES, max_pixels: int = MAX_PIXELS, max_side: int = MAX_SIDE) -> SafeImage:
    if not data:
        raise ImageRejected("la imagen está vacía")
    if len(data) > max_bytes:
        raise ImageRejected(f"la imagen pesa {len(data) / 1e6:.1f} MB y el límite es {max_bytes / 1e6:.0f} MB")
    fmt = sniff(data)
    if fmt is None:
        raise ImageRejected("formato no admitido (solo PNG, JPEG, WEBP o GIF)")
    hs = _header_size(data, fmt)
    if hs and (hs[0] <= 0 or hs[1] <= 0 or hs[0] * hs[1] > max_pixels):
        raise ImageRejected(f"la imagen es demasiado grande ({hs[0]}×{hs[1]} píxeles; el límite es {max_pixels // 1_000_000} megapíxeles)")
    try:
        from PIL import Image, ImageOps
    except ImportError:
        w, h = hs or (0, 0)
        return SafeImage(data, fmt, w, h, False, ["Pillow no está instalado: la imagen se envía tal cual, sin quitar metadatos"])
    Image.MAX_IMAGE_PIXELS = max_pixels                      # por encima del doble Pillow lanza DecompressionBombError
    import warnings
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)   # entre 1× y 2× del tope: también se rechaza
            im = Image.open(io.BytesIO(data))
            im.load()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ImageRejected("la imagen se expande a demasiados píxeles al abrirla (posible bomba de descompresión)") from exc
    except Exception as exc:                                 # noqa: BLE001 — truncada, corrupta, formato falso…
        raise ImageRejected(f"no se pudo abrir la imagen ({type(exc).__name__})") from exc
    notes: list[str] = []
    if getattr(im, "is_animated", False):
        im.seek(0)
        notes.append("animación: solo se usa el primer fotograma")
    w, h = im.size
    if w * h > max_pixels:
        raise ImageRejected(f"la imagen es demasiado grande ({w}×{h} píxeles)")
    im = ImageOps.exif_transpose(im) or im                   # respeta la orientación ANTES de perder el EXIF
    if max(im.size) > max_side:
        im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        notes.append(f"reducida de {w}×{h} a {im.size[0]}×{im.size[1]}")
    if im.mode not in ("RGB", "RGBA", "L", "LA"):
        im = im.convert("RGBA" if "A" in im.getbands() or im.mode == "P" and "transparency" in im.info else "RGB")
    clean = Image.new(im.mode, im.size)                      # lienzo nuevo: no hereda info, EXIF, ICC ni bloques de texto
    clean.paste(im)
    out = io.BytesIO()
    clean.save(out, format="PNG", optimize=False)
    return SafeImage(out.getvalue(), "PNG", clean.size[0], clean.size[1], True, notes)


def sanitize_many(images: list[str], *, limit: int = 3) -> tuple[list[str], list[str]]:
    """Para el chat: devuelve (imágenes en base64 listas, avisos). Las rechazadas se omiten y se avisa de cada una."""
    ok, avisos = [], []
    for n, raw in enumerate(images[:limit], 1):
        try:
            si = sanitize(decode_b64(raw))
            ok.append(si.b64())
            avisos += [f"imagen {n}: {x}" for x in si.notes]
        except ImageRejected as exc:
            avisos.append(f"imagen {n} descartada: {exc}")
    if len(images) > limit:
        avisos.append(f"solo se usan las {limit} primeras imágenes")
    return ok, avisos
