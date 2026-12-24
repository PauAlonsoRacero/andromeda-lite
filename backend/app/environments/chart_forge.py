"""chart_forge.py — gráficos y tablas sueltos con los colores de la marca, en PNG a 300 ppp o en SVG, y las cuentas del gráfico de cascada.

El dibujo es el mismo de las diapositivas (`scene.chart_board`): lo que se incrusta como imagen y lo que se ve en el entorno no pueden discrepar.
Cascada: el primer valor es el punto de partida, los demás son variaciones y el último es el total si coincide con la suma."""
from __future__ import annotations

import io

DPI = 300
KINDS = ("bar", "line", "pie", "waterfall")


def waterfall(categories: list[str], values: list[float]) -> list[dict]:
    """[{label, start, end, kind}] con kind = total | up | down."""
    out, acum = [], 0.0
    n = min(len(categories), len(values))
    for i in range(n):
        v = float(values[i])
        if i == 0 or (i == n - 1 and n > 2 and abs(v - acum) <= max(1e-6, abs(acum) * 0.005)):
            out.append({"label": str(categories[i]), "start": 0.0, "end": v, "kind": "total"})
            acum = v
        else:
            out.append({"label": str(categories[i]), "start": acum, "end": acum + v, "kind": "up" if v >= 0 else "down"})
            acum += v
    return out


def stacked(categories: list[str], values: list[float], name: str = "") -> dict | None:
    """La cascada como columnas apiladas (base invisible, total, sube, baja), que es como la dibuja Office. None si cruza el cero: apilada mentiría."""
    ps = waterfall(categories, values)
    if any(min(p["start"], p["end"]) < 0 for p in ps):
        return None
    alto = lambda k: [round(abs(p["end"] - p["start"]), 6) if p["kind"] == k else 0.0 for p in ps]      # noqa: E731
    return {"categories": [p["label"] for p in ps], "series": [{"name": "Base", "values": [0.0 if p["kind"] == "total" else round(min(p["start"], p["end"]), 6) for p in ps]},
                                                               {"name": name.strip() or "Total", "values": alto("total")}, {"name": "+", "values": alto("up")}, {"name": "−", "values": alto("down")}]}


def _con_dpi(png: bytes, dpi: int) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.open(io.BytesIO(png)).save(buf, "PNG", dpi=(dpi, dpi))
    return buf.getvalue()


def chart_svg(chart: dict, st, *, width: int = 800, height: int = 420, lang: str = "es") -> str:
    from app.environments import scene
    from app.environments.layers import svg_from_board
    return svg_from_board(scene.chart_board(chart, st, width, height, lang))


def chart_png(chart: dict, st, *, width_cm: float = 16, height_cm: float = 8.4, lang: str = "es", dpi: int = DPI) -> bytes:
    """PNG del tamaño de impresión pedido, a `dpi`: a 100 % en Word ocupa justo esos centímetros."""
    from app.environments import scene
    from app.environments.layers import render_png
    w, h = 800, round(800 * height_cm / width_cm)
    return _con_dpi(render_png(scene.chart_board(chart, st, w, h, lang), width_cm / 2.54 * dpi / w), dpi)


def table_png(header: list[str], rows: list[list], st, *, width_cm: float = 16, dpi: int = DPI) -> bytes:
    """Una tabla como imagen, con la cabecera del color de la marca."""
    from app.environments import scene
    from app.environments.layers import render_png
    b = scene.table_board([str(h) for h in header], [[str(v) for v in r] for r in rows], st)
    return _con_dpi(render_png(b, width_cm / 2.54 * dpi / b["width"]), dpi)
