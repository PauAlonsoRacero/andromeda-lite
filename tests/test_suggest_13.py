"""Sugerencias de seguimiento (1.3)."""
import logging

logging.disable(logging.CRITICAL)


def test_parse_suggestions():
    from app.routes.suggest import parse_suggestions
    assert parse_suggestions('["¿Y en Windows?", "Dame un ejemplo", "Resúmelo"]') == ["¿Y en Windows?", "Dame un ejemplo", "Resúmelo"]
    assert parse_suggestions('<think>x</think>Aquí van: ["a", "b", "c", "d"]') == ["a", "b", "c"]          # máx. 3
    assert parse_suggestions("1. Uno\n2) Dos\n- Tres") == ["Uno", "Dos", "Tres"]                           # sin JSON: una por línea
    assert parse_suggestions('["x", "X", "", 3, "y"]') == ["x", "y"]                                       # repetidas/vacías/no texto
    assert parse_suggestions('["' + "z" * 200 + '", "ok"]') == ["ok"]                                      # enormes fuera
    assert parse_suggestions('["lo mismo que dijo"]', previous="Lo mismo que dijo") == []                  # no repite el mensaje
    assert parse_suggestions("") == [] and parse_suggestions("[no json") == ["[no json"]


def test_ruta_sugiere_sin_herramientas(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    from tests.test_improve_13 import _ollama
    vistos = []
    srv = _ollama('["¿Cómo lo pruebo?", "¿Y si falla?", "Dame otro ejemplo"]', vistos)
    try:
        with _client(tmp_path, monkeypatch) as c:
            c.app.state.settings.ollama_base_url = f"http://127.0.0.1:{srv.server_address[1]}"
            c.app.state.registry.set_available_models(["qwen3:14b"])
            r = c.post("/api/suggest", json={"user": "cómo hago un bucle", "assistant": "Usa for i in range(3)."})
            assert r.status_code == 200, r.text
            assert r.json()["suggestions"] == ["¿Cómo lo pruebo?", "¿Y si falla?", "Dame otro ejemplo"]
            assert "tools" not in vistos[0] and "JSON array" in vistos[0]["messages"][0]["content"]
            assert "Usa for i in range(3)." in vistos[0]["messages"][1]["content"]
    finally:
        srv.shutdown()


def test_ruta_valida_entrada_y_token(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    with _client(tmp_path, monkeypatch) as c:
        assert c.post("/api/suggest", json={"assistant": "  "}).status_code == 400
        assert c.post("/api/suggest", json={}).status_code == 400
        assert c.post("/api/suggest", json={"assistant": "x", "user": 5}).status_code == 400
        c.app.state.registry.set_available_models([])
        assert c.post("/api/suggest", json={"assistant": "hola"}).status_code == 409
