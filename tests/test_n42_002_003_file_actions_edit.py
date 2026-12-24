"""N42-002 / N42-003 — con la bandera sin-fence apagada no se parsea NINGUNA acción suelta; `edit` legacy usa el mismo
aplicador que la herramienta moderna (replace obligatorio, vacío explícito válido, ambigüedad = error, `all` explícito)."""
import pytest

from app.core import file_actions as fa
from app.core.workspace import Workspace


@pytest.fixture
def ws(tmp_path):
    return Workspace(root=tmp_path.resolve())


# ── N42-002 ─────────────────────────────────────────────────────────────────
STANDALONE = 'Voy a hacerlo:\ndelete path="a.txt"\nmove src="a" dst="b"\nmkdir path="d"\nedit path="a.txt" find="x" replace="y"\n'


def test_bandera_apagada_no_extrae_acciones_sueltas(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_ACTIONS_NOFENCE", "0")
    assert fa.find_actions(STANDALONE) == []
    assert fa.has_actions(STANDALONE) is False


def test_bandera_apagada_sigue_aceptando_fence_canonico_y_json(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_ACTIONS_NOFENCE", "0")
    a = fa.find_actions('```andromeda:delete path="a.txt"\n```')
    assert [(x.action, x.attrs["path"]) for x in a] == [("delete", "a.txt")]
    j = fa.find_actions('```andromeda:actions\n{"acciones":[{"tool":"write_file","path":"n.txt","content":"hola"}]}\n```')
    assert [(x.action, x.attrs["path"]) for x in j] == [("write", "n.txt")]


def test_compatibilidad_explicita_las_sigue_extrayendo(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_ACTIONS_NOFENCE", "1")
    assert {x.action for x in fa.find_actions(STANDALONE)} >= {"delete", "mkdir"}


def test_un_ejemplo_dentro_de_un_bloque_de_codigo_no_es_una_accion(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_ACTIONS_NOFENCE", "1")
    texto = 'Así se borra en el manual:\n```text\ndelete path="importante.txt"\n```\nFin.'
    assert fa.find_actions(texto) == []


# ── N42-003 ─────────────────────────────────────────────────────────────────
def _edit(ws, **attrs):
    return fa.execute_actions("", ws, [fa.FileAction("edit", {"path": "a.txt", **attrs}, attrs.pop("_body", ""))])[0]


def test_edit_sin_replace_no_borra_el_fragmento(ws):
    ws.write("a.txt", "uno dos tres")
    r = fa.execute_actions("", ws, [fa.FileAction("edit", {"path": "a.txt", "find": "dos"}, "")])[0]
    assert not r.ok and "replace" in r.detail
    assert ws.read("a.txt") == "uno dos tres"


def test_edit_con_replace_vacio_explicito_si_borra(ws):
    ws.write("a.txt", "uno dos tres")
    r = fa.execute_actions("", ws, [fa.FileAction("edit", {"path": "a.txt", "find": " dos", "replace": ""}, "")])[0]
    assert r.ok and ws.read("a.txt") == "uno tres"


def test_edit_con_varias_coincidencias_sin_all_es_error(ws):
    ws.write("a.txt", "x y x y x")
    r = fa.execute_actions("", ws, [fa.FileAction("edit", {"path": "a.txt", "find": "x", "replace": "Z"}, "")])[0]
    assert not r.ok and "3" in r.detail
    assert ws.read("a.txt") == "x y x y x"


def test_edit_con_all_explicito_reemplaza_todas_y_cuenta(ws):
    ws.write("a.txt", "x y x y x")
    r = fa.execute_actions("", ws, [fa.FileAction("edit", {"path": "a.txt", "find": "x", "replace": "Z", "all": "true"}, "")])[0]
    assert r.ok and "3 reemplazo" in r.detail and ws.read("a.txt") == "Z y Z y Z"


def test_edit_con_cuerpo_separado_por_guiones(ws):
    ws.write("a.txt", "uno dos tres")
    r = fa.execute_actions("", ws, [fa.FileAction("edit", {"path": "a.txt"}, "dos\n---\nDOS\n")])[0]
    assert r.ok and ws.read("a.txt") == "uno DOS tres"


def test_edit_cuerpo_con_replace_vacio_tras_separador_es_valido(ws):
    ws.write("a.txt", "uno dos tres")
    r = fa.execute_actions("", ws, [fa.FileAction("edit", {"path": "a.txt"}, " dos\n---\n")])[0]
    assert r.ok and ws.read("a.txt") == "uno tres"


def test_edit_texto_ausente_o_find_vacio_es_error_y_no_toca_nada(ws):
    ws.write("a.txt", "uno")
    for attrs in ({"find": "nada", "replace": "x"}, {"find": "", "replace": "x"}):
        r = fa.execute_actions("", ws, [fa.FileAction("edit", {"path": "a.txt", **attrs}, "")])[0]
        assert not r.ok
    assert ws.read("a.txt") == "uno"
