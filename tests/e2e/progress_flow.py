"""Panel de Progreso derivado del registro de eventos (Fase 4). Uso: python progress_flow.py <puerto> <carpeta_capturas>
Comprueba: pasos con raíl, menú de Usado, 0/1/60 elementos."""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, OUT, DATA = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'backend'))
from app.eventlog import get_eventlog  # noqa: E402


def seed(S):
    """Los eventos del registro se guardan por conversación: se siembran en la que acaba de crear el chat."""
    log = get_eventlog(DATA)
    log.append(S, "state_change", {"state": "started"}, run_id="r1")
    plan = lambda a, b, c: {"steps": [{"text": "Leer los documentos", "status": a}, {"text": "Escribir el informe", "status": b}, {"text": "Revisar", "status": c}]}  # noqa: E731
    log.append(S, "todo_update", plan("in_progress", "pending", "pending"), run_id="r1")
    for i in range(60):
        log.append(S, "file_read", {"path": f"docs/f{i}.md"}, run_id="r1")
    log.append(S, "todo_update", plan("done", "in_progress", "pending"), run_id="r1")
    for u in ("https://anthropic.com/a", "https://www.anthropic.com/b", "https://example.org/x"):
        log.append(S, "web_fetch", {"url": u}, run_id="r1")
    log.append(S, "output_created", {"name": "informe.docx", "path": "outputs/informe.docx", "kind": "docx", "sha256": "1"}, run_id="r1")
    log.append(S, "todo_update", plan("done", "done", "done"), run_id="r1")
    log.append(S, "state_change", {"state": "done"}, run_id="r1")
    log.flush()

OUT.mkdir(parents=True, exist_ok=True)
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    expect(pg.locator("button.sp-trigger")).to_have_count(0)     # chat nuevo (sin mensajes): el botón de progreso no aparece
    ta = pg.locator("textarea")
    ta.fill("hola"); pg.keyboard.press("Enter")
    expect(pg.locator("button.sp-trigger")).to_be_visible(timeout=20000)   # ya hay conversación
    cid = pg.wait_for_function("""() => JSON.parse(localStorage.getItem('andromeda_conversations') || '[]')[0]?.id""", timeout=15000).json_value()
    seed(cid)
    pg.locator("button.sp-trigger").click()
    steps = pg.locator(".sp-step-row")                            # los pasos informan: ya no se pulsan (frontend/test/uxn_agente_a)
    expect(steps).to_have_count(3, timeout=8000)
    expect(pg.locator(".sp-it.en_curso")).to_have_count(0)           # la ejecución terminó: nada «en curso»
    expect(steps.nth(2)).to_have_attribute("aria-current", "step")   # sin ejecución activa, el seleccionado es el último
    expect(pg.locator(".sp-ro")).to_have_count(0)                    # y no hay modo consulta
    pg.screenshot(path=str(OUT / "progreso.png"))
    expect(pg.locator(".action-log18 li")).to_have_count(64)
    # Solo aparecen recursos usados.
    # Orden actual de UsedMenu (manda el código): web, memoria, carpetas, documentos, skills.
    rows = pg.locator(".sp-used-btn")
    expect(rows).to_have_count(2)
    # las lecturas de archivos se agrupan por carpeta («Carpetas»); «Documentos del proyecto» es solo RAG (vacío aquí)
    carpetas = rows.nth(1)
    expect(carpetas).to_contain_text("60")
    expect(carpetas).to_be_enabled()
    carpetas.click()
    menu = pg.locator(".sp-menu")
    expect(menu).to_be_visible()
    expect(menu).to_contain_text("docs")
    assert menu.locator("[role=menuitem]").count() == 60, "las 60 lecturas aparecen bajo su carpeta"
    pg.keyboard.press("Escape")
    expect(menu).to_have_count(0)
    web = rows.nth(0)
    web.scroll_into_view_if_needed()
    web.focus()                                                       # el foco de teclado también abre el menú
    pg.wait_for_timeout(600)
    expect(pg.locator(".sp-menu")).to_contain_text("anthropic.com", timeout=4000)
    pg.keyboard.press("Escape")
    pg.mouse.move(5, 5)
    pg.wait_for_timeout(500)
    expect(rows).to_have_count(2)
    pg.screenshot(path=str(OUT / "usado.png"))
    assert not errs, errs
