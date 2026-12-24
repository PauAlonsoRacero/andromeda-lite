"""1.2 · utilidades de IA: la respuesta del modelo pasa a un parche ya ensayado (vista previa + aplicar). Modelo simulado."""
from __future__ import annotations

import pytest

from app.artifacts import contract as C
from app.artifacts import env_llm as E
from app.artifacts import kinds as K
from app.artifacts import utility_ops as U

DOC = {"title": "d", "blocks": [{"type": "heading", "level": 1, "text": "Ventas", "id": "baaaaa1"}, {"type": "paragraph", "text": "vendimos 120 en 2025", "id": "baaaaa2"},
                                {"type": "list", "items": ["uno", "dos"], "id": "baaaaa3"}]}
DECK = {"title": "t", "slides": [{"layout": "title", "title": "A"}, {"layout": "bullets", "title": "B", "bullets": ["x"], "notes": "viejas"}]}
HOJA = {"columns": 2, "rows": [["a", 1], ["b", 2], ["total", ""]]}
PIZ = {"nodes": [{"id": f"n{i}", "kind": "note", "text": f"t{i}", "x": i * 200, "y": 0, "w": 100, "h": 50, **({"group": "g1"} if i == 1 else {})} for i in range(1, 5)],
       "edges": [], "groups": [{"id": "g1", "label": "viejo"}]}


def hacer(kind, util, content, texto, **kw):
    build = {k: kw.pop(k) for k in ("truncated", "check_sql", "lang") if k in kw}
    p = U.plan(kind, util, content, **kw)
    U.messages(p)
    r = U.build(p, content, texto, **build)
    return r, (C.dry_run(kind, content, r["ops"]) if r["ops"] else content)


def test_docs_mejora_bloque_a_bloque_y_no_cambia_cifras():
    r, c = hacer("docs", "improve", DOC, "[1] Ventas anuales\n[2] Vendimos 130 en 2025\n[3] Uno.\n[4] dos")
    assert [b.get("text") or b["items"] for b in c["blocks"]] == ["Ventas anuales", "vendimos 120 en 2025", ["Uno.", "dos"]]
    assert r["skipped"] == 1 and [x["before"] for x in r["preview"]] == ["Ventas", "uno"]


def test_docs_solo_la_seleccion():
    r, c = hacer("docs", "translate_en", DOC, "we sold", target={"kind": "block", "block": "baaaaa2", "start": 0, "end": 8})
    assert c["blocks"][1]["text"] == "we sold 120 en 2025" and len(r["ops"]) == 1


def test_docs_resumen_y_tareas_en_su_idioma():
    _, c = hacer("docs", "summary", DOC, "Claro:\n- **Punto** a\n- b", lang="en")
    assert c["blocks"][0]["text"] == "Summary" and c["blocks"][1]["items"] == ["Punto a", "b"] and len(c["blocks"]) == 5
    _, c = hacer("docs", "actions", DOC, "1. Ana: enviar")
    assert c["blocks"][-2]["text"] == "Tareas y decisiones" and c["blocks"][-1]["items"] == ["Ana: enviar"]


def test_slides_notas_y_titulos():
    r, c = hacer("slides", "notes", DECK, "[1] Hola.\nBienvenidos.\n[2] Sigue")
    assert [s["notes"] for s in c["slides"]] == ["Hola.\nBienvenidos.", "Sigue"] and r["preview"][1]["before"] == "viejas"
    r, c = hacer("slides", "titles", DECK, "[1] " + "x" * 200 + "\n[2] «Mejor»")
    assert [s["title"] for s in c["slides"]] == ["A", "Mejor"] and r["skipped"] == 1


def test_respuesta_cortada_no_aplica_lo_ultimo():
    r, c = hacer("slides", "titles", DECK, "[1] Uno\n[2] Do", truncated=True)
    assert [s["title"] for s in c["slides"]] == ["Uno", "B"] and len(r["ops"]) == 1


