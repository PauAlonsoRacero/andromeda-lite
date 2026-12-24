"""Lote HARNESS-RONDA2 · decisión 5: un solo LLM cargado a la vez (sin contar embeddings), en la app y en el banco.

Se demuestra con un Ollama FALSO (nada real):
  · al cambiar de modelo se descarga el anterior (keep_alive 0) ANTES de cargar el nuevo;
  · si /api/ps muestra más de un LLM (otra app o una llamada previa), se descargan los que no son el activo; los embeddings no cuentan;
  · las rutas auxiliares (subagentes/MAS, banco, sonda, wiki nocturna, revisión periódica de memoria, diagnóstico) pasan por el
    mismo cerrojo; y una guarda estática: toda función del backend que genere con /api/chat o /api/generate pasa por él.
"""
from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path

import httpx
import pytest

RAIZ = Path(__file__).resolve().parents[1]
APP = RAIZ / "backend" / "app"


class FakeOllama:
    """Transporte httpx falso: /api/ps, /api/generate (keep_alive 0 descarga), /api/chat (carga el modelo)."""

    def __init__(self, cargados=()):
        self.cargados = list(cargados)
        self.log: list[tuple] = []

    def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        body = json.loads(req.content or b"{}") if req.content else {}
        if path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": n, "size": 1e9, "size_vram": 1e9} for n in self.cargados]})
        if path == "/api/generate" and body.get("keep_alive") == 0:
            self.log.append(("descarga", body["model"]))
            self.cargados = [n for n in self.cargados if n != body["model"]]
            return httpx.Response(200, json={"done": True})
        if path == "/api/chat":
            m = body["model"]
            self.log.append(("chat", m, sorted(self.cargados)))
            if m not in self.cargados:
                self.cargados.append(m)
            msg = {"role": "assistant", "content": "ok"}
            if body.get("stream"):
                lineas = json.dumps({"message": msg, "done": False}) + "\n" + json.dumps({"message": {"content": ""}, "done": True, "done_reason": "stop", "eval_count": 1}) + "\n"
                return httpx.Response(200, content=lineas.encode())
            return httpx.Response(200, json={"message": msg, "done": True, "done_reason": "stop", "eval_count": 1})
        if path == "/api/embed":
            if body["model"] not in self.cargados:
                self.cargados.append(body["model"])
            return httpx.Response(200, json={"embeddings": [[0.1]]})
        return httpx.Response(404, json={"error": "no"})


@pytest.fixture
def fake(monkeypatch):
    from app.inference import ollama_http, single_model
    f = FakeOllama()
    transporte = httpx.MockTransport(f.handler)
    real = httpx.AsyncClient

    def cliente(*a, **kw):
        kw.pop("transport", None)
        return real(*a, transport=transporte, **{k: v for k, v in kw.items() if k not in ("proxies", "proxy")})

    monkeypatch.setattr(httpx, "AsyncClient", cliente)
    monkeypatch.setattr(ollama_http, "session", lambda *a, **k: cliente(base_url="http://ollama.falso"))
    monkeypatch.setattr(single_model, "VERIFY_WAIT_S", 0.0)
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "1")
    single_model._last_ok.clear()
    single_model.reset_failures()
    return f


BASE = "http://ollama.falso"


def _run(coro):
    return asyncio.run(coro)


def test_cambio_de_modelo_descarga_el_anterior_antes_de_cargar(fake):
    from app.inference.backend import OllamaBackend
    fake.cargados = []

    async def go():
        await OllamaBackend(BASE, "modelo-a:7b").chat([{"role": "user", "content": "hola"}], {})
        await OllamaBackend(BASE, "modelo-b:7b").chat([{"role": "user", "content": "hola"}], {})
    _run(go())
    i_desc = fake.log.index(("descarga", "modelo-a:7b"))
    i_chat_b = next(i for i, e in enumerate(fake.log) if e[0] == "chat" and e[1] == "modelo-b:7b")
    assert i_desc < i_chat_b
    assert fake.log[i_chat_b][2] == []                       # al pedir B ya no había ningún otro LLM cargado


