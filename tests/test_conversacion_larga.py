"""La conversación previa llega entera al modelo, el texto grande no se come la respuesta y las capas de sistema van unidas."""
from __future__ import annotations

import asyncio

import pytest

from app.context import ctx_policy, turn_budget
from app.harness import prompt_builder as pb
from app.harness.chat_history import _turno_literal
from app.providers.inference_backend import OllamaBackend
from app.providers.system_merge import merge_system

FUNCION = "def calcula_iva(base, tipo=0.21):\n    total = base * (1 + tipo)\n    return round(total, 2)"


@pytest.fixture(autouse=True)
def _sin_ajustes(monkeypatch, tmp_path):
    from app.platform_support import paths
    from app.providers.load_profile import PROFILES
    monkeypatch.setattr(paths, "data_dir", lambda: tmp_path)
    for v in ("ANDROMEDA_NUM_PREDICT", "ANDROMEDA_NUM_CTX", "ANDROMEDA_CTX_POR_POTENCIA"):
        monkeypatch.delenv(v, raising=False)
    yield
    PROFILES.reset()


def _prompt(historial, mensaje="¿Y ahora?", num_ctx=8192, **bloques) -> str:
    p = pb.PromptParts(message=mensaje, **bloques)
    if num_ctx:
        p.meta.update(num_ctx=num_ctx, model="m:7b")
    asyncio.run(pb.add_history(p, historial, 50))
    return p.render()


# ── Historial ──────────────────────────────────────────────────────────────
def test_un_dato_lejos_del_principio_y_el_codigo_de_antes_llegan_enteros():
    largo = "x " * 750 + "la clave del informe es LUNA-42 " + "y " * 400
    h = [{"role": "user", "content": largo}, {"role": "assistant", "content": "Anotado."},
         {"role": "user", "content": "Escribe la función del IVA"}, {"role": "assistant", "content": f"Aquí está:\n```python\n{FUNCION}\n```"},
         {"role": "user", "content": "Gracias"}, {"role": "assistant", "content": "De nada."}]
    final = _prompt(h)
    assert "LUNA-42" in final and FUNCION in final


def test_si_no_cabe_quedan_enteros_los_turnos_recientes_y_un_resumen_de_los_demas():
    h = [{"role": "user", "content": "El proyecto se llama Faro y su versión es la 3.4.1. " + "relleno " * 900}]
    h += [{"role": "assistant" if i % 2 else "user", "content": f"turno {i} " + "palabra " * 300} for i in range(1, 12)]
    h.append({"role": "assistant", "content": f"```python\n{FUNCION}\n```"})
    p = pb.PromptParts(message="sigue")
    p.meta.update(num_ctx=8192, model="m:7b")
    asyncio.run(pb.add_history(p, h, 50))
    antes = p.history
    p.render()
    assert p.history == antes, "el tope del bloque volvió a recortar el historial"
    assert FUNCION in p.history and "Resumen de" in p.history and "Faro" in p.history
    assert p.meta["context_compacted"] is True


def test_un_unico_turno_enorme_conserva_el_principio_y_el_final():
    p = pb.PromptParts(message="sigue")
    p.meta.update(num_ctx=8192, model="m:7b")
    asyncio.run(pb.add_history(p, [{"role": "user", "content": "INICIO " + "palabra " * 9000 + "FINAL"}], 50))
    antes = p.history
    p.render()
    assert "INICIO" in antes and antes.endswith("FINAL") and p.history == antes


def test_las_llamadas_a_herramientas_no_vuelven_pero_el_codigo_que_las_menciona_si():
    codigo = '```json\n{"tool": "ejemplo"}\n```'
    assert _turno_literal('Voy {"tool": "edit_file", "input": {}} ya') == "Voy  ya"
    assert _turno_literal(codigo) == codigo


# ── Ventana ────────────────────────────────────────────────────────────────
def _presupuesto(num_ctx, limite):
    return {"num_ctx": num_ctx, "limite": limite, "motivo": "", "fit_ctx": limite}


