"""design_system.py — temas curados en W3C Design Tokens (2025.10, tres capas) y BrandKit.

Un tema (`config/design_systems/<id>.json`) tiene `primitive` → `semantic` → `component`: cada capa solo apunta a la anterior. `resolve` lo
aplana, le pone encima la marca y devuelve un `Style`, que es lo ÚNICO que reciben los motores. De un `Style` salen las variables CSS, la
cabecera Typst, las clases SVG y las paletas de Office: un color se cambia en un sitio y cambia en todos los formatos.

El BrandKit es de la persona (no de un proyecto) y vive en `<datos>/brand/<id>.json`. El sistema de diseño POR PROYECTO sigue siendo
`artifacts/design_system.py`; los dos comparten las reglas de color, logo y fuente de este módulo."""
from __future__ import annotations

import json
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from app.environments.color import contrast, hex6, mix, readable_on

THEME_IDS = ("editorial_paper", "executive_dark", "swiss_minimal", "tech_slate", "academic_serif", "ocean_brief", "forest_growth", "aubergine_studio", "signal_ink")
DEFAULT_THEME = "editorial_paper"
LAYERS = ("primitive", "semantic", "component")
COLORS = ("background", "surface", "text", "muted", "border", "primary", "on-primary", "accent", "on-accent", "positive", "warning", "negative",
          *(f"chart-{i}" for i in range(1, 7)))
TEXT_SIZES = ("caption", "body", "h3", "h2", "h1", "display")
AA, AA_GRAPHIC = 4.5, 3.0
# Pares que SIEMPRE llevan texto encima: se comprueban en cada tema y en cada marca.
TEXT_PAIRS = (("text", "background"), ("text", "surface"), ("muted", "background"), ("muted", "surface"), ("primary", "background"),
              ("on-primary", "primary"), ("on-accent", "accent"))
FONTS = ("Georgia", "Helvetica", "Palatino", "Verdana", "Menlo")            # las mismas que ya ofrece el entorno de Documentos
_FALLBACK = {"Georgia": "serif", "Palatino": "serif", "Helvetica": "sans-serif", "Verdana": "sans-serif", "Menlo": "monospace"}
# Fuentes que Typst puede usar sin instalar nada: las que lleva dentro y Work Sans, que va con la app.
_TYPST = {"serif": ("Libertinus Serif",), "sans-serif": ("Work Sans", "Libertinus Serif"), "monospace": ("DejaVu Sans Mono",)}
LOGO = re.compile(r"^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+$")
MAX_LOGO_BYTES = 300_000
MAX_BRANDS = 40
_BRAND_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_ALIAS = re.compile(r"^\{([a-z0-9-]+(?:\.[a-z0-9-]+)+)\}$")
_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_lock = threading.RLock()


class DesignSystemError(ValueError):
    pass


# ── lectura y validación W3C ──────────────────────────────────────────────────────────────────
def themes_dir() -> Path:
    base = getattr(sys, "_MEIPASS", None)
    root = Path(base) if base else Path(__file__).resolve().parents[3]
    return root / "config" / "design_systems"