def test_ps_con_varios_llm_descarga_los_ajenos_y_respeta_embeddings(fake):
    from app.inference import single_model
    fake.cargados = ["otra-app:13b", "llama-previa:8b", "nomic-embed-text:latest", "activo:7b"]
    descargados = _run(single_model.ensure(BASE, "activo:7b", force=True))
    assert sorted(descargados) == ["llama-previa:8b", "otra-app:13b"]
    assert "nomic-embed-text:latest" in fake.cargados and "activo:7b" in fake.cargados
    assert single_model.failure_stats()["count"] == 0


def test_un_embedding_nunca_es_el_activo_ni_descarga_nada(fake):
    from app.inference import single_model
    fake.cargados = ["activo:7b"]
    assert _run(single_model.ensure(BASE, "bge-m3:latest", force=True)) == []
    assert fake.cargados == ["activo:7b"]


def test_proveedor_ollama_revision_de_memoria_y_compactacion_pasan_por_el_cerrojo(fake):
    """La revisión periódica de memoria (`consolidation_job`) y la compactación usan `OllamaProvider.chat`: antes no pasaban por
    el cerrojo y podían dejar dos LLM cargados."""
    from app.providers.ollama import OllamaProvider
    fake.cargados = ["grande:27b"]
    _run(OllamaProvider(BASE).chat("pequeno:3b", [{"role": "user", "content": "resume"}]))
    assert ("descarga", "grande:27b") in fake.log
    chat = next(e for e in fake.log if e[0] == "chat")
    assert chat[2] == []


def test_proveedor_ollama_stream_tambien(fake):
    from app.providers.ollama import OllamaProvider
    fake.cargados = ["grande:27b"]

    async def go():
        async for _ in OllamaProvider(BASE).stream("pequeno:3b", [{"role": "user", "content": "hola"}]):
            pass
    _run(go())
    assert ("descarga", "grande:27b") in fake.log


def test_subagentes_comparten_el_chat_del_padre_y_se_serializan(fake):
    """MAS/subagentes usan el `chat` del padre (OllamaBackend): dos generaciones concurrentes del mismo endpoint no se solapan."""
    from app.inference import single_model
    activo = {"n": 0, "max": 0}

    async def gen(i):
        async with single_model.generation_slot(BASE, "padre:7b"):
            activo["n"] += 1
            activo["max"] = max(activo["max"], activo["n"])
            await asyncio.sleep(0.01)
            activo["n"] -= 1

    async def go():
        await asyncio.gather(*(gen(i) for i in range(4)))
    _run(go())
    assert activo["max"] == 1
    src = (APP / "harness" / "mas_team.py").read_text(encoding="utf-8")
    assert "generation_slot" in src


def test_banco_usa_el_backend_con_cerrojo_y_libera_otros():
    src = (RAIZ / "eval" / "harness_multi.py").read_text(encoding="utf-8")
    assert "OllamaBackend(" in src and "ollama_liberar" in src and "cargados_al_empezar" in src


def test_wiki_nocturna_no_genera_con_llm():
    """La wiki nocturna es extractiva (sin `model_fn` no llama a ningún modelo): no puede cargar un segundo LLM."""
    src = (APP / "routes" / "wiki.py").read_text(encoding="utf-8")
    assert "/api/chat" not in src and "/api/generate" not in src
    assert "model_fn=" not in src


def test_diagnostico_usa_el_llm_activo_y_no_un_embedding(fake, monkeypatch):
    from app.routes import health
    from app.inference import single_model
    single_model.set_active("activo:7b")
    assert health._modelo_prueba(["nomic-embed-text:latest", "otro:13b", "activo:7b"]) == "activo:7b"
    single_model._active = None
    assert health._modelo_prueba(["nomic-embed-text:latest", "otro:13b"]) == "otro:13b"
    assert health._modelo_prueba(["bge-m3:latest"]) is None


