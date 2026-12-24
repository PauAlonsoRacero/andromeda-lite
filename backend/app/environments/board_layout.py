"""board_layout.py — colocar una pizarra sin que nada se pise: por capas (Sugiyama), por columnas o en mapa, y conectores en ángulo recto que
rodean las notas.

Es determinista: la misma pizarra sale siempre igual. No hay motor externo (ELK es EPL y TALA un binario de Go); para pizarras de este tamaño
bastan medianas para el orden, regresión isotónica para la altura y una búsqueda A* sobre la rejilla de bordes para los conectores."""
from __future__ import annotations

import heapq
import math

GX, GY = 90, 32
FRAME = (24, 24, 24, 42)                       # aire del marco de un grupo: izquierda, derecha, abajo, arriba (el rótulo)
PAD = 14
MAX_ROUTED, BUDGET = 120, 700_000


# ── capas ──
def _levels(ids: list[str], edges: list[tuple[str, str]]) -> tuple[dict[str, int], set[tuple[str, str]]]:
    """Distancia más larga desde un inicio; devuelve también las vueltas atrás, que no cuentan."""
    sale: dict[str, list[str]] = {i: [] for i in ids}
    for a, b in edges:
        sale[a].append(b)
    estado: dict[str, int] = {}
    orden: list[str] = []
    atras: set[tuple[str, str]] = set()
    entra = {b for _, b in edges}
    for raiz in sorted(ids, key=lambda i: i in entra):                 # se empieza por los que no reciben flecha (orden estable)
        if raiz in estado:
            continue
        estado[raiz] = 1
        pila = [(raiz, iter(sale[raiz]))]
        while pila:
            i, it = pila[-1]
            j = next(it, None)
            if j is None:
                estado[i] = 2
                orden.append(i)
                pila.pop()
            elif estado.get(j) == 1:
                atras.add((i, j))
            elif j not in estado:
                estado[j] = 1
                pila.append((j, iter(sale[j])))
    nivel = dict.fromkeys(ids, 0)
    for i in reversed(orden):
        for j in sale[i]:
            if (i, j) not in atras:
                nivel[j] = max(nivel[j], nivel[i] + 1)
    for i in orden:                                                    # un inicio con el destino lejos se acerca a él
        hijos = [nivel[j] for j in sale[i] if (i, j) not in atras]
        if hijos and i not in entra:
            nivel[i] = min(hijos) - 1
    return nivel, atras


def _crossings(filas: list[list[str]], pares: list[list[tuple[str, str]]]) -> int:
    n = 0
    for k, es in enumerate(pares):
        a, b = {v: i for i, v in enumerate(filas[k])}, {v: i for i, v in enumerate(filas[k + 1])}
        pos = sorted((a[x], b[y]) for x, y in es)
        n += sum(p[0] < q[0] and p[1] > q[1] for i, p in enumerate(pos) for q in pos[i + 1:])
    return n


