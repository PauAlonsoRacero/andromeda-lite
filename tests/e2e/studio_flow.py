"""ART-02..06: el Estudio en Chromium real. Crea un diseño y comprueba que el iframe está aislado (sin same-origin, sin acceso al panel
ni a /api), que un mensaje falso al panel no cambia nada y que un conflicto de revisión ofrece elegir. Uso: python studio_flow.py <puerto>"""
import json
import re
import sys
import urllib.request

from playwright.sync_api import expect, sync_playwright

PORT = sys.argv[1]
BASE = f"http://127.0.0.1:{PORT}"


TOKEN = {"v": ""}


def api(path, body=None):
    req = urllib.request.Request(BASE + "/api/art" + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "X-Andromeda-Token": TOKEN["v"], "Origin": BASE})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return {"status": e.code, **json.loads(e.read() or b"{}")}


with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1300, "height": 900})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(BASE + "/")
    pg.wait_for_selector("textarea", timeout=20000)
    TOKEN["v"] = next(c["value"] for c in pg.context.cookies() if c["name"] == "andromeda_t")
    pg.locator(".sidebar-anim").get_by_text("Library", exact=False).first.click(force=True)
    pg.get_by_role("tab", name="Studio").click()
    expect(pg.get_by_test_id("studio")).to_be_visible(timeout=10000)

    # 1) Diseño desde plantilla: se abre el iframe aislado
    pg.locator("[data-type=design] [data-template=tarjeta]").click()
    fr = pg.locator("iframe[sandbox]")
    expect(fr).to_be_visible(timeout=10000)
    sb = fr.get_attribute("sandbox")
    assert "allow-same-origin" not in sb and "allow-top-navigation" not in sb and "allow-forms" not in sb, sb
    inner = pg.frame_locator("iframe[sandbox]")
    expect(inner.locator("html[data-ready]")).to_have_count(1, timeout=5000)
    inner.locator("h2").click()
    expect(pg.get_by_role("button", name="Apply")).to_be_visible(timeout=5000)

    # 2) Dentro del iframe no se puede leer el panel ni llamar a /api (origen opaco + CSP)
    handle = fr.element_handle()
    frame = handle.content_frame()
    res = frame.evaluate("""async () => {
      const r = {}
      try { r.parent = parent.document.title; } catch (e) { r.parent = 'bloqueado' }
      try { await fetch('/api/art'); r.fetch = 'permitido' } catch (e) { r.fetch = 'bloqueado' }
      try { r.ls = String(localStorage.length) } catch (e) { r.ls = 'bloqueado' }
      return r }""")
    assert res["parent"] == "bloqueado" and res["fetch"] == "bloqueado" and res["ls"] == "bloqueado", res

    # 3) Editar el título desde el panel de propiedades crea la revisión 2
    pg.get_by_role("textbox", name="Text", exact=True).fill("Hola Andromeda")
    pg.get_by_role("button", name="Apply").click()
    pg.wait_for_timeout(600)
    arts = api("")["artifacts"]
    assert arts[0]["revision"] == 2, arts
    aid = arts[0]["id"]
    expect(pg.locator(".ax-status")).to_contain_text("Saved")             # la barra ya no dice el número de revisión; arriba se comprueba en el servidor

    # 4) Un mensaje falso al panel (no viene del iframe) no cambia nada
    pg.evaluate("window.postMessage({andromeda:'design',type:'select',path:[0],tag:'P',text:'x'}, '*')")
    pg.wait_for_timeout(300)
    assert api(f"/{aid}")["revision"] == 2

    expect(fr).to_have_attribute("src", re.compile(r"r=2$"))          # el visor se recarga con la revisión nueva
    pg.wait_for_timeout(500)
    # 5) Conflicto: otro actor cambia el mismo texto; al aplicar con revisión vieja el panel ofrece elegir
    expect(inner.locator("html[data-ready]")).to_have_count(1, timeout=5000)
    inner.locator("h2").click()
    pg.get_by_role("textbox", name="Text", exact=True).fill("Versión mía")
    cur = api(f"/{aid}")
    api(f"/{aid}/patch", {"base_revision": cur["revision"], "actor": "agent",
                          "ops": [{"op": "edit_element", "artboard": "a1", "path": [0, 0], "changes": {"text": "Versión del agente"}}]})
    pg.get_by_role("button", name="Apply").click()
    expect(pg.get_by_role("alert").filter(has_text="Choose which version")).to_be_visible(timeout=5000)
    pg.get_by_role("button", name="Keep mine").click()
    pg.wait_for_timeout(500)
    assert not errs, errs

    # 6) Pizarra con el flujo de ejemplo: nodos arrastrables y export PNG verificado
    pg.locator(".ax-top .ax-back").click()
    pg.get_by_role("tab", name="Studio").click()
    pg.locator("[data-type=whiteboard] [data-template=flujo]").click()
    expect(pg.locator(".wb-stage [data-node]").first).to_be_visible(timeout=5000)
    bid = [a for a in api("")["artifacts"] if a["type"] == "whiteboard"][0]["id"]
    png = pg.request.get(f"{BASE}/api/art/{bid}/export?fmt=png")
    assert png.ok and png.body()[:8] == b"\x89PNG\r\n\x1a\n"
    b.close()
print("ok")
