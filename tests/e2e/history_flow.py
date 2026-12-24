"""Historial: Fijados, proyectos desplegables y fijar/desfijar.
Uso: python history_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import json
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
convs = [
    {"id": "c1", "title": "Chat fijado", "favorite": True, "messages": [], "createdAt": "2026-01-01"},
    {"id": "c2", "title": "Dentro del proyecto", "projectId": "p1", "messages": [], "createdAt": "2026-01-02"},
    {"id": "c3", "title": "Suelto reciente", "messages": [], "createdAt": "2026-01-03"},
]
projects = [{"id": "p1", "name": "Proyecto Zeta", "conversationIds": ["c2"]}]
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_timeout(1200)
    pg.evaluate("""async () => { const t = (await (await fetch('/')).text()).match(/andromeda-session-token[^>]*content="([^"]+)"/);
      const h = {'Content-Type': 'application/json'}; if (t) h['X-Andromeda-Token'] = t[1];
      await fetch('/api/uistate/onboarding_done', {method: 'PUT', headers: h, body: JSON.stringify({value: 'true'})}) }""")
    pg.evaluate("([c, pr]) => { localStorage.setItem('andromeda_conversations', c); localStorage.setItem('andromeda_projects', pr); localStorage.setItem('andromeda.project.pins', JSON.stringify(['p1'])) }",
                [json.dumps(convs), json.dumps(projects)])
    pg.reload()
    pg.wait_for_timeout(2500)
    side = pg.locator("aside")
    # Fijados visible y desplegado por defecto
    expect(side.get_by_text("Chat fijado")).to_be_visible()
    expect(side.get_by_text("Suelto reciente")).to_be_visible()
    # El chat del proyecto está plegado hasta abrir la carpeta
    expect(side.get_by_text("Dentro del proyecto")).not_to_be_visible()
    side.get_by_role("button", name="Proyecto Zeta").click()
    expect(side.get_by_text("Dentro del proyecto")).to_be_visible()
    pg.screenshot(path=str(OUT / "hist-1-proyecto.png"))
    # Fijar un chat reciente → pasa a Fijados y sale de Recientes
    pg.locator(".sb-row", has_text="Suelto reciente").hover()
    pg.locator(".sb-row", has_text="Suelto reciente").get_by_role("button", name="Pin").click()
    expect(pg.locator(".sb-row", has_text="Suelto reciente")).to_have_count(1)
    expect(side.get_by_role("button", name="Pinned")).to_contain_text("2")
    # El estado de plegado persiste
    pg.reload()
    pg.wait_for_timeout(2500)
    expect(side.get_by_text("Dentro del proyecto")).to_be_visible()
    # Abrir un chat de proyecto lo activa
    side.get_by_text("Dentro del proyecto").click()
    expect(pg.locator(".sb-row.active", has_text="Dentro del proyecto")).to_have_count(1)
    pg.screenshot(path=str(OUT / "hist-2-activo.png"))
    print("errs", errs)
    assert not errs, errs
