"""Mide el corte duro del tema de olas en Chromium con el CSS REAL de la app (frontend/src/styles/bgstyles.css).

Uso: python3 scripts/qa/medir_olas_chromium.py [--css RUTA] [--olas 3 4] [--tema oscuro claro] [--instantes 24] [--guardar DIR]
Para cada combinación pausa las animaciones en `instantes` momentos distintos, captura y calcula el mayor salto entre filas
contiguas (medir_bandas.salto_vertical). Liso < 3 · corte > 10. Requiere playwright (Chromium) y Pillow. Solo lectura.
"""
from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from medir_bandas import salto_vertical  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


def pagina(css: str, n: int, claro: bool) -> str:
    olas = "".join(f'<div class="bg-wave bg-wave-{i}"></div>' for i in range(1, n + 1))
    fondo = "#f4f4f6" if claro else "#14141c"
    return (f"<!doctype html><html><head><meta charset=utf-8><style>html,body{{margin:0;height:100%;background:{fondo}}}"
            f":root{{--orb-intensity:.8}}{css}</style></head><body class='{'theme-light' if claro else ''}'>"
            f'<div class="bg-waves" data-count="{n}" style="--wave-h:55%">{olas}</div></body></html>')


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--css", default=str(ROOT / "frontend/src/styles/bgstyles.css"))
    ap.add_argument("--olas", nargs="+", type=int, default=[3, 4])
    ap.add_argument("--tema", nargs="+", default=["oscuro", "claro"])
    ap.add_argument("--instantes", type=int, default=24)
    ap.add_argument("--guardar")
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright
    css = Path(a.css).read_text(encoding="utf-8")
    peor_global = 0.0
    with sync_playwright() as p:
        nav = p.chromium.launch()
        pg = nav.new_page(viewport={"width": 1352, "height": 780})
        for n in a.olas:
            for tema in a.tema:
                pg.set_content(pagina(css, n, tema == "claro"))
                peor, donde = 0.0, None
                for k in range(a.instantes):
                    t = k * 130 / a.instantes                      # los ciclos duran 41-130 s: se barre un periodo largo
                    pg.evaluate("t => document.querySelectorAll('.bg-wave').forEach(e => {e.style.animationDelay = (-t) + 's, ' + (-t*0.7) + 's'; e.style.animationPlayState = 'paused'})", t)
                    png = pg.screenshot()
                    im = Image.open(io.BytesIO(png))
                    salto, y = salto_vertical(im, 0, im.width)
                    if salto > peor:
                        peor, donde = salto, (round(t, 1), y)
                        if a.guardar:
                            Path(a.guardar).mkdir(parents=True, exist_ok=True)
                            im.save(Path(a.guardar) / f"olas{n}_{tema}.png")
                print(f"  {n} olas · {tema:6s}: salto máximo entre filas {peor:5.1f} niveles (t={donde[0]}s, y={donde[1]}) → "
                      f"{'CORTE' if peor > 10 else 'liso' if peor <= 4 else 'dudoso'}")
                peor_global = max(peor_global, peor)
        nav.close()
    sys.exit(0 if peor_global <= 4 else 1)


if __name__ == "__main__":
    main()
