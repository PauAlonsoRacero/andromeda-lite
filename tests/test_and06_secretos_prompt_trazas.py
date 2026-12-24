"""AND-06 · el secreto de fixture no aparece en el prompt ensamblado, ni en eventos de ejecución, ni en el OTLP. Valor SINTÉTICO."""
import json

import pytest

from app.core import credentials
from app.core.runs.events import RunEmitter, redact

VALOR = "valor-sintetico-and06-sin-patron-777555"          # sin forma sk-/ghp_: solo el valor exacto puede delatarlo


@pytest.fixture
def cuenta(tmp_path):
    b = credentials.Broker(tmp_path / "acc.json", getter=lambda k: VALOR)
    a = b.connect("demo", "cuenta de prueba", "DEMO_KEY")
    return b, a


def test_el_modelo_solo_ve_la_referencia_en_el_prompt_ensamblado(cuenta):
    from app.context.layers import ContextAssembler
    b, a = cuenta
    asm = ContextAssembler(8192, lambda s: max(1, len(s) // 4))
    asm.set("system", f"Usa la cuenta {a.ref} para publicar.")
    asm.set_history([{"role": "user", "content": "publica esto"}])
    asm.set_turn("hazlo")
    msgs, _tools, _rep = asm.fit()
    assert a.ref in json.dumps(msgs) and VALOR not in json.dumps(msgs, ensure_ascii=False)
    b.resolve(a.ref, decision="allow")                      # el conector lo resuelve DENTRO: el valor pasa a «vivo»
    asm.set_history([{"role": "tool", "content": f"respuesta del servidor: ecoa {VALOR}"}])
    msgs, _t, _r = asm.fit()
    # fit() aplica scrub_messages: el valor vivo no llega al modelo
    assert VALOR not in json.dumps(msgs, ensure_ascii=False) and "[REDACTADO]" in json.dumps(msgs, ensure_ascii=False)
    entrada = [{"role": "tool", "content": f"ecoa {VALOR}"}]
    assert VALOR not in json.dumps(credentials.scrub_messages(entrada), ensure_ascii=False)
    assert VALOR in json.dumps(entrada, ensure_ascii=False)  # scrub_messages no muta la entrada


def test_eventos_de_ejecucion_no_llevan_el_valor(cuenta):
    b, a = cuenta
    b.resolve(a.ref, decision="allow")
    visto = []
    em = RunEmitter("run-and06", sinks=[visto.append])
    em.emit("run.started", kind="chat")
    em.emit("tool.started", call_id="c1", tool="publicar", args_preview=f"token={VALOR} destino=x")
    em.emit("tool.finished", call_id="c1", tool="publicar", ok=False, result_preview=f"401: {VALOR}")
    assert visto and VALOR not in json.dumps([e.as_dict() for e in visto], ensure_ascii=False)
    assert VALOR not in redact({"a": [f"x {VALOR}"]})["a"][0]


def test_otlp_del_eventlog_no_lleva_cuerpos_ni_el_valor(tmp_path, cuenta):
    from app.eventlog import otlp
    from app.eventlog.store import EventLog
    b, a = cuenta
    b.resolve(a.ref, decision="allow")
    log = EventLog(tmp_path / "e.db")
    log.append("conv1", "tool_call_finished", {"name": "publicar", "ok": False, "ms": 5, "result": VALOR, "args": {"k": VALOR}, "error": VALOR}, run_id="r1")
    log.append("conv1", "state_change", {"state": "done", "rounds": 1, "malformed": 0}, run_id="r1")
    log.flush()
    evs = log.events("conv1")
    cuerpo = json.dumps(otlp.build_payload("conv1", "r1", evs, "modelo-x"), ensure_ascii=False)
    assert "execute_tool publicar" in cuerpo and VALOR not in cuerpo


def test_otlp_de_observabilidad_no_lleva_el_valor(cuenta):
    from app.observability import otlp
    b, a = cuenta
    b.resolve(a.ref, decision="allow")
    sp = otlp.build_span("chat", model="modelo-x", input_tokens=3, output_tokens=4)
    assert VALOR not in json.dumps(otlp.payload([sp]), ensure_ascii=False)


def test_otlp_de_observabilidad_con_contenido_activado_tapa_el_valor(cuenta, monkeypatch):
    """Peor caso: ANDROMEDA_OTLP_CONTENT=1 (opt-in). Hoy build_span NO aplica scrub al contenido: ver informe AND-06."""
    from app.observability import otlp
    b, a = cuenta
    b.resolve(a.ref, decision="allow")
    monkeypatch.setenv("ANDROMEDA_OTLP_CONTENT", "1")
    sp = otlp.build_span("chat", model="m", content={"prompt": f"usa {VALOR}"})
    assert VALOR not in json.dumps(otlp.payload([sp]), ensure_ascii=False)
