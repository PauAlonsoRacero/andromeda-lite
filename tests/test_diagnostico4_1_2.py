"""Fijan los arreglos del informe de depuración diagnóstico-4 (31-oct-2026).

F1  ADR: la generación interna usa streaming con timeout de INACTIVIDAD, no tope total.
F2  Prompt del generalista: no pide secciones con markdown que chocan con la regla de prosa.
F9  Wikipedia: User-Agent identificable (sin correo personal).
F11 Log de arranque: anuncia 127.0.0.1, que es donde escucha uvicorn.
"""
import asyncio
import json
from pathlib import Path

import httpx
import pytest

from app.routes import adr

ROOT = Path(__file__).resolve().parents[1]


def _ndjson(chunks):
    lineas = [json.dumps({"message": {"content": c}, "done": False}) for c in chunks]
    lineas.append(json.dumps({"message": {"content": ""}, "done": True}))
    return "\n".join(lineas) + "\n"


def _mock_client(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    real = httpx.AsyncClient

    def fabrica(**kw):
        kw.pop("transport", None)
        return real(transport=transport, **kw)

    monkeypatch.setattr(adr.httpx, "AsyncClient", fabrica)


def test_f1_adr_pide_streaming_y_junta_los_trozos(monkeypatch):
    def handler(request):
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(200, text=_ndjson(["## Título", " ok"]))

    _mock_client(monkeypatch, handler)
    out = asyncio.run(adr._generar_en_streaming("http://x", "m", [{"role": "user", "content": "hola"}]))
    assert out == "## Título ok"


def test_f1_timeout_de_inactividad_no_es_un_tope_de_60_s():
    assert adr.ADR_INACTIVIDAD_S >= 120.0


def test_f1_timeout_se_propaga_como_timeout_para_devolver_504(monkeypatch):
    def handler(request):
        raise httpx.ReadTimeout("sin datos", request=request)

    _mock_client(monkeypatch, handler)
    with pytest.raises(httpx.TimeoutException):
        asyncio.run(adr._generar_en_streaming("http://x", "m", []))


def test_f2_generalista_no_pide_secciones_con_markdown_por_defecto():
    texto = (ROOT / "backend/app/specialists/profiles.py").read_text(encoding="utf-8")
    assert "estructura la respuesta con secciones claras usando markdown" not in texto
    assert "responde en prosa" in texto


def test_f9_wikipedia_identifica_la_app_sin_correo_personal():
    texto = (ROOT / "backend/app/core/web_search.py").read_text(encoding="utf-8")
    assert "Andromeda/1.2" in texto
    assert "local AI assistant" not in texto
    assert "@" not in texto.split("Andromeda/1.2", 1)[1][:120]


def test_f11_log_de_arranque_anuncia_127_0_0_1():
    texto = (ROOT / "backend/app/__init__.py").read_text(encoding="utf-8")
    lineas = [l for l in texto.splitlines() if "Listo en" in l or "Docs: http" in l]
    assert lineas, "no se encontró el log de arranque"
    assert all("0.0.0.0" not in l for l in lineas)
    assert all("127.0.0.1" in l for l in lineas)


# ── F4: política de VRAM ────────────────────────────────────────────────────
import logging
from types import SimpleNamespace

from app.hardware.policy import PolicyEngine, LEVEL_VRAM_ESTIMATE, SYSTEM_VRAM_OVERHEAD_GB
from app.models.schemas import HardwareInfo
from app.specialists.profiles import SpecialistProfile


def _motor(monkeypatch, vram_libre):
    motor = PolicyEngine(str(ROOT / "config/hardware_policies.yaml"))
    monkeypatch.setattr(motor._detector, "get_current_vram_free", lambda: vram_libre)
    hw = HardwareInfo(os="Darwin", cpu_model="M4 Max", cpu_cores=16, ram_total_gb=48.0,
                      ram_available_gb=20.0, gpus=[], total_vram_gb=36.0, acceleration="metal", max_tier=3)
    esp = SpecialistProfile(id="generalist", name="G", model_name="gemma3:4b", domain="x",
                            description="x", active=True, vram_required_gb=3.0, min_tier=1, system_prompt="x")
    return motor, hw, esp


def test_f4_sin_registry_el_nivel_low_se_estima_como_low_no_como_mid():
    motor = PolicyEngine(str(ROOT / "config/hardware_policies.yaml"))
    vram, nivel = motor._get_specialist_vram("generalist", None, 3, 7.0, override_level="low")
    assert nivel == "low" and vram == LEVEL_VRAM_ESTIMATE["low"]


def test_f4_9_1_gb_libres_ya_no_dispara_degradacion_critica(monkeypatch, caplog):
    # Caso del log: 9,1 GB libres, presupuesto 7,1 GB; el nivel más bajo necesita 3,5 GB.
    motor, hw, esp = _motor(monkeypatch, 9.1)
    with caplog.at_level(logging.WARNING):
        pol = motor.derive_runtime_policy(hw, SimpleNamespace(), [esp], registry=None)
    assert pol.effective_specialists == ["generalist"]
    assert "DEGRADACIÓN CRÍTICA" not in caplog.text


def test_f4_vram_realmente_insuficiente_sigue_avisando_con_cifras_reales(monkeypatch, caplog):
    libre = SYSTEM_VRAM_OVERHEAD_GB + 1.0          # presupuesto 1 GB < 3,5 GB del nivel low
    motor, hw, esp = _motor(monkeypatch, libre)
    with caplog.at_level(logging.WARNING):
        pol = motor.derive_runtime_policy(hw, SimpleNamespace(), [esp], registry=None)
    assert pol.effective_specialists == ["generalist"]       # sigue usando el más ligero
    assert "DEGRADACIÓN CRÍTICA" in caplog.text
    assert "3.5GB" in caplog.text and "para cualquier modelo" not in caplog.text


# ── F6: ruta absoluta con el usuario mal escrito ────────────────────────────
from app.agent.coerce import coerce_args

_PARAMS_ESCRIBIR = {"properties": {"path": {"type": "string"}, "content": {"type": "string"}}}
_RAIZ = Path("/Users/ana/Desktop/Andromeda")


def _ruta(valor):
    return coerce_args("write_file", _PARAMS_ESCRIBIR, {"path": valor, "content": "x"}, root=_RAIZ)


def test_f6_usuario_mal_escrito_se_convierte_en_ruta_relativa():
    r = _ruta("/Users/pauolonso/Desktop/Andromeda/__selftest__/hola.txt")
    assert r.args["path"] == "__selftest__/hola.txt"
    assert any("otra raíz" in n for n in r.notes)


def test_f6_ruta_absoluta_correcta_sigue_funcionando():
    assert _ruta("/Users/ana/Desktop/Andromeda/a/b.txt").args["path"] == "a/b.txt"


@pytest.mark.parametrize("valor", [
    "/etc/passwd",                                           # sin la carpeta del proyecto: no se toca
    "/Users/x/Andromeda/../../etc/passwd",                  # intento de salir con ..
    "/Users/x/Andromeda/a/Andromeda/b.txt",                 # carpeta repetida: ambiguo, no se adivina
    "/Users/x/Andromeda",                                    # nada tras la carpeta
])
def test_f6_casos_ambiguos_o_peligrosos_no_se_reescriben(valor):
    assert _ruta(valor).args["path"] == valor


# ── F8: el agente y el chat dimensionan el contexto con la misma memoria ────
from app.core.inference_tuning import options_from_hardware
from app.routes import agent as agent_route


def _req(hardware):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(hardware=hardware)))