@pytest.mark.parametrize("chars", [22_000, 26_000])
def test_la_ventana_crece_para_que_quede_sitio_a_la_respuesta(chars):
    payload = {"model": "crece:7b", "messages": [{"role": "system", "content": "s" * 4000}, {"role": "user", "content": "a" * chars}]}
    turn_budget.apply_payload(payload, _presupuesto(8192, 32768), dynamic=True)
    assert 8192 < payload["options"]["num_ctx"] <= 32768
    assert payload["options"]["num_predict"] >= turn_budget.RESPUESTA_MINIMA


def test_un_texto_corto_no_cambia_la_ventana():
    b = {"m": _presupuesto(8192, 32768)}
    assert turn_budget.ajustar(b, "hola") == b
    assert turn_budget.exceso(b, "hola", "hola") is None


def test_si_no_cabe_se_avisa_con_cuantas_partes_hacen_falta():
    texto = "a" * 60_000
    b = turn_budget.ajustar({"m": _presupuesto(8192, 12288)}, texto)
    x = turn_budget.exceso(b, texto, texto)
    assert x and x["parts"] * x["max_chars"] >= len(texto)
    trozo = "a" * x["max_chars"]
    assert turn_budget.exceso(turn_budget.ajustar(b, trozo), trozo, trozo) is None, "cada parte propuesta debe caber"
    assert str(x["parts"]) in turn_budget.aviso_exceso(x)


def test_el_limite_de_crecimiento_respeta_modelo_memoria_y_ajuste_manual(monkeypatch):
    c = ctx_policy.choose("x:8b", "low", 48.0, model_max_ctx=131072, fit_ctx=40000)
    assert c["num_ctx"] < c["limite"] == 40000
    monkeypatch.setenv("ANDROMEDA_NUM_CTX", "8192")
    c = ctx_policy.choose("x:8b", "low", 48.0, model_max_ctx=131072, fit_ctx=40000)
    assert c["limite"] == c["num_ctx"] == 8192


# ── Capas de sistema ───────────────────────────────────────────────────────
def _plantilla_estricta(mensajes) -> None:
    """Como la plantilla de Qwen 3.5 en Hugging Face: un solo mensaje de sistema y el primero."""
    for i, m in enumerate(mensajes):
        if m["role"] == "system" and i:
            raise ValueError("System message must be at the beginning.")


def test_code_y_el_agente_mandan_un_solo_mensaje_de_sistema():
    m = [{"role": "system", "content": "BASE"}, {"role": "system", "content": "MEMORIA"},
         {"role": "user", "content": "hola"}, {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "leer"}}] * 2},
         {"role": "tool", "content": "uno"}, {"role": "system", "content": "REGLA"}, {"role": "tool", "content": "dos"},
         {"role": "assistant", "content": "hecho"}, {"role": "system", "content": "TURNO"}, {"role": "user", "content": "sigue"},
         {"role": "system", "content": "CIERRE"}]
    copia = [dict(x) for x in m]
    with pytest.raises(ValueError):
        _plantilla_estricta(m)
    out = OllamaBackend("http://127.0.0.1:9", "m:7b").build_chat_body(m, {})["messages"]
    _plantilla_estricta(out)
    assert out[0]["content"] == "BASE\n\nMEMORIA"
    assert [x["role"] for x in out] == ["system", "user", "assistant", "tool", "tool", "user", "assistant", "user"]
    assert "REGLA" in out[5]["content"]
    assert out[-1]["content"].index("TURNO") < out[-1]["content"].index("sigue") < out[-1]["content"].index("CIERRE")
    assert m == copia, "los mensajes de la sesión no se tocan"


def test_lo_que_ya_iba_unido_no_cambia_y_el_prefijo_es_estable():
    simple = [{"role": "system", "content": "BASE"}, {"role": "user", "content": "a"}]
    assert merge_system(simple) == simple
    uno = [{"role": "system", "content": "A"}, {"role": "system", "content": "B"}, {"role": "user", "content": "1"},
           {"role": "assistant", "content": "2"}]
    dos = merge_system([*uno, {"role": "system", "content": "del turno"}, {"role": "user", "content": "3"}])
    assert dos[:3] == merge_system(uno), "una capa del turno no debe cambiar lo anterior"
