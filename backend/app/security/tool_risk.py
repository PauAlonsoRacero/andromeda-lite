"""Clasificación declarada de herramientas para la interfaz y el harness."""


def riesgo_declarado(tool) -> str:
    """read (solo lectura) · network · destructive · execute (comandos) · modify (el resto, con efectos)."""
    if tool.danger:
        return tool.danger
    if tool.name in ("run_command", "run_cli", "run_code", "python_exec", "subagent_run"):
        return "execute"
    return "read" if tool.read_only else "modify"
