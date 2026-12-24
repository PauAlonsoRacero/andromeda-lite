"""Andromeda Code (22-dic): actividad en tres niveles, imágenes, Hilos y Contexto, títulos enteros, píxeles en las aprobaciones y barras iguales."""
import re

import pytest
from test_e2e_code_funciona import code, entrar, pide

FOTO = """import struct, zlib
c = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
open('foto.png', 'wb').write(b'\\x89PNG\\r\\n\\x1a\\n' + c(b'IHDR', struct.pack('>IIBBBBB', 64, 40, 8, 2, 0, 0, 0))
                             + c(b'IDAT', zlib.compress((b'\\0' + b'\\x30\\x60\\xc0' * 64) * 40)) + c(b'IEND', b''))
print('foto lista')
"""
LARGA = "Revisa la función suma, haz una foto del resultado y dime qué ha pasado"


@pytest.mark.e2e
def test_actividad_imagenes_contexto_y_titulo(tmp_path):
    from playwright.sync_api import expect
    with code(tmp_path) as (p, root):
        (root / "foto.py").write_text(FOTO, encoding="utf-8")
        p.evaluate("""()=>{window.barridos=0;new MutationObserver(l=>l.forEach(m=>m.addedNodes.forEach(n=>{if(n.classList?.contains('pixel-wipe')&&m.target.closest('.apc-host'))window.barridos++})))
          .observe(document.body,{childList:true,subtree:true})}""")
        pide(p, LARGA, {"name": "read_file", "args": {"path": "calc.py"}}, {"name": "run_command", "args": {"command": "python3 foto.py"}},
             {"name": "run_command", "args": {"command": "git no-existe"}})
        p.get_by_test_id("approval-once").click()
        expect(p.get_by_test_id("activity-images").locator("img")).to_be_visible()
        tarjeta = p.get_by_test_id("approval-card")
        expect(tarjeta).to_contain_text("git no-existe")
        p.wait_for_timeout(1100)                                                      # barrido y desplazamiento
        assert p.evaluate("window.barridos") == 2                                     # uno por permiso, aunque la tarjeta cambie de estado
        assert tarjeta.bounding_box()["y"] + tarjeta.bounding_box()["height"] <= p.locator("textarea[data-composer]").bounding_box()["y"]
        p.get_by_test_id("approval-once").click()
        expect(p.locator(".ag-head")).to_contain_text("Trabajó durante")
        # nivel 2: el bloque; nivel 3: la tarjeta del terminal
        bloque = p.get_by_test_id("activity-block").filter(has_text="2 comandos")
        if bloque.locator(".act-title").get_attribute("aria-expanded") == "false":
            bloque.locator(".act-title").click()
        expect(p.get_by_test_id("activity-images").locator("img")).to_have_js_property("naturalWidth", 64)
        for fila, texto, veredicto in ((0, "foto lista", "Correcto"), (1, "no-existe", "Falló")):
            bloque.locator("button.ag-step").nth(fila).click()
            t = p.get_by_test_id("activity-card").nth(fila)
            expect(t).to_contain_text(texto)
            expect(t.get_by_test_id("activity-terminal")).to_have_text(("Python", "Git")[fila])
            expect(t.get_by_test_id("activity-verdict")).to_have_text(veredicto)
        # título entero en la cabecera y en la lista
        expect(p.locator(".topbar")).to_contain_text(LARGA)
        # lateral: Hilos y Contexto, con el mismo material que la barra izquierda
        p.get_by_test_id("code-dock-toggle").click()
        expect(p.get_by_test_id("code-sec-threads")).to_be_visible()
        expect(p.get_by_test_id("code-sec-context")).to_contain_text(re.compile(r"\d+ %"))
        p.wait_for_timeout(500)
        izq, der = p.evaluate("""()=>['.sidebar-anim','.code-side'].map(s=>{const c=getComputedStyle(document.querySelector(s))
          return [c.backgroundColor,c.backgroundImage,c.backdropFilter,c.borderTopColor,c.boxShadow].join('|')})""")
        assert izq == der
        p.get_by_test_id("code-launch-context").click()
        expect(p.get_by_test_id("context-pane")).to_contain_text("calc.py")
        p.get_by_test_id("code-panel-home").click()
        p.get_by_test_id("code-sec-new-thread").click()
        expect(p.get_by_test_id("thr-create")).to_be_visible()
        # recargar: el contexto y las imágenes siguen ahí
        p.reload()
        entrar(p)
        p.locator(".sb-row", has_text="Revisa la función").first.click()
        p.get_by_test_id("activity-images").locator("img").wait_for()
        p.get_by_test_id("code-dock-toggle").click()
        expect(p.get_by_test_id("context-use")).to_be_visible()


@pytest.mark.e2e
def test_renombrar_no_lo_deshace_el_siguiente_mensaje(tmp_path):
    from playwright.sync_api import expect
    with code(tmp_path) as (p, _):
        pide(p, LARGA)
        expect(p.locator(".topbar")).to_contain_text(LARGA)
        expect(p.locator(".ag-head, .msg-ai").first).to_be_visible()
        p.wait_for_timeout(1500)
        p.locator(".topbar .crumb").first.dblclick()
        campo = p.locator(".topbar input")
        campo.fill("Mi nombre")
        campo.press("Enter")
        expect(p.locator(".topbar")).to_contain_text("Mi nombre")
        pide(p, "otra cosa")
        p.wait_for_timeout(1500)
        expect(p.locator(".topbar")).to_contain_text("Mi nombre")
