"""AND-46 — validación semántica (null vs omitido, enum con sugerencia, fechas, nombres parecidos), ejemplos solo en ambiguas."""
import pytest

from app.agent import fewshot
from app.agent.coerce import coerce_args, suggestion_text, type_problems, validate_args
from app.agent.tools import ToolArgError, ToolContext, default_registry
from app.core.workspace import Workspace
from app.mcp.deferred import DeferredToolbox

AGENDA = {"type": "object", "required": ["titulo"], "properties": {
    "titulo": {"type": "string"}, "start_date": {"type": "string", "format": "date"}, "end_date": {"type": "string", "format": "date"},
    "min_precio": {"type": "number"}, "max_precio": {"type": "number"},
    "modo": {"type": "string", "enum": ["privado", "publico"]}, "nota": {"type": "string"},
    "cantidad": {"type": "integer", "minimum": 1, "maximum": 10}}}


def test_null_en_opcional_es_omitido_y_en_obligatorio_se_pide_valor():
    c = coerce_args("agenda", AGENDA, {"titulo": "x", "nota": None, "modo": None})
    assert "nota" not in c.args and "modo" not in c.args and any("null" in n for n in c.notes)
    c2 = coerce_args("agenda", AGENDA, {"titulo": None})
    assert c2.args["titulo"] is None
    assert any("obligatorio" in p and "null" in p for p in validate_args("agenda", AGENDA, c2.args))


def test_null_respeta_esquemas_que_lo_admiten():
    sch = {"type": "object", "properties": {"a": {"type": ["string", "null"]}, "b": {"type": "string", "nullable": True}}, "required": []}
    assert coerce_args("t", sch, {"a": None, "b": None}).args == {"a": None, "b": None}      # tipo lista: tampoco rompe


def test_enum_desconocido_con_sugerencia_y_sin_inventar():
    p = type_problems("agenda", AGENDA, {"titulo": "x", "modo": "publicco"})
    assert p and "privado, publico" in p[0] and "«publico»" in p[0]
    p2 = type_problems("agenda", AGENDA, {"titulo": "x", "modo": "zzzz"})
    assert "quisiste" not in p2[0]


def test_fechas_incompatibles_y_mal_formadas():
    ok = {"titulo": "x", "start_date": "2026-03-01", "end_date": "2026-03-05"}
    assert validate_args("agenda", AGENDA, ok) == []
    mal = validate_args("agenda", AGENDA, {**ok, "start_date": "2026-04-01"})
    assert len(mal) == 1 and "«end_date» es anterior a «start_date»" in mal[0] and "2026" not in mal[0]    # sin repetir valores
    assert any("fecha ISO" in p for p in validate_args("agenda", AGENDA, {"titulo": "x", "start_date": "mañana"}))
    assert validate_args("agenda", AGENDA, {"titulo": "x", "min_precio": 5, "max_precio": 3})
    assert any("≤ 10" in p for p in validate_args("agenda", AGENDA, {"titulo": "x", "cantidad": 11}))


def test_nombre_parecido_solo_sugiere_no_reasigna():
    c = coerce_args("agenda", AGENDA, {"titulo": "x", "start_dat": "2026-01-01"})
    assert "start_date" not in c.args and c.suggestions == {"start_dat": "start_date"}
    assert "«start_dat» era «start_date»" in suggestion_text(c.suggestions)


def test_registro_integrado_no_ejecuta_llamada_invalida(tmp_path):
    reg, ctx = default_registry(), ToolContext(Workspace(root=tmp_path, versions=False))
    with pytest.raises(ToolArgError, match="null"):
        reg.call("write_file", {"path": "a.txt", "content": None}, ctx)
    assert not (tmp_path / "a.txt").exists()


class _T:
    def __init__(self, name, schema, desc=""):
        self.name, self.input_schema, self.description, self.server_id = name, schema, desc, "s"


def _caja(*tools):
    box = DeferredToolbox([], "")
    box.available = {t.name: t for t in tools}
    box._invalid_total = 0
    box.loaded = dict(box.available)
    return box


def test_caja_diferida_semantica_y_sugerencias():
    box = _caja(_T("crear_evento", {**AGENDA, "additionalProperties": False}))
    _, err = box.prepare_args("crear_evento", {"titulo": "x", "start_date": "2026-05-02", "end_date": "2026-05-01"})
    assert err and "anterior" in err
    _, err2 = box.prepare_args("crear_evento", {"titulo": "x", "titulo_": 1})
    assert err2 and "desconocido" in err2
    _, err3 = box.prepare_args("crear_evento", {"titulo": "x", "start_dat": "2026-01-01"})
    assert err3 and "start_date" in err3
    assert "¿Quisiste decir «crear_evento»?" in box.check_call("crear_eventos")


# ── ejemplos solo en herramientas ambiguas + coste/éxito ───────────────────────────────────────────────────────────
def _s(name, desc, props=None):
    return {"type": "function", "function": {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": props or {"path": {"type": "string"}}, "required": list(props or {"path": 1})}}}


SCH = [_s("read_file", "Lee el contenido de un archivo del proyecto"), _s("copy", "Copia un archivo del proyecto a otra ruta del proyecto",
       {"src": {"type": "string"}, "dst": {"type": "string"}}),
       _s("move", "Mueve o renombra un archivo del proyecto a otra ruta del proyecto", {"src": {"type": "string"}, "dst": {"type": "string"}}),
       _s("list_dir", "Enumera una carpeta")]


def test_ambiguas_detecta_parecidas_y_no_las_unicas():
    assert fewshot.ambiguas(SCH) == {"copy", "move"}


def test_ejemplos_solo_ambiguas_es_opt_in(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_FEWSHOT_ONLY_AMBIGUOUS", raising=False)
    assert [s["function"]["name"] for s in fewshot.probables(SCH, "Lee el archivo a.txt", 2)] == ["read_file"]    # comportamiento actual
    monkeypatch.setenv("ANDROMEDA_FEWSHOT_ONLY_AMBIGUOUS", "1")
    assert fewshot.probables(SCH, "Lee el archivo a.txt", 2) == []                    # read_file no es ambigua
    assert [s["function"]["name"] for s in fewshot.probables(SCH, "Copia a.txt a b.txt", 2)] == ["copy"]


def test_coste_y_decision_de_conservar_ejemplos():
    assert fewshot.coste_tokens(SCH, "Copia a.txt a b.txt", "x:8b") > 0
    assert fewshot.coste_tokens(SCH, "Copia a.txt a b.txt", "x:70b") == 0
    assert fewshot.conservar_ejemplos({"ok": 9, "n": 10}, {"ok": 6, "n": 10}) is True
    assert fewshot.conservar_ejemplos({"ok": 6, "n": 10}, {"ok": 6, "n": 10}) is False     # empate: no compensa el coste
    assert fewshot.conservar_ejemplos({"ok": 0, "n": 0}, {"ok": 1, "n": 1}) is False        # sin evidencia
