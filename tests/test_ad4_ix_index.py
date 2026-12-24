"""IX-02/03/04 (X1): índice estructural determinista, mapa con ranking y herramientas de solo lectura. Sin red ni modelo."""
import os
import time

import pytest

from app.code import index_rank, index_store as ix

PY_A = '''"""módulo a"""
import os
from pkg.b import helper, Util


def principal(x):
    y = helper(x)
    u = Util()
    u.correr()
    return os.path.join("a", str(y))


class Servicio:
    def iniciar(self):
        return self.preparar()

    def preparar(self):
        return helper(1)
'''
PY_B = '''def helper(v):
    return v * 2


class Util:
    def correr(self):
        return helper(3)


def duplicada():
    return 1
'''
PY_C = '''def duplicada():
    return 2


def usa():
    return duplicada()
'''
JS_A = '''import { sumar, Calc as Calculadora } from "./b.js";
export function total(a, b) {
  const c = new Calculadora();
  return sumar(a, b) + c.doble(2); // sumar( en comentario
}
export const flecha = (x) => {
  return total(x, 1);
};
class Panel {
  render() {
    return flecha(2);
  }
}
'''
JS_B = '''export function sumar(a, b) { return a + b; }
export class Calc {
  doble(x) { return sumar(x, x); }
}
const texto = "sumar(1, 2) }}}";
'''


def _proy(tmp_path):
    root = tmp_path / "proy"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "a.py").write_text(PY_A)
    (root / "pkg" / "b.py").write_text(PY_B)
    (root / "c.py").write_text(PY_C)
    (root / "web").mkdir()
    (root / "web" / "a.js").write_text(JS_A)
    (root / "web" / "b.js").write_text(JS_B)
    return root


def _idx(root, tmp_path, name="i.db"):
    i = ix.CodeIndex(root, tmp_path / name)
    i.update()
    return i


def test_simbolos_y_lineas_verificables(tmp_path):
    root = _proy(tmp_path)
    i = _idx(root, tmp_path)
    r = i.find_symbols("helper")
    assert r and r[0]["path"] == "pkg/b.py" and r[0]["kind"] == "function"
    for s in i.find_symbols("Util") + i.find_symbols("sumar") + i.find_symbols("Panel.render") + i.find_symbols("flecha"):
        assert i.verify(s["path"], s["line"], s["qual"]), s
    assert {s["qual"] for s in i.find_symbols("iniciar")} == {"Servicio.iniciar"}
    sc = i.file_schema("a.py")
    assert sc["imports"] and any(x["module"] == "pkg.b" for x in sc["imports"])


def test_confianza_de_las_referencias(tmp_path):
    root = _proy(tmp_path)
    i = _idx(root, tmp_path)
    por = {(r["path"], r["line"], r["in"]): r for r in i.callers("helper")}
    # import con nombre → extraída, apunta a pkg/b.py
    assert por[("a.py", 7, "principal")]["conf"] == ix.CONF_EXTRAIDA and por[("a.py", 7, "principal")]["target"].startswith("pkg/b.py")
    # self.preparar() → extraída (método de la misma clase)
    cs = i.callers("preparar")
    assert cs and cs[0]["conf"] == ix.CONF_EXTRAIDA and cs[0]["path"] == "a.py"
    # `duplicada` definida en dos archivos: llamada en c.py es local (extraída); no hay llamadas sin definición
    assert [r["conf"] for r in i.callers("duplicada")] == [ix.CONF_EXTRAIDA]
    # os.path.join: externo → sin resolver
    j = [r for r in i.references("join")]
    assert j and j[0]["conf"] == ix.CONF_SIN
    # u.correr(): único método llamado `correr` → inferida
    assert i.callers("correr")[0]["conf"] == ix.CONF_INFERIDA
    # JS: import con alias relativo → extraída; la llamada dentro de comentario/cadena no cuenta
    sumar = i.callers("sumar")
    assert {(r["path"], r["conf"]) for r in sumar} == {("web/a.js", ix.CONF_EXTRAIDA), ("web/b.js", ix.CONF_EXTRAIDA)}
    assert all(i.verify(r["path"], r["line"], "sumar") for r in sumar)
    assert any(r["path"] == "web/a.js" and r["in"] == "total" for r in i.callers("total")) is False  # total lo llama flecha
    assert [r["in"] for r in i.callers("total")] == ["flecha"]
    # new Calculadora() (alias de importación) → extraída hacia web/b.js::Calc? el alias no es el nombre: se resuelve por la importación
    assert i.callers("Calculadora")[0]["conf"] in (ix.CONF_EXTRAIDA, ix.CONF_INFERIDA)


