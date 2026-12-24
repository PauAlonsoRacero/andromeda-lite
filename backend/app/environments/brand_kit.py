"""brand_kit.py — la marca que ya está dentro de un archivo de la empresa: colores y letra del tema de Office y el logotipo del patrón.

`extract` lee un .pptx, .potx, .docx o .dotx y devuelve la misma propuesta que «copiar el estilo de una captura»: una marca que la persona revisa
y guarda. No copia textos. El archivo es ajeno: se abre con topes de tamaño, sin entidades XML y sin ejecutar nada."""
from __future__ import annotations

import base64
import io
import posixpath
import re
import zipfile

from lxml import etree

from app.environments.color import contrast, mix, readable_on
from app.environments.design_system import DEFAULT_THEME, FONTS, MAX_LOGO_BYTES, THEME_IDS, DesignSystemError, resolve, validate_brand

MAX_FILE, MAX_PART, MAX_PARTS = 40_000_000, 20_000_000, 5000
EXTS = (".pptx", ".potx", ".docx", ".dotx")
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_OFFICE = {"4472c4", "ed7d31", "a5a5a5", "ffc000", "5b9bd5", "70ad47", "156082", "e97132", "4f81bd", "c0504d"}      # los de fábrica no son una marca
_FAMILIA = ((re.compile(r"georgia|times|garamond|cambria|book|serif(?<!sans.serif)|merriweather|playfair|baskerville", re.I), "Georgia"), (re.compile(r"palatino", re.I), "Palatino"),
            (re.compile(r"mono|consol|courier|menlo", re.I), "Menlo"), (re.compile(r"verdana|tahoma|trebuchet", re.I), "Verdana"))


def _xml(data: bytes):
    return etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False))


def _sat(h: str) -> float:
    r, g, b = (int(h[i:i + 2], 16) for i in (1, 3, 5))
    return (max(r, g, b) - min(r, g, b)) / 255


def font_family(name: str) -> str:
    """La letra admitida más parecida (los entornos solo usan las que existen en los tres sistemas)."""
    return name if name in FONTS else next((f for rx, f in _FAMILIA if rx.search(name)), "Helvetica")


def _logo(z: zipfile.ZipFile, nombres: set[str]) -> str | None:
    """La primera imagen del patrón o del encabezado, si es un PNG, JPEG o WebP razonable."""
    from PIL import Image
    for rels in sorted(n for n in nombres if re.search(r"(slideMasters|slideLayouts)/_rels/[^/]+\.rels$|word/_rels/header\d*\.xml\.rels$", n)):
        base = posixpath.dirname(posixpath.dirname(rels))
        for r in _xml(z.read(rels)):
            if not (r.get("Type") or "").endswith("/image") or r.get("TargetMode") == "External":
                continue
            t = r.get("Target") or ""
            ruta = t.lstrip("/") if t.startswith("/") else posixpath.normpath(posixpath.join(base, t))
            if ruta not in nombres or z.getinfo(ruta).file_size > 4_000_000:
                continue
            try:
                im = Image.open(io.BytesIO(z.read(ruta)))
                if im.width * im.height > 40_000_000 or im.width / max(1, im.height) > 12 or max(im.size) < 24 or im.width >= 1600 and im.height >= 800:
                    continue                                                   # un fondo a pantalla completa no es un logotipo
                im = im.convert("RGBA")
                im.thumbnail((600, 300))
                buf = io.BytesIO()
                im.save(buf, "PNG")
            except Exception:                                                  # noqa: BLE001 — EMF, WMF o imagen rota: se busca la siguiente
                continue
            if len(buf.getvalue()) <= MAX_LOGO_BYTES:
                return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    return None


def extract(data: bytes, *, name: str = "") -> dict:
    """{brand, palette, fonts, adjusted, warnings}. ValueError si no es un archivo de Office con tema."""
    if len(data) > MAX_FILE:
        raise ValueError("el archivo pesa demasiado (máximo 40 MB)")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
    except (zipfile.BadZipFile, ValueError) as exc:
        raise ValueError("no es un archivo de PowerPoint o Word") from exc
    with z:
        if len(infos) > MAX_PARTS or any(i.file_size > MAX_PART and i.filename.endswith((".xml", ".rels")) for i in infos):
            raise ValueError("el archivo no parece un documento normal: tiene partes desmesuradas")
        nombres = {i.filename for i in infos}
        temas = sorted(n for n in nombres if re.fullmatch(r"(ppt|word)/theme/theme\d+\.xml", n))
        if not temas:
            raise ValueError("el archivo no lleva un tema de Office del que copiar el estilo")
        try:
            t = _xml(z.read(temas[0]))
            logo = _logo(z, nombres)
        except etree.XMLSyntaxError as exc:
            raise ValueError("el tema del archivo está dañado") from exc
    pal: dict[str, str] = {}
    for e in t.find(f".//{A}clrScheme") if t.find(f".//{A}clrScheme") is not None else []:
        c = e[0] if len(e) else None
        v = c.get("val") if c is not None and etree.QName(c).localname == "srgbClr" else c.get("lastClr") if c is not None else None
        if v and re.fullmatch(r"[0-9A-Fa-f]{6}", v):
            pal[etree.QName(e).localname] = "#" + v.lower()
    if not pal:
        raise ValueError("el tema del archivo no define colores")
    letra = {k: (x.get("typeface") or "") if (x := t.find(f".//{A}{tag}/{A}latin")) is not None else "" for k, tag in (("heading", "majorFont"), ("body", "minorFont"))}
    avisos, ajustes = [], []
    acentos = [v for k in ("accent1", "accent2", "accent3", "accent4", "accent5", "accent6") if (v := pal.get(k))]
    if acentos and all(v[1:] in _OFFICE for v in acentos[:2]):
        avisos.append("default_theme")                                          # colores de fábrica: se avisa, se devuelve lo que hay
    fondo, texto = pal.get("lt1", "#ffffff"), pal.get("dk1", "#111111")
    if contrast(texto, fondo) < 4.5:
        texto = readable_on(fondo, "#16181c", "#f5f5f3")
        ajustes.append("text")
    vivos = [v for v in [*acentos, pal.get("dk2", "")] if v and _sat(v) > 0.12] or acentos or [texto]
    colores = {"background": fondo, "text": texto}
    for k, v in zip(("primary", "accent"), [vivos[0], next((x for x in vivos[1:] if x != vivos[0]), vivos[0])], strict=True):
        orig = v
        for _ in range(24):
            if contrast(v, fondo) >= 4.5:
                break
            v = mix(v, texto, 0.1)
        if v != orig:
            ajustes.append(k)
        colores[k] = v
    tema = min(THEME_IDS, key=lambda i: sum(abs(int(resolve(i).colors["primary"][j:j + 2], 16) - int(colores["primary"][j:j + 2], 16)) for j in (1, 3, 5))
               + (0 if resolve(i).dark == (contrast(fondo, "#ffffff") > 4.5) else 1000))
    marca = {"name": " ".join((name or "Marca del archivo").split())[:60], "theme": tema, "colors": colores, "fonts": {k: font_family(v) for k, v in letra.items() if v}, **({"logo": logo} if logo else {})}
    try:
        validate_brand(marca)
    except DesignSystemError:
        marca["theme"] = DEFAULT_THEME
        for k in ("primary", "accent"):
            marca["colors"][k] = mix(marca["colors"][k], texto, 0.35)
        validate_brand(marca)
    return {"brand": marca, "palette": [{"role": k, "color": v} for k, v in pal.items()], "fonts": letra, "adjusted": ajustes, "warnings": avisos}
