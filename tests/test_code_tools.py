"""§4.18-9 — find_symbol / read_symbol (Python con ast, JS/TS con regex + llaves)."""
import pytest

from app.agent.registry import build_registry
from app.agent.tools import ToolContext, ToolError
from app.core.workspace import Workspace

PY = '''import os

@decorador
def calcular_iva(x):
    """IVA"""
    return x * 0.21


class Cliente:
    def __init__(self, nombre):
        self.nombre = nombre

    async def saludar(self):
        return f"hola {self.nombre}"
'''
JS = '''export function sumar(a, b) {
  const s = "}" + a; // una llave } en cadena
  return a + b;
}

export const doble = (x) => {
  return x * 2;
};

const triple = async (x) => x * 3;

export default class Carrito {
  constructor(items) {
    this.items = items;
  }
  total() {
    return this.items.length;
  }
}
'''


@pytest.fixture
def env(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app/fin.py").write_text(PY)
    (tmp_path / "web.js").write_text(JS)
    (tmp_path / "notas.md").write_text("# notas\n")
    (tmp_path / "roto.py").write_text("def x(:\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules/lib.js").write_text("function sumar() {}\n")
    reg = build_registry(memory=False)
    ctx = ToolContext(Workspace(root=tmp_path))
    return lambda n, **a: reg.call(n, a, ctx, "act")


def test_find_symbol_localiza_python_y_js_y_ignora_node_modules(env):
    out = env("find_symbol", name="calcular_iva")
    assert "app/fin.py:3  función calcular_iva" in out                  # incluye el decorador
    assert "web.js:1  función sumar" in env("find_symbol", name="sumar") and "node_modules" not in env("find_symbol", name="sumar")
    assert "método Cliente.saludar" in env("find_symbol", name="saludar")
    assert "sin coincidencias" in env("find_symbol", name="noexiste")
    assert "Cliente" in env("find_symbol", name="client")               # parecidos


def test_un_archivo_roto_no_tapa_el_resto(env):
    assert "calcular_iva" in env("find_symbol", name="calcular_iva")


def test_read_symbol_python(env):
    out = env("read_symbol", path="app/fin.py", name="calcular_iva")
    assert "líneas 3-6" in out and "return x * 0.21" in out and "class Cliente" not in out
    m = env("read_symbol", path="app/fin.py", name="Cliente.saludar")
    assert "async def saludar" in m and "__init__" not in m
    assert "class Cliente" in env("read_symbol", path="app/fin.py", name="Cliente") and "nombre" in env("read_symbol", path="app/fin.py", name="Cliente")


def test_read_symbol_js_empareja_llaves_aunque_haya_llaves_en_cadenas(env):
    out = env("read_symbol", path="web.js", name="sumar")
    assert "líneas 1-4" in out and "return a + b" in out and "doble" not in out
    assert "líneas 6-8" in env("read_symbol", path="web.js", name="doble")
    assert "líneas 10-10" in env("read_symbol", path="web.js", name="triple")
    assert "total()" in env("read_symbol", path="web.js", name="Carrito.total") and "constructor" not in env("read_symbol", path="web.js", name="Carrito.total")


def test_errores_que_dicen_que_hacer(env):
    with pytest.raises(ToolError, match="Símbolos disponibles: .*calcular_iva"):
        env("read_symbol", path="app/fin.py", name="nope")
    with pytest.raises(ToolError, match="solo se entienden archivos Python"):
        env("read_symbol", path="notas.md", name="x")
    with pytest.raises(ToolError, match="no se puede analizar"):
        env("read_symbol", path="roto.py", name="x")


def test_estan_en_modo_plan_y_son_de_solo_lectura():
    reg = build_registry(memory=False)
    assert {"find_symbol", "read_symbol"} <= set(reg.names("plan"))