# ── guarda estática ────────────────────────────────────────────────────────────────────────────────────────────────────
_MARCAS = ("generation_slot", "ensure_logged", "single_model.ensure", "_sm.ensure", "single_model.activate", "_sm.activate", "self._slot(")
_PERMITIDOS = {
    # selftest: escenarios de autodiagnóstico que el usuario lanza a mano; descargan explícitamente (keep_alive 0) antes y después.
    "diagnostics/selftest_escala.py", "diagnostics/selftest_memoria.py", "diagnostics/selftest_interfaz.py",
    "diagnostics/selftest_scenarios.py", "diagnostics/selftest_steps.py",
    # generación de IMÁGENES (no es un LLM de texto; tiene su propio flujo de descarga)
    "routes/images.py",
    # el trabajo de chat en segundo plano llama al PROPIO backend (/api/chat de Andromeda), que ya toma el cerrojo
    "routes/chat_jobs.py",
    "advanced_diag/lite_client.py",   # ADV-DIAG: las pruebas de Andromeda llaman al /api/chat de Lite, que ya toma el cerrojo
}
# funciones internas cuyo ÚNICO llamador ya tiene el turno de generación (`OllamaBackend.chat` → `generation_slot`)
_LLAMADOR_CON_CERROJO = {("providers/inference_backend.py", "_chat_stream"), ("providers/inference_backend.py", "_chat_locked")}


def _es_ruta(n) -> bool:
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return n.value.rstrip().endswith(("/api/chat", "/api/generate"))
    if isinstance(n, ast.JoinedStr) and n.values and isinstance(n.values[-1], ast.Constant):
        return str(n.values[-1].value).endswith(("/api/chat", "/api/generate"))
    if isinstance(n, ast.BinOp):
        return _es_ruta(n.right)
    return False


def _es_descarga(call) -> bool:
    """POST con json={"model": …, "keep_alive": 0} y sin mensajes/prompt de verdad: descargar, no generar."""
    dicts = [kw.value for kw in call.keywords if kw.arg == "json"] + list(call.args)
    for d in dicts:
        if isinstance(d, ast.Dict):
            claves = {k.value: v for k, v in zip(d.keys, d.values, strict=True) if isinstance(k, ast.Constant)}
            ka = claves.get("keep_alive")
            return isinstance(ka, ast.Constant) and ka.value == 0 and "messages" not in claves
    return False


def _genera(fn) -> bool:
    """¿Hace la función una llamada (posicional) a /api/chat o /api/generate que no sea solo descargar?"""
    for n in ast.walk(fn):
        if isinstance(n, ast.Call) and any(_es_ruta(a) for a in n.args) and not _es_descarga(n):
            return True
    return False


def test_guarda_toda_generacion_del_backend_pasa_por_el_cerrojo():
    malas = []
    for p in sorted(APP.rglob("*.py")):
        rel = p.relative_to(APP).as_posix()
        if rel in _PERMITIDOS:
            continue
        arbol = ast.parse(p.read_text(encoding="utf-8"))
        texto = p.read_text(encoding="utf-8")
        for fn in ast.walk(arbol):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or not _genera(fn):
                continue
            src = ast.get_source_segment(texto, fn) or ""
            if any(m in src for m in _MARCAS) or (rel, fn.name) in _LLAMADOR_CON_CERROJO:
                continue
            # funciones anidadas: vale si la función que la contiene ya toma el cerrojo
            padre = next((f for f in ast.walk(arbol) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f is not fn
                          and any(x is fn for x in ast.walk(f))), None)
            if padre is not None and any(m in (ast.get_source_segment(texto, padre) or "") for m in _MARCAS):
                continue
            malas.append(f"{rel}:{fn.lineno} {fn.name}")
    assert not malas, "generan sin el cerrojo de un solo LLM: " + ", ".join(malas)
