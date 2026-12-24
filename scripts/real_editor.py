"""Solicitud desde el editor real y lectura de la revisión guardada."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests/e2e"))
from harness import stack

os.environ.setdefault("ANDROMEDA_OLLAMA_BASE_URL", "http://127.0.0.1:11434")
with tempfile.TemporaryDirectory() as tmp, stack(Path(tmp)) as (port, _), sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page(viewport={"width": 1360, "height": 840}, locale="es-ES")
    jobs = []
    page.on("request", lambda r: jobs.append((r.url, r.post_data_json)) if r.url.endswith("/generate") and r.method == "POST" else None)
    page.goto(f"http://127.0.0.1:{port}/")
    page.locator("textarea[data-composer]").fill("texto ajeno al editor")
    page.evaluate("window.dispatchEvent(new CustomEvent('andromeda:go-tab',{detail:'artifacts'}))")
    page.get_by_test_id("create-slides").click()
    page.locator('.ax-sample[data-sample="resultados"]').click()
    page.locator(".ax-shell:not(.is-empty)").wait_for()
    ask = page.locator(".ax-chat textarea").last
    ask.fill("Cambia el título de la primera diapositiva a Marte. No toques las demás.")
    ask.press("Enter")
    end = time.monotonic() + 300
    try:
        while time.monotonic() < end:
            page.wait_for_timeout(450)
            if not jobs:
                continue
            url, body = jobs[0]
            assert len(jobs) == 1 and "texto ajeno al editor" not in str(body)
            if "Marte" in page.locator(".ax-canvas").inner_text():
                art = page.evaluate("async id => (await fetch('/api/art/'+id)).json()", url.rsplit("/", 2)[1])
                if art["content"]["slides"][0]["title"] == "Marte":
                    print(json.dumps(dict(editor="slides", revision=art["revision"], title="Marte", isolated=True)))
                    break
        else:
            raise TimeoutError("El título no se actualizó")
    except Exception:
        print(page.locator("body").inner_text()[-900:])
        raise
    finally:
        browser.close()