def _order(filas: list[list[str]], pares: list[list[tuple[str, str]]]) -> list[list[str]]:
    """Medianas arriba y abajo; se queda el orden con menos cruces."""
    if sum(map(len, pares)) > 600:
        return filas
    mejor, n = [list(f) for f in filas], _crossings(filas, pares)
    filas = [list(f) for f in filas]
    for vuelta in range(16):
        if not n:
            break
        baja = vuelta % 2 == 0
        for k in range(1, len(filas)) if baja else range(len(filas) - 2, -1, -1):
            vec, es = filas[k - 1 if baja else k + 1], pares[k - 1 if baja else k]
            pos = {v: i for i, v in enumerate(vec)}
            m = {}
            for i, v in enumerate(filas[k]):
                p = sorted(pos[x if baja else y] for x, y in es if (y if baja else x) == v)
                m[v] = (p[len(p) // 2] + p[(len(p) - 1) // 2]) / 2 if p else i
            filas[k].sort(key=lambda v: m[v])                          # noqa: B023 — se usa en el acto
        for k, f in enumerate(filas):                                  # intercambios de vecinos que quitan cruces
            cerca = [q for q in (k - 1, k) if 0 <= q < len(pares)]
            cuenta = lambda: sum(_crossings(filas[q:q + 2], [pares[q]]) for q in cerca)      # noqa: E731, B023
            for i in range(len(f) - 1):
                antes = cuenta()
                f[i], f[i + 1] = f[i + 1], f[i]
                if cuenta() >= antes:
                    f[i], f[i + 1] = f[i + 1], f[i]
        c = _crossings(filas, pares)
        if c < n:
            mejor, n = [list(f) for f in filas], c
    return mejor


def _pack(quiero: list[float], altos: list[float], gap: float) -> list[float]:
    """Centros lo más cerca posible de `quiero`, en su orden y sin pisarse (regresión isotónica)."""
    acum, off = 0.0, []
    for i, h in enumerate(altos):
        off.append(acum + h / 2)
        acum += h + gap
    bloques: list[list[float]] = []
    for q, o in zip(quiero, off, strict=True):
        bloques.append([q - o, 1])
        while len(bloques) > 1 and bloques[-2][0] > bloques[-1][0]:
            b = bloques.pop()
            a = bloques[-1]
            a[0], a[1] = (a[0] * a[1] + b[0] * b[1]) / (a[1] + b[1]), a[1] + b[1]
    base = [v for v, n in bloques for _ in range(int(n))]
    return [b + o for b, o in zip(base, off, strict=True)]


def layered(boxes: dict[str, tuple[float, float]], edges: list[tuple[str, str]], *, down: bool = False, labels: dict[tuple[str, str], float] | None = None) -> dict[str, tuple[float, float]]:
    """{id: (ancho, alto)} + flechas → {id: (x, y)} de la esquina. De izquierda a derecha, o de arriba abajo con `down`."""
    ids = list(boxes)
    edges = list(dict.fromkeys((a, b) for a, b in edges if a != b))
    dim = {i: (h, w) if down else (w, h) for i, (w, h) in boxes.items()}
    unidos = {x for e in edges for x in e}
    sueltos = [i for i in ids if i not in unidos]
    ids = [i for i in ids if i in unidos]
    pos: dict[str, tuple[float, float]] = {}
    abajo = 0.0
    if ids:
        nivel, atras = _levels(ids, edges)
        dirigidas = [(b, a) if (a, b) in atras else (a, b) for a, b in edges]
        n = max(nivel.values()) + 1
        filas: list[list[str]] = [[i for i in ids if nivel[i] == k] for k in range(n)]
        pares: list[list[tuple[str, str]]] = [[] for _ in range(n - 1)]
        ancho_rotulo = [0.0] * n
        for num, (a, b) in enumerate(dirigidas):
            if nivel[a] >= nivel[b]:
                continue
            lab = (labels or {}).get((a, b)) or (labels or {}).get((b, a)) or 0
            ancho_rotulo[nivel[a]] = max(ancho_rotulo[nivel[a]], lab)
            ant = a
            for k in range(nivel[a] + 1, nivel[b]):                    # un hueco reservado en cada capa que la flecha atraviesa
                v = f"\0{num}-{k}"
                dim[v] = (0, 10)
                filas[k].append(v)
                pares[k - 1].append((ant, v))
                ant = v
            pares[nivel[b] - 1].append((ant, b))
        filas = _order(filas, pares)
        cy: dict[str, float] = {}
        for f in filas:
            acum = -(sum(dim[v][1] for v in f) + GY * (len(f) - 1)) / 2
            for v in f:
                cy[v] = acum + dim[v][1] / 2
                acum += dim[v][1] + GY
        vec: dict[str, list[str]] = {}
        for es in pares:
            for a, b in es:
                vec.setdefault(a, []).append(b)
                vec.setdefault(b, []).append(a)
        capa = {v: k for k, f in enumerate(filas) for v in f}
        for paso in range(12):
            baja = paso % 2 == 0
            for k in range(1, n) if baja else range(n - 2, -1, -1):
                f = filas[k]
                quiero = []
                for v in f:
                    lado = [cy[u] for u in vec.get(v, []) if (capa[u] < k) == baja]
                    quiero.append(sum(lado) / len(lado) if lado else cy[v])
                for v, y in zip(f, _pack(quiero, [dim[v][1] for v in f], GY), strict=True):
                    cy[v] = y
        x = 0.0
        for k, f in enumerate(filas):
            w = max((dim[v][0] for v in f), default=0)
            for v in f:
                if v in boxes:
                    pos[v] = (x + (w - dim[v][0]) / 2, cy[v] - dim[v][1] / 2)
            x += w + max(GX, ancho_rotulo[k] + 48)
        arriba = min(y for _, y in pos.values())
        pos = {i: (a, b - arriba) for i, (a, b) in pos.items()}
        abajo = max(pos[i][1] + dim[i][1] for i in pos) + 2 * GY
    fila = max(1, math.ceil(math.sqrt(len(sueltos))))
    x = alto = 0.0
    for k, i in enumerate(sueltos):
        if k and k % fila == 0:
            x, abajo, alto = 0.0, abajo + alto + GY, 0.0
        pos[i] = (x, abajo)
        x += dim[i][0] + GY
        alto = max(alto, dim[i][1])
    return {i: (y, x) for i, (x, y) in pos.items()} if down else pos


def flow(nodes: list[dict], edges: list[dict], *, down: bool = False, per_row: int = 6) -> None:
    """Coloca `nodes` en el sitio según sus conectores. Cada grupo se ordena por dentro y luego se coloca como una pieza: su marco no pisa nada."""
    por = {n["id"]: n for n in nodes}
    es = [(e["from"], e["to"]) for e in edges if e.get("from") in por and e.get("to") in por]
    lab = {(e["from"], e["to"]): len(str(e.get("label") or "")) * 7.0 for e in edges}
    entra, sale = {b for _, b in es}, [a for a, _ in es]
    if len(es) == len(nodes) - 1 and len(nodes) > 8 and len(set(sale)) == len(sale) and len(entra) == len(es) and not any(n.get("group") for n in nodes) and not down:
        orden = [next(n["id"] for n in nodes if n["id"] not in entra)] if len(entra) < len(nodes) else []
        sig = dict(es)
        while orden and orden[-1] in sig and len(orden) <= len(nodes):
            orden.append(sig[orden[-1]])
        if len(orden) == len(nodes):                                   # cadena larga: en renglones, no en una tira infinita
            w, y = max(n["w"] for n in nodes), 0.0
            for i in range(0, len(orden), per_row):
                tramo = [por[k] for k in orden[i:i + per_row]]
                alto = max(n["h"] for n in tramo)
                for k, n in enumerate(tramo):
                    n["x"], n["y"] = round(k * (w + GX)), round(y + (alto - n["h"]) / 2)
                y += alto + 90
            return
    grupos: dict[str, list[dict]] = {}
    for n in nodes:
        if n.get("group"):
            grupos.setdefault(n["group"], []).append(n)
    dueno = {n["id"]: ("g\0" + n["group"] if n.get("group") else n["id"]) for n in nodes}
    cajas: dict[str, tuple[float, float]] = {}
    dentro: dict[str, dict[str, tuple[float, float]]] = {}
    iz, de, ab, ar = FRAME
    for n in nodes:
        d = dueno[n["id"]]
        if d in cajas:
            continue
        if n.get("group"):
            ms = grupos[n["group"]]
            ids = {m["id"] for m in ms}
            p = layered({m["id"]: (m["w"], m["h"]) for m in ms}, [e for e in es if e[0] in ids and e[1] in ids], down=down, labels=lab)
            dentro[d] = p
            cajas[d] = (max(p[m["id"]][0] + m["w"] for m in ms) + iz + de, max(p[m["id"]][1] + m["h"] for m in ms) + ab + ar)
        else:
            cajas[d] = (n["w"], n["h"])
    fuera = layered(cajas, [(dueno[a], dueno[b]) for a, b in es], down=down, labels={(dueno[a], dueno[b]): v for (a, b), v in lab.items() if a in dueno and b in dueno})
    for n in nodes:
        d = dueno[n["id"]]
        x, y = fuera[d]
        if d in dentro:
            px, py = dentro[d][n["id"]]
            x, y = x + iz + px, y + ar + py
        n["x"], n["y"] = round(x), round(y)


# ── conectores ──
def _side(n: dict, s: str, t: float = 0.5) -> tuple[float, float]:
    x, y, w, h = n["x"], n["y"], n["w"], n["h"]
    return {"r": (x + w, y + h * t), "l": (x, y + h * t), "b": (x + w * t, y + h), "t": (x + w * t, y)}[s]


_DIR = {"r": (1, 0), "l": (-1, 0), "b": (0, 1), "t": (0, -1)}


def _sides(a: dict, b: dict) -> list[tuple[str, str]]:
    """Por dónde sale y por dónde entra: caras enfrentadas primero."""
    dx = max(b["x"] - a["x"] - a["w"], a["x"] - b["x"] - b["w"])
    dy = max(b["y"] - a["y"] - a["h"], a["y"] - b["y"] - b["h"])
    hor = ("r", "l") if b["x"] + b["w"] / 2 >= a["x"] + a["w"] / 2 else ("l", "r")
    ver = ("b", "t") if b["y"] + b["h"] / 2 >= a["y"] + a["h"] / 2 else ("t", "b")
    return [hor, ver] if dx >= dy else [ver, hor]


def _simplify(p: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for q in p:
        if out and q == out[-1]:
            continue
        while len(out) > 1 and ((out[-1][0] == out[-2][0] == q[0]) or (out[-1][1] == out[-2][1] == q[1])):
            out.pop()
        out.append(q)
    return out


def _hit(seg, box, m: float = 0) -> bool:
    (x1, y1), (x2, y2) = seg
    return max(x1, x2) > box[0] - m and min(x1, x2) < box[2] + m and max(y1, y2) > box[1] - m and min(y1, y2) < box[3] + m


def route(nodes: list[dict], edges: list[dict]) -> int:
    """Pone `points` en cada conector: tramos rectos de borde a borde que no pasan por encima de ninguna nota. Devuelve cuántos no han podido."""
    por = {n["id"]: n for n in nodes}
    vivos = [e for e in edges if e.get("from") in por and e.get("to") in por and e["from"] != e["to"]]
    for e in edges:
        e.pop("points", None)
    if len(vivos) > MAX_ROUTED or not vivos:
        return len(vivos)
    elige = {id(e): _sides(por[e["from"]], por[e["to"]])[0] for e in vivos}
    caras: dict[tuple[str, str], list[tuple[float, int, int]]] = {}
    for k, e in enumerate(vivos):
        a, b = por[e["from"]], por[e["to"]]
        for cual, (n, otro) in enumerate(((a, b), (b, a))):
            s = elige[id(e)][cual]
            caras.setdefault((n["id"], s), []).append((otro["y"] + otro["h"] / 2 if s in "lr" else otro["x"] + otro["w"] / 2, k, cual))
    puerto: dict[tuple[int, int], tuple[tuple[float, float], str]] = {}
    for (nid, s), xs in caras.items():
        n = por[nid]
        unico = n.get("shape") in ("diamond", "ellipse") and n.get("kind") != "note"      # en un rombo solo la punta toca el borde
        for i, (_, k, cual) in enumerate(sorted(xs)):
            t = 0.5 if unico or len(xs) == 1 else (i + 1) / (len(xs) + 1)
            x, y = _side(n, s, t)
            puerto[(k, cual)] = ((round(x), round(y)), s)
    for (nid, s), lista in caras.items():                               # si la cara es solo suya, el conector sale a la altura a la que llega: sin escalón
        _, k, cual = lista[0]
        n, ((ox, oy), so) = por[nid], puerto[(k, 1 - cual)]
        if len(lista) > 1 or (n.get("shape") in ("diamond", "ellipse") and n.get("kind") != "note") or (s in "lr") != (so in "lr"):
            continue
        (x, y), _ = puerto[(k, cual)]
        if s in "lr" and n["y"] + PAD <= oy <= n["y"] + n["h"] - PAD:
            puerto[(k, cual)] = ((x, oy), s)
        elif s in "tb" and n["x"] + PAD <= ox <= n["x"] + n["w"] - PAD:
            puerto[(k, cual)] = ((ox, y), s)
    cajas = {n["id"]: (n["x"], n["y"], n["x"] + n["w"], n["y"] + n["h"]) for n in nodes}
    xs, ys = set(), set()
    for x0, y0, x1, y1 in cajas.values():
        for m in (PAD, 2 * PAD):
            xs |= {round(x0 - m), round(x1 + m)}
            ys |= {round(y0 - m), round(y1 + m)}
    for (x, y), s in puerto.values():
        if s in "lr":
            ys.add(y)
        else:
            xs.add(x)
    X, Y = sorted(xs), sorted(ys)
    ix, iy = {v: i for i, v in enumerate(X)}, {v: i for i, v in enumerate(Y)}
    libre_h = [[True] * len(Y) for _ in X]                              # tramo (i,j)→(i+1,j)
    libre_v = [[True] * len(Y) for _ in X]                              # tramo (i,j)→(i,j+1)
    for b in cajas.values():
        for i in range(len(X)):
            for j in range(len(Y)):
                if b[0] - PAD < X[i] < b[2] + PAD and b[1] - PAD < Y[j] < b[3] + PAD:
                    libre_h[i][j] = libre_v[i][j] = False
                    if i:
                        libre_h[i - 1][j] = False
                    if j:
                        libre_v[i][j - 1] = False
                else:
                    if i + 1 < len(X) and _hit(((X[i], Y[j]), (X[i + 1], Y[j])), b, PAD - 1):
                        libre_h[i][j] = False
                    if j + 1 < len(Y) and _hit(((X[i], Y[j]), (X[i], Y[j + 1])), b, PAD - 1):
                        libre_v[i][j] = False
    usado_h: dict[tuple[int, int], int] = {}
    usado_v: dict[tuple[int, int], int] = {}
    gasto, fallos = 0, 0
    largo = lambda k: abs(puerto[(k, 0)][0][0] - puerto[(k, 1)][0][0]) + abs(puerto[(k, 0)][0][1] - puerto[(k, 1)][0][1])      # noqa: E731
    for k in sorted(range(len(vivos)), key=lambda k: (largo(k), k)):   # los cortos primero: son los que menos margen tienen
        (p0, s0), (p1, s1) = puerto[(k, 0)], puerto[(k, 1)]
        d0, d1 = _DIR[s0], _DIR[s1]
        if s0 + s1 in ("rl", "lr", "bt", "tb") and _direct(p0, p1, d0, cajas, vivos[k]):
            vivos[k]["points"] = [list(p0), list(p1)]
            _mark(vivos[k]["points"], X, Y, usado_h, usado_v)
            continue
        ini, fin = (round(p0[0] + d0[0] * PAD), round(p0[1] + d0[1] * PAD)), (round(p1[0] + d1[0] * PAD), round(p1[1] + d1[1] * PAD))
        if ini[0] not in ix or ini[1] not in iy or fin[0] not in ix or fin[1] not in iy:
            fallos += 1
            continue
        a, z = (ix[ini[0]], iy[ini[1]]), (ix[fin[0]], iy[fin[1]])
        cola = [(0.0, 0, a, d0)]
        coste = {(a, d0): 0.0}
        previo: dict = {}
        serie, meta = 0, None
        while cola and gasto < BUDGET:
            _, _, p, d = heapq.heappop(cola)
            g = coste[(p, d)]
            if p == z:
                meta = (p, d)
                break
            gasto += 1
            for nd in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                if nd == (-d[0], -d[1]):
                    continue
                q = (p[0] + nd[0], p[1] + nd[1])
                if not (0 <= q[0] < len(X) and 0 <= q[1] < len(Y)):
                    continue
                if nd[0]:
                    tr = (min(p[0], q[0]), p[1])
                    if not libre_h[tr[0]][tr[1]]:
                        continue
                    paso, junto = abs(X[q[0]] - X[p[0]]), usado_h.get(tr, 0)
                    cruza = usado_v.get(q, 0) and usado_v.get((q[0], q[1] - 1), 0)
                else:
                    tr = (p[0], min(p[1], q[1]))
                    if not libre_v[tr[0]][tr[1]]:
                        continue
                    paso, junto = abs(Y[q[1]] - Y[p[1]]), usado_v.get(tr, 0)
                    cruza = usado_h.get(q, 0) and usado_h.get((q[0] - 1, q[1]), 0)
                c = g + paso + (45 if nd != d else 0) + (paso * 6 + 30 if junto else 0) + (120 if cruza else 0)
                if q == z and nd != (-d1[0], -d1[1]):
                    c += 45
                if c < coste.get((q, nd), 1e18):
                    coste[(q, nd)] = c
                    previo[(q, nd)] = (p, d)
                    serie += 1
                    heapq.heappush(cola, (c + abs(X[q[0]] - X[z[0]]) + abs(Y[q[1]] - Y[z[1]]), serie, q, nd))
        if meta is None:
            fallos += 1
            continue
        cam = [p1, fin]
        e = meta
        while e in previo:
            e = previo[e]
            cam.append((X[e[0][0]], Y[e[0][1]]))
        cam += [ini, p0]
        vivos[k]["points"] = [list(p) for p in _simplify(cam[::-1])]
        _mark(vivos[k]["points"], X, Y, usado_h, usado_v)
    return fallos


def _direct(p0, p1, d0, cajas, e) -> bool:
    if (p0[1] != p1[1]) if d0[0] else (p0[0] != p1[0]):
        return False
    return not any(_hit((p0, p1), b, 2) for i, b in cajas.items() if i not in (e["from"], e["to"]))


def _mark(puntos, X, Y, h, v) -> None:
    for (x1, y1), (x2, y2) in zip(puntos, puntos[1:], strict=False):
        if y1 == y2:
            js = [j for j, y in enumerate(Y) if y == y1]
            for j in js:
                for i in range(len(X) - 1):
                    if X[i] >= min(x1, x2) and X[i + 1] <= max(x1, x2):
                        h[(i, j)] = h.get((i, j), 0) + 1
        else:
            for i in [i for i, x in enumerate(X) if x == x1]:
                for j in range(len(Y) - 1):
                    if Y[j] >= min(y1, y2) and Y[j + 1] <= max(y1, y2):
                        v[(i, j)] = v.get((i, j), 0) + 1


def _on_edge(p, n: dict, tol: float = 3) -> bool:
    x, y, x0, y0, x1, y1 = p[0], p[1], n["x"], n["y"], n["x"] + n["w"], n["y"] + n["h"]
    if not (x0 - tol <= x <= x1 + tol and y0 - tol <= y <= y1 + tol):
        return False
    return min(abs(x - x0), abs(x - x1), abs(y - y0), abs(y - y1)) <= tol


def path_of(e: dict, a: dict, b: dict) -> list[list[float]] | None:
    """Recorrido guardado si sigue valiendo: al mover una nota deja de tocar su borde y se vuelve a la línea recta."""
    p = e.get("points")
    if isinstance(p, list) and len(p) >= 2 and _on_edge(p[0], a) and _on_edge(p[-1], b):
        return p
    return None


def valid_points(p) -> bool:
    return isinstance(p, list) and 2 <= len(p) <= 60 and all(isinstance(q, (list, tuple)) and len(q) == 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) <= 110000 for v in q) for q in p)


# ── comprobación ──
def problems(c: dict) -> dict:
    """{overlaps: [(a, b)], through: [(conector, nota)], crossings: n}: notas que se pisan, flechas que tapan una nota y flechas que se cruzan."""
    ns = c["nodes"]
    por = {n["id"]: n for n in ns}
    marcos = {}
    iz, de, ab, ar = FRAME
    for g in c.get("groups", []):
        ms = [n for n in ns if n.get("group") == g.get("id")]
        if ms:
            marcos[g["id"]] = (min(m["x"] for m in ms) - iz / 2, min(m["y"] for m in ms) - ar / 2, max(m["x"] + m["w"] for m in ms) + de / 2, max(m["y"] + m["h"] for m in ms) + ab / 2)
    pisa = [(a["id"], b["id"]) for i, a in enumerate(ns) for b in ns[i + 1:] if a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]]
    pisa += [(gid, n["id"]) for gid, m in marcos.items() for n in ns if n.get("group") != gid and n["x"] < m[2] and m[0] < n["x"] + n["w"] and n["y"] < m[3] and m[1] < n["y"] + n["h"]]
    segs, tapa = [], []
    for e in c.get("edges", []):
        a, b = por.get(e.get("from")), por.get(e.get("to"))
        if a is None or b is None:
            continue
        p = path_of(e, a, b) or [[a["x"] + a["w"] / 2, a["y"] + a["h"] / 2], [b["x"] + b["w"] / 2, b["y"] + b["h"] / 2]]
        tr = list(zip(p, p[1:], strict=False))
        segs.append((e, tr))
        tapa += [(e.get("id", ""), n["id"]) for n in ns if n["id"] not in (a["id"], b["id"]) and any(_cuts(s, n) for s in tr)]
    cruces = sum(any(_cross(s, t) for s in x for t in y) for i, (e, x) in enumerate(segs[:400]) for f, y in segs[i + 1:400] if not {e["from"], e["to"]} & {f["from"], f["to"]})
    return {"overlaps": pisa, "through": tapa, "crossings": cruces}


def _cuts(seg, n: dict) -> bool:
    """¿Pasa el tramo por dentro de la caja? (Liang–Barsky)"""
    (x1, y1), (x2, y2) = seg
    t0, t1 = 0.0, 1.0
    for d, lo, hi, o in ((x2 - x1, n["x"] + 1, n["x"] + n["w"] - 1, x1), (y2 - y1, n["y"] + 1, n["y"] + n["h"] - 1, y1)):
        if d == 0:
            if not lo < o < hi:
                return False
            continue
        a, b = (lo - o) / d, (hi - o) / d
        t0, t1 = max(t0, min(a, b)), min(t1, max(a, b))
    return t0 < t1


def _cross(s, t) -> bool:
    (a, b), (c, d) = s, t
    o = lambda p, q, r: (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])     # noqa: E731
    return o(a, b, c) * o(a, b, d) < 0 and o(c, d, a) * o(c, d, b) < 0
