"""AUD-010: el contexto heredado por un subagente es por lista positiva y plano; el YAML raro falla de forma controlada."""
import json

import pytest

from app.agent import subagents as sa


class _Servicio:                                             # objeto opaco de servicio
    token = "no-debe-salir"


def test_extra_anidado_y_objetos_no_se_heredan():
    e = sa.safe_extra({"project_id": "p", "provenance": {"src": "web", "credentials": {"k": "v"}, "x": _Servicio()},
                       "memory_store": _Servicio(), "allow_sensitive": True, "tainted": _Servicio()})
    assert e == {"project_id": "p", "provenance": {"src": "web"}}
    assert "no-debe-salir" not in json.dumps(e, default=str)


def test_inputs_sin_secretos_ni_objetos():
    d = sa.safe_inputs({"contenido": "hola", "cfg": {"api_key": "SECRETO", "ok": 1}, "svc": _Servicio(), "lst": [1, _Servicio()]})
    assert d == {"contenido": "hola", "cfg": {"ok": 1}, "lst": [1]}


@pytest.mark.parametrize("fm", ["- a\n- b", "solo texto", "name: [", "name: x\nmodel_level: fast\ntools: abc", "name: x\nmodel_level: fast\nmax_iter: foo"])
def test_yaml_invalido_falla_controlado(tmp_path, fm):
    (tmp_path / "x.md").write_text(f"---\n{fm}\n---\ncuerpo", encoding="utf-8")
    with pytest.raises(sa.SubagentError):
        sa.load(tmp_path)
