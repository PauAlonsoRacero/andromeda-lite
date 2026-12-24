"""AND-89: linter estático de esquemas/descripciones de herramientas."""
import json
import subprocess
import sys
from pathlib import Path

from app.mcp import schema_lint as sl

RAIZ = Path(__file__).resolve().parents[1]
BUENA = {"name": "buscar_notas", "description": "Busca notas del usuario por texto. Úsala cuando pida recordar algo ya guardado; no la uses para "
                                               "crear notas (usa guardar_nota). Devuelve hasta 20 notas; falla con error si la consulta está vacía.",
         "parameters": {"type": "object", "additionalProperties": False, "required": ["q"],
                        "properties": {"q": {"type": "string", "description": "Texto a buscar"},
                                       "limit": {"type": "integer", "description": "Máximo de notas", "minimum": 1, "maximum": 20}}}}


def reglas(fs):
    return {f.rule for f in fs}


def test_herramienta_bien_descrita_pasa():
    assert sl.lint_tool(BUENA) == []


def test_esquema_con_propiedades_extra_falla():
    malo = {**BUENA, "parameters": {k: v for k, v in BUENA["parameters"].items() if k != "additionalProperties"}}
    fs = sl.lint_tool(malo)
    assert [f for f in fs if f.rule == "SL-SCHEMA-EXTRA" and f.severity == "error" and f.field == "schema"]
    assert sl.failing(fs)


def test_dos_herramientas_casi_iguales_avisan():
    b = {**BUENA, "name": "buscar_apuntes", "description": BUENA["description"].replace("notas", "apuntes")}
    c = {**BUENA, "name": "buscar_notas_v2", "description": BUENA["description"] + " Rápido."}
    fs = sl.lint_tools([BUENA, c])
    dup = [f for f in fs if f.rule == "SL-NEAR-DUP"]
    assert {f.tool for f in dup} == {"buscar_notas", "buscar_notas_v2"} and all(f.severity == "warn" for f in dup)
    assert not sl.failing(dup)                                     # un aviso no falla salvo --strict
    assert sl.failing(dup, strict=True)
    assert "SL-NEAR-DUP" not in reglas(sl.lint_tools([BUENA, {**b, "description": "Cambia el brillo de la pantalla del equipo ahora mismo sin preguntar."}]))


def test_reglas_de_parametros_y_descripcion():
    t = {"name": "mala herramienta", "description": "corta",
         "parameters": {"type": "object", "required": ["x"], "properties": {
             "a": {"description": "sin tipo"}, "n": {"type": "integer"}, "l": {"type": "array"},
             "e": {"type": "string", "enum": ["a", "a"], "description": "d"}}}}
    r = reglas(sl.lint_tool(t))
    assert {"SL-NAME", "SL-DESC-MISSING", "SL-SCHEMA-EXTRA", "SL-PARAM-TYPE", "SL-PARAM-DESC", "SL-PARAM-RANGE", "SL-PARAM-ITEMS",
            "SL-ENUM", "SL-REQUIRED"} <= r


def test_descripcion_larga_y_sin_cuando():
    t = {**BUENA, "description": "Hace cosas con las notas del usuario. " * 40}
    r = reglas(sl.lint_tool(t))
    assert "SL-DESC-LONG" in r and "SL-DESC-WHEN-NOT" in r


def test_acepta_mcptool_y_esquema_function():
    from app.mcp.protocol import MCPTool
    m = MCPTool(name="x_tool", description=BUENA["description"], input_schema=BUENA["parameters"], server_id="s")
    assert sl.lint_tool(m) == [] and sl.lint_tool({"type": "function", "function": BUENA}) == []


def test_gancho_de_registro_solo_avisa(monkeypatch):
    from types import SimpleNamespace
    msgs = []
    lg = SimpleNamespace(warning=msgs.append, debug=lambda *_: None)
    mgr = SimpleNamespace()
    cli = SimpleNamespace(tools=[{**BUENA, "parameters": {"type": "object", "properties": {}}}])
    sl.lint_report(mgr, "srv", cli, lg)
    assert mgr.schema_lint["srv"] and msgs and "srv" in msgs[0]
    monkeypatch.setenv("ANDROMEDA_MCP_SCHEMA_LINT", "off")
    mgr2 = SimpleNamespace()
    sl.lint_report(mgr2, "srv", cli, lg)
    assert mgr2.schema_lint["srv"] == []


def test_manager_llama_al_lint_al_conectar():
    src = (RAIZ / "backend/app/execution/mcp_manager.py").read_text(encoding="utf-8")
    assert src.index("self._review_block(server_id, client)\n            self._lint_schemas(server_id, client)") > 0
    assert "lint_report(self, server_id, client, logger)" in src


def test_guardian_nativas_empieza_en_cero_nuevas():
    r = subprocess.run([sys.executable, "scripts/schema_lint.py", "--check"], cwd=RAIZ, capture_output=True, text=True, timeout=150)
    assert r.returncode == 0, r.stdout + r.stderr
    base = json.loads((RAIZ / "docs/dev/schema-lint-baseline.json").read_text(encoding="utf-8"))["findings"]
    assert isinstance(base, list) and base == sorted(base)


def test_ci_y_makefile_lo_ejecutan():
    assert "scripts/schema_lint.py --check" in (RAIZ / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "schema_lint.py --check" in (RAIZ / "Makefile").read_text(encoding="utf-8")
