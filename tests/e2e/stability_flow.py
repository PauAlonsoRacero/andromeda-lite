"""VIS-07: Enviar/Detener y Aprobar no se mueven al aparecer avisos (adjunto, actividad, aprobación, cola, medidor, estado).
Uso: python stability_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>
Mide la caja del botón Enviar/Detener en cada momento y la de Permitir mientras está la aprobación. Tolerancia: 1 px."""
import json
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, WS, OUT = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
(WS / "informe.md").write_text("# viejo\n", encoding="utf-8")
TOL = 1.0


def caja(pg, sel):
    pg.wait_for_timeout(450)                                  # deja terminar animaciones de entrada
    b = pg.locator(sel).first.bounding_box()
    return [round(b["x"], 1), round(b["y"], 1), round(b["width"], 1), round(b["height"], 1)]


with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    ta = pg.locator("textarea")
    from harness import enable_agent
    enable_agent(pg)
    # 1) trabajo del agente que pide aprobación: actividad + diálogo
    ta.fill("Resume el contexto y guarda un informe")
    pg.keyboard.press("Enter")
    expect(pg.get_by_role("alertdialog")).to_be_visible(timeout=20000)
    m = {"aprobacion": caja(pg, "[data-send-btn]")}
    allow1 = caja(pg, "[role=alertdialog] >> text=Allow")
    # 2) cola mientras se espera la aprobación
    ta.fill("segundo mensaje en cola " + "detalle " * 1001)
    pg.keyboard.press("Enter")
    pg.locator("details:has([data-testid=message-queue]) summary").click()
    expect(pg.get_by_text("segundo mensaje en cola")).to_be_visible()
    m["cola"] = caja(pg, "[data-send-btn]")
    allow2 = caja(pg, "[role=alertdialog] >> text=Allow")
    pg.screenshot(path=str(OUT / "estab-1-cola.png"))
    pg.get_by_test_id("approval-once").click()
    expect(pg.get_by_text("Listo: he creado informe.md").first).to_be_visible(timeout=30000)
    expect(pg.get_by_role("alertdialog")).to_be_visible(timeout=30000)
    m["segundo_trabajo"] = caja(pg, "[data-send-btn]")
    pg.get_by_test_id("approval-once").click()
    pg.wait_for_function("() => !document.querySelector('[data-send-btn]')?.textContent.includes('✕')", timeout=30000)
    m["reposo"] = caja(pg, "[data-send-btn]")                # con medidor de contexto y la conversación ya hecha
    pg.screenshot(path=str(OUT / "estab-2-reposo.png"))
    # 3) adjunto (pegado largo)
    pg.evaluate("""() => { const ta = document.querySelector('textarea'); ta.focus();
      const dt = new DataTransfer(); dt.setData('text/plain', 'línea\\n'.repeat(800));
      ta.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true})) }""")
    m["adjunto"] = caja(pg, "[data-send-btn]")
    pg.screenshot(path=str(OUT / "estab-3-adjunto.png"))
    # 4) línea de estado bajo el compositor (modo imagen: «describe la imagen…»)
    pg.get_by_test_id("chat-modes").click()
    pg.get_by_role("menuitemcheckbox", name="Create image").click()
    pg.wait_for_selector(".vc-status", timeout=5000)
    m["estado_bajo_compositor"] = caja(pg, "[data-send-btn]")
    pg.screenshot(path=str(OUT / "estab-4-estado.png"))
    b.close()

ref = m["reposo"]
mov = {k: v for k, v in m.items() if any(abs(a - c) > TOL for a, c in zip(v[:2], ref[:2], strict=True))}
out = {"cajas": m, "permitir": [allow1, allow2], "se_mueve": sorted(mov)}
print(json.dumps(out, ensure_ascii=False))
assert not mov, f"el botón Enviar/Detener se mueve: {mov} (referencia {ref})"
assert all(abs(a - c) <= TOL for a, c in zip(allow1[:2], allow2[:2], strict=True)), "Permitir se mueve al llegar la cola"
