"""Gráficos del README (docs/media/chart-*-{dark,light}.png), con los datos de readme_datos.json, y su cabecera.

Cada cifra dice de dónde sale en ese archivo.

Uso:  python docs/media/generar_graficos_readme.py        (necesita playwright con Chromium)
      CHROMIUM=/ruta/a/chrome python docs/media/…          para usar un navegador ya instalado
"""
from __future__ import annotations

import base64
import html
import json
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

AQUI = Path(__file__).resolve().parent
W = 900
TEMAS = {
    "dark": dict(bg="#0b0c14", card="#151724", ink="#f5f5f7", sub="#a3a6b5", track="#1d2030", base="#5b6076", accent="#6e8dff"),
    "light": dict(bg="#ffffff", card="#f5f6fa", ink="#16181f", sub="#5a6072", track="#eceef4", base="#8c93a8", accent="#3558e0"),
}
e = html.escape


def fuente(archivo: str, familia: str, peso: int) -> str:
    b = base64.b64encode((AQUI / "fuentes" / archivo).read_bytes()).decode()
    return f"@font-face{{font-family:{familia};font-weight:{peso};src:url(data:font/woff2;base64,{b})}}"


def css(t: dict) -> str:
    v = ";".join(f"--{k}:{x}" for k, x in t.items())
    return ("".join((fuente("inter-400.woff2", "Inter", 400), fuente("inter-600.woff2", "Inter", 600), fuente("playfair-600.woff2", "Playfair", 600)))
            + f":root{{{v}}}" + """
*{box-sizing:border-box;margin:0}body{width:900px;background:var(--bg);color:var(--ink);font:400 15px/1.45 Inter}
#c{padding:44px 48px 34px}h1{font:600 33px/1.15 Playfair;letter-spacing:-.2px}.d{color:var(--sub);font-size:16px;margin:8px 0 32px}
.n{color:var(--sub);font-size:13px;margin-top:28px}.r{display:grid;grid-template-columns:var(--l,150px) 1fr;gap:18px;align-items:center;margin:13px 0}
.r>b{font-weight:600;font-size:15px}.r>b small{display:block;font-weight:400;font-size:13px;color:var(--sub)}
.b{display:flex;align-items:center;gap:12px}.b i{display:block;height:20px;border-radius:0 4px 4px 0;background:var(--accent);flex:none}.b i.o{background:var(--base)}
.b span{font-weight:600;font-size:17px;white-space:nowrap}.b span.o{color:var(--sub)}.b em{font-style:normal;font-weight:400;color:var(--sub);font-size:14px}
.g{margin:0 0 22px}.g:last-of-type{margin-bottom:0}.g h2{font:600 16px Inter;margin-bottom:6px}.g .r{margin:6px 0}
.tiles{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}.tiles div{background:var(--card);border-radius:12px;padding:24px 24px 20px}
.tiles strong{display:block;font:600 42px/1 Playfair;font-variant-numeric:lining-nums;margin-bottom:10px}.tiles span{color:var(--sub);font-size:15px}""")


def pagina(titulo: str, sub: str, cuerpo: str, nota: str) -> str:
    return f'<div id="c"><h1>{e(titulo)}</h1><p class="d">{e(sub)}</p>{cuerpo}<p class="n">{e(nota)}</p></div>'


def barra(nombre: str, valor: float, tope: float, texto: str, *, antes=False, sub="", ancho=150, extra="", hueco=175) -> str:
    px = max(3, round((W - 96 - ancho - 18 - hueco) * valor / tope))
    k = ' class="o"' if antes else ""
    s = f"<small>{e(sub)}</small>" if sub else ""
    x = f" <em>{e(extra)}</em>" if extra else ""
    return f'<div class="r" style="--l:{ancho}px"><b>{e(nombre)}{s}</b><div class="b"><i{k} style="width:{px}px"></i><span{k}>{e(texto)}{x}</span></div></div>'


