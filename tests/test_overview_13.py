"""Resumen en audio (1.3): guion de dos locutores generado en local."""
import logging

logging.disable(logging.CRITICAL)
LARGO = "La fotosíntesis es el proceso por el que las plantas convierten luz en energía química. " * 3


def test_parse_script_json_y_lineas():
    from app.routes.overview import MAX_TURN_CHARS, MAX_TURNS, parse_script
    j = '<think>x</think>[{"s":"A","t":"Hola **mundo**"},{"s":"B","t":"¿De verdad?"},{"s":"C","t":"raro"},{"t":"sin locutor"},{"s":"A","t":""}]'
    assert parse_script(j, "dialogue") == [{"s": "A", "t": "Hola mundo"}, {"s": "B", "t": "¿De verdad?"},
                                            {"s": "A", "t": "raro"}, {"s": "B", "t": "sin locutor"}]
    assert parse_script("A: uno\n**B**: dos\nruido\nA：tres", "dialogue") == [{"s": "A", "t": "uno"}, {"s": "B", "t": "dos"}, {"s": "A", "t": "tres"}]
    assert parse_script('["párrafo uno", "párrafo dos"]', "narration") == [{"s": "A", "t": "párrafo uno"}, {"s": "A", "t": "párrafo dos"}]
    assert {x["s"] for x in parse_script('[{"s":"B","t":"x"}]', "narration")} == {"A"}                  # narración: siempre un locutor
    assert parse_script("", "dialogue") == [] and parse_script("sin formato", "dialogue") == []
    assert len(parse_script(str([{"s": "A", "t": "x"}] * 40).replace("'", '"'), "dialogue")) == MAX_TURNS
    assert len(parse_script('[{"s":"A","t":"' + "z" * 900 + '"}]', "dialogue")[0]["t"]) == MAX_TURN_CHARS


def test_ruta_genera_guion_sin_herramientas(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    from tests.test_improve_13 import _ollama
    vistos = []
    srv = _ollama('[{"s":"A","t":"Hoy hablamos de plantas."},{"s":"B","t":"¿Y cómo hacen la luz energía?"}]', vistos)
    try:
        with _client(tmp_path, monkeypatch) as c:
            c.app.state.settings.ollama_base_url = f"http://127.0.0.1:{srv.server_address[1]}"
            c.app.state.registry.set_available_models(["qwen3:14b"])
            r = c.post("/api/overview", json={"text": LARGO})
            assert r.status_code == 200, r.text
            assert [x["s"] for x in r.json()["script"]] == ["A", "B"] and r.json()["style"] == "dialogue"
            assert "tools" not in vistos[0] and "two hosts" in vistos[0]["messages"][0]["content"]
            r = c.post("/api/overview", json={"text": LARGO, "style": "narration"})
            assert "one narrator" in vistos[1]["messages"][0]["content"]
    finally:
        srv.shutdown()


def test_ruta_valida_y_sin_guion(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    from tests.test_improve_13 import _ollama
    srv = _ollama("no sé", [])
    try:
        with _client(tmp_path, monkeypatch) as c:
            c.app.state.settings.ollama_base_url = f"http://127.0.0.1:{srv.server_address[1]}"
            c.app.state.registry.set_available_models(["qwen3:14b"])
            assert c.post("/api/overview", json={"text": "corto"}).status_code == 400
            assert c.post("/api/overview", json={}).status_code == 400
            assert c.post("/api/overview", json={"text": LARGO, "style": "x"}).status_code == 400
            assert c.post("/api/overview", json={"text": LARGO}).json() == {"script": [], "model": "qwen3:14b", "reason": "sin_guion"}
            c.app.state.registry.set_available_models([])
            assert c.post("/api/overview", json={"text": LARGO}).status_code == 409
    finally:
        srv.shutdown()