def test_incremental_dos_archivos_y_reconstruccion_identica(tmp_path):
    root = _proy(tmp_path)
    i = _idx(root, tmp_path)
    s0 = i.update()
    assert s0["added"] == s0["changed"] == 0 and s0["unchanged"] >= 5          # nada tocado: nada reanalizado
    (root / "pkg" / "b.py").write_text(PY_B.replace("v * 2", "v * 3") + "\n\ndef nuevo():\n    return helper(9)\n")
    (root / "web" / "b.js").write_text(JS_B + "export function resta(a, b) { return a - b; }\n")
    t = time.perf_counter()
    s1 = i.update(["pkg/b.py", "web/b.js"])                                      # por evento de archivo
    assert time.perf_counter() - t < 3.0 and s1["changed"] == 2
    assert i.find_symbols("nuevo") and i.find_symbols("resta")
    (root / "c.py").unlink()
    i.update()
    assert not i.file_schema("c.py")
    # mismo contenido → solo mtime (hash igual): nada cambia
    p = root / "a.py"
    p.write_text(PY_A)
    os.utime(p, (time.time() + 5, time.time() + 5))
    assert i.update()["changed"] == 0
    d_inc = i.dump()
    j = ix.CodeIndex(root, tmp_path / "otra.db")
    j.update()
    assert j.dump() == d_inc                                                      # desde cero = incremental


def test_exclusiones_generados_y_no_analizables(tmp_path):
    root = _proy(tmp_path)
    (root / ".gitignore").write_text("# c\nignorada/\n*.tmp.py\n!keep.tmp.py\nraiz_solo.py\n")
    (root / "ignorada").mkdir()
    (root / "ignorada" / "x.py").write_text("def x(): pass\n")
    (root / "z.tmp.py").write_text("def z(): pass\n")
    (root / "keep.tmp.py").write_text("def keep(): pass\n")
    (root / "raiz_solo.py").write_text("def r(): pass\n")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "m.js").write_text("function m(){}\n")
    (root / "gen.py").write_text("# AUTO-GENERATED — DO NOT EDIT\ndef g(): pass\n")
    (root / "roto.py").write_text("def roto(:\n")
    (root / "web" / "roto.js").write_text("function f( {\n")
    (root / "web" / "app.min.js").write_text("function a(){return 1}\n")
    (root / "web" / "bin.py").write_bytes(b"\x00\x01\xff\xfe")
    i = _idx(root, tmp_path)
    assert not any(s["exact"] for n in ("x", "z", "r", "m", "g") for s in i.find_symbols(n))
    assert i.find_symbols("keep")
    mal = {u["path"]: u for u in i.unparsed()}
    assert mal["roto.py"]["status"] == "unparsed" and "SyntaxError" in mal["roto.py"]["reason"]
    assert mal["web/roto.js"]["status"] == "unparsed"
    assert mal["gen.py"]["status"] == "skipped" and mal["web/app.min.js"]["status"] == "skipped"
    chk = {c["id"]: c for c in ix.doctor_checks(i)}
    assert chk["code_index.unparsed"]["status"] == "warn"
    assert {f["path"] for f in chk["code_index.unparsed"]["files"]} >= {"roto.py", "web/roto.js"}
    # el índice sigue funcionando con archivos rotos
    assert i.find_symbols("principal")


