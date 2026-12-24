"""medir_bandas.py — mide el «escalonado» (banding) de un degradado en una captura de pantalla (v2).

Uso: python3 medir_bandas.py captura.png [--franja Y0 Y1] [--x0 0 --x1 1200] [--json] [--vertical]

Promedia las filas de la franja (así el grano de dithering, que es aleatorio por fila, se cancela y queda la «forma» del degradado) y
mide sobre esa curva, canal por canal:
  · meseta_media_px / meseta_max_px : longitud de los tramos en los que el canal no cambia ni 0,08 niveles. Un degradado en
    escalera de 8 bits tiene mesetas largas (decenas de px); uno bien dithered sube casi continuo (mesetas de 1-3 px).
  · niveles_usados / rango_niveles   : cuántos niveles enteros distintos recorre el degradado y cuánto abarca de extremo a extremo.
  · escalones                        : nº de saltos de ≥ 0,6 niveles entre columnas vecinas (un salto limpio de 1 nivel = un escalón).
  · tono_roto                        : fracción de escalones que ocurren en un canal mientras los otros no se mueven (cambio de tono).
También devuelve las métricas «por fila» de la versión 1 (tramo_medio_px, saltos_por_mil, canales_a_la_vez).
Métrica principal (v3): residuo_rms = desviación de la curva respecto a un ajuste suave. Escalera de 1 nivel ≈ 0,29; liso < 0,10 (umbrales míos, medidos en las capturas de Pau y en Chromium; no son una norma).
La meseta_media_px de la v2 confunde un degradado lento y bien dithered con una escalera: se conserva solo como dato.
Requiere Pillow. Solo lectura.
"""
import argparse
import itertools
import json
import statistics

from PIL import Image


def _curva(px, y0, y1, x0, x1):
    """Media por columna de cada canal sobre las filas y0..y1."""
    n = max(1, y1 - y0)
    return [[sum(px[x, y][c] for y in range(y0, y1)) / n for x in range(x0, x1)] for c in range(3)]


def _mesetas(curva, tol=0.08):
    runs, run = [], 1
    for a, b in itertools.pairwise(curva):
        if abs(b - a) <= tol:
            run += 1
        else:
            runs.append(run)
            run = 1
    runs.append(run)
    return runs


def _residuo(k, grado=3):
    """RMS (en niveles de 8 bits) de la curva respecto a su mejor ajuste polinómico suave. Una escalera de 1 nivel da ~0,29;
    un degradado bien dithered, < 0,10. Es la métrica principal (la de mesetas confunde un degradado lento y limpio con una escalera)."""
    n = len(k)
    xs = [i / max(1, n - 1) for i in range(n)]
    m = grado + 1
    a = [[sum(x ** (i + j) for x in xs) for j in range(m)] for i in range(m)]
    b = [sum(y * x ** i for x, y in zip(xs, k, strict=False)) for i in range(m)]
    for i in range(m):                                          # eliminación gaussiana
        piv = max(range(i, m), key=lambda r: abs(a[r][i]))
        a[i], a[piv], b[i], b[piv] = a[piv], a[i], b[piv], b[i]
        for r in range(i + 1, m):
            f = a[r][i] / a[i][i] if a[i][i] else 0.0
            a[r] = [u - f * v for u, v in zip(a[r], a[i], strict=False)]
            b[r] -= f * b[i]
    c = [0.0] * m
    for i in range(m - 1, -1, -1):
        c[i] = (b[i] - sum(a[i][j] * c[j] for j in range(i + 1, m))) / a[i][i] if a[i][i] else 0.0
    res = [y - sum(c[i] * x ** i for i in range(m)) for x, y in zip(xs, k, strict=False)]
    return (sum(r * r for r in res) / n) ** 0.5


