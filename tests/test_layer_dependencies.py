"""Límites de los módulos migrados y compatibilidad del esquema HTTP."""
import ast
from pathlib import Path

from app import create_app
from scripts.import_graph import analyze

ROOT = Path(__file__).resolve().parents[1] / "backend" / "app"

def test_las_dependencias_son_unidireccionales():
    reciprocal, inversions, _ = analyze(ROOT.parents[1])
    assert not reciprocal
    assert not inversions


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
