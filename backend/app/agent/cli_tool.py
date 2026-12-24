"""Herramienta `cli` del agente (Fase 13 · H4, 07/11/2026): ejecuta una CLI con perfil dentro del sandbox de CLI.

Solo se registra si hay sandbox (Seatbelt/bubblewrap) y al menos una CLI con perfil instalada. Los permisos los decide
agent/permissions.py con el mismo motor (mcp/cli_policy): DENY nunca, ALLOW sin preguntar (solo lectura), ASK pregunta
con el comando literal. Cuando el handler corre, el permiso ya está concedido.
"""
from __future__ import annotations

import asyncio

from app.execution.tools import Tool, ToolContext, ToolError, ToolRegistry


def installed_profiles() -> list[str]:
    from app.execution import cli_runner
    from app.mcp.cli_policy import PROFILES_DIR, load_profile
    out = []
    for f in sorted(PROFILES_DIR.glob("*.yaml")):
        p = load_profile(f.stem)
        if p and cli_runner.which(p["binary"]):
            out.append(p["binary"])
    return out


def _handler(ctx: ToolContext, a: dict) -> str:
    from app.execution import cli_runner
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        r = asyncio.run(cli_runner.run(str(a.get("command", "")), approved=True, cwd=ctx.workspace.root))
    else:
        raise ToolError("cli debe llamarse desde un hilo")
    if r["status"] in ("deny", "disabled", "error"):
        raise ToolError(f"{r['status']}: {r.get('reason')}")
    if r.get("timed_out"):
        return f"La CLI superó {cli_runner.TIMEOUT_S}s y se canceló.\n{r.get('output', '')}"
    return f"código de salida {r.get('code')}\n{r.get('output', '')}"


def register_cli_tool(reg: ToolRegistry, *, force: bool = False) -> bool:
    """`force` (solo la matriz de permisos HAR-01): registrarla aunque este equipo no tenga sandbox o CLI, para que el
    documento generado sea el mismo en cualquier máquina. Los permisos siguen pasando por el motor (sin sandbox: deny)."""
    from app.execution import cli_runner
    if not force and not cli_runner.available():
        return False
    bins = installed_profiles()
    if not bins and not force:
        return False
    reg.register(Tool("cli", "Ejecuta una herramienta de línea de comandos con perfil (" + ", ".join(bins) + ") dentro de un "
                      "sandbox: sin shell, sin escribir archivos, leyendo solo sus credenciales. Las consultas de solo lectura van "
                      "directas; el resto requiere confirmación. Ejemplo: {\"command\": \"gh pr list\"}",
                      {"type": "object", "properties": {"command": {"type": "string", "description": "Comando literal, sin | ; > &&"}},
                       "required": ["command"]}, _handler, category="cli", danger="network", external=True))
    return True
