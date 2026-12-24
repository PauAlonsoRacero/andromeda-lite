"""Re-muestrea las rampas de degradado de bgstyles.css a 32 paradas con una curva suave (W2: bandas de Mach).

Un degradado de 12 paradas lineales tiene un quiebre de pendiente en cada parada y el ojo lo ve como una línea. Aquí cada rampa
(≥ 9 paradas rgba, mismo color) se reconstruye como gaussiana truncada si encaja con los datos (error < 0,004 de alfa) o, si no
(anillos, ondas), con interpolación monótona cúbica (PCHIP, sin sobreoscilaciones, sin dependencias), a 32 paradas entre su primera y última posición. Idempotente: una rampa que ya tiene 32 paradas no se toca.
Uso: python3 scripts/design/suavizar_rampas_bg.py [--css RUTA] [--dry]   (imprime el mayor cambio de pendiente antes y después)
bgstyles.css es un archivo generado por un script externo (scratchpad/gen/genbg.py, no está en el repo): este script es el
paso que hay que aplicar tras regenerarlo, o conservar el resultado en el CSS.
"""
from __future__ import annotations

import argparse
import math
import re
from pathlib import Path

PARADAS = 32
STOP = re.compile(r"(rgba\((?:var\([^)]*\)|[^()])*\)|transparent)\s+([\d.]+)%")
ROOT = Path(__file__).resolve().parents[2]


def _gradientes(s: str):
    for m in re.finditer(r"(?:radial|linear|conic)-gradient\(", s):
        i, d = m.end(), 1
        while d:
            d += (s[i] == "(") - (s[i] == ")")
            i += 1
        yield m.end(), i - 1


def _alfa(token: str) -> float:
    return 0.0 if token == "transparent" else float(token.rsplit(",", 1)[1].rstrip(") "))


def _pchip(xs: list[float], ys: list[float]):
    n = len(xs)
    h = [xs[i + 1] - xs[i] for i in range(n - 1)]
    d = [(ys[i + 1] - ys[i]) / h[i] for i in range(n - 1)]
    m = [0.0] * n
    for i in range(1, n - 1):
        if d[i - 1] * d[i] > 0:
            w1, w2 = 2 * h[i] + h[i - 1], h[i] + 2 * h[i - 1]
            m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])
    for i, idx in ((0, 0), (n - 1, n - 2)):
        m[i] = d[idx]
        if i == 0 and n > 2:
            m[0] = ((2 * h[0] + h[1]) * d[0] - h[0] * d[1]) / (h[0] + h[1])
        elif n > 2:
            m[-1] = ((2 * h[-1] + h[-2]) * d[-1] - h[-1] * d[-2]) / (h[-1] + h[-2])
        if m[i] * d[idx] <= 0:
            m[i] = 0.0

    def f(x: float) -> float:
        k = max(0, min(n - 2, next((j for j in range(n - 1) if xs[j] <= x <= xs[j + 1]), n - 2)))
        t = (x - xs[k]) / h[k]
        h00, h10, h01, h11 = 2 * t**3 - 3 * t**2 + 1, t**3 - 2 * t**2 + t, -2 * t**3 + 3 * t**2, t**3 - t**2
        return max(0.0, h00 * ys[k] + h10 * h[k] * m[k] + h01 * ys[k + 1] + h11 * h[k] * m[k + 1])
    return f


def _gauss(xs: list[float], ys: list[float]):
    """Si la rampa es una gaussiana truncada A·(g(r)-g(1))/(1-g(1)), g=exp(-k r²), devuelve su función; si no, None.

    Es lo que generan las rampas de focos, bandas y olas: reconstruirla con la fórmula (no interpolando 12 puntos) da una curva sin
    quiebres en las paradas antiguas. Se acepta solo si el error máximo frente a los valores originales es < 0,004 de alfa.
    """
    a0, x0, x1 = ys[0], xs[0], xs[-1]
    if a0 <= 0 or ys[-1] > 1e-9 or any(b > a + 1e-9 for a, b in zip(ys, ys[1:], strict=False)):
        return None

    def modelo(k: float):
        g1 = math.exp(-k)
        return lambda x: max(0.0, a0 * (math.exp(-k * ((x - x0) / (x1 - x0)) ** 2) - g1) / (1 - g1))
    mejor = min(((max(abs(modelo(k)(x) - y) for x, y in zip(xs, ys, strict=False)), k) for k in [0.5 + 0.01 * i for i in range(1500)]))
    return modelo(mejor[1]) if mejor[0] < 0.004 else None


def quiebre(pts: list[tuple[float, float]]) -> float:
    """Mayor cambio de pendiente (alfa por unidad de radio normalizado 0..1) entre tramos contiguos."""
    sl = [(b[1] - a[1]) / ((b[0] - a[0]) / 100) for a, b in zip(pts, pts[1:], strict=False) if b[0] > a[0]]
    return max((abs(b - a) for a, b in zip(sl, sl[1:], strict=False)), default=0.0)


def procesar(css: str) -> tuple[str, dict]:
    out, pos, antes, despues, n = [], 0, 0.0, 0.0, 0
    for ini, fin in _gradientes(css):
        cuerpo = css[ini:fin]
        paradas = [(m.group(1), float(m.group(2)), m.start(), m.end()) for m in STOP.finditer(cuerpo)]
        colores = [p for p in paradas if p[0] != "transparent"]
        if len(paradas) < 9 or len(paradas) >= PARADAS or not colores or not all("," in p[0] for p in colores):
            continue
        xs = [p[1] for p in paradas]
        ys = [_alfa(p[0]) for p in paradas]
        if any(b <= a for a, b in zip(xs, xs[1:], strict=False)):
            continue
        plantilla = colores[0][0].rsplit(",", 1)[0]                  # «rgba(var(--orb-1, 240,121,95)»
        f = _gauss(xs, ys) or _pchip(xs, ys)
        nuevas = [(xs[0] + (xs[-1] - xs[0]) * i / (PARADAS - 1)) for i in range(PARADAS)]
        txt = []
        for x in nuevas:
            a = f(x)
            txt.append("transparent %.2f%%" % x if a < 0.0005 else "%s,%.4f) %.2f%%" % (plantilla, a, x))
        antes = max(antes, quiebre(list(zip(xs, ys, strict=False))))
        despues = max(despues, quiebre([(x, f(x)) for x in nuevas]))
        out.append(css[pos:ini + paradas[0][2]])
        out.append(", ".join(txt))
        pos = ini + paradas[-1][3]
        n += 1
    out.append(css[pos:])
    return "".join(out), {"rampas": n, "quiebre_antes": round(antes, 3), "quiebre_despues": round(despues, 3)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--css", default=str(ROOT / "frontend/src/styles/bgstyles.css"))
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    ruta = Path(a.css)
    css = ruta.read_text(encoding="utf-8")
    nuevo, info = procesar(css)
    print(info, f"· CSS {len(css)} → {len(nuevo)} bytes", "(no se escribe)" if a.dry else "")
    if not a.dry and nuevo != css:
        ruta.write_text(nuevo, encoding="utf-8")
    assert not math.isnan(info["quiebre_despues"])


if __name__ == "__main__":
    main()
