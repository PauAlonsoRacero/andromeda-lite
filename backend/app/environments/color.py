"""color.py — color y contraste WCAG 2.x. Única implementación: la usan los temas, DesignGuard y las comprobaciones de artefactos."""
from __future__ import annotations

import re

_HEX6 = re.compile(r"^#[0-9a-fA-F]{6}$")
_HEX3 = re.compile(r"^#([0-9a-fA-F])([0-9a-fA-F])([0-9a-fA-F])$")


def hex6(v) -> str | None:
    """#rgb o #rrggbb → #rrggbb en minúsculas; None si no es un color simple."""
    v = str(v or "").strip()
    if _HEX6.match(v):
        return v.lower()
    m = _HEX3.match(v)
    return ("#" + "".join(c * 2 for c in m.groups())).lower() if m else None


def rgb(h: str) -> tuple[int, int, int]:
    c = hex6(h)
    if c is None:
        raise ValueError(f"color no válido «{str(h)[:20]}»")
    return int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)


def to_hex(c) -> str:
    return "#" + "".join(f"{max(0, min(255, round(x))):02x}" for x in c[:3])


def luminance(c) -> float:
    r, g, b = rgb(c) if isinstance(c, str) else c[:3]
    v = [x / 255 for x in (r, g, b)]
    v = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in v]
    return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]


def contrast(a, b) -> float:
    """Relación de contraste SIN redondear: 4,496 no llega a 4,5."""
    x, y = sorted((luminance(a), luminance(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def mix(a: str, b: str, t: float) -> str:
    """Mezcla lineal en sRGB: 0 = a, 1 = b."""
    return to_hex([x + (y - x) * t for x, y in zip(rgb(a), rgb(b), strict=True)])


def readable_on(bg: str, *candidates: str) -> str:
    """El candidato que mejor se lee sobre `bg` (blanco y casi negro si no se dan)."""
    return max(candidates or ("#ffffff", "#111111"), key=lambda c: contrast(c, bg))
