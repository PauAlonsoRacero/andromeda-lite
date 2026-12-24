"""Prueba manual de cierre en Chromium con Ollama local. Usar desde la raíz."""
import json
import os
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from harness import stack
from playwright.sync_api import sync_playwright

OUT = Path(os.getenv("ANDROMEDA_RC_OUTPUT", "docs/cierre12/repeticion"))
CASES = {
    "whiteboard": ("Dibuja un flujo horizontal de tres pasos: Diseño, Prueba y Entrega.", "Entrega"),
    "design": ("Cambia el titular del diseño a Festival Boreal y conserva el resto del diseño.", "Festival Boreal"),
    "docs": ("Escribe un documento titulado Jardines urbanos y explica dos ventajas con subtítulos.", "Jardines urbanos"),
    "page": ("Crea una página adaptable de una cafetería llamada Café Aurora con un título y dos bebidas con precio. Sin recursos externos.", "Café Aurora"),
    "sheet": ("Escribe Producto en A1, Precio en B1, Limones en A2 y el número 12 en B2.", "Limones"),
    "data": ("Añade un gráfico de barras titulado Ventas mensuales con las columnas mes y ventas de mi CSV.", "Ventas mensuales"),
    "slides": ("Haz tres diapositivas sobre Energía solar con una portada y dos diapositivas con dos ideas explicadas cada una.", "Energía solar"),
}


def run(p, kind):
    prompt, target = CASES[kind]
    p.get_by_test_id("create-" + kind).wait_for()
    started = time.monotonic()
    p.get_by_test_id("create-" + kind).click()
    ask = p.locator(".ax-composer textarea")
    p.locator(".ax-top").wait_for()
    if not ask.count():
        p.get_by_test_id("env-ask").click()
    ask.wait_for()
    info = {"editor": kind, "open_ms": round((time.monotonic()-started)*1000)}
    print(kind, info)
    if kind == "data":
        p.locator(".dash input[type=file]").set_input_files({
            "name": "ventas.csv", "mimeType": "text/csv", "buffer": b"mes,ventas\nEnero,12\nFebrero,18\n",
        })
        p.get_by_text("Febrero", exact=True).first.wait_for()
    ask.fill(prompt)
    started = time.monotonic()
    with p.expect_request("**/generate") as job:
        ask.press("Enter")
    req = job.value.post_data_json
    info["model"] = req.get("model") or "el que elige el servidor"
    aid = job.value.url.rsplit("/", 2)[1]
    def read():
        return p.evaluate("async id => (await fetch('/api/art/'+id)).json()", aid)
    before = read()
    info["initial"] = before.get("revision")
    for _ in range(240):
        p.wait_for_timeout(500)
        if p.locator(".ax-send").first.is_disabled() or p.locator(".ax-composer-wrap [role=alert]").count():
            break
    info["seconds"] = round(time.monotonic()-started, 2)
    p.wait_for_timeout(550)
    print(p.locator(".ax-chat").inner_text()[-520:])
    print(p.locator(".ax-canvas").inner_text()[:320])
    info["status"] = p.locator(".ax-status").inner_text()
    info["overflow"] = p.evaluate("document.documentElement.scrollWidth > innerWidth+1")
    info["target"] = target
    if kind == "data":
        p.get_by_role("button", name="Actualizar datos", exact=True).last.click()
        p.wait_for_timeout(900)
    if kind == "page":
        info["frame"] = [f.locator("body").inner_text(timeout=1200)[:200] for f in p.frames[1:]]
    if kind == "sheet":
        info["cells"] = p.locator(".ax-canvas").inner_text()[:650]
    p.screenshot(path=str(OUT / (kind+".png")))
    saved = read()
    info["revision"] = saved.get("revision")
    if kind == "slides":
        info["ideas"] = [len(item.get("bullets", [])) for item in saved["content"]["slides"]]
    if kind == "sheet":
        info["values"] = [r[:2] for r in saved["content"]["rows"][:2]]
    info["contains"] = target.casefold() in json.dumps(saved.get("content"), ensure_ascii=False).casefold()
    content = saved["content"]
    if kind == "whiteboard":
        info["flow"] = [node.get("text") for node in content["nodes"]]
    if kind == "docs":
        info["sections"] = len([b for b in content["blocks"] if b.get("level") == 2])
    if kind == "data":
        info["chart"] = any(w["kind"] == "bar" for w in content["widgets"]) and p.locator(".dash-card svg, .dash-card canvas").count() > 0
    info["passed"] = bool(info["contains"] and not info["overflow"]
                          and info["revision"] > info["initial"] and {
        "sheet": info.get("values") == [["Producto", "Precio"], ["Limones", 12]],
        "slides": info.get("ideas") == [0, 2, 2],
        "page": any(target in text and text.count("€") >= 2 for text in info.get("frame", [])),
        "whiteboard": info.get("flow") == ["Diseño", "Prueba", "Entrega"],
        "docs": info.get("sections", 0) >= 2,
        "data": info.get("chart"),
        "design": target in p.locator(".ax-canvas").inner_text(),
    }[kind])
    print(info)
    p.locator(".ax-back").click()
    p.get_by_test_id("create-" + kind).wait_for()
    return info


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    failed = []
    for kind in sys.argv[1:] or CASES:
        with TemporaryDirectory() as d, stack(Path(d), False) as (port, ws), sync_playwright() as pw:
            browser = pw.chromium.launch()
            p = browser.new_page(locale="es-ES", viewport=dict(width=1366, height=800))
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.on("request", lambda r: print("modelo", r.post_data_json.get("model")) if r.url.endswith("/generate") and r.method=="POST" else None)
            p.set_default_timeout(10000)
            url = f"http://127.0.0.1:{port}/"
            p.goto(url)
            p.locator("textarea[data-composer]").wait_for()
            p.evaluate("window.dispatchEvent(new CustomEvent('andromeda:go-tab',{detail:'artifacts'}))")
            try:
                result = run(p, kind)
                result["errors"] = errors
                if errors or not result["passed"]:
                    failed.append(kind)
                (OUT / (kind+".json")).write_text(json.dumps(result, ensure_ascii=False, indent=2))
            except Exception as exc:
                print(kind, exc)
                failed.append(kind)
            browser.close()
    if failed:
        sys.exit("Revisar " + ", ".join(failed))