def test_parser_enchufable_para_tree_sitter(tmp_path, monkeypatch):
    root = _proy(tmp_path)
    llamadas = []

    def falso(text, path):
        llamadas.append(path)
        return ix.Parsed("python", [ix.Sym("fake", "fake", "function", 1, 1, "def fake()", "")], [], [], None)
    monkeypatch.setitem(ix.PARSERS, "python", falso)
    i = _idx(root, tmp_path)
    assert i.find_symbols("fake") and "a.py" in llamadas and not i.find_symbols("principal")


def test_mapa_presupuesto_nunca_superado_y_personalizacion(tmp_path):
    root = _proy(tmp_path)
    i = _idx(root, tmp_path)
    for b in (32, 40, 64, 128, 512, 4096):
        m = index_rank.build_map(i, "helper Util", None, b)
        assert m["tokens"] <= b and index_rank.tokens(m["text"]) <= b and len(m["text"]) <= b * 4
    # personalizado: mencionar «Panel» sube web/a.js; archivo abierto ×50 manda sobre todo
    m1 = index_rank.build_map(i, "Panel", None, 4096)
    assert m1["files"][0] == "web/a.js"
    m2 = index_rank.build_map(i, "", ["c.py"], 4096)
    assert m2["files"][0] == "c.py"
    # determinista
    assert index_rank.build_map(i, "Panel", None, 4096) == m1
    assert index_rank.budget_from_context(8192) == 655 and index_rank.budget_from_context(1_000_000) == 4096


def test_pagerank_suma_uno_y_sin_nodos():
    assert index_rank.pagerank([], {}, {}) == {}
    r = index_rank.pagerank(["a", "b", "c"], {("a", "b"): 1.0, ("c", "b"): 1.0}, {})
    assert abs(sum(r.values()) - 1) < 1e-9 and r["b"] > r["a"]


def test_herramientas_apagadas_por_defecto_y_solo_lectura(tmp_path, monkeypatch):
    from app.agent.code_tools import maybe_register_index_tools, register_code_tools
    from app.agent.tools import ToolContext, ToolRegistry
    from app.core.workspace import Workspace
    monkeypatch.delenv(ix.ENV_FLAG, raising=False)
    reg = ToolRegistry()
    register_code_tools(reg)
    assert reg.get("buscar_simbolo") is None and maybe_register_index_tools(reg) is False
    monkeypatch.setenv(ix.ENV_FLAG, "1")
    reg = ToolRegistry()
    register_code_tools(reg)
    assert maybe_register_index_tools(reg) is True
    root = _proy(tmp_path)
    ctx = ToolContext(workspace=Workspace(root), extra={"code_index_db": str(tmp_path / "t.db")})
    for n in ("buscar_simbolo", "referencias", "llamadores", "esquema_archivo"):
        assert reg.get(n).read_only is True
    out = reg.get("buscar_simbolo").handler(ctx, {"name": "helper"})
    assert "pkg/b.py:1-2" in out and "read_symbol" in out
    out = reg.get("llamadores").handler(ctx, {"name": "helper"})
    assert "a.py:7 en principal [extraida]" in out
    out = reg.get("esquema_archivo").handler(ctx, {"path": "pkg/b.py"})
    assert "Util" in out and "importa:" in out
    assert "search_files" in reg.get("buscar_simbolo").handler(ctx, {"name": "ANDROMEDA_NO_EXISTE"})   # guía a la herramienta siguiente
    assert "Orden para localizar" in reg.get("buscar_simbolo").description


def test_estadistica_del_banco():
    from app.code import index_bench as b
    lo, hi = b.wilson(0, 30)
    assert lo == 0.0 and 0.1 < hi < 0.13
    lo, hi = b.wilson(30, 30)
    assert hi == 1.0 and 0.87 < lo < 0.9
    assert len(b.BANK) == 30 and len({q["id"] for q in b.BANK}) == 30
    assert {q["partition"] for q in b.BANK} == {"dev", "test"}
    m, lo, hi = b.boot([1.0, 2.0, 3.0, 4.0])
    assert lo <= m <= hi