def test_f8_agente_y_chat_eligen_el_mismo_num_ctx(monkeypatch):
    hw = SimpleNamespace(total_vram_gb=36.0, ram_total_gb=48.0, cpu_cores=16, acceleration="metal")
    # RAM libre baja (un modelo de 20 GB residente): antes el agente caía a la franja de 8192.
    monkeypatch.setattr(agent_route, "_free_memory_gb", lambda: 14.0)
    from app.context.numctx import choose_num_ctx
    agente = choose_num_ctx("gemma3:4b", agent_route._stable_memory_gb(_req(hw))).num_ctx
    chat = options_from_hardware({}, hw)["num_ctx"]
    assert agente == chat == 32768                       # 36 GB de GPU: con 16 k el agente (40 herramientas) desbordaba en el diagnóstico real


def test_f8_sin_hardware_detectado_usa_la_memoria_libre(monkeypatch):
    monkeypatch.setattr(agent_route, "_free_memory_gb", lambda: 10.0)
    assert agent_route._stable_memory_gb(_req(None)) == 10.0


def test_f8_sin_gpu_usa_la_ram_total():
    hw = SimpleNamespace(total_vram_gb=0.0, ram_total_gb=16.0)
    assert agent_route._stable_memory_gb(_req(hw)) == 16.0


