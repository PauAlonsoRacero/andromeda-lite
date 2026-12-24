"""En incógnito se avisa si Ollama puede dejar en el disco datos de la conversación; fuera de incógnito no aparece."""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "e2e"))


@pytest.mark.e2e
def test_aviso_solo_en_incognito(tmp_path):
    from harness import stack
    from playwright.sync_api import expect, sync_playwright

    with stack(tmp_path, fake_ollama=True) as (port, _), sync_playwright() as pw:
        b = pw.chromium.launch()
        p = b.new_page(locale="es-ES", viewport={"width": 1280, "height": 860})

        def modelos(route):
            d = route.fetch().json()
            route.fulfill(content_type="application/json", body=json.dumps({**d, "disk_trace": d["models"][:1]}))
        p.route("**/api/models/ollama", modelos)
        p.goto(f"http://127.0.0.1:{port}/")
        p.locator("textarea[data-composer]").wait_for()
        aviso = p.get_by_test_id("incognito-trace")
        expect(aviso).to_have_count(0)
        p.locator("[data-incognito-toggle]").first.click()
        expect(aviso).to_be_visible(timeout=10000)
        expect(aviso).to_contain_text("OLLAMA_KV_CACHE_DISK_SIZE")
        if out := os.getenv("ANDROMEDA_UI_CAPTURES"):
            p.screenshot(path=str(Path(out) / "incognito.png"))
        b.close()
