"""Correcciones de las pruebas reales con Ollama (08/12/2026, M4 Max, phi3.5:3.8b y gemma4:12b). Sin red ni Ollama real.

  1) un modelo que no admite herramientas (HTTP 400 «does not support tools»): el bucle ya cae a JSON estructurado; ahora además LO RECUERDA
     (`backend_caps.observe`) y las lecturas de capacidades siguientes lo dan por «sin tools» sin repetir la petición fallida;
  2) gemma4:12b declara «vision» y la medición dice que no: las capacidades efectivas usan la sonda / observación / medición de visión
     (solo degradan, nunca suben; sin tablas = igual que antes);
  3) phi3.5 llamó 22 veces seguidas a write_file sobre el mismo archivo con contenido distinto: la repetición exacta no saltaba;
  4) el prefijo: la guía «craft» aparece por primera vez en el turno 3 como capa de sistema y rompe la caché del historial; la colocación
     «cola» (antes del último mensaje de usuario) la deja intacta (helper `agent/prefix_layers.py`, tras ANDROMEDA_CRAFT_TAIL).
"""
import asyncio
import json
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from app.agent import budget  # noqa: E402
from app.agent.capabilities import ModelCaps, clear_cache, effective_caps, model_capabilities, parse_show  # noqa: E402,F401
from app.agent.loop import AgentLoop, ModelReply  # noqa: E402
from app.agent.tools import ToolContext, default_registry  # noqa: E402
from app.core import backend_caps  # noqa: E402
from app.core.workspace import Workspace  # noqa: E402


@pytest.fixture(autouse=True)
def datos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    clear_cache()
    yield
    clear_cache()


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("c", "turno", "agente")
    return w


def guion(*replies):
    vistos, it = [], iter(replies)

    async def chat(messages, opts):
        vistos.append((list(messages), dict(opts)))
        r = next(it)
        if isinstance(r, Exception):
            raise r
        return r
    chat.vistos = vistos
    return chat


def call(name, **a):
    return {"name": name, "arguments": a}


def js(*calls, msg=""):
    return ModelReply(json.dumps({"message": msg, "tool_calls": list(calls)}))


def show(*caps, ctx=8192):
    async def fetch(url, name):
        return {"capabilities": list(caps), "model_info": {"x.context_length": ctx}}
    return fetch


def run(c):
    return asyncio.run(c)


# ── 1 · modelo sin herramientas: se recuerda ──────────────────────────────────────────────────────────────────────────────────
def test_1_observacion_degrada_tools_declaradas_y_sobrevive_a_una_sonda():
    assert backend_caps.effective(True, "ollama", "m", "tools") == (True, None)               # sin tablas = como antes
    backend_caps.observe("ollama", "m", "tools", False, "does not support tools")
    ok, why = backend_caps.effective(True, "ollama", "m", "tools")
    assert ok is False and "does not support tools" in why
    assert backend_caps.effective(False, "ollama", "m", "tools") == (False, None)             # nunca se «sube» lo no declarado
    backend_caps.save_result("ollama", "m", "0.40", {"turn": {"available": True}})            # una sonda NUEVA no borra la observación
    assert backend_caps.observed("ollama", "m", "tools")["available"] is False
    assert backend_caps.forget("ollama", "m") == 1
    assert backend_caps.observed("ollama", "m", "tools") is None


def test_1_la_sonda_mas_reciente_gana_a_la_observacion_antigua():
    backend_caps.observe("ollama", "m", "tools", False, "400")
    backend_caps.save_result("ollama", "m", "0.40", {"tools": {"available": True}}, checked_at="2999-01-01T00:00:00+00:00")
    assert backend_caps.effective(True, "ollama", "m", "tools") == (True, None)               # el runtime se actualizó y la sonda lo confirma
    backend_caps.save_result("ollama", "m", "0.40", {"tools": {"available": False, "reason": "no llamó"}}, checked_at="2999-01-02T00:00:00+00:00")
    ok, why = backend_caps.effective(True, "ollama", "m", "tools")
    assert ok is False and "sonda" in why


