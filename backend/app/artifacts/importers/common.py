"""importers/common.py — ART2-013/018: límites previos, inspección segura de zip/OOXML e informe de lo no representable.

Todo archivo importado es NO CONFIABLE. Aquí se decide, ANTES de abrirlo con ninguna librería:
  · tamaño total, número de entradas, tamaño declarado y REAL (lectura acotada) de cada entrada, razón de compresión (zip bomb);
  · entradas duplicadas / cifradas / con compresión rara;
  · XML con DOCTYPE o ENTITY (XXE, «billion laughs») o en codificación distinta de UTF-8 → se rechaza (OOXML nunca los necesita);
  · macros (vbaProject.bin, macrosheets), enlaces y datos externos, objetos incrustados, plantillas remotas: NO se cargan ni se ejecutan;
    se descartan y quedan en el informe.
Nada de aquí abre red, lanza procesos ni evalúa contenido.
"""
from __future__ import annotations

import io
import posixpath
import re
import zipfile
from xml.etree import ElementTree as ET

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_CSV_BYTES = 5 * 1024 * 1024
MAX_ZIP_ENTRIES = 2000
MAX_ENTRY_BYTES = 40 * 1024 * 1024
MAX_UNZIPPED_BYTES = 120 * 1024 * 1024
MAX_RATIO = 150                      # razón de compresión por entrada (solo si la entrada pasa de 1 MiB)
MAX_REPORT_ITEMS = 60


class ImportRejected(ValueError):
    """El archivo no se importa. `code`: too_large, zip_bomb, encrypted, xxe, corrupt, unsupported, invalid, binary."""

    def __init__(self, code: str, msg: str):
        super().__init__(msg)
        self.code = code


class Report:
    """Lo que se importó, lo que se descartó y por qué. `dropped`: cosas NO representables o peligrosas; `warnings`: aproximaciones."""

    def __init__(self, fmt: str):
        self.format = fmt
        self.dropped: list[dict] = []
        self.warnings: list[dict] = []
        self.stats: dict = {}
        self._seen: dict[tuple, dict] = {}

    def _add(self, bucket: list, code: str, where: str, detail: str) -> None:
        key = (id(bucket), code, where)
        if key in self._seen:
            self._seen[key]["count"] += 1
            return
        if len(bucket) >= MAX_REPORT_ITEMS:
            return
        item = {"code": code, "where": str(where)[:160], "detail": str(detail)[:240], "count": 1}
        self._seen[key] = item
        bucket.append(item)

    def drop(self, code: str, where: str = "", detail: str = "") -> None:
        self._add(self.dropped, code, where, detail)

    def warn(self, code: str, where: str = "", detail: str = "") -> None:
        self._add(self.warnings, code, where, detail)

    def codes(self) -> set[str]:
        return {d["code"] for d in self.dropped} | {w["code"] for w in self.warnings}

    def as_dict(self) -> dict:
        return {"format": self.format, "untrusted": True, "dropped": self.dropped, "warnings": self.warnings, "stats": self.stats,
                "limits": {"file_bytes": MAX_FILE_BYTES, "zip_entries": MAX_ZIP_ENTRIES, "unzipped_bytes": MAX_UNZIPPED_BYTES}}


# ───────────────────────────── zip ─────────────────────────────
def open_zip(data: bytes, max_bytes: int = MAX_FILE_BYTES) -> zipfile.ZipFile:
    """Abre un zip SOLO si pasa los límites. No extrae nada a disco."""
    if len(data) > max_bytes:
        raise ImportRejected("too_large", f"el archivo pesa {len(data) // 1024} KiB (máximo {max_bytes // 1024 // 1024} MiB)")
    if not data.startswith(b"PK\x03\x04"):
        raise ImportRejected("corrupt", "no es un archivo OOXML válido (no empieza como un zip)")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        infos = zf.infolist()
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise ImportRejected("corrupt", f"zip dañado: {exc}") from exc
    if len(infos) > MAX_ZIP_ENTRIES:
        raise ImportRejected("zip_bomb", f"{len(infos)} entradas (máximo {MAX_ZIP_ENTRIES})")
    seen, total = set(), 0
    for i in infos:
        n = i.filename
        if n in seen or n.casefold() in {x.casefold() for x in ()}:
            raise ImportRejected("corrupt", f"entrada duplicada «{n[:80]}»")
        seen.add(n)
        if i.flag_bits & 0x1:
            raise ImportRejected("encrypted", "el archivo está cifrado con contraseña; no se abre")
        if i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise ImportRejected("corrupt", f"compresión no admitida en «{n[:80]}»")
        if i.file_size > MAX_ENTRY_BYTES:
            raise ImportRejected("zip_bomb", f"«{n[:80]}» descomprimiría a {i.file_size // 1024 // 1024} MiB")
        if i.file_size > 1024 * 1024 and i.compress_size and i.file_size / i.compress_size > MAX_RATIO:
            raise ImportRejected("zip_bomb", f"razón de compresión sospechosa en «{n[:80]}»")
        total += i.file_size
        if total > MAX_UNZIPPED_BYTES:
            raise ImportRejected("zip_bomb", f"el contenido descomprimido pasa de {MAX_UNZIPPED_BYTES // 1024 // 1024} MiB")
    low = [n.casefold() for n in seen]
    if len(set(low)) != len(low):
        raise ImportRejected("corrupt", "entradas que solo se distinguen por mayúsculas")
    return zf


