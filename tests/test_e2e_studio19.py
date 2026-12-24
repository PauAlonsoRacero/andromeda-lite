"""Recorrido de Ajustes sobre un perfil temporal (los paneles de Code, en test_e2e_code_clean.py)."""
import os
from pathlib import Path
import sys
import pytest

sys.path.insert(0,str(Path(__file__).parent/'e2e'))

@pytest.mark.e2e
def test_studio19(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright,expect
    with stack(tmp_path,fake_ollama=True) as (port,ws), sync_playwright() as pw:
        browser=pw.chromium.launch(args=["--disable-3d-apis"])
        p=browser.new_page(viewport=dict(width=1350,height=860),locale='es-ES')
        p.set_default_timeout(5000)
        errors=[]
        p.on('pageerror',lambda e: errors.append(str(e)))
        p.on('console',lambda m: errors.append(m.text[:150]) if '[ErrorBoundary:' in m.text else None)
        def snap(name):
            if os.getenv('STUDIO_SHOTS'):
                p.screenshot(path=str(Path(os.environ['STUDIO_SHOTS'])/(name+'.png')))
        p.goto(f'http://127.0.0.1:{port}/')
        p.locator('textarea[data-composer]').wait_for()
        p.evaluate("window.dispatchEvent(new CustomEvent('andromeda:open-settings',{detail:'general'}))")
        nav=p.locator('.cfg-nav [data-section]')
        expect(nav).to_have_count(12)                 # sin «Tareas programadas» (23-dic)
        for group, merged in [('profile','plan'), ('voice','sounds'), ('general','device'), ('general','alerts')]:
            p.locator(f'[data-section="{group}"].cfg-item').click()
            expect(p.locator(f'[data-merged="{merged}"]')).to_be_visible()
        switch = p.locator('.cfg-content [role=switch]').first
        initial = switch.get_attribute('aria-checked')
        switch.click()
        changed = 'false' if initial == 'true' else 'true'
        expect(switch).to_have_attribute('aria-checked', changed)
        assert p.evaluate("localStorage.getItem('andromeda_stream')") == changed
        p.reload()
        p.locator('textarea[data-composer]').wait_for()
        p.evaluate("window.dispatchEvent(new CustomEvent('andromeda:open-settings',{detail:'general'}))")
        expect(switch).to_have_attribute('aria-checked', changed)
        switch.click()
        ids=nav.evaluate_all('els=>els.map(e=>e.dataset.section)')
        for k in ids:
            p.locator(f'[data-section="{k}"].cfg-item').click()
            p.wait_for_timeout(330)
            assert not errors, (k,errors)
            assert p.locator('.cfg-content').inner_text().strip(), k
            assert p.locator('.cfg-content').evaluate('e=>e.scrollWidth<=e.clientWidth+1'), k
            if k in ['general','models','appearance','privacy','capabilities']:snap(k)
        p.set_viewport_size(dict(width=670,height=720))
        p.locator('.cfg-search input').fill('appearance')
        expect(nav).to_have_count(1)
        p.locator('.cfg-search input').press('Enter')
        p.wait_for_timeout(300)
        snap('small')
        p.locator('.cfg-close').click()
        assert not errors
        browser.close()
