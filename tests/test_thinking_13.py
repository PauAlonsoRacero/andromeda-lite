"""Razonamiento visible (1.3): se captura el `thinking` de Ollama y el <think> en línea, y NO se mezcla con la respuesta."""
import asyncio
import http.server
import json
import logging
import threading

logging.disable(logging.CRITICAL)


def _servidor(lineas):
    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0)); self.rfile.read(n)
            self.send_response(200); self.send_header("Content-Type", "application/x-ndjson"); self.end_headers()
            for l in lineas:
                self.wfile.write((json.dumps(l) + "\n").encode())
        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _stream(url):
    from app.core.streaming import staircase_stream
    from app.specialists.registry import SpecialistRegistry
    reg = SpecialistRegistry("config/specialists.yaml"); reg.set_available_models(["qwen3:14b"])
    spec = [s for s in reg.get_all() if s.model_name][:1]

    async def main():
        txt, final = [], None
        async for ch in staircase_stream(spec, "hola", {"ollama_url": url, "timeout": 10}, "r1"):
            if ch.get("is_final"):
                final = ch
            elif ch.get("content"):
                txt.append(ch["content"])
        return "".join(txt), final
    return asyncio.run(main())


def test_thinking_de_ollama_va_a_metadata_y_no_al_texto():
    srv = _servidor([{"message": {"thinking": "Primero sumo 2+2."}, "done": False},
                     {"message": {"thinking": " Son 4."}, "done": False},
                     {"message": {"content": "La respuesta es 4."}, "done": False},
                     {"message": {"content": ""}, "done": True}])
    try:
        texto, final = _stream(f"http://127.0.0.1:{srv.server_address[1]}")
    finally:
        srv.shutdown()
    assert "4" in texto and "Primero" not in texto
    assert final["metadata"]["thinking"] == "Primero sumo 2+2. Son 4."


def test_think_en_linea_tambien_se_captura():
    srv = _servidor([{"message": {"content": "<think>Pienso en voz alta"}, "done": False},
                     {"message": {"content": " aquí</think>"}, "done": False},
                     {"message": {"content": "Hecho."}, "done": False},
                     {"message": {"content": ""}, "done": True}])
    try:
        texto, final = _stream(f"http://127.0.0.1:{srv.server_address[1]}")
    finally:
        srv.shutdown()
    assert texto.strip() == "Hecho."
    assert final["metadata"]["thinking"] == "Pienso en voz alta aquí"


def test_sin_razonamiento_no_hay_clave():
    srv = _servidor([{"message": {"content": "Hola."}, "done": False}, {"message": {"content": ""}, "done": True}])
    try:
        _, final = _stream(f"http://127.0.0.1:{srv.server_address[1]}")
    finally:
        srv.shutdown()
    assert "thinking" not in final["metadata"]


def test_interfaz_pinta_el_razonamiento_como_texto_plano():
    from pathlib import Path
    src = Path(__file__).resolve().parent.parent / "frontend/src/components"
    bubble = (src / "MessageBubble.jsx").read_text(encoding="utf-8")
    block = (src / "ThinkingBlock.jsx").read_text(encoding="utf-8")
    assert "meta()?.thinking" in bubble and "showThinking()" in bubble
    assert "innerHTML" not in block and "<pre" in block          # nunca como HTML
