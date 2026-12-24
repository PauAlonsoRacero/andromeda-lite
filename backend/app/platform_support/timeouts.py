"""core/timeouts.py — Mapa único de tiempos de espera (CORE-08).

Separa ARRANQUE (puede incluir una descarga: `npx`/`uvx` bajan el paquete la primera vez, Ollama carga un modelo) de
LLAMADA (una petición a algo que ya está listo). Antes el `initialize` de un servidor MCP tenía el mismo plazo de 30 s
que una llamada a herramienta: el primer arranque de un conector con descarga lenta fallaba como «no responde».

Cada valor se puede cambiar con su variable de entorno (segundos). Ninguno es infinito y ninguno se reintenta solo
(los reintentos acotados viven en `MCPManager.reconnect_with_backoff`).

| Capa | Arranque | Llamada |
|---|---|---|
| MCP | `MCP_START_S` (180): initialize, incluida la descarga del paquete | `MCP_CALL_S` (30): tools/call · `MCP_LIST_S` (30): tools/list · `MCP_DISCOVER_S` (3) |
| Ollama (HTTP) | `OLLAMA_CONNECT_S` (5) | `OLLAMA_READ_S` (300): entre fragmentos del stream (incluye cargar el modelo) |
| Comando del agente | — | `AGENT_COMMAND_S` (30) |
| CLI aislado | — | `CLI_COMMAND_S` (45) |
| Cancelación | — | `CANCEL_GRACE_S` (2): tras pedir cancelar, se espera esto a la parada cooperativa y después se corta la tarea |
"""
from __future__ import annotations

import os

_DEFAULTS = {
    "MCP_START_S": 180.0,
    "MCP_CALL_S": 30.0,
    "MCP_LIST_S": 30.0,
    "MCP_DISCOVER_S": 3.0,
    "OLLAMA_CONNECT_S": 5.0,
    "OLLAMA_READ_S": 300.0,
    "AGENT_COMMAND_S": 30.0,
    "CLI_COMMAND_S": 45.0,
    "CANCEL_GRACE_S": 2.0,
}


def get(name: str) -> float:
    """Valor en segundos: ANDROMEDA_<NOMBRE> si es un número positivo; si no, el valor por defecto."""
    base = _DEFAULTS[name]
    try:
        v = float(os.environ.get(f"ANDROMEDA_{name}", "") or base)
    except ValueError:
        return base
    return v if 0 < v < 24 * 3600 else base


def table() -> dict[str, float]:
    return {k: get(k) for k in _DEFAULTS}
