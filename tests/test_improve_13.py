"""«Mejorar prompt» (1.3)."""
import http.server
import json
import logging
import threading

logging.disable(logging.CRITICAL)


def _ollama(respuesta, vistos):
    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            vistos.append(json.loads(self.rfile.read(n)))
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(json.dumps({"message": {"content": respuesta}}).encode())
        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_clean_reply():
    from app.routes.improve import clean_reply
    assert clean_reply("<think>x</think>\"Escribe un script que ordene mis descargas por tipo.\"", "ordena descargas") == "Escribe un script que ordene mis descargas por tipo."
    assert clean_reply("```\ntexto\n```", "a") == "texto"
    assert clean_reply("Mensaje reescrito: hola mundo", "hola") == "hola mundo"
    assert clean_reply("  igual  ", "igual") is None            # sin cambios = sin mejora
    assert clean_reply("", "a") is None
    assert clean_reply("pienso en voz alta</think>Texto nuevo", "a") == "Texto nuevo"
    assert clean_reply("<think>me quedé sin tope", "a") is None
    assert clean_reply("x" * 9000, "a") is None


def test_ruta_mejora_y_no_responde_al_mensaje(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    vistos = []
    srv = _ollama("Escribe un script en Python que ordene mi carpeta de descargas por tipo de archivo.", vistos)
    monkeypatch.setenv("OLLAMA_BASE_URL", f"http://127.0.0.1:{srv.server_address[1]}")
    try:
        with _client(tmp_path, monkeypatch) as c:
            c.app.state.settings.ollama_base_url = f"http://127.0.0.1:{srv.server_address[1]}"
            c.app.state.registry.set_available_models(["qwen3:14b"])
            r = c.post("/api/improve", json={"prompt": "script para ordenar descargas"})
            assert r.status_code == 200, r.text
            assert r.json()["improved"].startswith("Escribe un script")
            assert vistos[0]["messages"][0]["role"] == "system" and "ONLY the rewritten message" in vistos[0]["messages"][0]["content"]
            assert vistos[0]["messages"][1]["content"] == "script para ordenar descargas"
            assert "tools" not in vistos[0]                       # sin herramientas
    finally:
        srv.shutdown()


def test_ruta_valida_entrada(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    with _client(tmp_path, monkeypatch) as c:
        assert c.post("/api/improve", json={"prompt": "   "}).status_code == 400
        assert c.post("/api/improve", json={"prompt": "x" * 4001}).status_code == 413
        assert c.post("/api/improve", json={}).status_code == 400
        c.app.state.registry.set_available_models([])
        assert c.post("/api/improve", json={"prompt": "hola"}).status_code == 409


def test_mejorar_exige_token_y_rechaza_origen_ajeno(tmp_path, monkeypatch):
    """Una web cualquiera no puede usar tu modelo local a través de /api/improve (F21)."""
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    app = create_app()
    with TestClient(app, headers={"X-Andromeda-Token": ""}) as c:
        r = c.post("/api/improve", json={"prompt": "hola"})
        assert r.status_code in (401, 403)
        r = c.post("/api/improve", content=json.dumps({"prompt": "hola"}),
                   headers={"Origin": "https://evil.example", "Content-Type": "text/plain",
                            "X-Andromeda-Token": getattr(app.state, "session_token", "x")})
        assert r.status_code == 403


def test_edicion_aislada_sin_escritura(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    vistos = []
    srv = _ollama("archivo revisado", vistos)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    monkeypatch.setenv("OLLAMA_BASE_URL", base)
    try:
        with _client(tmp_path, monkeypatch) as c:
            c.app.state.settings.ollama_base_url = base
            c.app.state.registry.set_available_models(["qwen3:14b"])
            payload = {"instruction": "corrige", "draft": "archibo", "history": "privado", "path": "secreto"}
            r = c.post("/api/improve/file", json=payload)
            assert r.json() == {"draft": "archivo revisado"}
            assert json.loads(vistos[0]["messages"][1]["content"]) == {"instruction": "corrige", "draft": "archibo"}
            assert "tools" not in vistos[0]
            assert c.post("/api/improve/file", json={**payload, "draft": "a" * 12001}).status_code == 413
    finally:
        srv.shutdown()


def test_modelo_que_razona_y_contexto_ya_cargado(tmp_path, monkeypatch):
    """1.2: gpt-oss no admite «think: false» (gastaba el tope pensando) y pedir otro contexto recargaba el modelo entero."""
    from tests.test_desktop_path import _client
    vistos = []

    class H(http.server.BaseHTTPRequestHandler):
        def _json(self, datos, code=200):
            self.send_response(code); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(json.dumps(datos).encode())
        def do_GET(self):
            self._json({"models": [{"name": "gpt-oss:20b", "size": 1, "context_length": 32768}]} if self.path == "/api/ps" else {})
        def do_POST(self):
            cuerpo = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            if self.path != "/api/chat":
                return self._json({})
            vistos.append(cuerpo)
            if "think" in cuerpo:
                return self._json({"error": "this model does not support thinking"}, 400)
            self._json({"message": {"content": "Ordena mis descargas por tipo."}, "done_reason": "stop"})
        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    monkeypatch.setenv("OLLAMA_BASE_URL", base)
    from app.providers import reasoning, single_model
    monkeypatch.setattr(reasoning, "_DECLARADO", {})
    monkeypatch.setattr(single_model, "_active", None)
    try:
        with _client(tmp_path, monkeypatch) as c:
            c.app.state.settings.ollama_base_url = base
            c.app.state.registry.set_available_models(["gpt-oss:20b"])
            r = c.post("/api/improve", json={"prompt": "ordena descargas"})
            assert r.json()["improved"] == "Ordena mis descargas por tipo."
            assert vistos[0]["think"] == "low" and "think" not in vistos[1]
            assert vistos[1]["options"]["num_ctx"] == 32768 and vistos[1]["options"]["num_predict"] >= 4096
    finally:
        srv.shutdown()


def test_sin_modelo_activo_usa_el_del_chat_y_no_el_mayor(monkeypatch):
    """1.2: sin nada cargado cogía el modelo de orquestación (el mayor instalado) y la primera mejora tardaba minutos."""
    from types import SimpleNamespace as N
    from app.providers import single_model
    from app.routes import improve
    monkeypatch.setattr(single_model, "_active", None)
    reg = N(available_models=["qwen3:32b", "qwen3:4b"], orchestrator_model="qwen3:32b",
            resolve_model_for_tier=lambda *a, **k: ("qwen3:4b", 1))
    request = N(app=N(state=N(registry=reg, hardware=N(max_tier=1, total_vram_gb=8))))
    assert improve._pick_model(request, None) == "qwen3:4b"
