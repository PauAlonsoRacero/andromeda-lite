"""Rendimiento del camino caliente del chat en Lite (sin Ollama real; servidor/cliente falsos).

Cada test fija una regresión medida con un Ollama falso (perfil «medir → mejorar → medir», 28 nov):
  · el camino SIN streaming (app de escritorio) pedía /api/tags dos veces por mensaje (resolver + refresco sin antirrebote);
  · ese camino no aplicaba el perfil de carga fijo (9.8.3): alternar chat ↔ llamada auxiliar con num_ctx/num_thread distintos
    obligaba a Ollama a recargar el modelo; la precarga tampoco usaba las opciones de hardware del chat;
  · budget.yaml y routing.yaml/routes.yaml se parseaban con PyYAML en cada mensaje.
"""
import asyncio
import json
import logging
import threading
import types
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

logging.disable(logging.CRITICAL)

MODELO = "qwen3:14b"


# ── resolve_ollama_url: caché de éxito ───────────────────────────────────────────────────────────────────────────────

def _contar_sondeos(monkeypatch, responde=True):
    import app.ollama_resolver as r
    n = Counter()

    async def falso(url, timeout=None):
        n[url] += 1
        return {"models": []} if responde else None
    monkeypatch.setattr(r, "_probe", falso)
    monkeypatch.setattr(r, "CANDIDATE_URLS", ["http://127.0.0.1:7"])
    r.reset_cache()
    return r, n


def test_resolver_no_sondea_dos_veces_seguidas(monkeypatch):
    r, n = _contar_sondeos(monkeypatch)
    for _ in range(10):
        assert asyncio.run(r.resolve_ollama_url("http://127.0.0.1:7")) == "http://127.0.0.1:7"
    assert sum(n.values()) == 1, n


def test_resolver_vuelve_a_sondear_al_caducar_cambiar_de_url_o_limpiar(monkeypatch):
    r, n = _contar_sondeos(monkeypatch)
    asyncio.run(r.resolve_ollama_url("http://127.0.0.1:7"))
    r.reset_cache()                                              # p. ej. el usuario cambió la configuración
    asyncio.run(r.resolve_ollama_url("http://127.0.0.1:7"))
    assert sum(n.values()) == 2
    asyncio.run(r.resolve_ollama_url("http://127.0.0.1:8"))     # otra URL preferida: no vale la caché (se vuelve a sondear)
    assert sum(n.values()) == 3
    monkeypatch.setattr(r, "_SUCCESS_CACHE_S", 0.0)              # caducada
    asyncio.run(r.resolve_ollama_url())
    assert sum(n.values()) == 4


def test_resolver_no_cachea_el_fallo_como_exito(monkeypatch):
    r, n = _contar_sondeos(monkeypatch, responde=False)
    assert asyncio.run(r.resolve_ollama_url("http://127.0.0.1:7")) is None
    assert r._last_success == 0.0 and r.get_cached_url() is None


# ── Perfil de carga fijo también en el camino sin streaming ─────────────────────────────────────────────────────────

CARGA = ("num_ctx", "num_thread", "num_batch", "num_gpu")


class _Hw:
    total_vram_gb = 12.0
    ram_total_gb = 32.0
    cpu_cores = 8
    acceleration = "cuda"


def _capturar_executor(monkeypatch):
    """Sustituye httpx.AsyncClient en el ejecutor: guarda cada cuerpo enviado a /api/chat."""
    import app.context.kv_budget as kvb
    import app.core.executor as ex
    enviados = []

    async def sin_tope(*a, **k):
        return {"cabe_ctx": None}
    monkeypatch.setattr(kvb, "model_budget", sin_tope)

    class _R:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"message": {"role": "assistant", "content": "ok"}}

    class _C:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, json=None, timeout=None):
            enviados.append(json); return _R()
    monkeypatch.setattr("app.providers.ollama_http.session", _C)          # el envío va por ollama_wire → ollama_http.session()
    return ex, enviados