# ── F10 (comprobaciones de código fuente: el flujo real necesita Ollama) ─────
def test_f10_nivel_sin_modelo_conocido_no_se_da_por_verificado():
    texto = (ROOT / "backend/app/diagnostics/selftest_flow.py").read_text(encoding="utf-8")
    assert "if st == OK and not r[\"models\"]:" in texto and "nivel sin verificar" in texto


def test_f10_descarga_de_otras_ias_en_lite_es_info_no_warning():
    texto = (ROOT / "backend/app/providers/single_model.py").read_text(encoding="utf-8")
    linea = next(l for l in texto.splitlines() if '"activo": model}' in l)
    assert 'level="info"' in linea and 'level="warning"' not in linea


# ── F3: órdenes de idioma en imperativo o con gerundio ──────────────────────
from app.memory.consolidate import lang_statement, canonical


@pytest.mark.parametrize("texto,esperado", [
    ("Habla siempre en catalán", ("pos", "catalán")),
    ("Responde en francés, por favor", ("pos", "francés")),
    ("Please reply in German", ("pos", "alemán")),
    ("prefer speaking in French please", ("pos", "francés")),
    ("I prefer to talk in english", ("pos", "inglés")),              # ya funcionaba: no debe romperse
    ("Prefiero que me hables en castellano", ("pos", "español")),     # ya funcionaba
])
def test_f3_ordenes_de_idioma_reconocidas(texto, esperado):
    assert lang_statement(texto) == esperado


@pytest.mark.parametrize("texto", [
    "Mi madre siempre habla en catalán",       # hecho sobre otra persona
    "Me gusta el alemán",                       # gusto, no orden
    "Siempre hablo en inglés con mi familia",   # hecho propio, no pide nada
    "El tutorial está escrito en francés",
])
def test_f3_no_son_ordenes_de_idioma(texto):
    assert lang_statement(texto) is None



# ── F3 (c): el almacén de memoria abre con el modelo de embeddings elegido ──
def test_f3_memoria_abre_con_el_modelo_elegido_no_con_nomic_fijo(tmp_path, monkeypatch):
    from app.memory import embedding_catalog
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.delenv("ANDROMEDA_EMBED_MODEL", raising=False)
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    monkeypatch.setattr(embedding_catalog, "saved_choice", lambda: "qwen3-embedding:4b")
    from fastapi.testclient import TestClient
    from app import create_app
    with TestClient(create_app()) as c:
        assert c.app.state.memory_store.embed.model == "qwen3-embedding:4b"


def test_f3_sin_eleccion_sigue_el_respaldo(tmp_path, monkeypatch):
    from app.memory import embedding_catalog
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.delenv("ANDROMEDA_EMBED_MODEL", raising=False)
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    monkeypatch.setattr(embedding_catalog, "saved_choice", lambda: None)
    from fastapi.testclient import TestClient
    from app import create_app
    with TestClient(create_app()) as c:
        assert c.app.state.memory_store.embed.model == "nomic-embed-text"


# ── F12: «método no encontrado» de server/discover no es un error ────────────
def test_f12_servidor_antiguo_no_genera_errores_en_el_log(caplog):
    import sys
    from app.mcp.protocol import MCPStdioClient
    fake = str(ROOT / "tests" / "fixtures" / "fake_mcp_server.py")

    async def go():
        c = MCPStdioClient("fake", [sys.executable, fake, "legacy"])
        try:
            return await c.connect()
        finally:
            await c.disconnect()

    with caplog.at_level(logging.DEBUG):
        assert asyncio.run(go()) is True
    errores = [r for r in caplog.records if r.levelno >= logging.ERROR and "MCP" in r.getMessage()]
    assert not errores, [r.getMessage() for r in errores]


# ── F5: /api/components no congela el bucle de eventos ──────────────────────
def test_f5_components_no_bloquea_el_bucle_de_eventos():
    import time as _t
    from app.routes import components_health as ch

    class Memoria:
        def get_stats(self):
            _t.sleep(0.4)                      # sonda lenta (disco frío): antes paraba TODO el servidor
            return {"total": 3}

    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(memory_store=Memoria())))

    async def go():
        ticks = 0
        parar = asyncio.Event()

        async def latido():
            nonlocal ticks
            while not parar.is_set():
                ticks += 1
                await asyncio.sleep(0.01)

        t = asyncio.create_task(latido())
        resp = await ch.components(req)
        parar.set()
        await t
        return resp, ticks

    resp, ticks = asyncio.run(go())
    assert json.loads(resp.body)["components"]["memory"]["metric_n"] == 3
    assert ticks >= 15, f"el bucle solo avanzó {ticks} veces durante una sonda de 0,4 s: sigue bloqueado"
