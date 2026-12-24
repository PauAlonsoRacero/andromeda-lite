"""VIS-08: fotogramas intermedios del cambio de incógnito y de tema. Uso: python transmute_flow.py <puerto>
Mide cada ~50 ms los colores calculados de las superficies visibles y calcula su avance (0 = inicio, 1 = final). Falla si
en algún fotograma dos superficies van a ritmos distintos (diferencia de avance > TOL) o si alguna salta de golpe."""
import json
import sys

from playwright.sync_api import sync_playwright

PORT = sys.argv[1]
TOL = 0.34
# El propio botón de incógnito no se mide: su cambio de estado (pulsado) es la respuesta inmediata al clic, no la transición.
SURF = ["body", "header", "aside", ".sidebar-anim", ".titlebar", "textarea", ".sb-nav", ".sb-chat", ".sb-section",
        ".welcome-title", "header button", ".composer", ".btn-primary"]
PROPS = ["background-color", "color", "border-top-color"]
JS = """([sel, props]) => { const out = {}; for (const s of sel) { const e = document.querySelector(s); if (!e) continue;
  const cs = getComputedStyle(e); for (const p of props) out[s + '|' + p] = cs.getPropertyValue(p) }
  out['#html'] = document.documentElement.className; out['#tp'] = getComputedStyle(document.body).transitionProperty.slice(0, 20); return out }"""


def rgba(v):
    v = v.strip()
    if not v.startswith("rgb"):
        return None
    n = [float(x) for x in v[v.index("(") + 1:v.index(")")].replace("/", ",").split(",") if x.strip()]
    return (n + [1.0])[:4]


def avance(a, m, b):
    A, M, B = rgba(a), rgba(m), rgba(b)
    if not (A and M and B):
        return None
    tot = sum((x - y) ** 2 for x, y in zip(A[:3] + [A[3] * 255], B[:3] + [B[3] * 255], strict=True)) ** .5
    if tot < 20:                                              # cambio imperceptible: no cuenta
        return None
    return sum((x - y) ** 2 for x, y in zip(A[:3] + [A[3] * 255], M[:3] + [M[3] * 255], strict=True)) ** .5 / tot


def medir(pg, accion):
    ini = pg.evaluate(JS, [SURF, PROPS])
    frames = pg.evaluate("""async ([accion, sel, props, js]) => { const f = new Function('return ' + js)(); const res = [];
      const t0 = performance.now(); (new Function(accion))();
      while (performance.now() - t0 < 1500) { await new Promise(r => setTimeout(r, 50)); res.push(f([sel, props])) }
      return res }""", [accion, SURF, PROPS, JS])
    pg.wait_for_function("() => !document.documentElement.classList.contains('transmuting')", timeout=6000)
    fin = pg.evaluate(JS, [SURF, PROPS])
    malos, cambian = [], set()
    for i, fr in enumerate(frames):
        av = {k: avance(ini[k], fr[k], fin[k]) for k in fin if k in ini and k in fr and not k.startswith('#')}
        av = {k: v for k, v in av.items() if v is not None}
        cambian |= set(av)
        if i < len(frames) - 1 and av:
            prog = [v for v in av.values()]
            if max(prog) - min(prog) > TOL:
                lo = min(av, key=av.get); hi = max(av, key=av.get)
                malos.append({"t_ms": (i + 1) * 50, "lento": [lo, round(av[lo], 2)], "rapido": [hi, round(av[hi], 2)]})
    if "--curvas" in sys.argv:
        curv = {}
        for fr in frames:
            for k in fin:
                if k in ini and k in fr and not k.startswith('#'):
                    v = avance(ini[k], fr[k], fin[k])
                    if v is not None:
                        curv.setdefault(k, []).append(round(v, 2))
        for k, v in curv.items():
            print(k, ini[k], "→", fin[k], v[:20])
        print("RAW aside", [(fr.get("aside|background-color"), fr.get("#html"), fr.get("#tp")) for fr in frames[:10]])
    return sorted(cambian), malos


with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 860}).new_page()
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    pg.wait_for_timeout(1200)
    res = {}
    res["incognito_on"] = medir(pg, "document.querySelector('[data-incognito-toggle]').click()")
    pg.wait_for_timeout(1500)
    res["incognito_off"] = medir(pg, "document.querySelector('[data-incognito-toggle]').click()")
    # Cambio de tema (oscuro ⇄ claro) desde Ajustes → Apariencia
    pg.get_by_role("button", name="Settings").first.click()
    pg.wait_for_timeout(600)
    pg.get_by_role("button", name="Appearance", exact=True).click()
    pg.wait_for_timeout(900)
    tiles = "document.querySelector('.ap-tiles[role=radiogroup]').children"
    res["tema_claro"] = medir(pg, tiles + "[1].click()")
    pg.wait_for_timeout(1500)
    res["tema_oscuro"] = medir(pg, tiles + "[0].click()")
    # Movimiento reducido: no hay transmutación (todo está en su valor final en 300 ms)
    pg.context.close()                                      # una sola página activa: la otra no recibiría fotogramas
    pr = b.new_context(viewport={"width": 1400, "height": 860}, reduced_motion="reduce").new_page()
    pr.goto(f"http://127.0.0.1:{PORT}/")
    pr.wait_for_selector("textarea", timeout=20000)
    pr.wait_for_timeout(1500)
    ini = pr.evaluate(JS, [SURF, PROPS])
    pr.evaluate("document.querySelector('[data-incognito-toggle]').click()")
    pr.wait_for_timeout(300)   # sin la mezcla de .78 s; los fundidos cortos de color propios de cada control (≤ .2 s) no son movimiento
    casi = pr.evaluate(JS, [SURF, PROPS])
    pr.wait_for_timeout(1500)
    fin = pr.evaluate(JS, [SURF, PROPS])
    a_medias = [k for k in fin if not k.startswith("#") and ini.get(k) != fin[k] and casi.get(k) != fin[k]]
    res["movimiento_reducido"] = ([k for k in fin if ini.get(k) != fin[k]], [{"no_instantaneo": a_medias}] if a_medias else [])
    b.close()
print(json.dumps({k: {"superficies": len(v[0]), "desfases": v[1][:6]} for k, v in res.items()}, ensure_ascii=False, indent=1))
assert all(len(v[0]) >= 4 for v in res.values()), "muy pocas superficies cambian: la medición no es válida"
assert not any(v[1] for v in res.values()), "desfases en la transición"