def _llamar(ex, config):
    esp = types.SimpleNamespace(id="generalist", model_name=MODELO, system_prompt="Eres útil.")
    return asyncio.run(ex._call_specialist(esp, "hola", config))


def test_el_camino_de_escritorio_usa_el_perfil_de_carga(monkeypatch):
    from app.inference.load_profile import PROFILES
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "0")
    ex, enviados = _capturar_executor(monkeypatch)
    PROFILES.reset()
    try:
        PROFILES.apply(MODELO, {"num_ctx": 12288, "num_thread": 3})      # lo fijó antes el agente o una llamada auxiliar
        r = _llamar(ex, {"ollama_url": "http://x", "hardware": _Hw()})
        assert r["success"], r
        opts = enviados[-1]["options"]
        assert opts["num_ctx"] == 12288 and opts["num_thread"] == 3, opts
        assert enviados[-1]["keep_alive"] == PROFILES.get(MODELO).keep_alive
    finally:
        PROFILES.reset()


def test_chat_auxiliar_y_precarga_no_fuerzan_recargas(monkeypatch):
    """Secuencia real de la app: precarga → chat → auxiliar (título/memoria) → chat. Las opciones de CARGA deben ser idénticas
    en todas (si cambian, Ollama recarga el modelo). Antes: precarga sin opciones, chat con las suyas, auxiliar con num_ctx 2048."""
    from app.core import inference_tuning, warmup
    from app.inference.load_profile import PROFILES
    from app.providers.ollama import _num_ctx
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "0")
    monkeypatch.setattr(inference_tuning, "_CURRENT_HARDWARE", _Hw())
    ex, enviados = _capturar_executor(monkeypatch)
    precarga = {}

    class _R:
        status_code = 200
        def raise_for_status(self): pass

    class _RChat(_R):
        def json(self): return {"message": {"role": "assistant", "content": "ok"}}

    class _S:
        async def __aenter__(self):
            class _C:
                async def post(self, url, json=None, timeout=None):
                    if json.get("messages"):                       # el chat también sale por esta sesión (ollama_wire)
                        enviados.append(json); return _RChat()
                    precarga.update(json); return _R()
            return _C()
        async def __aexit__(self, *a): return False
    monkeypatch.setattr("app.inference.ollama_http.session", lambda: _S())
    PROFILES.reset()
    try:
        assert asyncio.run(warmup._warm_model("generalist", MODELO, "http://x")) is True
        _llamar(ex, {"ollama_url": "http://x", "hardware": _Hw()})
        aux = _num_ctx(MODELO, {"temperature": 0, "num_ctx": 2048})
        _llamar(ex, {"ollama_url": "http://x", "hardware": _Hw()})
        cargas = [{k: o.get(k) for k in CARGA} for o in (precarga["options"], enviados[0]["options"], aux, enviados[1]["options"])]
        assert all(c == cargas[0] for c in cargas), cargas
        assert cargas[0]["num_ctx"], "la precarga debe fijar num_ctx (si no, Ollama carga con su valor por defecto)"
        assert precarga["keep_alive"] == enviados[0]["keep_alive"] == enviados[1]["keep_alive"]
        assert precarga["options"]["num_predict"] == 1
    finally:
        PROFILES.reset()


# ── YAML de configuración: no se parsean en cada mensaje ────────────────────────────────────────────────────────────

def _contar_yaml(monkeypatch, modulo):
    n = [0]
    real = modulo.yaml.safe_load

    def contado(*a, **k):
        n[0] += 1
        return real(*a, **k)
    monkeypatch.setattr(modulo.yaml, "safe_load", contado)
    return n