def graficos(d: dict) -> dict[str, str]:
    g = {}
    g["in-numbers"] = pagina("Andromeda 1.2 in numbers", "Counted in the 1.2 source tree.",
                             '<div class="tiles">' + "".join(f"<div><strong>{e(n)}</strong><span>{e(t)}</span></div>" for n, t in d["cifras"]["valores"]) + "</div>", d["cifras"]["nota"])
    p = d["pruebas"]
    g["tests"] = pagina("Ten times the tests", "Backend tests collected by pytest, same command on both versions.",
                        barra("1.1", p["1.1"], p["1.2"], f"{p['1.1']:,}", antes=True, ancho=60) + barra("1.2", p["1.2"], p["1.2"], f"{p['1.2']:,}", ancho=60), p["nota"])
    m = d["memoria"]
    top = max(f[1] for f in m["filas"])
    g["memory-speed"] = pagina("Memory search, up to 14× faster", "Time to search everything Andromeda remembers. Lower is better.",
                               "".join(f'<div class="g"><h2>{n:,} memories</h2>' + barra("1.1", a, top, f"{a:g} ms", antes=True, ancho=60)
                                       + barra("1.2", b, top, f"{b:g} ms", ancho=60, extra=f"{a / b:.0f}× faster") + "</div>" for n, a, b in m["filas"]), m["nota"])
    c = d["comandos"]
    g["tokens"] = pagina("Less noise for the model to read", "Share of command output removed before it reaches the model.",
                         "".join(barra(n, v, 100, f"{v}%", sub=s, ancho=190, hueco=80) for n, s, v in c["filas"]), c["nota"])
    r = d["relectura"]
    top = max(f[1] for f in r["filas"])
    g["context-reuse"] = pagina("The agent rereads less", "Tokens reread in a simulated Andromeda Code task. Lower is better.",
                                "".join(f'<div class="g"><h2>{e(n)} context</h2>' + barra("Before", a, top, f"{a:,}", antes=True, ancho=60)
                                        + barra("1.2", b, top, f"{b:,}", ancho=60, extra=f"−{100 - 100 * b / a:.0f}%") + "</div>" for n, a, b in r["filas"]), r["nota"])
    o = d["modelos"]
    g["models"] = pagina("A model for the computer you have", "Chat models in the library, by the memory they need.",
                         "".join(barra(n, v, 9, str(v), sub=s, ancho=150, hueco=60) for n, s, v in o["filas"]), o["nota"])
    return g


def cartel(titulo: str, sub: str, alto: int, logo: int, cuerpo: int) -> str:
    img = base64.b64encode((AQUI / "fuentes" / "logo.png").read_bytes()).decode()
    return f"""<style>{css(TEMAS["dark"])}
body{{width:1280px}}#c{{height:{alto}px;padding:0;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;
background:radial-gradient(60% 90% at 100% 100%,#6b4433 0,transparent 70%),radial-gradient(55% 90% at 78% 0,#2b3350 0,transparent 70%),radial-gradient(60% 100% at 0 60%,#343a4d 0,transparent 70%),#1d1a28}}
#c img{{width:{logo}px}}#c h1{{font-size:{cuerpo}px;margin:14px 0 8px}}#c p{{font-size:21px;color:#c9cbd6}}</style>
<div id="c"><img src="data:image/png;base64,{img}"><h1>{e(titulo)}</h1><p>{e(sub)}</p></div>"""


CARTELES = {
    "banner": ("Andromeda 1.2", "Intelligence that stays yours.", 380, 124, 68),
    "video-cover": ("Introducing Andromeda 1.2", "Video coming soon", 720, 150, 76),
}


def main() -> None:
    datos = json.loads((AQUI / "readme_datos.json").read_text(encoding="utf-8"))
    with sync_playwright() as pw:
        nav = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM") or None)
        for nombre, t in TEMAS.items():
            pag = nav.new_page(viewport={"width": W, "height": 400}, device_scale_factor=2)
            for clave, cuerpo in graficos(datos).items():
                pag.set_content(f"<style>{css(t)}</style>{cuerpo}")
                pag.evaluate("document.fonts.ready")
                pag.locator("#c").screenshot(path=str(AQUI / f"chart-{clave}-{nombre}.png"))
        pag = nav.new_page(viewport={"width": 1280, "height": 720}, device_scale_factor=2)
        for nombre, args in CARTELES.items():
            pag.set_content(cartel(*args))
            pag.evaluate("document.fonts.ready")
            pag.locator("#c").screenshot(path=str(AQUI / f"{nombre}.png"))
        nav.close()


if __name__ == "__main__":
    main()
