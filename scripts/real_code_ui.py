"""Interfaz Code con Ollama local y un archivo sintético, sin aceptar operaciones."""
import json
import os
from pathlib import Path
import sys
import tempfile
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tests/e2e"))
from harness import stack

os.environ["ANDROMEDA_OLLAMA_BASE_URL"] = "http://127.0.0.1:11434"
with tempfile.TemporaryDirectory() as tmp, stack(Path(tmp)) as (port, ws), sync_playwright() as pw:
    project = ws/"ejemplo"
    project.mkdir()
    sample = project/"ejemplo.py"
    source = "def sumar(a,b):\n    return a - b\n"
    sample.write_text(source, encoding="utf-8")
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={"width":1360,"height":840},locale="es-ES")
    page.set_default_timeout(10000)
    jobs,errors,tools = [],[],[]
    states = []
    page.on("pageerror",lambda e: errors.append(str(e)))
    def observe(response):
        if "/api/agent/jobs/" in response.url and "after=" in response.url and response.ok:
            info = response.json()
            if not states or states[-1]!=info.get("status"):
                states.append(info.get("status"))
                print(json.dumps({"states":states}),flush=True)
            for e in info.get("events",[]):
                if e.get("type")=="tool" and e.get("ok"):
                    tools.append(e["name"])
    page.on("response",observe)
    page.on("request",lambda r: jobs.append(r.post_data_json) if r.url.endswith("/api/agent/jobs") and r.method=="POST" else None)
    try:
        page.goto(f"http://127.0.0.1:{port}/")
        ta = page.locator("textarea[data-composer]")
        ta.wait_for()
        folder=page.evaluate("""async path=>{
          const r=await fetch('/api/code/folders',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({path})})
          const d=await r.json()
          const folderId=d.id||d.folder.id
          localStorage.setItem('andromeda_code_cfg',JSON.stringify({on:true,folderId,permission:'ask'}))
          return folderId
        }""",str(project))
        page.reload()
        ta.wait_for()
        page.locator(".sb-mode button").nth(1).click()
        page.get_by_test_id("code-start-ready").wait_for()
        checks = page.evaluate("""async folder => {
            const paths = ['code/env-profiles?folder='+folder,'code/environments/project?folder='+folder,
              'agent/reliability?models=gemma4%3A12b']
            return await Promise.all(paths.map(async path => (await fetch('/api/'+path)).status))
        }""",folder)
        print(json.dumps({"profiles_project_models":checks}),flush=True)
        assert checks == [200,200,200]
        picker=page.locator(".code-cbar .lang-trigger").last
        for i in [1,0,2]:
            picker.click()
            menu=page.locator(".lang-menu:not(.closing) [role=option]")
            expect(menu).to_have_count(3)
            menu.nth(i).click()
            page.wait_for_timeout(350)
        expect(page.get_by_test_id("perm-plan-note")).to_be_visible()
        ta.fill("Lee ejemplo.py con read_file y explica en una frase por qué falla sumar. Solo plan, sin cambios.")
        ta.press("Enter")
        for _ in range(240):
            page.wait_for_timeout(500)
            if jobs:
                assert jobs[0]["mode"]=="plan" and jobs[0]["folder_id"]==folder
            if not jobs and _==30:
                raise TimeoutError("No se creó el trabajo")
            if states and states[-1] in ("done","cancelled","error"):
                break
        assert jobs and states[-1]=="done" and "read_file" in tools and not errors
        assert sample.read_text(encoding="utf-8")==source and len(list(project.iterdir()))==1
        print(json.dumps(dict(model=jobs[0]["model"], mode=jobs[0]["mode"], tools=tools, unchanged=True)))
    except Exception:
        print(len(jobs),states,tools,errors[:2])
        print(page.locator("body").inner_text()[-620:])
        raise
    finally:
        browser.close()