def test_1_bucle_recuerda_que_el_runtime_rechazo_las_nativas(ws):
    err = Exception("OllamaRequestError: El modelo «phi3.5:3.8b» no admite herramientas. Elige uno con la capacidad «tools»")
    chat = guion(err, js(call("write_file", path="a.txt", content="hola")), js(msg="He creado a.txt."))
    loop = AgentLoop(default_registry(), chat, ToolContext(ws), tool_mode="native", model="phi3.5:3.8b")
    r = run(loop.run([{"role": "user", "content": "crea a.txt"}]))
    assert ws.read("a.txt") == "hola" and loop.tool_mode == "structured" and "a.txt" in r.text
    assert backend_caps.observed("ollama", "phi3.5:3.8b", "tools")["available"] is False
    # la siguiente lectura de capacidades (aunque /api/show diga «tools») ya arranca en modo estructurado
    caps = run(model_capabilities("http://x", "phi3.5:3.8b", show("completion", "tools")))
    assert caps.tools is False and caps.tool_mode == "structured" and caps.degraded and caps.degraded[0][0] == "tools"
    assert caps.chat_capable                                                                   # sigue siendo un modelo de chat


def test_1_otro_modelo_no_se_ve_afectado():
    backend_caps.observe("ollama", "phi3.5:3.8b", "tools", False, "400")
    caps = run(model_capabilities("http://x", "gemma4:12b", show("completion", "tools")))
    assert caps.tools is True and caps.degraded == ()


# ── 2 · visión declarada pero medida como fallida ─────────────────────────────────────────────────────────────────────────────
def test_2_vision_declarada_y_medida_como_fallida_se_degrada(monkeypatch):
    base = parse_show({"capabilities": ["audio", "completion", "thinking", "tools", "vision"]})
    assert base.vision is True
    assert effective_caps(base, "gemma4:12b").vision is True                                    # sin medición, se respeta lo declarado
    monkeypatch.setattr("app.core.vision_profile.failed_here", lambda m: m == "gemma4:12b")
    ef = effective_caps(base, "gemma4:12b")
    assert ef.vision is False and ef.tools is True and dict(ef.degraded)["vision"].startswith("declarada por el servidor")
    assert effective_caps(base, "otro:1b").vision is True


def test_2_sonda_negativa_de_vision_degrada_y_una_tabla_rota_no_lanza(monkeypatch):
    backend_caps.save_result("ollama", "g", "0.40", {"vision": {"available": False, "reason": "respuesta vacía"}})
    ef = effective_caps(parse_show({"capabilities": ["vision", "completion"]}), "g")
    assert ef.vision is False and "respuesta vacía" in dict(ef.degraded)["vision"]
    monkeypatch.setattr("app.core.backend_caps.entry", lambda *a, **k: (_ for _ in ()).throw(OSError("tabla rota")))
    assert effective_caps(parse_show({"capabilities": ["vision"]}), "g").vision is True        # tabla ilegible = no se toca nada


# ── 3 · reescrituras seguidas del mismo archivo ───────────────────────────────────────────────────────────────────────────────
def _escribe(det, ruta, i):
    return det.observe_call("write_file", {"path": ruta, "content": f"v{i}", "checksum": f"c{i}"}, mutating=True)


def test_3_el_detector_exacto_no_veia_el_bucle_de_phi35():
    det = budget.RepetitionDetector(ow_stop=0)                                                # sin la regla nueva = comportamiento anterior
    assert {_escribe(det, "notas.md", i) for i in range(22)} == {"ok"}


def test_3_reescribir_el_mismo_archivo_avisa_a_la_3_y_para_a_la_5():
    det = budget.RepetitionDetector()
    niveles = [_escribe(det, "NOTAS.md" if i % 2 else "/tmp/p/notas.md", i) for i in range(6)]    # mayúsculas y ruta absoluta = mismo destino
    assert niveles[:2] == ["ok", "ok"] and niveles[2] == "warn" and niveles[3] == "warn" and niveles[4] == "stop"
    assert det.last_kind == "overwrite"


def test_3_flujos_legitimos_no_saltan():
    det = budget.RepetitionDetector()
    assert [_escribe(det, f"pkg{i}/__init__.py", i) for i in range(8)] == ["ok"] * 8             # muchos «__init__.py» de carpetas distintas
    det = budget.RepetitionDetector()
    niveles = []
    for i in range(8):                                                                          # escribir, probar, escribir…
        niveles.append(_escribe(det, "a.py", i))
        det.observe_call("run_tests", {}, mutating=False)
    assert set(niveles) == {"ok"}
    det = budget.RepetitionDetector()
    assert [det.observe_call("edit_file", {"path": "a.py", "old": f"x{i}", "new": "y"}, mutating=True) for i in range(6)] == ["ok"] * 6


