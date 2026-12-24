"""Ollama (0.40.22+) deja en disco el estado de las conversaciones MLX: Andromeda lo desactiva al lanzarlo y, si ya corría, avisa."""
import asyncio
import http.server
import json
import threading

import pytest
from app.core import ollama_disk as od

TAGS = [{"name": "mlx:26b", "details": {"format": "safetensors"}}, {"name": "gguf:12b", "details": {"format": "gguf"}}, {"name": "raro"}]


@pytest.fixture
def ollama():
    estado = {"version": "0.40.22"}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            cuerpo = json.dumps({"version": estado["version"]}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(cuerpo)

        def log_message(self, *a):
            pass
    s = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}", estado
    s.shutdown()
    s.server_close()


def test_solo_los_mlx_y_segun_version(ollama, monkeypatch):
    base, estado = ollama
    monkeypatch.setattr(od, "_ajuste_del_servidor", lambda: "")
    assert asyncio.run(od.con_rastro(base, TAGS)) == ["mlx:26b"]
    estado["version"] = "0.40.21"
    assert asyncio.run(od.con_rastro(base, TAGS)) == []
    estado["version"] = "rara"
    assert asyncio.run(od.con_rastro(base, TAGS)) == ["mlx:26b"]                # ante la duda, avisa
    assert asyncio.run(od.con_rastro(base, TAGS[1:])) == []


@pytest.mark.parametrize("valor,avisa", [("0", False), ("0GiB", False), ("0%", False), ("", True), ("20GiB", True), ("10%", True)])
def test_respeta_el_ajuste(ollama, monkeypatch, valor, avisa):
    monkeypatch.setattr(od, "_ajuste_del_servidor", lambda: valor)
    assert bool(asyncio.run(od.con_rastro(ollama[0], TAGS))) is avisa


def test_si_lo_lanza_andromeda_esta_desactivado(monkeypatch):
    from app.core import processes
    monkeypatch.delenv(od.VAR, raising=False)
    monkeypatch.setattr(processes, "children", lambda: [processes.Child(1, "ollama", True)])
    assert od._ajuste_del_servidor() == "0"
    monkeypatch.setenv(od.VAR, "20GiB")                                           # la persona lo pidió: no se pisa y se avisa
    assert od._ajuste_del_servidor() == "20GiB"
