"""Límites de los módulos migrados y compatibilidad del esquema HTTP."""
import ast
import json
from pathlib import Path

from app import create_app
from scripts.import_graph import ENGINES, analyze, engines

ROOT = Path(__file__).resolve().parents[1] / "backend" / "app"

def test_las_dependencias_son_unidireccionales():
    reciprocal, inversions, _ = analyze(ROOT.parents[1])
    assert not reciprocal
    assert not inversions


def test_cada_motor_solo_usa_los_que_tiene_debajo():
    raiz = ROOT.parents[1]
    mapa = json.loads((raiz / ENGINES).read_text(encoding="utf-8"))
    informe = engines(raiz, mapa)
    assert not informe["new"], "\n".join(informe["new"])
    assert not informe["unassigned"], f"asígnales un motor en {ENGINES}: {informe['unassigned']}"
    assert not informe["unknown"], f"ya no existen, retíralos de {ENGINES}: {informe['unknown']}"
    assert not informe["stale"], f"deuda resuelta, retírala de {ENGINES}: {informe['stale']}"
    assert all(entrada["reason"] for entrada in mapa["pending"])


def test_la_regla_de_motores_detecta_lo_que_va_en_contra(tmp_path):
    app = tmp_path / "backend" / "app"
    for ruta, texto in {
        "__init__.py": "", "bajo/__init__.py": "", "alto/__init__.py": "",
        "bajo/a.py": "import os\ndef f():\n    from app.viejo import b\n",       # a través de un nombre antiguo
        "viejo/__init__.py": "",
        "viejo/b.py": "import sys\nfrom app.alto import b as _implementation\nsys.modules[__name__] = _implementation\n",
        "alto/b.py": "from app.bajo import a\nx = 1\n",
        "suelto.py": "x = 1\ny = 2\n",
    }.items():
        (app / ruta).parent.mkdir(parents=True, exist_ok=True)
        (app / ruta).write_text(texto, encoding="utf-8")
    mapa = {"order": ["bajo", "alto"], "engines": {"bajo": ["bajo"], "alto": ["alto"]}}
    informe = engines(tmp_path, mapa)
    assert len(informe["new"]) == 1 and "backend/app/bajo/a.py:3" in informe["new"][0]
    assert informe["unassigned"] == ["app.suelto"]
    deuda = {"from": "app.bajo.a", "to": "app.alto.b", "reason": "x"}
    assert not engines(tmp_path, {**mapa, "pending": [deuda]})["new"]
    assert engines(tmp_path, {**mapa, "pending": [deuda, {**deuda, "from": "app.bajo.z"}]})["stale"]


def test_registro_http_mantiene_operaciones_unicas():
    schema = create_app().openapi()
    ids = [
        operation["operationId"]
        for path in schema["paths"].values()
        for operation in path.values()
        if isinstance(operation, dict) and "operationId" in operation
    ]
    assert len(ids) == len(set(ids))
    assert "post" in schema["paths"]["/api/chat"]
    assert "post" in schema["paths"]["/api/agent/jobs"]


def test_servicios_legados_no_importan_la_superficie_http():
    legacy = (
        "agent", "code", "context", "core", "mcp", "memory",
        "advanced_diag",  # ADV-DIAG
    )
    violations = []
    for package in legacy:
        for path in (ROOT / package).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [entry.name for entry in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module == "app":
                    names = [f"app.{entry.name}" for entry in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module]
                else:
                    continue
                if any(name == "app.routes" or name.startswith("app.routes.") for name in names):
                    violations.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not violations