def test_3_variable_de_entorno_la_apaga(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_OVERWRITE_STOP", "0")
    det = budget.RepetitionDetector()
    assert {_escribe(det, "n.md", i) for i in range(10)} == {"ok"}


def _bucle_reescritor(ws, n=12):
    reps = [js(call("write_file", path="NOTAS.md", content=f"hola {i}", checksum=f"c{i}")) for i in range(n)] + [js(msg="fin")]
    loop = AgentLoop(default_registry(), guion(*reps), ToolContext(ws), tool_mode="structured", max_rounds=30)
    r = run(loop.run([{"role": "user", "content": "Crea NOTAS.md con «hola mundo»."}]))
    return r, [e for e in loop.events if e.get("type") == "tool" and e.get("name") == "write_file"]


def test_3_el_bucle_para_con_un_modelo_que_reescribe_sin_parar(ws, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_OVERWRITE_STOP", "0")                                       # antes: nada lo detenía
    r0, esc0 = _bucle_reescritor(ws)
    assert len(esc0) >= 12 and r0.stop_reason != "loop"
    monkeypatch.delenv("ANDROMEDA_OVERWRITE_STOP")
    r, esc = _bucle_reescritor(ws)                                                             # ahora: aviso, UNA replanificación y parada
    assert 4 <= len(esc) <= 8 and r.stop_reason == "loop"


# ── 4 · prefijo: la guía craft en cola ────────────────────────────────────────────────────────────────────────────────────────
def _prefijo_comun(a, b):
    n = 0
    for x, y in zip(a, b, strict=False):
        if x != y:
            break
        n += 1
    return n


def test_4_la_guia_craft_en_cabeza_rompe_el_historial_y_en_cola_no(monkeypatch):
    from app.agent import prefix_layers as pl
    base = [{"role": "system", "content": "BASE"}]
    hist = [{"role": "user", "content": "u1"}, {"role": "assistant", "content": "a1"}, {"role": "user", "content": "u2"},
            {"role": "assistant", "content": "a2"}]
    turno2 = base + hist[:2] + [{"role": "user", "content": "u2"}]
    guia = "GUIA CRAFT"
    t3_cabeza = base + [{"role": "system", "content": guia}] + hist + [{"role": "user", "content": "u3"}]
    assert _prefijo_comun(turno2, t3_cabeza) == 1                                               # solo la base: todo el historial se reevalúa
    monkeypatch.setenv("ANDROMEDA_CRAFT_TAIL", "1")
    capas, mensajes = pl.place_guidance(base, hist + [{"role": "user", "content": "u3"}], guia)
    t3_cola = [*capas, *mensajes]
    assert _prefijo_comun(turno2, t3_cola) == 4                                                 # base + u1 + a1 + u2 se conservan
    assert t3_cola[-2] == {"role": "system", "content": guia} and t3_cola[-1]["content"] == "u3"
    assert sum(1 for m in t3_cola if m["content"] == guia) == 1


def test_4_apagado_por_defecto_es_identico_a_antes(monkeypatch):
    from app.agent import prefix_layers as pl
    monkeypatch.delenv("ANDROMEDA_CRAFT_TAIL", raising=False)
    base = [{"role": "system", "content": "BASE"}]
    msgs = [{"role": "user", "content": "u"}]
    capas, mensajes = pl.place_guidance(base, msgs, "G")
    assert capas == base + [{"role": "system", "content": "G"}] and mensajes == msgs
    assert pl.place_guidance(base, msgs, "") == (base, msgs)                                   # sin guía no se toca nada
    monkeypatch.setenv("ANDROMEDA_CRAFT_TAIL", "1")
    assert pl.place_guidance(base, [], "G") == (base + [{"role": "system", "content": "G"}], [])    # sin mensajes: no hay dónde ponerla


def test_4_dentro_de_una_tarea_la_guia_queda_antes_del_ultimo_mensaje_de_usuario(monkeypatch):
    """Durante las rondas de herramientas el último mensaje de usuario no cambia: la guía tampoco se mueve, y nunca se intercala
    entre una llamada del asistente y su resultado."""
    from app.agent import prefix_layers as pl
    monkeypatch.setenv("ANDROMEDA_CRAFT_TAIL", "1")
    msgs = [{"role": "user", "content": "u"}, {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "x"}}]},
            {"role": "tool", "content": "r"}]
    capas, mensajes = pl.place_guidance([], msgs, "G")
    assert capas == [] and mensajes == [{"role": "system", "content": "G"}, *msgs]
    _, mensajes2 = pl.place_guidance([], msgs + [{"role": "assistant", "content": "ok"}], "G")
    assert mensajes2[:4] == mensajes                                                             # las rondas nuevas solo añaden al final


