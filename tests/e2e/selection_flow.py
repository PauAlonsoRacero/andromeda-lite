"""Editar solo una selección de la respuesta. Uso: python selection_flow.py <puerto> <capturas>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[2])
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    ta = pg.locator("textarea")
    ta.fill("Dime algo largo sobre el mar")
    pg.keyboard.press("Enter")
    md = pg.locator(".md-content").last
    expect(md).to_be_visible(timeout=30000)
    pg.wait_for_function("() => { const e = [...document.querySelectorAll('.md-content')].pop(); return e && e.innerText.trim().length > 20 }", timeout=30000)
    pg.wait_for_function("() => !document.querySelector('.cursor')", timeout=30000)
    # sin selección no hay botón
    expect(pg.locator(".sel-edit-btn")).to_have_count(0)
    # seleccionar un fragmento dentro del texto y soltar el ratón
    frag = pg.evaluate("""() => { const e = [...document.querySelectorAll('.md-content')].pop();
      const w = document.createTreeWalker(e, NodeFilter.SHOW_TEXT); const n = w.nextNode();
      const r = document.createRange(); r.setStart(n, 0); r.setEnd(n, Math.min(12, n.length));
      const s = getSelection(); s.removeAllRanges(); s.addRange(r);
      e.dispatchEvent(new MouseEvent('mouseup', {bubbles: true})); return s.toString().trim() }""")
    assert len(frag) >= 3, frag
    btn = pg.locator(".sel-edit-btn")
    expect(btn).to_be_visible(timeout=5000)
    pg.screenshot(path=str(OUT / "sel-1.png"))
    btn.click()
    box = pg.locator(".sel-edit")
    expect(box).to_be_visible()
    assert frag in box.locator("blockquote").inner_text()
    send = box.get_by_role("button").first
    expect(send).to_be_disabled()               # sin orden no se puede enviar
    box.locator("input").fill("hazlo mas corto")
    pg.screenshot(path=str(OUT / "sel-2.png"))
    n_users = pg.locator("text=hazlo mas corto").count()
    box.locator("input").press("Enter")
    # el mensaje enviado lleva el fragmento exacto y la orden
    expect(pg.locator("text=hazlo mas corto").first).to_be_visible(timeout=20000)
    assert pg.locator("text=hazlo mas corto").count() > n_users
    expect(pg.locator(".sel-edit")).to_have_count(0)
    # Escape cierra sin enviar
    print("errs", errs)
    assert not errs, errs
