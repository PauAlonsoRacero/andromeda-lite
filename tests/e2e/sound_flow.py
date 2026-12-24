"""Sonidos v2 (SND-03/05): archivos del manifiesto, niveles, muestra en Ajustes, silencio y sin osciladores.
Uso: python sound_flow.py <puerto> <carpeta_workspace> <carpeta_capturas>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
STUB = """
window.__src = 0; window.__osc = 0; window.__stops = 0;
class G { constructor(){ this.gain = { value: 1 } } connect(){} }
class S { constructor(){ window.__src++ } connect(){} start(){} stop(){ window.__stops++ } }
window.AudioContext = class { constructor(){ this.state='running'; this.currentTime=0; this.destination={} }
  createGain(){ return new G() } createOscillator(){ window.__osc++; return { connect(){}, start(){}, stop(){}, frequency: {} } }
  createBufferSource(){ return new S() } decodeAudioData(ab, ok){ ok && ok({duration: .3}); return Promise.resolve({duration: .3}) }
  resume(){ return Promise.resolve() } };
"""
with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1400, "height": 860})
    ctx.add_init_script(STUB)
    pg = ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_timeout(1200)
    pg.evaluate("""async () => { const t = (await (await fetch('/')).text()).match(/andromeda-session-token[^>]*content="([^"]+)"/);
      const h = {'Content-Type': 'application/json'}; if (t) h['X-Andromeda-Token'] = t[1];
      await fetch('/api/uistate/onboarding_done', {method: 'PUT', headers: h, body: JSON.stringify({value: 'true'})}) }""")
    pg.evaluate("localStorage.setItem('andromeda_sound_on','true'); localStorage.setItem('andromeda_sound_volume','0.8'); localStorage.setItem('andromeda_sound_level', JSON.stringify('complete'))")
    pg.reload()
    pg.wait_for_timeout(2500)
    # Los archivos del manifiesto se sirven y decodifican
    assert pg.evaluate("fetch('/sounds/manifest.json').then(r => r.ok)"), "no se sirve el manifiesto"
    # Sin gesto del usuario el audio está bloqueado: «ready» espera al primero
    assert pg.evaluate("window.__src") == 0, "sonó antes de cualquier gesto"
    pg.mouse.click(700, 400)
    pg.wait_for_timeout(500)
    assert pg.evaluate("window.__src") >= 1, "no sonó el arranque tras el primer gesto"
    assert pg.get_by_role("button", name="Sounds").count() == 0, "queda un botón de sonido fuera de Configuración"
    pg.keyboard.press("ControlOrMeta+,")
    pg.wait_for_timeout(500)
    pg.locator(".cfg-nav [data-section=voice]").click()
    pg.locator("[data-merged=sounds]").scroll_into_view_if_needed()
    expect(pg.get_by_role("group", name="Sound level")).to_be_visible()
    pg.screenshot(path=str(OUT / "snd-1-settings.png"))
    # Muestra al mover el volumen
    pg.evaluate("window.__src = 0")
    pg.get_by_role("slider", name="Volume").fill("100")
    pg.wait_for_timeout(200)
    assert pg.evaluate("window.__src") >= 1, "no sonó la muestra del volumen"
    # Apagado: no suena nada
    pg.get_by_role("group", name="Sound level").get_by_role("button", name="Off").click()
    pg.wait_for_timeout(300)
    assert pg.evaluate("localStorage.getItem('andromeda_sound_on')") == "false"
    pg.evaluate("window.__src = 0")
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(400)
    pg.get_by_role("button", name="New conversation").or_(pg.locator("aside button").first).first.click()
    pg.wait_for_timeout(300)
    assert pg.evaluate("window.__src") == 0, "sonó estando apagado"
    assert pg.evaluate("window.__osc") == 0, "el motor v2 no debe usar osciladores"
    print("errs", errs)
    assert not errs, errs