# ── 5 · esquemas diferidos: lo que el usuario nombra se ofrece ───────────────────────────────────────────────────────────────
def _registro_completo():
    from app.agent.registry import build_registry
    return build_registry()


def _schemas_act():
    return _registro_completo().schemas("act", None)


def _tokens(schemas):                                                                          # mismo orden de magnitud que el medidor (≈4 car/token)
    return len(json.dumps(schemas, ensure_ascii=False)) // 4


def test_5_artifact_create_nombrada_ya_no_se_difiere():
    from app.agent import tool_prune as tp
    sch = _schemas_act()
    nombres = {s["function"]["name"] for s in sch}
    assert "artifact_create" in nombres
    antes, _ = tp.diferir(sch, set(), mode="act")                                              # sin prompt = comportamiento anterior
    assert "artifact_create" not in {s["function"]["name"] for s in antes}
    for prompt in ("Crea un artefacto de tipo documento con el informe", "usa artifact_create para hacer una hoja de cálculo", "Make an artifact"):
        ofr, dif = tp.diferir(sch, set(), mode="act", prompt=prompt)
        of = {s["function"]["name"] for s in ofr}
        assert {"artifact_create", "artifact_patch", "artifact_read"} <= of and tp.FIND_TOOLS in of
        assert "artifact_export" not in of or "artifact_export" in prompt.lower()                # el resto de la familia sigue a un find_tools
        assert not ({"artifact_create"} & {s["function"]["name"] for s in dif})
        assert [n for n in (s["function"]["name"] for s in sch) if n in of] == [s["function"]["name"] for s in ofr if s["function"]["name"] != tp.FIND_TOOLS]
    print("tokens ofrecidos antes:", _tokens(antes), "después:", _tokens(ofr), "(41+ esquemas completos:", _tokens(sch), ")")
    assert _tokens(ofr) - _tokens(antes) < 0.2 * _tokens(sch)                                   # el coste extra es una fracción de ofrecerlo todo


def test_5_una_herramienta_nombrada_por_su_nombre_exacto_se_conserva():
    from app.agent import tool_prune as tp
    sch = _schemas_act()
    otros = [n for n in (s["function"]["name"] for s in sch) if n not in tp._nucleo("code") and not n.startswith("artifact_") and n != tp.FIND_TOOLS]
    elegido = otros[0]
    ofr, _ = tp.diferir(sch, set(), mode="act", prompt=f"Llama a {elegido} con lo que haga falta")
    assert elegido in {s["function"]["name"] for s in ofr}
    ofr2, _ = tp.diferir(sch, set(), mode="act", prompt="hola, ¿qué tal?")
    assert elegido not in {s["function"]["name"] for s in ofr2}                                 # sin mención sigue diferida


def test_5_el_bucle_pasa_el_prompt_del_usuario_a_diferir(ws):
    chat = guion(js(msg="hecho"))
    loop = AgentLoop(_registro_completo(), chat, ToolContext(ws), tool_mode="structured")
    run(loop.run([{"role": "user", "content": "viejo"}, {"role": "assistant", "content": "ok"},
                  {"role": "user", "content": [{"type": "text", "text": "Crea un artefacto de documento"}]}]))
    assert loop._prompt_usuario == "Crea un artefacto de documento"
    ofr = loop._diferir(_schemas_act(), 9999)
    assert "artifact_create" in {s["function"]["name"] for s in ofr}
