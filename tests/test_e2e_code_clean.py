"""Andromeda Code limpio (22-dic): panel plegado, sin sugerencias ni rótulos, y todos los paneles se abren desde su lista."""
from pathlib import Path
import subprocess
import sys
import pytest

sys.path.insert(0,str(Path(__file__).parent/'e2e'))

@pytest.mark.e2e
def test_code_limpio(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright,expect
    with stack(tmp_path,fake_ollama=True) as (port,ws), sync_playwright() as pw:
        browser=pw.chromium.launch()
        p=browser.new_page(viewport=dict(width=1350,height=860),locale='es-ES')
        p.set_default_timeout(5000)
        errors=[]
        p.on('pageerror',lambda e: errors.append(str(e)))
        p.on('console',lambda m: errors.append(m.text[:150]) if '[ErrorBoundary:' in m.text else None)
        p.goto(f'http://127.0.0.1:{port}/')
        p.locator('textarea[data-composer]').wait_for()
        root=ws/'marte'
        root.mkdir()
        (root/'demo.py').write_text('x = 2')
        subprocess.run(['git','init','-q','-b','rama-de-prueba',str(root)],check=True)
        p.evaluate("""async path=>{
          const r=await fetch('/api/code/folders',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({path})})
          const d=await r.json()
          localStorage.setItem('andromeda_code_cfg',JSON.stringify({on:true,folderId:d.id||d.folder.id,permission:'ask'}))
        }""",str(root))
        p.reload()
        p.locator("textarea").first.wait_for()
        p.locator('.sb-mode button').nth(1).click()
        p.get_by_test_id('code-start-ready').wait_for()
        bar=p.get_by_test_id('code-composer-bar')
        expect(bar.locator('button')).to_have_count(4)                               # carpeta, entorno, permisos y modelo
        expect(bar).not_to_contain_text('rama-de-prueba')                            # la rama ya no se enseña aquí
        expect(p.locator('.topbar [data-pane], .topbar .code-htool')).to_have_count(0)
        expect(p.get_by_test_id('code-panel')).to_have_count(0)                      # plegado por defecto
        expect(p.locator('.code-start-list')).to_have_count(0)                       # sin sugerencias ni recientes con carpeta elegida
        p.get_by_test_id('code-dock-toggle').click()
        panes=p.locator('.code-launch button[data-pane]')
        expect(panes).to_have_count(13)
        todos=panes.evaluate_all('els=>els.map(e=>e.dataset.pane)')
        for k in todos:
            print(k,flush=True)
            p.locator(f'.code-launch [data-pane="{k}"]').click()
            expect(p.locator(f'#code-tp-{k}')).to_be_visible()
            p.wait_for_timeout(340)
            assert not errors, (k,errors)
            if k!=todos[-1]:                                                         # cerrar el último pliega el lateral; el botón lo reabre con la lista
                p.get_by_test_id('code-panel-close').click()
                expect(p.get_by_test_id('code-panel')).to_have_count(0)
                p.get_by_test_id('code-dock-toggle').click()
        p.set_viewport_size(dict(width=850,height=680))
        p.wait_for_timeout(400)
        p.get_by_test_id('code-panel-close').click()
        assert not errors
        expect(p.get_by_test_id('code-panel')).to_be_hidden()
        expect(p.locator('textarea[data-composer]')).to_be_visible()
        browser.close()