def test_budget_yaml_se_parsea_una_vez_y_se_relee_si_cambia(monkeypatch, tmp_path):
    from app.core import budget
    n = _contar_yaml(monkeypatch, budget)
    f = tmp_path / "budget.yaml"
    f.write_text("porcentajes:\n  rag: 0.2\n", encoding="utf-8")
    for _ in range(20):
        pct = budget.load_pct(f)
        pct["rag"] = 99                                     # quien llama puede modificar su copia sin ensuciar la caché
    assert n[0] == 1 and budget.load_pct(f)["rag"] == 0.2
    f.write_text("porcentajes:\n  rag: 0.30\n", encoding="utf-8")     # otro tamaño → otra firma
    assert budget.load_pct(f)["rag"] == 0.30 and n[0] == 2
    assert budget.load_pct(tmp_path / "no-existe.yaml") == budget.DEFAULT_PCT


def test_routing_yaml_se_parsea_una_vez_y_devuelve_copias(monkeypatch, tmp_path):
    from app.core.routing import policy
    n = _contar_yaml(monkeypatch, policy)
    f = tmp_path / "routing.yaml"
    f.write_text("v2: true\nthresholds: {mid: 0.3, high: 0.5, ultra: 0.7}\nroutes: [{name: a}]\n", encoding="utf-8")
    for _ in range(20):
        cfg = policy.load(f)
        cfg["thresholds"]["mid"] = 9; cfg["routes"].append({"name": "basura"})
    cfg = policy.load(f)
    assert n[0] == 1 and cfg["thresholds"]["mid"] == 0.3 and cfg["routes"] == [{"name": "a"}]
    assert policy.load(tmp_path / "no-existe.yaml")["v2"] is False


# ── Camino de escritorio completo contra un Ollama falso: /api/tags no va en cada mensaje ───────────────────────────

class _Ollama(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    hits: Counter = Counter()

    def log_message(self, *a): pass

    def _send(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        _Ollama.hits["GET " + self.path] += 1
        if self.path.startswith("/api/tags"):
            return self._send({"models": [{"name": MODELO, "model": MODELO, "size": 9_000_000_000}]})
        return self._send({"models": []} if self.path.startswith("/api/ps") else {})

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        _Ollama.hits["POST " + self.path] += 1
        if self.path.startswith("/api/embed"):
            return self._send({"embeddings": [[0.01] * 8]})
        return self._send({"message": {"role": "assistant", "content": "ok"}, "done": True})


@pytest.fixture
def ollama_falso():
    _Ollama.hits = Counter()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Ollama)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_el_camino_de_escritorio_no_pide_tags_en_cada_mensaje(tmp_path, monkeypatch, ollama_falso):
    import app.core.executor as ex
    import app.ollama_resolver as r
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    monkeypatch.setattr(r, "CANDIDATE_URLS", [ollama_falso])
    monkeypatch.setattr(r, "_SUCCESS_CACHE_S", 60.0)

    async def modelo(specialist, prompt, config, **kw):
        return {"specialist_id": specialist.id, "model_name": MODELO, "content": "ok", "latency_ms": 5.0,
                "success": True, "ttft_ms": 2.0}
    monkeypatch.setattr(ex, "call_with_fallback", modelo)
    sondeos = Counter()
    real = r.probe_sync
    monkeypatch.setattr(r, "probe_sync", lambda url, timeout=2.5: (sondeos.update([url]), real(url, timeout))[1])
    from fastapi.testclient import TestClient
    from app import create_app
    with TestClient(create_app()) as c:
        c.app.state.settings.ollama_base_url = ollama_falso
        c.app.state.registry.set_available_models([MODELO])
        r.reset_cache()
        _Ollama.hits.clear(); sondeos.clear()
        for i in range(5):
            assert c.post("/api/chat", json={"prompt": f"pregunta {i}", "stream": False}).status_code == 200
    tags = _Ollama.hits["GET /api/tags"]
    assert sum(sondeos.values()) <= 1, sondeos                  # antes: 1 sondeo del resolver por mensaje
    assert tags <= 3, _Ollama.hits        # una vez cada uno: arranque, registry y presupuesto KV. Antes: 10 (dos por mensaje)
