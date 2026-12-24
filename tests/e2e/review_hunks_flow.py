"""CODE-06: revisión por bloque con teclado en Chromium real (A acepta, R rechaza, ↑↓ mueven el foco; conflicto con edición a mano).
El turno del agente se siembra directamente en el almacén de versiones (mismo directorio de datos que el servidor): aquí se prueba la interfaz."""
import os
import pathlib
import sys

PORT, PROJ, OUT, DATA = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]), sys.argv[4]
ROOT = pathlib.Path(__file__).resolve().parents[2]
os.environ["ANDROMEDA_DATA_DIR"] = DATA
sys.path.insert(0, str(ROOT / "backend"))

from playwright.sync_api import expect, sync_playwright  # noqa: E402

OUT.mkdir(parents=True, exist_ok=True)
PROJ.mkdir(parents=True, exist_ok=True)
ANTES = b"uno\r\ndos\r\ntres\r\ncuatro\r\ncinco\r\nseis\r\nsiete\r\nocho\r\nnueve\r\nequis\r\ndiez"          # CRLF y sin salto final
DESPUES = b"uno\r\nDOS\r\ntres\r\ncuatro\r\nCINCO\r\nseis\r\nsiete\r\nocho\r\nNUEVE\r\nequis\r\ndiez\r\nonce"
F = PROJ / "a.txt"
F.write_bytes(ANTES)

from app.core.version_store import store_for  # noqa: E402
st = store_for(PROJ)
cp = st.begin("c1", "job", "agente")
st.write(cp, "a.txt", DESPUES)

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_context(viewport={"width": 1400, "height": 900}).new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    # «Revisión» enseña solo lo de la conversación abierta: aquí el turno se ha fabricado a mano en la conversación «c1»
    pg.route("**/review?conv=*", lambda r: r.continue_(url=r.request.url.split("?")[0] + "?conv=c1"))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_selector("textarea", timeout=20000)
    fid = pg.evaluate("""async (path) => { const r = await fetch('/api/code/folders', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({path})}); const d = await r.json(); return d.id || d.folder.id }""", str(PROJ))
    pg.evaluate("(cfg) => localStorage.setItem('andromeda_code_cfg', JSON.stringify(cfg))", {"on": True, "folderId": fid, "profile": "", "permission": "accept_edits", "projectMcp": False})
    pg.reload(); pg.wait_for_selector("textarea", timeout=20000)
    pg.locator(".sb-mode button").nth(1).click()
    ta = pg.locator("textarea[data-composer]")
    ta.fill("hola"); ta.press("Enter")                                  # la conversación existe desde el primer mensaje
    expect(pg.locator(".msg-ai, .ag-head").first).to_be_visible(timeout=20000)
    pg.get_by_test_id("code-dock-toggle").click()                       # primero sale el resumen: Hilos, Contexto y paneles
    pg.get_by_test_id("code-launch-changes").click()
    pg.locator(".code-cp").first.click()
    hunks = pg.get_by_test_id("review-hunk")
    expect(hunks).to_have_count(4, timeout=15000)            # DOS, CINCO, NUEVE y el final «diez» → «diez\r\nonce»
    expect(pg.get_by_test_id("review-file")).to_have_attribute("data-state", "pending")
    # accesibilidad: cada bloque se anuncia con su posición y estado, y es alcanzable con el teclado
    expect(hunks.nth(0)).to_have_attribute("aria-label", "Block 1 of 4: Not reviewed")
    expect(hunks.nth(0)).to_have_attribute("tabindex", "0")
    expect(hunks.nth(0)).to_have_attribute("aria-keyshortcuts", "A R ArrowUp ArrowDown")
    assert pg.get_by_test_id("hunk-reject").first.get_attribute("aria-label").startswith("Reject block")
    pg.screenshot(path=str(OUT / "bloques.png"))

    # R sobre el primer bloque: lo rechaza en el archivo real y el foco pasa al siguiente
    hunks.nth(0).focus()
    pg.keyboard.press("r")
    expect(hunks.nth(0)).to_have_attribute("data-state", "rejected", timeout=10000)
    expect(pg.locator('[data-testid="review-hunk"][data-index="1"]')).to_be_focused()
    assert F.read_bytes() == b"uno\r\ndos\r\ntres\r\ncuatro\r\nCINCO\r\nseis\r\nsiete\r\nocho\r\nNUEVE\r\nequis\r\ndiez\r\nonce"
    expect(pg.get_by_test_id("review-file")).to_have_attribute("data-state", "partial")
    # A acepta (no toca el archivo); ↓ y ↑ mueven el foco sin dar la vuelta
    pg.keyboard.press("a")
    expect(pg.locator('[data-testid="review-hunk"][data-index="1"]')).to_have_attribute("data-state", "accepted", timeout=10000)
    expect(pg.locator('[data-testid="review-hunk"][data-index="2"]')).to_be_focused()
    pg.keyboard.press("ArrowUp")
    expect(pg.locator('[data-testid="review-hunk"][data-index="1"]')).to_be_focused()
    # con el ratón/teclado en los botones: rechazar el tercero con su botón
    pg.locator('[data-testid="review-hunk"][data-index="2"] [data-testid="hunk-reject"]').click()
    expect(pg.locator('[data-testid="review-hunk"][data-index="2"]')).to_have_attribute("data-state", "rejected", timeout=10000)
    assert F.read_bytes() == b"uno\r\ndos\r\ntres\r\ncuatro\r\nCINCO\r\nseis\r\nsiete\r\nocho\r\nnueve\r\nequis\r\ndiez\r\nonce"
    # un bloque rechazado solo ofrece «volver a aplicar»; el cuarto sigue pendiente (final sin salto de línea)
    expect(pg.locator('[data-testid="review-hunk"][data-index="2"] [data-testid="hunk-accept"]')).to_have_text("Apply again")
    expect(pg.locator('[data-testid="review-hunk"][data-index="2"] [data-testid="hunk-reject"]')).to_have_count(0)
    pg.locator('[data-testid="review-hunk"][data-index="3"] [data-testid="hunk-reject"]').click()
    expect(pg.locator('[data-testid="review-hunk"][data-index="3"]')).to_have_attribute("data-state", "rejected", timeout=10000)
    assert F.read_bytes() == b"uno\r\ndos\r\ntres\r\ncuatro\r\nCINCO\r\nseis\r\nsiete\r\nocho\r\nnueve\r\nequis\r\ndiez"     # sin salto final, como estaba
    # volver a aplicar el tercero
    pg.locator('[data-testid="review-hunk"][data-index="2"] [data-testid="hunk-accept"]').click()
    expect(pg.locator('[data-testid="review-hunk"][data-index="2"]')).to_have_attribute("data-state", "accepted", timeout=10000)
    assert F.read_bytes() == b"uno\r\ndos\r\ntres\r\ncuatro\r\nCINCO\r\nseis\r\nsiete\r\nocho\r\nNUEVE\r\nequis\r\ndiez"
    expect(pg.get_by_test_id("review-file")).to_have_attribute("data-state", "mixed")
    pg.screenshot(path=str(OUT / "bloques-revisados.png"))

    # el usuario edita a mano → un bloque suelto ya no se puede tocar: aviso y el archivo queda como lo dejó
    F.write_bytes(b"a mano\n")
    pg.locator('[data-testid="review-hunk"][data-index="1"]').focus()
    pg.keyboard.press("r")
    expect(pg.get_by_role("status").filter(has_text="edited this file after the agent")).to_be_visible(timeout=10000)
    assert F.read_bytes() == b"a mano\n"
    assert not errs, errs
    b.close()