def read_part(zf: zipfile.ZipFile, name: str, limit: int = MAX_ENTRY_BYTES) -> bytes:
    """Lee una entrada contando bytes REALES (la cabecera puede mentir). Supera `limit` → zip bomb."""
    try:
        with zf.open(name) as f:
            buf, n = [], 0
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                n += len(chunk)
                if n > limit:
                    raise ImportRejected("zip_bomb", f"«{name[:80]}» pasa de {limit // 1024} KiB al descomprimir")
                buf.append(chunk)
            return b"".join(buf)
    except KeyError as exc:
        raise ImportRejected("corrupt", f"falta la parte «{name}»") from exc
    except (zipfile.BadZipFile, OSError, EOFError, ValueError) as exc:
        raise ImportRejected("corrupt", f"parte dañada «{name[:80]}»: {exc}") from exc


# ───────────────────────────── XML ─────────────────────────────
_DTD = re.compile(rb"<!\s*(DOCTYPE|ENTITY)", re.I)


def assert_safe_xml(data: bytes, where: str) -> None:
    """Rechaza XML con DTD/ENTITY o en una codificación que impida comprobarlo. OOXML legítimo es UTF-8 sin DTD."""
    head = data[:4]
    if head.startswith((b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00")) or b"\x00" in data[:64]:
        raise ImportRejected("xxe", f"«{where[:80]}» no está en UTF-8 (no se puede comprobar que sea seguro)")
    if _DTD.search(data):
        raise ImportRejected("xxe", f"«{where[:80]}» declara DOCTYPE/ENTITY (XXE): se rechaza")


def parse_xml(data: bytes, where: str) -> ET.Element:
    assert_safe_xml(data, where)
    try:
        return ET.fromstring(data)  # nosec B314 (assert_safe_xml ya rechazó DOCTYPE/ENTITY y codificación no-UTF-8 arriba)
    except ET.ParseError as exc:
        raise ImportRejected("corrupt", f"XML dañado en «{where[:80]}»: {exc}") from exc


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


_REL_KIND = {"hyperlink": "enlace", "oleObject": "objeto OLE", "attachedTemplate": "plantilla remota", "externalLink": "libro externo",
             "image": "imagen remota", "frame": "marco remoto", "subDocument": "subdocumento", "oleLink": "vínculo OLE", "externalLinkPath": "libro externo"}


def scan_ooxml(zf: zipfile.ZipFile, rep: Report) -> None:
    """Inspección de TODAS las partes antes de que ninguna librería abra el archivo: XXE → rechazo; macros/enlaces/objetos → informe."""
    names = zf.namelist()
    media = 0
    for n in names:
        low = n.casefold()
        base = posixpath.basename(low)
        if n.endswith("/"):
            continue
        if base == "vbaproject.bin" or base == "vbadata.xml" or "/macrosheets/" in "/" + low or "/macros/" in "/" + low or base.endswith("vbaprojectsignature.bin"):
            rep.drop("macro", n, "macros VBA/XLM: no se cargan ni se ejecutan")
        elif "/externallinks/" in "/" + low or base.startswith("externallink"):
            rep.drop("external_link", n, "vínculo a otro libro: se descarta (no se abre)")
        elif base in ("connections.xml", "pivotcache.xml") or "/querytables/" in "/" + low or "/connections/" in "/" + low:
            rep.drop("external_data", n, "conexión de datos/consulta externa: se descarta")
        elif "/embeddings/" in "/" + low or "/activex/" in "/" + low or low.endswith((".ole", ".olebin")):
            rep.drop("embedded_object", n, "objeto incrustado/ActiveX: se descarta")
        elif "/media/" in "/" + low:
            media += 1
        elif "/charts/" in "/" + low and low.endswith(".xml"):
            rep.drop("chart", n, "gráfico: no se importa")
        elif "/comments" in "/" + low or base.startswith("comments") or "threadedcomments" in low:
            rep.warn("comment", n, "comentarios: no se importan")
        if low.endswith((".xml", ".rels", ".vml")) or low == "[content_types].xml":
            data = read_part(zf, n)
            if not low.endswith(".vml"):
                assert_safe_xml(data, n)
            if low.endswith(".rels"):
                _scan_rels(data, n, rep)
            elif low.endswith("[content_types].xml") and (b"macroEnabled" in data or b"vbaProject" in data):
                rep.drop("macro", n, "el tipo de contenido declara macros: se ignora")
    if media:
        rep.drop("image", "media/", f"{media} imágenes no se importan")


def _scan_rels(data: bytes, where: str, rep: Report) -> None:
    try:
        root = ET.fromstring(data)  # nosec B314 (el único llamador, scan_ooxml, ya pasó estos bytes por assert_safe_xml)
    except ET.ParseError:
        raise ImportRejected("corrupt", f"relaciones dañadas en «{where[:80]}»") from None
    for r in root:
        if _local(r.tag) != "Relationship":
            continue
        if (r.get("TargetMode") or "").casefold() == "external":
            t = (r.get("Type") or "").rsplit("/", 1)[-1]
            rep.drop("external_link", where, f"{_REL_KIND.get(t, t or 'relación')} externo: se descarta, no se sigue ({(r.get('Target') or '')[:80]})")
        elif (r.get("Type") or "").endswith("/vbaProject"):
            rep.drop("macro", where, "relación a vbaProject: se ignora")


def clean_text(s, limit: int | None = None) -> str:
    """Texto importado: sin controles XML/C0 ni caracteres de dirección ocultos. No interpreta nada."""
    from app.docspec.schema import xml_safe
    t = xml_safe(str(s if s is not None else ""))
    t = re.sub("[\u202a-\u202e\u2066-\u2069\u200b-\u200f\ufeff]", "", t)
    return t[:limit] if limit else t


def safe_title(name: str) -> str:
    base = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", posixpath.basename(str(name or "").replace("\\", "/")))
    return " ".join(clean_text(base).split())[:120] or "Importado"
