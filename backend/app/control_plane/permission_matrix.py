"""Matriz de permisos calculada con el motor real (HAR-01). La usan `scripts/permission_matrix.py` (documento, aislado
de los datos de quien lo genera) y `GET /api/security/rules` (las reglas que rigen AHORA en este equipo, UI-03)."""
from __future__ import annotations

import tempfile
from pathlib import Path

MODOS = ("ask", "accept_edits", "auto", "plan")
ARGS_NEUTROS = {"path": "nota.txt", "file_path": "nota.txt", "query": "x", "command": "ls", "url": "https://example.org",
                "content": "x", "text": "x"}


from app.security.tool_risk import riesgo_declarado as riesgo_declarado


def registro_completo():
    from app.agent.cli_tool import register_cli_tool
    from app.control_plane.tool_registry import build_registry
    reg = build_registry(run_command=True, web=True, documents=True, memory=True, memory_write=True,
                         vision=True, images=True, cli=True, subagents=True, patch=True)
    from app.control_plane.code_threads import register_thread_tools
    register_thread_tools(reg, thread=True, coordinator=True)     # HILOS-CODE: solo en Code; la matriz las enseña siempre
    if "cli" not in reg.names():                   # la matriz no depende de si ESTE equipo tiene sandbox y alguna CLI
        register_cli_tool(reg, force=True)
    return reg


def calcular(reg=None) -> list[dict]:
    """Decisión del motor por herramienta y modo, con argumentos neutros en un workspace temporal. No toca el entorno."""
    from app.agent.permissions import PermissionEngine
    from app.core.workspace import Workspace
    reg = reg or registro_completo()
    filas = []
    with tempfile.TemporaryDirectory() as d:
        raiz = Path(d)
        (raiz / "nota.txt").write_text("x", encoding="utf-8")
        zona = Workspace(root=raiz, versions=False)              # la misma para todas: solo se decide, no se escribe nada
        for nombre in sorted(reg.names() if hasattr(reg, "names") else reg._tools):     # noqa: SLF001
            tool = reg.get(nombre)
            fila = {"tool": nombre, "category": tool.category, "risk": riesgo_declarado(tool),
                    "read_only": bool(tool.read_only), "external": bool(tool.external)}
            for modo in MODOS:
                eng = PermissionEngine(reg, zona, mode=modo)
                try:
                    fila[modo] = eng.decide(nombre, dict(ARGS_NEUTROS)).action
                except Exception as exc:                   # noqa: BLE001 — el motor no debe lanzar: se documenta
                    fila[modo] = f"error:{type(exc).__name__}"
            filas.append(fila)
    return filas