def _check_value(kind: str, v, path: str) -> None:
    if isinstance(v, str) and _ALIAS.match(v):
        return
    ok = False
    if kind == "color":
        ok = (isinstance(v, dict) and v.get("colorSpace") == "srgb" and hex6(v.get("hex")) is not None and isinstance(v.get("components"), list)
              and len(v["components"]) == 3 and all(isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x <= 1 for x in v["components"]))
        if ok:
            want = [int(hex6(v["hex"])[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            ok = all(abs(a - b) < 0.003 for a, b in zip(want, v["components"], strict=True))
    elif kind == "dimension":
        ok = isinstance(v, dict) and v.get("unit") in ("px", "rem") and isinstance(v.get("value"), (int, float)) and not isinstance(v["value"], bool) and v["value"] >= 0
    elif kind == "fontFamily":
        ok = isinstance(v, list) and bool(v) and all(isinstance(x, str) and x for x in v)
    if not ok:
        raise DesignSystemError(f"{path}: valor no válido para «{kind}»")


def flatten(doc: dict) -> dict[str, tuple[str, object]]:
    """{ruta: (tipo, valor)} con el `$type` heredado del grupo. Rechaza nombres, tipos y valores que no son del estándar."""
    out: dict[str, tuple[str, object]] = {}

    def walk(node: dict, path: str, kind: str | None) -> None:
        kind = node.get("$type", kind)
        if "$value" in node:
            if kind not in ("color", "dimension", "fontFamily"):
                raise DesignSystemError(f"{path}: falta «$type» o no se admite ({kind})")
            _check_value(kind, node["$value"], path)
            out[path] = (kind, node["$value"])
            if any(not k.startswith("$") for k in node):
                raise DesignSystemError(f"{path}: un token no puede contener otros tokens")
            return
        for k, v in node.items():
            if k.startswith("$"):
                continue
            if not _NAME.match(k) or not isinstance(v, dict):
                raise DesignSystemError(f"{path}.{k}: nombre o grupo no válido")
            walk(v, f"{path}.{k}" if path else k, kind)
    walk(doc, "", None)
    return out


def _resolve_alias(flat: dict, path: str, seen: tuple = ()) -> object:
    if path in seen:
        raise DesignSystemError(f"{path}: referencia circular")
    if path not in flat:
        raise DesignSystemError(f"«{path}» no existe")
    kind, v = flat[path]
    m = _ALIAS.match(v) if isinstance(v, str) else None
    if not m:
        return v
    if m.group(1) in flat and flat[m.group(1)][0] != kind:
        raise DesignSystemError(f"{path}: apunta a un token de otro tipo")
    return _resolve_alias(flat, m.group(1), (*seen, path))


def validate_theme(doc) -> dict:
    """Comprueba las tres capas, que ninguna apunte hacia arriba, que estén todos los tokens que usan los motores y el contraste AA."""
    if not isinstance(doc, dict):
        raise DesignSystemError("un tema es un objeto JSON")
    extra = [k for k in doc if not k.startswith("$") and k not in LAYERS]
    missing = [k for k in LAYERS if k not in doc]
    if extra or missing:
        raise DesignSystemError(f"capas: sobran {extra}, faltan {missing}")
    flat = flatten(doc)
    for path, (_, v) in flat.items():
        layer = LAYERS.index(path.split(".", 1)[0])
        m = _ALIAS.match(v) if isinstance(v, str) else None
        if m:
            _resolve_alias(flat, path)
            if LAYERS.index(m.group(1).split(".", 1)[0]) >= layer:
                raise DesignSystemError(f"{path}: solo puede apuntar a una capa inferior")
        elif layer == 2 or path.startswith("semantic.color."):
            raise DesignSystemError(f"{path}: esta capa referencia tokens, no pone valores sueltos")
    need = ([f"semantic.color.{c}" for c in COLORS] + [f"semantic.font.{f}" for f in ("heading", "body", "mono")]
            + [f"semantic.text.{t}" for t in TEXT_SIZES] + [f"semantic.space.{s}" for s in ("xs", "s", "m", "l", "xl", "xxl")] + ["semantic.radius.base"])
    lack = [p for p in need if p not in flat]
    if lack:
        raise DesignSystemError(f"faltan tokens: {', '.join(lack[:4])}")
    colors = {c: _resolve_alias(flat, f"semantic.color.{c}")["hex"] for c in COLORS}
    bad = contrast_problems(colors)
    if bad:
        raise DesignSystemError("contraste insuficiente: " + "; ".join(bad[:3]))
    return doc


def contrast_problems(colors: dict) -> list[str]:
    out = [f"{a} sobre {b} {contrast(colors[a], colors[b]):.2f}:1 (mínimo {AA})" for a, b in TEXT_PAIRS if contrast(colors[a], colors[b]) < AA]
    return out + [f"chart-{i} sobre background {contrast(colors[f'chart-{i}'], colors['background']):.2f}:1 (mínimo {AA_GRAPHIC})"
                  for i in range(1, 7) if contrast(colors[f"chart-{i}"], colors["background"]) < AA_GRAPHIC]


@lru_cache(maxsize=16)
def _theme(tid: str) -> dict:
    if tid not in THEME_IDS:
        raise DesignSystemError(f"tema desconocido «{str(tid)[:40]}» (hay: {', '.join(THEME_IDS)})")
    try:
        return validate_theme(json.loads((themes_dir() / f"{tid}.json").read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise DesignSystemError(f"no se pudo leer el tema «{tid}»: {type(exc).__name__}") from exc


def rules() -> str:
    """DESIGN.md: las reglas que se dan al modelo al planificar y al revisar."""
    return (themes_dir() / "DESIGN.md").read_text(encoding="utf-8")


# ── estilo resuelto ───────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Style:
    theme: str
    name: str
    colors: dict[str, str]
    fonts: dict[str, tuple[str, str]]                 # rol → (familia local, genérica)
    sizes: dict[str, float]                           # px
    space: dict[str, float]
    radius: float
    brand: str | None = None
    logo: str | None = None
    warnings: tuple[str, ...] = field(default=())

    @property
    def dark(self) -> bool:
        return contrast(self.colors["background"], "#000000") < contrast(self.colors["background"], "#ffffff")

    def charts(self) -> list[str]:
        return [self.colors[f"chart-{i}"] for i in range(1, 7)]


def _base(tid: str) -> Style:
    doc = _theme(tid)
    flat = flatten(doc)
    get = lambda p: _resolve_alias(flat, "semantic." + p)          # noqa: E731
    return Style(theme=tid, name=doc["$extensions"]["app.andromeda"]["name"], colors={c: get(f"color.{c}")["hex"] for c in COLORS},
                 fonts={r: tuple(get(f"font.{r}")[:2]) for r in ("heading", "body", "mono")}, sizes={t: float(get(f"text.{t}")["value"]) for t in TEXT_SIZES},
                 space={s: float(get(f"space.{s}")["value"]) for s in ("xs", "s", "m", "l", "xl", "xxl")}, radius=float(get("radius.base")["value"]))


def overlay(st: Style, colors: dict, fonts: dict, *, brand: str | None = None, logo: str | None = None) -> Style:
    """Pone colores y fuentes encima. Lo que depende de ellos se RECALCULA (texto sobre el primario, superficies, borde): una marca oscura
    sobre un tema claro no deja un panel blanco con letra blanca."""
    c = dict(st.colors)
    given = {k: hex6(v) for k, v in colors.items() if k in c and hex6(v)}
    c.update(given)
    if {"background", "text"} & set(given):
        for k, t in (("surface", 0.06), ("border", 0.2)):
            if k not in given:
                c[k] = mix(c["background"], c["text"], t)
        if "muted" not in given:
            c["muted"] = next((m for t in (0.35, 0.25, 0.15, 0) if contrast(m := mix(c["text"], c["background"], t), c["surface"]) >= AA
                               and contrast(m, c["background"]) >= AA), c["text"])
    for k in ("primary", "accent"):
        if k in given and f"on-{k}" not in given:
            c[f"on-{k}"] = readable_on(c[k])
    if "primary" in given and "chart-1" not in given:
        c["chart-1"] = c["primary"]
    if "accent" in given and "chart-2" not in given:
        c["chart-2"] = c["accent"]
    f = {**st.fonts, **{r: (v, _FALLBACK[v]) for r, v in fonts.items() if r in st.fonts and v in _FALLBACK}}
    return Style(st.theme, st.name, c, f, st.sizes, st.space, st.radius, brand or st.brand, logo or st.logo, tuple(contrast_problems(c)))


def resolve(theme: str | None = None, brand: dict | None = None, tokens: dict | None = None) -> Style:
    """Tema ← marca ← tokens del proyecto o de la petición (`--primary`, `--text`…): gana lo más concreto."""
    b = validate_brand(brand) if brand else None
    st = _base(theme or (b or {}).get("theme") or DEFAULT_THEME)
    if b:
        st = overlay(st, b["colors"], b["fonts"], brand=b["name"], logo=b.get("logo"))
    if tokens:
        st = overlay(st, {str(k).removeprefix("--"): v for k, v in tokens.items()}, {})
    return st


def to_content(st: Style) -> dict:
    """El estilo que se guarda DENTRO del artefacto: valores, no una referencia a la marca (si se borra, el documento no cambia)."""
    c = st.colors
    return {"system": st.theme, **{k: c[k] for k in ("primary", "background", "text", "accent", "surface", "muted")},
            "font_heading": st.fonts["heading"][0], "font_body": st.fonts["body"][0]}


def from_content(theme: dict | None) -> Style | None:
    """El `Style` de un artefacto, o None si no usa un tema curado (entonces mandan las rutas de siempre)."""
    if not isinstance(theme, dict) or theme.get("system") not in THEME_IDS:
        return None
    return overlay(_base(theme["system"]), theme, {"heading": theme.get("font_heading"), "body": theme.get("font_body")})


def check_content(theme) -> dict:
    """El `theme` de un artefacto que llega de fuera: reconocible y pequeño, o ValueError."""
    if from_content(theme) is None or len(theme) > 20 or any(not isinstance(v, str) or len(v) > 80 for v in theme.values()):
        raise ValueError("«theme» no es un estilo de Andromeda")
    return theme


def catalog() -> list[dict]:
    out = []
    for t in THEME_IDS:
        st = _base(t)
        out.append({"id": t, "name": st.name, "dark": st.dark, "description": _theme(t).get("$description", ""), "colors": st.colors,
                    "fonts": {r: list(f) for r, f in st.fonts.items()}, "radius": st.radius})
    return out


# ── compiladores ──────────────────────────────────────────────────────────────────────────────
def css_tokens(st: Style) -> dict[str, str]:
    """Variables CSS. Incluye las tres que ya usaban los diseños (`--primary`, `--background`, `--text`)."""
    out = {f"--{k}": v for k, v in st.colors.items()}
    out |= {f"--font-{r}": f"{f}, {g}" for r, (f, g) in st.fonts.items()}
    out |= {f"--size-{k}": f"{v:g}px" for k, v in st.sizes.items()} | {f"--space-{k}": f"{v:g}px" for k, v in st.space.items()}
    return out | {"--radius": f"{st.radius:g}px"}


def to_css(st: Style, selector: str = ":root") -> str:
    return selector + "{" + ";".join(f"{k}:{v}" for k, v in css_tokens(st).items()) + "}"


def typst_fonts(st: Style, role: str) -> tuple[str, ...]:
    fam, gen = st.fonts[role]
    return (fam, *_TYPST[gen if gen in _TYPST else "sans-serif"])


def to_typst(st: Style) -> str:
    """Cabecera Typst: diccionario `ds` (colores), fuentes, tamaños y reglas base."""
    def fonts(r):
        return "(" + ", ".join(json.dumps(f) for f in typst_fonts(st, r)) + ",)"
    pt = lambda px: f"{px * 0.75:g}pt"                           # noqa: E731
    lines = ["#let ds = (" + ", ".join(f'"{k}": rgb("{v}")' for k, v in st.colors.items()) + ")",
             *(f"#let font-{r} = {fonts(r)}" for r in ("heading", "body", "mono")),
             "#let sizes = (" + ", ".join(f"{k}: {pt(v)}" for k, v in st.sizes.items()) + ")",
             f"#let radius = {pt(st.radius)}",
             '#set text(font: font-body, size: sizes.body, fill: ds.at("text"), fallback: true)',
             '#show heading: set text(font: font-heading, fill: ds.at("text"))',
             '#show raw: set text(font: font-mono)',
             '#show link: set text(fill: ds.at("primary"))']
    return "\n".join(lines) + "\n"


def to_svg_css(st: Style) -> str:
    """Clases para SVG: `ds-fill-primary`, `ds-stroke-border`, `ds-text`… con valores ya resueltos (un SVG suelto no hereda variables)."""
    r = [f".ds-fill-{k}{{fill:{v}}}.ds-stroke-{k}{{stroke:{v}}}" for k, v in st.colors.items()]
    r += [f".ds-{role}{{font-family:{f},{g}}}" for role, (f, g) in st.fonts.items()]
    r += [f".ds-size-{k}{{font-size:{v:g}px}}" for k, v in st.sizes.items()]
    return "".join(r)


def office_font(st: Style, role: str) -> str:
    """Fuente que existe en Word, PowerPoint y Excel de los tres sistemas."""
    fam, gen = st.fonts[role]
    return {"Helvetica": "Arial", "Menlo": "Courier New", "Palatino": "Palatino Linotype"}.get(fam, fam if fam in FONTS else "Georgia" if gen == "serif" else "Arial")


def to_office(st: Style) -> dict:
    """Paleta de tema OOXML (dk/lt/accent) y estilos de tabla para python-pptx, python-docx y openpyxl. Colores RRGGBB sin «#»."""
    c = {k: v[1:].upper() for k, v in st.colors.items()}
    ch = [x[1:].upper() for x in st.charts()]
    # Por norma lt1/dk1 son claro/oscuro; en un tema oscuro el fondo ES el oscuro y el patrón se encarga de cruzarlos.
    lt, dk = (c["text"], c["background"]) if st.dark else (c["background"], c["text"])
    lt2, dk2 = (c["muted"], c["surface"]) if st.dark else (c["surface"], c["muted"])
    return {"scheme": {"dk1": dk, "lt1": lt, "dk2": dk2, "lt2": lt2, **{f"accent{i}": ch[i - 1] for i in range(1, 7)}, "hlink": c["primary"], "folHlink": c["accent"]},
            "fonts": {r: office_font(st, r) for r in ("heading", "body", "mono")}, "charts": ch, "dark": st.dark,
            "table": {"header_fill": c["primary"], "header_text": c["on-primary"], "band_fill": c["surface"], "border": c["border"], "text": c["text"]},
            "colors": c}


# ── BrandKit ──────────────────────────────────────────────────────────────────────────────────
_BRAND_COLORS = ("primary", "accent", "background", "text")


def validate_brand(b) -> dict:
    """{name, theme, colors{primary,accent,background,text}, fonts{heading,body}, logo?}. Se rechaza lo que no vale; no se corrige en silencio."""
    if not isinstance(b, dict):
        raise DesignSystemError("una marca es un objeto {name, theme, colors, fonts, logo}")
    b = {k: v for k, v in b.items() if k not in ("id", "revision", "updated", "schema")}
    extra = set(b) - {"name", "theme", "colors", "fonts", "logo"}
    if extra:
        raise DesignSystemError(f"campos no admitidos: {', '.join(sorted(map(str, extra)))[:80]}")
    name = " ".join(str(b.get("name") or "").split())
    if not name or len(name) > 60 or any(ord(ch) < 32 for ch in name):
        raise DesignSystemError("la marca necesita un nombre de 1 a 60 caracteres")
    theme = b.get("theme") or DEFAULT_THEME
    if theme not in THEME_IDS:
        raise DesignSystemError(f"tema desconocido «{str(theme)[:40]}»")
    colors, fonts = b.get("colors") or {}, b.get("fonts") or {}
    if not isinstance(colors, dict) or not isinstance(fonts, dict):
        raise DesignSystemError("«colors» y «fonts» son objetos")
    out: dict = {"name": name, "theme": theme, "colors": {}, "fonts": {}}
    for k, v in colors.items():
        if k not in _BRAND_COLORS or hex6(v) is None:
            raise DesignSystemError(f"color «{str(k)[:20]}» no válido (usa {', '.join(_BRAND_COLORS)} en #rrggbb)")
        out["colors"][k] = hex6(v)
    for k, v in fonts.items():
        if k not in ("heading", "body") or v not in FONTS:
            raise DesignSystemError(f"fuente «{str(v)[:30]}» no admitida (usa {', '.join(FONTS)})")
        out["fonts"][k] = v
    logo = b.get("logo")
    if logo:
        if not isinstance(logo, str) or not LOGO.match(logo) or len(logo) > MAX_LOGO_BYTES * 4 // 3 + 64:
            raise DesignSystemError(f"logo: solo PNG, JPEG o WebP incrustado de ≤ {MAX_LOGO_BYTES // 1000} KB")
        out["logo"] = logo
    st = overlay(_base(theme), out["colors"], out["fonts"])
    problems = [p for p in contrast_problems(st.colors) if p.startswith(("text ", "on-"))]
    if problems:
        raise DesignSystemError("la marca no se leería: " + "; ".join(problems[:2]))
    return out


class BrandStore:
    """Marcas guardadas en `<datos>/brand/`. Escritura atómica y control optimista por revisión."""

    def __init__(self, data_dir):
        self.root = Path(data_dir) / "brand"

    def _file(self, bid: str) -> Path:
        if not isinstance(bid, str) or not _BRAND_ID.match(bid):
            raise DesignSystemError("id de marca no válido")
        return self.root / f"{bid}.json"

    def get(self, bid: str) -> dict:
        try:
            d = json.loads(self._file(bid).read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise DesignSystemError(f"la marca «{bid}» no existe") from exc
        except (OSError, ValueError) as exc:
            raise DesignSystemError(f"la marca «{bid}» está dañada") from exc
        return {**validate_brand(d), "id": bid, "revision": int(d.get("revision", 1)), "updated": d.get("updated")}

    def list(self) -> list[dict]:
        out = []
        for f in sorted(self.root.glob("*.json")) if self.root.is_dir() else []:
            if _BRAND_ID.match(f.stem):
                try:
                    out.append(self.get(f.stem))
                except DesignSystemError:
                    continue                                       # una marca dañada no deja sin las demás
        return sorted(out, key=lambda b: b["name"].casefold())

    def put(self, brand: dict, bid: str | None = None, revision: int | None = None) -> dict:
        from app.data.version_store import atomic_write
        clean = validate_brand(brand)
        with _lock:
            if bid is None:
                import unicodedata
                base = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", clean["name"]).encode("ascii", "ignore").decode().lower()).strip("-")[:32] or "marca"
                bid, n = base, 2
                while self._file(bid).exists():
                    bid, n = f"{base}-{n}", n + 1
                if len(list(self.root.glob("*.json"))) >= MAX_BRANDS:
                    raise DesignSystemError(f"como mucho {MAX_BRANDS} marcas")
                rev = 0
            else:
                rev = self.get(bid)["revision"]
                if revision is not None and revision != rev:
                    raise DesignSystemError(f"conflicto: la revisión actual es {rev}")
            row = {"schema": 1, **clean, "revision": rev + 1, "updated": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
            self.root.mkdir(parents=True, exist_ok=True)
            atomic_write(self._file(bid), json.dumps(row, ensure_ascii=False, indent=1).encode("utf-8"))
            return self.get(bid)

    def delete(self, bid: str) -> None:
        self.get(bid)
        self._file(bid).unlink()