def test_hoja_formula_y_revision():
    t = {"kind": "range", "range": "B3"}
    r, c = hacer("sheet", "formula", HOJA, "```\n=SUM(B1:B2)\n```\nSuma.", target=t)
    assert c["rows"][2][1] == "=SUM(B1:B2)" and r["preview"][0]["after"].endswith("→ 3")
    for mala in ("=SUM(B1:B3)", "=WEBSERVICE(A1)", "no sé"):
        assert hacer("sheet", "formula", HOJA, mala, target=t)[0]["ops"] == []                # circular, no admitida, sin fórmula
    _, c = hacer("sheet", "check", HOJA, "- B3 vacía\n- =raro")
    assert c["sheets"][1]["name"] == "Revisión" and c["sheets"][1]["rows"][2] == ["'=raro"]


def test_datos_solo_graficos_que_cargan():
    def probar(sql):
        if "mala" in sql:
            raise ValueError("no existe")
    panel = {"source": "d.csv", "widgets": [{"id": "w1", "kind": "table", "title": "t", "sql": "SELECT 1"}]}
    r, c = hacer("data", "charts", panel, "bar ; Por mes ; SELECT mes, sum(v) FROM data GROUP BY 1\nline;Mal;SELECT mala FROM data\npie ; Borra ; DROP TABLE x",
                 sample={"columns": ["mes", "v"], "data": [["e", 1]]}, check_sql=probar)
    assert [w["title"] for w in c["widgets"]] == ["t", "Por mes"] and r["skipped"] == 2


def test_pagina_completa_o_nada():
    p = K.get("page").validate({"html": "<p>x</p>"})
    _, c = hacer("page", "improve", p, "```html\n<main><p>x</p></main>\n```")
    assert c["html"] == "<main><p>x</p></main>"
    assert hacer("page", "improve", p, "```html\n<main><p>x</p>", truncated=True)[0]["reason"] == "truncated"


def test_diseno_textos_alt_y_contraste_calculado():
    d = K.get("design").prepare({"tokens": {}, "artboards": [{"id": "a1", "kind": "svg", "width": 400, "height": 300, "background": "#ffffff", "layers": [
        {"id": "c1", "type": "rect", "x": 0, "y": 0, "w": 400, "h": 100, "fill": "#111111"}, {"id": "c2", "type": "text", "x": 10, "y": 10, "w": 200, "h": 40, "text": "compra ya", "color": "#222222", "fontSize": 10},
        {"id": "c3", "type": "text", "x": 10, "y": 200, "w": 200, "h": 40, "text": "bien", "color": "#000000", "fontSize": 20}]}]})
    _, c = hacer("design", "copy", d, "[1] Compra ahora\n[2] bien")
    assert c["artboards"][0]["layers"][1]["text"] == "Compra ahora" and "Compra ahora" in c["artboards"][0]["source"]
    fx = U.a11y_fixes(d)
    assert [o["style"] for o, _ in fx] == [{"fontSize": 12, "color": "#ffffff"}]
    h = {"tokens": {}, "artboards": [{"id": "a1", "kind": "html", "width": 400, "height": 300, "source": '<div><h1>Hola</h1><img src="data:image/png;base64,AA=="></div>'}]}
    assert "<h1>Adiós</h1>" in hacer("design", "copy", h, "[1] Adiós")[1]["artboards"][0]["source"]
    assert 'alt="Logo"' in hacer("design", "alt", h, "[1] Logo")[1]["artboards"][0]["source"]


def test_pizarra_agrupa_resume_y_huecos():
    _, c = hacer("whiteboard", "group", PIZ, "Tema A: 1, 2\n- Tema B: [3], [4]\n9: 88")
    assert [g["label"] for g in c["groups"]] == ["Tema A", "Tema B"] and len({n["group"] for n in c["nodes"]}) == 2
    _, c = hacer("whiteboard", "summary", PIZ, "- a\n- b")
    assert c["nodes"][-1]["text"] == "Resumen\n• a\n• b"
    _, c = hacer("whiteboard", "gaps", PIZ, "- falta x\n- falta y")
    assert len(c["nodes"]) == 6


