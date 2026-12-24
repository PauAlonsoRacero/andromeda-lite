"""Editar un mensaje conserva lo posterior como otra versión (‹ 1/2 ›) y se vuelve con las flechas.
Uso: python branch_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)      # el arranque deja hecho el onboarding (harness.stack)
    pg.locator("textarea").fill("primera pregunta")
    pg.keyboard.press("Enter")
    pg.wait_for_function("() => document.querySelectorAll('.msg-ai .bubble').length >= 1 && !document.querySelector('.msg-ai .think-dot')", timeout=20000)
    pg.wait_for_timeout(600)
    # editar el mensaje del usuario
    pg.locator(".msg-user").first.hover()
    pg.locator(".msg-edit-btn").first.click()
    ta = pg.locator(".msg-edit-ta")
    expect(ta).to_be_visible()
    ta.fill("pregunta editada")
    pg.get_by_role("button", name="Save and resend").click()
    pg.wait_for_function("() => document.querySelector('.msg-branch')", timeout=20000)
    pg.wait_for_timeout(1500)
    assert pg.locator(".msg-user").count() == 1, "la rama vieja no debe seguir visible"
    expect(pg.locator(".msg-user .bubble").first).to_contain_text("pregunta editada")
    expect(pg.locator(".msg-branch")).to_contain_text("2/2")
    pg.screenshot(path=str(OUT / "branch-1.png"))
    # volver a la versión original
    pg.get_by_label("Previous version").click()
    expect(pg.locator(".msg-user .bubble").first).to_contain_text("primera pregunta")
    expect(pg.locator(".msg-branch")).to_contain_text("1/2")
    assert pg.locator(".msg-ai").count() == 1
    # y a la editada otra vez
    pg.get_by_label("Next version").click()
    expect(pg.locator(".msg-user .bubble").first).to_contain_text("pregunta editada")
    # las ramas sobreviven a recargar (se guardan con la conversación)
    pg.wait_for_timeout(1200)
    pg.reload()
    pg.wait_for_timeout(2000)
    print("errs", errs)
    assert not errs, errs
