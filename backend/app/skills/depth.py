"""skills/depth.py — Profundidad de una skill según el modelo activo y la potencia elegida (15-dic).

Idea (petición de Pau, «como Opus en high o Sonnet en low»): la MISMA skill entra más corta con un modelo pequeño o con potencia
«Rápido» y más completa con un modelo grande o con potencia «Máximo». No cambia el modelo ni sus opciones: solo qué parte del cuerpo
de la skill entra al activarse.

Formato (opcional; una skill sin estas secciones entra igual que siempre, en los tres niveles):
  ## Versión compacta   → SOLO para el nivel «compacto»: sustituye al procedimiento y al ejemplo. Se conservan las secciones de
                          plantilla («Cuándo no usarla», «Formato de salida», «Verificación», «Recuperación de errores»).
  ## Ampliación         → SOLO para el nivel «completo»: casos difíciles, comprobaciones extra, variantes.

Nivel = base por tamaño del modelo ± ajuste por potencia:
  · base: el tamaño DECLARADO en el nombre del modelo (etiqueta «…:4b», «…:30b-a3b», «…:e2b»). Umbrales declarados aquí
    (no medidos): ≤ 8 B → compacto; ≤ 20 B → estándar; > 20 B → completo. Sin tamaño en el nombre → estándar.
  · potencia (selector de la interfaz): low («Rápido») baja un nivel; ultra («Máximo») sube uno; mid y high no cambian.
"""
from __future__ import annotations

import re

NIVELES = ("compacto", "estandar", "completo")
COMPACTA = "Versión compacta"
AMPLIACION = "Ampliación"
PLANTILLA = ("Cuándo no usarla", "Formato de salida", "Verificación")
CONSERVADAS = (*PLANTILLA, "Recuperación de errores")          # 1.2: lo que el nivel compacto no pierde
UMBRAL_COMPACTO_B, UMBRAL_ESTANDAR_B = 8.0, 20.0        # declarados (ver docstring); el ajuste fino va por potencia
_AJUSTE = {"low": -1, "ultra": 1}
_TAM = re.compile(r"(?:^|[:\-_/])e?(\d+(?:\.\d+)?)b(?![a-z0-9])")
_H2 = re.compile(r"(?m)^## +(.+?)\s*$")


def params_b(model: str | None) -> float | None:
    """Tamaño en miles de millones que DECLARA el nombre del modelo, o None. En MoE («30b-a3b») cuenta el total."""
    m = str(model or "").strip().lower()
    tag = m.split(":", 1)[1] if ":" in m else m
    hit = _TAM.search(":" + tag)
    return float(hit.group(1)) if hit else None


def level_for(model: str | None = None, power: str | None = None) -> str:
    p = params_b(model)
    base = 1 if p is None else (0 if p <= UMBRAL_COMPACTO_B else 1 if p <= UMBRAL_ESTANDAR_B else 2)
    i = base + _AJUSTE.get(str(power or "").strip().lower(), 0)
    return NIVELES[max(0, min(len(NIVELES) - 1, i))]


def _secciones(body: str) -> tuple[str, list[tuple[str, str]]]:
    """(preámbulo, [(título, bloque completo con su cabecera)])."""
    marcas = list(_H2.finditer(body))
    if not marcas:
        return body, []
    pre = body[:marcas[0].start()]
    out = []
    for i, mt in enumerate(marcas):
        fin = marcas[i + 1].start() if i + 1 < len(marcas) else len(body)
        out.append((mt.group(1).strip(), body[mt.start():fin]))
    return pre, out


def has_levels(body: str) -> bool:
    _pre, secs = _secciones(body or "")
    return any(t in (COMPACTA, AMPLIACION) for t, _ in secs)


def select_body(body: str, level: str) -> str:
    """Cuerpo de la skill para ese nivel. Sin secciones de nivel, el cuerpo tal cual."""
    body = body or ""
    pre, secs = _secciones(body)
    titulos = {t for t, _ in secs}
    if COMPACTA not in titulos and AMPLIACION not in titulos:
        return body
    if level == "compacto" and COMPACTA in titulos:
        compacta = next(b for t, b in secs if t == COMPACTA)
        cuerpo = _H2.sub("", compacta, count=1).strip("\n")
        resto = [b for t, b in secs if t in CONSERVADAS]
        return "\n\n".join([cuerpo.strip(), *[b.strip() for b in resto]]).strip() + "\n"
    quitar = {COMPACTA} | (set() if level == "completo" else {AMPLIACION})
    return (pre + "".join(b for t, b in secs if t not in quitar)).rstrip() + "\n"


def largest(body: str) -> str:
    """La variante más larga (para el presupuesto del linter): la completa o la compacta, la que pese más."""
    if not has_levels(body):
        return body
    return max((select_body(body, n) for n in NIVELES), key=len)