# ── API ──
@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir()
    E._calls.clear()
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771", headers={"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}) as c:
        yield c


def test_assist_aplicar_deshacer_rehacer(client, monkeypatch):
    async def fake(base, model, msgs, n):
        assert "«DATOS" in msgs[1]["content"]
        return {"text": "[1] Nuevo título\n[2] Otro", "model": model, "truncated": False}
    monkeypatch.setattr(E, "run", fake)
    monkeypatch.setattr(E, "pick_model", lambda *a: "m")
    a = client.post("/api/art", json={"type": "slides", "title": "t", "content": DECK}).json()
    r = client.post(f"/api/art2/{a['id']}/assist", json={"utility": "titles"}).json()
    assert r["base_revision"] == 1 and len(r["preview"]) == 2 and client.get(f"/api/art/{a['id']}").json()["revision"] == 1
    b = client.post(f"/api/art/{a['id']}/patch", json={"base_revision": 1, "ops": r["ops"], "actor": "agent"}).json()
    assert b["content"]["slides"][0]["title"] == "Nuevo título"
    u = client.post(f"/api/art/{a['id']}/undo", json={"base_revision": 2}).json()
    assert u["content"]["slides"][0]["title"] == "A"
    assert client.post(f"/api/art/{a['id']}/redo", json={}).json()["content"]["slides"][0]["title"] == "Nuevo título"
    assert client.post(f"/api/art/{a['id']}/redo").status_code == 400
    assert client.post(f"/api/art/{a['id']}/undo", json={"base_revision": 1}).status_code == 409
    assert client.post(f"/api/art/{a['id']}/undo", json={"base_revision": "x"}).status_code == 400


def test_sin_modelo_y_motor_parado_dan_aviso_claro(client, monkeypatch):
    a = client.post("/api/art", json={"type": "docs", "title": "t", "content": DOC}).json()
    monkeypatch.setattr(E, "pick_model", lambda *x: None)
    r = client.post(f"/api/art2/{a['id']}/assist", json={"utility": "summary"})
    assert r.status_code == 409 and "Ollama" in r.json()["detail"]
    import httpx

    async def cae(*x):
        raise httpx.ConnectError("sin conexión")
    monkeypatch.setattr(E, "pick_model", lambda *x: "m")
    monkeypatch.setattr(E, "run", cae)
    r = client.post(f"/api/art2/{a['id']}/assist", json={"utility": "summary"})
    assert r.status_code == 503 and "no responde" in r.json()["detail"]


def test_proveedor_compatible_con_openai(monkeypatch):
    """llama.cpp, MLX, LM Studio…: el modelo «proveedor/nombre» va a su servidor, no a Ollama."""
    import asyncio
    import importlib

    import httpx
    R = importlib.import_module("app.providers.registry")
    visto = {}

    def servidor(req):
        import json
        visto.update(url=str(req.url), body=json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "<think>x</think>hola"}, "finish_reason": "length"}]})
    reg = R.ProviderRegistry([{"id": "mlx", "type": "openai_compat", "base_url": "http://127.0.0.1:8080", "models": ["qwen"]},
                              {"id": "casa", "type": "openai_compat", "base_url": "http://10.0.0.2:8000", "models": ["otro"], "confirmed_remote": True}], "http://127.0.0.1:1")
    reg.get("mlx")._transport = httpx.MockTransport(servidor)
    monkeypatch.setattr(R, "_REG", reg)
    assert E.provider_models() == ["mlx/qwen"]                                                # el remoto no se elige solo
    assert E.pick_model(None, E.provider_models(), None) == "mlx/qwen"
    r = asyncio.run(E.run("http://127.0.0.1:1", "mlx/qwen", [{"role": "user", "content": "a"}], 50))
    assert r == {"text": "hola", "model": "mlx/qwen", "truncated": True} and visto["url"].endswith("/v1/chat/completions") and visto["body"]["model"] == "qwen"
