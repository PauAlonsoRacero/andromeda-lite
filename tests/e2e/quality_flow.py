"""MLOps fase 4: calidad percibida con intervalo y aviso de pocos votos.
Uso: python quality_flow.py <puerto> <ws> <capturas>"""
import pathlib
import sys

from playwright.sync_api import expect, sync_playwright

PORT, OUT = sys.argv[1], pathlib.Path(sys.argv[3])
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1400, "height": 1000})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(f"http://127.0.0.1:{PORT}/")
    pg.wait_for_timeout(1200)
    pg.evaluate("""async () => { const t = (await (await fetch('/')).text()).match(/andromeda-session-token[^>]*content="([^"]+)"/);
      const h = {'Content-Type': 'application/json'}; if (t) h['X-Andromeda-Token'] = t[1];
      await fetch('/api/uistate/onboarding_done', {method: 'PUT', headers: h, body: JSON.stringify({value: 'true'})});
      for (let i = 0; i < 5; i++) await fetch('/api/feedback', {method: 'POST', headers: h, body: JSON.stringify({request_id: 'r' + i, positive: i < 4, model: 'qwen3:4b'})}) }""")
    pg.reload()
    pg.wait_for_timeout(2000)
    pg.get_by_role("button", name="Analytics").click()
    pg.get_by_role("tab", name="Quality", exact=True).click()
    q = pg.get_by_role("region", name="Perceived quality")
    expect(q).to_be_visible()
    expect(q.get_by_role("status")).to_contain_text("Only 5 votes: 25 more are needed")
    expect(q.locator("tbody tr")).to_have_count(2)
    expect(q.locator("tbody tr").first).to_contain_text("80 %")
    expect(q.locator("tbody tr").first).to_contain_text("○")        # sin votos suficientes: sin estado de color
    expect(q.locator("tbody tr").nth(1)).to_contain_text("qwen3:4b")
    pg.screenshot(path=str(OUT / "q-1.png"), full_page=True)
    print("errs", errs)
    assert not errs, errs
