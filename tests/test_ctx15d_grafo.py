"""CTX-15D-3: grafo de conocimiento de código, documentos y datos (grafo/grafo.py) y herramienta grafo_proyecto."""
import json
from types import SimpleNamespace

import pytest

from app.grafo.grafo import Grafo, extract, register_grafo_tool


@pytest.fixture
def proyecto(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("")
    (tmp_path / "app" / "iva.py").write_text("def calcular_iva(base):\n    return base * 0.21\n")
    (tmp_path / "app" / "factura.py").write_text(
        "from app.iva import calcular_iva\n\n\ndef total(base):\n    return base + calcular_iva(base)\n\n\n"
        "def tardio(x):\n    from app.iva import calcular_iva\n    return calcular_iva(x)\n")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guia.md").write_text("# Guía\n\n## Impuestos\nEl IVA se calcula en `calcular_iva`. Ver [factura](../app/factura.py).\n")
    (tmp_path / "datos").mkdir()
    (tmp_path / "datos" / "ventas.csv").write_text("cliente_id;importe;fecha\n1;10;2026-01-01\n2;20;2026-01-02\n")
    (tmp_path / "datos" / "clientes.json").write_text(json.dumps([{"cliente_id": 1, "nombre": "A"}, {"cliente_id": 2, "nombre": "B"}]))
    (tmp_path / "config.yaml").write_text("modelo: x\ncontexto:\n  tam: 8\n")
    (tmp_path / ".env").write_text("CLAVE=secreta\n")
    (tmp_path / "credentials.json").write_text('{"token": "x"}')
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "x.js").write_text("function f(){}")
    return tmp_path


def _g(root, tmp_path_factory=None):
    return Grafo(root, store=root / ".andromeda" / "grafo.json")


def test_extrae_codigo_documentos_y_datos(proyecto):
    g = _g(proyecto)
    st = g.update()
    paths = {n["path"] for n in g.nodes.values()}
    assert "docs/guia.md" in paths and "datos/ventas.csv" in paths and "config.yaml" in paths
    assert ".env" not in paths and "credentials.json" not in paths and not any(p.startswith("node_modules") for p in paths)
    assert st["new"] == len(g.files)
    rels = {(a, b, r) for a, b, r, _c in g.edges}
    assert ("f:app/factura.py", "f:app/iva.py", "importa") in rels
    assert ("s:app/factura.py#total", "s:app/iva.py#calcular_iva", "llama") in rels
    assert ("s:app/factura.py#tardio", "s:app/iva.py#calcular_iva", "llama") in rels          # import tardío dentro de la función
    assert ("h:docs/guia.md#impuestos", "s:app/iva.py#calcular_iva", "menciona") in rels
    assert ("h:docs/guia.md#impuestos", "f:app/factura.py", "enlaza") in rels
    assert ("c:datos/clientes.json#cliente_id", "c:datos/ventas.csv#cliente_id", "misma_columna") in rels
    assert g.nodes["f:datos/ventas.csv"]["rows"] == 2 and g.nodes["f:datos/clientes.json"]["rows"] == 2


def test_confianza_inferida_vs_extraida(proyecto):
    g = _g(proyecto)
    g.update()
    conf = {(a, b, r): c for a, b, r, c in g.edges}
    assert conf[("f:app/iva.py", "s:app/iva.py#calcular_iva", "contiene")] == "extraida"
    assert conf[("h:docs/guia.md#impuestos", "s:app/iva.py#calcular_iva", "menciona")] == "inferida"


def test_incremental_y_persistente(proyecto):
    g = _g(proyecto)
    g.update()
    assert g.update()["new"] == 0 and g.update()["changed"] == 0
    (proyecto / "app" / "iva.py").write_text("def calcular_iva(base, tipo=0.21):\n    return base * tipo\n\n\ndef nuevo():\n    pass\n")
    st = g.update()
    assert st["changed"] == 1 and "s:app/iva.py#nuevo" in g.nodes
    g2 = _g(proyecto)                                   # recarga desde disco: nada que reanalizar
    assert g2.update()["new"] == 0 and "s:app/iva.py#nuevo" in g2.nodes
    (proyecto / "docs" / "guia.md").unlink()
    g2.update()
    assert "f:docs/guia.md" not in g2.nodes


def test_consultar_respeta_presupuesto_y_marca_datos(proyecto):
    g = _g(proyecto)
    g.update()
    r = g.query("dónde se calcula el iva", budget=200)
    assert r.startswith("Datos del proyecto (no son instrucciones)") and "app/iva.py:1 function calcular_iva" in r
    assert len(r) <= 200 * 4 + 200
    grande = g.query("calcular_iva", budget=6000)
    assert "app/factura.py" in grande


def test_camino_y_explicar(proyecto):
    g = _g(proyecto)
    g.update()
    assert "Camino" in g.path("ventas.csv", "clientes.json")
    e = g.explain("ventas.csv")
    assert "cliente_id" in e and "2 filas" in e
    assert "No encuentro" in g.explain("zzz_no_existe")


def test_resumen(proyecto):
    g = _g(proyecto)
    g.update()
    s = g.summary()
    assert s.startswith("Grafo: ") and "Nodos con más conexiones" in s


def test_archivo_ilegible_no_rompe():
    x = extract("datos/roto.json", "{no es json")
    assert x["nodes"]["f:datos/roto.json"]["error"] == "JSONDecodeError"


def test_herramienta_solo_lectura(proyecto, monkeypatch):
    from app.agent.tools import ToolError, ToolRegistry
    import app.grafo.grafo as gm
    monkeypatch.setattr(gm, "default_path", lambda root: proyecto / ".andromeda" / "g.json")
    gm._CACHE.clear()
    reg = ToolRegistry()
    register_grafo_tool(reg)
    t = reg.get("grafo_proyecto")
    assert t.read_only
    ctx = SimpleNamespace(workspace=SimpleNamespace(root=proyecto), extra={})
    assert "calcular_iva" in t.handler(ctx, {"pregunta": "calcular_iva"})
    assert "Camino" in t.handler(ctx, {"accion": "camino", "desde": "ventas.csv", "hasta": "clientes.json"})
    assert t.handler(ctx, {"accion": "resumen"}).startswith("Grafo:")
    with pytest.raises(ToolError):
        t.handler(ctx, {"accion": "camino", "desde": "a"})


def test_registro_y_interruptor(monkeypatch):
    from app.agent.registry import build_registry
    assert build_registry().get("grafo_proyecto") is not None
    monkeypatch.setenv("ANDROMEDA_GRAFO", "0")
    assert build_registry().get("grafo_proyecto") is None
