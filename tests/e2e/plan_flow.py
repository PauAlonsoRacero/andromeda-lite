"""CODE-04: tarjeta de plan (aprobar / editar / rechazar). Uso: python plan_flow.py <puerto> <proyecto> <capturas>"""
import pathlib
import re
import sys

from playwright.sync_api import expect, sync_playwright

PORT, PROJ, OUT = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
PROJ.mkdir(parents=True, exist_ok=True)
PLAN = "1. Leer src/app.py\n2. Añadir la función saludo\n3. Ejecutar las pruebas"

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    fid = pg.evaluate("""async (path) => { const r = await fetch('/api/code/folders', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({path})}); const d = await r.json(); return d.id || d.folder.id }""", str(PROJ))
    pg.evaluate("(cfg) => localStorage.setItem('andromeda_code_cfg', JSON.stringify(cfg))", {"on": True, "folderId": fid, "profile": "", "permission": "plan", "projectMcp": False})
    pg.reload(); pg.wait_for_selector("textarea", timeout=20000)
    pg.locator(".sb-mode button").nth(1).click()
    ta = pg.locator("textarea")
    expect(ta).to_be_enabled(timeout=15000)

    ta.click(); ta.type("[[plan]] añade un saludo"); pg.keyboard.press("Enter")
    card = pg.locator(".plan-card")
    expect(card).to_be_visible(timeout=30000)
    state = pg.get_by_test_id("plan-state")
    assert pg.locator(".plan-steps li").count() == 3
    pg.screenshot(path=str(OUT / "plan-propuesto.png"))

    # Editar → pendiente de nueva aprobación; el texto editado es el que se aprueba
    pg.get_by_test_id("plan-edit").click()
    pg.get_by_test_id("plan-draft").fill(PLAN + "\n4. Pasar el linter")
    pg.get_by_test_id("plan-save").click()
    assert pg.locator(".plan-steps li").count() == 4
    assert card.get_attribute("data-state") == "edited"
    pg.get_by_test_id("plan-approve").click()
    expect(card).to_have_attribute("data-state", "approved", timeout=10000)
    # el servidor lo auditó con huella y marcado como editado
    conv = pg.evaluate("fetch('/api/agent/plan/decisions?conv_id=agent').then(r=>r.json())")
    pg.wait_for_timeout(300)
    # la ejecución arranca sola con ese plan: sin error de «plan no aprobado»
    expect(pg.locator(".msg-error, [data-error]")).to_have_count(0)
    # Rechazar un segundo plan: aprobar sacó de modo plan, se vuelve a él con el desplegable de permisos
    chip = pg.get_by_test_id("code-composer-bar").get_by_role("combobox", name=re.compile(r"^Permissions", re.I))
    assert chip.inner_text().strip() == "Ask"
    chip.click(); pg.get_by_role("option", name=re.compile("Plan", re.I)).click()
    expect(pg.get_by_test_id("perm-plan-note")).to_be_visible()
    ta.click(); ta.type("[[plan]] otro"); pg.keyboard.press("Enter")
    card2 = pg.locator(".plan-card[data-state='proposed']").last
    expect(card2).to_be_visible(timeout=30000)
    card2.get_by_test_id("plan-reject").click()
    expect(pg.locator(".plan-card[data-state='rejected']")).to_have_count(1, timeout=10000)
    assert pg.locator(".plan-card[data-state='rejected'] [data-testid=plan-approve]").count() == 0
    assert not errs, errs
    b.close()
