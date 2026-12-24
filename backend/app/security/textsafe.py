"""core/textsafe.py — saneado de caracteres invisibles y bidireccionales (AND-212).

Texto que llega de fuera (documentos ingeridos, resultados de herramientas, skills importadas) puede llevar instrucciones que el
usuario no ve: ancho cero, caracteres de etiqueta (U+E0000), controles bidi («Trojan Source»), radicales Kangxi o letras de ancho
completo que «se leen» como otra cosa. `sanitize` devuelve el texto normalizado PARA EL MODELO, conserva el original PARA MOSTRAR
y dice dónde difiere lo visible de lo normalizado.

Reglas:
  · NFKC por tramos; se conservan «ª» y «º» (NFKC los cambia por «a»/«o» y rompería «nº», «1º»). Acentos, ñ, ç y emojis intactos.
  · Se eliminan: ancho cero (U+200B, U+2060-2064, U+FEFF, U+180E, U+00AD…), caracteres de etiqueta (salvo la secuencia de bandera
    de subdivisión 🏴 + etiquetas + U+E007F) y controles bidi.
  · U+200D (ZWJ) solo se conserva entre pictogramas (emoji compuestos) o junto a letras de escrituras que lo usan; U+200C (ZWNJ)
    solo junto a letras árabes/persas/indias.
  · Política RTL por contexto: si el texto tiene letras RTL (árabe, hebreo…), se conservan LRM/RLM/ALM y los aislamientos balanceados
    (U+2066-2069); los controles de incrustación/anulación (U+202A-202E) se eliminan SIEMPRE (son los de «Trojan Source»).
    Fuera de un contexto RTL se eliminan todos los controles bidi.
  · `suspicious`: hay ocultos/bidi eliminados o NFKC cambió caracteres de rangos de evasión (Kangxi, ancho completo, alfanuméricos
    matemáticos…). Solo entonces `marked()` antepone el aviso; un «…» o un «²» normales no hacen ruido.
No detecta paráfrasis ni homoglifos entre alfabetos (cirílico «а» por latino «a»): eso es otra comprobación.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

_KEEP_NFKC = "ªº"
_ZERO_WIDTH = frozenset("\u200b\u2060\u2061\u2062\u2063\u2064\ufeff\u180e\u00ad\u034f\u115f\u1160\u3164\uffa0")  # nosec B613 — detector
_BIDI_EMBED = frozenset("\u202a\u202b\u202c\u202d\u202e")            # incrustación / anulación: siempre fuera  # nosec B613
_BIDI_MARKS = frozenset("\u200e\u200f\u061c")                         # LRM, RLM, ALM: solo en contexto RTL  # nosec B613
_BIDI_ISOLATE_OPEN = frozenset("\u2066\u2067\u2068")  # nosec B613
_BIDI_ISOLATE_CLOSE = "\u2069"  # nosec B613
_ZWNJ, _ZWJ = "\u200c", "\u200d"
_TAG_LO, _TAG_HI, _TAG_END = 0xE0000, 0xE007F, 0xE007F
_BLACK_FLAG = "\U0001F3F4"
_EVASION = ((0x2E80, 0x2EFF), (0x2F00, 0x2FDF), (0x3000, 0x303F), (0xF900, 0xFAFF), (0xFF00, 0xFFEF), (0x2460, 0x24FF),
            (0x1D400, 0x1D7FF), (0x1F100, 0x1F1FF), (0xFB00, 0xFB4F))
_RTL_RX = re.compile("[֐-ࣿיִ-﷿ﹰ-﻿\U00010800-\U00010fff\U0001e800-\U0001efff]")
_JOINING = re.compile("[؀-ۿݐ-ݿࢠ-ࣿऀ-෿ﭐ-﷿ﹰ-﻿]")


def _pictographic(ch: str) -> bool:
    o = ord(ch)
    return (0x1F000 <= o <= 0x1FAFF or 0x2190 <= o <= 0x2BFF or 0x2600 <= o <= 0x27BF or o in (0x2764, 0x2640, 0x2642, 0x2695, 0x2696, 0x2708)
            or ch in ("️", "⃣") or 0x1F3FB <= o <= 0x1F3FF)


@dataclass
class SanitizeResult:
    text: str                                   # para el modelo / el índice
    original: str                               # para mostrar al usuario (intacto)
    removed: dict = field(default_factory=dict)  # clase → recuento: zero_width, bidi, tag, zwj, zwnj
    folded: int = 0                             # caracteres que NFKC cambió
    folded_evasion: int = 0                     # … de ellos, de rangos de evasión
    rtl_context: bool = False
    marks: list = field(default_factory=list)   # [{"pos": int, "kind": str, "cp": "U+200B"}] (pos sobre el ORIGINAL; -1 = plegado)

    @property
    def changed(self) -> bool:
        return self.text != self.original

    @property
    def suspicious(self) -> bool:
        return bool(self.removed) or self.folded_evasion > 0

    def marked(self) -> str:
        """Texto normalizado con un aviso delante si lo visible y lo normalizado difieren de forma sospechosa."""
        if not self.suspicious:
            return self.text
        n = sum(self.removed.values())
        return f"[AVISO: contenido normalizado; {n} carácter(es) oculto(s)/bidi eliminados y {self.folded_evasion} plegados]\n{self.text}"

    def summary(self) -> dict:
        return {"changed": self.changed, "suspicious": self.suspicious, "removed": dict(self.removed), "folded": self.folded,
                "folded_evasion": self.folded_evasion, "rtl_context": self.rtl_context, "marks": self.marks[:50]}


def _nfkc(text: str) -> str:
    out, seg = [], []
    for ch in text:
        if ch in _KEEP_NFKC:
            out.append(unicodedata.normalize("NFKC", "".join(seg)))
            out.append(ch)
            seg = []
        else:
            seg.append(ch)
    out.append(unicodedata.normalize("NFKC", "".join(seg)))
    return "".join(out)


def sanitize(text: str, *, rtl: bool | None = None) -> SanitizeResult:
    """`rtl=None` → se decide por el contenido (hay letras RTL); True/False fuerza la política."""
    original = text if isinstance(text, str) else ("" if text is None else str(text))
    ctx = bool(_RTL_RX.search(original)) if rtl is None else bool(rtl)
    res = SanitizeResult(text=original, original=original, rtl_context=ctx)
    if not original:
        return res
    n = len(original)
    keep: list[str] = []
    abiertos = 0
    i = 0
    while i < n:
        ch = original[i]
        o = ord(ch)
        kind = None
        if ch in _ZERO_WIDTH:
            kind = "zero_width"
        elif ch in _BIDI_EMBED:
            kind = "bidi"
        elif ch in _BIDI_MARKS:
            kind = None if ctx else "bidi"
        elif ch in _BIDI_ISOLATE_OPEN:
            if ctx and abiertos < 8:
                abiertos += 1
            else:
                kind = "bidi"
        elif ch == _BIDI_ISOLATE_CLOSE:
            if ctx and abiertos > 0:
                abiertos -= 1
            else:
                kind = "bidi"
        elif ch == _ZWJ:
            ant = original[i - 1] if i else ""
            sig = original[i + 1] if i + 1 < n else ""
            if not ((ant and sig and _pictographic(ant) and _pictographic(sig)) or (ant and _JOINING.match(ant))):
                kind = "zwj"
        elif ch == _ZWNJ:
            ant = original[i - 1] if i else ""
            sig = original[i + 1] if i + 1 < n else ""
            if not ((ant and _JOINING.match(ant)) or (sig and _JOINING.match(sig))):
                kind = "zwnj"
        elif _TAG_LO <= o <= _TAG_HI:
            j = i
            while j < n and _TAG_LO <= ord(original[j]) <= _TAG_HI:
                j += 1
            if i > 0 and original[i - 1] == _BLACK_FLAG and ord(original[j - 1]) == _TAG_END and j - i > 2:
                keep.append(original[i:j])          # bandera de subdivisión legítima (🏴 + etiquetas + cancelación)
                i = j
                continue
            kind = "tag"
        if kind:
            res.removed[kind] = res.removed.get(kind, 0) + 1
            if len(res.marks) < 200:
                res.marks.append({"pos": i, "kind": kind, "cp": f"U+{o:04X}"})
        else:
            keep.append(ch)
        i += 1
    limpio = "".join(keep)
    plegado = _nfkc(limpio)
    if plegado != limpio:
        for ch in limpio:
            if ch not in _KEEP_NFKC and unicodedata.normalize("NFKC", ch) != ch:
                res.folded += 1
                if any(a <= ord(ch) <= b for a, b in _EVASION):
                    res.folded_evasion += 1
                    if len(res.marks) < 200:
                        res.marks.append({"pos": -1, "kind": "fold", "cp": f"U+{ord(ch):04X}"})
    res.text = plegado
    return res


def clean(text: str) -> str:
    return sanitize(text).text


def has_hidden(text: str) -> bool:
    return sanitize(text).suspicious
