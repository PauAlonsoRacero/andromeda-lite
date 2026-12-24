"""15.8a — sugerir subir UN escalón entre turnos; apagado por defecto; nunca más de un escalón ni modelos no instalados."""
from app.core import escalation as es

CAT = {"low": "q3:4b", "mid": "q3:8b", "high": "q3:14b", "ultra": "q3:32b"}


def test_apagado_por_defecto(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_SUGGEST_ESCALATION", raising=False)
    assert es.enabled() is False


def test_sin_fallo_no_sugiere():
    assert es.suggest(model="q3:8b", models_by_level=CAT, installed=None, stop_reason=None) is None
    assert es.suggest(model="q3:8b", models_by_level=CAT, installed=None, stop_reason="rounds") is None


def test_atascado_sube_un_solo_escalon():
    s = es.suggest(model="q3:8b", models_by_level=CAT, installed=set(CAT.values()), stop_reason="loop")
    assert (s["from_level"], s["to_level"], s["to_model"], s["reason"]) == ("mid", "high", "q3:14b", "stuck")


def test_respuesta_no_verificada_tambien_sugiere():
    assert es.suggest(model="q3:4b", models_by_level=CAT, installed=None, claims_unverified=1)["reason"] == "unverified"


def test_salta_al_siguiente_instalado_y_no_a_uno_que_no_esta():
    s = es.suggest(model="q3:8b", models_by_level=CAT, installed={"q3:8b", "q3:32b"}, stop_reason="tool_errors")
    assert s["to_level"] == "ultra"
    assert es.suggest(model="q3:8b", models_by_level=CAT, installed={"q3:8b"}, stop_reason="loop") is None


def test_en_el_techo_o_modelo_desconocido_no_sugiere():
    assert es.suggest(model="q3:32b", models_by_level=CAT, installed=None, stop_reason="loop") is None
    assert es.suggest(model="otro:1b", models_by_level=CAT, installed=None, stop_reason="loop") is None


def test_models_by_level_sin_registro():
    assert es.models_by_level(None) == {}


def test_15_8b_apagada_por_defecto_y_solo_un_reintento_sin_cambios(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_AUTO_ESCALATE", raising=False)
    assert es.can_retry(mutated=False, incognito=False, already=False) is False
    monkeypatch.setenv("ANDROMEDA_AUTO_ESCALATE", "1")
    assert es.can_retry(mutated=False, incognito=False, already=False) is True
    assert es.can_retry(mutated=True, incognito=False, already=False) is False      # hubo cambios: no se repite
    assert es.can_retry(mutated=False, incognito=True, already=False) is False
    assert es.can_retry(mutated=False, incognito=False, already=True) is False      # nunca más de un reintento


def test_loop_marca_mutated_solo_con_herramientas_que_cambian():
    from app.agent.loop import AgentLoop
    import inspect
    src = inspect.getsource(AgentLoop)
    assert src.count("self.mutated = True") == 2 and "self.mutated = False" in src