def medir(img, y0, y1, x0, x1):
    px = img.convert("RGB").load()
    cur = _curva(px, y0, y1, x0, x1)
    por_canal, pasos = {}, []
    for c, nombre in enumerate("RGB"):
        k = cur[c]
        mes = _mesetas(k)
        saltos = [i for i in range(len(k) - 1) if abs(k[i + 1] - k[i]) >= 0.6]
        por_canal[nombre] = {"rango_niveles": round(max(k) - min(k), 1), "niveles_usados": len({round(v) for v in k}),
                             "meseta_media_px": round(statistics.mean(mes), 1), "meseta_max_px": max(mes), "escalones": len(saltos),
                             "residuo_rms": round(_residuo(k), 3)}
        pasos.append(set(saltos))
    union = set().union(*pasos)
    aislados = sum(1 for i in union if sum(i in p or (i - 1) in p or (i + 1) in p for p in pasos) == 1)
    tramos, saltos_f, multi = [], 0, 0                       # métricas por fila (v1)
    for y in range(y0, y1):
        ant, run = px[x0, y], 1
        for x in range(x0 + 1, x1):
            actual = px[x, y]
            if actual == ant:
                run += 1
                continue
            tramos.append(run)
            run = 1
            saltos_f += 1
            if sum(a != b for a, b in zip(actual, ant, strict=False)) >= 2:
                multi += 1
            ant = actual
        tramos.append(run)
    filas = max(1, y1 - y0)
    candidatos = [d for d in por_canal.values() if d["rango_niveles"] >= 3]
    peor = max((d["meseta_media_px"] for d in candidatos), default=0.0)
    res_peor = max((d["residuo_rms"] for d in candidatos), default=0.0)
    return {"canales": por_canal, "meseta_peor_px": peor, "residuo_peor": res_peor,
            "veredicto": "ESCALONES" if res_peor > 0.15 else ("dudoso" if res_peor > 0.10 else "liso"), "tono_roto": round(aislados / len(union), 2) if union else 0.0,
            "tramo_medio_px": round(statistics.mean(tramos), 2), "saltos_por_mil": round(1000 * saltos_f / (filas * (x1 - x0)), 1),
            "canales_a_la_vez": round(multi / saltos_f, 2) if saltos_f else 0.0}


def salto_vertical(img, x0, x1, y0=0, y1=None):
    """Mayor diferencia (suma de canales, en niveles) entre filas contiguas de la media por fila. Un corte duro de capa da > 10;
    un degradado liso de fondo, < 3. Detecta bordes de capa (p. ej. el corte del tema de olas)."""
    px = img.convert("RGB").load()
    y1 = y1 or img.height
    n = max(1, x1 - x0)
    filas = [[sum(px[x, y][c] for x in range(x0, x1)) / n for c in range(3)] for y in range(y0, y1)]
    saltos = [(sum(abs(a - b) for a, b in zip(f, g, strict=False)), y0 + i + 1) for i, (f, g) in enumerate(itertools.pairwise(filas))]
    return max(saltos) if saltos else (0.0, y0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("png")
    ap.add_argument("--franja", nargs=2, type=int)
    ap.add_argument("--x0", type=int, default=0)
    ap.add_argument("--x1", type=int)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--vertical", action="store_true", help="en vez de los escalones, busca cortes entre filas contiguas")
    a = ap.parse_args()
    im = Image.open(a.png)
    y0, y1 = a.franja or (0, im.height)
    if a.vertical:
        salto, y = salto_vertical(im, a.x0, a.x1 or im.width, y0, y1)
        print(json.dumps({"salto_max": round(salto, 1), "fila": y}) if a.json else
              f"  mayor salto entre filas contiguas: {salto:.1f} niveles en y={y} ({'CORTE' if salto > 10 else 'liso' if salto < 3 else 'dudoso'})")
        return
    r = medir(im, y0, y1, a.x0, a.x1 or im.width)
    if a.json:
        print(json.dumps(r, ensure_ascii=False))
        return
    for k, v in r["canales"].items():
        print(f"  {k}: rango {v['rango_niveles']} niveles · {v['niveles_usados']} usados · meseta media {v['meseta_media_px']} px "
              f"(máx {v['meseta_max_px']}) · residuo {v['residuo_rms']}")
    print(f"  VEREDICTO {r['veredicto']} (residuo peor {r['residuo_peor']}; liso < 0,10, escalones > 0,15) · peor meseta: {r['meseta_peor_px']} px · tono roto: {r['tono_roto']:.0%} · por fila: tramo {r['tramo_medio_px']} px, "
          f"{r['saltos_por_mil']} saltos/mil")


if __name__ == "__main__":
    main()
