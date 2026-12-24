"""Tareas programadas: crear, ejecutar ahora (resultado visible), desactivar y borrar desde su ventana (paleta).
Uso: python schedule_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import pathlib
import sys

from playwright.sync_api import sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    chats = []
    pg.on("request", lambda r: chats.append(r.url) if r.method == "POST" and "/api/chat" in r.url else None)
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)

    def abrir():
        pg.keyboard.press("ControlOrMeta+k")
        pg.locator(".pal input").fill("Scheduled tasks")
        pg.locator(".pal").get_by_text("Scheduled tasks", exact=True).first.click()
        pg.locator(".sch-modal").wait_for(timeout=5000)

    abrir()
    pg.get_by_text("No tasks yet.").wait_for(timeout=5000)
    # crear una tarea diaria
    pg.get_by_role("button", name="New task").click()
    pg.get_by_label("Name", exact=True).fill("Resumen de la mañana")
    pg.get_by_label("What it should do").fill("Resume lo importante del día")
    pg.get_by_role("button", name="Create", exact=True).click()
    card = pg.locator(".sch-card", has_text="Resumen de la mañana")
    card.wait_for(timeout=5000)
    assert "Every day at 08:00" in card.inner_text(), card.inner_text()
    pg.screenshot(path=str(OUT / "sched-1.png"))
    # un formulario inválido muestra el motivo y no crea nada
    pg.get_by_role("button", name="New task").click()
    pg.get_by_role("button", name="Create", exact=True).click()
    pg.locator(".sch-err").wait_for(timeout=5000)
    pg.get_by_role("button", name="Cancel").click()
    assert pg.locator(".sch-card").count() == 1
    # ejecutar ahora → resultado del modelo simulado, sin pasar por el chat
    card.get_by_role("button", name="Run now").click()
    card.get_by_text("Done").wait_for(timeout=20000)
    card.locator(".sch-out").wait_for(timeout=5000)           # tras ejecutarla a mano el resultado se abre solo
    assert "informe.md" in card.locator(".sch-out").inner_text()
    assert not chats, "una tarea programada no debe usar la ruta del chat"
    pg.screenshot(path=str(OUT / "sched-2.png"))
    # desactivar (persiste) y borrar
    card.get_by_role("switch").click()
    pg.wait_for_timeout(800)
    pg.reload()
    pg.wait_for_timeout(1500)
    abrir()
    card = pg.locator(".sch-card", has_text="Resumen de la mañana")
    card.wait_for(timeout=5000)
    assert "off" in (card.get_attribute("class") or "")
    card.get_by_role("button", name="Delete").click()
    pg.locator("dialog.and-dialog button[value=yes]").click()
    pg.get_by_text("No tasks yet.").wait_for(timeout=5000)
    print("errs", errs)
    assert not errs, errs
